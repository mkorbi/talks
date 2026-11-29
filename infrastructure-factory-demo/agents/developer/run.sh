#!/usr/bin/env bash
# The developer agent of Act I. Default: goose (AAIF). AGENT=claude: Claude Code.
#
# Either way its only tools are the platform MCP server, reached through
# agentgateway with the developer-agent key, and its model calls go through the
# gateway too (model from LLM_BACKEND). It has no shell, no file tools, no
# kubectl, no Git, and none of this machine's agent settings, skills, plugins,
# memory or logins: it starts with an empty environment and its own home in
# .state/developer-agent/.
#
# Its workspace is the developer's project: checkout's AGENTS.md (team, region,
# data class) and the platform's request-infrastructure skill in
# .agents/skills/ (Agent Skills format). goose reads both itself.
#
#   agents/developer/run.sh                    interactive, for the stage
#   agents/developer/run.sh --print <file>     headless with a prompt file;
#                                              stream-json events on stdout
#   OFFLINE=1 ...                              macOS sandbox: localhost only
. "$(dirname "$0")/../../bootstrap/lib.sh"

[ -f "$AGENT_KEYS_FILE" ] || die "no agent keys yet, run make up"
# shellcheck disable=SC1090
. "$AGENT_KEYS_FILE"
agent=${AGENT:-goose}
home="$STATE_DIR/developer-agent"
work="$home/workspace"
model="$(agent_model)"
gateway="http://localhost:$GATEWAY_PORT"
mkdir -p "$home/home" "$work"
chmod 700 "$home"

# The developer's project, fresh on every start.
rm -rf "${work:?}/.agents" "${work:?}/AGENTS.md"
mkdir -p "$work/.agents/skills"
cp "$ROOT/apps/checkout/AGENTS.md" "$work/AGENTS.md"
cp -R "$ROOT/skills/request-infrastructure" "$work/.agents/skills/"
system="$(cat "$ROOT/agents/developer/system-prompt.md")"

print=""
if [ "${1:-}" = "--print" ]; then
  [ -f "${2:-}" ] || die "usage: $0 --print <prompt-file>"
  print=$2
fi

# OFFLINE=1 (rehearsing the venue without internet): a macOS sandbox lets the
# agent reach only this machine, so it can only use agentgateway.
sandbox=()
if [ -n "${OFFLINE:-}" ]; then
  command -v sandbox-exec >/dev/null || die "OFFLINE=1 needs macOS sandbox-exec"
  sandbox=(sandbox-exec -p '(version 1)(allow default)(deny network-outbound)
    (allow network-outbound (remote ip "localhost:*"))(allow network-outbound (remote unix-socket))')
fi
cd "$work"

if [ "$agent" = goose ]; then
  goose_bin="$(command -v goose)" || die "goose is required for the developer agent (tested with $GOOSE_TESTED_VERSION)"
  have="$(goose --version 2>/dev/null | tr -d ' ')"
  [ "$have" = "$GOOSE_TESTED_VERSION" ] || warn "goose $have differs from tested $GOOSE_TESTED_VERSION"
  # goose's own config: every bundled extension off (shell, file editing,
  # extension manager, subagents, ...), the platform as the only extension,
  # the model through agentgateway's OpenAI-compatible route, no telemetry.
  mkdir -p "$home/goose/config"
  jq -n --arg gw "$gateway" --arg key "$DEVELOPER_AGENT_KEY" --arg model "$model" '
    {GOOSE_PROVIDER: "openai", GOOSE_MODEL: $model, OPENAI_HOST: $gw, GOOSE_MODE: "auto",
     GOOSE_TELEMETRY_ENABLED: false,
     extensions: ((["apps", "todo", "analyze", "chatrecall", "summarize", "scheduler", "code_execution",
                    "tom", "skills", "extensionmanager", "summon", "developer"]
                   | map({key: ., value: {enabled: false, type: "platform", name: ., bundled: true}}) | from_entries)
                  + {platform: {enabled: true, type: "streamable_http", name: "platform", uri: ($gw + "/mcp"),
                                timeout: 120, headers: {Authorization: ("Bearer " + $key)}}})}' \
    >"$home/goose/config/config.yaml"
  chmod 600 "$home/goose/config/config.yaml"
  if [ -n "$print" ]; then
    args=(run --no-session -i "$print" --system "$system" --output-format stream-json --max-turns 40)
    stdin=/dev/null
  else
    args=(session --system "$system")
    stdin=/dev/stdin
  fi
  exec ${sandbox[@]+"${sandbox[@]}"} env -i HOME="$home/home" USER="${USER:-}" LANG="${LANG:-en_US.UTF-8}" \
    TERM="${TERM:-xterm-256color}" PATH="$(dirname "$goose_bin"):/usr/bin:/bin" \
    GOOSE_PATH_ROOT="$home/goose" GOOSE_DISABLE_KEYRING=1 GOOSE_TELEMETRY_OFF=1 \
    OPENAI_API_KEY="$DEVELOPER_AGENT_KEY" \
    "$goose_bin" "${args[@]}" <"$stdin"
fi

[ "$agent" = claude ] || die "AGENT is goose or claude"
claude_bin="$(command -v claude)" || die "Claude Code is required for AGENT=claude (tested with $CLAUDE_CODE_TESTED_VERSION)"
have="$(claude --version 2>/dev/null | cut -d' ' -f1)"
[ "$have" = "$CLAUDE_CODE_TESTED_VERSION" ] || warn "Claude Code $have differs from tested $CLAUDE_CODE_TESTED_VERSION"
mkdir -p "$home/config"

# The one MCP server, with the developer identity (key stays in .state/).
jq -n --arg url "$gateway/mcp" --arg key "$DEVELOPER_AGENT_KEY" \
  '{mcpServers: {platform: {type: "http", url: $url, headers: {Authorization: ("Bearer " + $key)}}}}' \
  >"$home/mcp.json"
chmod 600 "$home/mcp.json"

# A fresh config dir would start with onboarding and a trust dialog.
state="$home/config/.claude.json"
[ -s "$state" ] || echo '{}' >"$state"
jq --arg w "$work" '.hasCompletedOnboarding = true
  | .projects[$w].hasTrustDialogAccepted = true' "$state" >"$state.tmp" && mv "$state.tmp" "$state"

args=(
  --bare                        # no hooks, plugins, CLAUDE.md, auto-memory or keychain
  --setting-sources user        # only .state/developer-agent/config, not this repo's settings
  --tools ""                    # no built-in tools at all: no Bash, Read, Edit, WebFetch
  --strict-mcp-config --mcp-config "$home/mcp.json"
  --allowedTools mcp__platform  # its tools run without a prompt; the guardrails are policy
  --permission-mode dontAsk     # anything else is denied, never asked
  --disable-slash-commands
  --model "$model"
  # --bare skips AGENTS.md and skills: hand both over in the system prompt.
  --append-system-prompt "$system

$(cat "$work/AGENTS.md")

$(awk 'n == 2; /^---$/ {n++}' "$work/.agents/skills/request-infrastructure/SKILL.md")"
)
stdin=/dev/stdin
if [ -n "$print" ]; then
  args+=(-p "$(cat "$print")" --output-format stream-json --verbose --no-session-persistence)
  stdin=/dev/null
fi

# MCP_TOOL_TIMEOUT: env.status may wait 60s on the server; the default is 60s.
exec ${sandbox[@]+"${sandbox[@]}"} env -i HOME="$HOME" USER="${USER:-}" LANG="${LANG:-en_US.UTF-8}" TERM="${TERM:-xterm-256color}" \
  PATH="$(dirname "$claude_bin"):/usr/bin:/bin" \
  CLAUDE_CONFIG_DIR="$home/config" \
  ANTHROPIC_BASE_URL="$gateway" ANTHROPIC_AUTH_TOKEN="$DEVELOPER_AGENT_KEY" \
  ANTHROPIC_MODEL="$model" ANTHROPIC_DEFAULT_OPUS_MODEL="$model" ANTHROPIC_DEFAULT_SONNET_MODEL="$model" \
  ANTHROPIC_DEFAULT_HAIKU_MODEL="$model" CLAUDE_CODE_SUBAGENT_MODEL="$model" \
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1 DISABLE_TELEMETRY=1 DISABLE_ERROR_REPORTING=1 \
  MCP_TOOL_TIMEOUT=120000 \
  "$claude_bin" "${args[@]}" <"$stdin"
