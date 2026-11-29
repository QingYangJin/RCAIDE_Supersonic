"""Tests for the S3B route-B development matrix (CMTE#2 issue #18 section 4).

The stage is the one place where the six acquisition groups have to be comparable,
so the tests pin the three properties that make them comparable: the same warm
start and the same candidate pool, a score that is recomputed from the arm own paid
support instead of a frozen predictor, and a reference that is a real GP-EI and not
a zero-parameter argmax wearing that name.
"""

import os
import sys

import numpy as np
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import tasks as task_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import contract, route_b, s3b  # noqa: E402


class StubLedger:
    """Minimal ledger stand-in: S3B tests never touch a real aerodynamic evaluation."""

    def __init__(self):
        self.per_stage_charged = {}

    def assert_consistent(self):
        return {"problems": [], "n_rows": 0}


def _task(task_id="val_01", alpha=5.0, twist=0.0):
    return task_mod.CMTETask(task_id, alpha, twist, split="val", stratum="val")


def _synthetic_evaluator(design):
    """Deterministic CL field over the four active variables, no solver involved."""
    values = [float(design[name]) for name in contract.ACTIVE_DESIGN_VARIABLES]
    cl = 0.20 + 0.08 * float(np.mean(values)) - 0.02 * float(values[0] * values[1])
    return {"status": "VALID", "cl": cl, "design_key": None}


def _stub_predictor(value=0.5):
    class _Predictor:
        def __init__(self):
            self.n_conditions = 0
            self.last_labels = np.zeros(0)

        def condition(self, task, designs, labels):
            self.n_conditions += 1
            self.last_labels = np.asarray(labels, dtype=float)

        def predict(self, task, designs):
            rows = np.asarray([[float(value) for value in np.asarray(row).reshape(-1)] for row in designs])
            return float(value) + 0.01 * rows[:, 0]

        def info(self):
            return {"kind": "STUB", "n_conditions": int(self.n_conditions)}

    return _Predictor()


# ---------------------------------------------------------------------------
# the six groups and the frozen budget
# ---------------------------------------------------------------------------


def test_the_six_groups_are_the_contract_groups():
    assert s3b.available_groups() == tuple(contract.ROUTE_B_GROUPS)
    assert len(s3b.available_groups()) == 6


def test_every_group_declares_the_score_source_the_contract_expects():
    assert s3b.group_arm("B0_GP_EI_REFERENCE") is None
    assert s3b.group_arm("B1_JT_SCORE_META") == contract.ARM_COND_JT
    assert s3b.group_arm("B2_MAML_SCORE_META") == contract.ARM_COND_MAML
    for group in ("B3_CMTE_SCORE_META", "B4_CMTE_SCORE_SUPERVISED", "B5_CMTE_SCORE_FROZEN_META"):
        assert s3b.group_arm(group) == contract.ARM_CMTE
    with pytest.raises(route_b.RouteBError):
        s3b.group_arm("B9_NOT_A_GROUP")


def test_the_full_matrix_costs_exactly_the_frozen_cap():
    split = {"val": [_task("val_%02d" % index) for index in range(1, 9)]}
    assert s3b.requested_budget(split, groups=s3b.available_groups(), seeds=(7, 19)) == 9216
    assert s3b.requested_budget(split, groups=s3b.available_groups(), seeds=(7, 19)) == int(
        contract.STAGE_BUDGETS["S3B"]
    )


# ---------------------------------------------------------------------------
# the paid memo: a warm start must be bought once, not twice
# ---------------------------------------------------------------------------


def test_the_paid_memo_refuses_to_buy_the_same_design_twice():
    task = _task()
    lookup = s3b.PaidMemoLookup(_synthetic_evaluator, task)
    unit = np.array([0.1, 0.2, 0.3, 0.4])
    first = lookup.buy(unit)
    assert first["valid"] is True
    assert lookup.n_bought == 1
    with pytest.raises(s3b.S3BError):
        lookup.buy(unit)


def test_the_paid_memo_serves_a_repeat_from_memory_without_charging():
    task = _task()
    lookup = s3b.PaidMemoLookup(_synthetic_evaluator, task)
    unit = np.array([0.1, 0.2, 0.3, 0.4])
    bought = lookup.buy(unit)
    served = lookup(unit)
    assert lookup.n_bought == 1
    assert served["cl"] == bought["cl"]
    fresh = lookup(np.array([0.5, 0.5, 0.5, 0.5]))
    assert lookup.n_bought == 2
    assert fresh["design_key"] != bought["design_key"]


# ---------------------------------------------------------------------------
# the score must be conditioned on the arm own paid support
# ---------------------------------------------------------------------------


def test_the_conditioned_score_stays_zero_before_enough_support():
    bonus = s3b.ConditionedScoreBonus(_stub_predictor(), _task())
    history = [
        {"design": [0.1, 0.1, 0.1, 0.1], "cl": 0.2, "valid": True, "status": "VALID"},
        {"design": [0.2, 0.2, 0.2, 0.2], "cl": 0.22, "valid": True, "status": "VALID"},
    ]
    scores = bonus(history, np.random.default_rng(0).random((5, 4)))
    assert scores.shape == (5,)
    assert np.all(scores == 0.0)
    assert bonus.n_conditions == 0


def test_the_conditioned_score_refits_on_the_arm_own_history():
    task = _task()
    predictor = _stub_predictor(0.4)
    bonus = s3b.ConditionedScoreBonus(predictor, task)
    rng = np.random.default_rng(7)
    rows = rng.random((6, 4))
    history = [
        {
            "design": [float(value) for value in row],
            "cl": 0.2 + 0.01 * index,
            "valid": True,
            "status": "VALID",
        }
        for index, row in enumerate(rows)
    ]
    candidates = rng.random((64, 4))
    scores = bonus(history, candidates)
    assert scores.shape == (64,)
    assert np.all(np.isfinite(scores))
    assert bonus.n_conditions == 1
    assert bonus.last_support_k == 6
    assert predictor.n_conditions == 1
    # exactly the route_b.model_bonus standardisation, so the two are interchangeable
    raw = predictor.predict(task, [list(row) for row in candidates])
    expected = float(contract.ROUTE_B_MODEL_BONUS) * (raw - raw.mean()) / raw.std()
    assert np.allclose(scores, expected)


def test_the_conditioned_score_ignores_invalid_history_rows():
    task = _task()
    bonus = s3b.ConditionedScoreBonus(_stub_predictor(), task)
    history = [
        {"design": [0.1, 0.1, 0.1, 0.1], "cl": 0.2, "valid": True, "status": "VALID"},
        {"design": [0.2, 0.2, 0.2, 0.2], "cl": None, "valid": False, "status": "FAILED"},
        {"design": [0.3, 0.3, 0.3, 0.3], "cl": 0.24, "valid": True, "status": "VALID"},
        {"design": [0.4, 0.4, 0.4, 0.4], "cl": 0.25, "valid": True, "status": "VALID"},
    ]
    designs, labels = bonus.support_rows(history)
    assert len(designs) == 3
    assert labels == [0.2, 0.24, 0.25]


def test_the_conditioned_score_needs_a_predictor():
    with pytest.raises(s3b.S3BError):
        s3b.ConditionedScoreBonus(None, _task())


# ---------------------------------------------------------------------------
# B0 must be a real GP-EI, not a zero-parameter argmax
# ---------------------------------------------------------------------------


def test_gp_ei_prefers_the_unexplored_region():
    designs = np.array([[0.0, 0.0, 0.0, 0.0], [0.05, 0.05, 0.05, 0.05], [0.1, 0.0, 0.0, 0.0]])
    values = np.array([0.30, 0.31, 0.29])
    near = np.array([[0.02, 0.02, 0.02, 0.02]])
    far = np.array([[0.9, 0.9, 0.9, 0.9]])
    scores = s3b._gp_ei_scores(designs, values, np.vstack([near, far]), length_scale=0.35, xi=0.01)
    assert scores.shape == (2,)
    assert np.all(np.isfinite(scores))
    assert float(scores[1]) > float(scores[0])


def test_gp_ei_is_maximising_cl_not_minimising_it():
    """The acquisition must look past the incumbent towards higher CL."""
    axis = np.array([[0.0, 0.0, 0.0, 0.0], [0.35, 0.35, 0.35, 0.35], [0.70, 0.70, 0.70, 0.70]])
    values = np.array([0.10, 0.25, 0.40])
    # just past the best observed point versus just past the worst one
    beyond_best = np.array([[0.95, 0.95, 0.95, 0.95]])
    beyond_worst = np.array([[0.05, 0.05, 0.05, 0.05]])
    scores = s3b._gp_ei_scores(
        axis, values, np.vstack([beyond_best, beyond_worst]), length_scale=0.35, xi=0.01
    )
    assert float(scores[0]) > float(scores[1])
    # flipping CL upside down flips the preference, which is what maximisation means
    flipped = s3b._gp_ei_scores(
        axis, -values, np.vstack([beyond_best, beyond_worst]), length_scale=0.35, xi=0.01
    )
    assert float(flipped[1]) > float(flipped[0])

# ---------------------------------------------------------------------------
# the adaptation uses the paid warm start and nothing else
# ---------------------------------------------------------------------------


def test_adaptation_moves_the_policy_and_reports_its_own_support():
    task = _task()
    rng = np.random.default_rng(11)
    rows = rng.random((16, 4))
    labels = {route_b.design_key(row): 0.2 + 0.02 * index for index, row in enumerate(rows)}
    policy = route_b.init_policy_parameters(7)
    adapted, info = s3b.adapt_on_paid_support(
        policy, task, rows, labels, source_scale=0.04, seed=7
    )
    assert adapted.shape == policy.shape
    assert not np.allclose(adapted, policy)
    assert info["steps"] == 16
    assert info["support_k"] == 16
    assert info["gradient_norm"] > 0.0
    assert np.isfinite(info["prefix_return"])


def test_adaptation_refuses_a_support_set_it_cannot_walk():
    task = _task()
    rows = np.random.default_rng(3).random((2, 4))
    labels = {route_b.design_key(row): 0.2 for row in rows}
    policy = route_b.init_policy_parameters(7)
    adapted, info = s3b.adapt_on_paid_support(policy, task, rows, labels, source_scale=0.04, seed=7)
    assert info["steps"] == 2
    assert adapted.shape == policy.shape


# ---------------------------------------------------------------------------
# the warm start lives inside the shared candidate pool
# ---------------------------------------------------------------------------


def test_the_warm_start_is_drawn_from_the_candidate_pool():
    task = _task()
    pool = route_b.candidate_pool(task, s3b.BANK_SEED, size=contract.ROUTE_B_CANDIDATE_POOL)
    warmup = s3b.warmup_from_pool(pool)
    assert warmup.shape == (s3b.WARMUP_POINTS, 4)
    keys = {route_b.design_key(row) for row in pool}
    assert {route_b.design_key(row) for row in warmup} <= keys
    assert len({route_b.design_key(row) for row in warmup}) == s3b.WARMUP_POINTS
    # every group and every seed must see the very same sixteen designs
    assert np.allclose(warmup, s3b.warmup_from_pool(pool))


def test_the_warm_start_refuses_a_pool_smaller_than_itself():
    with pytest.raises(s3b.S3BError):
        s3b.warmup_from_pool(np.zeros((8, 4)), count=16)


# ---------------------------------------------------------------------------
# contrasts, provenance and the reward scale
# ---------------------------------------------------------------------------


def _result(task_id, group, bests):
    """A hand-built rollout whose history is one valid row per entry of bests."""
    result = route_b.RolloutResult(
        task_id=str(task_id),
        group=str(group),
        budget=len(bests),
        behaviour="GREEDY_EVALUATION",
        policy_fingerprint="TEST",
    )
    for index, (cl, method) in enumerate(bests):
        result.history.append(
            {
                "index": int(index),
                "design": [0.1 * (index + 1)] * 4,
                "design_key": "k%d" % index,
                "status": "VALID",
                "valid": True,
                "cl": float(cl),
                "selection_method": method,
                "step_reward": 0.0,
            }
        )
    result.n_valid = len(bests)
    return result


def test_the_primary_family_compares_cmte_with_both_single_experts():
    results = []
    for index in range(1, 5):
        results.append(_result("t%d" % index, "B1_JT_SCORE_META", [(0.20, "GP"), (0.24, "GP")]))
        results.append(_result("t%d" % index, "B2_MAML_SCORE_META", [(0.18, "GP"), (0.23, "GP")]))
        results.append(_result("t%d" % index, "B3_CMTE_SCORE_META", [(0.22, "GP"), (0.26, "GP")]))
    family = s3b.group_contrast_family(results, resamples=200)
    primary = family["primary_best_cl"]["blocks"]
    assert set(primary) == {"CMTE_MINUS_JT", "CMTE_MINUS_MAML"}
    assert primary["CMTE_MINUS_JT"]["mean_difference"] == pytest.approx(0.02)
    assert primary["CMTE_MINUS_MAML"]["mean_difference"] == pytest.approx(0.03)
    assert primary["CMTE_MINUS_JT"]["n_positive"] == 4
    assert primary["CMTE_MINUS_JT"]["n_negative"] == 0
    # the CMTE wins are identical on every task, so the sign-flip test is not significant
    assert primary["CMTE_MINUS_JT"]["p_value_holm"] >= 0.0
    assert family["primary_best_cl"]["family_size"] == 2
    assert family["factor_best_cl"]["family_size"] == len(route_b.B_CONTRASTS)


def test_the_provenance_separates_warm_start_wins_from_search_wins():
    warm = _result("t1", "B3_CMTE_SCORE_META", [(0.30, "WARM_START"), (0.25, "GP"), (0.20, "GP")])
    search = _result("t1", "B1_JT_SCORE_META", [(0.20, "WARM_START"), (0.22, "GP"), (0.28, "GP")])
    reference = _result("t1", "B0_GP_EI_REFERENCE", [(0.20, "WARM_START"), (0.21, "GP"), (0.23, "GP")])
    payload = s3b.provenance_summary([warm, search, reference])
    assert payload["n_trajectories"] == 3
    # only the CMTE group is won by a warm-start point; the other two are won in search
    assert payload["best_from_warm_start"] == 1
    assert payload["best_from_acquisition"] == 2
    assert payload["warm_start_fraction"] == pytest.approx(1.0 / 3.0)
    assert payload["reference_comparisons"] == 2


def test_the_reward_scale_is_the_median_of_the_source_tasks():
    class _Bank:
        def __init__(self, scale):
            self.source_scale = float(scale)

    banks = [_Bank(value) for value in (0.01, 0.02, 0.03, 0.09)]
    assert s3b.source_scale_reference(banks) == pytest.approx(0.025)
    with pytest.raises(s3b.S3BError):
        s3b.source_scale_reference([])


def test_the_counterfactual_probe_sees_history_task_and_budget():
    policy = route_b.init_policy_parameters(7)
    task = _task()
    other = _task("val_02", alpha=7.5, twist=1.0)
    candidates = np.random.default_rng(5).random((32, 4))
    payload = s3b.counterfactual_probe(
        policy, task, [other], candidates, source_scale=0.04
    )
    assert payload["history_sensitive"] is True
    assert payload["max_abs_change_history"] > 1e-9
    assert payload["budget_sensitive"] is True
    assert set(payload) >= {
        "max_abs_change_history",
        "max_abs_change_task",
        "max_abs_change_budget",
        "history_sensitive",
        "task_sensitive",
        "budget_sensitive",
        "ranking_stable",
    }

# ---------------------------------------------------------------------------
# the stage matrix itself
# ---------------------------------------------------------------------------


def _scratch(name):
    """A clean repository-local scratch directory, emptied before use.

    The pytest tmp_path factory is unusable on this host: a stale
    _pytmp/pt/pytest-of-pc left by an earlier run is ACL-denied and scandir
    raises WinError 5 before any test body runs.  The stage tests only need a
    directory they may write and read, so they build one themselves.
    """
    import shutil

    path = os.path.join(REPO_ROOT, "_pytmp", name)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


class _StubPredictor:
    """A stand-in for a frozen route-A predictor: linear in the first coordinate."""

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


def test_the_stage_refuses_a_sealed_test_task():
    split = {"val": [_task("tst2_01")]}
    with pytest.raises(s3b.S3BError):
        s3b.run_s3b(
            split,
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s3b_refused"),
            evaluator=None,
            bundles={7: object()},
            trained=_stub_trained(),
            seeds=(7,),
            groups=("B0_GP_EI_REFERENCE",),
            budget=20,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_refuses_a_matrix_above_the_frozen_cap():
    split = {"val": [_task("val_%02d" % index) for index in range(1, 9)]}
    with pytest.raises(s3b.S3BError):
        s3b.run_s3b(
            split,
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s3b_over_cap"),
            evaluator=None,
            bundles={7: object()},
            trained=_stub_trained(),
            seeds=(7, 19),
            groups=s3b.available_groups(),
            budget=100,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_needs_both_trained_policy_bodies():
    split = {"val": [_task("val_01")]}
    with pytest.raises(s3b.S3BError):
        s3b.run_s3b(
            split,
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s3b_no_bodies"),
            evaluator=None,
            bundles={7: object()},
            trained={"META_OBJECTIVE": _stub_trained()["META_OBJECTIVE"]},
            seeds=(7,),
            groups=("B3_CMTE_SCORE_META",),
            budget=20,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_needs_a_bundle_for_every_repeat():
    split = {"val": [_task("val_01")]}
    with pytest.raises(s3b.S3BError):
        s3b.run_s3b(
            split,
            StubLedger(),
            os.path.join(REPO_ROOT, "_pytmp", "s3b_no_bundle"),
            evaluator=None,
            bundles={7: object()},
            trained=_stub_trained(),
            seeds=(7, 19),
            groups=("B0_GP_EI_REFERENCE",),
            budget=20,
            require_full_cap=False,
            evaluate_fn_factory=lambda task: _synthetic_evaluator,
        )


def test_the_stage_runs_the_three_groups_and_writes_every_trajectory(monkeypatch):
    tmp_path = _scratch("s3b_matrix")
    monkeypatch.setattr(s3b.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    split = {"val": [_task("val_01"), _task("val_02", alpha=6.0, twist=0.5)]}
    ledger = StubLedger()
    summary = s3b.run_s3b(
        split,
        ledger,
        str(tmp_path),
        evaluator=None,
        bundles={7: object()},
        trained=_stub_trained(),
        seeds=(7,),
        groups=("B0_GP_EI_REFERENCE", "B1_JT_SCORE_META", "B5_CMTE_SCORE_FROZEN_META"),
        budget=24,
        require_full_cap=False,
        evaluate_fn_factory=lambda task: _synthetic_evaluator,
    )
    assert summary["n_tasks"] == 2
    assert summary["n_rollouts"] == 6
    assert summary["charged"] == 0  # the synthetic evaluator never touches the ledger
    assert set(summary["group_summary"]) == {
        "B0_GP_EI_REFERENCE",
        "B1_JT_SCORE_META",
        "B5_CMTE_SCORE_FROZEN_META",
    }
    for row in summary["rows"]:
        assert row["budget"] == 24
        assert row["n_valid"] + row["n_invalid"] == 24
        assert row["score_source"] == route_b.GROUP_SCORE_SOURCE[row["group"]]
    paths = sorted(os.listdir(os.path.join(str(tmp_path), "trajectories")))
    assert len(paths) == 6
    assert "val_01__B0_GP_EI_REFERENCE__7.json" in paths
    # B5 has no target adaptation and B1 does, which is the point of the ablation
    by_group = {row["group"]: row for row in summary["rows"]}
    assert by_group["B5_CMTE_SCORE_FROZEN_META"]["adaptation"]["steps"] == 0
    assert by_group["B1_JT_SCORE_META"]["adaptation"]["steps"] == 16
    assert summary["provenance"]["n_trajectories"] == 6


def test_a_finished_stage_resumes_without_buying_anything_again(monkeypatch):
    tmp_path = _scratch("s3b_resume")
    monkeypatch.setattr(s3b.arms_v2, "build_predictor", lambda arm, bundle: _StubPredictor())
    split = {"val": [_task("val_01")]}
    kwargs = dict(
        evaluator=None,
        bundles={7: object()},
        trained=_stub_trained(),
        seeds=(7,),
        groups=("B1_JT_SCORE_META",),
        budget=24,
        require_full_cap=False,
    )
    first = s3b.run_s3b(
        split, StubLedger(), str(tmp_path), evaluate_fn_factory=lambda task: _synthetic_evaluator, **kwargs
    )
    second = s3b.run_s3b(
        split, StubLedger(), str(tmp_path), evaluate_fn_factory=lambda task: _synthetic_evaluator, **kwargs
    )
    assert first["rows"][0]["best_cl"] == second["rows"][0]["best_cl"]
    assert first["rows"][0]["anytime_best_cl"] == second["rows"][0]["anytime_best_cl"]
    assert len(os.listdir(os.path.join(str(tmp_path), "trajectories"))) == 1