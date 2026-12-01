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
#
# The target is the laptop's minikube unless PLATFORM_TARGET=aks (scripts/aks.sh sets it, D45): then Gatekeeper gets
# platform/gatekeeper/values-aks.yaml on top of values.yaml, platform-allowed-images gets the registry in
# PLATFORM_REGISTRY (the ACR login server and a slash), and `images` refuses (ACR is filled by scripts/aks.sh).
# Each target refuses the other's kubectl context, so a laptop step can't land on AKS or the reverse.
set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck disable=SC1091  # versions.env: plain KEY=value lines
source versions.env

constraints=(policy/gatekeeper/rules/*/constraint.yaml)
TARGET=${PLATFORM_TARGET:-laptop}
WORK=${XDG_CACHE_HOME:-$HOME/.cache}/aiplat-aks # not /tmp: WSL clears it on restart

check_target() {
  local context
  context=$(kubectl config current-context 2>/dev/null || true)
  case $TARGET in
    laptop)
      [[ $context != aks-* ]] || { echo "FAIL context $context is an AKS cluster: PLATFORM_TARGET=aks (scripts/aks.sh)"; exit 2; }
      ;;
    aks)
      [[ $context == aks-* ]] || { echo "FAIL PLATFORM_TARGET=aks but the context is ${context:-none}"; exit 2; }
      [[ ${PLATFORM_REGISTRY:-} == */ ]] || { echo "FAIL PLATFORM_TARGET=aks needs PLATFORM_REGISTRY=<login server>/"; exit 2; }
      ;;
    *)
      echo "FAIL PLATFORM_TARGET must be laptop or aks, not $TARGET"
      exit 2
      ;;
  esac
}

constraint_file() { # the file to apply for a constraint: on AKS, platform-allowed-images with the registry (D45)
  if [[ $TARGET == aks && $1 == */allowed-images/constraint.yaml ]]; then
    mkdir -p "$WORK"
    uv run python scripts/build_policy.py --with-registry "$PLATFORM_REGISTRY" >"$WORK/allowed-images.yaml"
    echo "$WORK/allowed-images.yaml"
  else
    echo "$1"
  fi
}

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

[[ -z ${1:-} ]] || check_target

case "${1:-}" in
  namespaces)
    kubectl apply -f platform/cluster/namespaces.yaml
    ;;
  gatekeeper)
    values=(-f platform/gatekeeper/values.yaml)
    if [[ $TARGET == aks ]]; then values+=(-f platform/gatekeeper/values-aks.yaml); fi
    helm repo add gatekeeper https://open-policy-agent.github.io/gatekeeper/charts --force-update >/dev/null
    helm upgrade --install gatekeeper gatekeeper/gatekeeper --version "$GATEKEEPER_VERSION" \
      --namespace gatekeeper-system --create-namespace "${values[@]}" --wait --timeout 10m >/dev/null
    for d in gatekeeper-controller-manager gatekeeper-audit; do
      kubectl -n gatekeeper-system rollout status "deploy/$d" --timeout=180s >/dev/null
    done
    echo "OK   gatekeeper $GATEKEEPER_VERSION ($TARGET): $(kubectl -n gatekeeper-system get deploy gatekeeper-controller-manager -o jsonpath='{.status.readyReplicas}') controller replica(s) ready, $(kubectl get ns kube-system -o jsonpath='{.metadata.labels.admission\.gatekeeper\.sh/ignore}') on kube-system"
    ;;
  policy)
    kubectl apply -f policy/gatekeeper/templates/ >/dev/null
    for t in policy/gatekeeper/templates/*.yaml; do
      name=$(basename "$t" .yaml)
      kubectl wait --for=jsonpath='{.status.created}'=true "constrainttemplate/$name" --timeout=120s >/dev/null
      echo "OK   template $name created"
    done
    for c in "${constraints[@]}"; do
      apply_retry "$(constraint_file "$c")"
    done
    if [[ $TARGET == aks ]]; then echo "OK   platform-allowed-images: $PLATFORM_REGISTRY added, digest only"; fi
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
    values=(-f platform/keda/values.yaml)
    auths=platform/keda/trigger-authentications.yaml
    if [[ $TARGET == aks ]]; then # KEDA's workload identity (D47): the stack's ids from scripts/aks.sh
      [[ -n ${PLATFORM_KEDA_CLIENT_ID:-} && -n ${PLATFORM_TENANT_ID:-} ]] ||
        { echo "FAIL PLATFORM_TARGET=aks needs PLATFORM_KEDA_CLIENT_ID and PLATFORM_TENANT_ID (scripts/aks.sh)"; exit 2; }
      values+=(-f platform/keda/values-aks.yaml --set "podIdentity.azureWorkload.clientId=$PLATFORM_KEDA_CLIENT_ID")
      values+=(--set "podIdentity.azureWorkload.tenantId=$PLATFORM_TENANT_ID")
      auths=platform/keda/trigger-authentications-aks.yaml
    fi
    helm repo add kedacore https://kedacore.github.io/charts --force-update >/dev/null
    helm upgrade --install keda kedacore/keda --version "$KEDA_VERSION" --namespace keda \
      "${values[@]}" --wait --timeout 10m >/dev/null
    for d in keda-operator keda-operator-metrics-apiserver keda-admission-webhooks; do
      kubectl -n keda rollout status "deploy/$d" --timeout=180s >/dev/null
    done
    kubectl apply -f "$auths" >/dev/null
    echo "OK   keda $KEDA_VERSION: $(kubectl get clustertriggerauthentications -o name | wc -l) cluster trigger authentication(s)"
    ;;
  tenant)
    name=${2:?usage: $0 tenant NAME}
    [[ $TARGET == laptop ]] || { echo "FAIL tenant is the laptop's path; on AKS: scripts/aks.sh tenant $name"; exit 2; }
    uv run python scripts/tenant_secrets.py "$name"
    # -n: a chart that names no namespace gets the tenant's; one that names another is refused by kubectl
    kubectl apply -n "$name" -f "platform/rendered/$name.yaml"
    ;;
  images)
    name=${2:?usage: $0 images NAME}
    [[ $TARGET == laptop ]] || { echo "FAIL images is the laptop's registry path; on AKS: scripts/aks.sh"; exit 2; }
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
