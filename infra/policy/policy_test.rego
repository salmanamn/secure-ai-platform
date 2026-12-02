# Run: conftest verify --policy infra/policy/
# A minimal plan with one compliant resource of each kind passes; each test breaks one property. The same rules
# run on the real plan in CI (iac-plan), where scripts/iac_must_fail.py breaks them again, 65 ways.
package main

import rego.v1

ws := "/subscriptions/s/resourceGroups/rg-slz-platform/providers/Microsoft.OperationalInsights/workspaces/log-slz-platform"

role(guid) := sprintf("/subscriptions/s/providers/Microsoft.Authorization/roleDefinitions/%s", [guid])

rc(module, type, name, after) := {
	"address": sprintf("%s.%s.%s", [module, type, name]),
	"module_address": module,
	"type": type,
	"name": name,
	"change": {"actions": ["create"], "after": after},
}

pe(module, sub) := rc(sprintf("%s.module.endpoint", [module]), "azurerm_private_endpoint", "this", {"private_service_connection": [{"subresource_names": [sub]}]})

diag(module) := rc(module, "azurerm_monitor_diagnostic_setting", "d", {"log_analytics_workspace_id": ws, "enabled_log": [{"category": "", "category_group": "allLogs"}]})

cluster := {
	"local_account_disabled": true,
	"azure_active_directory_role_based_access_control": [{"azure_rbac_enabled": true}],
	"oidc_issuer_enabled": true,
	"workload_identity_enabled": true,
	"azure_policy_enabled": false,
	"workload_autoscaler_profile": [],
	"key_vault_secrets_provider": [{"secret_rotation_enabled": true}],
	"api_server_access_profile": [{"authorized_ip_ranges": ["203.0.113.10/32"]}],
	"kubernetes_version": "1.36",
	"identity": [{"type": "UserAssigned"}],
	"sku_tier": "Free",
	"default_node_pool": [{"vm_size": "Standard_F8als_v6", "node_count": 1, "auto_scaling_enabled": false}],
	"network_profile": [{"network_policy": "cilium", "advanced_networking": [{"security_enabled": true}]}],
}

m := "module.platform"

good_resources := [
	# 0-1: the cluster and its log
	rc(sprintf("%s.module.cluster", [m]), "azurerm_kubernetes_cluster", "this", cluster),
	rc(sprintf("%s.module.cluster", [m]), "azurerm_monitor_diagnostic_setting", "cluster", {"log_analytics_workspace_id": ws, "enabled_log": [{"category": "kube-audit-admin"}, {"category": "guard"}]}),
	# 2-5: the spoke
	rc(sprintf("%s.module.network", [m]), "azurerm_virtual_network_peering", "spoke_to_hub", {"allow_forwarded_traffic": false, "allow_gateway_transit": false, "use_remote_gateways": false}),
	rc(sprintf("%s.module.network", [m]), "azurerm_subnet", "pe", {"name": "snet-pe", "private_endpoint_network_policies": "Enabled"}),
	rc(sprintf("%s.module.network", [m]), "azurerm_network_security_group", "pe", {"security_rule": [
		{"name": "allow-aks-nodes", "direction": "Inbound", "access": "Allow", "source_address_prefix": "10.110.0.0/24", "destination_port_range": ""},
		{"name": "deny-all-inbound", "direction": "Inbound", "access": "Deny", "source_address_prefix": "*", "destination_port_range": "*"},
	]}),
	rc(sprintf("%s.module.network", [m]), "azurerm_private_dns_zone_virtual_network_link", "this", {"registration_enabled": false}),
	# 6-8: the registry
	rc(sprintf("%s.module.registry", [m]), "azurerm_container_registry", "this", {
		"sku": "Premium", "admin_enabled": false, "anonymous_pull_enabled": false, "public_network_access_enabled": true,
		"network_rule_set": [{"default_action": "Deny", "ip_rule": [{"action": "Allow", "ip_range": "203.0.113.10/32"}]}],
	}),
	pe(sprintf("%s.module.registry", [m]), "registry"),
	diag(sprintf("%s.module.registry", [m])),
	# 9-11: a vault
	rc(sprintf("%s.module.vault[\"triage\"]", [m]), "azurerm_key_vault", "this", {
		"rbac_authorization_enabled": true, "purge_protection_enabled": true, "public_network_access_enabled": true,
		"network_acls": [{"default_action": "Deny", "bypass": "None", "ip_rules": ["203.0.113.10/32"]}],
	}),
	pe(sprintf("%s.module.vault[\"triage\"]", [m]), "vault"),
	diag(sprintf("%s.module.vault[\"triage\"]", [m])),
	# 12-14: Service Bus
	rc(sprintf("%s.module.servicebus[0]", [m]), "azurerm_servicebus_namespace", "this", {"sku": "Premium", "capacity": 1, "local_auth_enabled": false, "public_network_access_enabled": false, "minimum_tls_version": "1.2"}),
	pe(sprintf("%s.module.servicebus[0]", [m]), "namespace"),
	diag(sprintf("%s.module.servicebus[0]", [m])),
	# 15-17: Cosmos
	rc(sprintf("%s.module.cosmos_triage[0]", [m]), "azurerm_cosmosdb_account", "this", {"local_authentication_enabled": false, "public_network_access_enabled": false, "minimal_tls_version": "Tls12"}),
	pe(sprintf("%s.module.cosmos_triage[0]", [m]), "Sql"),
	diag(sprintf("%s.module.cosmos_triage[0]", [m])),
	# 18-22: storage with a queue, Event Grid's account (trusted services only)
	rc(sprintf("%s.module.storage_meetings[0]", [m]), "azurerm_storage_account", "this", {
		"shared_access_key_enabled": false, "allow_nested_items_to_be_public": false, "min_tls_version": "TLS1_2",
		"public_network_access_enabled": true, "network_rules": [{"default_action": "Deny", "bypass": ["AzureServices"], "ip_rules": [], "virtual_network_subnet_ids": []}],
	}),
	rc(sprintf("%s.module.storage_meetings[0]", [m]), "azurerm_storage_queue", "this", {"name": "meeting-events"}),
	pe(sprintf("%s.module.storage_meetings[0]", [m]), "blob"),
	pe(sprintf("%s.module.storage_meetings[0]", [m]), "queue"),
	diag(sprintf("%s.module.storage_meetings[0]", [m])),
	# 23-26: OpenAI
	rc(sprintf("%s.module.openai[0]", [m]), "azurerm_cognitive_account", "this", {"local_auth_enabled": false, "public_network_access_enabled": false}),
	rc(sprintf("%s.module.openai[0]", [m]), "azurerm_cognitive_deployment", "this", {"sku": [{"name": "GlobalStandard", "capacity": 50}]}),
	pe(sprintf("%s.module.openai[0]", [m]), "account"),
	diag(sprintf("%s.module.openai[0]", [m])),
	# 27-31: roles and identities
	rc(sprintf("%s.module.cluster", [m]), "azurerm_role_assignment", "control_plane_subnet", {"role_definition_id": role("4d97b98b-1d4f-4787-a291-c67834d212e7"), "principal_type": "ServicePrincipal"}),
	rc(m, "azurerm_role_assignment", "operator_cluster_admin", {"role_definition_id": role("b1ff04bb-8a4e-4dc4-8eb5-8693973ce19b"), "principal_type": "User"}),
	rc(m, "azurerm_role_assignment", "workload[\"triage_vault\"]", {"role_definition_id": role("4633458b-17de-408a-b874-0445c86b69e6"), "principal_type": "ServicePrincipal"}),
	rc(m, "azurerm_role_assignment", "operator_vault[\"triage\"]", {"role_definition_id": role("b86a8fe4-44ce-4948-aee5-eccb2c155cd7"), "principal_type": "User"}),
	rc(m, "azurerm_federated_identity_credential", "workload[\"triage\"]", {"audience": ["api://AzureADTokenExchange"], "subject": "system:serviceaccount:triage:triage"}),
]

good := {"resource_changes": good_resources}

# Replace one value in the `after` of the resource at index i (path: "a/b/0/c").
patched(i, path, value) := {"resource_changes": array.concat(
	array.concat(array.slice(good_resources, 0, i), [json.patch(good_resources[i], [{"op": "add", "path": sprintf("/change/after/%s", [path]), "value": value}])]),
	array.slice(good_resources, i + 1, count(good_resources)),
)}

without(i) := {"resource_changes": [r | some j, r in good_resources; j != i]}

with_extra(r) := {"resource_changes": array.concat(good_resources, [r])}

test_good_plan_passes if {
	count(deny) == 0 with input as good
}

# --- the cluster ---
test_local_accounts_fail if count(deny) == 1 with input as patched(0, "local_account_disabled", false)

test_kubernetes_rbac_only_fails if count(deny) == 1 with input as patched(0, "azure_active_directory_role_based_access_control/0/azure_rbac_enabled", false)

test_no_workload_identity_fails if count(deny) == 1 with input as patched(0, "workload_identity_enabled", false)

test_policy_add_on_fails if count(deny) == 1 with input as patched(0, "azure_policy_enabled", true)

test_keda_add_on_fails if count(deny) == 1 with input as patched(0, "workload_autoscaler_profile", [{"keda_enabled": true}])

test_no_secret_rotation_fails if count(deny) == 1 with input as patched(0, "key_vault_secrets_provider", [])

test_api_from_anywhere_fails if count(deny) == 1 with input as patched(0, "api_server_access_profile/0/authorized_ip_ranges", ["0.0.0.0/0"])

test_api_wide_range_fails if count(deny) == 1 with input as patched(0, "api_server_access_profile/0/authorized_ip_ranges", ["203.0.0.0/16"])

# D48: an ISP's blocks (up to four, each a /17 or narrower) are the operator's ranges
test_api_isp_blocks_pass if count(deny) == 0 with input as patched(0, "api_server_access_profile/0/authorized_ip_ranges", ["203.0.0.0/17", "198.51.100.0/23", "198.51.96.0/22"])

test_api_five_ranges_fail if count(deny) == 1 with input as patched(0, "api_server_access_profile/0/authorized_ip_ranges", ["203.0.113.1/32", "203.0.113.2/32", "203.0.113.3/32", "203.0.113.4/32", "203.0.113.5/32"])

test_api_ipv6_fails if count(deny) == 1 with input as patched(0, "api_server_access_profile/0/authorized_ip_ranges", ["2001:db8::/48"])

test_localdns_version_fails if count(deny) == 1 with input as patched(0, "kubernetes_version", "1.37")

test_floating_version_fails if count(deny) == 1 with input as patched(0, "kubernetes_version", null)

test_no_fqdn_filtering_fails if count(deny) == 1 with input as patched(0, "network_profile/0/advanced_networking/0/security_enabled", false)

test_system_identity_fails if count(deny) == 1 with input as patched(0, "identity/0/type", "SystemAssigned")

test_two_nodes_fail if count(deny) == 1 with input as patched(0, "default_node_pool/0/node_count", 2)

test_second_pool_fails if count(deny) == 1 with input as with_extra(rc("module.platform.module.cluster", "azurerm_kubernetes_cluster_node_pool", "user", {"node_count": 1}))

test_full_audit_log_fails if count(deny) == 1 with input as patched(1, "enabled_log", [{"category": "kube-audit"}])

# --- the spoke ---
test_forwarded_traffic_fails if count(deny) == 1 with input as patched(2, "allow_forwarded_traffic", true)

test_endpoint_subnet_without_nsg_fails if count(deny) == 1 with input as patched(3, "private_endpoint_network_policies", "Disabled")

test_open_nsg_fails if count(deny) == 1 with input as patched(4, "security_rule/0/source_address_prefix", "Internet")

test_nsg_without_deny_all_fails if count(deny) == 1 with input as patched(4, "security_rule", [good_resources[4].change.after.security_rule[0]])

test_dns_auto_registration_fails if count(deny) == 1 with input as patched(5, "registration_enabled", true)

test_public_ip_fails if count(deny) == 1 with input as with_extra(rc("module.platform", "azurerm_public_ip", "x", {"sku": "Standard"}))

# --- private only, Entra ID only ---
test_registry_open_fails if count(deny) == 1 with input as patched(6, "network_rule_set/0/default_action", "Allow")

test_registry_wide_range_fails if count(deny) == 1 with input as patched(6, "network_rule_set/0/ip_rule", [{"action": "Allow", "ip_range": "203.0.0.0/16"}])

test_registry_admin_fails if count(deny) == 1 with input as patched(6, "admin_enabled", true)

test_registry_basic_fails if count(deny) == 1 with input as patched(6, "sku", "Basic")

test_registry_without_endpoint_fails if count(deny) == 1 with input as without(7)

test_vault_bypass_fails if count(deny) == 1 with input as patched(9, "network_acls/0/bypass", "AzureServices")

test_vault_wide_range_fails if count(deny) == 1 with input as patched(9, "network_acls/0/ip_rules", ["203.0.0.0/16"])

test_vault_access_policies_fail if count(deny) == 1 with input as patched(9, "rbac_authorization_enabled", false)

test_vault_purge_protection_off_fails if count(deny) == 1 with input as patched(9, "purge_protection_enabled", false)

test_servicebus_public_fails if count(deny) == 1 with input as patched(12, "public_network_access_enabled", true)

test_servicebus_sas_fails if count(deny) == 1 with input as patched(12, "local_auth_enabled", true)

test_servicebus_standard_fails if count(deny) == 1 with input as patched(12, "sku", "Standard")

test_cosmos_keys_fail if count(deny) == 1 with input as patched(15, "local_authentication_enabled", true)

test_cosmos_without_diagnostics_fails if count(deny) == 1 with input as without(17)

test_storage_with_ip_rule_fails if count(deny) == 1 with input as patched(18, "network_rules/0/ip_rules", ["198.51.100.7"])

test_storage_open_fails if count(deny) == 1 with input as patched(18, "network_rules/0/default_action", "Allow")

test_storage_shared_key_fails if count(deny) == 1 with input as patched(18, "shared_access_key_enabled", true)

test_storage_old_tls_fails if count(deny) == 1 with input as patched(18, "min_tls_version", "TLS1_0")

test_queue_without_endpoint_fails if count(deny) == 1 with input as without(21)

test_openai_public_fails if count(deny) == 1 with input as patched(23, "public_network_access_enabled", true)

test_provisioned_throughput_fails if count(deny) == 1 with input as patched(24, "sku/0/name", "ProvisionedManaged")

test_diagnostics_elsewhere_fails if count(deny) == 1 with input as patched(26, "log_analytics_workspace_id", "/subscriptions/s/resourceGroups/x/providers/Microsoft.OperationalInsights/workspaces/other")

# --- who may do what ---
test_network_contributor_elsewhere_fails if count(deny) == 1 with input as patched(29, "role_definition_id", role("4d97b98b-1d4f-4787-a291-c67834d212e7"))

test_operator_with_a_data_role_fails if count(deny) == 1 with input as patched(30, "role_definition_id", role("b7e6dc6d-f1e8-4753-8033-0f276bb0955b"))

test_workload_secrets_officer_fails if count(deny) == 1 with input as patched(29, "role_definition_id", role("b86a8fe4-44ce-4948-aee5-eccb2c155cd7"))

test_unknown_role_fails if count(deny) == 1 with input as patched(27, "role_definition_id", role("8e3af657-a8ff-443c-a75c-2fe8c4bcb635"))

test_group_principal_fails if count(deny) == 1 with input as patched(27, "principal_type", "Group")

test_default_service_account_fails if count(deny) == 1 with input as patched(31, "subject", "system:serviceaccount:triage:default")

test_other_audience_fails if count(deny) == 1 with input as patched(31, "audience", ["api://AzureADTokenExchange", "x"])