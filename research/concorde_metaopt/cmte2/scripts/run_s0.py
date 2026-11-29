"""Run CMTE2 stage S0 (carrier regression + new-condition smoke)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))


def _normalise_temp() -> None:
    """Point TEMP/TMP at a native Windows directory inside the worktree.

    The OpenVSP C extension aborts with 0xC0000409 when TMP is an MSYS style
    ``/d/...`` path, so every CMTE2 entry point normalises it first.
    """
    tmp = os.path.join(REPO_ROOT, "_pytmp")
    os.makedirs(tmp, exist_ok=True)
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = tmp


def _results_root() -> str:
    return os.path.join(REPO_ROOT, "results", "cmte2")


def _write_json(path: str, payload) -> str:
    import hashlib

    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    text = json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="CMTE2 S0 carrier regression and smoke")
    parser.add_argument("--designs-per-condition", type=int, default=4)
    parser.add_argument("--output", default=None)
    parser.add_argument("--lattice", default="20x10")
    args = parser.parse_args(argv)

    _normalise_temp()
    if REPO_ROOT not in sys.path:
        sys.path.insert(0, REPO_ROOT)

    from research.concorde_metaopt.cmte1 import evaluator as evaluator_mod
    from research.concorde_metaopt.cmte2 import contract, ledger as ledger_mod, s0 as s0_mod

    results_root = _results_root()
    ledger_root = os.path.join(results_root, "ledger")
    os.makedirs(ledger_root, exist_ok=True)
    book = ledger_mod.CMTE2Ledger(ledger_root)

    lattice = tuple(int(part) for part in str(args.lattice).lower().split("x"))
    config_path = os.path.join(
        REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml"
    )
    evaluator = evaluator_mod.FixedAlphaEvaluator(REPO_ROOT, config_path, lattice=lattice)

    def progress(message: str) -> None:
        print("[s0] %s" % (message,), flush=True)

    started = time.time()
    payload = s0_mod.run_s0(
        evaluator,
        book,
        repo_root=REPO_ROOT,
        designs_per_condition=int(args.designs_per_condition),
        progress=progress,
    )
    payload["lattice"] = list(lattice)
    payload["elapsed_seconds"] = time.time() - started
    payload["ledger"] = book.summary()

    output = args.output or os.path.join(results_root, "s0", "s0_summary.json")
    digest = _write_json(output, payload)
    print("[s0] charged %d/%d attempts, checks %s" % (payload["charged"], payload["stage_cap"], payload["checks"]), flush=True)
    print("[s0] summary sha256 %s -> %s" % (digest, output), flush=True)
    return 0 if all(payload["checks"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
