"""R stage: pre-registered repair allowance for CMTE#2 (issue #18, section 5).

The R reserve is 10,400 charged evaluations split into six frozen purposes.
Issue #18 fixes three rules that this module enforces rather than documents:

1. every withdrawal is registered (purpose, scope, count, reason, the stage or
   failure it repairs) *before* a single design is evaluated;
2. R is never used to re-run a primary endpoint in order to move a conclusion,
   so a withdrawal must declare that it is not for significance and the
   reason string is scanned for the forbidden intent;
3. the six allowances are not fungible: each purpose stops at its own cap and
   whatever is left is reported as left, never re-allocated.

Nothing in this module spends budget by itself. A withdrawal only authorises;
the ledger still charges each evaluation as it happens, and
`assert_r_matches_ledger` is the check that keeps the two books equal.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import contract

SCHEMA = "cmte2.r_stage.v1"
R_STAGE_VERSION = "1.0.0"
STAGE = "R"
WITHDRAWAL_SCHEMA = "cmte2.r_withdrawal.v1"
ROW_SCHEMA = "cmte2.r_row.v1"
SUMMARY_SCHEMA = "cmte2.r_summary.v1"

# Frozen split of the R reserve. The values come from the contract, so the
# module cannot drift away from the published budget JSON.
R_PURPOSES: Dict[str, int] = {
    name: int(contract._product(factors))
    for name, factors in contract.R_COMPONENTS.items()
}

# Phrases that would mean the withdrawal exists to chase a conclusion. The
# contract forbids that use of R outright, so a registration containing one of
# these is rejected instead of being quietly executed.
FORBIDDEN_INTENT = (
    "追求显著性",
    "chase significance",
    "for significance",
    "make the result significant",
    "flip the conclusion",
    "change the conclusion",
    "改变结论",
)


class RStageError(RuntimeError):
    """Raised when an R withdrawal is unregistered, forbidden or over budget."""


def assert_r_budget() -> int:
    """Double-check the frozen R split against the frozen stage cap."""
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


def _check_intent(reason: str, review: str) -> None:
    """Refuse a registration whose stated purpose is to move a conclusion."""
    haystack = ("%s %s" % (reason, review)).lower()
    for phrase in FORBIDDEN_INTENT:
        if phrase.lower() in haystack:
            raise RStageError(
                "R may not be spent to chase a conclusion; the registration says %r"
                % (phrase,)
            )


class WithdrawalBook:
    """Append-only, hash-chained record of what R authorised and why."""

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
        scope: str,
        repairs_stage: str = "",
        note: str = "",
        for_significance: bool = False,
    ) -> Dict[str, Any]:
        """Authorise a batch of R evaluations; nothing is spent by this call."""
        if purpose not in self.purposes:
            raise RStageError("unknown R purpose %r" % (purpose,))
        count = int(count)
        if count <= 0:
            raise RStageError("a withdrawal needs a positive count, got %d" % count)
        if not str(reason).strip():
            raise RStageError("a withdrawal needs a non-empty reason")
        if not str(review).strip():
            raise RStageError("a withdrawal needs a non-empty review note")
        if not str(scope).strip():
            raise RStageError("a withdrawal needs a non-empty scope")
        if for_significance:
            raise RStageError("R may not be spent to chase a conclusion")
        _check_intent(reason, review)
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
            "scope": str(scope),
            "repairs_stage": str(repairs_stage),
            "note": str(note),
            "for_significance": False,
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
            "last_hash": str(self.last_hash),
        }


def assert_r_matches_ledger(book: WithdrawalBook, ledger_summary: Mapping[str, Any]) -> int:
    """The two books must agree: nothing is charged to R that was not registered."""
    stage_used = dict(ledger_summary.get("stage_used") or {})
    charged = int(stage_used.get(STAGE, 0))
    authorised = int(sum(book.used.values()))
    if charged != authorised:
        raise RStageError(
            "the ledger charged %d R evaluations but only %d were registered"
            % (charged, authorised)
        )
    return charged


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
    scope: str,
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
        scope=scope,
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
    clause_rows: List[Mapping[str, Any]] = []
    best = None
    for row in valid:
        value = row.get("cl")
        if value is None:
            continue
        if best is None or float(value) > float(best):
            best = float(value)
            clause_rows = [row]
        elif float(value) == float(best):
            clause_rows.append(row)
    return {
        "schema": SUMMARY_SCHEMA,
        "stage": STAGE,
        "version": R_STAGE_VERSION,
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
            for row in clause_rows
        ],
        "charged": int(charged) if charged is not None else int(sum(book.used.values())),
        "unused_total": book.remaining(),
        "rules": {
            "registered_before_execution": True,
            "not_for_significance": True,
            "allowances_not_fungible": True,
        },
        "ledger": dict(ledger_summary) if ledger_summary is not None else None,
    }


def empty_r_summary(book: WithdrawalBook, *, ledger_summary: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """The honest record of an R reserve that was never drawn on."""
    if int(sum(book.used.values())) != 0:
        raise RStageError(
            "empty_r_summary is for an untouched reserve; %d evaluations were used"
            % int(sum(book.used.values()))
        )
    return {
        "schema": SUMMARY_SCHEMA,
        "stage": STAGE,
        "version": R_STAGE_VERSION,
        "withdrawals": book.summary(),
        "n_rows": 0,
        "n_valid": 0,
        "n_failed": 0,
        "best_cl": None,
        "best_rows": [],
        "charged": 0,
        "unused_total": book.remaining(),
        "rules": {
            "registered_before_execution": True,
            "not_for_significance": True,
            "allowances_not_fungible": True,
        },
        "ledger": dict(ledger_summary) if ledger_summary is not None else None,
        "note": "the R reserve was never drawn on; all six allowances are reported as unused",
    }


def write_summary(path: str, payload: Mapping[str, Any]) -> str:
    """Persist an R summary and return its sha256."""
    return _write_json(path, payload)

