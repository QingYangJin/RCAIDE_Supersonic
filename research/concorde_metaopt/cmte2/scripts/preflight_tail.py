"""Zero-cost preflight: import the tail stages and exercise their pure helpers.

This never touches an evaluator, so it costs no aerodynamic evaluations; it only
proves that the frozen artefacts the tail stages read are shaped as expected.
"""

from __future__ import annotations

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

from research.concorde_metaopt.cmte2 import contract, s7, s8  # noqa: E402

RESULTS = os.path.join(REPO_ROOT, "results", "cmte2")


def main() -> int:
    ok = True
    print("[preflight] S7 budget %d / S8 budget %d" % (s7.requested_budget(), s8.requested_budget()))
    if s7.requested_budget() != int(contract.STAGE_BUDGETS["S7"]):
        print("  FAIL S7 budget disagrees with the contract")
        ok = False
    if s8.requested_budget() != int(contract.STAGE_BUDGETS["S8"]):
        print("  FAIL S8 budget disagrees with the contract")
        ok = False
    s6_dir = os.path.join(RESULTS, "s6", "trajectories")
    n_s6 = len([name for name in os.listdir(s6_dir) if name.endswith(".json")])
    print("[preflight] S6 trajectories %d" % (n_s6,))
    if n_s6 != 216:
        print("  FAIL S6 is not complete")
        ok = False
    try:
        paths = s7.control_paths(RESULTS + os.sep + "s6", task_ids=s7.TASK_IDS, seeds=s7.REPEAT_SEEDS)
    except s7.S7Error as error:
        print("[preflight] S7 control paths unavailable: %s" % (error,))
        ok = False
    else:
        missing = [key for key, path in paths.items() if not os.path.exists(path)]
        print("[preflight] S7 control paths %d, missing %d" % (len(paths), len(missing)))
        if missing:
            print("  FAIL e.g. %s" % (missing[:3],))
            ok = False
    from research.concorde_metaopt.cmte2 import split as split_mod

    best = s8.arm_best_designs(os.path.join(RESULTS, "s4"), s8.frozen_tasks(split_mod.build_split()))
    print("[preflight] S8 arm-best tasks %d, arms %s" % (len(best), sorted(next(iter(best.values())).keys()) if best else []))
    if len(best) != 24:
        print("  FAIL S8 did not find a best design for every frozen task")
        ok = False
    print("[preflight] %s" % ("OK" if ok else "FAILED",))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
