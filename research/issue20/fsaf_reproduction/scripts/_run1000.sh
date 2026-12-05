#!/bin/bash
cd /d/RCAIDE/research/fsaf_reproduction || exit 1
export MPLBACKEND=Agg
export PYTHONIOENCODING=utf-8
export MPLCONFIGDIR='D:/RCAIDE/research/fsaf_reproduction/_mplcfg'
PY=./env2/Scripts/python.exe
echo "[start] $(date '+%F %T') best_iter=999 suffix=_b1000"
$PY a3_adapt_all.py --model 2026-12-05-15-09-43 --best-iter 999 --shot-step 5 --kinds gp,bb --suffix _b1000 > _a3adapt1000.log 2>&1
echo "[adapt rc=$?] $(date '+%F %T')"
$PY a3_run_jobs.py --jobs out/_a3jobs_fsaf1000_adapt_all.json --concurrency 3 --retries 1 --max-hours 6 > _a3fsaf1000_eval.log 2>&1
echo "[eval rc=$?] $(date '+%F %T')"
$PY refresh_all.py > _a3refresh1000.log 2>&1
echo "[refresh rc=$?] $(date '+%F %T')"
touch out/.fsaf1000_done
echo "[ALL DONE] $(date '+%F %T')"