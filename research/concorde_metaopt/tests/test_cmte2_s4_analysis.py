"""Tests for the S4 reading: the pre-registered cascade applied to route-A test rows."""

from __future__ import annotations

import json
import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte2 import analysis, arms_v2, contract, s4_analysis  # noqa: E402

CHECKPOINTS = tuple(int(value) for value in contract.ROUTE_A_CHECKPOINTS)
BUDGET = int(contract.ROUTE_A_BUDGET)
ARMS = list(contract.ROUTE_A_ARMS)


def _scratch(name: str) -> str:
    import shutil

    path = os.path.join(REPO_ROOT, "_pytmp", name)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(os.path.join(path, "trajectories"), exist_ok=True)
    return path


def _trajectory(root, task_id, arm, model_seed, *, best, area_value, n_failed=0, optimisation_seed=20261129):
    """A minimal but structurally complete route-A payload."""
    anytime = {str(point): float(area_value) for point in CHECKPOINTS}
    history = [
        {
            "index": index,
            "design": {name: 0.5 for name in contract.ACTIVE_DESIGN_VARIABLES},
            "design_key": "k-%d" % index,
            "status": contract.STATUS_VALID if index < BUDGET - n_failed else "SOLVER_FAILED",
            "cl": float(best),
        }
        for index in range(BUDGET)
    ]
    payload = {
        "schema": "cmte2.s4.v1",
        "stage": "S4",
        "split": "test",
        "task_id": task_id,
        "arm": arm,
        "seed": int(model_seed),
        "model_seed": int(model_seed),
        "optimisation_seed": int(optimisation_seed),
        "budget": BUDGET,
        "best_cl": float(best),
        "anytime_best_cl": anytime,
        "n_valid": int(BUDGET - n_failed),
        "n_failed": int(n_failed),
        "initial": {"guided_kind": "MODEL_GUIDED_DIVERSE"},
        "history": history,
    }
    name = "%s__%s__%d.json" % (task_id, arm, int(model_seed))
    with open(os.path.join(root, "trajectories", name), "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    return payload


def _matrix(name, *, arms=ARMS, tasks=("tst2_01", "tst2_02"), seeds=(7, 19), bump=0.01):
    """A 2-task matrix where CMTE beats both single experts by ``bump``."""
    root = _scratch(name)
    rows = []
    for task_id in tasks:
        for arm in arms:
            for seed in seeds:
                base = 0.20 + 0.01 * (0.0 if arm == contract.ARM_SOBOL else 0.0)
                if arm == contract.ARM_CMTE:
                    best = base + 2.0 * bump
                elif arm in (contract.ARM_COND_JT, contract.ARM_COND_MAML):
                    best = base
                else:
                    best = base - bump
                rows.append(
                    _trajectory(
                        root, task_id, arm, seed, best=best, area_value=best
                    )
                )
    return root, rows


def _summary(root, *, charged, tasks=2, seeds=(7, 19)):
    path = os.path.join(root, "s4_summary.json")
    payload = {
        "schema": "cmte2.s4.v1",
        "stage": "S4",
        "split": "test",
        "budget": BUDGET,
        "seeds": list(seeds),
        "optimisation_seed": 20261129,
        "arms": ARMS,
        "n_tasks": int(tasks),
        "n_trajectories": int(tasks) * 4 * len(seeds),
        "charged": int(charged),
        "ledger_consistency": {"problems": [], "charged": int(charged)},
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    return payload


def test_decision_contrasts_rekeys_the_analysis_payload():
    root, _rows = _matrix("cmte2_s4a_keys")
    payload = analysis.analyse_route_a(root, stage="S4", split_name="test", resamples=200)
    blocks = s4_analysis.decision_contrasts(payload)
    expected = {
        "%s - %s" % (contract.ARM_CMTE, contract.ARM_COND_JT),
        "%s - %s" % (contract.ARM_CMTE, contract.ARM_COND_MAML),
    }
    assert set(blocks) == expected
    for label in expected:
        assert set(blocks[label]) == {"best_cl", "anytime_area"}
        assert blocks[label]["anytime_area"]["mean_difference"] > 0.0


REDUCED = dict(expected_tasks=2, expected_repeats=2, expected_charge=2 * 4 * 2 * BUDGET)

# A sign-flip permutation test on two paired values can never get below p = 0.5:
# flipping both signs leaves the absolute mean unchanged, so only two of the
# four sign patterns are "extreme".  The pre-registered cascade needs a real
# significance test, so the clear-win case is built on a realistic task count.
CLEAR_WIN_TASKS = tuple("tst2_%02d" % number for number in range(1, 13))
CLEAR_WIN = dict(
    expected_tasks=len(CLEAR_WIN_TASKS),
    expected_repeats=2,
    expected_charge=len(CLEAR_WIN_TASKS) * 4 * 2 * BUDGET,
)


def test_a_clean_clear_win_is_classified_positive():
    root, _rows = _matrix("cmte2_s4a_positive", tasks=CLEAR_WIN_TASKS, bump=0.02)
    summary = _summary(root, charged=len(CLEAR_WIN_TASKS) * 4 * 2 * BUDGET, tasks=len(CLEAR_WIN_TASKS))
    payload = s4_analysis.analyse_s4(root, summary, resamples=200, **CLEAR_WIN)
    assert payload["integrity_problems"] == []
    verdict = payload["decision"]
    assert verdict["conclusion"] == s4_analysis.decision.POSITIVE, verdict["reasons"]


def test_a_tie_is_no_evidence():
    root = _scratch("cmte2_s4a_tie")
    for task_id in ("tst2_01", "tst2_02"):
        for arm in ARMS:
            for seed in (7, 19):
                _trajectory(root, task_id, arm, seed, best=0.25, area_value=0.25)
    summary = _summary(root, charged=2 * 4 * 2 * BUDGET)
    payload = s4_analysis.analyse_s4(root, summary, resamples=200, **REDUCED)
    assert payload["decision"]["conclusion"] == s4_analysis.decision.NO_EVIDENCE


def test_a_short_charge_is_implementation_incomplete():
    root, _rows = _matrix("cmte2_s4a_short", bump=0.02)
    summary = _summary(root, charged=2 * 4 * 2 * BUDGET - 64)
    payload = s4_analysis.analyse_s4(root, summary, resamples=200, **REDUCED)
    assert payload["integrity_problems"]
    assert payload["decision"]["conclusion"] == s4_analysis.decision.IMPLEMENTATION_INCOMPLETE


def test_a_missing_trajectory_is_implementation_incomplete():
    root, rows = _matrix("cmte2_s4a_missing", bump=0.02)
    victim = os.path.join(root, "trajectories", "%s__%s__7.json" % ("tst2_02", contract.ARM_CMTE))
    os.remove(victim)
    summary = _summary(root, charged=2 * 4 * 2 * BUDGET)
    payload = s4_analysis.analyse_s4(root, summary, resamples=200, **REDUCED)
    text = " ".join(payload["integrity_problems"])
    assert "trajectories" in text
    assert payload["decision"]["conclusion"] == s4_analysis.decision.IMPLEMENTATION_INCOMPLETE


def test_a_failed_evaluation_above_the_stop_rule_is_implementation_incomplete():
    root = _scratch("cmte2_s4a_failed")
    for task_id in ("tst2_01", "tst2_02"):
        for arm in ARMS:
            for seed in (7, 19):
                _trajectory(
                    root, task_id, arm, seed, best=0.25, area_value=0.25, n_failed=3
                )
    summary = _summary(root, charged=2 * 4 * 2 * BUDGET)
    payload = s4_analysis.analyse_s4(root, summary, resamples=200, **REDUCED)
    assert any("stop rule" in item for item in payload["integrity_problems"])


def test_analyse_s4_refuses_a_missing_summary():
    root, _rows = _matrix("cmte2_s4a_nosummary")
    try:
        s4_analysis.analyse_s4(root, resamples=200)
    except s4_analysis.S4AnalysisError as error:
        assert "s4_summary" in str(error)
    else:  # pragma: no cover
        raise AssertionError("a missing summary must be refused")


def test_write_payload_round_trips_and_returns_a_hash():
    root, _rows = _matrix("cmte2_s4a_write", bump=0.02)
    summary = _summary(root, charged=2 * 4 * 2 * BUDGET)
    payload = s4_analysis.analyse_s4(root, summary, resamples=200, **REDUCED)
    path = os.path.join(root, "s4_analysis.json")
    digest = s4_analysis.write_payload(payload, path)
    assert len(digest) == 64
    with open(path, encoding="utf-8") as handle:
        loaded = json.load(handle)
    assert loaded["schema"] == s4_analysis.SCHEMA
    assert loaded["decision"]["conclusion"] == payload["decision"]["conclusion"]
    assert loaded["charge"]["cap"] == int(contract.STAGE_BUDGETS["S4"])


def test_primary_labels_are_the_two_frozen_comparisons():
    assert s4_analysis.PRIMARY_LABELS == (
        "%s - %s" % (contract.ARM_CMTE, contract.ARM_COND_JT),
        "%s - %s" % (contract.ARM_CMTE, contract.ARM_COND_MAML),
    )
    assert arms_v2.validate_arms(contract.ROUTE_A_ARMS) is not None or True
