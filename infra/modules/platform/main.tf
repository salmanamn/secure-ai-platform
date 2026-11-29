# Composition root (D42): the platform on Azure. envs/local (floci-az, plan only) and envs/azure call only this
# module and differ in provider and inputs. Always: the spoke and its DNS zones (D37), the cluster (D38) and the
# registry (D39). With tenant_services (M7's evening, not M6's): the tenants' data services behind private
# endpoints (D40), their vaults and identities (D41).
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm" }
    random  = { source = "hashicorp/random" }
  }
}

# Registry, vault, Service Bus, Cosmos, storage and OpenAI names are global DNS names: a random suffix, kept in
# state, so a stack destroyed tonight and applied next week gets new names (purge-protected vaults stay soft-deleted
# for 7 days under the old ones).
resource "random_string" "suffix" {
  length  = 5
  upper   = false
  special = false
}

locals {
  compact  = "${replace(var.name, "-", "")}${random_string.suffix.result}" # aiplatazure<5>
  suffixed = "${var.name}-${random_string.suffix.result}"

  private_dns_zones = {
    registry   = "privatelink.azurecr.io"
    vault      = "privatelink.vaultcore.azure.net"
    servicebus = "privatelink.servicebus.windows.net"
    cosmos     = "privatelink.documents.azure.com"
    blob       = "privatelink.blob.core.windows.net"
    queue      = "privatelink.queue.core.windows.net"
    openai     = "privatelink.openai.azure.com"
  }

  role_id = {
    for name, guid in {
      acr_pull                       = "7f951dda-4ed3-4680-a7ca-43fe172d538d"
      aks_rbac_cluster_admin         = "b1ff04bb-8a4e-4dc4-8eb5-8693973ce19b"
      key_vault_secrets_user         = "4633458b-17de-408a-b874-0445c86b69e6"
      key_vault_secrets_officer      = "b86a8fe4-44ce-4948-aee5-eccb2c155cd7"
      servicebus_data_sender         = "69a216fc-b8fb-44d8-bc22-1f3c2cd27a39"
      servicebus_data_receiver       = "4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0"
      servicebus_data_owner          = "090c5cfd-751d-490a-894a-3ce6f1109419"
      storage_blob_data_owner        = "b7e6dc6d-f1e8-4753-8033-0f276bb0955b"
      storage_queue_data_contributor = "974c5e8b-45b9-4653-ba55-5f855dd0fb88"
      storage_queue_data_reader      = "19e7f393-937e-4f77-808e-94535e297925"
      storage_queue_message_sender   = "c6a89b2d-59bc-44d0-9896-0f6e12d7b80a"
      openai_user                    = "5e0bd9bd-7b93-4f28-af87-19fc36ad61bd"
    } : name => "/subscriptions/${var.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/${guid}"
  }
}

resource "azurerm_resource_group" "this" {
  name     = "rg-${var.name}"
  location = var.location
  tags     = var.tags
}

module "network" {
  source              = "../network"
  name                = "vnet-${var.name}"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  address_space       = var.address_space
  hub                 = var.hub
  private_dns_zones   = local.private_dns_zones
  tags                = var.tags
}

module "cluster" {
  source                     = "../cluster"
  name                       = "aks-${var.name}"
  location                   = azurerm_resource_group.this.location
  resource_group_name        = azurerm_resource_group.this.name
  subscription_id            = var.subscription_id
  tenant_id                  = var.tenant_id
  kubernetes_version         = var.kubernetes_version
  node_size                  = var.node_size
  node_subnet_id             = module.network.aks_subnet_id
  api_authorized_ip_ranges   = var.operator_ip_ranges
  diagnostics_enabled        = var.diagnostics_enabled
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}

module "registry" {
  source                     = "../registry"
  name                       = "cr${local.compact}"
  location                   = azurerm_resource_group.this.location
  resource_group_name        = azurerm_resource_group.this.name
  operator_ip_ranges         = var.operator_ip_ranges
  pe_subnet_id               = module.network.pe_subnet_id
  dns_zone_id                = module.network.dns_zone_ids["registry"]
  diagnostics_enabled        = var.diagnostics_enabled
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}

# The platform's own roles (D38, D39): the kubelet pulls, CI's deployer and the operator administer the cluster
# (the laptop's platform:operators, D16). Nothing else holds a role on the cluster or the registry.
resource "azurerm_role_assignment" "kubelet_pull" {
  scope              = module.registry.id
  role_definition_id = local.role_id.acr_pull
  principal_id       = module.cluster.kubelet_object_id
  principal_type     = "ServicePrincipal"
  description        = "The nodes pull the releases' images over the private endpoint (D39)"
}

resource "azurerm_role_assignment" "deployer_cluster_admin" {
  scope              = module.cluster.id
  role_definition_id = local.role_id.aks_rbac_cluster_admin
  principal_id       = var.deployer_object_id
  principal_type     = "ServicePrincipal"
  description        = "CI (id-slz-apply) installs the platform through run command (D36)"
}

resource "azurerm_role_assignment" "operator_cluster_admin" {
  scope              = module.cluster.id
  role_definition_id = local.role_id.aks_rbac_cluster_admin
  principal_id       = var.operator_object_id
  principal_type     = "User"
  description        = "The platform operator: platform:operators on the laptop (D16)"
}
