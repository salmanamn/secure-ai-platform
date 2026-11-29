# Everything the deploy scripts (M6, M7) read, in one object: names and ids only, no secret exists here.
output "summary" {
  value = {
    resource_group      = azurerm_resource_group.this.name
    cluster             = module.cluster.name
    node_resource_group = module.cluster.node_resource_group
    oidc_issuer_url     = module.cluster.oidc_issuer_url
    registry            = module.registry.login_server
    registry_name       = module.registry.name
    pe_subnet_prefix    = module.network.pe_subnet_prefix
    tenant_services     = var.tenant_services
    client_ids          = { for name, identity in azurerm_user_assigned_identity.workload : name => identity.client_id }
    vaults              = { for name, vault in module.vault : name => vault.uri }
    openai_endpoint     = var.tenant_services ? module.openai[0].endpoint : null
    servicebus          = var.tenant_services ? "${module.servicebus[0].name}.servicebus.windows.net" : null
    cosmos = var.tenant_services ? {
      triage   = module.cosmos_triage[0].endpoint
      meetings = module.cosmos_meetings[0].endpoint
    } : null
    storage = var.tenant_services ? {
      triage   = module.storage_triage[0].name
      meetings = module.storage_meetings[0].name
    } : null
  }
}
