"""Tests for the CMTE2 A5 independent audit.

The audit is the gate that lets S4 start, so the tests exercise both the happy
path (well-formed artefacts pass) and each tamper case (a broken artefact must
make the audit fail rather than silently pass).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte2 import contract
from research.concorde_metaopt.cmte2.scripts import audit_a5


def _scratch(name: str) -> str:
    root = os.path.join(REPO_ROOT, "_pytmp", name)
    if os.path.isdir(root):
        shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root, exist_ok=True)
    return root


def _dump(path: str, payload) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
    return path


def _seal(row: dict, previous: str) -> dict:
    body = dict(row)
    body["_prev"] = previous
    encoded = json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False)
    body["_hash"] = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return body


def _write_ledger(path: str, entries) -> dict:
    previous = "0" * 64
    lines = []
    used = 0
    for entry in entries:
        used += int(entry.get("n", 0)) if entry.get("_kind") == "reserve" else 0
        entry = dict(entry)
        entry["stage_used_after"] = used
        entry["total_used_after"] = used
        sealed = _seal(entry, previous)
        previous = sealed["_hash"]
        lines.append(json.dumps(sealed, sort_keys=True, ensure_ascii=False, allow_nan=False))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return {"head_hash": previous, "charged": used}


def test_ledger_accepts_a_clean_chain():
    root = _scratch("audit_ledger_ok")
    path = os.path.join(root, "ledger.jsonl")
    _write_ledger(path, [
        {"_kind": "reserve", "stage": "S0", "n": 32, "note": "x"},
        {"_kind": "settle", "stage": "S0", "outcome": "VALID"},
    ])
    report = audit_a5.audit_ledger(path)
    assert report["ok"] is True
    assert report["charged_total"] == 32
    assert report["remaining_total"] == contract.TOTAL_BUDGET - 32


def test_ledger_detects_a_tampered_row():
    root = _scratch("audit_ledger_tamper")
    path = os.path.join(root, "ledger.jsonl")
    _write_ledger(path, [{"_kind": "reserve", "stage": "S0", "n": 32, "note": "x"}])
    with open(path, "r", encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    rows[0]["n"] = 64
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    report = audit_a5.audit_ledger(path)
    assert report["ok"] is False
    assert any("own hash" in problem for problem in report["problems"])


def test_ledger_rejects_a_stage_over_its_cap():
    root = _scratch("audit_ledger_cap")
    path = os.path.join(root, "ledger.jsonl")
    _write_ledger(path, [{"_kind": "reserve", "stage": "S1", "n": 10, "note": "x"}])
    report = audit_a5.audit_ledger(path)
    assert report["ok"] is False
    assert any("over its cap" in problem for problem in report["problems"])


def test_budget_json_rejects_a_broken_product():
    root = _scratch("audit_budget_bad")
    path = os.path.join(root, "protocol.json")
    stages = [{"id": key, "cap": contract.STAGE_BUDGETS[key], "factor": [contract.STAGE_BUDGETS[key]]} for key in contract.STAGE_BUDGETS]
    stages[0]["factor"] = [contract.STAGE_BUDGETS["S0"], 2]
    _dump(path, {"stages": stages, "s8_components": {}, "r_components": {}, "budget_check": {"sum_ok": True, "formulas_ok": False}})
    report = audit_a5.audit_budget_json(path)
    assert report["ok"] is False
    assert any("multiply to" in problem for problem in report["problems"])


def test_budget_json_rejects_a_bad_s8_sum():
    root = _scratch("audit_budget_s8")
    path = os.path.join(root, "protocol.json")
    stages = [{"id": key, "cap": contract.STAGE_BUDGETS[key], "factor": None} for key in contract.STAGE_BUDGETS]
    _dump(path, {
        "stages": stages,
        "s8_components": {"ONLY": {"factor": [8], "cap": 8}},
        "r_components": {"ONLY": {"factor": [contract.STAGE_BUDGETS["R"]], "cap": contract.STAGE_BUDGETS["R"]}},
        "budget_check": {"sum_ok": True, "formulas_ok": True},
    })
    report = audit_a5.audit_budget_json(path)
    assert report["ok"] is False
    assert any("S8 components sum" in problem for problem in report["problems"])


def _trajectory(task: str, arm: str, seed: int, *, budget: int = 64, checkpoints=(5, 8, 16, 32, 64)) -> dict:
    history = []
    for index in range(budget):
        history.append({
            "index": index,
            "design": {"aspect_ratio": 1.5 + 0.001 * index},
            "design_key": "key-%d" % (index,),
            "status": "VALID",
            "cl": 0.1 + 0.001 * index,
        })
    anytime = {str(point): 0.1 + 0.001 * (point - 1) for point in checkpoints}
    return {
        "task_id": task,
        "arm": arm,
        "budget": budget,
        "history": history,
        "anytime_best_cl": anytime,
        "best_cl": anytime[str(checkpoints[-1])],
        "stage": "S3A",
    }


def test_trajectories_accept_a_clean_directory():
    root = _scratch("audit_traj_ok")
    _dump(os.path.join(root, "t__a__7.json"), _trajectory("t", "a", 7))
    report = audit_a5.audit_trajectories(root, label="S3A_TRAJ", checkpoints=(5, 8, 16, 32, 64), expected_files=1)
    assert report["ok"] is True


def test_trajectories_detect_a_repeat_buy():
    root = _scratch("audit_traj_repeat")
    payload = _trajectory("t", "a", 7)
    payload["history"][5]["design_key"] = payload["history"][3]["design_key"]
    payload["history"][5]["design"] = dict(payload["history"][3]["design"])
    _dump(os.path.join(root, "t__a__7.json"), payload)
    report = audit_a5.audit_trajectories(root, label="S3A_TRAJ", checkpoints=(5, 8, 16, 32, 64))
    assert report["ok"] is False
    assert any("buys one design twice" in problem for problem in report["problems"])


def test_trajectories_detect_a_non_monotone_curve():
    root = _scratch("audit_traj_mono")
    payload = _trajectory("t", "a", 7)
    payload["anytime_best_cl"]["32"] = 0.0
    _dump(os.path.join(root, "t__a__7.json"), payload)
    report = audit_a5.audit_trajectories(root, label="S3A_TRAJ", checkpoints=(5, 8, 16, 32, 64))
    assert report["ok"] is False
    assert any("decreases" in problem for problem in report["problems"])


def test_trajectories_detect_a_wrong_file_count():
    root = _scratch("audit_traj_count")
    _dump(os.path.join(root, "t__a__7.json"), _trajectory("t", "a", 7))
    report = audit_a5.audit_trajectories(root, label="S3A_TRAJ", checkpoints=(5, 8, 16, 32, 64), expected_files=2)
    assert report["ok"] is False
    assert any("expected 2" in problem for problem in report["problems"])


def test_anytime_area_matches_the_piecewise_integral():
    anytime = {"5": 0.10, "8": 0.20, "16": 0.30, "32": 0.40, "64": 0.50}
    expected = ((8 - 5) * 0.10 + (16 - 8) * 0.20 + (32 - 16) * 0.30 + (64 - 32) * 0.40) / (64 - 5)
    observed = audit_a5._anytime_area(anytime, 64, (5, 8, 16, 32, 64))
    assert observed == pytest.approx(expected, rel=0, abs=1e-15)


def test_anytime_area_drops_checkpoints_above_the_budget():
    anytime = {"5": 0.10, "8": 0.20, "16": 0.30}
    expected = ((8 - 5) * 0.10 + (16 - 8) * 0.20) / (16 - 5)
    assert audit_a5._anytime_area(anytime, 16, (5, 8, 16, 32, 64)) == pytest.approx(expected, abs=1e-15)


def test_anytime_area_returns_none_when_a_point_is_missing():
    assert audit_a5._anytime_area({"5": 0.1, "16": 0.3}, 64, (5, 8, 16)) is None


def test_primary_recompute_matches_a_hand_built_family():
    root = _scratch("audit_primary_ok")
    for task, offset in (("t1", 0.0), ("t2", 0.01)):
        for arm, bump in ((contract.ARM_CMTE, 0.02), (contract.ARM_COND_JT, 0.0), (contract.ARM_COND_MAML, 0.01)):
            payload = _trajectory(task, arm, 7)
            payload["anytime_best_cl"] = {key: value + bump + offset for key, value in payload["anytime_best_cl"].items()}
            payload["best_cl"] = payload["anytime_best_cl"]["64"]
            _dump(os.path.join(root, "%s__%s__7.json" % (task, arm)), payload)
    checkpoints = (5, 8, 16, 32, 64)
    comparisons = {}
    for arm, delta in ((contract.ARM_COND_JT, 0.02), (contract.ARM_COND_MAML, 0.01)):
        comparisons[arm] = {"mean_difference": delta}
    analysis = {
        "stage": "S3A",
        "checkpoints": list(checkpoints),
        "primary_contrasts": {
            "best_cl": {"reference": contract.ARM_CMTE, "comparisons": comparisons},
            "anytime_area": {"reference": contract.ARM_CMTE, "comparisons": comparisons},
        },
    }
    path = _dump(os.path.join(root, "analysis.json"), analysis)
    report = audit_a5.audit_primary(root, path, expected_stage="S3A", checkpoints=checkpoints)
    assert report["ok"] is True
    assert report["worst_abs_delta"] == pytest.approx(0.0, abs=1e-12)


def test_primary_recompute_flags_a_disagreeing_analysis():
    root = _scratch("audit_primary_bad")
    for task in ("t1", "t2"):
        for arm, bump in ((contract.ARM_CMTE, 0.02), (contract.ARM_COND_JT, 0.0)):
            payload = _trajectory(task, arm, 7)
            payload["anytime_best_cl"] = {key: value + bump for key, value in payload["anytime_best_cl"].items()}
            payload["best_cl"] = payload["anytime_best_cl"]["64"]
            _dump(os.path.join(root, "%s__%s__7.json" % (task, arm)), payload)
    checkpoints = (5, 8, 16, 32, 64)
    analysis = {
        "stage": "S3A",
        "checkpoints": list(checkpoints),
        "primary_contrasts": {
            "best_cl": {"reference": contract.ARM_CMTE, "comparisons": {contract.ARM_COND_JT: {"mean_difference": 0.02}}},
            "anytime_area": {"reference": contract.ARM_CMTE, "comparisons": {contract.ARM_COND_JT: {"mean_difference": 0.5}}},
        },
    }
    path = _dump(os.path.join(root, "analysis.json"), analysis)
    report = audit_a5.audit_primary(root, path, expected_stage="S3A", checkpoints=checkpoints)
    assert report["ok"] is False


def _b_trajectory(task: str, group: str, seed: int, *, budget: int = 96, checkpoints=(16, 32, 48, 64, 80, 96)) -> dict:
    history = [
        {
            "index": index,
            "design": [0.1, 0.2, 0.3, 0.4],
            "design_key": "bkey-%d" % (index,),
            "status": "VALID",
            "valid": True,
            "cl": 0.1 + 0.001 * index,
        }
        for index in range(budget)
    ]
    anytime = {str(point): 0.1 + 0.001 * (point - 1) for point in checkpoints}
    return {
        "task_id": task,
        "group": group,
        "budget": budget,
        "history": history,
        "anytime_best_cl": anytime,
        "best_cl": anytime[str(checkpoints[-1])],
        "stage": "S3B",
    }


_B_GROUPS = contract.ROUTE_B_GROUPS


def _write_b_matrix(root: str, *, bumps=None, tasks=("v1", "v2")) -> str:
    """Write a tiny S3B matrix plus the summary the audit must recompute."""
    bumps = bumps or {}
    checkpoints = (16, 32, 48, 64, 80, 96)
    table = {}
    for task in tasks:
        for group in _B_GROUPS:
            bump = bumps.get(group, 0.0) + bumps.get(task, 0.0)
            payload = _b_trajectory(task, group, 7)
            payload["anytime_best_cl"] = {key: value + bump for key, value in payload["anytime_best_cl"].items()}
            payload["best_cl"] = payload["anytime_best_cl"]["96"]
            table.setdefault(group, []).append(payload["anytime_best_cl"])
            _dump(os.path.join(root, "%s__%s__7.json" % (task, group)), payload)
    members = (
        ("primary_best_cl", (("CMTE_MINUS_JT", "B3_CMTE_SCORE_META", "B1_JT_SCORE_META"), ("CMTE_MINUS_MAML", "B3_CMTE_SCORE_META", "B2_MAML_SCORE_META"))),
        ("primary_anytime_area", (("CMTE_MINUS_JT", "B3_CMTE_SCORE_META", "B1_JT_SCORE_META"), ("CMTE_MINUS_MAML", "B3_CMTE_SCORE_META", "B2_MAML_SCORE_META"))),
        ("factor_best_cl", (("B_META_VS_REFERENCE", "B3_CMTE_SCORE_META", "B0_GP_EI_REFERENCE"), ("B_META_VS_SUPERVISED", "B3_CMTE_SCORE_META", "B4_CMTE_SCORE_SUPERVISED"), ("B_META_VS_FROZEN", "B3_CMTE_SCORE_META", "B5_CMTE_SCORE_FROZEN_META"), ("B_SCORE_JT_VS_CMTE", "B1_JT_SCORE_META", "B3_CMTE_SCORE_META"), ("B_SCORE_MAML_VS_CMTE", "B2_MAML_SCORE_META", "B3_CMTE_SCORE_META"))),
        ("factor_anytime_area", (("B_META_VS_REFERENCE", "B3_CMTE_SCORE_META", "B0_GP_EI_REFERENCE"), ("B_META_VS_SUPERVISED", "B3_CMTE_SCORE_META", "B4_CMTE_SCORE_SUPERVISED"), ("B_META_VS_FROZEN", "B3_CMTE_SCORE_META", "B5_CMTE_SCORE_FROZEN_META"), ("B_SCORE_JT_VS_CMTE", "B1_JT_SCORE_META", "B3_CMTE_SCORE_META"), ("B_SCORE_MAML_VS_CMTE", "B2_MAML_SCORE_META", "B3_CMTE_SCORE_META"))),
    )
    contrasts = {}
    for family, blocks in members:
        contrasts[family] = {"blocks": {label: {"mean_difference": (bumps.get(left, 0.0) - bumps.get(right, 0.0))} for label, left, right in blocks}}
    return _dump(os.path.join(os.path.dirname(root), "s3b_summary.json"), {"contrasts": contrasts, "n_rollouts": len(tasks) * len(_B_GROUPS)})


def test_b_contrasts_recompute_matches_a_hand_built_matrix():
    root = _scratch("audit_b_ok")
    bumps = {"B3_CMTE_SCORE_META": 0.02, "B1_JT_SCORE_META": 0.0, "B2_MAML_SCORE_META": 0.01, "B0_GP_EI_REFERENCE": 0.005, "B4_CMTE_SCORE_SUPERVISED": 0.015, "B5_CMTE_SCORE_FROZEN_META": 0.03}
    summary = _write_b_matrix(root, bumps=bumps)
    report = audit_a5.audit_b_contrasts(root, summary)
    assert report["ok"] is True
    assert report["worst_abs_delta"] == pytest.approx(0.0, abs=1e-15)
    block = report["recomputed"]["primary_best_cl"]["CMTE_MINUS_JT"]
    assert block["mean_difference"] == pytest.approx(0.02, abs=1e-15)
    assert block["n_positive"] == 2 and block["n_negative"] == 0 and block["n_tied"] == 0


def test_b_contrasts_flag_a_disagreeing_summary():
    root = _scratch("audit_b_bad")
    summary = _write_b_matrix(root, bumps={"B3_CMTE_SCORE_META": 0.02})
    with open(summary, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    payload["contrasts"]["primary_anytime_area"]["blocks"]["CMTE_MINUS_JT"]["mean_difference"] = 0.5
    with open(summary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
    report = audit_a5.audit_b_contrasts(root, summary)
    assert report["ok"] is False
    assert any("primary_anytime_area/CMTE_MINUS_JT" in problem for problem in report["problems"])


def test_b_anytime_area_is_the_equal_weight_mean_not_the_integral():
    anytime = {"16": 0.10, "32": 0.20, "48": 0.30, "64": 0.40, "80": 0.50, "96": 0.60}
    observed = audit_a5._b_anytime_area(anytime, 96, (16, 32, 48, 64, 80, 96))
    assert observed == pytest.approx(0.35, abs=1e-15)
    assert audit_a5._b_anytime_area({"16": 0.1}, 96, (16, 32)) is None


def test_cascade_agrees_with_the_prose_reading():
    report = audit_a5.audit_cascade()
    assert report["ok"] is True
    assert report["n_cases"] == 288
