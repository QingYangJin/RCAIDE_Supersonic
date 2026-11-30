"""Tests for the CMTE#2 pre-registered R stage bookkeeping."""

from __future__ import annotations

import json
import os
import shutil

import pytest

from research.concorde_metaopt.cmte2 import contract
from research.concorde_metaopt.cmte2 import r_stage

_TMP_ROOT = os.environ.get("CMTE2_TEST_TMP") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "_pytmp",
    "cmte2_tests",
)
_COUNTER = [0]


def _fresh_dir(tag):
    _COUNTER[0] += 1
    path = os.path.join(_TMP_ROOT, "r_%s_%03d" % (tag, _COUNTER[0]))
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def _registration(**overrides):
    payload = {
        "reason": "replace a solver failure that was already charged",
        "review": "A5 saw the failure in the ledger; the replacement repeats the same design",
        "scope": "tst2_01 to tst2_04, one design each",
        "repairs_stage": "S2",
    }
    payload.update(overrides)
    return payload


def test_r_allowances_match_the_frozen_cap():
    total = r_stage.assert_r_budget()
    assert total == contract.STAGE_BUDGETS["R"] == 10400
    assert sum(r_stage.R_PURPOSES.values()) == 10400
    assert r_stage.R_PURPOSES == {
        "FAILED_ATTEMPT_REPLACEMENT": 2048,
        "MECHANISM_DEVELOPMENT": 3072,
        "NUMERIC_REPAIR_REVERIFICATION": 1536,
        "S2_QUERY_GAP_FILL": 1024,
        "S4_PAIRING_GAP": 1536,
        "FINAL_REPLICATION": 1184,
    }


def test_unknown_purpose_is_refused():
    book = r_stage.WithdrawalBook(_fresh_dir("unknown"))
    with pytest.raises(r_stage.RStageError):
        book.withdraw("FREE_LUNCH", 1, **_registration())


def test_withdrawal_needs_reason_review_and_scope():
    book = r_stage.WithdrawalBook(_fresh_dir("fields"))
    with pytest.raises(r_stage.RStageError):
        book.withdraw("MECHANISM_DEVELOPMENT", 1, **_registration(reason="  "))
    with pytest.raises(r_stage.RStageError):
        book.withdraw("MECHANISM_DEVELOPMENT", 1, **_registration(review=""))
    with pytest.raises(r_stage.RStageError):
        book.withdraw("MECHANISM_DEVELOPMENT", 1, **_registration(scope=""))
    with pytest.raises(r_stage.RStageError):
        book.withdraw("MECHANISM_DEVELOPMENT", 0, **_registration())
    assert book.rows == 0


def test_significance_shopping_is_refused():
    book = r_stage.WithdrawalBook(_fresh_dir("significance"))
    with pytest.raises(r_stage.RStageError):
        book.withdraw("FINAL_REPLICATION", 8, **_registration(), for_significance=True)
    with pytest.raises(r_stage.RStageError):
        book.withdraw(
            "FINAL_REPLICATION",
            8,
            **_registration(reason="re-run the primary endpoint to chase significance"),
        )
    with pytest.raises(r_stage.RStageError):
        book.withdraw(
            "FINAL_REPLICATION",
            8,
            **_registration(review="this one would change the conclusion"),
        )
    assert book.rows == 0
    assert book.remaining() == 10400


def test_overdraw_is_refused_per_purpose_and_in_total():
    book = r_stage.WithdrawalBook(_fresh_dir("overdraw"))
    with pytest.raises(r_stage.RStageError):
        book.withdraw("S2_QUERY_GAP_FILL", 1025, **_registration())
    book.withdraw("S2_QUERY_GAP_FILL", 1024, **_registration())
    assert book.remaining("S2_QUERY_GAP_FILL") == 0
    with pytest.raises(r_stage.RStageError):
        book.withdraw("S2_QUERY_GAP_FILL", 1, **_registration())
    assert book.remaining() == 10400 - 1024


def test_allowances_are_not_fungible():
    book = r_stage.WithdrawalBook(_fresh_dir("fungible"))
    book.withdraw("S2_QUERY_GAP_FILL", 1024, **_registration())
    with pytest.raises(r_stage.RStageError):
        book.withdraw("S2_QUERY_GAP_FILL", 1, **_registration())
    assert book.remaining("S4_PAIRING_GAP") == 1536
    assert book.remaining() == 10400 - 1024


def test_book_replays_with_the_same_totals():
    root = _fresh_dir("replay")
    book = r_stage.WithdrawalBook(root)
    book.withdraw("MECHANISM_DEVELOPMENT", 16, **_registration())
    book.withdraw("FINAL_REPLICATION", 8, **_registration())
    replay = r_stage.WithdrawalBook(root)
    assert replay.summary()["used"] == book.summary()["used"]
    assert replay.last_hash == book.last_hash
    assert replay.rows == 2


def test_tampered_book_is_rejected():
    root = _fresh_dir("tamper")
    book = r_stage.WithdrawalBook(root)
    book.withdraw("MECHANISM_DEVELOPMENT", 16, **_registration())
    path = os.path.join(root, "r_withdrawals.jsonl")
    with open(path, "r", encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    rows[0]["count"] = 17
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(rows[0], sort_keys=True) + "\n")
    with pytest.raises(r_stage.RStageError):
        r_stage.WithdrawalBook(root)


def test_repair_batch_buys_exactly_the_requests():
    root = _fresh_dir("batch")
    book = r_stage.WithdrawalBook(root)
    seen = []

    def evaluate(design, alpha_deg, twist_deg):
        seen.append((dict(design), float(alpha_deg), float(twist_deg)))
        return {"status": "VALID", "cl": 0.1 + 0.01 * len(seen)}

    requests = [
        {
            "design": {
                "aspect_ratio": 1.8,
                "sweep_1": 67.0,
                "span_location_2": 0.48,
                "chord_ratio_2": 0.4,
            },
            "alpha_deg": 5.0,
            "fixed_spanwise_twist_deg": 0.0,
            "task_id": "tst2_01",
        },
        {
            "design": {
                "aspect_ratio": 1.9,
                "sweep_1": 68.0,
                "span_location_2": 0.5,
                "chord_ratio_2": 0.42,
            },
            "alpha_deg": 6.0,
            "fixed_spanwise_twist_deg": -0.5,
            "task_id": "tst2_02",
        },
    ]
    rows = r_stage.run_repair_batch(
        book,
        evaluate,
        purpose="FAILED_ATTEMPT_REPLACEMENT",
        requests=requests,
        root_dir=root,
        **_registration(),
    )
    assert len(rows) == 2 and len(seen) == 2
    assert book.remaining("FAILED_ATTEMPT_REPLACEMENT") == 2048 - 2
    assert rows[0]["status"] == "VALID"
    assert os.path.exists(rows[0]["path"])
    assert os.path.exists(rows[1]["path"])


def test_repair_batch_refuses_when_the_purpose_is_spent():
    book = r_stage.WithdrawalBook(_fresh_dir("spent"))
    book.withdraw("S2_QUERY_GAP_FILL", 1024, **_registration())
    called = []

    def evaluate(design, alpha_deg, twist_deg):
        called.append(1)
        return {"status": "VALID", "cl": 0.0}

    with pytest.raises(r_stage.RStageError):
        r_stage.run_repair_batch(
            book,
            evaluate,
            purpose="S2_QUERY_GAP_FILL",
            requests=[{"design": {}, "alpha_deg": 1.0, "fixed_spanwise_twist_deg": 0.0}],
            **_registration(),
        )
    assert called == []


def test_summary_reports_best_and_honest_unused():
    book = r_stage.WithdrawalBook(_fresh_dir("summary"))
    book.withdraw("MECHANISM_DEVELOPMENT", 3, **_registration())
    rows = [
        {"purpose": "MECHANISM_DEVELOPMENT", "task_id": "tst2_01", "status": "VALID", "cl": 0.2},
        {"purpose": "MECHANISM_DEVELOPMENT", "task_id": "tst2_02", "status": "VALID", "cl": 0.3},
        {"purpose": "MECHANISM_DEVELOPMENT", "task_id": "tst2_03", "status": "FAILED", "cl": None},
    ]
    summary = r_stage.summarise_r(book, rows)
    assert summary["n_rows"] == 3
    assert summary["n_valid"] == 2 and summary["n_failed"] == 1
    assert summary["best_cl"] == 0.3
    assert summary["best_rows"] == [{"purpose": "MECHANISM_DEVELOPMENT", "task_id": "tst2_02", "cl": 0.3}]
    assert summary["unused_total"] == 10400 - 3
    assert summary["rules"]["not_for_significance"] is True


def test_empty_summary_keeps_every_allowance_unused():
    book = r_stage.WithdrawalBook(_fresh_dir("empty"))
    summary = r_stage.empty_r_summary(book)
    assert summary["charged"] == 0
    assert summary["unused_total"] == 10400
    assert summary["n_rows"] == 0
    assert summary["withdrawals"]["used_total"] == 0
    book.withdraw("FINAL_REPLICATION", 1, **_registration())
    with pytest.raises(r_stage.RStageError):
        r_stage.empty_r_summary(book)


def test_ledger_and_book_must_agree():
    book = r_stage.WithdrawalBook(_fresh_dir("agree"))
    book.withdraw("MECHANISM_DEVELOPMENT", 16, **_registration())
    assert r_stage.assert_r_matches_ledger(book, {"stage_used": {"R": 16}}) == 16
    with pytest.raises(r_stage.RStageError):
        r_stage.assert_r_matches_ledger(book, {"stage_used": {"R": 8}})
    with pytest.raises(r_stage.RStageError):
        r_stage.assert_r_matches_ledger(book, {})

