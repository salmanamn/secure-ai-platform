# Triage's Service Bus (D40): Premium, the tier with private endpoints (D36: about $0.98 an hour in UAE North, for
# the tenants' evening only). One messaging unit, Entra ID only, no public endpoint. The queue is Project 3's
# `tickets` with Azure's duplicate-detection window (its D4) and the same delivery count as the app (its D11).
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm" }
  }
}

resource "azurerm_servicebus_namespace" "this" {
  #checkov:skip=CKV_AZURE_199:Infrastructure double encryption needs a customer-managed key; Microsoft-managed keys
  #checkov:skip=CKV_AZURE_202:A namespace identity is only for a customer-managed key; none here
  #checkov:skip=CKV_AZURE_201:CMK not used for a lab namespace that lives one evening; Microsoft-managed keys
  #checkov:skip=CKV_AZURE_204:Public network access is off (public_network_access_enabled = false); Checkov reads network_rule_set
  name                          = var.name
  location                      = var.location
  resource_group_name           = var.resource_group_name
  sku                           = "Premium"
  capacity                      = 1
  premium_messaging_partitions  = 1
  local_auth_enabled            = false
  public_network_access_enabled = false
  minimum_tls_version           = "1.2"

  # The namespace's network rule set says the same. azurerm refuses default_action "Deny" without an IP or subnet
  # rule ("can only be set to Allow"), and with public access off "Allow" admits nothing that isn't private.
  network_rule_set {
    default_action                = "Allow"
    public_network_access_enabled = false
    trusted_services_allowed      = false
  }

  tags = var.tags
}

resource "azurerm_servicebus_queue" "this" {
  for_each                                = var.queues
  name                                    = each.value
  namespace_id                            = azurerm_servicebus_namespace.this.id
  requires_duplicate_detection            = true
  duplicate_detection_history_time_window = "PT10M"
  max_delivery_count                      = var.max_delivery_count
  lock_duration                           = "PT1M"
  dead_lettering_on_message_expiration    = true
}

module "endpoint" {
  source              = "../private_endpoint"
  name                = "pe-${var.name}-namespace"
  location            = var.location
  resource_group_name = var.resource_group_name
  subnet_id           = var.pe_subnet_id
  resource_id         = azurerm_servicebus_namespace.this.id
  subresource         = "namespace"
  dns_zone_id         = var.dns_zone_id
  tags                = var.tags
}

resource "azurerm_monitor_diagnostic_setting" "namespace" {
  count                          = var.diagnostics_enabled ? 1 : 0
  name                           = "diag-to-law"
  target_resource_id             = azurerm_servicebus_namespace.this.id
  log_analytics_workspace_id     = var.log_analytics_workspace_id
  log_analytics_destination_type = "Dedicated"

  enabled_log {
    category_group = "allLogs"
  }
}
