# Input: `terraform show -json <plan>` of the platform (D42). Every `deny` is one violation; Conftest fails on any.
# Rules read change.after (planned values); values known only after apply can't be checked here, so rules that need
# them work by module address instead (a module that holds a data service holds its private endpoint).
package main

import rego.v1

# Every resource of a type that will exist after apply (create, update or unchanged).
resources(type) := [rc |
	some rc in input.resource_changes
	rc.type == type
	rc.change.after != null
]

# Project 1's central workspace: every diagnostic setting sends there.
platform_workspace := "/resourceGroups/rg-slz-platform/providers/Microsoft.OperationalInsights/workspaces/log-slz-platform"

is_platform_workspace(id) if {
	is_string(id)
	endswith(id, platform_workspace)
}

# Resources whose module (or a module below it) holds a resource of `type`.
in_module_with(rc, type) if {
	some other in resources(type)
	startswith(other.address, sprintf("%s.", [rc.module_address]))
}

role_guid(rc) := guid if {
	parts := split(rc.change.after.role_definition_id, "/")
	guid := parts[count(parts) - 1]
}

# The operator's addresses (D48): one to four IPv4 ranges, each a /17 or narrower (an ISP's block at most), none of
# them everything.
operator_ranges_ok(ranges) if {
	count(ranges) > 0
	count(ranges) <= 4
	every r in ranges {
		operator_range(r)
	}
}

operator_range(r) if {
	net.cidr_is_valid(r)
	parts := split(r, "/")
	count(parts) == 2
	contains(parts[0], ".")
	to_number(parts[1]) >= 17
	not startswith(r, "0.")
}