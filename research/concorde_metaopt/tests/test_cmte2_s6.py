"""Tests for the S6 route-B main matrix (CMTE#2 issue #18 sections 4-6).

S6 is the confirmatory B stage, so the tests pin exactly the four things that make it
confirmatory rather than exploratory: the twelve frozen test conditions, the three
joint repeats, the 20,736 cap, and an integrity gate that refuses to classify a
matrix that lost a rollout or charged something other than the frozen budget.
"""

import json
import os
import sys

import numpy as np
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import tasks as task_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import contract, route_b, s3b, s6, split as split_mod  # noqa: E402


FROZEN = (
    "tst2_01",
    "tst2_02",
    "tst2_03",
    "tst2_04",
    "tst2_05",
    "tst2_06",
    "tst2_07",
    "tst2_08",
    "tst2_12",
    "tst2_13",
    "tst2_16",
    "tst2_10",
)
S5_TASKS = ("tst2_06", "tst2_02", "tst2_05", "tst2_07", "tst2_12", "tst2_13")


class StubLedger:
    """S6 tests never touch a real aerodynamic evaluation."""

    def __init__(self, stage_charge=None):
        self.per_stage_charged = dict(stage_charge or {})

    def assert_consistent(self):
        return {"problems": [], "n_rows": 0}


def _task(task_id, alpha=5.0, twist=0.0, stratum="in_domain"):
    return task_mod.CMTETask(task_id, alpha, twist, split="test", stratum=stratum)


def _split(task_ids=FROZEN):
    return {"test": [_task(task_id) for task_id in task_ids]}


def _synthetic_evaluator(design):
    values = [float(design[name]) for name in contract.ACTIVE_DESIGN_VARIABLES]
    cl = 0.20 + 0.08 * float(np.mean(values)) - 0.02 * float(values[0] * values[1])
    return {"status": "VALID", "cl": cl, "design_key": None}


class _StubPredictor:
    def __init__(self):
        self.n_conditions = 0

    def condition(self, task, designs, labels):
        self.n_conditions += 1

    def predict(self, task, designs):
        rows = np.asarray([[float(value) for value in np.asarray(row).reshape(-1)] for row in designs])
        return 0.2 + 0.05 * rows[:, 0] - 0.01 * rows[:, 2]

    def info(self):
        return {"kind": "STUB_PREDICTOR", "n_conditions": int(self.n_conditions)}


def _stub_trained():
    policy = [float(value) for value in route_b.init_policy_parameters(7)]
    return {
        "META_OBJECTIVE": {
            "policy_values": list(policy),
            "fingerprint": "META_STUB",
            "training": "META_OBJECTIVE",
        },
        "SUPERVISED_IMITATION": {
            "policy_values": list(policy),
            "fingerprint": "SUP_STUB",
            "training": "SUPERVISED_IMITATION",
        },
    }


def _scratch(name):
    """A clean repository-local scratch directory (pytest tmp_path is ACL-denied here)."""
    import shutil

    path = os.path.join(REPO_ROOT, "_pytmp", name)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# the frozen twelve, the three repeats and the cap
# ---------------------------------------------------------------------------


def test_the_frozen_task_set_is_the_twelve_preregistered_conditions():
    assert tuple(s6.TASK_IDS) == FROZEN
    assert set(FROZEN) <= {task.task_id for task in split_mod.build_split()["test"]}


def test_the_s5_subset_sits_inside_the_s6_subset():
    assert set(S5_TASKS) < set(s6.TASK_IDS)
    assert set(s6.TASK_IDS) <= {task.task_id for task in split_mod.build_split()["test"]}


def test_the_frozen_matrix_costs_exactly_the_cap():
    assert s6.requested_budget() == 12 * 6 * 3 * 96
    assert s6.requested_budget() == int(contract.STAGE_BUDGETS["S6"])
    assert s6.requested_budget() == 20736


def test_the_repeats_are_the_three_frozen_model_seeds():
    assert tuple(s6.REPEAT_SEEDS) == (7, 19, 43)
    assert tuple(s6.REPEAT_SEEDS) == tuple(contract.MODEL_SEEDS[:3])
    assert s6.BUDGET == int(contract.ROUTE_B_BUDGET) == 96
    assert tuple(s6.GROUPS) == tuple(contract.ROUTE_B_GROUPS)
    assert s6.POLICY_SEED == 7 and s6.BANK_SEED == 20261129


def test_frozen_tasks_keeps_the_preregistered_order():
    tasks = s6.frozen_tasks(_split())
    assert [task.task_id for task in tasks] == list(FROZEN)


def test_frozen_tasks_refuses_a_task_that_is_not_sealed():
    split = {"test": [_task("val_01")]}
    with pytest.raises(s6.S6Error):
        s6.frozen_tasks(split, task_ids=("val_01",))


def test_frozen_tasks_reports_a_missing_condition():
    with pytest.raises(s6.S6Error):
        s6.frozen_tasks(_split(("tst2_01", "tst2_02")))


# ---------------------------------------------------------------------------
# the contrast adapter the decision cascade reads
# ---------------------------------------------------------------------------


def _family(left, right, mean, *, lower=0.0, p=0.001):
    return {
        "blocks": {
            "%s - %s" % (left, right): {
                "left": left,
                "right": right,
                "mean_difference": mean,
                "p_value_holm": p,
                "bootstrap": {"lower": lower, "upper": lower + 0.01},
            }
        }
    }


def test_the_rekeyed_contrasts_carry_both_endpoints():
    b3 = contract.ROUTE_B_GROUPS[3]
    b1 = contract.ROUTE_B_GROUPS[1]
    b2 = contract.ROUTE_B_GROUPS[2]
    contrasts = {
        "primary_anytime_area": {
            "blocks": {
                "x": {"left": b3, "right": b1, "mean_difference": 0.004, "p_value_holm": 0.01,
                      "bootstrap": {"lower": 0.001, "upper": 0.007}},
                "y": {"left": b3, "right": b2, "mean_difference": 0.003, "p_value_holm": 0.02,
                      "bootstrap": {"lower": 0.0005, "upper": 0.006}},
            }
        },
        "primary_best_cl": {
            "blocks": {
                "x": {"left": b3, "right": b1, "mean_difference": 0.001, "p_value_holm": 0.2,
                      "bootstrap": {"lower": -0.001, "upper": 0.003}},
                "y": {"left": b3, "right": b2, "mean_difference": 0.001, "p_value_holm": 0.3,
                      "bootstrap": {"lower": -0.001, "upper": 0.003}},
            }
        },
    }
    keyed = s6.decision_contrasts(contrasts)
    assert set(keyed) == set(s6.PRIMARY_LABELS)
    for label in s6.PRIMARY_LABELS:
        assert set(keyed[label]) == {"anytime_area", "best_cl"}


def test_the_rekeyed_contrasts_refuse_a_matrix_missing_a_primary_arm():
    b3 = contract.ROUTE_B_GROUPS[3]
    b1 = contract.ROUTE_B_GROUPS[1]
    contrasts = {
        "primary_anytime_area": {
            "blocks": {"x": {"left": b3, "right": b1, "mean_difference": 0.004, "p_value_holm": 0.01}}
        },
        "primary_best_cl": {
            "blocks": {"x": {"left": b3, "right": b1, "mean_difference": 0.001, "p_value_holm": 0.2}}
        },
    }
    with pytest.raises(s6.S6Error):
        s6.decision_contrasts(contrasts)


def test_the_primary_labels_are_cmte_minus_jt_and_cmte_minus_maml():
    b3 = contract.ROUTE_B_GROUPS[3]
    assert s6.PRIMARY_LABELS[0] == "%s - %s" % (b3, contract.ROUTE_B_GROUPS[1])
    assert s6.PRIMARY_LABELS[1] == "%s - %s" % (b3, contract.ROUTE_B_GROUPS[2])
    assert len(s6.DESCRIPTIVE_LABELS) == 3


# ---------------------------------------------------------------------------
# the integrity gate
# ---------------------------------------------------------------------------


def _summary(**overrides):
    payload = {
        "charged": 20736,
        "n_rollouts": 216,
        "n_tasks": 12,
        "task_ids": list(FROZEN),
        "groups": list(s6.GROUPS),
        "seeds": [7, 19, 43],
        "budget": 96,
        "ledger_consistency": {"problems": []},
        "rows": [{"n_invalid": 0} for _ in range(216)],
    }
    payload.update(overrides)
    return payload


def test_a_complete_matrix_has_no_integrity_problem():
    assert s6.integrity_problems(_summary()) == []


def test_a_short_charge_is_an_integrity_problem():
    problems = s6.integrity_problems(_summary(charged=20735))
    assert any("frozen cap" in problem for problem in problems)


def test_a_lost_rollout_is_an_integrity_problem():
    problems = s6.integrity_problems(_summary(n_rollouts=215))
    assert any("rollouts" in problem for problem in problems)


def test_a_leaked_task_set_is_an_integrity_problem():
    problems = s6.integrity_problems(_summary(task_ids=list(FROZEN[:-1]) + ["val_01"]))
    assert any("task set" in problem for problem in problems)


def test_too_many_failures_trip_the_stop_rule():
    rows = [{"n_invalid": 0} for _ in range(216)]
    rows[0] = {"n_invalid": 400}
    problems = s6.integrity_problems(_summary(rows=rows))
    assert any("stop rule" in problem for problem in problems)


def test_ledger_problems_are_carried_into_the_gate():
    problems = s6.integrity_problems(_summary(ledger_consistency={"problems": ["chain broken"]}))
    assert any("ledger: chain broken" in problem for problem in problems)


# ---------------------------------------------------------------------------
# the stage runner
# ---------------------------------------------------------------------------


def test_the_stage_refuses_a_matrix_above_the_frozen_cap():
    with pytest.raises(s6.S6Error):
        s6.run_s6(
            _split(),
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s6_over_cap"),
            evaluator=None,
            bundles={7: object(), 19: object(), 43: object()},
            trained=_stub_trained(),
            budget=100,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_needs_a_bundle_for_every_repeat():
    with pytest.raises(s6.S6Error):
        s6.run_s6(
            _split(("tst2_01",)),
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s6_no_bundle"),
            evaluator=None,
            bundles={7: object()},
            trained=_stub_trained(),
            seeds=(7, 19, 43),
            groups=("B0_GP_EI_REFERENCE",),
            budget=24,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_needs_both_trained_policy_bodies():
    with pytest.raises(s6.S6Error):
        s6.run_s6(
            _split(("tst2_01",)),
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s6_no_bodies"),
            evaluator=None,
            bundles={7: object()},
            trained={"META_OBJECTIVE": _stub_trained()["META_OBJECTIVE"]},
            seeds=(7,),
            groups=("B3_CMTE_SCORE_META",),
            budget=24,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_refuses_a_validation_task():
    split = {"test": [_task("val_01")]}
    with pytest.raises(s6.S6Error):
        s6.run_s6(
            split,
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s6_refused"),
            evaluator=None,
            bundles={7: object()},
            trained=_stub_trained(),
            seeds=(7,),
            groups=("B0_GP_EI_REFERENCE",),
            task_ids=("tst2_01",),
            budget=24,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_runs_the_six_groups_and_writes_every_trajectory(monkeypatch):
    tmp_path = _scratch("s6_matrix")
    monkeypatch.setattr(s3b.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    summary = s6.run_s6(
        _split(("tst2_01",)),
        StubLedger(),
        str(tmp_path),
        evaluator=None,
        bundles={7: object(), 19: object()},
        trained=_stub_trained(),
        seeds=(7, 19),
        groups=tuple(contract.ROUTE_B_GROUPS),
        task_ids=("tst2_01",),
        budget=24,
        require_full_cap=False,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
    )
    assert summary["n_tasks"] == 1
    assert summary["n_rollouts"] == 12
    assert summary["repeat_kind"] == "JOINT_MODEL_AND_ROLLOUT_SEED"
    assert set(summary["group_summary"]) == set(contract.ROUTE_B_GROUPS)
    paths = sorted(os.listdir(os.path.join(str(tmp_path), "trajectories")))
    assert len(paths) == 12
    assert "tst2_01__B0_GP_EI_REFERENCE__7.json" in paths
    with open(os.path.join(str(tmp_path), "trajectories", "tst2_01__B0_GP_EI_REFERENCE__7.json")) as handle:
        payload = json.load(handle)
    assert payload["stage"] == "S6"
    assert payload["schema"] == s6.SCHEMA
    assert payload["protocol"]["repeat_kind"] == "JOINT_MODEL_AND_ROLLOUT_SEED"
    by_group = {row["group"]: row for row in summary["rows"]}
    assert by_group["B5_CMTE_SCORE_FROZEN_META"]["adaptation"]["steps"] == 0
    assert by_group["B1_JT_SCORE_META"]["adaptation"]["steps"] == 16
    assert by_group["B0_GP_EI_REFERENCE"]["score_source"] == "NONE"


def test_a_finished_stage_resumes_without_buying_anything_again(monkeypatch):
    tmp_path = _scratch("s6_resume")
    monkeypatch.setattr(s3b.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    kwargs = dict(
        evaluator=None,
        bundles={7: object()},
        trained=_stub_trained(),
        seeds=(7,),
        groups=("B1_JT_SCORE_META",),
        task_ids=("tst2_01",),
        budget=24,
        require_full_cap=False,
    )
    split = _split(("tst2_01",))
    first = s6.run_s6(
        split, StubLedger(), str(tmp_path), evaluate_fn_factory=lambda task: _synthetic_evaluator, **kwargs
    )
    second = s6.run_s6(
        split, StubLedger(), str(tmp_path), evaluate_fn_factory=lambda task: _synthetic_evaluator, **kwargs
    )
    assert first["rows"][0]["best_cl"] == second["rows"][0]["best_cl"]
    assert len(os.listdir(os.path.join(str(tmp_path), "trajectories"))) == 1


# ---------------------------------------------------------------------------
# the analysis payload
# ---------------------------------------------------------------------------


def test_the_analysis_refuses_a_missing_summary():
    with pytest.raises(s6.S6Error):
        s6.analyse_s6(os.path.join(REPO_ROOT, "_pytmp", "s6_missing"))


def test_the_analysis_refuses_a_trajectory_from_another_stage(monkeypatch):
    tmp_path = _scratch("s6_foreign_stage")
    monkeypatch.setattr(s3b.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    summary = s6.run_s6(
        _split(("tst2_01",)),
        StubLedger(),
        str(tmp_path),
        evaluator=None,
        bundles={7: object()},
        trained=_stub_trained(),
        seeds=(7,),
        groups=tuple(contract.ROUTE_B_GROUPS),
        task_ids=("tst2_01",),
        budget=24,
        require_full_cap=False,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
    )
    path = os.path.join(str(tmp_path), "trajectories", "tst2_01__B0_GP_EI_REFERENCE__7.json")
    with open(path) as handle:
        payload = json.load(handle)
    payload["stage"] = "S3B"
    with open(path, "w") as handle:
        json.dump(payload, handle)
    with pytest.raises(s6.S6Error):
        s6.analyse_s6(str(tmp_path), summary)


def test_the_analysis_classifies_a_complete_small_matrix(monkeypatch):
    tmp_path = _scratch("s6_analysis")
    monkeypatch.setattr(s3b.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    summary = s6.run_s6(
        _split(("tst2_01",)),
        StubLedger(),
        str(tmp_path),
        evaluator=None,
        bundles={7: object(), 19: object()},
        trained=_stub_trained(),
        seeds=(7, 19),
        groups=tuple(contract.ROUTE_B_GROUPS),
        task_ids=("tst2_01",),
        budget=24,
        require_full_cap=False,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
    )
    payload = s6.analyse_s6(
        str(tmp_path),
        summary,
        resamples=200,
        expected_tasks=1,
        expected_repeats=2,
        budget=24,
        expected_charge=0,
        frozen_ids=("tst2_01",),
        expected_seeds=(7, 19),
    )
    assert payload["schema"] == "cmte2.s6_analysis.v1"
    assert payload["n_trajectories"] == 12
    assert payload["integrity_problems"] == []
    assert payload["decision"]["conclusion"] == "NO_EVIDENCE"
    assert os.path.exists(os.path.join(str(tmp_path), "s6_analysis.json"))