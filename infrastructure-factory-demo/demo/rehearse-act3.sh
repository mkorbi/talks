#!/usr/bin/env bash
# Rehearse Act III unattended N times (default 1): the optimizer run, its PR
# against the catalog defaults, the platform-team approval (via the API) and the
# new defaults. Each run starts from the restored defaults. Output lands in
# .state/rehearsals/.
#   demo/rehearse-act3.sh [runs]
. "$(dirname "$0")/../bootstrap/lib.sh"
runs=${1:-1}
out_dir="$STATE_DIR/rehearsals"
mkdir -p "$out_dir"
passed=0
for i in $(seq 1 "$runs"); do
  echo
  log "Act III rehearsal $i of $runs (model $(agent_model))"
  run="$out_dir/act3-$(date +%Y%m%d-%H%M%S)"
  if ACT3_APPROVE=1 NO_BROWSER=1 "$ROOT/demo/act3.sh" 2>&1 | tee "$run.txt"; then
    passed=$((passed + 1))
  else
    kubectl -n factory-platform logs -l app=optimizer --tail=200 >"$run.agent.log" 2>&1 || true
    warn "run $i failed; optimizer log in $run.agent.log"
  fi
done
echo
if [ "$passed" = "$runs" ]; then ok "Act III rehearsal: $passed of $runs runs passed"
else printf '%sERR%s Act III rehearsal: %s of %s runs passed\n' "$C_R" "$C_0" "$passed" "$runs"; exit 1; fi
