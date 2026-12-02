#!/usr/bin/env bash
# Dispatch deploy.yml from the laptop, show the plan, approve the `azure` environment, follow the run (D42).
# Project 4's ci-deploy.sh, without its chart step (the platform's deploy steps come in M6).
#
# Usage: scripts/ci-deploy.sh apply [--tenants] | destroy [--tenants]
#   apply            the platform: spoke, AKS, ACR, roles, diagnostics (M6)
#   apply --tenants  the same plus the tenants' data services, vaults and identities (M7)
#   destroy          everything in state (a destroy plan covers it all, --tenants or not), then checks that both
#                    resource groups are gone
set -euo pipefail

ACTION=${1:?usage: $0 apply [--tenants] | destroy [--tenants]}
[[ $ACTION =~ ^(apply|destroy)$ ]] || { echo "unknown action $ACTION"; exit 2; }
TENANTS=false
if [[ ${2:-} == --tenants ]]; then TENANTS=true; elif [[ -n ${2:-} ]]; then echo "unknown option $2"; exit 2; fi
REPO=$(gh repo view --json nameWithOwner --jq .nameWithOwner)

since=$(date -u -d "-60 sec" +%Y-%m-%dT%H:%M:%SZ) # tolerate a little clock skew vs GitHub
gh workflow run deploy.yml --ref main -f action="$ACTION" -f tenant_services="$TENANTS"
RUN_ID=""
# Up to 5 minutes, and the event matched here: on 2026-12-02 `gh run list --event workflow_dispatch` returned none of
# the fresh runs the plain list showed (D48)
for _ in $(seq 1 100); do
  sleep 3
  RUN_ID=$(gh run list --workflow deploy.yml --limit 10 --json databaseId,createdAt,event \
    --jq "[.[] | select(.event == \"workflow_dispatch\" and .createdAt >= \"$since\")][0].databaseId // empty")
  [[ -n $RUN_ID ]] && break
done
[[ -n $RUN_ID ]] || { echo "FAIL the dispatched run didn't show up in 5 min: gh run list --workflow deploy.yml --limit 3 (cancel it before dispatching again)"; exit 1; }
URL="https://github.com/$REPO/actions/runs/$RUN_ID"
echo "run: $URL ($ACTION$([[ $TENANTS == true ]] && echo ', with the tenants'"'"' services'))"

job() { gh run view "$RUN_ID" --json jobs --jq ".jobs[] | select(.name==\"plan\") | .$1"; }
echo "waiting for the plan job (silent, 3-5 min; Ctrl+C here leaves the run waiting for approval: gh run cancel $RUN_ID)"
until [[ $(job status) == completed ]]; do sleep 10; done
# Job logs via API: available as soon as the job finishes, even while the run waits for approval.
gh api "repos/$REPO/actions/jobs/$(job databaseId)/logs" | grep -E 'Plan:|No changes|tests,|^.{29}FAIL' | cut -c30- || true
[[ $(job conclusion) == success ]] || { echo "plan failed: $URL"; exit 1; }

for _ in $(seq 1 30); do
  [[ $(gh api "repos/$REPO/actions/runs/$RUN_ID/pending_deployments" --jq length) -gt 0 ]] && break
  if [[ $(gh run view "$RUN_ID" --json status --jq .status) == completed ]]; then
    echo "no changes, nothing to approve"
    exit 0
  fi
  sleep 5
done

read -rp "Approve $ACTION? [y/N] " ok
STATE=$([[ ${ok:-n} == y ]] && echo approved || echo rejected)
ENV_ID=$(gh api "repos/$REPO/environments/azure" --jq .id)
BODY=$(printf '{"environment_ids":[%s],"state":"%s","comment":"%s via ci-deploy.sh"}' "$ENV_ID" "$STATE" "$ACTION")
STATUS=$(gh api -X POST -i "repos/$REPO/actions/runs/$RUN_ID/pending_deployments" --input - <<<"$BODY" 2>&1 | head -n 1) || true
echo "approval POST: $STATUS"

sleep 3
RECORDED=$(gh api "repos/$REPO/actions/runs/$RUN_ID/approvals" --jq "[.[] | select(.state==\"$STATE\")] | length")
[[ $RECORDED -gt 0 ]] || { echo "approval not recorded; approve in the browser: $URL"; exit 1; }
echo "$STATE"

[[ $STATE == approved ]] && gh run watch "$RUN_ID" --exit-status --interval 15 >/dev/null && echo "run succeeded: $URL"