#!/usr/bin/env bash
# The platform registry on the laptop (D29): the stand-in for ACR, for images a tenant can't publish. A container on
# minikube's network ("aiplat") at REGISTRY_ADDRESS, outside every tenant's range; the laptop pushes to
# REGISTRY_PUSH (published on 127.0.0.1 only); the node pulls over HTTP (platform/registry/hosts.toml). Releases
# pull by digest only (platform-allowed-images), so a tag pushed by anyone on the network changes nothing that runs.
#
# Usage: ./scripts/registry.sh pin      resolve REGISTRY_IMAGE's digest into versions.env (a registry query)
#        ./scripts/registry.sh up       start it (after ./scripts/cluster.sh up: the network is minikube's), trust it
#        ./scripts/registry.sh trust    install hosts.toml on the node (again after a `minikube delete`)
#        ./scripts/registry.sh status   answers from the laptop and from the node, and what it holds
#        ./scripts/registry.sh down     stop it (the images stay in the volume aiplat-registry)
set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck disable=SC1091  # versions.env: plain KEY=value lines
source versions.env

name=aiplat-registry
ip=${REGISTRY_ADDRESS%:*}
push_port=${REGISTRY_PUSH##*:}
hosts_dir=/etc/containerd/certs.d/$REGISTRY_ADDRESS

check() { # where url: one line, OK or FAIL
  if curl -fsS -m 5 "$2" >/dev/null 2>&1; then echo "OK   registry answers $1"; else echo "FAIL registry does not answer $1 ($2)"; return 1; fi
}

case "${1:-}" in
  pin)
    digest=$(docker buildx imagetools inspect "$REGISTRY_IMAGE" --format '{{.Manifest.Digest}}')
    [[ $digest =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "FAIL could not resolve $REGISTRY_IMAGE: $digest"; exit 1; }
    sed -i "s|^REGISTRY_DIGEST=.*|REGISTRY_DIGEST=$digest|" versions.env
    echo "pinned $REGISTRY_IMAGE@$digest"
    ;;
  up)
    if [[ $REGISTRY_DIGEST == sha256:0000000000000000000000000000000000000000000000000000000000000000 ]]; then
      echo "FAIL REGISTRY_DIGEST is not pinned: ./scripts/registry.sh pin"; exit 1
    fi
    if [[ $(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null) != true ]]; then
      docker rm -f "$name" >/dev/null 2>&1 || true
      docker run -d --name "$name" --restart unless-stopped --network "$MINIKUBE_PROFILE" --ip "$ip" \
        -p "127.0.0.1:$push_port:5000" -v aiplat-registry:/var/lib/registry \
        -e OTEL_TRACES_EXPORTER=none "$REGISTRY_IMAGE@$REGISTRY_DIGEST" >/dev/null
    fi
    "$0" trust
    sleep 2
    "$0" status
    ;;
  trust)
    minikube -p "$MINIKUBE_PROFILE" cp platform/registry/hosts.toml /home/docker/registry-hosts.toml >/dev/null
    minikube -p "$MINIKUBE_PROFILE" ssh -- sudo install -D -m 0644 /home/docker/registry-hosts.toml "$hosts_dir/hosts.toml"
    echo "OK   node trusts http://$REGISTRY_ADDRESS for pulls ($hosts_dir/hosts.toml)"
    ;;
  status)
    check "on $REGISTRY_PUSH (laptop)" "http://$REGISTRY_PUSH/v2/"
    if minikube -p "$MINIKUBE_PROFILE" ssh -- curl -fsS -m 5 "http://$REGISTRY_ADDRESS/v2/" >/dev/null 2>&1; then
      echo "OK   registry answers on $REGISTRY_ADDRESS (node)"
    else
      echo "FAIL registry does not answer on $REGISTRY_ADDRESS (node)"; exit 1
    fi
    echo "     repositories: $(curl -fsS -m 5 "http://$REGISTRY_PUSH/v2/_catalog" | jq -c .repositories)"
    ;;
  down)
    docker stop "$name" >/dev/null && echo "OK   $name stopped"
    ;;
  *)
    echo "usage: $0 pin | up | trust | status | down" >&2
    exit 2
    ;;
esac