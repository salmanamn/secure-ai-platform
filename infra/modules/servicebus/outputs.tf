output "id" {
  value = azurerm_servicebus_namespace.this.id
}

output "name" {
  value = azurerm_servicebus_namespace.this.name
}

output "queue_ids" {
  value = { for name, queue in azurerm_servicebus_queue.this : name => queue.id }
}
