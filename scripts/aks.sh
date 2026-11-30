#!/usr/bin/env bash
# The platform on AKS from the laptop (D45): the operator's kubectl and helm, signed in with Entra ID through
# kubelogin, over the API server's authorized range (your /32, D36). CI only applies and destroys the Terraform.
#
#   ./scripts/aks.sh settings          names from Terraform's output (remote state); starts a new evidence log
#   ./scripts/aks.sh credentials       kubeconfig for the cluster, converted to Entra sign-in; who you are, the node
#   ./scripts/aks.sh run-command       one `az aks command invoke` (CI's path to the API server): its exit code and
#                                      the labels of aks-command, the namespace AKS starts its pod in
#   ./scripts/aks.sh platform          platform.sh namespaces, gatekeeper, policy, tenants, keda with PLATFORM_TARGET=aks
#   ./scripts/aks.sh registry          a probe image pushed into ACR: by tag refused, by digest pulled by the node
#                                      through the private endpoint (ACR's public side answers your /32 only)
#   ./scripts/aks.sh status            versions, Gatekeeper's replicas and budget, constraints and audit violations
#   ./scripts/aks.sh evidence FILE     the OK/FAIL lines of this evening's steps, with a header, into FILE
#   ./scripts/aks.sh forget            remove the cluster from your kubeconfig (after the destroy)
#
# Needs az (signed in as yourself), terraform (envs/azure initialised with its backend), jq, kubectl, kubelogin, helm,
# uv. Session files in ~/.cache/aiplat-aks (a WSL restart clears /tmp, not ~).
set -euo pipefail
cd "$(dirname "$0")/.."

WORK=${XDG_CACHE_HOME:-$HOME/.cache}/aiplat-aks
SETTINGS=$WORK/settings.json
LOG=$WORK/evidence.log  # the steps' lines, in order (settings starts it again)
STATUS=$WORK/status.log # the last `status` only: an early run (audit not done yet) is replaced by the next one
# The probe image of scripts/check_tenancy.py (a unit test keeps the two equal): python3, from an allowed registry.
PROBE_IMAGE=mcr.microsoft.com/azurelinux/base/python:3.12.16-2-azl3.0.20261120
PROBE_REPO=probe/python
mkdir -p "$WORK"

setting() { jq -er ".$1" "$SETTINGS"; }

# A line for the screen and, without escape sequences or anything after an `@`, for the evidence log.
log() {
  echo "$1"
  printf '%s\n' "$1" | sed -E $'s/\033[^\a]*\a//g; s/\033\\[[0-9;]*[A-Za-z]//g; s/[^ ]*@[^ ]*/<masked>/g' >>"${LOG_TO:-$LOG}"
}

on_aks() {
  [[ $(kubectl config current-context 2>/dev/null) == "$(setting cluster)" ]] ||
    { echo "FAIL the kubectl context is not $(setting cluster): ./scripts/aks.sh credentials"; exit 2; }
}

settings() {
  terraform -chdir=infra/envs/azure output -json summary >"$SETTINGS"
  [[ -n $(jq -r '.cluster // ""' "$SETTINGS") ]] || { echo "FAIL no cluster in Terraform's output: is the stack up?"; exit 1; }
  : >"$LOG"
  : >"$STATUS"
  for key in resource_group cluster registry pe_subnet_prefix tenant_services; do
    echo "OK   $key: $(setting "$key")"
  done
}

credentials() {
  az aks get-credentials --resource-group "$(setting resource_group)" --name "$(setting cluster)" --overwrite-existing --only-show-errors
  kubelogin convert-kubeconfig -l azurecli # Entra token from the az CLI's sign-in (local accounts are off, D38)
  kubectl config use-context "$(setting cluster)" >/dev/null
  echo "OK   context $(kubectl config current-context), signed in as $(kubectl auth whoami -o jsonpath='{.status.userInfo.username}')"
  log "OK   server $(kubectl version -o json | jq -r .serverVersion.gitVersion), $(kubectl get nodes --no-headers | wc -l) node(s): $(kubectl get nodes -o jsonpath='{.items[0].metadata.labels.node\.kubernetes\.io/instance-type}')"
}

run_command() {
  local out code labels started finished
  # The command runs in a pod in aks-command; it prints that namespace's labels and checks it can list namespaces.
  out=$(az aks command invoke --resource-group "$(setting resource_group)" --name "$(setting cluster)" \
    --command "kubectl get namespace aks-command -o jsonpath='{.metadata.labels}' && kubectl get namespaces --no-headers | wc -l" \
    -o json 2>&1) || { log "FAIL run command: $(tail -1 <<<"$out")"; return 1; }
  code=$(jq -r '.exitCode' <<<"$out")
  labels=$(jq -r '.logs' <<<"$out" | head -1)
  started=$(date -d "$(jq -r '.startedAt' <<<"$out")" +%s)
  finished=$(date -d "$(jq -r '.finishedAt' <<<"$out")" +%s)
  if [[ $code == 0 ]]; then
    log "OK   run command: exit 0 in $((finished - started)) s; gatekeeper $(kubectl -n gatekeeper-system get deploy gatekeeper-controller-manager -o jsonpath='{.status.readyReplicas}' 2>/dev/null || echo absent); aks-command labels $labels"
  else
    log "FAIL run command: exit $code: $(jq -r '.logs' <<<"$out" | tail -3 | tr '\n' ' ')"
    return 1
  fi
}

platform() {
  on_aks
  local step
  for step in namespaces gatekeeper policy tenants keda; do
    PLATFORM_TARGET=aks PLATFORM_REGISTRY="$(setting registry)/" ./scripts/platform.sh "$step" |
      while IFS= read -r line; do if [[ $line == OK* || $line == FAIL* ]]; then log "$line"; else echo "$line"; fi; done
  done
}

probe_pod() { # name image: a restricted pod in triage that sleeps (the platform's rules hold for it like any other)
  jq -n --arg name "$1" --arg image "$2" '{apiVersion: "v1", kind: "Pod",
    metadata: {name: $name, namespace: "triage", labels: {"platform.lab/probe": "registry"}},
    spec: {automountServiceAccountToken: false,
      securityContext: {runAsNonRoot: true, runAsUser: 65532, seccompProfile: {type: "RuntimeDefault"}},
      containers: [{name: "probe", image: $image, command: ["python3", "-c", "import time; time.sleep(900)"],
        securityContext: {allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: ["ALL"]}},
        resources: {requests: {cpu: "10m", memory: "32Mi"}, limits: {memory: "64Mi"}}}]}}'
}

registry() {
  on_aks
  local name server tag digest out address host pe
  name=$(setting registry_name)
  server=$(setting registry)
  pe=$(setting pe_subnet_prefix)
  tag=${PROBE_IMAGE##*:}
  # ACR's public side answers your /32 only, and `az acr import` runs from ACR's service, so the network rule
  # refuses it (2026-11-30). The laptop copies the image, as it copies releases (D39). Docker Desktop must run.
  docker pull -q --platform linux/amd64 "$PROBE_IMAGE" >/dev/null
  docker tag "$PROBE_IMAGE" "$server/$PROBE_REPO:$tag"
  az acr login --name "$name" --output none >/dev/null
  docker push -q "$server/$PROBE_REPO:$tag" >/dev/null
  digest=$(az acr repository show --name "$name" --image "$PROBE_REPO:$tag" --query digest -o tsv)
  log "OK   pushed $PROBE_REPO:$tag from the laptop into the registry (digest ${digest:0:19}…)"

  out=$(probe_pod registry-probe-tag "$server/$PROBE_REPO:$tag" | kubectl apply --dry-run=server -f - 2>&1) || true
  if grep -q '\[platform-allowed-images\].*pull it by digest' <<<"$out"; then
    log "OK   registry image by tag: denied by platform-allowed-images (digest only)"
  else
    log "FAIL registry image by tag: expected denied by platform-allowed-images, seen: $(tail -1 <<<"$out")"
  fi

  kubectl -n triage delete pod registry-probe --ignore-not-found --wait=true >/dev/null
  probe_pod registry-probe "$server/$PROBE_REPO@$digest" | kubectl apply -f - >/dev/null
  if kubectl -n triage wait --for=condition=Ready pod/registry-probe --timeout=180s >/dev/null 2>&1; then
    log "OK   registry image by digest: admitted, pulled by the node, pod Ready"
  else
    log "FAIL registry image by digest: pod not Ready: $(kubectl -n triage get pod registry-probe -o jsonpath='{.status.containerStatuses[0].state.waiting.reason}')"
  fi
  for host in "$server" "$name.$(az acr show --name "$name" --query location -o tsv).data.azurecr.io"; do
    address=$(kubectl -n triage exec registry-probe -- python3 -c "import socket,sys; print(socket.getaddrinfo(sys.argv[1], 443)[0][4][0])" "$host" 2>/dev/null || echo failed)
    if python3 -c "import ipaddress,sys; sys.exit(ipaddress.ip_address(sys.argv[1]) not in ipaddress.ip_network(sys.argv[2]))" "$address" "$pe" 2>/dev/null; then
      log "OK   ${host/$name/<registry>} resolves to $address, in the endpoints' subnet $pe"
    else
      log "FAIL ${host/$name/<registry>} resolves to $address, expected an address in $pe"
    fi
  done
  kubectl -n triage delete pod registry-probe --wait=false >/dev/null
}

status() {
  on_aks
  local ready pdb kind
  : >"$STATUS"
  export LOG_TO=$STATUS
  ready=$(kubectl -n gatekeeper-system get deploy gatekeeper-controller-manager -o jsonpath='{.status.readyReplicas}/{.spec.replicas}')
  pdb=$(kubectl -n gatekeeper-system get pdb gatekeeper-controller-manager -o jsonpath='{.spec.minAvailable}')
  log "OK   gatekeeper $(kubectl -n gatekeeper-system get deploy gatekeeper-controller-manager -o jsonpath='{.spec.template.spec.containers[0].image}' | sed 's|.*/||'): controller $ready ready, budget minAvailable $pdb, webhook failurePolicy $(kubectl get validatingwebhookconfiguration gatekeeper-validating-webhook-configuration -o jsonpath='{.webhooks[0].failurePolicy}')"
  log "OK   keda $(kubectl -n keda get deploy keda-operator -o jsonpath='{.spec.template.spec.containers[0].image}' | sed 's|.*/||'): $(kubectl -n keda get deploy -o json | jq '[.items[] | select(.status.readyReplicas == .spec.replicas)] | length')/3 deployments ready"
  for kind in $(kubectl get constrainttemplates -o jsonpath='{.items[*].spec.crd.spec.names.kind}'); do
    kubectl get "${kind,,}" -o json | jq -r --arg kind "$kind" '.items[] | "\(.metadata.name) \(.status.totalViolations // "n/a") \([.status.byPod[]? | select(.enforced)] | length)"' |
      while read -r name violations enforced; do
        if [[ $violations == 0 ]]; then
          log "OK   $name: enforced by $enforced pod(s), 0 audit violations"
        elif [[ $violations == n/a ]]; then
          log "FAIL $name: enforced by $enforced pod(s), no audit run yet (the audit runs every 60 s: repeat in a minute)"
        else
          log "FAIL $name: enforced by $enforced pod(s), $violations audit violation(s): kubectl get ${kind,,} $name -o yaml"
        fi
      done
  done
  log "OK   namespaces: $(kubectl get namespaces -o jsonpath='{.items[*].metadata.name}')"
}

evidence() {
  local file=${1:?usage: $0 evidence FILE}
  {
    echo "# The platform on AKS from the laptop (scripts/aks.sh), $(date -u +%Y-%m-%dT%H:%MZ)"
    echo "cluster: $(setting cluster), registry: <registry> (ACR), node subnet endpoints: $(setting pe_subnet_prefix)"
    cat "$LOG" "$STATUS"
    echo "$(cat "$LOG" "$STATUS" | grep -c '^OK') OK, $(cat "$LOG" "$STATUS" | grep -c '^FAIL' || true) FAIL"
  } >"$file"
  sed -i "s/$(setting registry_name)/<registry>/g" "$file"
  echo "wrote $file: $(tail -1 "$file")"
}

forget() {
  local cluster user
  cluster=$(setting cluster)
  user=$(kubectl config view -o jsonpath="{.contexts[?(@.name==\"$cluster\")].context.user}")
  kubectl config delete-context "$cluster" >/dev/null 2>&1 || true
  kubectl config delete-cluster "$cluster" >/dev/null 2>&1 || true
  [[ -n $user ]] && kubectl config delete-user "$user" >/dev/null 2>&1 || true
  echo "OK   $cluster removed from your kubeconfig; contexts left: $(kubectl config get-contexts -o name | tr '\n' ' ')"
}

case ${1:-} in
  settings) settings ;;
  credentials) credentials ;;
  run-command) run_command ;;
  platform) platform ;;
  registry) registry ;;
  status) status ;;
  evidence) evidence "${2:-}" ;;
  forget) forget ;;
  *) echo "usage: $0 settings | credentials | run-command | platform | registry | status | evidence FILE | forget" >&2; exit 2 ;;
esac
