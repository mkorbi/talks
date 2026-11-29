#!/usr/bin/env bash
# Milestone 3 check: run catalog requests through server-side dry-run, exactly
# as the platform MCP server will, and compare verdicts with expectations.
# Nothing is created. Run it with team checkout's requests removed to see the
# exact budget numbers of the stage script (make example-delete).
. "$(dirname "$0")/lib.sh"
set +e

# dry_run <yaml>: prints "allowed <risk-class>" or "denied <policy messages>".
dry_run() {
  local out
  if out=$(kubectl create --dry-run=server -o json -f - 2>&1 <<<"$1"); then
    echo "allowed $(jq -r '.metadata.annotations["factory.demo/risk-class"] // "?"' <<<"$out")"
  else
    # Kyverno: '... denied the request: Policy <name> failed: <message>' per failing
    # policy. Keep only our messages, one per line, as the MCP server will.
    echo "denied $(sed -E 's/.*denied the request: //; s/Policy [a-z0-9-]+ failed: //g' <<<"$out")"
  fi
}

db() { # db <team> <size|-> <region> <dataClass>
  cat <<EOF
apiVersion: catalog.factory.demo/v1alpha1
kind: PostgresDatabase
metadata: { name: guardrail-check, namespace: team-$1 }
spec:
  team: $1
$( [ "$2" != - ] && echo "  size: $2" )
  region: $3
  dataClass: $4
  justification: Dry-run check of the guardrails.
EOF
}

preview() { # preview <team> <region>
  cat <<EOF
apiVersion: catalog.factory.demo/v1alpha1
kind: PreviewEnvironment
metadata: { name: guardrail-check }
spec: { team: $1, service: checkout, branch: main, region: $2 }
EOF
}

checkout_empty=false
[ -z "$(kubectl get postgresdatabases,previewenvironments -A -o jsonpath='{.items[?(@.spec.team=="checkout")].metadata.name}')" ] && checkout_empty=true
BRIEF='Denied by policy budget-ceiling: size M costs 6.40 EUR/day, team checkout has 5.00 EUR/day left. Allowed sizes: XS, S.'

pass=0; fail=0
# check <description> <expected: allowed:<risk> | denied:<substring>> <yaml>
check() {
  local desc=$1 want=$2 got verdict detail ok=false
  got=$(dry_run "$3"); verdict=${got%% *}; detail=${got#* }
  case "$want" in
    allowed:*) [ "$verdict" = allowed ] && [ "$detail" = "${want#allowed:}" ] && ok=true ;;
    denied:*) [ "$verdict" = denied ] && [[ "$detail" == *"${want#denied:}"* ]] && ok=true ;;
  esac
  if $ok; then pass=$((pass + 1)); printf '%s ok%s  %-46s %s\n' "$C_G" "$C_0" "$desc" "$verdict"
  else fail=$((fail + 1)); printf '%sERR%s %-46s %s (expected %s)\n' "$C_R" "$C_0" "$desc" "$verdict" "$want"; fi
  if [ "$verdict" = allowed ]; then printf '       risk-class: %s\n' "$detail"
  else printf '%s\n' "$detail" | sed 's/^/       /'; fi
}

log "team checkout (EU-only, budget 5.00 EUR/day)"
if $checkout_empty; then
  check "PostgresDatabase M"                      "denied:$BRIEF"                 "$(db checkout M eu internal)"
else
  warn "team checkout has requests, so the budget left is below 5.00 (make example-delete for the stage numbers)"
  check "PostgresDatabase M"                      "denied:size M costs 6.40 EUR/day, team checkout has" "$(db checkout M eu internal)"
fi
check "PostgresDatabase L"                        "denied:size L costs 12.80 EUR/day" "$(db checkout L eu internal)"
check "PostgresDatabase S"                        "allowed:low"                   "$(db checkout S eu internal)"
check "PostgresDatabase, no size (catalog default)" "allowed:low"                 "$(db checkout - eu internal)"
check "PostgresDatabase XS confidential"          "allowed:high"                  "$(db checkout XS eu confidential)"
check "PostgresDatabase S in region us"           "denied:team checkout is EU-only" "$(db checkout S us internal)"
check "PostgresDatabase M in region us"           "denied:Allowed regions: eu"    "$(db checkout M us internal)"
check "PreviewEnvironment"                        "allowed:low"                   "$(preview checkout eu)"
check "PreviewEnvironment in region us"           "denied:team checkout is EU-only" "$(preview checkout us)"

log "team payments (any region, budget 20.00 EUR/day)"
check "PostgresDatabase M in region us"           "allowed:medium"                "$(db payments M us internal)"
check "PostgresDatabase L confidential"           "allowed:high"                  "$(db payments L eu confidential)"
check "PostgresDatabase S confidential in us"     "denied:dataClass confidential must stay in region eu" "$(db payments S us confidential)"

echo
if [ "$fail" -eq 0 ]; then ok "$pass of $pass guardrail checks as expected"; else die "$fail of $((pass + fail)) guardrail checks failed"; fi
