# Who may do what (D38, D39, D41).
package main

import rego.v1

# Every role the platform assigns (Project 1's ABAC list allows these and more; this list is the platform's own).
allowed_roles := {
	"7f951dda-4ed3-4680-a7ca-43fe172d538d": "AcrPull",
	"b1ff04bb-8a4e-4dc4-8eb5-8693973ce19b": "Azure Kubernetes Service RBAC Cluster Admin",
	"4d97b98b-1d4f-4787-a291-c67834d212e7": "Network Contributor",
	"4633458b-17de-408a-b874-0445c86b69e6": "Key Vault Secrets User",
	"b86a8fe4-44ce-4948-aee5-eccb2c155cd7": "Key Vault Secrets Officer",
	"69a216fc-b8fb-44d8-bc22-1f3c2cd27a39": "Azure Service Bus Data Sender",
	"4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0": "Azure Service Bus Data Receiver",
	"090c5cfd-751d-490a-894a-3ce6f1109419": "Azure Service Bus Data Owner",
	"b7e6dc6d-f1e8-4753-8033-0f276bb0955b": "Storage Blob Data Owner",
	"974c5e8b-45b9-4653-ba55-5f855dd0fb88": "Storage Queue Data Contributor",
	"19e7f393-937e-4f77-808e-94535e297925": "Storage Queue Data Reader",
	"c6a89b2d-59bc-44d0-9896-0f6e12d7b80a": "Storage Queue Data Message Sender",
	"5e0bd9bd-7b93-4f28-af87-19fc36ad61bd": "Cognitive Services OpenAI User",
}

# The roles a person (the operator) may hold: the laptop's platform:operators, and writing the vaults' secrets.
user_roles := {"b1ff04bb-8a4e-4dc4-8eb5-8693973ce19b", "b86a8fe4-44ce-4948-aee5-eccb2c155cd7"}

role_assignments := resources("azurerm_role_assignment")

deny contains msg if {
	some rc in role_assignments
	not allowed_roles[role_guid(rc)]
	msg := sprintf("%s: role %s is not one the platform assigns (D41)", [rc.address, role_guid(rc)])
}

deny contains msg if {
	some rc in role_assignments
	not rc.change.after.principal_type in {"ServicePrincipal", "User"}
	msg := sprintf("%s: principals are identities or the operator, never groups (D41)", [rc.address])
}

deny contains msg if {
	some rc in role_assignments
	rc.change.after.principal_type == "User"
	not role_guid(rc) in user_roles
	msg := sprintf("%s: the operator holds cluster admin and Secrets Officer only (D41)", [rc.address])
}

deny contains msg if {
	some rc in role_assignments
	role_guid(rc) == "b86a8fe4-44ce-4948-aee5-eccb2c155cd7"
	not rc.change.after.principal_type == "User"
	msg := sprintf("%s: Secrets Officer is the operator's; workloads read their vault (Secrets User, D41)", [rc.address])
}

# Network Contributor exists for one thing: the control plane on the node subnet.
deny contains msg if {
	some rc in role_assignments
	role_guid(rc) == "4d97b98b-1d4f-4787-a291-c67834d212e7"
	not endswith(rc.address, ".azurerm_role_assignment.control_plane_subnet")
	msg := sprintf("%s: Network Contributor only for the control plane on the node subnet (D38)", [rc.address])
}

# Cluster admin: CI's deployer and the operator, nobody else.
deny contains msg if {
	some rc in role_assignments
	role_guid(rc) == "b1ff04bb-8a4e-4dc4-8eb5-8693973ce19b"
	not regex.match(`\.azurerm_role_assignment\.(deployer|operator)_cluster_admin$`, rc.address)
	msg := sprintf("%s: cluster admin only for the deployer and the operator (D38)", [rc.address])
}

# A workload role belongs to the identity its key names (triage_*, voice_*, meetings_*, keda_*): the key is the only
# thing known at plan time, the scope and principal come after apply (M7 checks them on Azure).
deny contains msg if {
	some rc in role_assignments
	startswith(rc.address, "module.platform.azurerm_role_assignment.workload[")
	key := trim_suffix(trim_prefix(rc.address, "module.platform.azurerm_role_assignment.workload[\""), "\"]")
	not regex.match(`^(triage|voice|meetings|keda)_`, key)
	msg := sprintf("%s: workload roles are named <identity>_<what> (D41)", [rc.address])
}

federated := resources("azurerm_federated_identity_credential")

deny contains msg if {
	some rc in federated
	not rc.change.after.audience == ["api://AzureADTokenExchange"]
	msg := sprintf("%s: audience api://AzureADTokenExchange only (D41)", [rc.address])
}

# Each identity trusts one service account: the tenant's own, named after it, or KEDA's operator.
deny contains msg if {
	some rc in federated
	not service_account_ok(rc.change.after.subject)
	msg := sprintf("%s: subject %v is not a tenant's own service account or KEDA's operator (D41)", [rc.address, rc.change.after.subject])
}

service_account_ok(subject) if subject == "system:serviceaccount:keda:keda-operator"

service_account_ok(subject) if {
	some tenant in {"triage", "voice", "meetings"}
	subject == sprintf("system:serviceaccount:%s:%s", [tenant, tenant])
}