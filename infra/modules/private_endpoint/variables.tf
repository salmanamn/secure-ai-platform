variable "name" {
  type        = string
  description = "pe-<resource>-<subresource>"
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "subnet_id" {
  type        = string
  description = "The spoke's endpoint subnet (snet-pe)."
}

variable "resource_id" {
  type        = string
  description = "The resource the endpoint connects to."
}

variable "subresource" {
  type        = string
  description = "registry | vault | namespace | Sql | blob | queue | account"

  validation {
    condition     = contains(["registry", "vault", "namespace", "Sql", "blob", "queue", "account"], var.subresource)
    error_message = "Not a sub-resource this platform uses."
  }
}

variable "dns_zone_id" {
  type        = string
  description = "The private DNS zone for that sub-resource (module.network output dns_zone_ids)."
}

variable "tags" {
  type    = map(string)
  default = {}
}
