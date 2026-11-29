# One Azure OpenAI account for every tenant that calls a model (D40): Entra ID only, custom subdomain (needed for
# Entra tokens), no public endpoint, no outbound calls, one private endpoint. Global Standard deployments, the
# models Projects 3-5 measured: gpt-5.4-mini for chat, text-embedding-3-small for triage's retrieval (768 dims are
# requested by the app, ticket-triage-agent D9). Each tenant's identity gets OpenAI User on the account (D41).
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm" }
  }
}

resource "azurerm_cognitive_account" "this" {
  #checkov:skip=CKV_AZURE_236:Local auth is off (local_auth_enabled = false); Checkov reads another attribute
  #checkov:skip=CKV2_AZURE_22:CMK not used for a lab account; Microsoft-managed keys
  #checkov:skip=CKV_AZURE_247:Outbound access restricted with an empty FQDN list (ticket-triage-agent D19)
  name                               = var.name
  location                           = var.location
  resource_group_name                = var.resource_group_name
  kind                               = "OpenAI"
  sku_name                           = "S0"
  custom_subdomain_name              = var.name
  local_auth_enabled                 = false
  public_network_access_enabled      = false
  outbound_network_access_restricted = true
  fqdns                              = []

  network_acls {
    default_action = "Deny"
  }

  identity {
    type = "SystemAssigned"
  }

  tags = var.tags
}

resource "azurerm_cognitive_deployment" "this" {
  for_each             = var.deployments
  name                 = each.key # deployment name = model name (ticket-triage-agent D19)
  cognitive_account_id = azurerm_cognitive_account.this.id

  model {
    format  = "OpenAI"
    name    = each.key
    version = each.value.version
  }

  sku {
    name     = each.value.sku
    capacity = each.value.capacity
  }
}

module "endpoint" {
  source              = "../private_endpoint"
  name                = "pe-${var.name}-account"
  location            = var.location
  resource_group_name = var.resource_group_name
  subnet_id           = var.pe_subnet_id
  resource_id         = azurerm_cognitive_account.this.id
  subresource         = "account"
  dns_zone_id         = var.dns_zone_id
  tags                = var.tags
}

resource "azurerm_monitor_diagnostic_setting" "account" {
  count                      = var.diagnostics_enabled ? 1 : 0
  name                       = "diag-to-law"
  target_resource_id         = azurerm_cognitive_account.this.id
  log_analytics_workspace_id = var.log_analytics_workspace_id

  enabled_log {
    category_group = "allLogs"
  }
}
