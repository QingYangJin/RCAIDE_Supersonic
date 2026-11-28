"""CLI: run one frozen CMTE1 stage matrix.

Usage (from the worktree root, with the RCAIDE conda python):
    python research/concorde_metaopt/cmte1/scripts/run_stage.py P2
    python research/concorde_metaopt/cmte1/scripts/run_stage.py P3
    python research/concorde_metaopt/cmte1/scripts/run_stage.py P4
    python research/concorde_metaopt/cmte1/scripts/run_stage.py P5
    python research/concorde_metaopt/cmte1/scripts/run_stage.py P6
    python research/concorde_metaopt/cmte1/scripts/run_stage.py P7

The script refuses to run a stage whose frozen cap it cannot fill exactly, and
it re-reads the ledger after the stage so the reported charge is the real one.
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

from research.concorde_metaopt.cmte1 import contract, evaluator as evaluator_mod, ledger as ledger_mod, m1 as m1_mod, p5_backends, p6 as p6_mod, p7 as p7_mod, stages
from research.concorde_metaopt.cmte1 import tasks as task_mod

RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")
LEDGER_DIR = os.path.join(RESULTS, "ledger")
DESIGN_CONFIG = os.path.join(REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml")


def _stage_dir(stage):
    return os.path.join(RESULTS, stage.lower())


def main(argv):
    stage = (argv[1] if len(argv) > 1 else "").upper()
    if stage not in ("P2", "P3", "P4", "P5", "P6", "P7"):
        raise SystemExit("usage: run_stage.py P2|P3|P4|P5|P6|P7")
    started = time.perf_counter()
    split = task_mod.build_split()
    ledger = ledger_mod.CMTE1Ledger(LEDGER_DIR)
    print("[stage] ledger charged before: " + json.dumps(ledger.per_stage_charged, sort_keys=True), flush=True)
    evaluator = evaluator_mod.FixedAlphaEvaluator(REPO_ROOT, DESIGN_CONFIG, lattice=(20, 10))
    root = _stage_dir(stage)
    os.makedirs(root, exist_ok=True)
    progress = stages.make_stage_progress(stage)
    if stage == "P2":
        summary = stages.run_p2(split, ledger, root, evaluator, progress=progress)
    elif stage == "P7":
        verification = evaluator_mod.FixedAlphaEvaluator(
            REPO_ROOT, DESIGN_CONFIG, lattice=p7_mod.VERIFICATION_LATTICE
        )
        summary = p7_mod.run_p7(
            split,
            ledger,
            root,
            {
                p7_mod.PRODUCTION_LATTICE: evaluator,
                p7_mod.VERIFICATION_LATTICE: verification,
            },
            p4_root=_stage_dir("P4"),
            progress=progress,
        )
    else:
        m1_dir = os.path.join(RESULTS, "m1")
        if not os.path.exists(os.path.join(m1_dir, "m1_bundle.pkl")):
            raise SystemExit("M1 bundle missing: run scripts/run_m1.py first (%s)" % m1_dir)
        bundle = m1_mod.load_bundle(m1_dir)
        if stage == "P5":
            summary = p5_backends.run_p5(split, ledger, root, evaluator, bundle, progress=progress)
        elif stage == "P6":
            p1_root = os.path.join(RESULTS, "p1")
            corpus = m1_mod.load_corpus(split, p1_root, splits=("source",))
            summary = p6_mod.run_p6(
                split, ledger, root, evaluator, corpus, bundle, progress=progress
            )
        elif stage == "P3":
            summary = stages.run_arm_matrix(
                split,
                ledger,
                root,
                evaluator,
                bundle,
                stage="P3",
                split_name="val",
                seeds=stages.P3_SEEDS,
                budget=stages.P3_BUDGET,
                progress=progress,
            )
        else:
            summary = stages.run_arm_matrix(
                split,
                ledger,
                root,
                evaluator,
                bundle,
                stage="P4",
                split_name="test",
                seeds=contract.MODEL_SEEDS,
                budget=stages.P4_BUDGET,
                progress=progress,
            )
    elapsed = time.perf_counter() - started
    summary["elapsed_seconds"] = round(elapsed, 3)
    summary["ledger"] = ledger.summary()
    summary["ledger_consistency"] = ledger.assert_consistent()
    summary["evaluator_provenance"] = evaluator.provenance()
    path = os.path.join(root, "%s_stage_summary.json" % stage.lower())
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(summary, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    print("[stage] wrote " + path, flush=True)
    print("[stage] charged " + json.dumps(summary["ledger"]["stage_used"], sort_keys=True), flush=True)
    print("[stage] elapsed %.1f s" % elapsed, flush=True)


if __name__ == "__main__":
    main(sys.argv)