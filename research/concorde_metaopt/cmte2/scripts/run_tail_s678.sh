#!/usr/bin/env bash
# CMTE#2 tail: analyse S6, pay and analyse S7 and S8, close the R reserve,
# then run the independent A5 audit over everything that now exists.
set -u
cd "$(dirname "$0")/../../../.." || exit 1
WT="$(pwd)"
PY="/d/Anaconda/envs/RCAIDE/python.exe"
export TEMP="$WT/_pytmp"
export TMP="$WT/_pytmp"
export TMPDIR="$WT/_pytmp"
mkdir -p "$WT/_pytmp"
LOG="$WT/results/cmte2/tail_s678.log"
: > "$LOG"

step() {
  echo "=== $* ===" | tee -a "$LOG"
}

run() {
  echo "--- $* ---" | tee -a "$LOG"
  "$@" >>"$LOG" 2>&1
  code=$?
  echo "--- exit $code ---" | tee -a "$LOG"
  return $code
}

step "preflight S7/S8 artefacts"
run "$PY" research/concorde_metaopt/cmte2/scripts/preflight_tail.py || exit 5

step "analyse S6"
run "$PY" research/concorde_metaopt/cmte2/scripts/analyse_stage.py s6 || exit 10

step "run S7"
run "$PY" research/concorde_metaopt/cmte2/scripts/run_s7.py || exit 20

step "analyse S7"
run "$PY" research/concorde_metaopt/cmte2/scripts/analyse_stage.py s7 || exit 30

step "run S8"
run "$PY" research/concorde_metaopt/cmte2/scripts/run_s8.py || exit 40

step "analyse S8"
run "$PY" research/concorde_metaopt/cmte2/scripts/analyse_stage.py s8 || exit 50

step "close the R reserve"
run "$PY" research/concorde_metaopt/cmte2/scripts/run_r.py || exit 60

step "A5 audit"
run "$PY" research/concorde_metaopt/cmte2/scripts/audit_a5.py || exit 70

step "done"
