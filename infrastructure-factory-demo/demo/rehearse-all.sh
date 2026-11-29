#!/usr/bin/env bash
# The Definition of done, as a loop: N cycles of make reset, Act I, Act II and
# Act III, each act checked by its own rehearsal script, with a summary table.
#   demo/rehearse-all.sh [cycles]
#   OFFLINE=1 demo/rehearse-all.sh [cycles]   the cluster without internet and
#                                             the developer agent sandboxed to
#                                             this machine (venue rehearsal)
. "$(dirname "$0")/../bootstrap/lib.sh"
cycles=${1:-1}
out_dir="$STATE_DIR/rehearsals"
mkdir -p "$out_dir"
summary="$out_dir/all-$(date +%Y%m%d-%H%M%S).txt"

if [ -n "${OFFLINE:-}" ]; then
  "$ROOT/bootstrap/offline.sh" on
  trap '"$ROOT/bootstrap/offline.sh" off' EXIT
  export OFFLINE
fi

printf '%-6s %-12s %-14s %-14s %-14s\n' cycle reset "act I" "act II" "act III" | tee "$summary"
passed=0
for i in $(seq 1 "$cycles"); do
  row=""
  t=$SECONDS
  if "$ROOT/demo/reset.sh" >"$out_dir/cycle-$i-reset.txt" 2>&1; then r="ok $((SECONDS - t))s"
  else r="FAIL $((SECONDS - t))s"; fi
  [ $((SECONDS - t)) -lt 60 ] || r="SLOW $((SECONDS - t))s"
  row="$r"
  ok_all=true
  case "$r" in ok*) ;; *) ok_all=false ;; esac
  for act in 1 2 3; do
    t=$SECONDS
    if "$ROOT/demo/rehearse-act$act.sh" 1 >"$out_dir/cycle-$i-act$act.txt" 2>&1; then res="ok $((SECONDS - t))s"
    else res="FAIL $((SECONDS - t))s"; ok_all=false; fi
    row="$row|$res"
  done
  $ok_all && passed=$((passed + 1))
  IFS='|' read -r a b c d <<<"$row"
  printf '%-6s %-12s %-14s %-14s %-14s\n' "$i" "$a" "$b" "$c" "$d" | tee -a "$summary"
done
echo
if [ "$passed" = "$cycles" ]; then ok "$passed of $cycles cycles passed (model $(agent_model)${OFFLINE:+, offline}); $summary"
else printf '%sERR%s %s of %s cycles passed; logs in %s\n' "$C_R" "$C_0" "$passed" "$cycles" "$out_dir"; exit 1; fi
