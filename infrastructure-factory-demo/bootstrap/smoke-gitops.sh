#!/usr/bin/env bash
# Milestone 1 check: a change travels PR -> merge -> Argo CD -> cluster.
# factory-bot opens a PR that adds a ConfigMap to teams/checkout, merge-bot
# squash-merges it, and we time how long until the ConfigMap exists. A second PR
# removes it again, so the repo ends where it started.
. "$(dirname "$0")/lib.sh"
load_creds
load_tokens

FILE=teams/checkout/smoke-test.yaml
stamp="$(date +%s)"
manifest="$STATE_DIR/smoke-test.yaml"
cat >"$manifest" <<EOF
apiVersion: v1
kind: ConfigMap
metadata:
  name: smoke-test
  namespace: team-checkout
data:
  stamp: "$stamp"
EOF

cm_has_stamp() { [ "$(kubectl -n team-checkout get configmap smoke-test -o jsonpath='{.data.stamp}' 2>/dev/null)" = "$stamp" ]; }
cm_gone() { ! kubectl -n team-checkout get configmap smoke-test >/dev/null 2>&1; }

log "PR 1: factory-bot adds $FILE, merge-bot merges"
t0=$SECONDS
read -r pr sha < <(gitops_commit "Smoke test: add ConfigMap" "$FILE" "$manifest")
[ -n "${sha:-}" ] && [ "$sha" != null ] || die "PR flow failed"
ok "PR #$pr merged as ${sha:0:12}"
retry 120 "ConfigMap smoke-test in team-checkout" cm_has_stamp
ok "ConfigMap in the cluster $((SECONDS - t0))s after the PR was opened"
synced=$(kubectl -n argocd get application team-checkout -o jsonpath='{.status.sync.revision}')
[ "$synced" = "$sha" ] && ok "Argo CD team-checkout synced commit ${synced:0:12}" || warn "Argo CD revision ${synced:0:12} != merge ${sha:0:12}"

log "PR 2: remove it again"
t0=$SECONDS
read -r pr sha < <(gitops_commit "Smoke test: remove ConfigMap" "$FILE" --delete)
[ -n "${sha:-}" ] && [ "$sha" != null ] || die "PR flow failed"
ok "PR #$pr merged as ${sha:0:12}"
retry 120 "ConfigMap smoke-test pruned" cm_gone
ok "ConfigMap pruned $((SECONDS - t0))s after the PR was opened"
rm -f "$manifest"
echo
ok "GitOps round trip works: $GITEA_URL/$GITEA_ORG/$GITOPS_REPO/pulls?state=closed"
