"""Run the S4 reading: route-A analysis plus the frozen conclusion cascade."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys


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

from research.concorde_metaopt.cmte2 import contract, s4_analysis  # noqa: E402

RESULTS = os.path.join(REPO_ROOT, "results", "cmte2")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Analyse the CMTE#2 S4 primary matrix")
    parser.add_argument("--root", default=os.path.join(RESULTS, "s4"))
    parser.add_argument("--output", default=None)
    parser.add_argument("--resamples", type=int, default=contract.BOOTSTRAP_RESAMPLES)
    args = parser.parse_args(argv)

    payload = s4_analysis.analyse_s4(args.root, resamples=int(args.resamples))
    output = args.output or os.path.join(args.root, "s4_analysis.json")
    digest = s4_analysis.write_payload(payload, output)
    verdict = payload["decision"]
    print(
        "[s4-analysis] %d tasks / %d trajectories, conclusion %s"
        % (payload["n_tasks"], payload["n_trajectories"], verdict["conclusion"]),
        flush=True,
    )
    for record in verdict["contrasts"]:
        print(
            "  %s: anytime %+0.6e (p_holm %.4g) best %+0.6e (lower %s)"
            % (
                record["contrast"],
                record["anytime_mean"],
                record["anytime_p_holm"],
                record["best_cl_mean"],
                "None" if record["best_cl_lower"] is None else "%+0.6e" % record["best_cl_lower"],
            ),
            flush=True,
        )
    for reason in verdict["reasons"]:
        print("  reason: %s" % (reason,), flush=True)
    print("[s4-analysis] wrote %s (sha256 %s)" % (output, digest[:16]), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

