"""Run the CMTE#2 S7 A x B cross on the twelve sealed test tasks.

S7 pays only for the two new A1 cells; the matched A0 cells are read back from the
S6 run directory and never re-bought.  The A1 warm start is the CMTE-guided route-A
initial set, so "A" is a real initialisation change and not a relabelled Sobol draw.
"""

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
from research.concorde_metaopt.cmte1 import m1 as m1_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import contract, models, s3b, s7, split as split_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import ledger as ledger_mod  # noqa: E402

RESULTS = os.path.join(REPO_ROOT, "results", "cmte2")
LEDGER_DIR = os.path.join(RESULTS, "ledger")
P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")
DESIGN_CONFIG = os.path.join(
    REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml"
)


def _load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _save_json(path: str, payload) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        handle.write("\n")


def _load_bundles(root: str, seeds) -> dict:
    return {int(seed): models.load_bundle(models.bundle_directory(root, int(seed))) for seed in seeds}


def _load_trained(path: str) -> dict:
    """Reuse the frozen policy bodies S6 trained; S7 never retrains them."""
    if not os.path.exists(path):
        raise SystemExit(
            "S7 reuses the route-B policy bodies trained for S6, but %s is missing. "
            "Run run_s6.py first (it trains them once and caches them there)." % (path,)
        )
    payload = _load_json(path)
    for key in ("META_OBJECTIVE", "SUPERVISED_IMITATION"):
        if key not in payload:
            raise SystemExit("trained policy cache %s has no %s body" % (path, key))
    return payload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the CMTE#2 S7 A x B cross")
    parser.add_argument("--seeds", nargs="*", type=int, default=list(s7.REPEAT_SEEDS))
    parser.add_argument("--budget", type=int, default=s7.BUDGET)
    parser.add_argument("--output", default=os.path.join(RESULTS, "s7"))
    parser.add_argument("--bundles", default=os.path.join(RESULTS, "models"))
    parser.add_argument("--p1", default=P1_ROOT)
    parser.add_argument("--s6", dest="s6_root", default=os.path.join(RESULTS, "s6"))
    parser.add_argument(
        "--trained",
        default=os.path.join(RESULTS, "s6", "trained_policies.json"),
    )
    parser.add_argument("--lattice", nargs=2, type=int, default=(20, 10))
    parser.add_argument("--groups", nargs="*", default=list(s7.NEW_GROUPS))
    parser.add_argument("--tasks", nargs="*", default=list(s7.TASK_IDS))
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args(argv)

    split = split_mod.build_split()
    report = split_mod.validate_split(split)
    print(
        "[s7] split %s, %d test tasks, stratum counts %s"
        % (
            split_mod.split_fingerprint(split)[:16],
            report["n_test"],
            report["stratum_counts"],
        ),
        flush=True,
    )
    bundles = _load_bundles(args.bundles, args.seeds)
    print("[s7] loaded %d frozen bundles: %s" % (len(bundles), sorted(bundles)), flush=True)
    trained = _load_trained(args.trained)
    print(
        "[s7] reused frozen policy bodies from %s: %s"
        % (
            args.trained,
            {key: trained[key].get("fingerprint") for key in ("META_OBJECTIVE", "SUPERVISED_IMITATION")},
        ),
        flush=True,
    )
    corpus = m1_mod.load_corpus(split, args.p1, splits=("source",))
    source_ids = [task.task_id for task in split["source"]]
    banks = s3b.build_source_banks(corpus, source_ids)
    source_scale = s3b.source_scale_reference(banks)
    print(
        "[s7] %d source banks, frozen reward scale %.6f" % (len(banks), source_scale),
        flush=True,
    )
    ledger = ledger_mod.CMTE2Ledger(
        LEDGER_DIR, stage_caps=contract.STAGE_BUDGETS, total_cap=contract.TOTAL_BUDGET
    )
    evaluator = evaluator_mod.FixedAlphaEvaluator(
        REPO_ROOT, DESIGN_CONFIG, lattice=(int(args.lattice[0]), int(args.lattice[1]))
    )
    start = time.time()
    summary = s7.run_s7(
        split,
        ledger,
        args.output,
        evaluator,
        bundles,
        trained,
        s6_root_dir=args.s6_root,
        seeds=tuple(int(seed) for seed in args.seeds),
        groups=tuple(args.groups),
        task_ids=tuple(str(task_id) for task_id in args.tasks),
        budget=int(args.budget),
        source_scale=float(source_scale),
        require_full_cap=not args.allow_partial,
        progress=s7.make_progress(),
        resume=not args.no_resume,
    )
    summary["elapsed_seconds"] = time.time() - start
    summary["lattice"] = [int(args.lattice[0]), int(args.lattice[1])]
    summary["evaluator_provenance"] = evaluator.provenance()
    summary["ledger"] = ledger.summary()
    summary["ledger_consistency"] = ledger.assert_consistent()
    summary["budget_report"] = contract.validate_budget_report()
    summary["trained_policies_path"] = args.trained
    summary["s6_root_dir"] = args.s6_root
    path = os.path.join(args.output, "s7_summary.json")
    _save_json(path, summary)
    print(
        "[s7] charged %d, %d rollouts, %.1f s -> %s"
        % (summary["charged"], summary["n_rollouts"], summary["elapsed_seconds"], path),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())