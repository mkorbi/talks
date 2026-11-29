#!/usr/bin/env bash
# Act I: a developer agent asks for a preview environment with a database.
# Prepares a clean team checkout and budget, checks the agent's path (gateway,
# MCP server, model), opens Grafana and the Gitea pull requests, and prints
# the prompt for the developer agent. It never fakes the outcome: the agent
# does the work, live.
#   make act1                 prepare, open the browser, print the prompt
#   NO_BROWSER=1 make act1    the same without opening the browser
#   PREPARE_ONLY=1 ...        clean start and checks only (used by the rehearsal)
. "$(dirname "$0")/../bootstrap/lib.sh"
cluster_exists || die "the cluster is not running, run make up"
prompt_file="$ROOT/demo/prompts/act1.txt"

log "Act I: clean start for team checkout"
"$ROOT/demo/clean-team.sh" checkout

log "checking the developer agent's path"
for d in agentgateway platform-mcp merge-bot; do
  kubectl -n factory-platform rollout status "deploy/$d" --timeout=60s >/dev/null || die "$d is not ready"
done
ok "agentgateway, platform MCP server and merge bot ready"
# shellcheck disable=SC1090
. "$AGENT_KEYS_FILE"
model=$(agent_model)
# The first request after the hosted model became unreachable gets a 503 and
# takes it out of the failover; the next one goes to the local model.
served=""
for _ in 1 2 3; do
  answer=$(curl -sS --max-time 160 -X POST "http://localhost:$GATEWAY_PORT/v1/messages" \
    -H "Authorization: Bearer $DEVELOPER_AGENT_KEY" -H 'anthropic-version: 2023-06-01' -H 'content-type: application/json' \
    -d "{\"model\":\"$model\",\"max_tokens\":300,\"messages\":[{\"role\":\"user\",\"content\":\"Say ok.\"}]}") || true
  served=$(jq -r '.model // empty' <<<"$answer" 2>/dev/null || true)
  [ -n "$served" ] && break
done
[ -n "$served" ] || die "model $model failed: $(head -c 300 <<<"$answer")"
ok "LLM $model answers through agentgateway (served by $served)"
if [ -z "${ANTHROPIC_API_KEY:-}" ] && [ "$model" != factory-local ]; then
  warn "no ANTHROPIC_API_KEY in .env: the developer agent runs on the local model $OLLAMA_SERVED_MODEL"
fi
agent=${AGENT:-goose}
command -v "$agent" >/dev/null || die "$agent is not installed (the developer agent; AGENT=goose or claude)"
ok "developer agent: $agent ($("$agent" --version 2>/dev/null | head -1 | tr -s ' '))"
# The rehearsal only needs the clean start and the checks above.
[ -n "${PREPARE_ONLY:-}" ] && exit 0

grafana="http://localhost:$GRAFANA_PORT/d/factory-floor/factory-floor?orgId=1&refresh=5s&kiosk"
pulls="$GITEA_URL/$GITEA_ORG/$GITOPS_REPO/pulls?state=all"
if [ -z "${NO_BROWSER:-}" ]; then
  opener=$(command -v open || command -v xdg-open || true)
  if [ -n "$opener" ]; then "$opener" "$grafana"; "$opener" "$pulls"; ok "opened Grafana and the pull requests"; fi
fi
copied=""
if command -v pbcopy >/dev/null; then pbcopy <"$prompt_file" && copied=" (it is on the clipboard)"; fi

cat <<EOF

${C_B}Act I is ready.${C_0}
  1. In a second terminal, start the developer agent:   ${C_B}make agent${C_0}
  2. Paste the prompt$copied:

$(fold -s -w 76 "$prompt_file" | sed 's/^/       /')

  What happens: the database request with size M is denied by budget-ceiling,
  the agent retries with a size that fits, the merge bot merges both requests
  without a human, and the agent reports the preview URL.

  Grafana        $grafana
  Pull requests  $pulls
  Traces         http://localhost:$TRACES_PORT/search?service=platform-mcp
EOF
