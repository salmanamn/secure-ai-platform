# The whole platform, tenants' services included, planned against floci-az for the gate (D42): never applied
# (floci-az 0.16.0 can't create most of these types; a plan of new resources calls only metadata and tokens).
# Ids that live outside this stack (the hub, the workspace, the identities) are made-up values of the right shape.
locals {
  subscription = "00000000-0000-0000-0000-000000000001"
  platform_rg  = "/subscriptions/${local.subscription}/resourceGroups/rg-slz-platform"
}

module "platform" {
  source                     = "../../modules/platform"
  subscription_id            = local.subscription
  tenant_id                  = "00000000-0000-0000-0000-000000000002"
  operator_object_id         = "00000000-0000-0000-0000-00000000000a"
  deployer_object_id         = "00000000-0000-0000-0000-00000000000b"
  operator_ip_ranges         = ["203.0.113.10/32"] # TEST-NET-3 (RFC 5737)
  tenant_services            = true
  log_analytics_workspace_id = "${local.platform_rg}/providers/Microsoft.OperationalInsights/workspaces/log-slz-platform"
  hub = {
    id                  = "${local.platform_rg}/providers/Microsoft.Network/virtualNetworks/vnet-slz-hub"
    name                = "vnet-slz-hub"
    resource_group_name = "rg-slz-platform"
  }
  tags = { project = "secure-ai-platform", env = "local" }
}

output "summary" {
  value = module.platform.summary
}
