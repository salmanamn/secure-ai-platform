# The cluster (D36, D38).
package main

import rego.v1

clusters := resources("azurerm_kubernetes_cluster")

deny contains msg if {
	some rc in clusters
	not rc.change.after.local_account_disabled == true
	msg := sprintf("%s: local accounts must be disabled (Entra ID only, D38)", [rc.address])
}

deny contains msg if {
	some rc in clusters
	not rc.change.after.azure_active_directory_role_based_access_control[0].azure_rbac_enabled == true
	msg := sprintf("%s: Azure RBAC for Kubernetes authorization must be on (D38)", [rc.address])
}

deny contains msg if {
	some rc in clusters
	not rc.change.after.oidc_issuer_enabled == true
	msg := sprintf("%s: the OIDC issuer must be on (workload identity, D41)", [rc.address])
}

deny contains msg if {
	some rc in clusters
	not rc.change.after.workload_identity_enabled == true
	msg := sprintf("%s: workload identity must be on (D41)", [rc.address])
}

deny contains msg if {
	some rc in clusters
	rc.change.after.azure_policy_enabled == true
	msg := sprintf("%s: no Azure Policy add-on: Gatekeeper comes from its chart and fails closed (D36)", [rc.address])
}

deny contains msg if {
	some rc in clusters
	some profile in object.get(rc.change.after, "workload_autoscaler_profile", [])
	profile.keda_enabled == true
	msg := sprintf("%s: no KEDA add-on: KEDA comes from its chart, restricted to its namespace's Secrets (D36)", [rc.address])
}

deny contains msg if {
	some rc in clusters
	not secrets_provider_rotates(rc.change.after)
	msg := sprintf("%s: the Key Vault CSI driver must be on with secret rotation (D41)", [rc.address])
}

secrets_provider_rotates(after) if after.key_vault_secrets_provider[0].secret_rotation_enabled == true

deny contains msg if {
	some rc in clusters
	not operator_ranges_ok(object.get(rc.change.after.api_server_access_profile[0], "authorized_ip_ranges", []))
	msg := sprintf("%s: the API server must answer the operator's /32 addresses only (D36)", [rc.address])
}

deny contains msg if {
	some rc in clusters
	not regex.match(`^1\.[0-9]+$`, object.get(rc.change.after, "kubernetes_version", ""))
	msg := sprintf("%s: pin the Kubernetes minor version (D38)", [rc.address])
}

# From 1.37 AKS turns LocalDNS on in a new node pool, and the DNS policies don't reach it (Project 4 D53).
deny contains msg if {
	some rc in clusters
	version := object.get(rc.change.after, "kubernetes_version", "")
	regex.match(`^1\.[0-9]+$`, version)
	to_number(split(version, ".")[1]) >= 37
	msg := sprintf("%s: Kubernetes %s turns on AKS LocalDNS, which azurerm can't turn off (D38)", [rc.address, version])
}

deny contains msg if {
	some rc in clusters
	profile := rc.change.after.network_profile[0]
	not cilium_with_fqdn(profile)
	msg := sprintf("%s: Cilium network policy with Advanced Container Networking security (FQDN rules, D38)", [rc.address])
}

cilium_with_fqdn(profile) if {
	profile.network_policy == "cilium"
	profile.advanced_networking[0].security_enabled == true
}

deny contains msg if {
	some rc in clusters
	not rc.change.after.identity[0].type == "UserAssigned"
	msg := sprintf("%s: the control plane runs as its user-assigned identity (its one role, on the node subnet, D38)", [rc.address])
}

deny contains msg if {
	some rc in clusters
	pool := rc.change.after.default_node_pool[0]
	not one_fixed_node(pool, rc.change.after.sku_tier)
	msg := sprintf("%s: one F8a(l)s_v6 node, no autoscaler, Free tier (the evening's cost, D44)", [rc.address])
}

node_sizes := {"Standard_F8als_v6", "Standard_F8as_v6"}

one_fixed_node(pool, tier) if {
	pool.vm_size in node_sizes
	pool.node_count == 1
	pool.auto_scaling_enabled == false
	tier == "Free"
}

deny contains msg if {
	some rc in resources("azurerm_kubernetes_cluster_node_pool")
	msg := sprintf("%s: no second node pool (D38)", [rc.address])
}