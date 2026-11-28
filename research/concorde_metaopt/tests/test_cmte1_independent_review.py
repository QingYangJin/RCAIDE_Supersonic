"""Tests for the A5 independent review module."""

from __future__ import annotations

import json
import os
import shutil

import pytest

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import independent_review as review_mod

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "_pytmp",
    "cmte1_tests",
)
_SEQ = [0]


def _fresh_dir(tag):
    _SEQ[0] += 1
    path = os.path.join(_TMP_ROOT, "review_%s_%03d" % (tag, _SEQ[0]))
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def _row_hash(row):
    return review_mod._row_hash(row)


def _write_ledger(path, stages):
    rows = []
    previous = "0" * 64
    for stage, count in stages:
        body = {"_kind": "reserve", "stage": stage, "n": int(count), "note": "test"}
        record = dict(body)
        record["_prev"] = previous
        record["_hash"] = _row_hash(record)
        previous = record["_hash"]
        rows.append(record)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    return rows


def _design(**overrides):
    values = {name: float(contract.DESIGN_BOUNDS[name][2]) for name in contract.ACTIVE_DESIGN_VARIABLES}
    values.update(overrides)
    return values


def _p1_row(index, **overrides):
    cl = 0.25
    q = 1200.0
    row = {
        "task_id": "src_01",
        "design_index": int(index),
        "design": _design(),
        "sref_m2": float(contract.REFERENCE_AREA_M2),
        "cl": cl,
        "dynamic_pressure_pa": q,
        "lift_n": q * float(contract.REFERENCE_AREA_M2) * cl,
        "status": "VALID",
    }
    row.update(overrides)
    return row


def _write_p1(root, task_id, rows):
    directory = os.path.join(root, "tasks")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, task_id + ".jsonl")
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    return path


def _trajectory(task_id, arm, budget=8, best=0.30, anytime=None):
    if anytime is None:
        anytime = {str(point): best for point in contract.ROUTE_A_CHECKPOINTS}
    history = []
    for index in range(budget):
        history.append({
            "index": index,
            "design": _design(aspect_ratio=1.5 + 0.01 * index),
            "status": "VALID",
        });
    return {
        "task_id": task_id,
        "arm": arm,
        "budget": budget,
        "best_cl": best,
        "anytime_best_cl": anytime,
        "history": history,
    }


def _write_trajectories(root, payloads):
    directory = os.path.join(root, "trajectories")
    os.makedirs(directory, exist_ok=True)
    for payload in payloads:
        name = "%s__%s__%s.json" % (payload["task_id"], payload["arm"], "7")
        with open(os.path.join(directory, name), "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
    return directory


def test_check_ledger_accepts_a_consistent_chain():
    root = _fresh_dir("ledger_ok")
    path = os.path.join(root, "ledger.jsonl")
    _write_ledger(path, [("P0", 32), ("P1", 10240)])
    result = review_mod.check_ledger(path)
    assert result["ok"] is True
    assert result["charged"]["P0"] == 32
    assert result["charged"]["P1"] == 10240
    assert result["charged_total"] == 10272
    assert result["remaining_total"] == contract.TOTAL_BUDGET - 10272


def test_check_ledger_reports_a_broken_chain():
    root = _fresh_dir("ledger_broken")
    path = os.path.join(root, "ledger.jsonl")
    _write_ledger(path, [("P0", 32), ("P1", 64)])
    with open(path, "r", encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    rows[1]["n"] = 99
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    result = review_mod.check_ledger(path)
    assert result["ok"] is False
    assert result["n_problems"] >= 1


def test_check_ledger_rejects_a_stage_over_cap():
    root = _fresh_dir("ledger_over")
    path = os.path.join(root, "ledger.jsonl")
    _write_ledger(path, [("P0", int(contract.STAGE_BUDGETS["P0"]) + 1)])
    result = review_mod.check_ledger(path)
    assert result["ok"] is False


def test_check_p1_accepts_clean_rows_and_flags_an_implausible_cl():
    root = _fresh_dir("p1_rows")
    rows = [_p1_row(index) for index in range(int(contract.DESIGNS_PER_TASK_P1))]
    _write_p1(root, "src_01", rows)
    clean = review_mod.check_p1(root)
    assert clean["ok"] is True
    assert clean["n_rows"] == int(contract.DESIGNS_PER_TASK_P1)
    assert clean["worst_reference_area_deviation_m2"] <= 1e-12
    rows[5] = _p1_row(5, cl=42.0)
    _write_p1(root, "src_01", rows)
    broken = review_mod.check_p1(root)
    assert broken["ok"] is False


def test_check_lift_identity_recomputes_q_sref_cl():
    good = [_p1_row(index) for index in range(4)]
    clean = review_mod.check_lift_identity(good)
    assert clean["ok"] is True
    assert clean["n_checked"] == 4
    assert clean["worst_relative_deviation"] <= 1e-12
    bad = [_p1_row(index) for index in range(4)]
    bad[2] = _p1_row(2, lift_n=1.0)
    broken = review_mod.check_lift_identity(bad)
    assert broken["ok"] is False
    assert broken["n_problems"] == 1


def test_check_p1_flags_a_moved_reference_area_and_a_non_valid_row():
    root = _fresh_dir("p1_area")
    rows = [_p1_row(index) for index in range(int(contract.DESIGNS_PER_TASK_P1))]
    rows[3] = _p1_row(3, sref_m2=358.0)
    rows[4] = _p1_row(4, status="FAILED")
    _write_p1(root, "src_01", rows)
    result = review_mod.check_p1(root)
    assert result["ok"] is False
    assert result["worst_reference_area_deviation_m2"] > 1e-3


def test_check_p2_accepts_disjoint_queries_and_flags_reuse():
    root = _fresh_dir("p2")
    directory = os.path.join(root, "tasks")
    os.makedirs(directory, exist_ok=True)
    for task_index in range(2):
        rows = [
            {"design": _design(aspect_ratio=1.6 + 0.001 * (task_index * 128 + index))}
            for index in range(int(contract.TEST_QUERIES_PER_TASK))
        ];
        payload = {"task_id": "tst_%02d" % (task_index + 1), "rows": rows}
        with open(os.path.join(directory, payload["task_id"] + ".json"), "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
    clean = review_mod.check_p2(root)
    assert clean["ok"] is True
    assert clean["n_queries"] == 2 * int(contract.TEST_QUERIES_PER_TASK)
    reused = {"task_id": "tst_03", "rows": [{"design": _design()} for _ in range(int(contract.TEST_QUERIES_PER_TASK))]}
    with open(os.path.join(directory, "tst_03.json"), "w", encoding="utf-8") as handle:
        json.dump(reused, handle)
    broken = review_mod.check_p2(root)
    assert broken["ok"] is False


def test_check_trajectories_accepts_a_monotone_curve_and_flags_a_regression():
    root = _fresh_dir("traj")
    anytime = {"5": 0.10, "8": 0.12, "16": 0.20, "32": 0.25, "64": 0.30}
    _write_trajectories(root, [_trajectory("tst_01", "CMTE", budget=64, best=0.30, anytime=anytime)])
    clean = review_mod.check_trajectories(root)
    assert clean["ok"] is True
    bad = {"5": 0.10, "8": 0.30, "16": 0.20, "32": 0.25, "64": 0.30}
    _write_trajectories(root, [_trajectory("tst_01", "CMTE", budget=64, best=0.30, anytime=bad)])
    broken = review_mod.check_trajectories(root)
    assert broken["ok"] is False


def test_check_trajectories_flags_a_rebought_design():
    root = _fresh_dir("traj_buy")
    payload = _trajectory("tst_01", "CMTE", budget=8, best=0.30, anytime={str(p): 0.30 for p in contract.ROUTE_A_CHECKPOINTS})
    payload["history"][3]["design"] = payload["history"][1]["design"]
    _write_trajectories(root, [payload])
    result = review_mod.check_trajectories(root)
    assert result["ok"] is False


def test_check_paired_claim_recomputes_the_mean_difference():
    root = _fresh_dir("paired")
    payloads = []
    for task_index, (left, right) in enumerate(((0.30, 0.20), (0.40, 0.30))):
        task_id = "tst_%02d" % (task_index + 1)
        payloads.append(_trajectory(task_id, "CMTE", best=left, anytime={str(p): left for p in contract.ROUTE_A_CHECKPOINTS}))
        payloads.append(_trajectory(task_id, "SOBOL", best=right, anytime={str(p): right for p in contract.ROUTE_A_CHECKPOINTS}))
    _write_trajectories(root, payloads)
    ok = review_mod.check_paired_claim(root, treatment="CMTE", control="SOBOL", claim=0.10)
    assert ok["ok"] is True
    assert ok["n_tasks"] == 2
    bad = review_mod.check_paired_claim(root, treatment="CMTE", control="SOBOL", claim=0.20)
    assert bad["ok"] is False


def test_run_review_skips_missing_stages_instead_of_passing_them():
    root = _fresh_dir("run_empty")
    result = review_mod.run_review(root, include_p3=False, include_p4=False)
    assert result["ok"] is False
    assert "LEDGER" in result["skipped"]
    assert result["checks"] == []


def test_run_review_aggregates_every_present_stage():
    root = _fresh_dir("run_full")
    _write_ledger(os.path.join(root, "ledger", "ledger.jsonl"), [("P0", 32), ("P1", 10240)])
    os.makedirs(os.path.join(root, "p0_smoke"), exist_ok=True)
    with open(os.path.join(root, "p0_smoke", "p0_smoke_rows.json"), "w", encoding="utf-8") as handle:
        json.dump([_p1_row(index) for index in range(6)], handle)
    rows = [_p1_row(index) for index in range(int(contract.DESIGNS_PER_TASK_P1))]
    _write_p1(os.path.join(root, "p1"), "src_01", rows)
    _write_trajectories(os.path.join(root, "p3"), [
        _trajectory("val_01", "CMTE", budget=32, best=0.30, anytime={str(p): 0.30 for p in contract.ROUTE_A_CHECKPOINTS}),
    ])
    result = review_mod.run_review(root, p1_limit=64, include_p3=True, include_p4=False)
    names = [check["check"] for check in result["checks"]]
    assert names == ["LEDGER", "P1_ROWS", "LIFT_IDENTITY", "TRAJECTORIES"]
    assert "LIFT_IDENTITY" not in result["skipped"]
    assert result["ok"] is False
    assert "P2_SEALED_QUERIES" in result["skipped"]
    assert "TRAJECTORIES_P4" in result["skipped"]
