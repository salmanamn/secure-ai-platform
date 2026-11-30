variable "name" {
  type = string
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "subscription_id" {
  type        = string
  description = "Role definition ids are built from it."
}

variable "tenant_id" {
  type = string
}

variable "kubernetes_version" {
  type        = string
  default     = "1.36"
  description = "Minor version (patches by the patch channel). Same minor as the laptop (versions.env); below 1.37: LocalDNS (D38)"

  validation {
    condition     = can(regex("^1\\.[0-9]+$", var.kubernetes_version))
    error_message = "A minor version such as 1.36."
  }
}

variable "node_size" {
  type        = string
  default     = "Standard_F8as_v6"
  description = "8 vCPU, 32 GiB (F8als_v6 not offered to this subscription in uaenorth, D45): the three tenants' quotas, Gatekeeper, KEDA and the cluster's own pods (D38)"
}

variable "node_subnet_id" {
  type = string
}

variable "api_authorized_ip_ranges" {
  type        = list(string)
  description = "The operator's public addresses, each a /32 (D36)."

  validation {
    condition     = length(var.api_authorized_ip_ranges) > 0 && alltrue([for r in var.api_authorized_ip_ranges : can(cidrhost(r, 0)) && endswith(r, "/32")])
    error_message = "At least one, each a /32."
  }
}

variable "diagnostics_enabled" {
  type    = bool
  default = true
}

variable "log_analytics_workspace_id" {
  type = string
}

variable "tags" {
  type    = map(string)
  default = {}
}
