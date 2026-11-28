"""CLI: run the pre-registered CMTE1 R batches.

Every batch is booked through r_stage.WithdrawalBook *before* any solver time
is spent, so an aborted run cannot quietly overspend the reserve.  Batches are
independently skippable: pass the batch names you want on the command line.

Usage (from the worktree root, with the RCAIDE conda python):
    python research/concorde_metaopt/cmte1/scripts/run_r.py plan
    python research/concorde_metaopt/cmte1/scripts/run_r.py THIRD_LATTICE
    python research/concorde_metaopt/cmte1/scripts/run_r.py REPLICATION
    python research/concorde_metaopt/cmte1/scripts/run_r.py GAP_FILL
    python research/concorde_metaopt/cmte1/scripts/run_r.py ALL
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

from research.concorde_metaopt.cmte1 import contract, evaluator as evaluator_mod, ledger as ledger_mod
from research.concorde_metaopt.cmte1 import m1 as m1_mod
from research.concorde_metaopt.cmte1 import r_plan, r_stage
from research.concorde_metaopt.cmte1 import tasks as task_mod

RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")
LEDGER_DIR = os.path.join(RESULTS, "ledger")
R_DIR = os.path.join(RESULTS, "r")
DESIGN_CONFIG = os.path.join(REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml")


def _progress(event):
    print("[R] " + json.dumps(event, sort_keys=True), flush=True)


def _write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def _plan(split, corpus):
    p7_summary = os.path.join(RESULTS, "p7", "p7_stage_summary.json")
    requests = r_plan.third_lattice_requests(p7_summary, split)
    cells = r_plan.replication_cells(split)
    gap_tasks = [task.task_id for task in split["source"]]
    path = os.path.join(R_DIR, "r_plan.json")
    digest = r_plan.write_plan(
        path,
        third_lattice_requests=requests,
        replication_cells=cells,
        gap_fill_tasks=gap_tasks,
    )
    print("[R] plan written %s sha256=%s" % (path, digest), flush=True)
    total = len(requests) + len(cells) * r_plan.REPLICATION_BUDGET + len(gap_tasks) * r_plan.GAP_FILL_PER_TASK
    print("[R] planned evaluations: %d of %d reserved" % (total, sum(r_stage.R_PURPOSES.values())), flush=True)
    return requests, cells, gap_tasks


def main(argv):
    batches = [str(value).upper() for value in argv[1:]] or ["ALL"]
    if batches == ["ALL"]:
        batches = ["THIRD_LATTICE", "REPLICATION", "GAP_FILL"]
    started = time.perf_counter()
    split = task_mod.build_split()
    ledger = ledger_mod.CMTE1Ledger(LEDGER_DIR)
    print("[R] ledger charged before: " + json.dumps(ledger.per_stage_charged, sort_keys=True), flush=True)
    corpus = m1_mod.load_corpus(
        split, os.path.join(RESULTS, "p1"), splits=("source",)
    )
    requests, cells, gap_tasks = _plan(split, corpus)
    book = r_stage.WithdrawalBook(os.path.join(R_DIR, "withdrawals"))
    summary = {"schema": r_plan.SCHEMA, "stage": "R", "batches": {}}
    if "THIRD_LATTICE" in batches:
        review = "A5: third lattice is a numeric-resolution control, not a new tuning axis; every arm-best design is re-solved once."
        book.withdraw(
            r_plan.PURPOSE_NUMERIC_REPAIR_REVERIFICATION,
            len(requests),
            reason="Re-solve every arm-best configuration on lattice %dx%d to separate lattice resolution from arm quality." % r_plan.THIRD_LATTICE,
            review=review,
            repairs_stage="P7",
        )
        evaluator = evaluator_mod.FixedAlphaEvaluator(
            REPO_ROOT, DESIGN_CONFIG, lattice=r_plan.THIRD_LATTICE
        )
        rows = r_plan.run_third_lattice_batch(
            evaluator, ledger, requests, root_dir=R_DIR
        )
        summary["batches"]["THIRD_LATTICE"] = {
            "purpose": r_plan.PURPOSE_NUMERIC_REPAIR_REVERIFICATION,
            "n_rows": len(rows),
            "lattice": list(r_plan.THIRD_LATTICE),
            "rows": [{"tag": row["tag"], "status": row["status"], "cl": row["cl"]} for row in rows],
        }
        print("[R] third lattice rows: %d" % len(rows), flush=True)
    if "REPLICATION" in batches:
        m1_dir = os.path.join(RESULTS, "m1")
        bundle = m1_mod.load_bundle(m1_dir)
        spent = sum(int(cell["budget"]) for cell in cells)
        book.withdraw(
            r_plan.PURPOSE_MECHANISM_DEVELOPMENT,
            spent,
            reason="Replicate the CMTE-versus-JT contrast at seeds %s outside the frozen five." % (list(r_plan.REPLICATION_SEEDS),),
            review="A5: additional seeds are a replication check on an already-frozen protocol; the arm definitions, budget and lattice are unchanged.",
            repairs_stage="P4",
        )
        rows = r_plan.run_replication(
            cells, bundle, evaluator_mod.FixedAlphaEvaluator(REPO_ROOT, DESIGN_CONFIG, lattice=(20, 10)), ledger,
            root_dir=R_DIR,
            progress=_progress,
        )
        summary["batches"]["REPLICATION"] = {
            "purpose": r_plan.PURPOSE_MECHANISM_DEVELOPMENT,
            "n_cells": len(rows),
            "seeds": list(r_plan.REPLICATION_SEEDS),
            "summary": r_plan.summarise_replication(rows),
            "cells": rows,
        }
        print("[R] replication cells: %d" % len(rows), flush=True)
    if "GAP_FILL" in batches:
        per_task = r_plan.GAP_FILL_PER_TASK
        book.withdraw(
            r_plan.PURPOSE_P1_GAP_FILL,
            per_task * len(gap_tasks),
            reason="Buy a %d-point local refinement around each source-task best P1 design to test whether the frozen 256-point lattice left a systematic gap." % per_task,
            review="A5: gap-fill designs are drawn around already-paid P1 observations, never around test tasks; they cannot leak held-out information.",
            repairs_stage="P1",
        )
        evaluator = evaluator_mod.FixedAlphaEvaluator(REPO_ROOT, DESIGN_CONFIG, lattice=(20, 10))
        rows = r_plan.run_gap_fill(
            corpus, evaluator, ledger, root_dir=R_DIR, progress=_progress
        )
        summary["batches"]["GAP_FILL"] = {
            "purpose": r_plan.PURPOSE_P1_GAP_FILL,
            "n_rows": len(rows),
            "summary": r_plan.summarise_gap_fill(rows),
        }
        print("[R] gap fill rows: %d" % len(rows), flush=True)
    elapsed = time.perf_counter() - started
    summary["elapsed_seconds"] = round(elapsed, 3)
    summary["withdrawals"] = book.summary()
    summary["ledger"] = ledger.summary()
    summary["ledger_consistency"] = ledger.assert_consistent()
    path = os.path.join(R_DIR, "r_stage_summary.json")
    _write_json(path, summary)
    print("[R] wrote " + path, flush=True)
    print("[R] charged " + json.dumps(summary["ledger"]["stage_used"], sort_keys=True), flush=True)
    print("[R] withdrawals " + json.dumps(summary["withdrawals"]["used"], sort_keys=True), flush=True)
    print("[R] elapsed %.1f s" % elapsed, flush=True)


if __name__ == "__main__":
    main(sys.argv)
