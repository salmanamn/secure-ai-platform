"""Render each tenant release (D25): the tenant's own chart at a pinned commit, with the platform's values.

uv run python scripts/render_tenants.py            write platform/rendered/<tenant>.yaml
uv run python scripts/render_tenants.py --check    exit 1 if a rendered file is not what the release gives
uv run python scripts/render_tenants.py --images T print release T's images, one <repository>@<digest> per line

A release is platform/releases/<tenant>.yaml: the chart's repository, commit and path, every image it runs by
digest (D30), and the values. Each image's `set` puts its repository or digest into the values the chart reads. The
chart is fetched at exactly that commit into .cache/tenants/ (git, by commit id), rendered with `helm template
<tenant> -n <tenant> --skip-tests` at the Helm version in versions.env (a chart's test hooks are the tenant's CI's;
applied with kubectl they would just run), and written with a header naming what it came from. Rendered files are
committed: the unit tests run every Gatekeeper rule over them, and `platform.sh tenant <name>` applies them.
"""

import argparse
import copy
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / "platform" / "releases"
OUT = ROOT / "platform" / "rendered"
CACHE = ROOT / ".cache" / "tenants"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
UNPINNED = "sha256:" + "0" * 64
FIELDS = {"repository", "digest"}


def versions() -> dict[str, str]:
    lines = (ROOT / "versions.env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def load_releases() -> dict[str, dict]:
    return {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted(RELEASES.glob("*.yaml"))}


def problems(name: str, release: dict) -> list[str]:
    found = []
    if release.get("tenant") != name:
        found.append(f"{name}: tenant is {release.get('tenant')!r}, the file is {name}.yaml")
    if not COMMIT.match(str(release["chart"]["ref"])) or release["chart"]["ref"] == "0" * 40:
        found.append(f"{name}: chart.ref must be a full commit id (40 hex), not a branch or tag: pin_release.py")
    images = release.get("images") or {}
    if not images:
        found.append(f"{name}: a release lists every image it runs under images")
    for image, entry in images.items():
        digest = str(entry.get("digest"))
        if not DIGEST.match(digest):
            found.append(f"{name}: images.{image}.digest must be sha256:<64 hex>")
        elif digest == UNPINNED:
            found.append(f"{name}: images.{image} is not pinned yet: uv run python scripts/pin_release.py {name}")
        if not set((entry.get("set") or {}).values()) or not set(entry["set"].values()) <= FIELDS:
            found.append(f"{name}: images.{image}.set must map chart values to repository or digest")
        if entry.get("source") != "ghcr" and not release.get("artifact"):
            found.append(f"{name}: images.{image} comes from a CI artifact, and the release names none")
    return found


def image_refs(release: dict) -> list[str]:
    """Every image the release runs, <repository>@<digest>, in name order."""
    return [f"{e['repository']}@{e['digest']}" for _, e in sorted(release["images"].items())]


def chart_values(release: dict) -> dict:
    """The release's values with each image's repository and digest set where its `set` says (D30)."""
    values = copy.deepcopy(release.get("values") or {})
    for entry in release["images"].values():
        for path, field in entry["set"].items():
            *parents, last = path.split(".")
            node = values
            for key in parents:
                node = node.setdefault(key, {})
            node[last] = entry[field]
    return values


def run(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"FAIL {' '.join(args[:3])}: {(result.stderr or result.stdout).strip()[-300:]}")
    return result.stdout


def chart_at(release: dict) -> Path:
    """The chart directory at the pinned commit (fetched once; the cache is keyed by the commit)."""
    ref = release["chart"]["ref"]
    work = CACHE / f"{release['tenant']}-{ref[:12]}"
    if not (work / ".git").is_dir() or run("git", "rev-parse", "HEAD", cwd=work).strip() != ref:
        work.mkdir(parents=True, exist_ok=True)
        run("git", "init", "-q", cwd=work)
        run("git", "fetch", "-q", "--depth", "1", release["chart"]["repo"], ref, cwd=work)
        run("git", "checkout", "-q", "--detach", "FETCH_HEAD", cwd=work)
    return work / release["chart"]["path"]


def helm_version() -> str:
    return run("helm", "version", "--short").strip().split("+")[0]


def render(release: dict) -> str:
    wanted = versions()["HELM_VERSION"]
    if (have := helm_version()) != wanted:
        raise SystemExit(f"FAIL helm {have}: renders are made with helm {wanted} (versions.env), or they drift")
    tenant = release["tenant"]
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", encoding="utf-8") as values:
        yaml.safe_dump(chart_values(release), values, sort_keys=False)
        values.flush()
        chart = str(chart_at(release))
        body = run("helm", "template", tenant, chart, "--namespace", tenant, "-f", values.name, "--skip-tests")
    chart = release["chart"]
    lines = [
        f"# Generated by scripts/render_tenants.py from platform/releases/{tenant}.yaml: don't edit by hand.",
        f"# chart: {chart['repo']} {chart['path']} at {chart['ref']}",
        *(f"# image: {ref}" for ref in image_refs(release)),
        f"# helm: {wanted}",
    ]
    return "\n".join(lines) + "\n" + body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="compare with the rendered files, write nothing")
    parser.add_argument("--images", metavar="TENANT", help="print a release's image references and exit")
    args = parser.parse_args()
    releases = load_releases()
    if args.images:
        print("\n".join(image_refs(releases[args.images])))
        return 0
    errors = [p for name, release in releases.items() for p in problems(name, release)]
    for error in errors:
        print(f"FAIL {error}")
    if errors:
        return 1
    files = {OUT / f"{name}.yaml": render(release) for name, release in releases.items()}
    stale = [p for p, text in files.items() if not p.is_file() or p.read_text(encoding="utf-8") != text]
    extra = sorted(set(OUT.glob("*.yaml")) - set(files)) if OUT.is_dir() else []
    if args.check:
        for path in stale:
            print(f"FAIL {path.relative_to(ROOT)} is stale: run uv run python scripts/render_tenants.py")
        for path in extra:
            print(f"FAIL {path.relative_to(ROOT)} has no release in platform/releases: delete it")
        if stale or extra:
            return 1
        print(f"OK   {len(files)} tenant release(s) rendered as committed")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    for path in extra:
        path.unlink()
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
        kinds = len(re.findall(r"^kind: ", text, re.M))
        print(f"wrote {path.relative_to(ROOT)}: {kinds} objects")
    return 0


if __name__ == "__main__":
    sys.exit(main())
