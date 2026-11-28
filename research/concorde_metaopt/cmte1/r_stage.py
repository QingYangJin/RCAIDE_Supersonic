"""R stage: pre-registered repairs, failed-attempt replacement and mechanism work.

Contract (issue #17, section 7 and 8.1):

* R is a 3,744 evaluation reserve, split into pre-registered purposes that
  must be declared before anything is spent;
* every withdrawal records purpose, count, reason, the stage it repairs and a
  review note - no silent top-ups, no spending R to chase significance;
* unused allowance stays unused and is reported as such.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import contract

SCHEMA = "cmte1.r_stage.v1"
R_STAGE_VERSION = "1.0.0"
STAGE = "R"

# Pre-registered split of the 3,744 evaluation reserve. The keys are fixed
# before any R spend; a purpose without a remaining allowance cannot buy.
R_PURPOSES: Dict[str, int] = {
    "FAILED_ATTEMPT_REPLACEMENT": 1024,
    "MECHANISM_DEVELOPMENT": 1280,
    "NUMERIC_REPAIR_REVERIFICATION": 640,
    "P1_GAP_FILL": 800,
}

WITHDRAWAL_SCHEMA = "cmte1.r_withdrawal.v1"
ROW_SCHEMA = "cmte1.r_row.v1"
SUMMARY_SCHEMA = "cmte1.r_summary.v1"


class RStageError(RuntimeError):
    """Raised when an R withdrawal is unauthorised or over its allowance."""


def assert_r_budget() -> int:
    """Double-check the pre-registered split against the frozen stage cap."""
    cap = int(contract.STAGE_BUDGETS[STAGE])
    total = int(sum(int(value) for value in R_PURPOSES.values()))
    if total != cap:
        raise RStageError(
            "R allowances sum to %d but the frozen cap is %d" % (total, cap)
        )
    for purpose, allowance in R_PURPOSES.items():
        if int(allowance) <= 0:
            raise RStageError("purpose %r needs a positive allowance" % (purpose,))
    return total


def _digest(payload: Mapping[str, Any]) -> str:
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class WithdrawalBook:
    """Append-only, hash-chained record of what R spent and why."""

    def __init__(self, root_dir: str, *, purposes: Optional[Mapping[str, int]] = None):
        self.root_dir = os.path.abspath(root_dir)
        os.makedirs(self.root_dir, exist_ok=True)
        self.book_path = os.path.join(self.root_dir, "r_withdrawals.jsonl")
        self.purposes: Dict[str, int] = {
            str(key): int(value) for key, value in dict(purposes or R_PURPOSES).items()
        }
        self.used: Dict[str, int] = {key: 0 for key in self.purposes}
        self.rows = 0
        self.last_hash = "0" * 64
        self.records: List[Dict[str, Any]] = []
        self._replay()

    def _replay(self) -> None:
        if not os.path.exists(self.book_path):
            return
        with open(self.book_path, "r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                record = json.loads(text)
                if record.get("_prev") != self.last_hash:
                    raise RStageError(
                        "withdrawal chain is broken at row %d" % (self.rows,)
                    )
                body = {key: value for key, value in record.items() if not key.startswith("_")}
                if _digest(body) != record.get("_hash"):
                    raise RStageError(
                        "withdrawal row %d does not match its hash" % (self.rows,)
                    )
                purpose = str(record["purpose"])
                if purpose not in self.used:
                    raise RStageError("unknown purpose %r in the withdrawal book" % (purpose,))
                self.used[purpose] += int(record["count"])
                self.rows += 1
                self.last_hash = str(record["_hash"])
                self.records.append(record)

    def remaining(self, purpose: Optional[str] = None) -> Any:
        if purpose is not None:
            if purpose not in self.purposes:
                raise RStageError("unknown R purpose %r" % (purpose,))
            return int(self.purposes[purpose]) - int(self.used[purpose])
        return int(sum(self.purposes.values())) - int(sum(self.used.values()))

    def withdraw(
        self,
        purpose: str,
        count: int,
        *,
        reason: str,
        review: str,
        repairs_stage: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        """Authorise a batch of R evaluations; nothing is spent by this call."""
        if purpose not in self.purposes:
            raise RStageError("unknown R purpose %r" % (purpose,))
        count = int(count)
        if count <= 0:
            raise RStageError("a withdrawal needs a positive count, got %d" % (count,))
        if not str(reason).strip():
            raise RStageError("a withdrawal needs a non-empty reason")
        if not str(review).strip():
            raise RStageError("a withdrawal needs a non-empty review note")
        if count > self.remaining(purpose):
            raise RStageError(
                "purpose %r has %d evaluations left, asked for %d"
                % (purpose, self.remaining(purpose), count)
            )
        if count > self.remaining():
            raise RStageError(
                "the R reserve has %d evaluations left, asked for %d"
                % (self.remaining(), count)
            )
        record: Dict[str, Any] = {
            "schema": WITHDRAWAL_SCHEMA,
            "purpose": purpose,
            "count": count,
            "reason": str(reason),
            "review": str(review),
            "repairs_stage": str(repairs_stage),
            "note": str(note),
            "index": self.rows,
        }
        digest = _digest(record)
        record["_ts"] = time.time()
        record["_prev"] = self.last_hash
        record["_hash"] = digest
        with open(self.book_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self.used[purpose] += count
        self.rows += 1
        self.last_hash = digest
        self.records.append(record)
        return record

    def summary(self) -> Dict[str, Any]:
        return {
            "schema": WITHDRAWAL_SCHEMA,
            "n_withdrawals": int(self.rows),
            "allowance": {key: int(value) for key, value in self.purposes.items()},
            "used": {key: int(value) for key, value in self.used.items()},
            "remaining": {key: self.remaining(key) for key in self.purposes},
            "allowance_total": int(sum(self.purposes.values())),
            "used_total": int(sum(self.used.values())),
            "remaining_total": self.remaining(),
        }


def _write_json(path: str, payload: Mapping[str, Any]) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    body = json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def run_repair_batch(
    book: WithdrawalBook,
    evaluate_fn: Callable[[Mapping[str, float], float, float], Mapping[str, Any]],
    *,
    purpose: str,
    requests: Sequence[Mapping[str, Any]],
    reason: str,
    review: str,
    repairs_stage: str = "",
    root_dir: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Authorise, then run, one pre-registered repair batch."""
    requests = list(requests)
    if not requests:
        raise RStageError("an R batch needs at least one request")
    book.withdraw(
        purpose,
        len(requests),
        reason=reason,
        review=review,
        repairs_stage=repairs_stage,
    )
    rows: List[Dict[str, Any]] = []
    for index, request in enumerate(requests):
        design = dict(request["design"])
        alpha_deg = float(request["alpha_deg"])
        twist_deg = float(request["fixed_spanwise_twist_deg"])
        record = dict(evaluate_fn(design, alpha_deg, twist_deg))
        row = {
            "schema": ROW_SCHEMA,
            "purpose": purpose,
            "tag": str(request.get("tag") or ""),
            "task_id": str(request.get("task_id") or "unset"),
            "design": design,
            "alpha_deg": alpha_deg,
            "fixed_spanwise_twist_deg": twist_deg,
            "status": record.get("status"),
            "cl": record.get("cl"),
            "record": record,
        }
        rows.append(row)
    if root_dir is not None:
        for index, row in enumerate(rows):
            path = os.path.join(root_dir, "rows", "%s_%03d.json" % (purpose.lower(), index))
            row["path"] = path
            _write_json(path, row)
    return rows


def summarise_r(
    book: WithdrawalBook,
    rows: Sequence[Mapping[str, Any]],
    *,
    charged: Optional[int] = None,
    ledger_summary: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Report what R bought, what it did not, and what is honestly left."""
    valid = [row for row in rows if str(row.get("status")) == "VALID"]
    failed = [row for row in rows if str(row.get("status")) != "VALID"]
    clauses = []
    best = None
    for row in valid:
        value = row.get("cl")
        if value is None:
            continue
        if best is None or float(value) > float(best):
            best = float(value)
            clauses = [row]
        elif float(value) == float(best):
            clauses.append(row)
    return {
        "schema": SUMMARY_SCHEMA,
        "stage": STAGE,
        "withdrawals": book.summary(),
        "n_rows": len(rows),
        "n_valid": len(valid),
        "n_failed": len(failed),
        "best_cl": best,
        "best_rows": [
            {
                "purpose": str(row.get("purpose")),
                "task_id": str(row.get("task_id")),
                "cl": float(row.get("cl")),
            }
            for row in clauses
        ],
        "charged": int(charged) if charged is not None else int(sum(book.used.values())),
        "unused_total": book.remaining(),
        "ledger": dict(ledger_summary) if ledger_summary is not None else None,
    }
