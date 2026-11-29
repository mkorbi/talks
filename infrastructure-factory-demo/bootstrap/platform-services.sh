#!/usr/bin/env bash
# Deploy the platform services: platform MCP server, merge bot, agentgateway and
# the platform agent (Act II) and the optimizer (Act III).
# Generates one API key per agent identity on first run (.state/agent-keys.env);
# agentgateway only ever sees their SHA-256 hashes.
. "$(dirname "$0")/lib.sh"
load_creds
load_tokens

[ -f "$BUILT_IMAGES_ENV" ] || die "no locally built images yet, run make prepull (or make build)"
# shellcheck disable=SC1090
. "$BUILT_IMAGES_ENV"

if [ ! -f "$AGENT_KEYS_FILE" ]; then
  {
    echo "DEVELOPER_AGENT_KEY=fak_dev_$(openssl rand -hex 24)"
    echo "PLATFORM_AGENT_KEY=fak_platform_$(openssl rand -hex 24)"
    echo "OPTIMIZER_AGENT_KEY=fak_optimizer_$(openssl rand -hex 24)"
  } >"$AGENT_KEYS_FILE"
  chmod 600 "$AGENT_KEYS_FILE"
fi
# Added in milestone 6: the CI pipeline identity (Act II's deploy).
grep -q '^CI_PIPELINE_KEY=' "$AGENT_KEYS_FILE" || echo "CI_PIPELINE_KEY=fak_ci_$(openssl rand -hex 24)" >>"$AGENT_KEYS_FILE"
# shellcheck disable=SC1090
. "$AGENT_KEYS_FILE"
sha() { printf '%s' "$1" | shasum -a 256 | cut -d' ' -f1; }

kubectl create namespace factory-platform --dry-run=client -o yaml | kubectl apply -f - >/dev/null
secret() { # secret <name> <key> <value>, value via stdin so it never shows in argv
  printf '%s' "$3" | kubectl -n factory-platform create secret generic "$1" --from-file="$2=/dev/stdin" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
}
secret platform-mcp-gitea token "$FACTORY_BOT_TOKEN"
secret merge-bot-gitea token "$MERGE_BOT_TOKEN"
secret agentgateway-llm ANTHROPIC_API_KEY "${ANTHROPIC_API_KEY:-}"
secret platform-agent-key key "$PLATFORM_AGENT_KEY"
secret optimizer-agent-key key "$OPTIMIZER_AGENT_KEY"

config="$STATE_DIR/agentgateway-config.yaml"
sed -e "s/__DEVELOPER_KEY_HASH__/$(sha "$DEVELOPER_AGENT_KEY")/" \
    -e "s/__PLATFORM_KEY_HASH__/$(sha "$PLATFORM_AGENT_KEY")/" \
    -e "s/__OPTIMIZER_KEY_HASH__/$(sha "$OPTIMIZER_AGENT_KEY")/" \
    -e "s/__CI_KEY_HASH__/$(sha "$CI_PIPELINE_KEY")/" \
    -e "s|__HOSTED_MODEL__|${HOSTED_MODEL}|" -e "s|__OLLAMA_MODEL__|${OLLAMA_SERVED_MODEL}|" \
    "$ROOT/bootstrap/agentgateway/config.yaml" >"$config"
if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  # No hosted key: factory-agent goes straight to the local model. (Failover
  # covers outages, not a missing key, which the provider answers with 401.)
  sed -i.bak '/model: factory-hosted, priority: 0/d' "$config" && rm -f "$config.bak"
  warn "ANTHROPIC_API_KEY is empty: agents run on the local model $OLLAMA_SERVED_MODEL"
fi
kubectl -n factory-platform create configmap agentgateway-config --from-file=config.yaml="$config" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null

for f in platform-mcp merge-bot agentgateway platform-agent optimizer; do
  sed -e "s|__MCP_PLATFORM_IMAGE__|$MCP_PLATFORM_IMAGE|" -e "s|__MERGE_BOT_IMAGE__|$MERGE_BOT_IMAGE|" \
      -e "s|__PLATFORM_AGENT_IMAGE__|$PLATFORM_AGENT_IMAGE|" -e "s|__OPTIMIZER_IMAGE__|$OPTIMIZER_IMAGE|" \
      -e "s|__AGENT_MODEL__|$(agent_model)|" \
      -e "s|__AGENTGATEWAY_IMAGE__|$AGENTGATEWAY_IMAGE|" -e "s|__CONFIG_HASH__|$(sha "$(cat "$config")" | cut -c1-12)|" \
      "$ROOT/bootstrap/platform/$f.yaml" | kubectl apply -f - >/dev/null
done
for d in platform-mcp merge-bot agentgateway platform-agent; do
  kubectl -n factory-platform rollout status "deploy/$d" --timeout=180s >/dev/null
done
ok "platform MCP server ${MCP_PLATFORM_IMAGE##*:}, merge bot ${MERGE_BOT_IMAGE##*:}, agentgateway ${AGENTGATEWAY_IMAGE##*:}"
ok "platform agent ${PLATFORM_AGENT_IMAGE##*:} answers Alertmanager, optimizer ${OPTIMIZER_IMAGE##*:} runs on demand; model $(agent_model)"
ok "agent keys in .state/agent-keys.env; gateway on http://localhost:$GATEWAY_PORT (MCP at /mcp, LLM at /v1)"
