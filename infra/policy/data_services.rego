# The registry, the vaults and the tenants' data services (D39, D40, D41): private endpoints, Entra ID only.
package main

import rego.v1

# Types with no public endpoint at all.
private_only := {"azurerm_servicebus_namespace", "azurerm_cosmosdb_account", "azurerm_cognitive_account"}

deny contains msg if {
	some type in private_only
	some rc in resources(type)
	not rc.change.after.public_network_access_enabled == false
	msg := sprintf("%s: public network access must be off (D40)", [rc.address])
}

# Storage: off, or "selected networks" that select nothing (trusted services only, for Event Grid's delivery, D40).
deny contains msg if {
	some rc in resources("azurerm_storage_account")
	not storage_closed(rc.change.after)
	msg := sprintf("%s: public network access off, or default Deny with no IP or subnet rule (D40)", [rc.address])
}

storage_closed(after) if after.public_network_access_enabled == false

storage_closed(after) if {
	rules := after.network_rules[0]
	rules.default_action == "Deny"
	count(object.get(rules, "ip_rules", [])) == 0
	count(object.get(rules, "virtual_network_subnet_ids", [])) == 0
}

# The registry and the vaults keep a public endpoint for the operator's addresses only (D39, D41).
deny contains msg if {
	some rc in resources("azurerm_container_registry")
	not registry_operator_only(rc.change.after)
	msg := sprintf("%s: public endpoint default Deny, the operator's ranges only (D39, D48)", [rc.address])
}

registry_operator_only(after) if after.public_network_access_enabled == false

registry_operator_only(after) if {
	rules := after.network_rule_set[0]
	rules.default_action == "Deny"
	operator_ranges_ok([r.ip_range | some r in rules.ip_rule])
}

deny contains msg if {
	some rc in resources("azurerm_key_vault")
	not vault_operator_only(rc.change.after)
	msg := sprintf("%s: public endpoint default Deny, no bypass, the operator's ranges only (D41, D48)", [rc.address])
}

vault_operator_only(after) if after.public_network_access_enabled == false

vault_operator_only(after) if {
	acls := after.network_acls[0]
	acls.default_action == "Deny"
	acls.bypass == "None"
	operator_ranges_ok(acls.ip_rules)
}

# Entra ID only: no keys, no admin users, no access policies.
local_auth := {
	"azurerm_servicebus_namespace": ["local_auth_enabled", false],
	"azurerm_cosmosdb_account": ["local_authentication_enabled", false],
	"azurerm_storage_account": ["shared_access_key_enabled", false],
	"azurerm_cognitive_account": ["local_auth_enabled", false],
	"azurerm_container_registry": ["admin_enabled", false],
	"azurerm_key_vault": ["rbac_authorization_enabled", true],
}

deny contains msg if {
	some type, rule in local_auth
	some rc in resources(type)
	not object.get(rc.change.after, rule[0], null) == rule[1]
	msg := sprintf("%s: %s must be %v (Entra ID only, D40)", [rc.address, rule[0], rule[1]])
}

deny contains msg if {
	some rc in resources("azurerm_container_registry")
	not rc.change.after.anonymous_pull_enabled == false
	msg := sprintf("%s: no anonymous pull (D39)", [rc.address])
}

deny contains msg if {
	some rc in resources("azurerm_storage_account")
	not rc.change.after.allow_nested_items_to_be_public == false
	msg := sprintf("%s: no public blobs (D40)", [rc.address])
}

deny contains msg if {
	some rc in resources("azurerm_key_vault")
	not rc.change.after.purge_protection_enabled == true
	msg := sprintf("%s: purge protection on (D41)", [rc.address])
}

tls := {
	"azurerm_servicebus_namespace": ["minimum_tls_version", "1.2"],
	"azurerm_cosmosdb_account": ["minimal_tls_version", "Tls12"],
	"azurerm_storage_account": ["min_tls_version", "TLS1_2"],
}

deny contains msg if {
	some type, rule in tls
	some rc in resources(type)
	not object.get(rc.change.after, rule[0], null) == rule[1]
	msg := sprintf("%s: %s must be %s (D40)", [rc.address, rule[0], rule[1]])
}

# Every service that has one gets its private endpoint in the same module (ids are unknown at plan time).
with_endpoint := {
	"azurerm_container_registry",
	"azurerm_key_vault",
	"azurerm_servicebus_namespace",
	"azurerm_cosmosdb_account",
	"azurerm_storage_account",
	"azurerm_cognitive_account",
}

deny contains msg if {
	some type in with_endpoint
	some rc in resources(type)
	not in_module_with(rc, "azurerm_private_endpoint")
	msg := sprintf("%s: no private endpoint in its module (D40)", [rc.address])
}

# A storage account with queues gets an endpoint for each of blob and queue.
deny contains msg if {
	some rc in resources("azurerm_storage_account")
	in_module_with(rc, "azurerm_storage_queue")
	subresources := {s |
		some pe in resources("azurerm_private_endpoint")
		startswith(pe.address, sprintf("%s.", [rc.module_address]))
		some s in pe.change.after.private_service_connection[0].subresource_names
	}
	not subresources == {"blob", "queue"}
	msg := sprintf("%s: has queues, so needs private endpoints for blob and queue (has %v, D40)", [rc.address, subresources])
}

# Cost caps for the evening (D44): one Premium messaging unit; pay-per-token model deployments only.
deny contains msg if {
	some rc in resources("azurerm_servicebus_namespace")
	not premium_one_unit(rc.change.after)
	msg := sprintf("%s: Premium (private endpoints) with one messaging unit (D36, D44)", [rc.address])
}

premium_one_unit(after) if {
	after.sku == "Premium"
	after.capacity == 1
}

deny contains msg if {
	some rc in resources("azurerm_cognitive_deployment")
	not rc.change.after.sku[0].name in {"GlobalStandard", "Standard"}
	msg := sprintf("%s: pay-per-token deployments only, no provisioned throughput (D44)", [rc.address])
}

deny contains msg if {
	some rc in resources("azurerm_container_registry")
	not rc.change.after.sku == "Premium"
	msg := sprintf("%s: Premium, the tier with private endpoints (D39)", [rc.address])
}