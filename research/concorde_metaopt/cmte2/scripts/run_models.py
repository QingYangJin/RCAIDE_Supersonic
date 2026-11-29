"""Build the frozen route-A model bundles for every independent model seed.

Zero aerodynamic evaluations: the pooled experts and the gate prior are
trained on the reused CMTE#1 P1 source/val corpus.  Every later stage loads
these bundles instead of retraining, which is what keeps the arms
comparable across S3A, S4 and S5.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys


def _normalise_temp() -> None:
    """Point TEMP/TMP at a native Windows path inside the worktree.

    MSYS style TEMP values make the OpenVSP C extension abort, so the value
    is rewritten before anything imports RCAIDE.
    """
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

from research.concorde_metaopt.cmte2 import contract, models, split as split_mod  # noqa: E402

P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")
RESULTS = os.path.join(REPO_ROOT, "results", "cmte2")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Freeze CMTE#2 route-A model bundles")
    parser.add_argument("--p1-root", default=P1_ROOT)
    parser.add_argument("--output", default=os.path.join(RESULTS, "models"))
    parser.add_argument("--seeds", nargs="*", type=int, default=list(contract.MODEL_SEEDS))
    parser.add_argument("--lambda-base", type=float, default=1.0)
    parser.add_argument("--support-k", type=int, default=int(contract.SUPPORT_K_MAIN))
    parser.add_argument("--query-size", type=int, default=32)
    args = parser.parse_args(argv)
    split = split_mod.build_split()
    report = split_mod.validate_split(split)
    print(
        "[models] split %s over %d source / %d val / %d test tasks"
        % (split_mod.split_fingerprint(split)[:16], report["n_source"], report["n_val"], report["n_test"]),
        flush=True,
    )

    def _progress(message):
        print("[models] %s" % message, flush=True)

    payload = models.build_all(
        args.p1_root,
        args.output,
        seeds=tuple(int(seed) for seed in args.seeds),
        split=split,
        lambda_base=float(args.lambda_base),
        support_k=int(args.support_k),
        query_size=int(args.query_size),
        progress=_progress,
    )
    path = os.path.join(args.output, "models_index.json")
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    print(
        "[models] wrote %d bundles, aerodynamic_evaluations=%d -> %s"
        % (payload["n_seeds"], payload["aerodynamic_evaluations"], path),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())