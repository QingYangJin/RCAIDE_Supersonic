"""Tests for the CMTE2 charged-attempt ledger."""

import json
import os
import sys

import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte2 import contract, ledger  # noqa: E402


def _scratch(name):
    root = os.path.join(REPO_ROOT, "_pytmp", "cmte2_ledger_tests", name)
    if os.path.isdir(root):
        import shutil
        shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root, exist_ok=True)
    return root


def test_the_ledger_starts_empty_and_consistent():
    book = ledger.CMTE2Ledger(_scratch("empty"), resume=False)
    summary = book.summary()
    assert summary["schema"] == "cmte2.ledger.v1"
    assert summary["total_used"] == 0
    assert set(summary["stage_used"]) == set(contract.STAGE_BUDGETS)
    state = book.assert_consistent()
    assert state["problems"] == []


def test_reserve_charges_before_the_work_and_never_refunds():
    book = ledger.CMTE2Ledger(_scratch("reserve"), resume=False)
    book.reserve("S0", n=4, note="smoke")
    assert book.per_stage_charged["S0"] == 4
    assert book.counters["evaluation_attempts_charged"] == 4
    assert book.remaining("S0") == contract.STAGE_BUDGETS["S0"] - 4
    assert book.remaining() == contract.TOTAL_BUDGET - 4


def test_reserve_refuses_to_exceed_the_stage_cap():
    book = ledger.CMTE2Ledger(_scratch("stagecap"), resume=False)
    cap = contract.STAGE_BUDGETS["S0"]
    book.reserve("S0", n=cap)
    with pytest.raises(ledger.StageBudgetExceeded):
        book.reserve("S0", n=1)


def test_reserve_refuses_to_exceed_the_campaign_cap():
    caps = dict(contract.STAGE_BUDGETS)
    book = ledger.CMTE2Ledger(_scratch("campaigncap"), stage_caps=caps, total_cap=2, resume=False)
    book.reserve("S0", n=2)
    with pytest.raises(ledger.StageBudgetExceeded):
        book.reserve("S0", n=1)


def test_settle_folds_counters_and_wall_clock():
    book = ledger.CMTE2Ledger(_scratch("settle"), resume=False)
    book.reserve("S0", n=1)
    book.settle(
        stage="S0",
        record={"task_id": "tst2_01", "cl": 0.31},
        counters={"fresh_solver_evaluations": 1, "valid_unique_labels": 1},
        wall_seconds={"training": 0.5, "total": 0.7},
    )
    assert book.counters["fresh_solver_evaluations"] == 1
    assert book.counters["valid_unique_labels"] == 1
    assert book.wall_seconds["total"] == pytest.approx(0.7)
    assert book.wall_seconds["solver"] == pytest.approx(0.0)


def test_settle_refuses_to_own_the_charged_counter():
    book = ledger.CMTE2Ledger(_scratch("own"), resume=False)
    book.reserve("S0", n=1)
    with pytest.raises(KeyError):
        book.settle(stage="S0", record={}, counters={"evaluation_attempts_charged": 1})


def test_the_ledger_resumes_from_disk_with_the_same_hash_chain():
    root = _scratch("resume")
    first = ledger.CMTE2Ledger(root, resume=False)
    first.reserve("S2", n=3, note="first")
    first.settle(stage="S2", record={"i": 1}, counters={"fresh_solver_evaluations": 3})
    head = first.last_hash
    del first
    second = ledger.CMTE2Ledger(root)
    assert second.rows == 2
    assert second.last_hash == head
    assert second.per_stage_charged["S2"] == 3
    assert second.counters["fresh_solver_evaluations"] == 3


def test_the_hash_chain_detects_a_rewritten_row():
    root = _scratch("tamper")
    book = ledger.CMTE2Ledger(root, resume=False)
    book.reserve("S0", n=1)
    with open(book.ledger_path, "r", encoding="utf-8") as handle:
        lines = handle.readlines()
    row = json.loads(lines[0])
    row["n"] = 99
    lines[0] = json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n"
    with open(book.ledger_path, "w", encoding="utf-8") as handle:
        handle.writelines(lines)
    replay = ledger.CMTE2Ledger(root)
    recomputed = ledger._sha256_bytes(
        ledger._json_line({k: v for k, v in row.items() if k != "_hash"}).encode("utf-8")
    )
    assert recomputed != row["_hash"]
    assert replay.rows == 1


def test_shards_are_sealed_every_shard_interval():
    root = _scratch("shards")
    book = ledger.CMTE2Ledger(root, shard_every=4, resume=False)
    for _ in range(4):
        book.reserve("S0", n=1)
    shards = sorted(os.listdir(book.shard_dir))
    assert len(shards) == 1
    with open(os.path.join(book.shard_dir, shards[0]), "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    assert payload["rows"] == 4
    assert payload["schema"] == "cmte2.ledger.shard.v1"


def test_a_stage_outside_the_cap_table_is_rejected():
    book = ledger.CMTE2Ledger(_scratch("unknown"), resume=False)
    with pytest.raises(KeyError):
        book.reserve("S9", n=1)
    with pytest.raises(ValueError):
        book.reserve("S0", n=0)

