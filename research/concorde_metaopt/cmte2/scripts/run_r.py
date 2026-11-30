"""Close the CMTE#2 R reserve: record what was registered, spent and left.

Issue #18 allows R to be drawn only against a registration made before the
evaluations happen. This campaign reached its conclusions without needing any
R work, so the honest artefact is a zero-withdrawal book whose six allowances
are all reported as unused. The script refuses to fabricate a summary for a
reserve that was in fact drawn on: if the ledger has charged anything to R,
the run stops and points at the withdrawal book.
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def _normalise_temp() -> None:
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
    scratch = os.path.join(repo_root, "_pytmp")
    os.makedirs(scratch, exist_ok=True)
    os.environ["TEMP"] = os.environ["TMP"] = os.environ["TMPDIR"] = scratch


_normalise_temp()

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte2 import contract, r_stage  # noqa: E402
from research.concorde_metaopt.cmte2 import ledger as ledger_mod  # noqa: E402

RESULTS = os.path.join(REPO_ROOT, "results", "cmte2")
LEDGER_DIR = os.path.join(RESULTS, "ledger")


def _save_json(path: str, payload) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    body = json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return body


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=os.path.join(RESULTS, "r"))
    parser.add_argument("--ledger", default=LEDGER_DIR)
    args = parser.parse_args(argv)

    r_stage.assert_r_budget()
    ledger = ledger_mod.CMTE2Ledger(args.ledger)
    summary = ledger.summary()
    problems = ledger.assert_consistent()["problems"]

    book = r_stage.WithdrawalBook(os.path.join(args.output, "book"))
    charged = int((summary.get("stage_used") or {}).get("R", 0))
    registered = int(sum(book.used.values()))

    if charged != registered:
        raise SystemExit(
            "the ledger charged %d R evaluations but only %d were registered; "
            "settle the withdrawal book before closing the stage" % (charged, registered)
        )

    if registered == 0:
        payload = r_stage.empty_r_summary(book, ledger_summary=summary)
    else:
        rows = []
        rows_dir = os.path.join(args.output, "book", "rows")
        if os.path.isdir(rows_dir):
            for name in sorted(os.listdir(rows_dir)):
                if not name.endswith(".json"):
                    continue
                with open(os.path.join(rows_dir, name), "r", encoding="utf-8") as handle:
                    rows.append(json.load(handle))
        payload = r_stage.summarise_r(book, rows, charged=charged, ledger_summary=summary)

    payload["ledger_problems"] = problems
    payload["campaign_budget"] = contract.validate_budget_report()
    payload["ledger_stage_used"] = dict(summary.get("stage_used") or {})
    payload["ledger_total_used"] = int(summary.get("total_used", 0));
    body = _save_json(os.path.join(args.output, "r_summary.json"), payload)
    import hashlib
    print(json.dumps({
        "r_summary": os.path.join(args.output, "r_summary.json"),
        "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "charged": charged,
        "remaining_total": payload["unused_total"],
        "n_withdrawals": payload["withdrawals"]["n_withdrawals"],
        "ledger_total_used": payload["ledger_total_used"],
        "problems": problems,
    }, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())