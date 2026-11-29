output "id" {
  value = azurerm_storage_account.this.id
}

output "name" {
  value = azurerm_storage_account.this.name
}

output "queue_ids" {
  description = "Resource manager ids of the queues (role assignment scopes; ARM ids with storage_account_id)."
  value       = { for name, queue in azurerm_storage_queue.this : name => queue.id }
}

output "container_ids" {
  value = { for name, container in azurerm_storage_container.this : name => container.id }
}
