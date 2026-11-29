#!/usr/bin/env bash
# Record the three acts, live, into demo/fallback/act{1,2,3}.cast: make reset,
# then each act as the rehearsal runs it (Act I with the developer agent
# headless, Acts II and III including the approval). Replay one on stage with
# make play ACT=n. Screen recordings of the browser (Grafana, Gitea) are a
# separate step, see docs/runbook.md.
. "$(dirname "$0")/../../bootstrap/lib.sh"
dir="$ROOT/demo/fallback"
rec() { uv run -q --project "$ROOT/mcp-platform" python "$dir/record.py" "$@"; }

take() { # take <n> <title> <command...>: up to 3 attempts, the first passing one is kept
  local n=$1 title=$2 try; shift 2
  for try in 1 2 3; do
    if rec "$dir/act$n.cast" "$title" -- "$@"; then ok "act $n recorded (attempt $try)"; return 0; fi
    warn "act $n attempt $try failed, recording again"
  done
  warn "act $n: no passing take; demo/fallback/act$n.cast holds the last attempt"
}

"$ROOT/demo/reset.sh"
take 1 "Act I: the developer agent, corrected by policy" "$ROOT/demo/rehearse-act1.sh" 1
take 2 "Act II: bad deploy, alert, rollback proposal" \
  env ACT2_APPROVE=1 NO_BROWSER=1 ACT2_AGENT_TIMEOUT=420 "$ROOT/demo/act2.sh"
take 3 "Act III: the optimizer changes the line" env ACT3_APPROVE=1 NO_BROWSER=1 "$ROOT/demo/act3.sh"
"$ROOT/demo/reset.sh" >/dev/null
ok "recordings in demo/fallback: $(cd "$dir" && ls -1 act*.cast | tr '\n' ' ')(the demo is reset again)"
