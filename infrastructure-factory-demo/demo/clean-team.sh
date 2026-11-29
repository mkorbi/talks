#!/usr/bin/env bash
# Bring one team back to the demo start state, through the normal GitOps path:
# close the team's open pull requests, remove its catalog requests from
# platform-gitops, restore its namespace and budget from the template, and
# wait until nothing of them is left in the cluster. Used by make act1.
#   demo/clean-team.sh <team>
. "$(dirname "$0")/../bootstrap/lib.sh"
load_creds
load_tokens
team=${1:?usage: demo/clean-team.sh <team>}
repo="/repos/$GITEA_ORG/$GITOPS_REPO"
start=$SECONDS

# Open pull requests of the team: catalog requests nobody merged yet.
closed=0
for pr in $(gitea_as "$FACTORY_BOT_TOKEN" GET "$repo/pulls?state=open&limit=50" \
  | jq -r --arg l "team/$team" '.[] | select(any(.labels[]; .name == $l)) | "\(.number)=\(.head.ref)"'); do
  gitea_as "$FACTORY_BOT_TOKEN" PATCH "$repo/pulls/${pr%%=*}" '{"state":"closed"}' >/dev/null
  gitea_as "$FACTORY_BOT_TOKEN" DELETE "$repo/branches/${pr#*=}" >/dev/null 2>&1 || true
  closed=$((closed + 1))
done

# Its catalog requests on main, plus the team file (namespace, budget) if it
# no longer matches the template.
files=$(gitea_as "$FACTORY_BOT_TOKEN" GET "$repo/contents/teams/$team?ref=main" \
  | jq -c '[.[] | select(.type == "file" and .name != "README.md") | {operation: "delete", path, sha}]')
removed=$(jq length <<<"$files")
team_file="platform/teams/$team.yaml"
want="$(base64 <"$ROOT/gitops/platform-gitops/$team_file" | tr -d '\n')"
current=$(gitea_as "$FACTORY_BOT_TOKEN" GET "$repo/contents/$team_file?ref=main")
if [ "$(jq -r '.content | gsub("\n"; "")' <<<"$current")" != "$want" ]; then
  files=$(jq -c --arg p "$team_file" --arg c "$want" --arg s "$(jq -r .sha <<<"$current")" \
    '. + [{operation: "update", path: $p, content: $c, sha: $s}]' <<<"$files")
  restored=" and restored its budget"
fi

if [ "$(jq length <<<"$files")" -gt 0 ]; then
  read -r pr sha <<<"$(gitops_change "Reset team $team to the demo start state" "$files")"
  retry 120 "Argo CD team-$team at ${sha:0:12}" app_at_head "team-$team" "$sha"
  [ -n "${restored:-}" ] && retry 120 "Argo CD platform-config at ${sha:0:12}" app_at_head platform-config "$sha"
fi

# Nothing of the team left: no claims, no CNPG clusters, no preview namespaces.
leftovers() {
  kubectl -n "team-$team" get postgresdatabases.catalog.factory.demo,clusters.postgresql.cnpg.io -o name 2>/dev/null
  kubectl get previewenvironments.catalog.factory.demo -o json \
    | jq -r --arg t "$team" '.items[] | select(.spec.team == $t) | .metadata.name'
  kubectl get namespaces -l "factory.demo/team=$team,factory.demo/product=preview" -o name 2>/dev/null
}
team_clean() { [ -z "$(leftovers)" ]; }
retry 180 "team $team has no catalog resources left" team_clean
budget=$(kubectl -n factory-system get configmap "team-budget-$team" -o jsonpath='{.data.dailyBudgetEur}')
ok "team $team clean in $((SECONDS - start))s: closed $closed PRs, removed $removed requests${restored:-}; budget $budget EUR/day"
