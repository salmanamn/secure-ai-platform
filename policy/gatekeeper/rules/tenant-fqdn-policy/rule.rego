package k8splatformtenantfqdnpolicy

import future.keywords.contains
import future.keywords.every
import future.keywords.if
import future.keywords.in

cnp := input.review.object

namespace := cnp.metadata.namespace

spec := object.get(cnp, "spec", {})

hosts := object.get(object.get(input.parameters, "fqdnHosts", {}), namespace, [])

allowed_keys := {"endpointSelector", "egress"}

violation contains {"msg": msg} if {
    extra := object.keys(spec) - allowed_keys
    count(extra) > 0
    msg := sprintf("CiliumNetworkPolicy <%v>: only endpointSelector and egress are allowed, not %v", [cnp.metadata.name, extra])
}

violation contains {"msg": msg} if {
    cnp.specs
    msg := sprintf("CiliumNetworkPolicy <%v>: one spec only (no specs list)", [cnp.metadata.name])
}

violation contains {"msg": msg} if {
    selector := object.get(spec, "endpointSelector", {})
    count(object.get(selector, "matchLabels", {})) == 0
    count(object.get(selector, "matchExpressions", [])) == 0
    msg := sprintf("CiliumNetworkPolicy <%v>: must select its pods by label", [cnp.metadata.name])
}

violation contains {"msg": msg} if {
    some rule in object.get(spec, "egress", [])
    not dns_rule(rule)
    not fqdn_rule(rule)
    msg := sprintf("CiliumNetworkPolicy <%v>: an egress rule must be DNS to <%v> on 53 or named hosts on TCP 443, not %v", [cnp.metadata.name, input.parameters.dnsNamespace, rule])
}

violation contains {"msg": msg} if {
    some rule in object.get(spec, "egress", [])
    fqdn_rule(rule)
    some entry in rule.toFQDNs
    not listed(entry)
    msg := sprintf("CiliumNetworkPolicy <%v>: host %v is not listed for tenant <%v> %v", [cnp.metadata.name, entry, namespace, hosts])
}

# DNS: only to the DNS pods' namespace, only port 53 (the DNS rules themselves only make Cilium's proxy see the answers).
dns_rule(rule) if {
    object.keys(rule) == {"toEndpoints", "toPorts"}
    count(rule.toEndpoints) > 0
    every peer in rule.toEndpoints {
        dns_namespace(peer)
    }
    every tp in rule.toPorts {
        count(tp.ports) > 0
        every p in tp.ports {
            p.port == "53"
        }
    }
}

dns_namespace(peer) if peer.matchLabels["k8s:io.kubernetes.pod.namespace"] == input.parameters.dnsNamespace

dns_namespace(peer) if peer.matchLabels["io.kubernetes.pod.namespace"] == input.parameters.dnsNamespace

# Named hosts on TCP 443, nothing else in the rule.
fqdn_rule(rule) if {
    object.keys(rule) == {"toFQDNs", "toPorts"}
    count(rule.toFQDNs) > 0
    count(rule.toPorts) > 0
    every tp in rule.toPorts {
        object.keys(tp) == {"ports"}
        count(tp.ports) > 0
        every p in tp.ports {
            p.port == "443"
            object.get(p, "protocol", "TCP") == "TCP"
        }
    }
}

# A pattern only as listed; a name as listed or matched by a listed pattern, label by label.
listed(entry) if {
    object.keys(entry) == {"matchPattern"}
    entry.matchPattern in hosts
}

listed(entry) if {
    object.keys(entry) == {"matchName"}
    entry.matchName in hosts
}

listed(entry) if {
    object.keys(entry) == {"matchName"}
    some pattern in hosts
    contains(pattern, "*")
    glob.match(pattern, ["."], entry.matchName)
}
