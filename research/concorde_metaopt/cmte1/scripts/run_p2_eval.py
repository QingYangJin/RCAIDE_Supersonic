"""CLI: score every arm on the sealed P2 test queries (no new aerodynamic budget).

P2 bought 128 sealed query designs per test task and never let them touch a fitting
step.  This script turns them into the predictive-accuracy endpoint: how close is
each arm, and how close is the structural baseline, on the test conditions that the
optimisation stages never scored.  Support sets come from the recorded P4 trajectories,
whose first five evaluations are the shared support designs, so nothing is re-evaluated.
"""

from __future__ import annotations

import json
import os
import sys
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))


def _normalise_temp():
    import re

    pattern = re.compile(r"^/([a-zA-Z])/(.*)$")
    for name in ("TEMP", "TMP", "TMPDIR"):
        value = os.environ.get(name)
        if not value:
            continue
        match = pattern.match(value)
        if match:
            os.environ[name] = "%s:/%s" % (match.group(1).upper(), match.group(2))
    root = os.path.join(REPO_ROOT, "_pytmp")
    os.makedirs(root, exist_ok=True)
    os.environ["TEMP"] = root
    os.environ["TMP"] = root


_normalise_temp()
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract, m1 as m1_mod
from research.concorde_metaopt.cmte1 import p2_eval
from research.concorde_metaopt.cmte1 import tasks as task_mod

RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")


def main(argv):
    started = time.perf_counter()
    split = task_mod.build_split()
    m1_dir = os.path.join(RESULTS, "m1")
    bundle = m1_mod.load_bundle(m1_dir)
    def progress(index, total, task):
        print("[p2-eval] %d/%d %s %s" % (index, total, task.task_id, task.stratum), flush=True)

    selected = tuple(argv[1:]) or None
    payload = p2_eval.run_p2_eval(
        split,
        p2_root=os.path.join(RESULTS, "p2"),
        p1_root=os.path.join(RESULTS, "p1"),
        trajectory_root=os.path.join(RESULTS, "p4", "trajectories"),
        bundle=bundle,
        seed=contract.MODEL_SEEDS[0],
        task_ids=selected,
        progress=progress,
    )
    payload["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    path = os.path.join(RESULTS, "p2_eval", "p2_eval_report.json" if selected is None else "p2_eval_partial.json")
    digest = p2_eval.write_report(payload, path)
    print("[p2-eval] wrote " + path, flush=True)
    print("[p2-eval] digest " + digest, flush=True)
    summary = payload["summary"]
    for arm, entry in sorted(summary["per_arm"].items(), key=lambda kv: kv[1]["mean_task_mse"]):
        print("[p2-eval] %-24s mse %.6e mae %.6e" % (arm, entry["mean_task_mse"], entry["mean_task_mae"]), flush=True)
    print("[p2-eval] elapsed %.1f s" % payload["elapsed_seconds"], flush=True)


if __name__ == "__main__":
    main(sys.argv)