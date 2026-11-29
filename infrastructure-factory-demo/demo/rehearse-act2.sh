#!/usr/bin/env bash
# Rehearse Act II unattended N times (default 1): the faulty deploy, the alert,
# the platform agent's rollback PR, the presenter's approval (via the API) and
# the recovery. Each run's output lands in .state/rehearsals/.
#   demo/rehearse-act2.sh [runs]
. "$(dirname "$0")/../bootstrap/lib.sh"
runs=${1:-1}
out_dir="$STATE_DIR/rehearsals"
mkdir -p "$out_dir"
passed=0
for i in $(seq 1 "$runs"); do
  echo
  log "Act II rehearsal $i of $runs (model $(agent_model))"
  run="$out_dir/act2-$(date +%Y%m%d-%H%M%S)"
  if ACT2_APPROVE=1 NO_BROWSER=1 "$ROOT/demo/act2.sh" 2>&1 | tee "$run.txt"; then
    passed=$((passed + 1))
  else
    kubectl -n factory-platform logs deploy/platform-agent --since=15m >"$run.agent.log" 2>&1 || true
    warn "run $i failed; platform agent log in $run.agent.log"
  fi
done
echo
if [ "$passed" = "$runs" ]; then ok "Act II rehearsal: $passed of $runs runs passed"
else printf '%sERR%s Act II rehearsal: %s of %s runs passed\n' "$C_R" "$C_0" "$passed" "$runs"; exit 1; fi
