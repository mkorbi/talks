#!/usr/bin/env bash
# The local fallback model: pull OLLAMA_MODEL into Ollama and create the
# variant agentgateway serves, with a context of OLLAMA_CONTEXT tokens.
# qwen3:8b loads with 9.5 GB at its 32k default context and with 7.4 GB at
# 16k; the variant shares the model's weights on disk. Used by make prepull.
. "$(dirname "$0")/lib.sh"

command -v ollama >/dev/null || { warn "ollama is not installed: no local fallback model (https://ollama.com)"; exit 0; }
curl -sf "$OLLAMA_URL/api/version" >/dev/null || die "Ollama is not running on $OLLAMA_URL; start the Ollama app"

if ollama show "$OLLAMA_MODEL" >/dev/null 2>&1; then ok "$OLLAMA_MODEL (cached)"
else
  log "pulling $OLLAMA_MODEL into Ollama"
  ollama pull "$OLLAMA_MODEL" >/dev/null
  ok "$OLLAMA_MODEL"
fi

modelfile="$CACHE_DIR/Modelfile.$OLLAMA_SERVED_MODEL"
printf 'FROM %s\nPARAMETER num_ctx %s\n' "$OLLAMA_MODEL" "$OLLAMA_CONTEXT" >"$modelfile"
ollama create "$OLLAMA_SERVED_MODEL" -f "$modelfile" >/dev/null 2>&1 || die "ollama create $OLLAMA_SERVED_MODEL failed"
ok "$OLLAMA_SERVED_MODEL: $OLLAMA_MODEL with a ${OLLAMA_CONTEXT}-token context (served as factory-local)"
