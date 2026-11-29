variable "name" {
  type        = string
  description = "Account name and custom subdomain (globally unique)."
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "deployments" {
  type = map(object({
    version  = string
    sku      = string
    capacity = number
  }))
  description = "Model name -> version, deployment SKU, capacity (thousands of tokens per minute)."
}

variable "pe_subnet_id" {
  type = string
}

variable "dns_zone_id" {
  type = string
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
