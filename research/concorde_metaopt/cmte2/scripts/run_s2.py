"""Run CMTE2 stage S2 (24 new test tasks x 128 sealed queries = 3,072)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))


def _normalise_temp() -> None:
    """Point TEMP/TMP at a native Windows directory inside the worktree."""
    tmp = os.path.join(REPO_ROOT, "_pytmp")
    os.makedirs(tmp, exist_ok=True)
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = tmp


def _write_json(path: str, payload) -> str:
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    text = json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="CMTE2 S2 sealed query stage")
    parser.add_argument("--output", default=None)
    parser.add_argument("--lattice", default="20x10")
    parser.add_argument("--count", type=int, default=None)
    args = parser.parse_args(argv)

    _normalise_temp()
    if REPO_ROOT not in sys.path:
        sys.path.insert(0, REPO_ROOT)

    from research.concorde_metaopt.cmte1 import evaluator as evaluator_mod
    from research.concorde_metaopt.cmte2 import contract, ledger as ledger_mod, s2 as s2_mod, split as split_mod

    results_root = os.path.join(REPO_ROOT, "results", "cmte2")
    ledger_root = os.path.join(results_root, "ledger")
    os.makedirs(ledger_root, exist_ok=True)
    book = ledger_mod.CMTE2Ledger(ledger_root)
    print("[s2] ledger charged before: " + json.dumps(book.per_stage_charged, sort_keys=True), flush=True)

    split = split_mod.build_split()
    report = split_mod.validate_split(split)
    print(
        "[s2] split %s: %d test tasks, fingerprint %s"
        % (report["split_version"], report["n_test"], split_mod.split_fingerprint(split)),
        flush=True,
    )

    lattice = tuple(int(part) for part in str(args.lattice).lower().split("x"))
    config_path = os.path.join(
        REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml"
    )
    evaluator = evaluator_mod.FixedAlphaEvaluator(REPO_ROOT, config_path, lattice=lattice)

    started = time.time()
    summary = s2_mod.run_s2(
        split,
        book,
        os.path.join(results_root, "s2"),
        evaluator,
        count=(args.count if args.count is not None else s2_mod.QUERIES_PER_TASK),
        progress=s2_mod.make_progress(),
    )
    summary["elapsed_seconds"] = time.time() - started
    summary["lattice"] = list(lattice)
    summary["evaluator_provenance"] = evaluator.provenance()
    summary["ledger"] = book.summary()

    output = args.output or os.path.join(results_root, "s2", "s2_summary.json")
    digest = _write_json(output, summary)
    print(
        "[s2] charged %d/%d, rows %d valid %d, sha256 %s"
        % (summary["charged"], contract.STAGE_BUDGETS["S2"], summary["rows_total"], summary["n_valid"], digest),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
