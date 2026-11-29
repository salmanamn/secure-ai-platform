# Who may do what on Azure (D41). One user-assigned identity per tenant, federated to that tenant's service
# account (system:serviceaccount:<tenant>:<tenant>, created by the platform in M7), and one for KEDA's operator,
# which reads queue lengths for the tenants' scalers. Every role is a data role at the narrowest scope the service
# allows: a queue, an account, a database, a vault. No identity holds a role on another tenant's resources
# (Conftest checks the scopes by module; M7 proves it on Azure).
locals {
  identities = merge(
    { for name, _ in local.tenants : name => { namespace = name, service_account = name } },
    var.tenant_services ? tomap({ keda = { namespace = "keda", service_account = "keda-operator" } }) : tomap({}),
  )

  # name -> {identity, role, scope}. Scopes are known only after apply; the keys are what Conftest reads.
  tenant_roles = var.tenant_services ? tomap({
    triage_queue_send    = { identity = "triage", role = "servicebus_data_sender", scope = module.servicebus[0].queue_ids[local.triage_queue] }
    triage_queue_receive = { identity = "triage", role = "servicebus_data_receiver", scope = module.servicebus[0].queue_ids[local.triage_queue] }
    triage_host_storage  = { identity = "triage", role = "storage_blob_data_owner", scope = module.storage_triage[0].id }
    triage_openai        = { identity = "triage", role = "openai_user", scope = module.openai[0].id }
    triage_vault         = { identity = "triage", role = "key_vault_secrets_user", scope = module.vault["triage"].id }

    voice_openai = { identity = "voice", role = "openai_user", scope = module.openai[0].id }

    meetings_blobs  = { identity = "meetings", role = "storage_blob_data_owner", scope = module.storage_meetings[0].id }
    meetings_queues = { identity = "meetings", role = "storage_queue_data_contributor", scope = module.storage_meetings[0].id }
    meetings_openai = { identity = "meetings", role = "openai_user", scope = module.openai[0].id }
    meetings_vault  = { identity = "meetings", role = "key_vault_secrets_user", scope = module.vault["meetings"].id }

    # KEDA's scalers: the Service Bus scaler reads queue runtime properties (a Manage claim: Data Owner, on the one
    # queue); the storage queue scaler peeks the queue's length (Queue Data Reader, on the one queue).
    keda_triage_queue   = { identity = "keda", role = "servicebus_data_owner", scope = module.servicebus[0].queue_ids[local.triage_queue] }
    keda_meetings_queue = { identity = "keda", role = "storage_queue_data_reader", scope = module.storage_meetings[0].queue_ids[local.meetings_queue] }
  }) : tomap({})

  cosmos_roles = var.tenant_services ? tomap({
    triage   = { account_id = module.cosmos_triage[0].id, account_name = module.cosmos_triage[0].name, database = "triage" }
    meetings = { account_id = module.cosmos_meetings[0].id, account_name = module.cosmos_meetings[0].name, database = "meetings" }
  }) : tomap({})
}

resource "azurerm_user_assigned_identity" "workload" {
  for_each            = local.identities
  name                = "id-${var.name}-${each.key}"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  tags                = var.tags
}

resource "azurerm_federated_identity_credential" "workload" {
  for_each                  = local.identities
  name                      = "aks-${each.value.namespace}-${each.value.service_account}"
  user_assigned_identity_id = azurerm_user_assigned_identity.workload[each.key].id
  issuer                    = module.cluster.oidc_issuer_url
  audience                  = ["api://AzureADTokenExchange"]
  subject                   = "system:serviceaccount:${each.value.namespace}:${each.value.service_account}"
}

resource "azurerm_role_assignment" "workload" {
  for_each           = local.tenant_roles
  scope              = each.value.scope
  role_definition_id = local.role_id[each.value.role]
  principal_id       = azurerm_user_assigned_identity.workload[each.value.identity].principal_id
  principal_type     = "ServicePrincipal"
  description        = "${each.value.identity}: ${each.value.role} (D41)"
}

# Cosmos data-plane RBAC: Built-in Data Contributor on the tenant's database only.
resource "azurerm_cosmosdb_sql_role_assignment" "workload" {
  for_each            = local.cosmos_roles
  resource_group_name = azurerm_resource_group.this.name
  account_name        = each.value.account_name
  role_definition_id  = "${each.value.account_id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002"
  principal_id        = azurerm_user_assigned_identity.workload[each.key].principal_id
  scope               = "${each.value.account_id}/dbs/${each.value.database}"
}

# The operator writes the host keys into the tenants' vaults from the laptop (M7). Read and write of secrets, no
# keys or certificates, and no role on the vault's configuration.
resource "azurerm_role_assignment" "operator_vault" {
  for_each           = module.vault
  scope              = each.value.id
  role_definition_id = local.role_id.key_vault_secrets_officer
  principal_id       = var.operator_object_id
  principal_type     = "User"
  description        = "The operator writes ${each.key}'s host keys (D41)"
}
