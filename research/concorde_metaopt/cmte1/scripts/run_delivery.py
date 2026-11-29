"""Run the section-11 delivery exports (no new aero budget)."""

from __future__ import annotations

import argparse
import os
import re
import sys


def _normalise_temp() -> None:
    """OpenVSP aborts on MSYS-style TEMP paths, so normalise before importing RCAIDE."""
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(os.path.join(here, "..", "..", "..", ".."))
    temp = os.path.join(root, "_pytmp")
    os.makedirs(temp, exist_ok=True)
    for name in ("TEMP", "TMP"):
        value = os.environ.get(name, "")
        match = re.match(r"^/([a-zA-Z])/(.*)$", value)
        if match:
            os.environ[name] = match.group(1).upper() + ":/" + match.group(2)
        elif not value:
            os.environ[name] = temp


_normalise_temp()
HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import delivery  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", default=os.path.join(REPO_ROOT, "results", "cmte1"))
    parser.add_argument("--output", default=os.path.join(REPO_ROOT, "results", "cmte1", "delivery"))
    parser.add_argument("--steps", nargs="*", default=[])
    parser.add_argument("--max-trajectories", type=int, default=None)
    args = parser.parse_args(argv)

    def _progress(message: str) -> None:
        print(message, flush=True)

    report = delivery.run_delivery(
        args.results,
        args.output,
        steps=tuple(args.steps),
        max_trajectories=args.max_trajectories,
        progress=_progress,
    )
    print("[delivery] index: %s" % (report["index_path"],))
    print("[delivery] offline seconds: %.1f" % (report["offline_seconds_total"],))
    for name, block in report["steps"].items():
        print("[delivery] %-22s %s" % (name, block.get("figure") or block.get("path") or block.get("json") or ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
