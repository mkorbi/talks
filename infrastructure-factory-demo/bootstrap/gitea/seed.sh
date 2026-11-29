#!/usr/bin/env bash
# Seed Gitea: site admin, demo users, the factory org and its teams, the
# platform-gitops repo with labels, branch protection and the Argo CD webhook,
# and one API token per bot. Idempotent.
#
#   seed.sh               create what is missing
#   seed.sh --reset-repo  delete platform-gitops and recreate it from the template
. "$(dirname "$0")/../lib.sh"
load_creds

RESET_REPO=false
[ "${1:-}" = "--reset-repo" ] && RESET_REPO=true
REPO_PATH="/repos/$GITEA_ORG/$GITOPS_REPO"
ARGOCD_WEBHOOK="http://argocd-server.argocd.svc.cluster.local/api/webhook"
MERGE_BOT_WEBHOOK="http://merge-bot.factory-platform.svc.cluster.local:8080/webhook"

retry 180 "Gitea API" curl -fsS "$GITEA_URL/api/healthz"

# --- site admin (the API cannot create the first admin)
if ! kubectl -n gitea exec deploy/gitea -- gitea admin user list --admin 2>/dev/null \
    | awk 'NR>1 {print $2}' | grep -qx "$GITEA_ADMIN_USER"; then
  kubectl -n gitea exec deploy/gitea -- gitea admin user create --admin \
    --username "$GITEA_ADMIN_USER" --password "$GITEA_ADMIN_PASSWORD" \
    --email "$GITEA_ADMIN_USER@factory.local" --must-change-password=false >/dev/null
fi
ok "admin $GITEA_ADMIN_USER"

# --- users. ensure_user <name> <password> <full name> [--reset-password]
ensure_user() {
  local name=$1 password=$2 full=$3 reset=${4:-} body
  body=$(jq -nc --arg u "$name" --arg p "$password" --arg f "$full" \
    '{username:$u, login_name:$u, source_id:0, email:($u+"@factory.local"), full_name:$f, password:$p, must_change_password:false, visibility:"public"}')
  if ! gitea_api GET "/users/$name" >/dev/null 2>&1; then
    gitea_api POST /admin/users "$body" >/dev/null
  elif [ -n "$reset" ]; then
    gitea_api PATCH "/admin/users/$name" "$body" >/dev/null
  fi
}

ensure_user "$PRESENTER_USER" "$PRESENTER_PASSWORD" "Presenter (platform team)" --reset-password
ok "user $PRESENTER_USER (human, platform-team)"

# Bots: <user>|<env var for its token>|<token scopes>|<full name>. A bot keeps
# its token across runs while it still works, so re-running make up never
# breaks a component that holds it. Bot passwords are throwaway.
[ -f "$TOKENS_FILE" ] && . "$TOKENS_FILE"
: >"$TOKENS_FILE.tmp"
while IFS='|' read -r bot var scopes full; do
  token="${!var:-}"
  if [ -n "$token" ] && curl -fsS -o /dev/null -H "Authorization: token $token" "$GITEA_URL/api/v1/user"; then
    ok "user $bot (token kept)"
  else
    pw="$(openssl rand -hex 16)"
    ensure_user "$bot" "$pw" "$full" --reset-password
    curl -fsS -o /dev/null -X DELETE -u "$bot:$pw" "$GITEA_URL/api/v1/users/$bot/tokens/demo" 2>/dev/null || true
    token=$(curl -sS --fail-with-body -X POST -u "$bot:$pw" -H 'Content-Type: application/json' \
      -d "$(jq -nc --arg s "$scopes" '{name:"demo", scopes:($s|split(","))}')" \
      "$GITEA_URL/api/v1/users/$bot/tokens" | jq -r .sha1)
    ok "user $bot (new token, scopes: $scopes)"
  fi
  echo "$var=$token" >>"$TOKENS_FILE.tmp"
done <<'BOTS'
factory-bot|FACTORY_BOT_TOKEN|write:repository,write:issue,read:organization,read:user|Factory Bot (platform MCP server)
merge-bot|MERGE_BOT_TOKEN|write:repository,write:issue,read:organization,read:user|Merge Bot
argocd|ARGOCD_GIT_TOKEN|read:repository,read:user|Argo CD (read only)
BOTS
chmod 600 "$TOKENS_FILE.tmp"
mv "$TOKENS_FILE.tmp" "$TOKENS_FILE"
. "$TOKENS_FILE"

# Argo CD's read-only repo credentials follow the argocd token, so a rotated
# token never leaves Argo CD locked out (token on stdin, not argv).
kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: repo-platform-gitops
  namespace: argocd
  labels:
    argocd.argoproj.io/secret-type: repository
stringData:
  type: git
  url: $GITEA_INTERNAL_URL/$GITEA_ORG/$GITOPS_REPO.git
  username: argocd
  password: $ARGOCD_GIT_TOKEN
EOF

# --- org and teams
if ! gitea_api GET "/orgs/$GITEA_ORG" >/dev/null 2>&1; then
  gitea_api POST /orgs "$(jq -nc --arg o "$GITEA_ORG" \
    '{username:$o, full_name:"Infrastructure Factory", visibility:"private", repo_admin_change_team_access:false}')" >/dev/null
fi
ok "org $GITEA_ORG"

# ensure_team <name> <read|write|admin> <description> <members...>
ensure_team() {
  local name=$1 perm=$2 desc=$3; shift 3
  local id units
  id=$(gitea_api GET "/orgs/$GITEA_ORG/teams" | jq -r --arg n "$name" '.[] | select(.name==$n) | .id')
  units=$(jq -nc --arg p "$perm" '{"repo.code":$p,"repo.pulls":$p,"repo.issues":$p}')
  if [ -z "$id" ]; then
    id=$(gitea_api POST "/orgs/$GITEA_ORG/teams" "$(jq -nc --arg n "$name" --arg p "$perm" --arg d "$desc" --argjson u "$units" \
      '{name:$n, description:$d, permission:$p, includes_all_repositories:true, can_create_org_repo:false, units_map:$u}')" | jq -r .id)
  fi
  for m in "$@"; do gitea_api PUT "/teams/$id/members/$m" >/dev/null; done
  ok "team $name ($perm): $*"
}
ensure_team platform-team admin "Owns the catalog, approves high risk and composition changes" "$PRESENTER_USER"
ensure_team bots write "Platform automation: MCP server and merge bot" factory-bot merge-bot
ensure_team readers read "Read-only consumers such as Argo CD" argocd

# --- repository
if $RESET_REPO && gitea_api GET "$REPO_PATH" >/dev/null 2>&1; then
  gitea_api DELETE "$REPO_PATH" >/dev/null
  ok "deleted $GITEA_ORG/$GITOPS_REPO"
fi

if ! gitea_api GET "$REPO_PATH" >/dev/null 2>&1; then
  gitea_api POST "/orgs/$GITEA_ORG/repos" "$(jq -nc --arg r "$GITOPS_REPO" \
    '{name:$r, private:true, default_branch:"main", description:"Single source of truth of the Infrastructure Factory. Synced by Argo CD."}')" >/dev/null

  tmp="$(mktemp -d)"
  assemble_gitops "$tmp"
  auth="$(printf '%s:%s' "$GITEA_ADMIN_USER" "$GITEA_ADMIN_PASSWORD" | base64 | tr -d '\n')"
  g() { git -C "$tmp" -c commit.gpgsign=false -c core.hooksPath=/dev/null \
          -c user.name="Factory Platform" -c user.email="platform@factory.local" "$@"; }
  g init -q -b main
  g add -A
  g commit -q -m "Initial platform-gitops content"
  g -c http.extraHeader="Authorization: Basic $auth" push -q --force "$GITEA_URL/$GITEA_ORG/$GITOPS_REPO.git" main
  rm -rf "$tmp"

  ok "repo $GITEA_ORG/$GITOPS_REPO from gitops/platform-gitops + catalog/ + policies/"
else
  ok "repo $GITEA_ORG/$GITOPS_REPO exists"
fi

# --- protection of main, ensured on every run. Only the merge bot merges and
# nobody pushes. Reviews by platform-team are Gitea's "official" approvals: the
# merge bot requires one for high-risk changes and changes of the line (it
# cannot list a team it is not in, Gitea's own rule does the membership check).
protection=$(jq -nc '{rule_name:"main", branch_name:"main", enable_push:false,
  enable_merge_whitelist:true, merge_whitelist_usernames:["merge-bot"],
  enable_approvals_whitelist:true, approvals_whitelist_teams:["platform-team"],
  required_approvals:0, block_on_rejected_reviews:true, dismiss_stale_approvals:true}')
if gitea_api GET "$REPO_PATH/branch_protections/main" >/dev/null 2>&1; then
  gitea_api PATCH "$REPO_PATH/branch_protections/main" "$(jq -c 'del(.rule_name, .branch_name)' <<<"$protection")" >/dev/null
else
  gitea_api POST "$REPO_PATH/branch_protections" "$protection" >/dev/null
fi
ok "main protected: merges by merge-bot only, official approvals by platform-team"

# --- webhooks: Argo CD syncs on push, the merge bot reacts to PRs and reviews.
hooks=$(gitea_api GET "$REPO_PATH/hooks" | jq -r '.[].config.url')
ensure_hook() { # ensure_hook <url> <events-json>
  grep -qx "$1" <<<"$hooks" && return
  gitea_api POST "$REPO_PATH/hooks" "$(jq -nc --arg u "$1" --argjson e "$2" \
    '{type:"gitea", active:true, events:$e, config:{url:$u, content_type:"json"}}')" >/dev/null
}
ensure_hook "$ARGOCD_WEBHOOK" '["push"]'
ensure_hook "$MERGE_BOT_WEBHOOK" '["pull_request", "pull_request_review_approved", "pull_request_review_rejected", "pull_request_sync"]'
ok "webhooks: Argo CD (push), merge bot (pull requests, reviews)"

# --- labels the MCP server and the merge bot use
existing=$(gitea_api GET "$REPO_PATH/labels?limit=100" | jq -r '.[].name')
while IFS='|' read -r name color exclusive desc; do
  grep -qx "$name" <<<"$existing" && continue
  gitea_api POST "$REPO_PATH/labels" "$(jq -nc --arg n "$name" --arg c "$color" --arg d "$desc" --argjson e "$exclusive" \
    '{name:$n, color:$c, description:$d, exclusive:$e}')" >/dev/null
done <<'LABELS'
risk/low|#2ea043|true|Auto-merged by the merge bot when the dry-run passed
risk/medium|#d29922|true|Needs an approving review from a human
risk/high|#cf222e|true|Needs approval from the platform-team
team/checkout|#0969da|true|Requested by team checkout
kind/claim|#8250df|true|A catalog request
kind/composition|#8250df|true|A change to catalog defaults (the line)
kind/rollback|#8250df|true|A revert proposed by the platform agent
agent/developer|#6e7781|true|Opened on behalf of the developer agent
agent/platform|#6e7781|true|Opened on behalf of the platform agent
agent/optimizer|#6e7781|true|Opened on behalf of the optimizer agent
fulfilled/no-human|#1f883d|false|Merged without a human in the loop
LABELS
ok "labels"
