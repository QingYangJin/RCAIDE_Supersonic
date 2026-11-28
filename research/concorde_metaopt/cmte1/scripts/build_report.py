"""CLI: build the CMTE1 Chinese report layer (figures + CSV + paired stats).

Usage (from the worktree root, with the RCAIDE conda python):
    python research/concorde_metaopt/cmte1/scripts/build_report.py
    python research/concorde_metaopt/cmte1/scripts/build_report.py --control COND_JT

The report is rebuilt only from artifacts already on disk under results/cmte1;
a stage that has not produced data is listed in the report under "missing" and is
never synthesised.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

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

from research.concorde_metaopt.cmte1 import contract, report as report_mod

RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")


def main(argv):
    parser = argparse.ArgumentParser(description="build the CMTE1 report layer")
    parser.add_argument("--control", default=contract.ARM_SOBOL, help="control arm for the paired comparisons")
    parser.add_argument("--output", default=os.path.join(RESULTS, "report"), help="output directory")
    args = parser.parse_args(argv[1:])
    result = report_mod.build_report(
        results_root=RESULTS,
        output_dir=args.output,
        control=args.control,
    )
    print("[report] control " + args.control, flush=True)
    for path in result["files"]:
        print("[report] wrote " + os.path.relpath(path, REPO_ROOT) + " (" + str(os.path.getsize(path)) + " bytes)", flush=True)
    print("[report] stages " + json.dumps(result["stages"], sort_keys=True), flush=True)
    print("[report] missing " + json.dumps(result["missing"], sort_keys=True), flush=True)


if __name__ == "__main__":
    main(sys.argv)
