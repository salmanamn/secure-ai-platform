#!/usr/bin/env bash
# Terraform helpers (D42). CI (.github/workflows/ci.yml, deploy.yml) runs the same commands as the laptop.
#
#   install-tools   CI only: Checkov (uv tool) and Conftest (checksum-verified), at versions.env's versions
#   static          fmt · validate (both envs) · Checkov per env · Conftest policy unit tests        (CI: iac-static)
#   wait-floci      wait until floci-az serves its TLS certificate
#   gate            the whole platform planned against floci-az -> Conftest -> iac_must_fail.py    (CI: iac-plan)
#                   --evidence FILE: also write the gate's output there (docs/evidence/m5-iac-gate.txt)
#   plan-azure      plan envs/azure with the shared remote state; ONLY while the stack is down (az login; tfvars)
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091  # versions.env: plain KEY=value lines
source versions.env

LOCAL=infra/envs/local
AZURE=infra/envs/azure
POLICY=infra/policy
export TF_IN_AUTOMATION=1 CHECKPOINT_DISABLE=1

install_tools() {
  local dir=${CONFTEST_DIR:-$HOME/.local/bin}
  uv tool install --quiet "checkov==${CHECKOV_VERSION}"
  CONFTEST_DIR=$dir ./scripts/install-conftest.sh
  # By its path: in CI the directory joins PATH only from the next step ($GITHUB_PATH).
  checkov --version && "$dir/conftest" --version | head -1
}

# envs/local has no backend: its init downloads the providers once; later runs reuse them (no registry access).
init_local() {
  [[ -d $LOCAL/.terraform/providers ]] || terraform -chdir="$LOCAL" init -input=false -no-color >/dev/null
}

static() {
  local d out rc=0
  [[ $(checkov --version) == "$CHECKOV_VERSION" ]] || { echo "FAIL checkov $(checkov --version) != $CHECKOV_VERSION (uv tool install checkov==$CHECKOV_VERSION)"; return 1; }
  [[ $(terraform version -json | jq -r .terraform_version) == "$TERRAFORM_VERSION" ]] || { echo "FAIL terraform is not $TERRAFORM_VERSION"; return 1; }

  terraform fmt -recursive -check -diff infra
  echo "OK   terraform fmt"

  init_local
  terraform -chdir="$LOCAL" validate -no-color >/dev/null
  echo "OK   terraform validate $LOCAL"
  # envs/azure: separate data dir (never touch its real backend init, Project 1 gotcha), providers copied
  # from envs/local with -plugin-dir, so this needs no registry access and no second download.
  TF_DATA_DIR=.terraform-validate terraform -chdir="$AZURE" init -backend=false -input=false -no-color \
    -plugin-dir="$PWD/$LOCAL/.terraform/providers" >/dev/null
  TF_DATA_DIR=.terraform-validate terraform -chdir="$AZURE" validate -no-color >/dev/null
  echo "OK   terraform validate $AZURE"

  out=$(mktemp)
  for d in "$LOCAL" "$AZURE"; do
    if checkov -d "$d" --framework terraform --compact --quiet --skip-download >"$out" 2>/dev/null; then
      echo "OK   checkov $d ($(grep -o 'Passed checks: [0-9]*, Failed checks: [0-9]*, Skipped checks: [0-9]*' "$out"))"
    else
      cat "$out"
      echo "FAIL checkov $d"
      rc=1
    fi
  done
  rm -f "$out"

  conftest verify --no-color --policy "$POLICY" | tail -1
  return $rc
}

wait_floci() {
  local i
  for i in $(seq 1 60); do
    if curl -sf http://localhost:4577/_floci/tls-cert -o /dev/null; then echo "OK   floci-az up (${i}x2s)"; return 0; fi
    sleep 2
  done
  echo "FAIL floci-az not reachable on :4577"
  return 1
}

floci_reachable() {
  curl -sf https://localhost:4577/metadata/endpoints >/dev/null || {
    echo "floci-az not reachable over TLS: docker compose up -d floci-az && ./scripts/trust-floci-cert.sh"
    exit 1
  }
}

gate() {
  local evidence=${1:-} log
  floci_reachable
  init_local
  log=$(mktemp)
  {
    echo "# Terraform gate (D42): the whole platform planned against floci-az 0.16.0, $(date -u +%FT%TZ)"
    echo "# terraform $(terraform version -json | jq -r .terraform_version), conftest $(conftest --version | head -1 | awk '{print $2}')"
    # A fresh plan of everything, tenants' services included. Plan only: floci-az can't create most of it.
    terraform -chdir="$LOCAL" plan -input=false -no-color -out=full.tfplan | grep -E '^Plan:'
    terraform -chdir="$LOCAL" show -json full.tfplan >"$LOCAL/plan.json"
    echo "resources by type:"
    jq -r '.resource_changes[] | select(.change.actions == ["create"]) | .type' "$LOCAL/plan.json" | sort | uniq -c | sed 's/^/  /'
    conftest test --no-color --policy "$POLICY" "$LOCAL/plan.json" | grep -E "^FAIL|tests,"
    python3 scripts/iac_must_fail.py "$LOCAL/plan.json"
  } 2>&1 | tee "$log"
  # The result lines, not a pipe's exit code (a pipe drops it): every check must have printed its success.
  grep -qE '^Plan: 104 to add, 0 to change, 0 to destroy' "$log" || { echo "FAIL expected 104 resources to add"; rm -f "$log"; exit 1; }
  if ! grep -qE ' 0 failures' "$log" || ! awk '/ mutations denied$/ { split($1, n, "/"); ok = (n[1] == n[2]) } END { exit !ok }' "$log"; then
    echo "FAIL the gate"
    rm -f "$log"
    exit 1
  fi
  if [[ -n $evidence ]]; then cp "$log" "$evidence" && echo "wrote $evidence"; fi
  rm -f "$log"
}

plan_azure() {
  [[ -f $AZURE/terraform.tfvars ]] || { echo "write $AZURE/terraform.tfvars first (M5 runbook, Step 9)"; exit 1; }
  init_local # envs/azure installs the same providers from envs/local: only the state account needs the network
  terraform -chdir="$AZURE" init -input=false -no-color -backend-config=backend.hcl \
    -plugin-dir="$PWD/$LOCAL/.terraform/providers" >/dev/null
  terraform -chdir="$AZURE" plan -input=false -no-color -out=azure.tfplan | grep -E '^Plan:|Error'
  terraform -chdir="$AZURE" show -json azure.tfplan >"$AZURE/plan.json"
  conftest test --no-color --policy "$POLICY" "$AZURE/plan.json" | grep -E "^FAIL|tests,"
}

case "${1:-}" in
  install-tools) install_tools ;;
  static) static ;;
  wait-floci) wait_floci ;;
  gate)
    if [[ ${2:-} == --evidence ]]; then gate "${3:?--evidence FILE}"; else gate; fi
    ;;
  plan-azure) plan_azure ;;
  *) echo "usage: $0 install-tools | static | wait-floci | gate [--evidence FILE] | plan-azure" >&2; exit 2 ;;
esac