"""Run the S5 DE/PSO backend matrix on the six pre-registered test tasks."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time


def _normalise_temp() -> None:
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
    scratch = os.path.join(repo_root, "_pytmp")
    os.makedirs(scratch, exist_ok=True)
    for name in ("TEMP", "TMP", "TMPDIR"):
        value = os.environ.get(name)
        if value:
            match = re.match(r"^/([a-zA-Z])/(.*)$", value)
            if match:
                value = "%s:/%s" % (match.group(1).upper(), match.group(2))
        os.environ[name] = value or scratch
    os.environ["TEMP"] = os.environ["TMP"] = os.environ["TMPDIR"] = scratch


_normalise_temp()

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import evaluator as evaluator_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import contract, models, s5, split as split_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import ledger as ledger_mod  # noqa: E402

RESULTS = os.path.join(REPO_ROOT, "results", "cmte2")
LEDGER_DIR = os.path.join(RESULTS, "ledger")
DESIGN_CONFIG = os.path.join(
    REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml"
)


def _load_bundles(root: str, seeds) -> dict:
    return {int(seed): models.load_bundle(models.bundle_directory(root, int(seed))) for seed in seeds}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the CMTE#2 S5 DE/PSO backend matrix")
    parser.add_argument("--seeds", nargs="*", type=int, default=list(s5.REPEAT_SEEDS))
    parser.add_argument("--budget", type=int, default=s5.BUDGET)
    parser.add_argument("--optimisation-seed", type=int, default=s5.S5_OPT_SEED)
    parser.add_argument("--tasks", nargs="*", default=list(s5.TASK_IDS))
    parser.add_argument("--output", default=os.path.join(RESULTS, "s5"))
    parser.add_argument("--bundles", default=os.path.join(RESULTS, "models"))
    parser.add_argument("--lattice", nargs=2, type=int, default=(20, 10))
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args(argv)

    split = split_mod.build_split()
    report = split_mod.validate_split(split)
    print(
        "[s5] split %s, %d test tasks, stratum counts %s"
        % (
            split_mod.split_fingerprint(split)[:16],
            report["n_test"],
            report["stratum_counts"],
        ),
        flush=True,
    )
    bundles = _load_bundles(args.bundles, args.seeds)
    print("[s5] loaded %d frozen bundles: %s" % (len(bundles), sorted(bundles)), flush=True)
    ledger = ledger_mod.CMTE2Ledger(
        LEDGER_DIR, stage_caps=contract.STAGE_BUDGETS, total_cap=contract.TOTAL_BUDGET
    )
    evaluator = evaluator_mod.FixedAlphaEvaluator(
        REPO_ROOT, DESIGN_CONFIG, lattice=(int(args.lattice[0]), int(args.lattice[1]))
    )
    start = time.time()
    summary = s5.run_s5(
        split,
        ledger,
        args.output,
        evaluator,
        bundles,
        seeds=tuple(int(seed) for seed in args.seeds),
        budget=int(args.budget),
        task_ids=tuple(str(task_id) for task_id in args.tasks),
        optimisation_seed=int(args.optimisation_seed),
        require_full_cap=not args.allow_partial,
        resume=not args.no_resume,
        progress=s5.make_progress(),
    )
    summary["elapsed_seconds"] = time.time() - start
    summary["lattice"] = [int(args.lattice[0]), int(args.lattice[1])]
    summary["evaluator_provenance"] = evaluator.provenance()
    summary["ledger"] = ledger.summary()
    summary["ledger_consistency"] = ledger.assert_consistent()
    summary["budget_report"] = contract.validate_budget_report()
    path = os.path.join(args.output, "s5_summary.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(summary, handle, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
    print(
        "[s5] charged %d, %d cells, %.1f s -> %s"
        % (summary["charged"], summary["n_cells"], summary["elapsed_seconds"], path),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
