variable "subscription_id" {
  type = string
}

variable "operator_object_id" {
  type        = string
  description = "Your Entra object id (az ad signed-in-user show --query id -o tsv)."
}

variable "deployer_object_id" {
  type        = string
  description = "id-slz-apply's principal id (az identity show -g rg-slz-bootstrap -n id-slz-apply --query principalId -o tsv)."
}

variable "operator_ip_ranges" {
  type        = list(string)
  description = "Your ISP's address blocks (one to four, each /17 or narrower, D48), e.g. [\"198.51.100.0/23\"]. Your current address (curl -s https://api.ipify.org) must be inside one."
}

variable "tenant_services" {
  type        = bool
  default     = false
  description = "true for M7's evening: the tenants' data services, vaults and identities."
}
