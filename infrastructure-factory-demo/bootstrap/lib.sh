#!/usr/bin/env bash
# Shared helpers for every bootstrap and demo script. Source it, do not run it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE_DIR="$ROOT/.state"
CACHE_DIR="$ROOT/.cache"
BIN_DIR="$ROOT/.bin"
CHART_DIR="$CACHE_DIR/charts"
IMAGE_ARCHIVE="$CACHE_DIR/images.tar"
mkdir -p "$STATE_DIR" "$CACHE_DIR" "$CHART_DIR"

set -a
# shellcheck disable=SC1091
. "$ROOT/versions.env"
# shellcheck disable=SC1091
[ -f "$ROOT/.env" ] && . "$ROOT/.env"
set +a

export PATH="$BIN_DIR:$PATH"
if [ -n "${DOCKER_CONTEXT:-}" ]; then export DOCKER_CONTEXT; else unset DOCKER_CONTEXT; fi

# The cluster gets its own kubeconfig so ~/.kube/config stays untouched and no
# agent on this machine finds the cluster by accident.
CLUSTER_NAME=factory
export KUBECONFIG="$STATE_DIR/kubeconfig"

BUILT_IMAGES_ENV="$CACHE_DIR/built-images.env"
AGENT_KEYS_FILE="$STATE_DIR/agent-keys.env"
HOSTED_MODEL="${HOSTED_MODEL:-claude-opus-5-5}"
OLLAMA_MODEL="${OLLAMA_MODEL:-qwen3:8b}"
OLLAMA_CONTEXT="${OLLAMA_CONTEXT:-16384}"
OLLAMA_URL="${OLLAMA_URL:-http://localhost:11434}"
# The Ollama model agentgateway serves: OLLAMA_MODEL with OLLAMA_CONTEXT tokens
# of context (bootstrap/ollama-model.sh creates it), e.g. factory-qwen3-8b-16k.
OLLAMA_SERVED_MODEL="factory-$(printf '%s' "$OLLAMA_MODEL" | tr ':/' '--')-$((OLLAMA_CONTEXT / 1024))k"
LLM_BACKEND="${LLM_BACKEND:-auto}"
# The model alias agents ask agentgateway for, from LLM_BACKEND.
agent_model() {
  case "$LLM_BACKEND" in
    hosted) echo factory-hosted ;;
    ollama|local) echo factory-local ;;
    *) echo factory-agent ;;
  esac
}

# Helm keeps its repos and cache inside the project.
export HELM_CONFIG_HOME="$CACHE_DIR/helm/config"
export HELM_CACHE_HOME="$CACHE_DIR/helm/cache"
export HELM_DATA_HOME="$CACHE_DIR/helm/data"

# Host ports, all bound to 127.0.0.1 (see bootstrap/kind-config.yaml).
GITEA_PORT=30030
ARGOCD_PORT=30081
PROMETHEUS_PORT=30090
ALERTMANAGER_PORT=30093
GRAFANA_PORT=30300
GATEWAY_PORT=30400
TRACES_PORT=30686
PREVIEW_PORT=30800

GITEA_URL="http://localhost:$GITEA_PORT"
GITEA_INTERNAL_URL="http://gitea-http.gitea.svc.cluster.local:3000"
GITEA_ORG=factory
GITOPS_REPO=platform-gitops
ARGOCD_URL="http://localhost:$ARGOCD_PORT"

case "$(uname -m)" in
  arm64|aarch64) ARCH=arm64 ;;
  x86_64|amd64) ARCH=amd64 ;;
  *) echo "unsupported architecture $(uname -m)" >&2; exit 1 ;;
esac
OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
PLATFORM="linux/$ARCH"

if [ -t 1 ]; then C_B=$'\033[1m'; C_G=$'\033[32m'; C_Y=$'\033[33m'; C_R=$'\033[31m'; C_0=$'\033[0m'
else C_B=""; C_G=""; C_Y=""; C_R=""; C_0=""; fi

log()  { printf '%s==>%s %s\n' "$C_B" "$C_0" "$*"; }
ok()   { printf '%s ok%s  %s\n' "$C_G" "$C_0" "$*"; }
warn() { printf '%s !!%s  %s\n' "$C_Y" "$C_0" "$*" >&2; }
die()  { printf '%sERR%s %s\n' "$C_R" "$C_0" "$*" >&2; exit 1; }

# retry <seconds> <description> <command...>: run the command every 2s until it
# succeeds or the timeout expires.
retry() {
  local timeout=$1 what=$2; shift 2
  local start=$SECONDS
  until "$@" >/dev/null 2>&1; do
    if (( SECONDS - start >= timeout )); then die "timed out after ${timeout}s waiting for: $what"; fi
    sleep 2
  done
}

cluster_exists() { kind get clusters 2>/dev/null | grep -qx "$CLUSTER_NAME"; }

# Install a vendored chart (from `make prepull`) or fetch it if the cache is empty.
# helm_install <release> <namespace> <repo-url> <chart> <version> [extra helm args...]
helm_install() {
  local release=$1 ns=$2 repo=$3 chart=$4 version=$5; shift 5
  local tgz="$CHART_DIR/$chart-$version.tgz"
  if [ ! -f "$tgz" ]; then
    warn "chart $chart $version not cached, fetching (run make prepull for offline use)"
    helm pull "$chart" --repo "$repo" --version "$version" --destination "$CHART_DIR" >/dev/null
  fi
  # Bootstrap owns these releases: take back fields someone patched by hand.
  helm upgrade --install "$release" "$tgz" --namespace "$ns" --create-namespace \
    --server-side true --force-conflicts --wait --timeout 10m "$@" >/dev/null
}

# Credentials for the Gitea users. Generated once, kept in .state/.
CREDS_FILE="$STATE_DIR/credentials.env"
load_creds() {
  gen() { openssl rand -base64 24 | LC_ALL=C tr -dc 'A-Za-z0-9' | cut -c1-20; }
  if [ ! -f "$CREDS_FILE" ]; then
    {
      echo "GITEA_ADMIN_USER=gitea-admin"
      echo "GITEA_ADMIN_PASSWORD=${GITEA_ADMIN_PASSWORD:-$(gen)}"
      echo "PRESENTER_USER=presenter"
      echo "PRESENTER_PASSWORD=${PRESENTER_PASSWORD:-$(gen)}"
    } >"$CREDS_FILE"
    chmod 600 "$CREDS_FILE"
  fi
  # Added in milestone 5; older .state/credentials.env files get it appended.
  grep -q '^GRAFANA_ADMIN_PASSWORD=' "$CREDS_FILE" || echo "GRAFANA_ADMIN_PASSWORD=$(gen)" >>"$CREDS_FILE"
  set -a
  # shellcheck disable=SC1090
  . "$CREDS_FILE"
  set +a
}

# Gitea API as the site admin. gitea_api <METHOD> <path> [json-body]
gitea_api() {
  local method=$1 path=$2 body=${3:-}
  local args=(-sS --fail-with-body -X "$method" -u "$GITEA_ADMIN_USER:$GITEA_ADMIN_PASSWORD" -H 'Content-Type: application/json')
  [ -n "$body" ] && args+=(-d "$body")
  curl "${args[@]}" "$GITEA_URL/api/v1$path"
}

# Gitea API with a bot's token. gitea_as <token> <METHOD> <path> [json-body]
gitea_as() {
  local token=$1 method=$2 path=$3 body=${4:-}
  local args=(-sS --fail-with-body -X "$method" -H "Authorization: token $token" -H 'Content-Type: application/json')
  [ -n "$body" ] && args+=(-d "$body")
  curl "${args[@]}" "$GITEA_URL/api/v1$path"
}

TOKENS_FILE="$STATE_DIR/tokens.env"
load_tokens() {
  [ -f "$TOKENS_FILE" ] || die "no Gitea tokens yet, run make up"
  set -a
  # shellcheck disable=SC1090
  . "$TOKENS_FILE"
  set +a
}

# Argo CD application state as "Sync/Health".
app_state() { kubectl -n argocd get application "$1" -o jsonpath='{.status.sync.status}/{.status.health.status}' 2>/dev/null; }
app_ready() { [ "$(app_state "$1")" = "Synced/Healthy" ]; }
# app_at_head <app> <sha>: synced, healthy and on that commit.
app_at_head() {
  app_ready "$1" && [ "$(kubectl -n argocd get application "$1" -o jsonpath='{.status.sync.revision}')" = "$2" ]
}
gitops_head() { gitea_api GET "/repos/$GITEA_ORG/$GITOPS_REPO/branches/main" | jq -r .commit.id; }

# --- Pinned versions rendered into files that go to platform-gitops.
RENDER_VARS="FUNCTION_GO_TEMPLATING_PACKAGE FUNCTION_GO_TEMPLATING_VERSION POSTGRES_IMAGE"
render_file() { # render_file <src> <dst>: replace ${VAR} for RENDER_VARS
  local args=() v
  for v in $RENDER_VARS; do args+=(-e "s|\${$v}|${!v}|g"); done
  sed "${args[@]}" "$1" >"$2"
}

# assemble_gitops <dir>: the initial platform-gitops content. The template plus
# the catalog (XRDs, compositions, defaults) and the policies, rendered with the
# pinned versions.
assemble_gitops() {
  local dir=$1 f rel
  cp -R "$ROOT/gitops/platform-gitops/." "$dir/"
  mkdir -p "$dir/platform/catalog"
  for f in "$ROOT"/catalog/*.yaml "$ROOT"/catalog/*/*.yaml; do
    rel="${f#"$ROOT/catalog/"}"
    case "$rel" in examples/*) continue ;; esac
    render_file "$f" "$dir/platform/catalog/${rel//\//-}" # postgresdatabase/xrd.yaml -> postgresdatabase-xrd.yaml
  done
  mkdir -p "$dir/platform/policies"
  for f in "$ROOT"/policies/*.yaml; do render_file "$f" "$dir/platform/policies/${f##*/}"; done
}

# --- One-file changes to platform-gitops through the normal PR flow.
pr_mergeable() {
  gitea_as "$MERGE_BOT_TOKEN" GET "/repos/$GITEA_ORG/$GITOPS_REPO/pulls/$1" | jq -e '.mergeable == true' >/dev/null
}

# gitops_change <title> <files-json>: one commit with several file changes, as a
# PR from factory-bot that merge-bot squash-merges. files-json is Gitea's
# ChangeFiles list: [{"operation": "create|update|delete", "path", "content"
# (base64), "sha"}]. Prints "<pr-number> <merge-sha>".
gitops_change() {
  local title=$1 files=$2 repo="/repos/$GITEA_ORG/$GITOPS_REPO" branch pr
  branch="change-$(date +%s)-$RANDOM"
  gitea_as "$FACTORY_BOT_TOKEN" POST "$repo/contents" "$(jq -nc --argjson f "$files" --arg b "$branch" --arg m "$title" \
    '{files:$f, branch:"main", new_branch:$b, message:$m}')" >/dev/null
  pr=$(gitea_as "$FACTORY_BOT_TOKEN" POST "$repo/pulls" \
    "$(jq -nc --arg h "$branch" --arg t "$title" '{head:$h, base:"main", title:$t}')" | jq -r .number)
  # Gitea computes mergeability asynchronously right after the PR opens.
  retry 30 "PR #$pr mergeable" pr_mergeable "$pr"
  # Gitea builds the push webhook with the URL of the request that caused it.
  # The real merge bot runs in the cluster; present the in-cluster host like it
  # does, so Argo CD matches the payload to its repoURL.
  curl -sS --fail-with-body -o /dev/null -X POST -H "Authorization: token $MERGE_BOT_TOKEN" \
    -H "Host: ${GITEA_INTERNAL_URL#http://}" -H 'Content-Type: application/json' \
    -d '{"Do":"squash","delete_branch_after_merge":true}' "$GITEA_URL/api/v1$repo/pulls/$pr/merge"
  echo "$pr $(gitea_as "$MERGE_BOT_TOKEN" GET "$repo/pulls/$pr" | jq -r .merge_commit_sha)"
}

# gitops_sha <repo-path>: blob sha of a file on main, empty if it does not exist.
gitops_sha() {
  gitea_as "$FACTORY_BOT_TOKEN" GET "/repos/$GITEA_ORG/$GITOPS_REPO/contents/$1?ref=main" 2>/dev/null \
    | jq -r '.sha // empty' || true
}

# gitops_commit <title> <repo-path> <local-file | --delete>: one file.
gitops_commit() {
  local title=$1 path=$2 src=$3 existing files
  existing=$(gitops_sha "$path")
  if [ "$src" = "--delete" ]; then
    [ -n "$existing" ] || return 1
    files=$(jq -nc --arg p "$path" --arg s "$existing" '[{operation:"delete", path:$p, sha:$s}]')
  else
    files=$(jq -nc --arg p "$path" --arg s "$existing" --arg c "$(base64 <"$src" | tr -d '\n')" \
      '[{operation:(if $s == "" then "create" else "update" end), path:$p, content:$c}
        + (if $s == "" then {} else {sha:$s} end)]')
  fi
  gitops_change "$title" "$files"
}
