variable "name" {
  type = string
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "database_name" {
  type = string
}

variable "containers" {
  type        = set(string)
  description = "Containers partitioned on /id (every access is a point read or write)."
}

variable "vector_container" {
  type        = string
  default     = null
  description = "A container with Project 3's vector policy (knowledge-container.json), or null."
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
