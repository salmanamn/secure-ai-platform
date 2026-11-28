#!/usr/bin/env bash
# Platform components on the current kubectl context (D5, D10).
#
# Usage: ./scripts/platform.sh namespaces   the platform's own namespaces (keda), before Gatekeeper labels them (D22)
#        ./scripts/platform.sh gatekeeper   Gatekeeper from its Helm chart, version from versions.env
#        ./scripts/platform.sh policy       the generated templates, then the constraints, then wait until enforced
#        ./scripts/platform.sh tenants      the platform roles, then each tenant's generated objects (D15, D16)
#        ./scripts/platform.sh keda         KEDA from its Helm chart, then the tenants' trigger authentications (D22)
#        ./scripts/platform.sh images NAME  pull a release's images into the node, by digest (D29, D30)
#        ./scripts/platform.sh tenant NAME  a tenant's Secrets, then its rendered release (D25, D26)
#        ./scripts/platform.sh status       templates, constraints and their audit violations
set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck disable=SC1091  # versions.env: plain KEY=value lines
source versions.env

constraints=(policy/gatekeeper/rules/*/constraint.yaml)

apply_retry() { # file: a constraint's kind exists a few seconds after its template reports created
  for _ in $(seq 10); do
    kubectl apply -f "$1" >/dev/null 2>&1 && return 0
    sleep 3
  done
  kubectl apply -f "$1" # the last try shows the error
}

wait_enforced() { # kind name: every Gatekeeper pod reports the constraint enforced (up to 2 minutes)
  local kind=$1 name=$2
  for _ in $(seq 60); do
    if kubectl get "$kind" "$name" -o json |
      jq -e '(.status.byPod // []) | length > 0 and all(.enforced == true)' >/dev/null 2>&1; then
      echo "OK   $name enforced"
      return 0
    fi
    sleep 2
  done
  echo "FAIL $name not enforced after 2 minutes: kubectl get $kind $name -o yaml"
  return 1
}

case "${1:-}" in
  namespaces)
    kubectl apply -f platform/cluster/namespaces.yaml
    ;;
  gatekeeper)
    helm repo add gatekeeper https://open-policy-agent.github.io/gatekeeper/charts --force-update >/dev/null
    helm upgrade --install gatekeeper gatekeeper/gatekeeper --version "$GATEKEEPER_VERSION" \
      --namespace gatekeeper-system --create-namespace -f platform/gatekeeper/values.yaml --wait --timeout 10m >/dev/null
    for d in gatekeeper-controller-manager gatekeeper-audit; do
      kubectl -n gatekeeper-system rollout status "deploy/$d" --timeout=180s >/dev/null
    done
    echo "OK   gatekeeper $GATEKEEPER_VERSION: $(kubectl get ns kube-system -o jsonpath='{.metadata.labels.admission\.gatekeeper\.sh/ignore}') on kube-system"
    ;;
  policy)
    kubectl apply -f policy/gatekeeper/templates/ >/dev/null
    for t in policy/gatekeeper/templates/*.yaml; do
      name=$(basename "$t" .yaml)
      kubectl wait --for=jsonpath='{.status.created}'=true "constrainttemplate/$name" --timeout=120s >/dev/null
      echo "OK   template $name created"
    done
    for c in "${constraints[@]}"; do
      apply_retry "$c"
    done
    for c in "${constraints[@]}"; do
      kind=$(awk '/^kind:/ {print $2; exit}' "$c")
      name=$(awk '/^  name:/ {print $2; exit}' "$c")
      wait_enforced "${kind,,}" "$name"
    done
    ;;
  tenants)
    kubectl apply -f platform/cluster/roles.yaml
    for f in platform/generated/*.yaml; do
      kubectl apply -f "$f"
    done
    ;;
  keda)
    helm repo add kedacore https://kedacore.github.io/charts --force-update >/dev/null
    helm upgrade --install keda kedacore/keda --version "$KEDA_VERSION" --namespace keda \
      -f platform/keda/values.yaml --wait --timeout 10m >/dev/null
    for d in keda-operator keda-operator-metrics-apiserver keda-admission-webhooks; do
      kubectl -n keda rollout status "deploy/$d" --timeout=180s >/dev/null
    done
    kubectl apply -f platform/keda/trigger-authentications.yaml >/dev/null
    echo "OK   keda $KEDA_VERSION: $(kubectl get clustertriggerauthentications -o name | wc -l) cluster trigger authentication(s)"
    ;;
  tenant)
    name=${2:?usage: $0 tenant NAME}
    uv run python scripts/tenant_secrets.py "$name"
    # -n: a chart that names no namespace gets the tenant's; one that names another is refused by kubectl
    kubectl apply -n "$name" -f "platform/rendered/$name.yaml"
    ;;
  images)
    name=${2:?usage: $0 images NAME}
    # pre-pull the release's images into the node by digest (M1 lesson: before anything waits on them)
    for ref in $(uv run python scripts/render_tenants.py --images "$name"); do
      for attempt in 1 2 3 4 5; do
        minikube -p "$MINIKUBE_PROFILE" ssh -- sudo timeout 900 crictl pull "$ref" >/dev/null 2>&1 && break
        [[ $attempt == 5 ]] && { echo "FAIL pull $ref"; exit 1; }
        sleep 10
      done
      echo "OK   on the node: $ref"
    done
    ;;
  status)
    kubectl get constrainttemplates
    kubectl get constraints
    ;;
  *)
    echo "usage: $0 namespaces | gatekeeper | policy | tenants | keda | images NAME | tenant NAME | status" >&2
    exit 2
    ;;
esac