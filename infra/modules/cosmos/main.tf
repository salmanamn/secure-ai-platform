# A tenant's Cosmos DB for NoSQL (D40): serverless, Entra ID and data-plane RBAC only, no public endpoint, one
# private endpoint. Terraform creates the database and containers (data-plane RBAC can't). With `vector_container`
# set, that container is Project 3's knowledge container with its DiskANN vector index, from Project 3's own ARM
# template (azurerm 4.x has no vector policy; ticket-triage-agent D17), copied unchanged.
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm" }
  }
}

resource "azurerm_cosmosdb_account" "this" {
  #checkov:skip=CKV_AZURE_140:Checks the deprecated local_authentication_disabled; local_authentication_enabled = false below (Conftest enforces it)
  #checkov:skip=CKV_AZURE_100:CMK not used for a lab account that lives one evening; Microsoft-managed keys
  #checkov:skip=CKV_AZURE_99:No IP filter needed: public network access is off
  name                          = var.name
  location                      = var.location
  resource_group_name           = var.resource_group_name
  offer_type                    = "Standard"
  kind                          = "GlobalDocumentDB"
  local_authentication_enabled  = false
  public_network_access_enabled = false
  minimal_tls_version           = "Tls12"

  access_key_metadata_writes_enabled    = false
  network_acl_bypass_for_azure_services = false

  capabilities {
    name = "EnableServerless"
  }

  dynamic "capabilities" {
    for_each = var.vector_container == null ? [] : ["EnableNoSQLVectorSearch"]
    content {
      name = capabilities.value
    }
  }

  consistency_policy {
    consistency_level = "Session"
  }

  geo_location {
    location          = var.location
    failover_priority = 0
  }

  backup {
    type = "Continuous"
    tier = "Continuous7Days"
  }

  tags = var.tags
}

resource "azurerm_cosmosdb_sql_database" "this" {
  name                = var.database_name
  resource_group_name = var.resource_group_name
  account_name        = azurerm_cosmosdb_account.this.name
}

resource "azurerm_cosmosdb_sql_container" "this" {
  for_each            = var.containers
  name                = each.value
  resource_group_name = var.resource_group_name
  account_name        = azurerm_cosmosdb_account.this.name
  database_name       = azurerm_cosmosdb_sql_database.this.name
  partition_key_paths = ["/id"]
}

# azurerm reads the template back through ARM's export of the deployment, and the parameters from the deployment,
# not byte for byte as they were sent: a plan right after a clean apply updated the deployment in place (D49). So
# Terraform ignores both after creation, and the deployment's name ends with a hash of both: a real change to Project
# 3's template (still copied unchanged) or to a parameter is a new name, which replaces the deployment. Deleting the
# old one deletes its container; Cosmos DB can't change a container's vector policy after creation anyway (D50).
locals {
  vector_template = file("${path.module}/knowledge-container.json")
  vector_hash     = substr(sha256("${local.vector_template}${local.vector_parameters}"), 0, 8)
  vector_parameters = jsonencode({
    accountName   = { value = azurerm_cosmosdb_account.this.name }
    databaseName  = { value = azurerm_cosmosdb_sql_database.this.name }
    containerName = { value = var.vector_container }
    dimensions    = { value = 768 } # ticket-triage-agent D9
  })
}

resource "azurerm_resource_group_template_deployment" "vector_container" {
  count               = var.vector_container == null ? 0 : 1
  name                = "cosmos-${var.vector_container}-container-${local.vector_hash}"
  resource_group_name = var.resource_group_name
  deployment_mode     = "Incremental"
  template_content    = local.vector_template
  parameters_content  = local.vector_parameters

  lifecycle {
    ignore_changes = [template_content, parameters_content]
  }
}

module "endpoint" {
  source              = "../private_endpoint"
  name                = "pe-${var.name}-sql"
  location            = var.location
  resource_group_name = var.resource_group_name
  subnet_id           = var.pe_subnet_id
  resource_id         = azurerm_cosmosdb_account.this.id
  subresource         = "Sql"
  dns_zone_id         = var.dns_zone_id
  tags                = var.tags
}

resource "azurerm_monitor_diagnostic_setting" "account" {
  count                          = var.diagnostics_enabled ? 1 : 0
  name                           = "diag-to-law"
  target_resource_id             = azurerm_cosmosdb_account.this.id
  log_analytics_workspace_id     = var.log_analytics_workspace_id
  log_analytics_destination_type = "Dedicated"

  enabled_log {
    category_group = "allLogs"
  }
}
