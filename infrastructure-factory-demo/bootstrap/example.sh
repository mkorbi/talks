#!/usr/bin/env bash
# Milestone 2 check: commit catalog requests by hand and watch them become a
# working Postgres and a preview environment.
#
#   example.sh          commit catalog/examples/*.yaml, wait for Ready, call the URL
#   example.sh delete   remove them again through the same PR flow
. "$(dirname "$0")/lib.sh"
load_creds
load_tokens

DB_FILE=teams/checkout/postgresdatabase-checkout-db.yaml
PREVIEW_FILE=teams/checkout/previewenvironment-checkout-example.yaml

phase() { kubectl get "$@" -o jsonpath='{.status.phase}' 2>/dev/null; }
is_ready() { [ "$(phase "$@")" = Ready ]; }
is_gone() { ! kubectl get "$@" >/dev/null 2>&1; }

if [ "${1:-}" = delete ]; then
  log "removing the example requests"
  read -r pr _ < <(gitops_commit "Remove example preview environment" "$PREVIEW_FILE" --delete) && ok "PR #$pr"
  read -r pr _ < <(gitops_commit "Remove example database" "$DB_FILE" --delete) && ok "PR #$pr"
  retry 180 "preview namespace removed" is_gone namespace preview-checkout-example
  retry 180 "database removed" is_gone -n team-checkout cluster.postgresql.cnpg.io checkout-db
  ok "examples removed"
  exit 0
fi

log "committing catalog/examples through the PR flow"
t0=$SECONDS
read -r pr sha < <(gitops_commit "Request PostgresDatabase checkout-db (size S)" "$DB_FILE" "$ROOT/catalog/examples/postgresdatabase.yaml")
ok "PR #$pr merged as ${sha:0:12}: $DB_FILE"
read -r pr sha < <(gitops_commit "Request PreviewEnvironment checkout-example" "$PREVIEW_FILE" "$ROOT/catalog/examples/previewenvironment.yaml")
ok "PR #$pr merged as ${sha:0:12}: $PREVIEW_FILE"

log "waiting for the database"
retry 300 "PostgresDatabase checkout-db Ready" is_ready -n team-checkout postgresdatabase checkout-db
ok "checkout-db Ready $((SECONDS - t0))s after the first PR"
kubectl -n team-checkout get postgresdatabase checkout-db

log "waiting for the preview environment"
retry 300 "PreviewEnvironment checkout-example Ready" is_ready previewenvironment checkout-example
ok "checkout-example Ready $((SECONDS - t0))s after the first PR"
kubectl get previewenvironment checkout-example

url=$(kubectl get previewenvironment checkout-example -o jsonpath='{.status.url}')
log "calling $url/api/checkout"
retry 60 "preview URL answers" curl -fsS "$url/readyz"
for _ in 1 2 3; do curl -fsS "$url/api/checkout"; done
echo
ok "Postgres and preview environment work. Open $url"
