"""Render each tenant release (D25): the tenant's own chart at a pinned commit, with the platform's values.

uv run python scripts/render_tenants.py            write platform/rendered/<tenant>.yaml
uv run python scripts/render_tenants.py --check    exit 1 if a rendered file is not what the release gives
uv run python scripts/render_tenants.py --images T print release T's images, one <repository>@<digest> per line
uv run python scripts/render_tenants.py --images T --aks   the same for its AKS release
uv run python scripts/render_tenants.py --vault-names T    the vault secrets T's AKS release reads (its key files and
                                                            secret settings, . and _ written as -), for aks.sh keys

AKS (D47): platform/releases/aks/<tenant>.yaml is an overlay on the release: its `values` are merged over the
release's (maps deep, lists replaced; the top-level keys listed in `replace` replaced whole), its `images` change a
listed image's repository (ACR), and `add_images` adds images only AKS runs (`set` may also use `ref`:
<repository>@<digest>). The laptop's `secrets` and `lab` don't apply. It renders to platform/rendered/aks/<tenant>.yaml
with the stack's names as placeholders (scripts/aks_stack.py), which scripts/aks.sh fills before applying.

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

import aks_stack
import yaml

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / "platform" / "releases"
OUT = ROOT / "platform" / "rendered"
AKS_RELEASES = RELEASES / "aks"
AKS_OUT = OUT / "aks"
OVERLAY_KEYS = {"tenant", "replace", "images", "add_images", "values"}
CACHE = ROOT / ".cache" / "tenants"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
UNPINNED = "sha256:" + "0" * 64
FIELDS = {"repository", "digest", "ref"}


def versions() -> dict[str, str]:
    lines = (ROOT / "versions.env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def load_releases() -> dict[str, dict]:
    return {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted(RELEASES.glob("*.yaml"))}


def load_overlays() -> dict[str, dict]:
    return {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted(AKS_RELEASES.glob("*.yaml"))}


def merge(base: dict, top: dict) -> dict:
    """Maps merged key by key, anything else (lists, scalars) replaced by the top's."""
    out = copy.deepcopy(base)
    for key, value in top.items():
        out[key] = merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return copy.deepcopy(out)


def aks_release(release: dict, overlay: dict) -> dict:
    """The release as it runs on AKS: the overlay's values over the release's, its images' repositories, the images
    only AKS runs; no laptop secrets or lab addresses."""
    values = copy.deepcopy(release.get("values") or {})
    for key in overlay.get("replace") or []:
        values.pop(key, None)
    images = copy.deepcopy(release["images"])
    for name, change in (overlay.get("images") or {}).items():
        images[name].update(change)
    images.update(copy.deepcopy(overlay.get("add_images") or {}))
    out = {k: v for k, v in copy.deepcopy(release).items() if k not in ("secrets", "lab")}
    return out | {"values": merge(values, overlay.get("values") or {}), "images": images, "target": "aks"}


def overlay_problems(name: str, overlay: dict, releases: dict[str, dict]) -> list[str]:
    found = []
    if overlay.get("tenant") != name or name not in releases:
        found.append(f"aks/{name}: tenant is {overlay.get('tenant')!r}; it must be {name} and have a release")
        return found
    if extra := set(overlay) - OVERLAY_KEYS:
        found.append(f"aks/{name}: unknown keys {sorted(extra)}")
    for image, change in (overlay.get("images") or {}).items():
        if image not in releases[name]["images"] or set(change) != {"repository"}:
            found.append(f"aks/{name}: images.{image} may only change the repository of an image the release lists")
    for key in overlay.get("replace") or []:
        if key not in (overlay.get("values") or {}):
            found.append(f"aks/{name}: `replace` lists {key}, which its values leave out")
    if bad := aks_stack.unknown(yaml.safe_dump(overlay)):
        found.append(f"aks/{name}: unknown placeholder(s) {bad}")
    return found + problems(name, aks_release(releases[name], overlay))


def vault_name(name: str) -> str:
    """A key file or setting as a Key Vault secret name (letters, digits, dashes): the tenants' charts do the same
    (ticket-triage-agent D32, meeting-summarizer D58)."""
    return re.sub(r"[._]", "-", name)


def vault_names(values: dict) -> list[str]:
    azure = values.get("azure") or {}
    if not azure.get("enabled") or not (azure.get("keyVault") or {}).get("name"):
        return []
    wanted = list(azure["keyVault"].get("keyFiles") or []) + list(
        (values.get("secretSettings") or {}).get("keys") or []
    )
    return [vault_name(n) for n in wanted]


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
        elif digest == UNPINNED and release.get("target") == "aks":
            found.append(f"aks/{name}: images.{image} is not pinned yet: write its digest into the AKS overlay")
        elif digest == UNPINNED:
            found.append(f"{name}: images.{image} is not pinned yet: uv run python scripts/pin_release.py {name}")
        if not set((entry.get("set") or {}).values()) or not set(entry["set"].values()) <= FIELDS:
            found.append(f"{name}: images.{image}.set must map chart values to repository or digest")
        public = str(entry.get("source", "")).startswith("docker.io/")  # a public image copied by digest (AKS)
        if entry.get("source") != "ghcr" and not public and not release.get("artifact"):
            found.append(f"{name}: images.{image} comes from a CI artifact, and the release names none")
    return found


def image_ref(entry: dict) -> str:
    return f"{entry['repository']}@{entry['digest']}"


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
            node[last] = image_ref(entry) if field == "ref" else entry[field]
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
    source = f"platform/releases/aks/{tenant}.yaml over platform/releases/{tenant}.yaml"
    if release.get("target") != "aks":
        source = f"platform/releases/{tenant}.yaml"
    lines = [
        f"# Generated by scripts/render_tenants.py from {source}: don't edit by hand.",
        f"# chart: {chart['repo']} {chart['path']} at {chart['ref']}",
        *(f"# image: {ref}" for ref in image_refs(release)),
        f"# helm: {wanted}",
    ]
    return "\n".join(lines) + "\n" + body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="compare with the rendered files, write nothing")
    parser.add_argument("--images", metavar="TENANT", help="print a release's image references and exit")
    parser.add_argument("--aks", action="store_true", help="with --images: the tenant's AKS release")
    parser.add_argument("--vault-names", metavar="TENANT", help="print the vault secrets its AKS release reads")
    args = parser.parse_args()
    releases = load_releases()
    overlays = load_overlays()
    if args.vault_names:
        values = aks_release(releases[args.vault_names], overlays[args.vault_names])["values"]
        print("\n".join(vault_names(values)))
        return 0
    if args.images:
        release = releases[args.images]
        if args.aks:
            release = aks_release(release, overlays[args.images])
        print("\n".join(image_refs(release)))
        return 0
    errors = [p for name, release in releases.items() for p in problems(name, release)]
    errors += [p for name, overlay in overlays.items() for p in overlay_problems(name, overlay, releases)]
    for error in errors:
        print(f"FAIL {error}")
    if errors:
        return 1
    files = {OUT / f"{name}.yaml": render(release) for name, release in releases.items()}
    files |= {AKS_OUT / f"{n}.yaml": render(aks_release(releases[n], o)) for n, o in overlays.items()}
    stale = [p for p, text in files.items() if not p.is_file() or p.read_text(encoding="utf-8") != text]
    on_disk = set(OUT.glob("*.yaml")) | set(AKS_OUT.glob("*.yaml")) if OUT.is_dir() else set()
    extra = sorted(on_disk - set(files))
    if args.check:
        for path in stale:
            print(f"FAIL {path.relative_to(ROOT)} is stale: run uv run python scripts/render_tenants.py")
        for path in extra:
            print(f"FAIL {path.relative_to(ROOT)} has no release in platform/releases: delete it")
        if stale or extra:
            return 1
        print(f"OK   {len(files)} tenant release(s) rendered as committed")
        return 0
    AKS_OUT.mkdir(parents=True, exist_ok=True)
    for path in extra:
        path.unlink()
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
        kinds = len(re.findall(r"^kind: ", text, re.M))
        print(f"wrote {path.relative_to(ROOT)}: {kinds} objects")
    return 0


if __name__ == "__main__":
    sys.exit(main())
