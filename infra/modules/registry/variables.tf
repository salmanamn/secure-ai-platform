variable "name" {
  type        = string
  description = "Globally unique, 5-50 letters and digits."
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "operator_ip_ranges" {
  type        = list(string)
  description = "The operator's public address ranges: the only ones the public endpoint answers (D39, D48)."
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
