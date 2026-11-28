"""CLI: run the A5 independent review over the real CMTE1 result tree.

The review is deliberately written against the artefacts on disk, not against
the numbers the campaign reports: it re-walks the ledger hash chain, re-derives
the per-stage charges, re-checks the P1 rows against the frozen design bounds and
the 358.25 m2 reference area, re-checks the lift identity on the P0 rows, verifies
that the P2 sealed queries share no design across tasks, and re-integrates every
trajectory anytime curve.  Missing stages are reported as skipped, never as pass.

Usage (from the worktree root, with the RCAIDE conda python):
    python research/concorde_metaopt/cmte1/scripts/run_review.py
"""

from __future__ import annotations

import json
import os
import sys
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import independent_review as review_mod

RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")


def main(argv):
    started = time.perf_counter()
    payload = review_mod.run_review(
        RESULTS,
        p1_limit=None,
        include_p3=True,
        include_p4=True,
    )
    payload["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    path = os.path.join(RESULTS, "review", "independent_review.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    print("[review] ok=%s failed=%s skipped=%s" % (payload.get("ok"), payload.get("failed_checks"), payload.get("skipped")), flush=True)
    print("[review] wrote " + path + " (%.1f s)" % payload["elapsed_seconds"], flush=True)


if __name__ == "__main__":
    main(sys.argv)
