variable "name" {
  type        = string
  default     = "aiplat-azure"
  description = "Prefix of every name (rg-<name>, aks-<name>, ...)."
}

variable "location" {
  type    = string
  default = "uaenorth"
}

variable "subscription_id" {
  type = string
}

variable "tenant_id" {
  type = string
}

variable "operator_object_id" {
  type        = string
  description = "The operator's Entra object id: cluster admin, Secrets Officer on the tenants' vaults."
}

variable "deployer_object_id" {
  type        = string
  description = "id-slz-apply's principal id: cluster admin for CI's run command (D36)."
}

variable "operator_ip_ranges" {
  type        = list(string)
  description = "The operator's public address ranges (one to four, each /17 or narrower): the API server, the registry and the vaults answer only these (D36, D39, D41, D48)."
}

variable "hub" {
  type = object({
    id                  = string
    name                = string
    resource_group_name = string
  })
  description = "Project 1's hub VNet."
}

variable "address_space" {
  type    = string
  default = "10.110.0.0/22"
}

variable "log_analytics_workspace_id" {
  type        = string
  description = "Project 1's log-slz-platform."
}

variable "diagnostics_enabled" {
  type    = bool
  default = true
}

variable "kubernetes_version" {
  type    = string
  default = "1.36"
}

variable "node_size" {
  type    = string
  default = "Standard_F8as_v6"
}

variable "tenant_services" {
  type        = bool
  default     = false
  description = "The tenants' data services, vaults and identities (M7). Off: the platform alone (M6)."
}

variable "openai_deployments" {
  type = map(object({
    version  = string
    sku      = string
    capacity = number
  }))
  default = {
    "gpt-5.4-mini"           = { version = "2026-03-17", sku = "GlobalStandard", capacity = 50 } # ticket-triage-agent D19
    "text-embedding-3-small" = { version = "1", sku = "Standard", capacity = 50 }                # regional (D19)
  }
}

variable "tags" {
  type    = map(string)
  default = {}
}
