"""Run the frozen analysis of a single CMTE#2 stage (S6, S7 or S8).

Each stage keeps its own analyser in the stage module, so this runner only
normalises the process environment, dispatches and prints the verdict.
"""

from __future__ import annotations

import argparse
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

from research.concorde_metaopt.cmte2 import contract  # noqa: E402
from research.concorde_metaopt.cmte2 import s6 as s6_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import s7 as s7_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import s8 as s8_mod  # noqa: E402

RESULTS = os.path.join(REPO_ROOT, "results", "cmte2")


def _print_blocks(name, family) -> None:
    for label, block in sorted(((family or {}).get("blocks") or {}).items()):
        print(
            "  %s %s: %+0.6e (p_holm %s)"
            % (name, label, block.get("mean_difference"), block.get("p_value_holm")),
            flush=True,
        )


def _s6(args) -> int:
    payload = s6_mod.analyse_s6(os.path.join(RESULTS, "s6"), resamples=int(args.resamples))
    verdict = payload["decision"]
    print("[s6] %d trajectories, conclusion %s" % (payload["n_trajectories"], verdict["conclusion"]), flush=True)
    _print_blocks("anytime", payload["contrasts"].get("primary_anytime_area"))
    _print_blocks("best", payload["contrasts"].get("primary_best_cl"))
    _print_blocks("factor", payload["contrasts"].get("factor_anytime_area"))
    for reason in verdict.get("reasons") or []:
        print("  reason: %s" % (reason,), flush=True)
    for problem in payload.get("integrity_problems") or []:
        print("  problem: %s" % (problem,), flush=True)
    return 0


def _s7(args) -> int:
    payload = s7_mod.analyse_s7(
        os.path.join(RESULTS, "s7"), os.path.join(RESULTS, "s6"), resamples=int(args.resamples)
    )
    verdict = payload["decision"]
    print("[s7] %d new + %d reused control, conclusion %s" % (payload["n_trajectories"], payload["n_control_trajectories"], verdict["conclusion"]), flush=True)
    _print_blocks("anytime", payload["contrasts"].get("anytime_area"))
    _print_blocks("best", payload["contrasts"].get("best_cl"))
    for reason in verdict.get("reasons") or []:
        print("  reason: %s" % (reason,), flush=True)
    for problem in payload.get("integrity_problems") or []:
        print("  problem: %s" % (problem,), flush=True)
    return 0


def _s8(args) -> int:
    payload = s8_mod.analyse_s8(os.path.join(RESULTS, "s8"))
    print(
        "[s8] checks %s, all_passed %s"
        % (sorted(payload["checks"].items()), payload["all_checks_passed"]),
        flush=True,
    )
    for problem in payload.get("problems") or []:
        print("  problem: %s" % (problem,), flush=True)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Analyse one CMTE#2 stage")
    parser.add_argument("stage", choices=("s6", "s7", "s8"))
    parser.add_argument("--resamples", type=int, default=contract.BOOTSTRAP_RESAMPLES)
    args = parser.parse_args(argv)
    return {"s6": _s6, "s7": _s7, "s8": _s8}[args.stage](args)


if __name__ == "__main__":
    raise SystemExit(main())
