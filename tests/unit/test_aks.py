"""The platform's AKS differences (D45), checked on the committed files: run command's namespace is a platform
namespace, Gatekeeper's AKS values, the registry added to platform-allowed-images, and clean evidence."""

import re
from pathlib import Path

import build_policy
import check_tenancy
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
RULES = build_policy.load_rules()
ACR = "craiplatazureab12c.azurecr.io/"


def allowed_images() -> dict:
    return next(r for r in RULES if r.kind == "K8sPlatformAllowedImages").constraint


def test_aks_command_is_a_platform_namespace_in_every_constraint():
    """AKS starts run command's pods in aks-command: no constraint may judge them (Microsoft's own advice for
    Gatekeeper), and the namespace itself must be admitted when AKS creates it."""
    for rule in RULES:
        match = rule.constraint["spec"].get("match", {})
        params = rule.constraint["spec"].get("parameters", {})
        assert "aks-command" in match.get("excludedNamespaces", []) + params.get("platformNamespaces", []), (
            rule.directory.name
        )
    namespace_cases = {c.name for r in RULES if r.kind == "K8sPlatformTenantNamespace" for c in r.cases}
    assert "allowed-aks-command" in namespace_cases


def test_aks_command_is_not_skipped_by_the_webhook():
    """Only kube-system and keda are skipped outright (D10, D22): run command fails closed with the tenants."""
    values = yaml.safe_load((ROOT / "platform/gatekeeper/values.yaml").read_text(encoding="utf-8"))
    assert values["controllerManager"]["exemptNamespaces"] == ["kube-system", "keda"]


def test_gatekeeper_aks_values():
    """Two controllers on the one node and a budget that keeps one: a restart never closes admission (D45)."""
    values = yaml.safe_load((ROOT / "platform/gatekeeper/values-aks.yaml").read_text(encoding="utf-8"))
    assert set(values) == {"replicas", "pdb"}
    assert values["replicas"] == 2
    assert values["pdb"] == {"controllerManager": {"minAvailable": 1}}
    assert values["replicas"] > values["pdb"]["controllerManager"]["minAvailable"]
    script = (ROOT / "scripts/platform.sh").read_text(encoding="utf-8")
    assert "values+=(-f platform/gatekeeper/values-aks.yaml)" in script


def test_registry_added_digest_only():
    constraint = allowed_images()
    added = build_policy.with_registry(constraint, ACR)
    assert added["spec"]["parameters"]["registries"] == [*constraint["spec"]["parameters"]["registries"], ACR]
    assert added["spec"]["parameters"]["digestOnly"] == [*constraint["spec"]["parameters"]["digestOnly"], ACR]
    assert ACR not in constraint["spec"]["parameters"]["registries"]  # the committed constraint is untouched
    assert added["spec"]["match"] == constraint["spec"]["match"]


@pytest.mark.parametrize("prefix", ["craiplatazureab12c.azurecr.io", "https://x.azurecr.io/", "X.azurecr.io/", "/"])
def test_registry_prefix_refused(prefix):
    with pytest.raises(ValueError, match="not a registry prefix"):
        build_policy.with_registry(allowed_images(), prefix)


def test_registry_twice_refused():
    with pytest.raises(ValueError, match="already allowed"):
        build_policy.with_registry(allowed_images(), "mcr.microsoft.com/")


def test_registry_only_for_the_images_constraint():
    other = next(r for r in RULES if r.kind != "K8sPlatformAllowedImages").constraint
    with pytest.raises(ValueError, match="not the allowed-images constraint"):
        build_policy.with_registry(other, ACR)


def test_aks_registry_check_uses_the_tenancy_probe_image():
    script = (ROOT / "scripts/aks.sh").read_text(encoding="utf-8")
    assert f"PROBE_IMAGE={check_tenancy.PROBE_IMAGE}\n" in script


@pytest.mark.parametrize("path", sorted((ROOT / "docs/evidence").glob("*.txt")), ids=lambda p: p.name)
def test_evidence_is_clean(path):
    """No terminal escape sequences (M5's plan evidence had VS Code's) and no `@` (names, image digests)."""
    text = path.read_text(encoding="utf-8")
    assert "\x1b" not in text and "\a" not in text
    assert "@" not in text
    assert not re.search(r"craiplatazure[a-z0-9]{5}", text)  # the registry's random name stays out
