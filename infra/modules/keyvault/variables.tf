variable "name" {
  type        = string
  description = "Globally unique, 3-24 characters."
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "tenant_id" {
  type = string
}

variable "operator_ip_ranges" {
  type = list(string)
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
