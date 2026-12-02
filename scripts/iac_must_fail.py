#!/usr/bin/env python3
"""IaC must fail: break one property of the real plan at a time and require the Conftest gate to deny it (D42).

The input is `terraform show -json` of the whole platform planned against floci-az (infra/envs/local, tenant
services included). The unmodified plan must pass; every mutation must produce at least one `deny`. A mutation whose
target is missing from the plan is STALE (update it together with the Terraform). Stdlib only; needs conftest.
Same shape as Projects 3-5's iac_must_fail.py.

Usage: python3 scripts/iac_must_fail.py <plan.json> [--policy infra/policy] [--list]
"""

import argparse
import copy
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_OTHER = "/subscriptions/x/resourceGroups/rg-x/providers/Microsoft.OperationalInsights/workspaces/law-x"
OWNER = "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"
AKS_RBAC_CLUSTER_ADMIN = "b1ff04bb-8a4e-4dc4-8eb5-8693973ce19b"
NETWORK_CONTRIBUTOR = "4d97b98b-1d4f-4787-a291-c67834d212e7"
SECRETS_OFFICER = "b86a8fe4-44ce-4948-aee5-eccb2c155cd7"
BLOB_DATA_OWNER = "b7e6dc6d-f1e8-4753-8033-0f276bb0955b"


@dataclass(frozen=True)
class Mutation:
    name: str
    target: str  # resource type (its first instance), "<address part>" in angle brackets, or "<plan>"
    apply: Callable[[dict], None]  # changes rc["change"]["after"] (or the whole plan, for "<plan>")


def setter(path: str, value) -> Callable[[dict], None]:
    """Set after[a][b][0][c] for path "a.b.0.c"."""

    def run(after: dict) -> None:
        *parents, last = path.split(".")
        node = after
        for key in parents:
            node = node[int(key)] if key.isdigit() else node[key]
        node[int(last) if last.isdigit() else last] = value

    return run


def several(*changes: Callable[[dict], None]) -> Callable[[dict], None]:
    def run(after: dict) -> None:
        for change in changes:
            change(after)

    return run


def role_to(guid: str) -> Callable[[dict], None]:
    def run(after: dict) -> None:
        after["role_definition_id"] = after["role_definition_id"].rsplit("/", 1)[0] + "/" + guid

    return run


def nsg_rule_from_anywhere(after: dict) -> None:
    after["security_rule"].append(
        {
            "name": "allow-https-anywhere",
            "priority": 200,
            "direction": "Inbound",
            "access": "Allow",
            "protocol": "Tcp",
            "source_port_range": "*",
            "destination_port_range": "443",
            "source_address_prefix": "*",
            "destination_address_prefix": "*",
        }
    )


def nsg_without_deny_all(after: dict) -> None:
    rules = after["security_rule"]
    kept = [r for r in rules if not (r["direction"] == "Inbound" and r["access"] == "Deny")]
    if len(kept) == len(rules):
        raise LookupError("an inbound deny rule")
    after["security_rule"] = kept


def cluster_logs_everything(after: dict) -> None:
    after["enabled_log"] = [{"category": "kube-audit", "category_group": ""}]


def drop(type_: str, address_part: str) -> Callable[[dict], None]:
    def run(plan: dict) -> None:
        before = len(plan["resource_changes"])
        plan["resource_changes"] = [
            rc for rc in plan["resource_changes"] if not (rc["type"] == type_ and address_part in rc["address"])
        ]
        if len(plan["resource_changes"]) == before:
            raise LookupError(f"{type_} in {address_part}")

    return run


def add(address: str, type_: str, after: dict) -> Callable[[dict], None]:
    def run(plan: dict) -> None:
        module, _, _ = address.rpartition(f".{type_}.")
        name = address.rsplit(".", 1)[1]
        plan["resource_changes"].append(
            {
                "address": address,
                "module_address": module,
                "type": type_,
                "name": name,
                "change": {"actions": ["create"], "after": after},
            }
        )

    return run


def rename_workload_role(plan: dict) -> None:
    for rc in plan["resource_changes"]:
        if rc["address"] == 'module.platform.azurerm_role_assignment.workload["voice_openai"]':
            rc["address"] = 'module.platform.azurerm_role_assignment.workload["openai"]'
            return
    raise LookupError('workload["voice_openai"]')


MUTATIONS = [
    # --- the cluster (D36, D38) ---
    Mutation("cluster-local-accounts", "azurerm_kubernetes_cluster", setter("local_account_disabled", False)),
    Mutation(
        "cluster-kubernetes-rbac-only",
        "azurerm_kubernetes_cluster",
        setter("azure_active_directory_role_based_access_control.0.azure_rbac_enabled", False),
    ),
    Mutation("cluster-no-oidc-issuer", "azurerm_kubernetes_cluster", setter("oidc_issuer_enabled", False)),
    Mutation("cluster-no-workload-identity", "azurerm_kubernetes_cluster", setter("workload_identity_enabled", False)),
    Mutation("cluster-policy-add-on", "azurerm_kubernetes_cluster", setter("azure_policy_enabled", True)),
    Mutation(
        "cluster-keda-add-on",
        "azurerm_kubernetes_cluster",
        setter("workload_autoscaler_profile", [{"keda_enabled": True, "vertical_pod_autoscaler_enabled": False}]),
    ),
    Mutation(
        "cluster-no-secret-rotation",
        "azurerm_kubernetes_cluster",
        setter("key_vault_secrets_provider.0.secret_rotation_enabled", False),
    ),
    Mutation(
        "cluster-api-from-anywhere",
        "azurerm_kubernetes_cluster",
        setter("api_server_access_profile.0.authorized_ip_ranges", ["0.0.0.0/0"]),
    ),
    Mutation(
        "cluster-api-unrestricted",
        "azurerm_kubernetes_cluster",
        setter("api_server_access_profile.0.authorized_ip_ranges", []),
    ),
    Mutation("cluster-floating-version", "azurerm_kubernetes_cluster", setter("kubernetes_version", None)),
    Mutation("cluster-localdns-version", "azurerm_kubernetes_cluster", setter("kubernetes_version", "1.37")),
    Mutation("cluster-calico", "azurerm_kubernetes_cluster", setter("network_profile.0.network_policy", "calico")),
    Mutation(
        "cluster-no-fqdn-filtering",
        "azurerm_kubernetes_cluster",
        setter("network_profile.0.advanced_networking.0.security_enabled", False),
    ),
    Mutation("cluster-system-identity", "azurerm_kubernetes_cluster", setter("identity.0.type", "SystemAssigned")),
    Mutation(
        "cluster-big-node", "azurerm_kubernetes_cluster", setter("default_node_pool.0.vm_size", "Standard_D32s_v5")
    ),
    Mutation(
        "cluster-autoscaler", "azurerm_kubernetes_cluster", setter("default_node_pool.0.auto_scaling_enabled", True)
    ),
    Mutation(
        "cluster-second-pool",
        "<plan>",
        add(
            "module.platform.module.cluster.azurerm_kubernetes_cluster_node_pool.user",
            "azurerm_kubernetes_cluster_node_pool",
            {"vm_size": "Standard_F8als_v6", "node_count": 1},
        ),
    ),
    # --- the spoke (D37) ---
    Mutation("peering-forwarded-traffic", "<spoke_to_hub>", setter("allow_forwarded_traffic", True)),
    Mutation("peering-gateway-transit", "<hub_to_spoke>", setter("allow_gateway_transit", True)),
    Mutation(
        "public-ip",
        "<plan>",
        add("module.platform.azurerm_public_ip.extra", "azurerm_public_ip", {"sku": "Standard"}),
    ),
    Mutation(
        "dns-auto-registration",
        "azurerm_private_dns_zone_virtual_network_link",
        setter("registration_enabled", True),
    ),
    Mutation("pe-subnet-nsg-ignored", "<azurerm_subnet.pe>", setter("private_endpoint_network_policies", "Disabled")),
    Mutation("nsg-open-inbound", "azurerm_network_security_group", nsg_rule_from_anywhere),
    Mutation("nsg-no-deny-all", "azurerm_network_security_group", nsg_without_deny_all),
    # --- private only, Entra ID only (D39, D40, D41) ---
    Mutation("servicebus-public", "azurerm_servicebus_namespace", setter("public_network_access_enabled", True)),
    Mutation("cosmos-public", "azurerm_cosmosdb_account", setter("public_network_access_enabled", True)),
    Mutation("openai-public", "azurerm_cognitive_account", setter("public_network_access_enabled", True)),
    Mutation(
        "storage-public",
        "<storage_triage[0].azurerm_storage_account>",
        several(setter("public_network_access_enabled", True), setter("network_rules.0.default_action", "Allow")),
    ),
    Mutation(
        "storage-ip-rule",
        "<storage_meetings[0].azurerm_storage_account>",
        setter("network_rules.0.ip_rules", ["198.51.100.7"]),
    ),
    Mutation("registry-open", "azurerm_container_registry", setter("network_rule_set.0.default_action", "Allow")),
    Mutation(
        "registry-wide-range",
        "azurerm_container_registry",
        setter("network_rule_set.0.ip_rule", [{"action": "Allow", "ip_range": "203.0.0.0/16"}]),
    ),
    # D48: the operator's ranges are an ISP's blocks at most (/17); a /16 is refused everywhere they are used
    Mutation(
        "cluster-wide-range",
        "azurerm_kubernetes_cluster",
        setter("api_server_access_profile.0.authorized_ip_ranges", ["203.0.0.0/16"]),
    ),
    Mutation("vault-wide-range", "azurerm_key_vault", setter("network_acls.0.ip_rules", ["203.0.0.0/16"])),
    Mutation("vault-trusted-services", "azurerm_key_vault", setter("network_acls.0.bypass", "AzureServices")),
    Mutation("vault-from-anywhere", "azurerm_key_vault", setter("network_acls.0.ip_rules", ["0.0.0.0/0"])),
    Mutation("servicebus-sas", "azurerm_servicebus_namespace", setter("local_auth_enabled", True)),
    Mutation("cosmos-keys", "azurerm_cosmosdb_account", setter("local_authentication_enabled", True)),
    Mutation("storage-shared-key", "azurerm_storage_account", setter("shared_access_key_enabled", True)),
    Mutation("openai-api-keys", "azurerm_cognitive_account", setter("local_auth_enabled", True)),
    Mutation("registry-admin-user", "azurerm_container_registry", setter("admin_enabled", True)),
    Mutation("registry-anonymous-pull", "azurerm_container_registry", setter("anonymous_pull_enabled", True)),
    Mutation("vault-access-policies", "azurerm_key_vault", setter("rbac_authorization_enabled", False)),
    Mutation("vault-no-purge-protection", "azurerm_key_vault", setter("purge_protection_enabled", False)),
    Mutation("storage-public-blobs", "azurerm_storage_account", setter("allow_nested_items_to_be_public", True)),
    Mutation("storage-old-tls", "azurerm_storage_account", setter("min_tls_version", "TLS1_0")),
    Mutation("cosmos-old-tls", "azurerm_cosmosdb_account", setter("minimal_tls_version", "Tls")),
    Mutation(
        "cosmos-no-endpoint", "<plan>", drop("azurerm_private_endpoint", ".module.cosmos_meetings[0].module.endpoint")
    ),
    Mutation(
        "queue-no-endpoint",
        "<plan>",
        drop("azurerm_private_endpoint", '.module.storage_meetings[0].module.endpoint["queue"]'),
    ),
    Mutation("servicebus-two-units", "azurerm_servicebus_namespace", setter("capacity", 2)),
    Mutation("servicebus-standard", "azurerm_servicebus_namespace", setter("sku", "Standard")),
    Mutation(
        "openai-provisioned-throughput",
        "azurerm_cognitive_deployment",
        setter("sku.0.name", "GlobalProvisionedManaged"),
    ),
    Mutation("registry-basic", "azurerm_container_registry", setter("sku", "Basic")),
    # --- who may do what (D38, D41) ---
    Mutation("role-owner", "azurerm_role_assignment", role_to(OWNER)),
    Mutation("role-to-group", "<kubelet_pull>", setter("principal_type", "Group")),
    Mutation("operator-blob-owner", '<operator_vault["triage"]>', role_to(BLOB_DATA_OWNER)),
    Mutation("workload-secrets-officer", '<workload["triage_vault"]>', role_to(SECRETS_OFFICER)),
    Mutation("network-contributor-elsewhere", "<kubelet_pull>", role_to(NETWORK_CONTRIBUTOR)),
    Mutation("cluster-admin-for-a-tenant", '<workload["voice_openai"]>', role_to(AKS_RBAC_CLUSTER_ADMIN)),
    Mutation("workload-role-unnamed", "<plan>", rename_workload_role),
    Mutation(
        "identity-for-default-account",
        '<azurerm_federated_identity_credential.workload["voice"]>',
        setter("subject", "system:serviceaccount:voice:default"),
    ),
    Mutation(
        "identity-in-another-namespace",
        '<azurerm_federated_identity_credential.workload["triage"]>',
        setter("subject", "system:serviceaccount:meetings:triage"),
    ),
    Mutation(
        "identity-other-audience",
        "azurerm_federated_identity_credential",
        setter("audience", ["api://AzureADTokenExchange", "https://example.org"]),
    ),
    # --- diagnostics (D42) ---
    Mutation(
        "diagnostics-other-workspace",
        "azurerm_monitor_diagnostic_setting",
        setter("log_analytics_workspace_id", WORKSPACE_OTHER),
    ),
    Mutation("diagnostics-missing", "<plan>", drop("azurerm_monitor_diagnostic_setting", ".module.openai[0].")),
    Mutation("cluster-full-audit-log", "<module.cluster.azurerm_monitor_diagnostic_setting>", cluster_logs_everything),
]


def conftest(plan: dict, policy: Path) -> tuple[int, str]:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(plan, fh)
    try:
        proc = subprocess.run(
            ["conftest", "test", "--no-color", "--policy", str(policy), fh.name],
            capture_output=True,
            text=True,
            timeout=120,
        )
    finally:
        Path(fh.name).unlink()
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    fails = [line.split(" - main - ", 1)[-1] for line in lines if line.startswith("FAIL")]
    if fails:
        return proc.returncode, fails[0]
    return proc.returncode, lines[-1] if lines else proc.stderr.strip()[-200:]


def mutate(plan: dict, m: Mutation) -> dict:
    out = copy.deepcopy(plan)
    if m.target == "<plan>":
        m.apply(out)
        return out
    by_address = m.target.startswith("<")
    for rc in out["resource_changes"]:
        hit = m.target.strip("<>") in rc["address"] if by_address else rc["type"] == m.target
        if hit and rc["change"]["after"] is not None:
            m.apply(rc["change"]["after"])
            return out
    raise LookupError(m.target)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path, nargs="?")
    parser.add_argument("--policy", type=Path, default=ROOT / "infra" / "policy")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    if args.list or not args.plan:
        for m in MUTATIONS:
            print(f"{m.name:32} {m.target}")
        return 0 if args.list else 2

    plan = json.loads(args.plan.read_text())
    code, summary = conftest(plan, args.policy)
    if code != 0:
        print(f"ERROR    baseline: the unmodified plan fails the gate ({summary})")
        return 1
    print(f"OK       baseline: {summary}")

    problems = 0
    for m in MUTATIONS:
        try:
            mutated = mutate(plan, m)
        except (LookupError, KeyError, IndexError) as exc:
            print(f"STALE    {m.name:32} {exc} not in the plan; update the mutation")
            problems += 1
            continue
        code, summary = conftest(mutated, args.policy)
        if code != 0:
            print(f"DENIED   {m.name:32} {summary}")
        else:
            print(f"ALLOWED  {m.name:32} the gate passed it: add or fix a policy rule")
            problems += 1
    print(f"{len(MUTATIONS) - problems}/{len(MUTATIONS)} mutations denied")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
