#!/usr/bin/env bash
# Act III: the optimizer improves the line, not an instance. It reads 7 days of
# (seeded) preview-database utilization through factory.metrics and proposes a
# change of the catalog defaults; the platform adds the projected effect on
# cost per unit to the pull request, and the platform team has to approve it.
#   make act3                 run the optimizer, print and open its PR
#   NO_BROWSER=1 make act3    the same without opening the browser
#   ACT3_APPROVE=1 ...        also approve as the presenter (platform-team) and
#                             check that new requests get the new defaults
. "$(dirname "$0")/../bootstrap/lib.sh"
load_creds
load_tokens
cluster_exists || die "the cluster is not running, run make up"
repo="/repos/$GITEA_ORG/$GITOPS_REPO"
call() { uv run -q --project "$ROOT/mcp-platform" python "$ROOT/demo/platform_call.py" "$@"; }
pr_json() { gitea_as "$MERGE_BOT_TOKEN" GET "$repo/pulls/$1"; }
start=$(date +%s)

log "Act III: checking the start state"
"$ROOT/demo/restore-defaults.sh"
"$ROOT/agents/optimizer/seed/load.sh"
fleet=$(call optimizer factory.metrics '{"window": "7d", "fleet": true}' | jq -c .fleet)
jq -r '"       \(.summary.databases) preview databases over 7 days, \(.summary.usingDefaultSize) on the default size \(.currentDefaults.size), \(.summary.idleMostOfTheTime) idle more than 90% of the time",
       "       defaults: size \(.currentDefaults.size), scale to zero \(if .currentDefaults.scaleToZeroAfterIdleMinutes == 0 then "never" else "after \(.currentDefaults.scaleToZeroAfterIdleMinutes) min" end); cost per unit \(.current.costPerUnitEur) EUR (one database, one day)"' <<<"$fleet"
last_pr=$(gitea_as "$MERGE_BOT_TOKEN" GET "$repo/pulls?state=all&limit=1" | jq -r '.[0].number // 0')

echo
log "running the optimizer (in real life nightly) with model $(agent_model)"
job="optimizer-$(date +%Y%m%d-%H%M%S)"
kubectl -n factory-platform create job "$job" --from=cronjob/optimizer >/dev/null
job_done() {
  [ "$(kubectl -n factory-platform get job "$job" -o jsonpath='{.status.succeeded}{.status.failed}')" != "" ]
}
retry "${ACT3_TIMEOUT:-600}" "optimizer job $job" job_done
result=$(kubectl -n factory-platform logs "job/$job" | grep '"event": "run"' | tail -1)
[ "$(kubectl -n factory-platform get job "$job" -o jsonpath='{.status.succeeded}')" = 1 ] \
  || die "the optimizer failed: ${result:-see kubectl -n factory-platform logs job/$job}"
ok "optimizer finished after $(($(date +%s) - start))s: $(jq -r '[.calls[].tool] | join(" -> ")' <<<"$result")"
number=$(gitea_as "$MERGE_BOT_TOKEN" GET "$repo/pulls?state=open&limit=50" | jq -r --argjson after "$last_pr" \
  '[.[] | select(.number > $after and any(.labels[]; .name == "kind/composition")
     and any(.labels[]; .name == "agent/optimizer"))][0].number // empty')
[ -n "$number" ] || die "the optimizer opened no pull request: $(jq -r .final <<<"$result")"
pr=$(pr_json "$number")
url="$GITEA_URL/$GITEA_ORG/$GITOPS_REPO/pulls/$number"
ok "PR #$number: $(jq -r .title <<<"$pr" | cut -c1-110)"
echo "       labels: $(jq -r '[.labels[].name] | join(", ")' <<<"$pr")"
jq -r '.body | split("\n") | map(select(startswith("| Default size") or startswith("| Scale to zero")
  or startswith("| Cost per unit") or startswith("| Fleet cost"))) | .[] | "       " + .' <<<"$pr"

if [ -z "${ACT3_APPROVE:-}" ]; then
  if [ -z "${NO_BROWSER:-}" ]; then
    opener=$(command -v open || command -v xdg-open || true)
    [ -n "$opener" ] && "$opener" "$url"
  fi
  cat <<EOF

${C_B}Act III: the line change waits for the platform team.${C_0}
  Pull request  $url
  It changes the catalog defaults, so the merge bot waits for platform-team.
  Approve it as $PRESENTER_USER (platform-team, password in .state/credentials.env);
  every request after that, from any team, is built with the new defaults.
EOF
  exit 0
fi

# --- rehearsal: approve as platform-team and check the line changed ----------
sleep 5
[ "$(pr_json "$number" | jq -r .merged)" = false ] || die "PR #$number was merged without the platform team"
ok "PR #$number waits for platform-team"
curl -sS --fail-with-body -o /dev/null -u "$PRESENTER_USER:$PRESENTER_PASSWORD" -H 'Content-Type: application/json' \
  -d '{"event": "APPROVED", "body": "Approved for platform-team in the Act III rehearsal."}' \
  "$GITEA_URL/api/v1$repo/pulls/$number/reviews"
merged() { pr_json "$number" | jq -e .merged >/dev/null; }
retry 60 "merge bot merges PR #$number" merged
sha=$(pr_json "$number" | jq -r .merge_commit_sha)
retry 120 "Argo CD platform-config at ${sha:0:12}" app_at_head platform-config "$sha"
after=$(call optimizer factory.metrics '{"window": "7d", "fleet": true}' | jq -c .fleet.currentDefaults)
ok "merged after the platform-team approval; the line now defaults to size $(jq -r .size <<<"$after"), scale to zero after $(jq -r .scaleToZeroAfterIdleMinutes <<<"$after") min"
ok "Act III took $(($(date +%s) - start))s"
