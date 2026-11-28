"""CLI: run the tail of the frozen CMTE1 matrix once P4 has finished.

Usage (from the worktree root, with the RCAIDE conda python):
    python research/concorde_metaopt/cmte1/scripts/run_tail.py

The script blocks until the P4 stage summary exists, then runs P5, P6 and P7
in that order.  Every stage keeps its own frozen cap assertion, so a failure
in one stage cannot silently spend the next stage budget.
"""

from __future__ import annotations

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import run_stage

POLL_SECONDS = 30.0
STAGES = ("P5", "P6", "P7")


def _summary_path(stage):
    return os.path.join(run_stage.RESULTS, stage.lower(), "%s_stage_summary.json" % stage.lower())


def wait_for_p4():
    path = _summary_path("P4")
    started = time.time()
    while not os.path.exists(path):
        print("[tail] waiting for %s (%.1f min elapsed)" % (path, (time.time() - started) / 60.0), flush=True)
        time.sleep(POLL_SECONDS)
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    charged = int(payload.get("charged") or 0)
    print("[tail] P4 summary found, charged=%d" % charged, flush=True)
    return payload


def main():
    p4 = wait_for_p4()
    written = {}
    for stage in STAGES:
        if os.path.exists(_summary_path(stage)):
            print("[tail] %s already complete, skipping" % stage, flush=True)
            continue
        print("[tail] starting %s" % stage, flush=True)
        run_stage.main(["run_stage.py", stage])
        written[stage] = _summary_path(stage)
        print("[tail] finished %s" % stage, flush=True)
    print("[tail] done " + json.dumps(sorted(written), ensure_ascii=False), flush=True)
    print("[tail] p4_charged=%s" % (p4.get("charged"),), flush=True)


if __name__ == "__main__":
    main()
