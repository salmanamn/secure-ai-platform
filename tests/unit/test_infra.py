"""The Terraform and the rest of the platform agree (D42): tenants, Kubernetes version, queue names, roles.

Terraform can't run here, and the plan doesn't carry these as plain values everywhere, so the tests read the .tf
files' few literal lines that the laptop cluster, the releases and the Conftest gate also depend on.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
MODULES = ROOT / "infra" / "modules"


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def block(rel: str, header: str) -> str:
    """One top-level block of a .tf file, from its header to its closing brace."""
    return read(rel).split(header, 1)[1].split("\n}\n", 1)[0]


def test_the_registry_s_diagnostics_set_no_destination_type():
    """A registry's logs only go to resource-specific tables; Azure keeps no destination type for it, so setting one
    was a change on every plan (D50)."""
    setting = block("infra/modules/registry/main.tf", 'resource "azurerm_monitor_diagnostic_setting" "registry"')
    assert "log_analytics_destination_type =" not in setting
    assert 'category_group = "allLogs"' in setting


def test_the_vector_container_s_deployment_is_named_by_its_content():
    """ARM's read-back of the template and parameters is ignored; a real change renames, so replaces, the deployment
    (D50)."""
    text = read("infra/modules/cosmos/main.tf")
    deployment = block(
        "infra/modules/cosmos/main.tf", 'resource "azurerm_resource_group_template_deployment" "vector_container"'
    )
    assert 'name                = "cosmos-${var.vector_container}-container-${local.vector_hash}"' in deployment
    assert "template_content    = local.vector_template" in deployment
    assert "parameters_content  = local.vector_parameters" in deployment
    assert "ignore_changes = [template_content, parameters_content]" in deployment
    assert 'sha256("${local.vector_template}${local.vector_parameters}")' in text
    assert 'file("${path.module}/knowledge-container.json")' in text


def test_terraform_tenants_are_the_platforms():
    tenants_tf = read("infra/modules/platform/tenants.tf")
    in_terraform = re.findall(r"^\s+(\w+)\s+= \{ vault = (?:true|false) \}", tenants_tf, re.MULTILINE)
    in_spec = [t["name"] for t in yaml.safe_load(read("platform/tenants.yaml"))["tenants"]]
    assert in_terraform == in_spec


def test_kubernetes_minor_is_the_laptops():
    laptop = re.search(r"^KUBERNETES_VERSION=v(1\.\d+)\.\d+$", read("versions.env"), re.MULTILINE).group(1)
    for rel in ("infra/modules/cluster/variables.tf", "infra/modules/platform/variables.tf"):
        block = re.search(r'variable "kubernetes_version" \{(.*?)\n\}', read(rel), re.DOTALL).group(1)
        assert re.search(r'default\s+= "([0-9.]+)"', block).group(1) == laptop, rel


def test_queue_names_are_the_releases():
    tenants_tf = read("infra/modules/platform/tenants.tf")
    triage = re.search(r'triage_queue\s+= "([^"]+)"', tenants_tf).group(1)
    meetings = re.search(r'meetings_queue\s+= "([^"]+)"', tenants_tf).group(1)
    assert f'TICKETS_QUEUE: "{triage}"' in read("platform/rendered/triage.yaml")
    assert f"queueName: {meetings}" in read("platform/rendered/meetings.yaml")


def test_every_role_terraform_assigns_is_one_the_gate_allows():
    guid = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    assigned = set()
    for path in MODULES.rglob("*.tf"):
        assigned |= set(re.findall(rf"roleDefinitions/({guid})", path.read_text(encoding="utf-8")))
        assigned |= set(re.findall(rf'^\s+\w+\s+= "({guid})"$', path.read_text(encoding="utf-8"), re.MULTILINE))
    allowed = set(re.findall(rf'"({guid})": "', read("infra/policy/identity.rego")))
    assert assigned, "no role ids found"
    assert assigned <= allowed, sorted(assigned - allowed)


def test_endpoint_subresources_are_the_modules():
    used = set(re.findall(r'subresource\s+= "(\w+)"', "".join(p.read_text() for p in MODULES.rglob("*.tf"))))
    used |= {"blob", "queue"}  # the storage module passes each.value
    allowed = set(
        re.findall(
            r'"(\w+)"', re.search(r"contains\(\[(.*?)\]", read("infra/modules/private_endpoint/variables.tf")).group(1)
        )
    )
    assert used == allowed


def test_ci_runs_the_composes_floci_az():
    image = re.search(r"image: (floci/floci-az:\S+)", read("docker-compose.yml")).group(1)
    assert f"image: {image}" in read(".github/workflows/ci.yml")
    assert "@sha256:" in image


def test_ci_terraform_is_versions_env():
    pinned = re.search(r"^TERRAFORM_VERSION=(\S+)$", read("versions.env"), re.MULTILINE).group(1)
    assert f'TF_VERSION: "{pinned}"' in read(".github/workflows/ci.yml")
    assert f'TF_VERSION: "{pinned}"' in read(".github/workflows/deploy.yml")


def test_tenants_reach_the_endpoints_subnet_terraform_makes():
    """D47: triage and meetings reach their private endpoints in snet-pe by address; voice reaches Azure OpenAI by
    name only. The range is cidrsubnet(address_space, 4, 4) in infra/modules/network."""
    import ipaddress

    network = (ROOT / "infra/modules/network/main.tf").read_text(encoding="utf-8")
    assert "address_prefixes                  = [cidrsubnet(var.address_space, 4, 4)]" in network
    variables = (ROOT / "infra/modules/platform/variables.tf").read_text(encoding="utf-8")
    space = re.search(r'variable "address_space" \{[^}]*default = "([^"]+)"', variables).group(1)
    subnet = str(list(ipaddress.ip_network(space).subnets(new_prefix=ipaddress.ip_network(space).prefixlen + 4))[4])
    constraint = yaml.safe_load(
        (ROOT / "policy/gatekeeper/rules/tenant-network-policy/constraint.yaml").read_text(encoding="utf-8")
    )
    cidrs = constraint["spec"]["parameters"]["egressCIDRs"]
    assert subnet in cidrs["triage"] and subnet in cidrs["meetings"]
    assert "voice" not in cidrs
