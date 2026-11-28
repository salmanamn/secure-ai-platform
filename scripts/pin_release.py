"""Pin a tenant release to the tenant repo's main and the images CI built from it (D25, D29, D30).

uv run python scripts/pin_release.py <tenant>

Reads platform/releases/<tenant>.yaml and asks the tenant repository for its main commit (`git ls-remote`). Then,
per image, by its `source`:
- `ghcr`: the registry's digest of <repository>:sha-<first 12 characters>, the tag the tenant's publish job pushes
  (`docker buildx imagetools inspect`: nothing is pulled);
- an image name (`voice-stt:ci`): from the release's `artifact`, the latest successful run of `artifact.workflow`
  on main for that commit (a push run, or a dispatched one after the push run's artifact expired), downloaded once
  into .cache/artifacts/ (`gh run download`), loaded into Docker, tagged sha-<12> and pushed to the platform registry
  (REGISTRY_PUSH in versions.env, D29); the digest is the registry's own answer for that tag, so the release pins
  what the node will pull.
Writes the commit and the digests into the release file, nothing else. Then: render_tenants.py, and the tests.
"""

import argparse
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache" / "artifacts"
REF = re.compile(r'^(  ref: )"[0-9a-f]{40}"', re.M)  # quoted: an all-digit commit id would read as a number
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
MANIFESTS = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


def run(*args: str, stdin=None) -> str:
    result = subprocess.run(args, capture_output=True, text=True, check=False, stdin=stdin)
    if result.returncode != 0:
        raise SystemExit(f"FAIL {' '.join(args[:3])}: {(result.stderr or result.stdout).strip()[-300:]}")
    return result.stdout.strip()


def versions() -> dict[str, str]:
    lines = (ROOT / "versions.env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def pinned(text: str, ref: str, digests: dict[str, str]) -> str:
    """The release text with the commit and each image's digest replaced, everything else as it was."""
    if len(REF.findall(text)) != 1:
        raise SystemExit('FAIL the release file needs exactly one `  ref: "<commit>"` line')
    text = REF.sub(rf'\g<1>"{ref}"', text)
    lines, image, seen = text.splitlines(keepends=True), None, set()
    in_images = False
    for i, line in enumerate(lines):
        if line.startswith("images:"):
            in_images = True
            continue
        if in_images and line.strip() and not line.startswith(" "):
            in_images = False
        if not in_images:
            continue
        if m := re.match(r"^  ([\w.-]+):\s*$", line):
            image = m[1]
        elif image in digests and re.match(r"^    digest: sha256:[0-9a-f]{64}\s*$", line):
            lines[i] = f"    digest: {digests[image]}\n"
            seen.add(image)
    if seen != set(digests):
        raise SystemExit(f"FAIL no `    digest:` line under images for {sorted(set(digests) - seen)}")
    return "".join(lines)


def ghcr_digest(repository: str, ref: str) -> str:
    image = f"{repository}:sha-{ref[:12]}"
    inspect = ["docker", "buildx", "imagetools", "inspect", image, "--format", "{{.Manifest.Digest}}"]
    result = subprocess.run(inspect, capture_output=True, text=True, check=False)
    digest = result.stdout.strip()
    if result.returncode != 0 or not DIGEST.fullmatch(digest):
        raise SystemExit(f"FAIL no image {image} yet (has the publish job for that commit finished?)")
    return digest


def github_repo(url: str) -> str:
    m = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+?)(\.git)?", url)
    if not m:
        raise SystemExit(f"FAIL {url} is not a GitHub repository URL")
    return m[1]


def artifact_dir(release: dict, ref: str) -> Path:
    """The release's CI artifact for `ref`, downloaded once (gh run download)."""
    repo, artifact = github_repo(release["chart"]["repo"]), release["artifact"]
    target = CACHE / f"{release['tenant']}-{ref[:12]}-{artifact['name']}"
    if target.is_dir() and any(target.glob("*.tar.zst")):
        return target
    runs = run(
        "gh", "run", "list", "-R", repo, "--workflow", artifact["workflow"], "--commit", ref, "--branch", "main",
        "--status", "success", "--json", "databaseId", "--jq", ".[0].databaseId",
    )  # fmt: skip
    if not runs.isdigit():
        raise SystemExit(f"FAIL no successful run of {artifact['workflow']} on main for {ref[:12]} in {repo}")
    target.mkdir(parents=True, exist_ok=True)
    run("gh", "run", "download", runs, "-R", repo, "-n", artifact["name"], "-D", str(target))
    return target


def load_images(folder: Path) -> None:
    """docker load the artifact's zstd archive (decompressed here: the laptop may have no zstd tool)."""
    import zstandard

    (archive,) = sorted(folder.glob("*.tar.zst"))
    with archive.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as stream:
        load = subprocess.Popen(["docker", "load", "-q"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=False)
        while chunk := stream.read(1 << 20):
            load.stdin.write(chunk)
        load.stdin.close()
        if load.wait() != 0:
            raise SystemExit(f"FAIL docker load {archive.name}")


def registry_digest(push: str, name: str, tag: str) -> str:
    """The digest the platform registry serves for name:tag (its Docker-Content-Digest header)."""
    url = f"http://{push}/v2/{name}/manifests/{tag}"
    request = urllib.request.Request(url, method="HEAD", headers={"Accept": MANIFESTS})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - the laptop's own registry
            digest = response.headers.get("Docker-Content-Digest", "")
    except (urllib.error.URLError, OSError) as error:
        raise SystemExit(f"FAIL the platform registry at {push}: {error} (./scripts/registry.sh up)") from None
    if not DIGEST.fullmatch(digest):
        raise SystemExit(f"FAIL the platform registry has no digest for {name}:{tag}")
    return digest


def push_to_registry(release: dict, ref: str) -> dict[str, str]:
    env = versions()
    push, address = env["REGISTRY_PUSH"], env["REGISTRY_ADDRESS"]
    load_images(artifact_dir(release, ref))
    digests = {}
    for name, entry in sorted(release["images"].items()):
        if entry["source"] == "ghcr":
            continue
        if entry["repository"] != f"{address}/{name}":
            raise SystemExit(f"FAIL images.{name}.repository must be {address}/{name} (the platform registry)")
        tag = f"{push}/{name}:sha-{ref[:12]}"
        run("docker", "tag", entry["source"], tag)
        run("docker", "push", "-q", tag)
        digests[name] = registry_digest(push, name, f"sha-{ref[:12]}")
    return digests


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tenant")
    args = parser.parse_args()
    path = ROOT / "platform" / "releases" / f"{args.tenant}.yaml"
    text = path.read_text(encoding="utf-8")
    release = yaml.safe_load(text)
    heads = run("git", "ls-remote", release["chart"]["repo"], "refs/heads/main").split()
    if not heads:
        raise SystemExit(f"FAIL {release['chart']['repo']} has no main branch")
    ref = heads[0]
    digests = {n: ghcr_digest(e["repository"], ref) for n, e in release["images"].items() if e["source"] == "ghcr"}
    if any(e["source"] != "ghcr" for e in release["images"].values()):
        digests |= push_to_registry(release, ref)
    path.write_text(pinned(text, ref, digests), encoding="utf-8")
    print(f"pinned {args.tenant}: chart at {ref[:12]}")
    for name in sorted(digests):
        print(f"       {release['images'][name]['repository']}@{digests[name]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
