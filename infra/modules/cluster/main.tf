# The cluster (D38): Project 4's AKS (its D41-D47, D53) in the platform's spoke. Entra ID with Azure RBAC and no
# local accounts; the OIDC issuer and workload identity; Key Vault CSI; Azure CNI overlay with Cilium and Advanced
# Container Networking security (FQDN policies, M7). Kubernetes 1.36: from 1.37 AKS turns LocalDNS on, which the
# DNS policies don't reach and azurerm can't turn off (Project 4 D53). Gatekeeper and KEDA are the laptop's Helm
# installs, not the add-ons (D36). The API server is public, Entra-only, and answers the operator's addresses only;
# CI reaches it through run command (D36).
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm" }
  }
}

# The control plane's identity: user-assigned, so its one role on the node subnet exists before the cluster does.
resource "azurerm_user_assigned_identity" "control_plane" {
  name                = "id-${var.name}-control-plane"
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = var.tags
}

# AKS joins the nodes' NICs to the subnet and manages the load balancer: Network Contributor on that subnet only.
resource "azurerm_role_assignment" "control_plane_subnet" {
  scope              = var.node_subnet_id
  role_definition_id = "/subscriptions/${var.subscription_id}/providers/Microsoft.Authorization/roleDefinitions/4d97b98b-1d4f-4787-a291-c67834d212e7"
  principal_id       = azurerm_user_assigned_identity.control_plane.principal_id
  principal_type     = "ServicePrincipal"
  description        = "AKS control plane: node NICs and load balancer in the node subnet (D38)"
}

resource "azurerm_kubernetes_cluster" "this" {
  #checkov:skip=CKV_AZURE_6:Authorized IP ranges come from var.operator_ip_ranges, which Checkov can't resolve; Conftest checks them in the plan (D36)
  #checkov:skip=CKV_AZURE_4:No Container Insights agent: control-plane logs go to log-slz-platform by diagnostic setting (Project 4 D47)
  #checkov:skip=CKV_AZURE_115:Public API server restricted to the operator's addresses; no runner in the hub yet (D36, Project 1 D14)
  #checkov:skip=CKV_AZURE_116:Gatekeeper from its Helm chart, failing closed; the add-on's Gatekeeper fails open and can't be configured (D36)
  #checkov:skip=CKV_AZURE_117:Disk encryption set (CMK) not used for a node that lives a few hours; platform-managed keys
  #checkov:skip=CKV_AZURE_170:Free control-plane tier: no uptime SLA for a lab evening
  #checkov:skip=CKV_AZURE_226:Ephemeral OS disks: the F*as_v6 sizes have no local disk to hold one (Project 4 D42)
  #checkov:skip=CKV_AZURE_227:Host encryption needs the EncryptionAtHost subscription feature; not registered in the lab
  #checkov:skip=CKV_AZURE_232:One node pool on purpose: one node for the evening (D38)
  name                = var.name
  location            = var.location
  resource_group_name = var.resource_group_name
  dns_prefix          = var.name
  kubernetes_version  = var.kubernetes_version
  sku_tier            = "Free"
  node_resource_group = "${var.resource_group_name}-nodes"

  local_account_disabled            = true
  role_based_access_control_enabled = true
  azure_active_directory_role_based_access_control {
    azure_rbac_enabled = true
    tenant_id          = var.tenant_id
  }

  oidc_issuer_enabled       = true
  workload_identity_enabled = true
  azure_policy_enabled      = false # Gatekeeper from Helm (D36): the two can't run side by side
  run_command_enabled       = true  # CI's path to the API server: hosted runners have no fixed address (D36)

  api_server_access_profile {
    authorized_ip_ranges = var.api_authorized_ip_ranges
  }

  key_vault_secrets_provider {
    secret_rotation_enabled  = true
    secret_rotation_interval = "2m"
  }

  automatic_upgrade_channel = "patch"
  node_os_upgrade_channel   = "NodeImage"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.control_plane.id]
  }

  default_node_pool {
    name                         = "system"
    vm_size                      = var.node_size
    node_count                   = 1
    auto_scaling_enabled         = false
    vnet_subnet_id               = var.node_subnet_id
    os_sku                       = "AzureLinux"
    os_disk_type                 = "Managed"
    os_disk_size_gb              = 64
    max_pods                     = 110
    only_critical_addons_enabled = false # one pool for the cluster's pods and the tenants' (D38)
    temporary_name_for_rotation  = "rotate"

    upgrade_settings {
      max_surge = "1"
    }
  }

  network_profile {
    network_plugin      = "azure"
    network_plugin_mode = "overlay"
    network_data_plane  = "cilium"
    network_policy      = "cilium"
    pod_cidr            = "10.244.0.0/16"
    service_cidr        = "10.0.0.0/16"
    dns_service_ip      = "10.0.0.10"
    load_balancer_sku   = "standard"
    outbound_type       = "loadBalancer"

    advanced_networking {
      security_enabled      = true  # FQDN filtering for the download Jobs (M7, Project 4 D44)
      observability_enabled = false # Hubble metrics: not needed
    }
  }

  storage_profile {
    disk_driver_enabled         = true # the voice and meetings models volumes (D32)
    file_driver_enabled         = false
    blob_driver_enabled         = false
    snapshot_controller_enabled = false
  }

  tags = var.tags

  depends_on = [azurerm_role_assignment.control_plane_subnet]
}

resource "azurerm_monitor_diagnostic_setting" "cluster" {
  count                          = var.diagnostics_enabled ? 1 : 0
  name                           = "diag-to-law"
  target_resource_id             = azurerm_kubernetes_cluster.this.id
  log_analytics_workspace_id     = var.log_analytics_workspace_id
  log_analytics_destination_type = "Dedicated" # AKSAudit*, AKSControlPlane tables

  # Writes and deletes on the Kubernetes API and Entra ID sign-ins to it: what M8's detections read (Project 4 D47).
  enabled_log {
    category = "kube-audit-admin"
  }

  enabled_log {
    category = "guard"
  }
}
