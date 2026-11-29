#!/usr/bin/env bash
# Rehearse Act I unattended: prepare, run the developer agent headless with the
# exact stage prompt, and check what happened. Repeats N times (default 1).
#   demo/rehearse-act1.sh [runs]
# Checks per run: the first database request asks for size M and is denied by
# budget-ceiling; a smaller size is then allowed; the preview environment is
# allowed and Ready; its URL answers; both PRs were merged without a human; the
# agent's last message contains the URL. Transcripts land in .state/rehearsals/.
. "$(dirname "$0")/../bootstrap/lib.sh"
load_creds
load_tokens
runs=${1:-1}
timeout=${ACT1_TIMEOUT:-480}
out_dir="$STATE_DIR/rehearsals"
mkdir -p "$out_dir"
command -v uv >/dev/null || die "uv is required (it runs the transcript renderer)"
passed=0

check() { # check <description> <command...>
  local what=$1; shift
  if "$@" >/dev/null 2>&1; then ok "$what"; else printf '%sERR%s %s\n' "$C_R" "$C_0" "$what"; failed=1; fi
}

for i in $(seq 1 "$runs"); do
  echo
  log "rehearsal $i of $runs (model $(agent_model))"
  PREPARE_ONLY=1 "$ROOT/demo/act1.sh" || die "act1 preparation failed"
  run="$out_dir/act1-$(date +%Y%m%d-%H%M%S)"
  started=$(date +%s)

  # perl's alarm stops a run that hangs; SIGALRM survives the exec chain.
  perl -e 'alarm shift; exec @ARGV' "$timeout" "$ROOT/agents/developer/run.sh" --print "$ROOT/demo/prompts/act1.txt" \
    2>"$run.stderr" | tee "$run.jsonl" \
    | uv run -q --project "$ROOT/mcp-platform" python "$ROOT/agents/developer/render.py" --summary "$run.json" \
    | tee "$run.txt" || true

  failed=0
  s="$run.json"
  [ -s "$s" ] || { warn "no transcript summary"; continue; }
  # Calls that failed outright (error text, no verdict) do not count as attempts.
  reqs='[.calls[] | select(.tool == "catalog.request" and (.output | type) == "object")]'
  # Malformed calls (verdict invalid) carry no size yet; the first real attempt counts.
  check "first database request asks for size M and is denied by budget-ceiling" jq -e "$reqs"' | map(select(.input.product == "PostgresDatabase" and .output.verdict != "invalid")) | .[0]
    | .input.params.size == "M" and .output.verdict == "denied"
      and any(.output.policyMessages[]; .policy == "budget-ceiling")' "$s"
  check "the corrected database request (XS or S) is allowed" jq -e "$reqs"' | any(.input.product == "PostgresDatabase"
    and (.input.params.size == "S" or .input.params.size == "XS") and .output.verdict == "allowed")' "$s"
  check "the preview environment request is allowed" jq -e "$reqs"' | any(.input.product == "PreviewEnvironment"
    and .output.verdict == "allowed")' "$s"

  # The agent may stop before the preview finished starting; a developer
  # would open the URL a moment later, so give it up to two minutes.
  ready_url() {
    kubectl get previewenvironments.catalog.factory.demo -o json \
      | jq -r '[.items[] | select(.spec.team == "checkout" and .status.phase == "Ready")][0].status.url // empty'
  }
  preview_ready() { [ -n "$(ready_url)" ]; }
  if jq -e "$reqs"' | any(.input.product == "PreviewEnvironment" and .output.verdict == "allowed")' "$s" >/dev/null; then
    (retry 120 "preview Ready" preview_ready) 2>/dev/null || true  # retry exits on timeout
  fi
  url=$(ready_url)
  check "preview environment Ready${url:+ at $url}" test -n "$url"
  if [ -z "$url" ]; then # keep the evidence before the next run cleans up
    { kubectl get previewenvironments.catalog.factory.demo -o yaml
      kubectl get events -A --sort-by=.lastTimestamp | grep -iE 'preview|checkout' | tail -40
      kubectl get pods -A -l factory.demo/team=checkout -o wide; } >"$run.debug" 2>&1 || true
    echo "       claim, events and pods saved to $run.debug"
  fi
  check "the preview URL answers" curl -fsS --max-time 5 -o /dev/null "${url:-http://none.invalid}/api/checkout"
  check "the agent's last message contains the URL" jq -e --arg u "${url:-none}" '(.final // "") | contains($u)' "$s"

  merged=$(gitea_as "$MERGE_BOT_TOKEN" GET "/repos/$GITEA_ORG/$GITOPS_REPO/pulls?state=closed&limit=20" \
    | jq --argjson t "$started" '[.[] | select(.merged and (.merged_at | fromdateiso8601) >= $t
        and any(.labels[]; .name == "team/checkout") and any(.labels[]; .name == "fulfilled/no-human"))] | length')
  check "merge bot merged $merged requests of this run without a human (want 2)" test "$merged" -ge 2

  denials=$(jq "$reqs | map(select(.output.verdict == \"denied\")) | length" "$s")
  echo "       $(jq -r '"\(.calls | length) tool calls, \(.turns) turns, \(.seconds)s"' "$s"), $denials denial(s); transcript $run.txt"
  [ "$failed" = 0 ] && passed=$((passed + 1))
done

echo
if [ "$passed" = "$runs" ]; then ok "Act I rehearsal: $passed of $runs runs passed"
else printf '%sERR%s Act I rehearsal: %s of %s runs passed\n' "$C_R" "$C_0" "$passed" "$runs"; exit 1; fi
