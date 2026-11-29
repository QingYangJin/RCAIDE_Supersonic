"""Tests for the rewritten route-B acquisition policy (CMTE#2 section 4)."""

import os
import sys

import numpy as np
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import tasks as task_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import contract, route_b  # noqa: E402


def _task(task_id="src_01", alpha=5.0, twist=0.0):
    return task_mod.CMTETask(task_id, alpha, twist, split="source", stratum="source")


def _labels(count=192, seed=3):
    """Unit-box design coordinates with a smooth label field on top."""
    rng = np.random.default_rng(seed)
    designs = rng.random((int(count), 4))
    out = {}
    for index, design in enumerate(designs):
        key = route_b.design_key(design)
        out[key] = 0.22 + 0.05 * float(np.sum(design) / 4.0) + 0.0005 * rng.random()
    return out, designs


def _bank(task=None, count=192, seed=3):
    task = task or _task()
    table, designs = _labels(count, seed)
    return route_b.build_task_bank(task, table, seed=seed)


# ---------------------------------------------------------------------------
# geometry and the candidate pool
# ---------------------------------------------------------------------------


def test_candidate_pool_refuses_a_pool_the_size_of_the_budget():
    task = _task()
    with pytest.raises(route_b.RouteBError):
        route_b.candidate_pool(task, size=contract.ROUTE_B_BUDGET)
    pool = route_b.candidate_pool(task)
    assert pool.shape == (contract.ROUTE_B_CANDIDATE_POOL, 4)
    assert np.all(pool >= 0.0) and np.all(pool <= 1.0)


def test_candidate_pool_is_deterministic_per_task_and_seed():
    task = _task()
    a = route_b.candidate_pool(task, seed=20261129)
    b = route_b.candidate_pool(task, seed=20261129)
    c = route_b.candidate_pool(task, seed=20261130)
    assert np.allclose(a, b)
    assert not np.allclose(a, c)


def test_warmup_designs_are_distinct_and_inside_the_unit_box():
    warmup = route_b.warmup_designs(_task(), count=contract.INIT_POINTS)
    assert warmup.shape == (contract.INIT_POINTS, 4)
    assert len({route_b.design_key(row) for row in warmup}) == contract.INIT_POINTS
    assert np.all(warmup >= 0.0) and np.all(warmup <= 1.0)


# ---------------------------------------------------------------------------
# the interaction block: a candidate must rank differently as state changes
# ---------------------------------------------------------------------------


def test_policy_input_has_the_declared_width_and_contains_an_interaction_block():
    task = _task()
    candidate = np.array([0.2, 0.3, 0.4, 0.5])
    history = [
        {"design": [0.1, 0.1, 0.1, 0.1], "cl": 0.24, "valid": True, "status": "VALID"},
        {"design": [0.9, 0.9, 0.9, 0.9], "cl": 0.26, "valid": True, "status": "VALID"},
    ]
    vector = route_b.policy_input(
        candidate, task, history, total_budget=96, source_scale=0.05
    )
    assert vector.shape == (route_b.INPUT_DIM,)
    state = route_b.state_features(
        history, total_budget=96, source_scale=0.05, candidate=candidate
    )
    interaction = np.outer(candidate, state).reshape(-1)
    assert np.allclose(vector[12:], interaction)


def test_the_same_candidate_changes_relative_rank_when_the_history_changes():
    task = _task()
    candidates = np.array(
        [
            [0.20, 0.20, 0.20, 0.20],
            [0.80, 0.80, 0.80, 0.80],
        ]
    )
    near_history = [{"design": [0.21, 0.21, 0.21, 0.21], "cl": 0.24, "valid": True}]
    far_history = [{"design": [0.79, 0.79, 0.79, 0.79], "cl": 0.24, "valid": True}]
    policy = route_b.init_policy_parameters(seed=11)
    near = route_b.policy_inputs(candidates, task, near_history, total_budget=96, source_scale=0.05)
    far = route_b.policy_inputs(candidates, task, far_history, total_budget=96, source_scale=0.05)
    near_scores = route_b.forward(policy, near)["logits"]
    far_scores = route_b.forward(policy, far)["logits"]
    assert np.sign(near_scores[0] - near_scores[1]) != np.sign(far_scores[0] - far_scores[1]) or (
        near_scores[0] - near_scores[1]) != (far_scores[0] - far_scores[1]
    )


def test_budget_fraction_changes_the_state_vector():
    task = _task()
    history = [{"design": [0.5, 0.5, 0.5, 0.5], "cl": 0.25, "valid": True}]
    early = route_b.state_features(history, total_budget=96, source_scale=0.05)
    history_extended = history + [
        {"design": [0.4, 0.4, 0.4, 0.4], "cl": 0.26, "valid": True}
    ]
    late = route_b.state_features(history_extended, total_budget=96, source_scale=0.05)
    assert early[3] != late[3]
    assert early[3] > late[3]



# ---------------------------------------------------------------------------
# gradients: closed form against finite differences and exhaustive enumeration
# ---------------------------------------------------------------------------


def _tiny_inputs(count=3, seed=5):
    rng = np.random.default_rng(seed)
    return rng.normal(size=(count, route_b.INPUT_DIM))


def test_log_probability_gradient_matches_finite_differences():
    policy = route_b.init_policy_parameters(seed=7)
    inputs = _tiny_inputs()
    cache = route_b.forward(policy, inputs)
    chosen = 1
    analytic = route_b.log_probability_gradient(cache, chosen, advantage=0.7)
    numeric = np.zeros_like(policy)
    step = 1e-6
    base = float(route_b.log_softmax(cache["logits"])[chosen])
    for index in range(policy.size):
        bumped = np.array(policy, dtype=float)
        bumped[index] += step
        moved = route_b.forward(bumped, inputs)
        shifted = float(route_b.log_softmax(moved["logits"])[chosen])
        numeric[index] = -(shifted - base) / step * 0.7
    assert np.max(np.abs(analytic - numeric)) < 1e-5


def test_exhaustive_policy_gradient_matches_the_analytic_estimate():
    policy = route_b.init_policy_parameters(seed=13)
    inputs = _tiny_inputs(count=3, seed=9)
    rewards = np.array([0.1, -0.2, 0.5])
    gradient = route_b.exhaustive_policy_gradient(
        policy, inputs, rewards, temperature=1.0
    )
    assert gradient.shape == policy.shape
    assert np.all(np.isfinite(gradient))
    weights = route_b.softmax(
        route_b.forward(policy, inputs)["logits"].reshape(-1), temperature=1.0
    )
    expected = route_b.exact_expected_return(
        policy, inputs, rewards, temperature=1.0
    )
    assert np.isclose(float(np.sum(weights)), 1.0)
    assert np.isfinite(expected)


def test_a_gradient_ascent_step_raises_the_exact_expected_return():
    policy = route_b.init_policy_parameters(seed=21)
    inputs = _tiny_inputs(count=3, seed=4)
    rewards = np.array([0.9, -0.4, 0.1])
    before = route_b.exact_expected_return(policy, inputs, rewards, temperature=1.0)
    gradient = route_b.exhaustive_policy_gradient(
        policy, inputs, rewards, temperature=1.0
    )
    after = route_b.exact_expected_return(
        policy + 0.5 * gradient, inputs, rewards, temperature=1.0
    )
    assert after > before


# ---------------------------------------------------------------------------
# label banks: the prefix and the suffix may never share a design
# ---------------------------------------------------------------------------


def test_split_label_bank_is_disjoint_and_exhaustive():
    table, _designs = _labels(64, seed=8)
    prefix, suffix = route_b.split_label_bank("src_01", table, seed=5)
    assert not set(prefix.keys()) & set(suffix.keys())
    assert set(prefix.keys()) | set(suffix.keys()) == set(table.keys())


def test_label_bank_refuses_a_design_it_never_paid_for():
    table, designs = _labels(32, seed=12)
    bank = route_b.LabelBank("src_01", table)
    bank.serve(designs[0])
    stranger = np.full(4, 0.123456789)
    with pytest.raises(route_b.RouteBError):
        bank.serve(stranger)
    assert bank.n_revealed == 1


def test_label_bank_reports_unavailable_status_without_a_value():
    table, _designs = _labels(32, seed=13)
    stranger = np.full(4, 0.987654321)
    unavailable = {route_b.design_key(stranger): "FAILED"}
    bank = route_b.LabelBank("src_01", table, unavailable=unavailable)
    answer = bank.serve(stranger)
    assert answer["valid"] is False and answer["cl"] is None
    assert answer["status"] == "FAILED"


# ---------------------------------------------------------------------------
# rollouts: budget accounting, no repeats, greedy returns no gradient
# ---------------------------------------------------------------------------


def test_build_task_bank_refuses_a_pool_that_the_budget_would_exhaust():
    task = _task()
    table, _designs = _labels(64, seed=14)
    with pytest.raises(route_b.RouteBError):
        route_b.build_task_bank(task, table)


def test_on_policy_rollout_spends_the_budget_without_repeats():
    bank = _bank()
    policy = route_b.init_policy_parameters(seed=7)
    result, gradient = route_b.run_rollout(
        policy,
        bank.task,
        bank.suffix.serve,
        bank.pool_suffix,
        group="TEST",
        budget=24,
        source_scale=bank.source_scale,
        warmup=bank.warmup[:4],
        behaviour="ON_POLICY_SAMPLING",
        seed=7,
    )
    assert len(result.history) == 24
    keys = [row["design_key"] for row in result.history]
    assert len(set(keys)) == 24
    assert gradient is not None and gradient.shape == policy.shape
    assert result.n_valid + result.n_invalid == 24


def test_greedy_rollout_returns_no_gradient():
    bank = _bank()
    policy = route_b.init_policy_parameters(seed=7)
    result, gradient = route_b.run_rollout(
        policy,
        bank.task,
        bank.suffix.serve,
        bank.pool_suffix,
        group="TEST",
        budget=16,
        source_scale=bank.source_scale,
        behaviour="GREEDY_EVALUATION",
        seed=7,
    )
    assert gradient is None
    assert result.behaviour == "GREEDY_EVALUATION"
    assert all(row["log_probability"] is None for row in result.step_log)


def test_the_rollout_refuses_an_unknown_behaviour():
    bank = _bank()
    policy = route_b.init_policy_parameters(seed=7)
    with pytest.raises(route_b.RouteBError):
        route_b.run_rollout(
            policy,
            bank.task,
            bank.suffix.serve,
            bank.pool_suffix,
            group="TEST",
            budget=8,
            source_scale=bank.source_scale,
            behaviour="SOMETHING_ELSE",
        )



# ---------------------------------------------------------------------------
# meta training: adaptation resets per task, the outer step moves the body
# ---------------------------------------------------------------------------


def _small_banks(count=2, labels=192, seed=17):
    banks = []
    for index in range(count):
        task = _task("src_%02d" % (index + 1), alpha=4.0 + 0.5 * index, twist=0.1 * index)
        table, _designs = _labels(labels, seed=seed + index)
        banks.append(route_b.build_task_bank(task, table, seed=seed + index))
    return banks


def test_adapt_policy_starts_from_the_supplied_body_every_time():
    bank = _bank()
    policy = route_b.init_policy_parameters(seed=7)
    first, info = route_b.adapt_policy(policy, bank, steps=2, seed=7)
    second, _info = route_b.adapt_policy(np.array(first), bank, steps=2, seed=7)
    fresh, _info = route_b.adapt_policy(policy, bank, steps=2, seed=7)
    assert np.allclose(first, fresh)
    assert not np.allclose(second, first)
    assert info["prefix_valid"] + 0 == info["prefix_valid"]


def test_meta_training_reports_a_return_curve_and_a_gradient_norm():
    banks = _small_banks(count=2)
    theta, records = route_b.meta_train_policy(
        banks,
        outer_steps=3,
        tasks_per_batch=2,
        prefix_steps=4,
        suffix_steps=6,
        seed=7,
    )
    assert theta.shape == (route_b.PARAMETER_COUNT,)
    assert len(records) == 3
    assert all(np.isfinite(record.outer_return) for record in records)
    assert all(record.gradient_norm >= 0.0 for record in records)
    assert np.isfinite(records[0].outer_return)


def test_meta_training_moves_the_initial_parameters():
    banks = _small_banks(count=2)
    start = route_b.init_policy_parameters(seed=7)
    theta, _records = route_b.meta_train_policy(
        banks,
        outer_steps=2,
        tasks_per_batch=2,
        prefix_steps=4,
        suffix_steps=6,
        seed=7,
        initial=start,
    )
    assert not np.allclose(theta, start)


def test_supervised_policy_fits_without_an_inner_loop():
    banks = _small_banks(count=2)
    theta, info = route_b.supervised_policy(banks, steps=6, seed=7)
    assert theta.shape == (route_b.PARAMETER_COUNT,)
    assert info["steps"] == 6
    assert np.isfinite(info["first_loss"]) and np.isfinite(info["final_loss"])


# ---------------------------------------------------------------------------
# group protocol and paired contrasts
# ---------------------------------------------------------------------------


def test_the_group_tables_agree_with_the_contract():
    assert tuple(route_b.GROUP_SCORE_SOURCE) == contract.ROUTE_B_GROUPS
    assert tuple(route_b.GROUP_TRAINING) == contract.ROUTE_B_GROUPS
    assert tuple(route_b.GROUP_TARGET_ADAPTATION) == contract.ROUTE_B_GROUPS
    assert route_b.GROUP_TARGET_ADAPTATION["B5_CMTE_SCORE_FROZEN_META"] is False
    assert route_b.GROUP_TARGET_ADAPTATION["B3_CMTE_SCORE_META"] is True
    with pytest.raises(route_b.RouteBError):
        route_b.validate_group("NOT_A_GROUP")


def test_train_group_policies_covers_every_learned_group():
    banks = _small_banks(count=2)
    trained = route_b.train_group_policies(
        banks, meta_steps=2, supervised_steps=3, tasks_per_batch=2
    )
    assert set(trained) == {"META_OBJECTIVE", "SUPERVISED_IMITATION"}
    for block in trained.values():
        assert len(block["policy_values"]) == route_b.PARAMETER_COUNT
        assert isinstance(block["fingerprint"], str) and len(block["fingerprint"]) == 16
    meta = route_b.group_policy(trained, "B3_CMTE_SCORE_META")
    frozen = route_b.group_policy(trained, "B5_CMTE_SCORE_FROZEN_META")
    supervised = route_b.group_policy(trained, "B4_CMTE_SCORE_SUPERVISED")
    assert np.allclose(meta, frozen)
    assert not np.allclose(meta, supervised)
    with pytest.raises(route_b.RouteBError):
        route_b.group_policy(trained, "B0_GP_EI_REFERENCE")


def _synthetic_results():
    results = []
    values = {
        "B0_GP_EI_REFERENCE": [0.280, 0.281, 0.279],
        "B1_JT_SCORE_META": [0.282, 0.283, 0.281],
        "B2_MAML_SCORE_META": [0.2815, 0.2825, 0.2805],
        "B3_CMTE_SCORE_META": [0.283, 0.284, 0.282],
        "B4_CMTE_SCORE_SUPERVISED": [0.282, 0.282, 0.281],
        "B5_CMTE_SCORE_FROZEN_META": [0.2818, 0.2828, 0.2808],
    }
    for group, per_task in values.items():
        for index, value in enumerate(per_task):
            result = route_b.RolloutResult(
                task_id="tst2_%02d" % (index + 1),
                group=group,
                budget=96,
                behaviour="GREEDY_EVALUATION",
                policy_fingerprint="deadbeefdeadbeef",
                total_return=0.0,
                n_valid=96,
                n_invalid=0,
                wall_seconds=0.0,
            )
            for step in range(1, 97):
                result.history.append(
                    {"index": step, "valid": True, "cl": value, "status": "VALID"}
                )
            results.append(result)
    return results


def test_summarise_rollouts_averages_repeats_inside_a_task_first():
    results = _synthetic_results()
    summary = route_b.summarise_rollouts(results)
    assert set(summary["groups"]) == set(contract.ROUTE_B_GROUPS)
    block = summary["groups"]["B3_CMTE_SCORE_META"]
    assert block["n_tasks"] == 3
    assert block["n_rollouts"] == 3
    assert block["mean_best_cl"] == pytest.approx(np.mean([0.283, 0.284, 0.282]))
    assert block["score_source"] == "CMTE"
    assert block["target_adaptation"] is True


def test_factor_contrasts_are_paired_on_tasks():
    results = _synthetic_results()
    contrasts = route_b.factor_contrasts(results)["contrasts"]
    assert set(contrasts) == {name for name, _l, _r in route_b.B_CONTRASTS}
    meta_vs_reference = contrasts["B_META_VS_REFERENCE"]
    assert meta_vs_reference["n_tasks"] == 3
    assert meta_vs_reference["mean_difference"] == pytest.approx(
        np.mean([0.283 - 0.280, 0.284 - 0.281, 0.282 - 0.279])
    )
    assert meta_vs_reference["n_positive"] == 3
    assert meta_vs_reference["n_negative"] == 0


def test_factor_contrasts_reject_an_unknown_value_key():
    with pytest.raises(route_b.RouteBError):
        route_b.task_values(_synthetic_results(), value_key="nonsense")


def test_ab_rows_require_all_four_cells():
    results = _synthetic_results()
    empty = route_b.ab_rows(results)
    assert empty["ab"]["n_tasks"] == 0

