# The platform's registry on AKS (D39), taking the place of the laptop's registry container (D29). Premium: the tier
# with private endpoints. The nodes pull over the private endpoint with the kubelet's identity (AcrPull, nothing
# else); the public endpoint denies everything but the operator's addresses, from which the laptop copies the
# releases' images by digest (M6). No admin user, no anonymous pull, untagged manifests deleted after 7 days.
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm" }
  }
}

resource "azurerm_container_registry" "this" {
  #checkov:skip=CKV_AZURE_139:Public endpoint with default Deny and the operator's /32 only: the laptop pushes the releases' images (D39)
  #checkov:skip=CKV_AZURE_164:Docker Content Trust is retired on ACR; images are pinned by digest everywhere (D30, D39)
  #checkov:skip=CKV_AZURE_165:No geo-replication for a lab evening in one region
  #checkov:skip=CKV_AZURE_166:No quarantine: only the operator pushes, by digest, images their CI built and scanned (D39)
  #checkov:skip=CKV_AZURE_233:Zone redundancy not needed for a registry that lives one evening
  #checkov:skip=CKV_AZURE_237:Dedicated data endpoints are enabled below; Checkov reads a different attribute name
  name                          = var.name
  location                      = var.location
  resource_group_name           = var.resource_group_name
  sku                           = "Premium"
  admin_enabled                 = false
  anonymous_pull_enabled        = false
  data_endpoint_enabled         = true
  public_network_access_enabled = true # default Deny below: the operator's addresses only (D39)
  network_rule_bypass_option    = "None"
  export_policy_enabled         = true # ACR allows turning it off only with the public endpoint off
  zone_redundancy_enabled       = false
  retention_policy_in_days      = 7

  # network_rule_set and its ip_rule are "attributes as blocks" in azurerm (ConfigModeAttr): no `dynamic` block
  # inside them, so the rules are a list expression.
  network_rule_set {
    default_action = "Deny"
    ip_rule        = [for cidr in var.operator_ip_ranges : { action = "Allow", ip_range = cidr }]
  }

  tags = var.tags
}

module "endpoint" {
  source              = "../private_endpoint"
  name                = "pe-${var.name}-registry"
  location            = var.location
  resource_group_name = var.resource_group_name
  subnet_id           = var.pe_subnet_id
  resource_id         = azurerm_container_registry.this.id
  subresource         = "registry"
  dns_zone_id         = var.dns_zone_id
  tags                = var.tags
}

resource "azurerm_monitor_diagnostic_setting" "registry" {
  count                      = var.diagnostics_enabled ? 1 : 0
  name                       = "diag-to-law"
  target_resource_id         = azurerm_container_registry.this.id
  log_analytics_workspace_id = var.log_analytics_workspace_id
  # No log_analytics_destination_type: a registry's logs only go to resource-specific tables
  # (ContainerRegistryLoginEvents, ContainerRegistryRepositoryEvents), Azure keeps no destination type for it, and
  # azurerm planned `Dedicated` again on every plan (D50)

  enabled_log {
    category_group = "allLogs"
  }
}
