# The tenants' side of Azure (D40, D41), created with tenant_services only: each tenant's data services behind
# private endpoints, its vault if it keeps secrets, and one identity federated to its service account. Names follow
# platform/tenants.yaml (tests/unit/test_infra.py keeps the two in step).
locals {
  # tomap() on both sides: a conditional between an object and {} is an error ("inconsistent result types").
  tenants = var.tenant_services ? tomap({
    triage   = { vault = true }  # Functions host keys
    voice    = { vault = false } # no secrets at all (arabic-voice-assistant D45)
    meetings = { vault = true }  # Functions host keys
  }) : tomap({})

  triage   = var.tenant_services ? 1 : 0
  meetings = var.tenant_services ? 1 : 0

  triage_queue    = "tickets"        # ticket-triage-agent D8
  meetings_queue  = "meeting-events" # meeting-summarizer D55
  meetings_inputs = "incoming"       # incoming/<meeting-id>/ with meeting.json last (meeting-summarizer D15)
}

# ---------- triage: Service Bus Premium, Cosmos (records + knowledge with its vector index), host storage ----------

module "servicebus" {
  count                      = local.triage
  source                     = "../servicebus"
  name                       = "sb-${local.suffixed}"
  location                   = azurerm_resource_group.this.location
  resource_group_name        = azurerm_resource_group.this.name
  queues                     = [local.triage_queue]
  pe_subnet_id               = module.network.pe_subnet_id
  dns_zone_id                = module.network.dns_zone_ids["servicebus"]
  diagnostics_enabled        = var.diagnostics_enabled
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}

module "cosmos_triage" {
  count                      = local.triage
  source                     = "../cosmos"
  name                       = "cosmos-triage-${local.suffixed}"
  location                   = azurerm_resource_group.this.location
  resource_group_name        = azurerm_resource_group.this.name
  database_name              = "triage"
  containers                 = ["triage"]
  vector_container           = "knowledge"
  pe_subnet_id               = module.network.pe_subnet_id
  dns_zone_id                = module.network.dns_zone_ids["cosmos"]
  diagnostics_enabled        = var.diagnostics_enabled
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}

module "storage_triage" {
  count                      = local.triage
  source                     = "../storage"
  name                       = "sttri${local.compact}"
  location                   = azurerm_resource_group.this.location
  resource_group_name        = azurerm_resource_group.this.name
  pe_subnet_id               = module.network.pe_subnet_id
  dns_zone_ids               = module.network.dns_zone_ids
  diagnostics_enabled        = var.diagnostics_enabled
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}

# ---------- meetings: storage (host + recordings + the event queue), Cosmos (job records), blob events ----------

module "storage_meetings" {
  count                      = local.meetings
  source                     = "../storage"
  name                       = "stmtg${local.compact}"
  location                   = azurerm_resource_group.this.location
  resource_group_name        = azurerm_resource_group.this.name
  containers                 = [local.meetings_inputs, "transcripts"]
  queues                     = [local.meetings_queue]
  trusted_services_only      = true # Event Grid delivers the blob events to the queue (D40)
  pe_subnet_id               = module.network.pe_subnet_id
  dns_zone_ids               = module.network.dns_zone_ids
  diagnostics_enabled        = var.diagnostics_enabled
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}

module "cosmos_meetings" {
  count                      = local.meetings
  source                     = "../cosmos"
  name                       = "cosmos-meetings-${local.suffixed}"
  location                   = azurerm_resource_group.this.location
  resource_group_name        = azurerm_resource_group.this.name
  database_name              = "meetings"
  containers                 = ["jobs"]
  pe_subnet_id               = module.network.pe_subnet_id
  dns_zone_id                = module.network.dns_zone_ids["cosmos"]
  diagnostics_enabled        = var.diagnostics_enabled
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}

# The meetings trigger on Azure (the user's choice in M4): blob created under incoming/ with the manifest's name ->
# Event Grid -> the storage queue the job reads, delivered with the system topic's own identity (no key, no SAS).
resource "azurerm_eventgrid_system_topic" "meetings" {
  count               = local.meetings
  name                = "egst-meetings-${var.name}"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  source_resource_id  = module.storage_meetings[0].id
  topic_type          = "Microsoft.Storage.StorageAccounts"
  tags                = var.tags

  identity {
    type = "SystemAssigned"
  }
}

# On the account, not the queue: Event Grid checks the delivery role on the destination account when it creates the
# subscription (the queue-scoped role failed that check on 2026-12-02, D48).
resource "azurerm_role_assignment" "meetings_events_to_queue" {
  count              = local.meetings
  scope              = module.storage_meetings[0].id
  role_definition_id = local.role_id.storage_queue_message_sender
  principal_id       = azurerm_eventgrid_system_topic.meetings[0].identity[0].principal_id
  principal_type     = "ServicePrincipal"
  description        = "Event Grid delivers the manifests' blob events to the meetings queue; checked on the account (D40, D48)"
}

resource "azurerm_eventgrid_system_topic_event_subscription" "meetings" {
  count                = local.meetings
  name                 = "meeting-manifests"
  system_topic         = azurerm_eventgrid_system_topic.meetings[0].name
  resource_group_name  = azurerm_resource_group.this.name
  included_event_types = ["Microsoft.Storage.BlobCreated"]

  subject_filter {
    subject_begins_with = "/blobServices/default/containers/${local.meetings_inputs}/"
    subject_ends_with   = "/meeting.json"
  }

  delivery_identity {
    type = "SystemAssigned"
  }

  storage_queue_endpoint {
    storage_account_id                    = module.storage_meetings[0].id
    queue_name                            = local.meetings_queue
    queue_message_time_to_live_in_seconds = 86400
  }

  retry_policy {
    max_delivery_attempts = 5
    event_time_to_live    = 60
  }

  depends_on = [azurerm_role_assignment.meetings_events_to_queue]
}

# ---------- shared: one OpenAI account behind a private endpoint ----------

module "openai" {
  count                      = var.tenant_services ? 1 : 0
  source                     = "../openai"
  name                       = "oai-${local.suffixed}"
  location                   = azurerm_resource_group.this.location
  resource_group_name        = azurerm_resource_group.this.name
  deployments                = var.openai_deployments
  pe_subnet_id               = module.network.pe_subnet_id
  dns_zone_id                = module.network.dns_zone_ids["openai"]
  diagnostics_enabled        = var.diagnostics_enabled
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}

# ---------- vaults: one per tenant that keeps secrets ----------

module "vault" {
  for_each                   = { for name, t in local.tenants : name => t if t.vault }
  source                     = "../keyvault"
  name                       = "kv-${substr(each.key, 0, 4)}-${local.compact}"
  location                   = azurerm_resource_group.this.location
  resource_group_name        = azurerm_resource_group.this.name
  tenant_id                  = var.tenant_id
  operator_ip_ranges         = var.operator_ip_ranges
  pe_subnet_id               = module.network.pe_subnet_id
  dns_zone_id                = module.network.dns_zone_ids["vault"]
  diagnostics_enabled        = var.diagnostics_enabled
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}
