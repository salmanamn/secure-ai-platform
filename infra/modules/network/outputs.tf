output "vnet_id" {
  value = azurerm_virtual_network.spoke.id
}

output "aks_subnet_id" {
  value = azurerm_subnet.aks.id
}

output "pe_subnet_id" {
  value = azurerm_subnet.pe.id
}

output "pe_subnet_prefix" {
  description = "Where every private endpoint's address is: the tenants' egress range on AKS (M7)."
  value       = azurerm_subnet.pe.address_prefixes[0]
}

output "dns_zone_ids" {
  value = { for key, zone in azurerm_private_dns_zone.this : key => zone.id }
}
