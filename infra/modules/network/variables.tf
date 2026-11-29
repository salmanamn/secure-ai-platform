variable "name" {
  type        = string
  description = "The spoke VNet's name."
}

variable "location" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "address_space" {
  type        = string
  description = "One /22: snet-aks takes the first /24, snet-pe a /26 after it (D37)."

  validation {
    condition     = can(cidrhost(var.address_space, 0)) && endswith(var.address_space, "/22")
    error_message = "A /22."
  }
}

variable "hub" {
  type = object({
    id                  = string
    name                = string
    resource_group_name = string
  })
  description = "Project 1's hub VNet (vnet-slz-hub in rg-slz-platform)."
}

variable "private_dns_zones" {
  type        = map(string)
  description = "Key (registry, vault, ...) -> private DNS zone name."
}

variable "tags" {
  type    = map(string)
  default = {}
}
