#!/usr/bin/env bash
# Back to the demo's start state in under a minute, without recreating the
# cluster:
#   - platform-gitops is recreated from the template: no pull requests, a fresh
#     history, budgets and catalog defaults as shipped. Argo CD prunes every
#     catalog request, so databases and preview environments go away.
#   - the platform services restart, so their counters start at zero, and the
#     demo's metric history is deleted from Prometheus (the seeded 7 days of
#     utilization stay). Jaeger restarts with an empty trace store.
# The cluster, the images, the seeded history and all credentials stay.
. "$(dirname "$0")/../bootstrap/lib.sh"
load_creds
cluster_exists || die "the cluster is not running, run make up"
start=$SECONDS
log "reset: back to the demo start state"

# Counters live in the services' memory: restart them now, in parallel with Git.
kubectl -n factory-platform rollout restart deploy/platform-mcp deploy/merge-bot deploy/platform-agent >/dev/null
kubectl -n observability rollout restart deploy/jaeger >/dev/null
kubectl -n factory-platform delete jobs -l app=optimizer --ignore-not-found >/dev/null

# Gitea: platform-gitops from the template, as on the first make up.
"$ROOT/bootstrap/gitea/seed.sh" --reset-repo >"$STATE_DIR/reset-seed.log" 2>&1 \
  || die "recreating platform-gitops failed, see .state/reset-seed.log"
load_tokens
head=$(gitops_head)
ok "platform-gitops recreated from the template ($(($SECONDS - start))s)"

# The push came from this host, so Argo CD's webhook does not match it: refresh.
for app in platform-root platform-config team-checkout team-payments; do
  kubectl -n argocd annotate application "$app" argocd.argoproj.io/refresh=hard --overwrite >/dev/null
done

for d in platform-mcp merge-bot platform-agent; do
  kubectl -n factory-platform rollout status "deploy/$d" --timeout=90s >/dev/null
done
kubectl -n observability rollout status deploy/jaeger --timeout=60s >/dev/null
# Only now, with the old processes gone, delete their history. Prometheus may
# be starting up itself (a restart replays its write-ahead log): wait for it.
prom_ready() { curl -sf "http://localhost:$PROMETHEUS_PORT/-/ready" >/dev/null; }
retry 120 "Prometheus ready" prom_ready
for match in '{__name__=~"factory_(requests|policy_denials|fulfilled_without_human|merges|tool_calls|agent_runs)_total"}' \
             '{__name__=~"factory_time_to_(usable_capacity|rollback_proposal)_seconds_.*"}' \
             '{__name__=~"factory_(cost_per_day_eur|capacity_units|team_budget_eur)"}' \
             '{__name__="factory_utilization_ratio",source!="seed"}' \
             '{__name__=~"ALERTS|ALERTS_FOR_STATE|checkout_.*"}'; do
  delete_series() {
    curl -sS --fail-with-body -X POST -g "http://localhost:$PROMETHEUS_PORT/api/v1/admin/tsdb/delete_series" \
      --data-urlencode "match[]=$match" >/dev/null
  }
  retry 30 "Prometheus deletes $match" delete_series
done
ok "counters at zero, demo metric history and traces cleared ($(($SECONDS - start))s)"

for app in platform-root platform-config team-checkout team-payments; do
  retry 60 "Argo CD $app at ${head:0:12}" app_at_head "$app" "$head"
done
leftovers() {
  kubectl get postgresdatabases.catalog.factory.demo -A -o name 2>/dev/null
  kubectl get previewenvironments.catalog.factory.demo -o name 2>/dev/null
  kubectl get clusters.postgresql.cnpg.io -A -o name 2>/dev/null
  kubectl get namespaces -l factory.demo/product=preview -o name 2>/dev/null
}
clean() { [ -z "$(leftovers)" ]; }
retry 60 "no catalog requests, databases or preview environments left" clean
no_alerts() {
  [ "$(curl -sS --get "http://localhost:$ALERTMANAGER_PORT/api/v2/alerts" --data-urlencode active=true \
    --data-urlencode 'filter=notify="platform-agent"' | jq length)" = 0 ]
}
retry 60 "alerts resolved" no_alerts

budget=$(kubectl -n factory-system get configmap team-budget-checkout -o jsonpath='{.data.dailyBudgetEur}')
defaults=$(kubectl -n factory-system get configmap catalog-defaults -o jsonpath='{.data.catalog\.yaml}' \
  | awk '/^  defaults:/{f=1} f&&/size:|scaleToZero/{printf "%s ", $0} /^  sizes:/{f=0}' | tr -s ' ')
ok "start state in $(($SECONDS - start))s: no requests or PRs, checkout budget $budget EUR/day, postgres defaults:$defaults"
