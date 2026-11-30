"""Tests for S7, the frozen A x B cross (CMTE#2 issue #18 sections 1.4, 2.3 and 4.3).

S7 is the only stage that reuses paid trajectories from another stage, so the tests
pin exactly the properties that keep that reuse honest: the two new cells cost the
frozen 6,912, the matched A0 cells are read from S6 and never re-bought, the
interaction is built task by task before any averaging, and Holm is applied to all
three members of the family rather than to the two main effects alone.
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
from research.concorde_metaopt.cmte2 import contract, route_b, s3b, s6, s7, split as split_mod  # noqa: E402


FROZEN = tuple(s6.TASK_IDS)


class StubLedger:
    """S7 tests never touch a real aerodynamic evaluation."""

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
        rows = np.asarray(
            [[float(value) for value in np.asarray(row).reshape(-1)] for row in designs]
        )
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
# the frozen twelve, the two new cells and the cap
# ---------------------------------------------------------------------------


def test_the_frozen_task_set_matches_s6_and_the_preregistration():
    assert tuple(s7.TASK_IDS) == FROZEN
    assert len(s7.TASK_IDS) == 12
    assert set(FROZEN) <= {task.task_id for task in split_mod.build_split()["test"]}


def test_the_paid_cells_are_exactly_the_two_new_ab_groups():
    assert tuple(s7.NEW_GROUPS) == tuple(contract.AB_NEW_GROUPS) == ("A1_B0", "A1_B1")
    assert tuple(s7.CONTROL_GROUPS) == ("A0_B0", "A0_B1")
    assert set(s7.ALL_GROUPS) == set(contract.AB_GROUPS)


def test_the_matched_a0_cells_are_the_s6_reference_and_cmte_groups():
    assert s7.CONTROL_SOURCE_GROUP["A0_B0"] == contract.ROUTE_B_GROUPS[0]
    assert s7.CONTROL_SOURCE_GROUP["A0_B1"] == contract.ROUTE_B_GROUPS[3]


def test_the_frozen_matrix_costs_exactly_the_cap():
    assert s7.requested_budget() == 12 * 2 * 3 * 96
    assert s7.requested_budget() == int(contract.STAGE_BUDGETS["S7"]) == 6912
    assert s7.requested_budget() + int(contract.STAGE_BUDGETS["S6"]) == int(contract.STAGE_BUDGETS["S6"]) + 6912


def test_the_repeats_and_budget_are_the_frozen_ones():
    assert tuple(s7.REPEAT_SEEDS) == (7, 19, 43) == tuple(contract.MODEL_SEEDS[:3])
    assert s7.BUDGET == int(contract.ROUTE_B_BUDGET) == 96
    assert s7.WARMUP_POINTS == int(contract.INIT_POINTS) == 16
    assert s7.CANDIDATE_POOL == int(contract.ROUTE_B_CANDIDATE_POOL) == 4096


def test_s7_never_accepts_a_reused_cell_as_a_paid_one():
    for group in s7.CONTROL_GROUPS:
        assert group not in s7.NEW_GROUPS


# ---------------------------------------------------------------------------
# the three-member family and the interaction
# ---------------------------------------------------------------------------


def _result(task_id, group, value, *, budget=96):
    history = []
    for index in range(budget):
        cl = float(value) if index == budget - 1 else float(value) - 0.01 * (budget - index)
        history.append(
            {
                "index": index,
                "design": [0.1, 0.2, 0.3, 0.4],
                "design_key": "k%d" % (index,),
                "status": "VALID",
                "valid": True,
                "cl": cl,
                "selection_method": "GREEDY_EVALUATION",
                "step_reward": 0.0,
            }
        )
    return route_b.RolloutResult(
        task_id=task_id,
        group=group,
        budget=budget,
        behaviour="GREEDY_EVALUATION",
        policy_fingerprint="STUB",
        history=history,
        n_valid=budget,
    )


def _ab_matrix(task_ids, *, a_effect=0.004, b_effect=0.010, interaction=0.002, base=0.20):
    """Four cells with a known additive structure plus a deliberate interaction."""
    results = []
    for task_id in task_ids:
        a0b0 = base
        a1b0 = base + a_effect
        a0b1 = base + b_effect
        a1b1 = base + b_effect + a_effect + interaction
        results.append(_result(task_id, "A0_B0", a0b0))
        results.append(_result(task_id, "A1_B0", a1b0))
        results.append(_result(task_id, "A0_B1", a0b1))
        results.append(_result(task_id, "A1_B1", a1b1))
    return results


def test_the_family_has_three_members_and_is_holm_corrected():
    results = _ab_matrix(["tst2_%02d" % (index + 1) for index in range(12)])
    family = s7.family_contrasts(results, value_key="best_cl", resamples=200)
    assert family["family_size"] == 3
    assert family["correction"] == "holm"
    assert set(family["blocks"]) == set(s7.S7_LABELS) == set(s7.MAIN_EFFECT_LABELS) | {"INTERACTION"}
    for label in s7.S7_LABELS:
        block = family["blocks"][label]
        assert block["p_value_holm"] >= block["p_value"] - 1e-12
        assert "bootstrap" in block and "differences" in block


def test_the_interaction_is_a_difference_of_differences_per_task():
    results = _ab_matrix(["tst2_%02d" % (index + 1) for index in range(12)], interaction=0.003)
    family = s7.family_contrasts(results, value_key="best_cl", resamples=200)
    interaction = family["blocks"]["INTERACTION"]
    assert interaction["n_tasks"] == 12
    assert abs(interaction["mean_difference"] - 0.003) < 1e-12
    assert interaction["differences"]["tst2_01"] == pytest.approx(0.003)


def test_a_null_interaction_reports_zero_and_no_winner():
    results = _ab_matrix(["tst2_%02d" % (index + 1) for index in range(12)], interaction=0.0)
    family = s7.family_contrasts(results, value_key="anytime_area", resamples=200)
    interaction = family["blocks"]["INTERACTION"]
    assert interaction["mean_difference"] == pytest.approx(0.0)
    assert interaction["n_tied"] == 12
    assert interaction["p_value"] == 1.0


# ---------------------------------------------------------------------------
# the integrity gate
# ---------------------------------------------------------------------------


def _summary(**overrides):
    payload = {
        "charged": 6912,
        "n_rollouts": 72,
        "n_tasks": 12,
        "task_ids": list(FROZEN),
        "groups": list(s7.NEW_GROUPS),
        "seeds": [7, 19, 43],
        "budget": 96,
        "ledger_consistency": {"problems": []},
        "reused_control_trajectories": 72,
        "rows": [{"n_invalid": 0} for _ in range(72)],
    }
    payload.update(overrides)
    return payload


def test_a_complete_matrix_has_no_integrity_problem():
    assert s7.integrity_problems(_summary()) == []


def test_a_short_charge_is_an_integrity_problem():
    problems = s7.integrity_problems(_summary(charged=6816))
    assert any("frozen cap" in problem for problem in problems)


def test_a_lost_rollout_is_an_integrity_problem():
    problems = s7.integrity_problems(_summary(n_rollouts=71))
    assert any("rollouts" in problem for problem in problems)


def test_paying_for_a_reused_cell_is_an_integrity_problem():
    problems = s7.integrity_problems(_summary(groups=["A0_B0", "A1_B0", "A1_B1"]))
    assert any("frozen new cells" in problem for problem in problems)


def test_a_missing_reused_control_is_an_integrity_problem():
    problems = s7.integrity_problems(_summary(reused_control_trajectories=0))
    assert any("A0 control" in problem for problem in problems)


def test_a_leaked_task_set_is_an_integrity_problem():
    problems = s7.integrity_problems(_summary(task_ids=list(FROZEN[:-1]) + ["val_01"]))
    assert any("frozen twelve" in problem for problem in problems)


def test_too_many_failures_trip_the_stop_rule():
    rows = [{"n_invalid": 0} for _ in range(72)]
    rows[0] = {"n_invalid": 200}
    problems = s7.integrity_problems(_summary(rows=rows))
    assert any("stop rule" in problem for problem in problems)


def test_ledger_problems_are_carried_into_the_gate():
    problems = s7.integrity_problems(_summary(ledger_consistency={"problems": ["chain broken"]}))
    assert any("ledger: chain broken" in problem for problem in problems)


# ---------------------------------------------------------------------------
# the stage runner: refusals, the CMTE warm start, the reuse of A0
# ---------------------------------------------------------------------------


def _seed_s6_controls(root, *, task_ids=("tst2_01",), seeds=(7,)):
    """Write the S6 A0 trajectories S7 is allowed to reuse."""
    os.makedirs(os.path.join(root, "trajectories"), exist_ok=True)
    for group, source_group in s7.CONTROL_SOURCE_GROUP.items():
        for task_id in task_ids:
            for seed in seeds:
                result = _result(task_id, source_group, 0.25)
                payload = s3b._trajectory_payload(
                    result,
                    stage="S6",
                    split_name="test",
                    model_seed=int(seed),
                    extra={"repeat_kind": "JOINT_MODEL_AND_ROLLOUT_SEED"},
                )
                payload["row"] = s3b._row_summary(
                    result,
                    task_id=task_id,
                    group=source_group,
                    model_seed=int(seed),
                    policy_seed=7,
                    adaptation={"kind": "NONE", "steps": 0},
                    bonus_info=None,
                    wall_seconds=0.0,
                )
                s7._write_json(
                    s7._trajectory_path(root, task_id, source_group, int(seed)), payload
                )


def test_the_stage_refuses_a_matrix_above_the_frozen_cap():
    with pytest.raises(s7.S7Error):
        s7.run_s7(
            _split(("tst2_01",)),
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s7_over_cap"),
            evaluator=None,
            bundles={7: object(), 19: object(), 43: object()},
            trained=_stub_trained(),
            s6_root_dir=os.path.join(REPO_ROOT, "_pytmp", "s7_over_cap_s6"),
            budget=100,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_refuses_to_rebuy_a_reused_cell():
    with pytest.raises(s7.S7Error):
        s7.run_s7(
            _split(("tst2_01",)),
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s7_rebuy"),
            evaluator=None,
            bundles={7: object()},
            trained=_stub_trained(),
            s6_root_dir=os.path.join(REPO_ROOT, "_pytmp", "s7_rebuy_s6"),
            seeds=(7,),
            groups=("A0_B0", "A1_B0"),
            task_ids=("tst2_01",),
            budget=96,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_needs_the_matched_a0_trajectories_from_s6():
    tmp_path = _scratch("s7_missing_controls")
    missing_s6 = os.path.join(REPO_ROOT, "_pytmp", "s7_missing_controls_s6")
    os.makedirs(missing_s6, exist_ok=True)
    with pytest.raises(s7.S7Error):
        s7.run_s7(
            _split(("tst2_01",)),
            StubLedger(),
            str(tmp_path),
            evaluator=None,
            bundles={7: object()},
            trained=_stub_trained(),
            s6_root_dir=missing_s6,
            seeds=(7,),
            groups=("A1_B0",),
            task_ids=("tst2_01",),
            budget=96,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_cmte_warm_start_is_sixteen_model_guided_designs(monkeypatch):
    tmp_path = _scratch("s7_warm_start")
    monkeypatch.setattr(s7.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    lookup = s3b.PaidMemoLookup(_synthetic_evaluator, _task("tst2_01"))
    designs, support, labels, provenance = s7.cmte_warm_start(
        _task("tst2_01"), object(), lookup
    )
    assert designs.shape == (16, 4)
    assert len(support) == 5
    assert len(labels) == 5 and all(np.isfinite(value) for value in labels)
    assert len({tuple(np.round(row, 9)) for row in designs}) == 16
    assert provenance["kind"] == "CMTE_GUIDED_WARM_START"
    assert provenance["guided_kind"] == "MODEL_GUIDED_DIVERSE"
    assert lookup.n_bought == 5


def test_the_cmte_warm_start_does_not_need_the_pool_to_be_bought(monkeypatch):
    tmp_path = _scratch("s7_warm_start_cheap")
    monkeypatch.setattr(s7.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    lookup = s3b.PaidMemoLookup(_synthetic_evaluator, _task("tst2_02"))
    s7.cmte_warm_start(_task("tst2_02"), object(), lookup)
    assert lookup.n_bought == 5


def test_an_a1b0_cell_buys_exactly_the_budget(monkeypatch):
    monkeypatch.setattr(s7.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    result, adaptation, bonus = s7.run_a1_cell(
        "A1_B0",
        _task("tst2_03"),
        _synthetic_evaluator,
        object(),
        trained=_stub_trained(),
        seed=7,
        budget=96,
        source_scale=0.01,
    )
    assert result.group == "A1_B0"
    assert len(result.history) == 96
    assert result.best_cl is not None
    assert adaptation["kind"] == "NONE"
    assert bonus is None
    assert result.metadata["score_source"] == "NONE"
    assert (
        result.metadata["adaptation"]["warm_start_provenance"]["guided_kind"]
        == "MODEL_GUIDED_DIVERSE"
    )


def test_an_a1b1_cell_uses_the_cmte_score_and_adapts(monkeypatch):
    monkeypatch.setattr(s7.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    result, adaptation, bonus = s7.run_a1_cell(
        "A1_B1",
        _task("tst2_04"),
        _synthetic_evaluator,
        object(),
        trained=_stub_trained(),
        seed=7,
        budget=96,
        source_scale=0.01,
    )
    assert result.group == "A1_B1"
    assert len(result.history) == 96
    assert adaptation["kind"] == "PAID_SUPPORT_ASCENT"
    assert adaptation["steps"] == 16
    assert bonus is not None and bonus["kind"] == "CONDITIONED_STANDARDISED_SCORE"
    assert result.metadata["score_source"] == "CMTE"
    assert result.metadata["target_adaptation"] is True


def test_the_stage_runs_both_new_cells_and_writes_every_trajectory(monkeypatch):
    root = _scratch("s7_matrix")
    s6_root = _scratch("s7_matrix_s6")
    monkeypatch.setattr(s7.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    _seed_s6_controls(s6_root, task_ids=("tst2_01",), seeds=(7, 19))
    summary = s7.run_s7(
        _split(("tst2_01",)),
        StubLedger({"S7": 4 * 96}),
        root,
        evaluator=None,
        bundles={7: object(), 19: object()},
        trained=_stub_trained(),
        s6_root_dir=s6_root,
        seeds=(7, 19),
        groups=tuple(s7.NEW_GROUPS),
        task_ids=("tst2_01",),
        budget=96,
        require_full_cap=False,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
    )
    assert summary["n_tasks"] == 1
    assert summary["n_rollouts"] == 4
    assert summary["reused_control_trajectories"] == 4
    assert set(summary["group_summary"]) == set(s7.NEW_GROUPS)
    paths = sorted(os.listdir(os.path.join(root, "trajectories")))
    assert paths == [
        "tst2_01__A1_B0__19.json",
        "tst2_01__A1_B0__7.json",
        "tst2_01__A1_B1__19.json",
        "tst2_01__A1_B1__7.json",
    ]
    with open(os.path.join(root, "trajectories", "tst2_01__A1_B0__7.json")) as handle:
        payload = json.load(handle)
    assert payload["stage"] == "S7"
    assert payload["schema"] == s7.SCHEMA
    assert payload["protocol"]["warm_start"] == "CMTE_GUIDED"
    assert payload["protocol"]["repeat_kind"] == "JOINT_MODEL_AND_ROLLOUT_SEED"
    assert payload["protocol"]["control_source"] == s7.CONTROL_SOURCE_GROUP


def test_a_finished_stage_resumes_without_buying_anything_again(monkeypatch):
    root = _scratch("s7_resume")
    s6_root = _scratch("s7_resume_s6")
    monkeypatch.setattr(s7.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    _seed_s6_controls(s6_root, task_ids=("tst2_01",), seeds=(7,))
    kwargs = dict(
        evaluator=None,
        bundles={7: object()},
        trained=_stub_trained(),
        s6_root_dir=s6_root,
        seeds=(7,),
        groups=("A1_B1",),
        task_ids=("tst2_01",),
        budget=96,
        require_full_cap=False,
    )
    split = _split(("tst2_01",))
    first = s7.run_s7(
        split,
        StubLedger({"S7": 96}),
        root,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
        **kwargs
    )
    second = s7.run_s7(
        split,
        StubLedger({"S7": 96}),
        root,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
        **kwargs
    )
    assert first["rows"][0]["best_cl"] == second["rows"][0]["best_cl"]
    assert len(os.listdir(os.path.join(root, "trajectories"))) == 1


def test_the_stage_summary_carries_the_single_executor_disclosure(monkeypatch):
    root = _scratch("s7_disclosure")
    s6_root = _scratch("s7_disclosure_s6")
    monkeypatch.setattr(s7.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    _seed_s6_controls(s6_root, task_ids=("tst2_01",), seeds=(7,))
    summary = s7.run_s7(
        _split(("tst2_01",)),
        StubLedger({"S7": 2 * 96}),
        root,
        evaluator=None,
        bundles={7: object()},
        trained=_stub_trained(),
        s6_root_dir=s6_root,
        seeds=(7,),
        groups=tuple(s7.NEW_GROUPS),
        task_ids=("tst2_01",),
        budget=96,
        require_full_cap=False,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
    )
    assert "not an independent review PASS" in summary["a5_disclosure"]
    assert summary["protocol"]["control_source"] == s7.CONTROL_SOURCE_GROUP


# ---------------------------------------------------------------------------
# the analysis payload
# ---------------------------------------------------------------------------


def test_the_analysis_refuses_a_missing_summary():
    with pytest.raises(s7.S7Error):
        s7.analyse_s7(
            os.path.join(REPO_ROOT, "_pytmp", "s7_missing"),
            os.path.join(REPO_ROOT, "_pytmp", "s7_missing_s6"),
        )


def test_the_analysis_refuses_a_trajectory_from_another_stage(monkeypatch):
    root = _scratch("s7_foreign")
    s6_root = _scratch("s7_foreign_s6")
    monkeypatch.setattr(s7.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    _seed_s6_controls(s6_root, task_ids=("tst2_01",), seeds=(7,))
    s7.run_s7(
        _split(("tst2_01",)),
        StubLedger({"S7": 2 * 96}),
        root,
        evaluator=None,
        bundles={7: object()},
        trained=_stub_trained(),
        s6_root_dir=s6_root,
        seeds=(7,),
        groups=tuple(s7.NEW_GROUPS),
        task_ids=("tst2_01",),
        budget=96,
        require_full_cap=False,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
    )
    path = os.path.join(root, "trajectories", "tst2_01__A1_B0__7.json")
    with open(path) as handle:
        payload = json.load(handle)
    payload["stage"] = "S6"
    with open(path, "w") as handle:
        json.dump(payload, handle)
    with pytest.raises(s7.S7Error):
        s7.analyse_s7(root, s6_root, resamples=200)


def test_the_analysis_classifies_an_ab_matrix_whose_a0_cells_come_from_s6(monkeypatch):
    root = _scratch("s7_analysis")
    s6_root = _scratch("s7_analysis_s6")
    monkeypatch.setattr(s7.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    _seed_s6_controls(s6_root, task_ids=("tst2_01",), seeds=(7, 19))
    summary = s7.run_s7(
        _split(("tst2_01",)),
        StubLedger({"S7": 4 * 96}),
        root,
        evaluator=None,
        bundles={7: object(), 19: object()},
        trained=_stub_trained(),
        s6_root_dir=s6_root,
        seeds=(7, 19),
        groups=tuple(s7.NEW_GROUPS),
        task_ids=("tst2_01",),
        budget=96,
        require_full_cap=False,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
    )
    payload = s7.analyse_s7(
        root,
        s6_root,
        summary,
        resamples=200,
        expected_tasks=1,
        expected_repeats=2,
        budget=96,
        expected_charge=4 * 96,
        frozen_ids=("tst2_01",),
        expected_seeds=(7, 19),
    )
    assert payload["schema"] == "cmte2.s7_analysis.v1"
    assert payload["n_trajectories"] == 4
    assert payload["n_control_trajectories"] == 4
    assert payload["integrity_problems"] == []
    assert payload["decision"]["conclusion"] == "NO_EVIDENCE"
    assert set(payload["contrasts"]["anytime_area"]["blocks"]) == set(s7.S7_LABELS)
    assert set(payload["interaction"]) == {"anytime_area", "best_cl"}
    assert os.path.exists(os.path.join(root, "s7_analysis.json"))


def test_the_analysis_never_lets_the_interaction_enter_the_verdict():
    for label in s7.MAIN_EFFECT_LABELS:
        assert label != "INTERACTION"
    assert len(s7.MAIN_EFFECT_LABELS) == 2
    assert "INTERACTION" in s7.S7_LABELS

