package k8splatformtenantnetworkpolicy

import future.keywords.contains
import future.keywords.if
import future.keywords.in

np := input.review.object

namespace := np.metadata.namespace

name_key := "kubernetes.io/metadata.name"

violation contains {"msg": msg} if {
    some rule in object.get(np.spec, "ingress", [])
    count(object.get(rule, "from", [])) == 0
    msg := sprintf("NetworkPolicy <%v>: an ingress rule without from admits every source", [np.metadata.name])
}

violation contains {"msg": msg} if {
    some rule in object.get(np.spec, "ingress", [])
    some peer in object.get(rule, "from", [])
    not allowed_ingress(peer)
    msg := sprintf("NetworkPolicy <%v>: ingress only from pods of namespace <%v> or of a platform namespace %v", [np.metadata.name, namespace, input.parameters.ingressNamespaces])
}

violation contains {"msg": msg} if {
    some rule in object.get(np.spec, "egress", [])
    count(object.get(rule, "to", [])) == 0
    msg := sprintf("NetworkPolicy <%v>: an egress rule without to reaches every destination", [np.metadata.name])
}

violation contains {"msg": msg} if {
    some rule in object.get(np.spec, "egress", [])
    some peer in object.get(rule, "to", [])
    not allowed_egress(peer)
    msg := sprintf("NetworkPolicy <%v>: egress peer %v is not this tenant's pods, an allowed namespace %v or an allowed range %v", [np.metadata.name, peer, input.parameters.egressNamespaces, tenant_cidrs])
}

tenant_cidrs := object.get(object.get(input.parameters, "egressCIDRs", {}), namespace, [])

# A peer with only a podSelector: pods of the policy's own namespace.
same_namespace_pods(peer) if {
    object.keys(peer) == {"podSelector"}
}

allowed_ingress(peer) if same_namespace_pods(peer)

# A platform namespace named exactly, optionally with a podSelector (KEDA's operator, D24).
allowed_ingress(peer) if {
    named_namespace(peer)
    peer.namespaceSelector.matchLabels[name_key] in input.parameters.ingressNamespaces
}

allowed_egress(peer) if same_namespace_pods(peer)

# A namespace named exactly (matchLabels on kubernetes.io/metadata.name, nothing else), optionally with a podSelector.
named_namespace(peer) if {
    object.keys(peer) - {"podSelector"} == {"namespaceSelector"}
    object.keys(peer.namespaceSelector) == {"matchLabels"}
    object.keys(peer.namespaceSelector.matchLabels) == {name_key}
}

allowed_egress(peer) if {
    named_namespace(peer)
    peer.namespaceSelector.matchLabels[name_key] in input.parameters.egressNamespaces
}

allowed_egress(peer) if {
    object.keys(peer) == {"ipBlock"}
    peer.ipBlock.cidr in tenant_cidrs
}
# The internet, for a tenant the platform lists in internetEgress (D31): written 0.0.0.0/0 with every private range
# excepted (so it never reaches the cluster, the node, the laptop's networks or another tenant's services), on the
# tenant's listed TCP ports only, from pods the policy names. On Calico there are no names to allow; on AKS (M7) a
# Cilium FQDN policy narrows it to the hosts.
tenant_internet_ports := object.get(object.get(input.parameters, "internetEgress", {}), namespace, [])

internet_peer(peer) if {
    object.keys(peer) == {"ipBlock"}
    peer.ipBlock.cidr == "0.0.0.0/0"
}

unexcepted(peer) := {r | some r in input.parameters.privateRanges; not excepted(peer, r)}

excepted(peer, r) if r in object.get(peer.ipBlock, "except", [])

allowed_egress(peer) if {
    internet_peer(peer)
    count(tenant_internet_ports) > 0
    count(unexcepted(peer)) == 0
}

violation contains {"msg": msg} if {
    some rule in object.get(np.spec, "egress", [])
    some peer in object.get(rule, "to", [])
    internet_peer(peer)
    count(tenant_internet_ports) > 0
    count(unexcepted(peer)) > 0
    msg := sprintf("NetworkPolicy <%v>: egress to the internet must except the private ranges %v", [np.metadata.name, unexcepted(peer)])
}

violation contains {"msg": msg} if {
    some rule in object.get(np.spec, "egress", [])
    some peer in object.get(rule, "to", [])
    internet_peer(peer)
    not internet_ports_ok(rule)
    msg := sprintf("NetworkPolicy <%v>: egress to the internet only on this tenant's TCP ports %v, each one named", [np.metadata.name, tenant_internet_ports])
}

internet_ports_ok(rule) if {
    count(object.get(rule, "ports", [])) > 0
    count([p | some p in rule.ports; not internet_port(p)]) == 0
}

internet_port(p) if {
    object.get(p, "protocol", "TCP") == "TCP"
    not p.endPort
    p.port in tenant_internet_ports
}

violation contains {"msg": msg} if {
    some rule in object.get(np.spec, "egress", [])
    some peer in object.get(rule, "to", [])
    internet_peer(peer)
    selects_every_pod
    msg := sprintf("NetworkPolicy <%v>: a policy that opens the internet must select its pods by label", [np.metadata.name])
}

selects_every_pod if {
    selector := object.get(np.spec, "podSelector", {})
    count(object.get(selector, "matchLabels", {})) == 0
    count(object.get(selector, "matchExpressions", [])) == 0
}