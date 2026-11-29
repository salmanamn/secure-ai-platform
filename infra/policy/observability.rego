# Diagnostics into Project 1's workspace (D42), where M8's detections read them.
package main

import rego.v1

with_diagnostics := {
	"azurerm_kubernetes_cluster",
	"azurerm_container_registry",
	"azurerm_key_vault",
	"azurerm_servicebus_namespace",
	"azurerm_cosmosdb_account",
	"azurerm_storage_account",
	"azurerm_cognitive_account",
}

deny contains msg if {
	some type in with_diagnostics
	some rc in resources(type)
	not in_module_with(rc, "azurerm_monitor_diagnostic_setting")
	msg := sprintf("%s: no diagnostic setting in its module (D42)", [rc.address])
}

deny contains msg if {
	some rc in resources("azurerm_monitor_diagnostic_setting")
	not is_platform_workspace(rc.change.after.log_analytics_workspace_id)
	msg := sprintf("%s: diagnostics go to log-slz-platform (D42)", [rc.address])
}

# The cluster sends writes and sign-ins, not every read (kube-audit is gigabytes a day, Project 4 D47).
deny contains msg if {
	some rc in resources("azurerm_monitor_diagnostic_setting")
	contains(rc.address, ".module.cluster.")
	categories := {l.category | some l in rc.change.after.enabled_log}
	not categories == {"kube-audit-admin", "guard"}
	msg := sprintf("%s: the cluster logs kube-audit-admin and guard, nothing else (got %v)", [rc.address, categories])
}