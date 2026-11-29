# The spoke (D37).
package main

import rego.v1

deny contains msg if {
	some rc in resources("azurerm_virtual_network_peering")
	after := rc.change.after
	some key in ["allow_forwarded_traffic", "allow_gateway_transit", "use_remote_gateways"]
	after[key] == true
	msg := sprintf("%s: %s must be false: nothing transits the hub (D37)", [rc.address, key])
}

deny contains msg if {
	some rc in resources("azurerm_public_ip")
	msg := sprintf("%s: no public IP of the platform's own (the cluster's load balancer has AKS's, D37)", [rc.address])
}

deny contains msg if {
	some rc in resources("azurerm_private_dns_zone_virtual_network_link")
	rc.change.after.registration_enabled == true
	msg := sprintf("%s: no auto-registration in a private endpoint zone (D37)", [rc.address])
}

deny contains msg if {
	some rc in resources("azurerm_subnet")
	rc.change.after.name == "snet-pe"
	not rc.change.after.private_endpoint_network_policies == "Enabled"
	msg := sprintf("%s: the endpoint subnet's NSG must apply to its endpoints (D37)", [rc.address])
}

deny contains msg if {
	some rc in resources("azurerm_network_security_group")
	some rule in rc.change.after.security_rule
	rule.direction == "Inbound"
	rule.access == "Allow"
	rule.source_address_prefix in {"*", "Internet", "0.0.0.0/0"}
	msg := sprintf("%s: rule %s admits inbound traffic from anywhere (D37)", [rc.address, rule.name])
}

deny contains msg if {
	some rc in resources("azurerm_network_security_group")
	not denies_all_inbound(rc.change.after.security_rule)
	msg := sprintf("%s: needs a final inbound deny-all rule (D37)", [rc.address])
}

denies_all_inbound(rules) if {
	some rule in rules
	rule.direction == "Inbound"
	rule.access == "Deny"
	rule.source_address_prefix == "*"
	rule.destination_port_range == "*"
}