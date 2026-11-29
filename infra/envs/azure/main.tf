# The platform on Azure (D42). Applied by CI only (deploy.yml: plan -> gate -> approval -> that exact plan); the
# laptop plans it with the same remote state while the stack is down (scripts/iac.sh plan-azure).
data "azurerm_client_config" "current" {}

locals {
  # Project 1's platform, by name: building ids from names keeps this root from reading (and listing keys of) them.
  platform_rg = "/subscriptions/${var.subscription_id}/resourceGroups/rg-slz-platform"
}

module "platform" {
  source                     = "../../modules/platform"
  subscription_id            = var.subscription_id
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  operator_object_id         = var.operator_object_id
  deployer_object_id         = var.deployer_object_id
  operator_ip_ranges         = var.operator_ip_ranges
  tenant_services            = var.tenant_services
  log_analytics_workspace_id = "${local.platform_rg}/providers/Microsoft.OperationalInsights/workspaces/log-slz-platform"
  hub = {
    id                  = "${local.platform_rg}/providers/Microsoft.Network/virtualNetworks/vnet-slz-hub"
    name                = "vnet-slz-hub"
    resource_group_name = "rg-slz-platform"
  }
  tags = { project = "secure-ai-platform", env = "azure" }
}

output "summary" {
  value = module.platform.summary
}
