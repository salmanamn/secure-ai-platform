variable "name" {
  type        = string
  description = "Globally unique, 3-24 lower-case letters and digits."
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "containers" {
  type    = set(string)
  default = []
}

variable "queues" {
  type    = set(string)
  default = []
}

variable "trusted_services_only" {
  type        = bool
  default     = false
  description = "true: public endpoint on, every network denied, trusted Azure services through (Event Grid delivery, D40)"
}

variable "pe_subnet_id" {
  type = string
}

variable "dns_zone_ids" {
  type        = map(string)
  description = "Zone ids by key; needs blob and queue."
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
