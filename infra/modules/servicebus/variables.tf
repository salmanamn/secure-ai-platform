variable "name" {
  type = string
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "queues" {
  type = set(string)
}

variable "max_delivery_count" {
  type        = number
  default     = 5
  description = "= TRIAGE_MAX_ATTEMPTS (ticket-triage-agent D11)"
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
