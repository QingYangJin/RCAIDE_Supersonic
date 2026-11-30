"""Confirm S6 finished cleanly before the tail stages are allowed to start."""

from __future__ import annotations

import json
import sys


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    path = argv[0]
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    charged = int(payload.get("charged", -1))
    problems = list((payload.get("ledger_consistency") or {}).get("problems") or [])
    n_rollouts = int(payload.get("n_rollouts", -1))
    print("[check_s6] charged %d / %d, %d rollouts, %d ledger problems"
          % (charged, 20736, n_rollouts, len(problems)), flush=True)
    for problem in problems:
        print("  problem: %s" % (problem,), flush=True)
    if charged != 20736 or problems or n_rollouts != 216:
        print("[check_s6] S6 did not close cleanly", flush=True)
        return 9
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
