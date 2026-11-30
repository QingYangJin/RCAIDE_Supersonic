#!/usr/bin/env bash
# Wait for S6 to finish, verify its charge, then hand over to the S6->S8 tail.
set -u
cd "$(dirname "$0")/../../../.." || exit 1
WT="$(pwd)"
PY="/d/Anaconda/envs/RCAIDE/python.exe"
export TEMP="$WT/_pytmp" TMP="$WT/_pytmp" TMPDIR="$WT/_pytmp"
S6="$WT/results/cmte2/s6"
LOG="$WT/results/cmte2/wait_s6.log"
: > "$LOG"

for _ in $(seq 1 720); do
  n=$(ls "$S6/trajectories" 2>/dev/null | wc -l | tr -d " ")
  if [ -f "$S6/s6_summary.json" ] && [ "$n" = "216" ]; then
    echo "[wait_s6] S6 complete: $n trajectories at $(date +%H:%M:%S)" | tee -a "$LOG"
    "$PY" "$WT/research/concorde_metaopt/cmte2/scripts/check_s6.py" "$S6/s6_summary.json" >>"$LOG" 2>&1
    if [ $? -ne 0 ]; then
      echo "[wait_s6] S6 failed its own integrity gate" | tee -a "$LOG"
      exit 9
    fi
    exec bash "$WT/research/concorde_metaopt/cmte2/scripts/run_tail_s678.sh"
  fi
  sleep 60
done
echo "[wait_s6] timed out waiting for S6" | tee -a "$LOG"
exit 8
