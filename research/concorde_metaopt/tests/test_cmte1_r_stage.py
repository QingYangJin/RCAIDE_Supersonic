"""Tests for the pre-registered R stage bookkeeping."""

from __future__ import annotations

import json
import os
import shutil

import pytest

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import r_stage

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "_pytmp",
    "cmte1_tests",
)
_COUNTER = [0]


def _fresh_dir(tag):
    _COUNTER[0] += 1
    path = os.path.join(_TMP_ROOT, "r_%s_%03d" % (tag, _COUNTER[0]))
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def test_r_allowances_match_the_frozen_cap():
    total = r_stage.assert_r_budget()
    assert total == contract.STAGE_BUDGETS["R"] == 3744
    assert sum(r_stage.R_PURPOSES.values()) == 3744


def test_unknown_purpose_is_refused():
    book = r_stage.WithdrawalBook(_fresh_dir("unknown"))
    with pytest.raises(r_stage.RStageError):
        book.withdraw("FREE_LUNCH", 1, reason="x", review="y")


def test_withdrawal_needs_reason_and_review():
    book = r_stage.WithdrawalBook(_fresh_dir("reason"))
    with pytest.raises(r_stage.RStageError):
        book.withdraw("P1_GAP_FILL", 4, reason="  ", review="ok")
    with pytest.raises(r_stage.RStageError):
        book.withdraw("P1_GAP_FILL", 4, reason="ok", review="")
    with pytest.raises(r_stage.RStageError):
        book.withdraw("P1_GAP_FILL", 0, reason="ok", review="ok")


def test_overdraw_is_refused_per_purpose_and_in_total():
    book = r_stage.WithdrawalBook(_fresh_dir("overdraw"))
    allowance = r_stage.R_PURPOSES["NUMERIC_REPAIR_REVERIFICATION"]
    book.withdraw("NUMERIC_REPAIR_REVERIFICATION", allowance, reason="r", review="v")
    with pytest.raises(r_stage.RStageError):
        book.withdraw("NUMERIC_REPAIR_REVERIFICATION", 1, reason="r", review="v")
    assert book.remaining("NUMERIC_REPAIR_REVERIFICATION") == 0
    assert book.remaining() == 3744 - allowance


def test_book_replays_with_the_same_totals():
    directory = _fresh_dir("replay")
    book = r_stage.WithdrawalBook(directory)
    book.withdraw("P1_GAP_FILL", 12, reason="a", review="b", repairs_stage="P1")
    book.withdraw("MECHANISM_DEVELOPMENT", 5, reason="c", review="d")
    again = r_stage.WithdrawalBook(directory)
    assert again.used == book.used
    assert again.rows == 2
    assert again.last_hash == book.last_hash
    assert again.summary()["used_total"] == 17


def test_tampered_book_is_rejected():
    directory = _fresh_dir("tamper")
    book = r_stage.WithdrawalBook(directory)
    book.withdraw("P1_GAP_FILL", 3, reason="a", review="b")
    path = os.path.join(directory, "r_withdrawals.jsonl")
    with open(path, "r", encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    payload = json.loads(lines[0])
    payload["count"] = 300
    lines[0] = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    with pytest.raises(r_stage.RStageError):
        r_stage.WithdrawalBook(directory)


def test_repair_batch_buys_exactly_the_requests():
    directory = _fresh_dir("batch")
    book = r_stage.WithdrawalBook(directory)
    calls = []

    def evaluate(design, alpha_deg, twist_deg):
        calls.append((dict(design), alpha_deg, twist_deg))
        return {"status": "VALID", "cl": 0.2 + 0.01 * alpha_deg, "objective": -0.2 - 0.01 * alpha_deg}

    requests = [
        {"design": {"aspect_ratio": 1.8}, "alpha_deg": 4.0, "fixed_spanwise_twist_deg": 0.0, "task_id": "src_01", "tag": "replay"}
        for _ in range(6)
    ]
    rows = r_stage.run_repair_batch(
        book,
        evaluate,
        purpose="FAILED_ATTEMPT_REPLACEMENT",
        requests=requests,
        reason="six P3 cells lost their solver call",
        review="A4 verified the loss before the withdrawal",
        repairs_stage="P3",
        root_dir=directory,
    )
    assert len(calls) == 6 and len(rows) == 6
    assert book.used["FAILED_ATTEMPT_REPLACEMENT"] == 6
    assert all(row["status"] == "VALID" for row in rows)
    assert all(os.path.exists(row["path"]) for row in rows)


def test_repair_batch_refuses_when_the_purpose_is_spent():
    book = r_stage.WithdrawalBook(_fresh_dir("spent"))
    block = [{"design": {}, "alpha_deg": 5.0, "fixed_spanwise_twist_deg": 0.0} for _ in range(3)]
    small = r_stage.WithdrawalBook(
        _fresh_dir("spent2"), purposes={"FAILED_ATTEMPT_REPLACEMENT": 2}
    )
    with pytest.raises(r_stage.RStageError):
        r_stage.run_repair_batch(
            small,
            lambda design, alpha, twist: {"status": "VALID", "cl": 0.1},
            purpose="FAILED_ATTEMPT_REPLACEMENT",
            requests=block,
            reason="r",
            review="v",
        )


def test_summary_reports_best_and_honest_unused():
    book = r_stage.WithdrawalBook(_fresh_dir("summary"))
    book.withdraw("P1_GAP_FILL", 2, reason="r", review="v")
    rows = [
        {"purpose": "P1_GAP_FILL", "task_id": "src_01", "status": "VALID", "cl": 0.31},
        {"purpose": "P1_GAP_FILL", "task_id": "src_02", "status": "VALID", "cl": 0.44},
        {"purpose": "P1_GAP_FILL", "task_id": "src_03", "status": "FAILED", "cl": None},
    ]
    summary = r_stage.summarise_r(book, rows)
    assert summary["best_cl"] == pytest.approx(0.44)
    assert summary["best_rows"][0]["task_id"] == "src_02"
    assert summary["n_valid"] == 2 and summary["n_failed"] == 1
    assert summary["unused_total"] == 3742
    assert summary["charged"] == 2