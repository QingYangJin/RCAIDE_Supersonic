"""CLI: close out the frozen CMTE1 matrix once P7 has finished.

Waits for the P7 stage summary, then runs, in order:
  1. the pre-registered R batches (third lattice, replication, gap fill)
  2. the sealed-query predictive table from the already-paid P2 labels
  3. the editable .vsp3 geometry delivery for every reported arm best
  4. the secondary factor analysis of P5/P6/P7
  5. the Chinese figures plus CSV tables
  6. the section-11 delivery exports (training curves, cost-to-target, cost
     statement, BO state replay, the three missing figures, geometry links)
  7. the A5 independent review over the real result tree
  8. the A5 second-opinion audit that shares no code with the reviewed stack
  9. the A4 read-back from a fresh remote clone (skipped with a note when the
     commit has not been pushed yet)

Every step is skipped when its output already exists, so a rerun after a crash
resumes instead of double-spending budget.

Usage (from the worktree root, with the RCAIDE conda python):
    python research/concorde_metaopt/cmte1/scripts/run_closeout.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")
PYTHON = sys.executable
POLL_SECONDS = 60.0


def _path(*parts):
    return os.path.join(RESULTS, *parts)


def _run(script, *args):
    command = [PYTHON, os.path.join(HERE, script)] + list(args)
    print("[closeout] running " + " ".join(command[1:]), flush=True)
    started = time.perf_counter()
    completed = subprocess.run(command, cwd=REPO_ROOT)
    elapsed = time.perf_counter() - started
    print("[closeout] %s exit=%d elapsed=%.1f s" % (script, completed.returncode, elapsed), flush=True)
    if completed.returncode != 0:
        raise SystemExit("%s failed with exit %d" % (script, completed.returncode))


def wait_for(name, path):
    started = time.time()
    while not os.path.exists(path):
        print("[closeout] waiting for %s (%.1f min elapsed)" % (name, (time.time() - started) / 60.0), flush=True)
        time.sleep(POLL_SECONDS)
    print("[closeout] %s found: %s" % (name, path), flush=True)


def main():
    wait_for("P7", _path("p7", "p7_stage_summary.json"))
    if not os.path.exists(_path("r", "r_stage_summary.json")):
        _run("run_r.py", "ALL")
    else:
        print("[closeout] R summary already present, skipping", flush=True)
    if not os.path.exists(_path("p2_eval", "p2_eval_report.json")):
        _run("run_p2_eval.py")
    else:
        print("[closeout] sealed-query evaluation already present, skipping", flush=True)
    if not os.path.exists(_path("geometry", "geometry_index.json")):
        _run("export_geometry.py")
    else:
        print("[closeout] geometry index already present, skipping", flush=True)
    if not os.path.exists(_path("report", "p4_route_a_analysis.json")):
        _run("analyse_route_a.py", "P4", "test")
    else:
        print("[closeout] P4 route-A analysis already present, skipping", flush=True)
    if not os.path.exists(_path("report", "p3_route_a_analysis.json")):
        _run("analyse_route_a.py", "P3", "val")
    else:
        print("[closeout] P3 route-A analysis already present, skipping", flush=True)
    if not os.path.exists(_path("report", "factor_analysis.json")):
        _run("analyse_factors.py")
    else:
        print("[closeout] factor analysis already present, skipping", flush=True)
    if not os.path.exists(_path("delivery", "delivery_index.json")):
        _run("run_delivery.py")
    else:
        print("[closeout] delivery exports already present, skipping", flush=True)
    _run("build_report.py")
    if not os.path.exists(_path("review", "independent_review.json")):
        _run("run_review.py")
    else:
        print("[closeout] independent review already present, skipping", flush=True)
    if not os.path.exists(_path("review", "a5_audit.json")):
        _run("audit_a5.py", "--output", _path("review", "a5_audit.json"))
    else:
        print("[closeout] A5 second-opinion audit already present, skipping", flush=True)
    if not os.path.exists(_path("review", "a4_readback.json")):
        print("[closeout] running A4 read-back (needs the commit on the remote)", flush=True)
        completed = subprocess.run(
            [PYTHON, os.path.join(HERE, "a4_readback.py")],
            cwd=REPO_ROOT,
        )
        if completed.returncode != 0:
            print(
                "[closeout] A4 read-back did not complete; push the branch and rerun "
                "a4_readback.py so the delivery record is not left claiming a read-back "
                "that never happened",
                flush=True,
            )
    else:
        print("[closeout] A4 read-back already present, skipping", flush=True)
    print("[closeout] done", flush=True)


if __name__ == "__main__":
    main()
