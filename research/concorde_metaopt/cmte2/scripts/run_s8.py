"""Run the CMTE#2 S8 verification stage (issue #18 pre-registration section 6.1).

S8 is entirely post-hoc: it re-solves designs that were already chosen by S4 and
already paid for by S2, on two extra lattices, repeats them for determinism, and
exports the final candidate geometries.  Nothing in this stage searches, so it can
never change the S4/S6 verdict - it can only confirm or contradict the machinery.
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
from research.concorde_metaopt.cmte2 import contract, s8, split as split_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import ledger as ledger_mod  # noqa: E402

RESULTS = os.path.join(REPO_ROOT, "results", "cmte2")
LEDGER_DIR = os.path.join(RESULTS, "ledger")
DESIGN_CONFIG = os.path.join(
    REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml"
)


def _save_json(path: str, payload) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        handle.write("\n")


def _build_evaluators(lattices):
    """One evaluator per lattice; the cache is keyed by lattice so these never collide."""
    evaluators = {}
    for lattice in lattices:
        key = (int(lattice[0]), int(lattice[1]))
        if key in evaluators:
            continue
        evaluators[key] = evaluator_mod.FixedAlphaEvaluator(
            REPO_ROOT, DESIGN_CONFIG, lattice=key
        )
    return evaluators


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the CMTE#2 S8 verification stage")
    parser.add_argument("--output", default=os.path.join(RESULTS, "s8"))
    parser.add_argument("--s4", dest="s4_root", default=os.path.join(RESULTS, "s4"))
    parser.add_argument("--s2", dest="s2_root", default=os.path.join(RESULTS, "s2"))
    parser.add_argument("--tasks", nargs="*", default=None)
    parser.add_argument("--lattices", nargs="*", type=int, default=None,
                        help="flat list of lattice sizes, e.g. 16 8 20 10 24 12 28 14")
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args(argv)

    if args.lattices:
        if len(args.lattices) % 2:
            raise SystemExit("--lattices needs an even number of integers")
        lattices = [tuple(args.lattices[index:index + 2]) for index in range(0, len(args.lattices), 2)]
    else:
        lattices = list(s8.LATTICE_CROSS)
    flat = {tuple(int(value) for value in lattice) for lattice in lattices}
    missing = sorted(set(s8.LATTICE_CROSS) - flat)
    if missing:
        raise SystemExit("S8 needs all four frozen lattices, missing %s" % (missing,))

    split = split_mod.build_split()
    report = split_mod.validate_split(split)
    print(
        "[s8] split %s, %d test tasks, strata %s"
        % (split_mod.split_fingerprint(split)[:16], report["n_test"], report["stratum_counts"]),
        flush=True,
    )
    evaluators = _build_evaluators(lattices)
    print("[s8] evaluators on lattices %s" % (sorted(evaluators),), flush=True)
    ledger = ledger_mod.CMTE2Ledger(
        LEDGER_DIR, stage_caps=contract.STAGE_BUDGETS, total_cap=contract.TOTAL_BUDGET
    )
    start = time.time()
    summary = s8.run_s8(
        split,
        ledger,
        args.output,
        evaluators,
        s4_root_dir=args.s4_root,
        s2_root_dir=args.s2_root,
        task_ids=args.tasks,
        require_full_cap=not args.allow_partial,
        progress=s8.make_progress(),
        resume=not args.no_resume,
    )
    summary["elapsed_seconds"] = time.time() - start
    summary["evaluator_provenance"] = {
        "%dx%d" % key: value.provenance() for key, value in evaluators.items()
    }
    summary["ledger"] = ledger.summary()
    summary["ledger_consistency"] = ledger.assert_consistent()
    summary["budget_report"] = contract.validate_budget_report()
    path = os.path.join(args.output, "s8_summary.json")
    _save_json(path, summary)
    print(
        "[s8] charged %d of %d, %d geometry exports, %.1f s -> %s"
        % (
            summary["charged"],
            summary["requested"],
            summary["geometry"]["n_entries"],
            summary["elapsed_seconds"],
            path,
        ),
        flush=True,
    )
    problems = summary.get("integrity_problems") or ()
    if problems:
        print("[s8] INTEGRITY PROBLEMS: %s" % (list(problems),), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
