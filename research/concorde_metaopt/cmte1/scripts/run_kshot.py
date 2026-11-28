"""CLI: run the offline K-shot diagnostic on the frozen P1 lattice.

Usage (from the worktree root, with the RCAIDE conda python):
    python research/concorde_metaopt/cmte1/scripts/run_kshot.py

The diagnostic charges no aerodynamic evaluation: it only re-reads the
sealed P1 rows and re-trains the same cross-fitted experts.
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

from research.concorde_metaopt.cmte1 import kshot
from research.concorde_metaopt.cmte1 import m1 as m1_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod

RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")


def main():
    started = time.perf_counter()
    split = task_mod.build_split()
    corpus = m1_mod.load_corpus(split, os.path.join(RESULTS, "p1"), splits=("source",))
    payload = kshot.run_kshot(corpus)
    payload["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    path = os.path.join(RESULTS, "kshot", "kshot_report.json")
    payload["report_sha256"] = kshot.write_report(payload, path)
    print("[kshot] wrote " + path, flush=True)
    for key in sorted(payload["table"]):
        row = payload["table"][key]
        print(
            "[kshot] K=%s jt=%.3e maml=%.3e fused=%.3e maml_wins=%d/%d"
            % (key, row["jt_mse"], row["maml_mse"], row["fused_mse"], row["maml_wins"], row["n_tasks"]),
            flush=True,
        )
    print("[kshot] n_rows=%d elapsed=%.1fs" % (payload["n_rows"], payload["elapsed_seconds"]), flush=True)


if __name__ == "__main__":
    main()
