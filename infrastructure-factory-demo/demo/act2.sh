#!/usr/bin/env bash
# Act II: a bad deploy, an alert, and the platform agent's rollback proposal.
# The checkout team's CI pipeline ships build "faulty" of the preview's branch
# through the normal contract (catalog.request, PR, merge bot, Argo CD). The
# service stops being ready, Prometheus alerts, Alertmanager calls the platform
# agent, and the agent proposes a revert of that commit. It waits for a human.
# Nothing here fakes the outcome: the script only deploys, waits and reports.
#   make act2                 deploy, wait for the alert and the agent's PR, open it
#   NO_BROWSER=1 make act2    the same without opening the browser
#   ACT2_APPROVE=1 ...        also approve as the presenter and wait for recovery
. "$(dirname "$0")/../bootstrap/lib.sh"
load_creds
load_tokens
cluster_exists || die "the cluster is not running, run make up"
repo="/repos/$GITEA_ORG/$GITOPS_REPO"
agent_timeout=${ACT2_AGENT_TIMEOUT:-300}
start=$(date +%s)
since() { echo "+$(($(date +%s) - $1))s"; }
call() { uv run -q --project "$ROOT/mcp-platform" python "$ROOT/demo/platform_call.py" "$@"; }
preview() { # the checkout preview of team checkout, as JSON
  kubectl get previewenvironments.catalog.factory.demo -o json \
    | jq -c '[.items[] | select(.spec.team == "checkout" and .spec.service == "checkout")][0] // empty'
}
pr_json() { gitea_as "$MERGE_BOT_TOKEN" GET "$repo/pulls/$1"; }
open_prs() { gitea_as "$MERGE_BOT_TOKEN" GET "$repo/pulls?state=open&limit=50"; }

# --- start state: Act I's end, the preview serving the good build -----------
log "Act II: checking the start state"
kubectl -n factory-platform rollout status deploy/platform-agent --timeout=60s >/dev/null || die "platform agent not ready"
ok "platform agent ready (model $(agent_model))"

for n in $(open_prs | jq -r '.[] | select(any(.labels[]; .name == "kind/rollback")) | .number'); do
  gitea_as "$FACTORY_BOT_TOKEN" PATCH "$repo/pulls/$n" '{"state":"closed"}' >/dev/null
  warn "closed rollback PR #$n left over from an earlier run"
done

p=$(preview)
if [ -z "$p" ] || [ "$(jq -r '.status.phase' <<<"$p")" != Ready ] || [ "$(jq -r '.spec.imageTag // ""' <<<"$p")" = faulty ]; then
  log "setting up Act I's end state through the platform (database S, then the preview)"
  "$ROOT/demo/clean-team.sh" checkout
  call developer catalog.request '{"product": "PostgresDatabase", "team": "checkout",
    "justification": "Act II start state: database for the express-checkout preview.",
    "params": {"name": "checkout-db", "size": "S", "region": "eu", "dataClass": "internal"}}' | jq -e '.verdict == "allowed"' >/dev/null \
    || die "database request was not allowed"
  claim=$(call developer catalog.request '{"product": "PreviewEnvironment", "team": "checkout",
    "justification": "Act II start state: preview of branch express-checkout.",
    "params": {"service": "checkout", "branch": "express-checkout", "region": "eu", "database": "checkout-db"}}' \
    | jq -r 'select(.verdict == "allowed") | .claimId') || true
  [ -n "$claim" ] || die "preview request was not allowed"
  for _ in 1 2 3 4; do
    call developer env.status "{\"claimId\": \"$claim\", \"waitForReadySeconds\": 60}" | jq -e .ready >/dev/null && break
  done
  p=$(preview)
  [ "$(jq -r '.status.phase' <<<"$p")" = Ready ] || die "the preview did not become Ready"
fi
name=$(jq -r '.metadata.name' <<<"$p")
ns="preview-$name"
ok "preview $name serves $(jq -r '.status.image' <<<"$p") at $(jq -r '.status.url' <<<"$p")"

firing() { # firing <alertname>: active alerts for this environment
  curl -sS --get "http://localhost:$ALERTMANAGER_PORT/api/v2/alerts" --data-urlencode active=true \
    --data-urlencode "filter=alertname=\"$1\"" --data-urlencode "filter=namespace=\"$ns\"" | jq length
}
no_alert() { [ "$(firing PreviewNotReady)" = 0 ]; }
retry 120 "earlier alerts for $ns to resolve" no_alert
ok "no alert firing for $ns"

# --- the bad deploy, through the normal path ---------------------------------
echo
log "CI ships build \"faulty\" of branch $(jq -r '.spec.branch' <<<"$p") to $name"
request=$(jq -c '{product: "PreviewEnvironment", team: "checkout",
  justification: "CI pipeline: deploy build faulty of branch \(.spec.branch) (connection pool settings refactored).",
  params: ({service: .spec.service, branch: .spec.branch, region: .spec.region, imageTag: "faulty"}
           + (if .spec.database then {database: .spec.database.name} else {} end))}' <<<"$p")
answer=$(call ci catalog.request "$request")
[ "$(jq -r .verdict <<<"$answer")" = allowed ] || die "the deploy was not allowed: $answer"
deploy_pr=$(jq -r '.prUrl | split("/") | last' <<<"$answer")
deploy_merged() { pr_json "$deploy_pr" | jq -e .merged >/dev/null; }
retry 60 "merge bot merges deploy PR #$deploy_pr" deploy_merged
deploy_sha=$(pr_json "$deploy_pr" | jq -r .merge_commit_sha)
t_merge=$(date +%s)
ok "deploy PR #$deploy_pr merged by the merge bot, no human (risk $(jq -r .riskClass <<<"$answer")), commit ${deploy_sha:0:10}"

faulty_running() { [ "$(preview | jq -r '.status.image')" = "factory.local/checkout:faulty" ]; }
retry 120 "faulty build rolled out" faulty_running
ok "$(since "$t_merge")  faulty build rolled out to $name"

alert_firing() { [ "$(firing PreviewNotReady)" -gt 0 ]; }
retry 180 "alert PreviewNotReady" alert_firing
t_alert=$(date +%s)
ok "$(since "$t_merge")  alert PreviewNotReady firing; Alertmanager calls the platform agent"

agent_pr() {
  open_prs | jq -r --argjson after "$deploy_pr" '[.[] | select(.number > $after
    and any(.labels[]; .name == "kind/rollback") and any(.labels[]; .name == "agent/platform"))][0].number // empty'
}
has_agent_pr() { [ -n "$(agent_pr)" ]; }
log "waiting for the platform agent (up to ${agent_timeout}s)"
(retry "$agent_timeout" "the platform agent's rollback PR" has_agent_pr) \
  || die "no rollback PR after ${agent_timeout}s; see: kubectl -n factory-platform logs deploy/platform-agent"
rollback=$(agent_pr)
t_pr=$(date +%s)
pr=$(pr_json "$rollback")
ok "$(since "$t_merge")  platform agent opened PR #$rollback, $(($t_pr - $t_alert))s after the alert"
echo "       $(jq -r .title <<<"$pr")"
echo "       labels: $(jq -r '[.labels[].name] | join(", ")' <<<"$pr")"
if jq -e --arg s "$deploy_sha" '.body | contains($s)' <<<"$pr" >/dev/null; then
  ok "it reverts the deploy commit ${deploy_sha:0:10}"
else
  warn "it does not revert the deploy commit ${deploy_sha:0:10}: check the PR"
fi
url="$GITEA_URL/$GITEA_ORG/$GITOPS_REPO/pulls/$rollback"

if [ -z "${ACT2_APPROVE:-}" ]; then
  if [ -z "${NO_BROWSER:-}" ]; then
    opener=$(command -v open || command -v xdg-open || true)
    [ -n "$opener" ] && "$opener" "$url"
  fi
  cat <<EOF

${C_B}Act II: the rollback waits for you.${C_0}
  Pull request  $url
  Approve it in Gitea as $PRESENTER_USER (password in .state/credentials.env).
  The merge bot merges it, Argo CD syncs, the preview serves the good build
  again and the alert resolves. Watch it on the Factory floor dashboard.
EOF
  exit 0
fi

# --- rehearsal: approve as the presenter and wait for recovery ---------------
sleep 5
[ "$(pr_json "$rollback" | jq -r .merged)" = false ] || die "PR #$rollback was merged without a human"
ok "PR #$rollback waits for a human"
curl -sS --fail-with-body -o /dev/null -u "$PRESENTER_USER:$PRESENTER_PASSWORD" -H 'Content-Type: application/json' \
  -d '{"event": "APPROVED", "body": "Approved in the Act II rehearsal."}' "$GITEA_URL/api/v1$repo/pulls/$rollback/reviews"
t_approve=$(date +%s)
rollback_merged() { pr_json "$rollback" | jq -e .merged >/dev/null; }
retry 60 "merge bot merges PR #$rollback" rollback_merged
ok "$(since "$t_approve")  approved by $PRESENTER_USER, merged by the merge bot"
good_again() {
  local q; q=$(preview)
  [ "$(jq -r .status.phase <<<"$q")" = Ready ] && [ "$(jq -r .status.image <<<"$q")" != "factory.local/checkout:faulty" ]
}
retry 120 "preview serving the good build again" good_again
ok "$(since "$t_approve")  $name serves $(preview | jq -r .status.image) again"
retry 120 "alert PreviewNotReady resolved" no_alert
ok "$(since "$t_approve")  alert resolved; Act II took $(($(date +%s) - start))s"
