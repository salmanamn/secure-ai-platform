#!/usr/bin/env bash
# What an Azure evening actually cost (D44, D45): Cost Management's actual cost of the platform's two resource groups,
# per resource group and meter category, to four decimals, then the total. Project 4's cost.sh with Project 5's
# lesson: a total under a cent is checked again without the resource-group filter (--all), never written as 0.
# Charges arrive 8-48 hours after use: run it the day after the evening.
#   ./scripts/cost.sh FROM_DATE TO_DATE [--all]       dates as YYYY-MM-DD (UTC), both required (a fixed window)
set -euo pipefail
FROM=${1:?usage: $0 FROM_DATE TO_DATE [--all]}
TO=${2:?usage: $0 FROM_DATE TO_DATE [--all]}
ALL=${3:-}
[[ -z $ALL || $ALL == --all ]] || { echo "unknown option $ALL"; exit 2; }
SUB=$(az account show --query id -o tsv)
FILTER='{dimensions: {name: "ResourceGroupName", operator: "In", values: ["rg-aiplat-azure", "rg-aiplat-azure-nodes"]}}'
[[ $ALL == --all ]] && FILTER=null
BODY=$(jq -cn --arg from "${FROM}T00:00:00Z" --arg to "${TO}T23:59:59Z" "{
  type: \"ActualCost\", timeframe: \"Custom\", timePeriod: {from: \$from, to: \$to},
  dataset: {
    granularity: \"None\",
    aggregation: {cost: {name: \"Cost\", function: \"Sum\"}},
    grouping: [{type: \"Dimension\", name: \"ResourceGroupName\"}, {type: \"Dimension\", name: \"MeterCategory\"}],
    filter: $FILTER
  }} | if .dataset.filter == null then del(.dataset.filter) else . end")
RESULT=$(az rest --method post --body "$BODY" \
  --url "https://management.azure.com/subscriptions/$SUB/providers/Microsoft.CostManagement/query?api-version=2023-11-01")
echo "actual cost $FROM .. $TO (UTC), $([[ $ALL == --all ]] && echo 'every resource group' || echo 'rg-aiplat-azure and rg-aiplat-azure-nodes')"
# Columns by name (Cost Management decides their order): Cost, ResourceGroupName, MeterCategory, Currency.
# shellcheck disable=SC2016 # a jq program: $p and $i are jq variables
TABLE='.properties as $p | ($p.columns | map(.name) | to_entries | map({(.value): .key}) | add) as $i
  | $p.rows | map({cost: .[$i.Cost], rg: .[$i.ResourceGroupName], meter: .[$i.MeterCategory], cur: .[$i.Currency]})'
jq -r "$TABLE"' | .[] | "\(.cost)\t\(.cur)\t\(.rg)\t\(.meter)"' <<<"$RESULT" |
  awk -F'\t' '{printf "%10.4f %s  %-28s %s\n", $1, $2, $3, $4}'
TOTAL=$(jq -r "$TABLE"' | map(.cost) | add // 0' <<<"$RESULT")
CURRENCY=$(jq -r "$TABLE"' | .[0].cur // ""' <<<"$RESULT")
printf 'total: %.4f %s\n' "$TOTAL" "$CURRENCY"
if awk -v t="$TOTAL" 'BEGIN { exit !(t < 0.01) }'; then
  echo "WARN under a cent: charges may not have arrived yet; run it again tomorrow, and with --all (Project 5 lesson)"
fi
