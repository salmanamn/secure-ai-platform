# A tenant's storage account (D40): Entra ID only (no keys, no SAS, no anonymous blobs), private endpoints for blob
# and, when the tenant has queues, queue. No public endpoint, except "selected networks" with no network allowed
# and only trusted Azure services let through, for an account Event Grid must deliver to (meetings: blob events to
# its queue, with the system topic's identity; M7 proves it). One account per tenant holds the Functions host's
# blobs and the tenant's data (D40).
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm" }
  }
}

resource "azurerm_storage_account" "this" {
  #checkov:skip=CKV_AZURE_206:LRS is intentional for a lab account that lives one evening
  #checkov:skip=CKV2_AZURE_1:CMK not used for a lab account; Microsoft-managed keys + infrastructure encryption
  #checkov:skip=CKV_AZURE_33:Classic queue logging is legacy; resource logs go to log-slz-platform via diagnostic settings
  #checkov:skip=CKV2_AZURE_41:No SAS is ever issued (shared key disabled); the SAS policy below is belt and braces
  #checkov:skip=CKV2_AZURE_33:Private endpoints are created by the modules below; Checkov doesn't follow nested modules
  #checkov:skip=CKV_AZURE_36:No trusted-services exception unless Event Grid must deliver to the account (D40); public access is off otherwise
  #checkov:skip=CKV_AZURE_59:Public access is off, or "selected networks" with no network allowed for Event Grid delivery (D40)
  name                     = var.name
  resource_group_name      = var.resource_group_name
  location                 = var.location
  account_kind             = "StorageV2"
  account_tier             = "Standard"
  account_replication_type = "LRS"

  https_traffic_only_enabled        = true
  min_tls_version                   = "TLS1_2"
  allow_nested_items_to_be_public   = false
  public_network_access_enabled     = var.trusted_services_only
  shared_access_key_enabled         = false
  default_to_oauth_authentication   = true
  local_user_enabled                = false
  cross_tenant_replication_enabled  = false
  infrastructure_encryption_enabled = true

  network_rules {
    default_action = "Deny"
    bypass         = var.trusted_services_only ? ["AzureServices"] : ["None"]
  }

  blob_properties {
    delete_retention_policy {
      days = 7
    }

    container_delete_retention_policy {
      days = 7
    }
  }

  sas_policy {
    expiration_period = "00.04:00:00"
    expiration_action = "Log"
  }

  tags = var.tags
}

resource "azurerm_storage_container" "this" {
  #checkov:skip=CKV2_AZURE_21:Blob read logging is on through the diagnostic setting below
  for_each              = var.containers
  name                  = each.value
  storage_account_id    = azurerm_storage_account.this.id
  container_access_type = "private"
}

resource "azurerm_storage_queue" "this" {
  for_each           = var.queues
  name               = each.value
  storage_account_id = azurerm_storage_account.this.id
}

module "endpoint" {
  source              = "../private_endpoint"
  for_each            = length(var.queues) > 0 ? toset(["blob", "queue"]) : toset(["blob"])
  name                = "pe-${var.name}-${each.value}"
  location            = var.location
  resource_group_name = var.resource_group_name
  subnet_id           = var.pe_subnet_id
  resource_id         = azurerm_storage_account.this.id
  subresource         = each.value
  dns_zone_id         = var.dns_zone_ids[each.value]
  tags                = var.tags
}

resource "azurerm_monitor_diagnostic_setting" "service" {
  for_each                   = var.diagnostics_enabled ? (length(var.queues) > 0 ? toset(["blob", "queue"]) : toset(["blob"])) : toset([])
  name                       = "diag-to-law"
  target_resource_id         = "${azurerm_storage_account.this.id}/${each.value}Services/default"
  log_analytics_workspace_id = var.log_analytics_workspace_id

  enabled_log {
    category = "StorageRead"
  }

  enabled_log {
    category = "StorageWrite"
  }

  enabled_log {
    category = "StorageDelete"
  }
}
