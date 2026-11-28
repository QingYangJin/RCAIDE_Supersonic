"""Route-B tests: reward shape, prefix/suffix isolation, group wiring, budget."""

from __future__ import annotations

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import contract, route_b, tasks as task_mod


def _task():
    return task_mod.build_split()["source"][1]


class _Bank:
    """Offline design bank: a lookup, never a solver call."""

    def __init__(self, task):
        self.task = task
        self.lookups = 0

    def __call__(self, design):
        self.lookups += 1
        unit = np.asarray(
            [
                (design[name] - contract.DESIGN_BOUNDS[name][0])
                / (contract.DESIGN_BOUNDS[name][1] - contract.DESIGN_BOUNDS[name][0])
                for name in contract.ACTIVE_DESIGN_VARIABLES
            ],
            dtype=float,
        )
        cl = 0.42 + 0.10 * float(unit[0]) + 0.06 * float(unit[2]) - 0.05 * float(np.sum((unit - 0.7) ** 2))
        return {"status": contract.STATUS_VALID, "cl": cl, "design": dict(design)}


def test_reward_weights_improvement_by_remaining_budget():
    first = route_b.route_b_reward(None, 0.5, 1, 96, 1.0, True)
    late = route_b.route_b_reward(0.5, 1.0, 96, 96, 1.0, True)
    assert first == pytest.approx(96 * 0.5)
    assert late == pytest.approx(1 * 0.5)
    assert first > late


def test_reward_penalises_invalid_steps_without_inventing_gain():
    reward = route_b.route_b_reward(0.4, 0.4, 3, 96, 1.0, False)
    assert reward == pytest.approx(-route_b.INVALID_PENALTY)
    assert route_b.route_b_reward(None, None, 2, 96, 1.0, False) == pytest.approx(-route_b.INVALID_PENALTY)


def test_group_table_matches_the_pre_registered_six():
    assert tuple(route_b.GROUP_CONFIGS) == contract.ROUTE_B_GROUPS
    assert len(contract.ROUTE_B_GROUPS) == 6
    base = route_b.GROUP_CONFIGS[contract.ROUTE_B_GROUPS[0]]
    assert not base.meta_objective and not base.target_adaptation
    best = route_b.GROUP_CONFIGS[contract.ROUTE_B_GROUPS[3]]
    assert best.meta_objective and best.target_adaptation
    no_adapt = route_b.GROUP_CONFIGS[contract.ROUTE_B_GROUPS[4]]
    assert no_adapt.meta_objective and not no_adapt.target_adaptation
    supervised = route_b.GROUP_CONFIGS[contract.ROUTE_B_GROUPS[5]]
    assert supervised.supervised_training


def test_policy_features_never_expose_unseen_labels():
    task = _task()
    candidate = np.asarray([0.3, 0.4, 0.5, 0.6])
    empty = route_b.policy_features(candidate, task, [], 96, 96, 1.0)
    assert empty.shape == (route_b.FEATURE_DIM,)
    assert list(empty[:4]) == [0.3, 0.4, 0.5, 0.6]
    assert empty[6] == 0.0 and empty[7] == 0.0 and empty[8] == 0.0
    history = [
        {"design_unit": [0.0, 0.0, 0.0, 0.0], "cl": 0.2, "status": contract.STATUS_VALID},
        {"design_unit": [1.0, 1.0, 1.0, 1.0], "cl": 0.6, "status": contract.STATUS_VALID},
    ]
    seen = route_b.policy_features(candidate, task, history, 96, 96, 1.0)
    assert seen[6] == pytest.approx(0.6)
    assert seen[7] == pytest.approx(0.4)
    assert seen[8] == pytest.approx(0.6)
    expected_distance = min(
        float(np.linalg.norm(candidate - np.asarray([0.0, 0.0, 0.0, 0.0]))),
        float(np.linalg.norm(candidate - np.asarray([1.0, 1.0, 1.0, 1.0]))),
    )
    assert seen[10] == pytest.approx(expected_distance)


def test_rollout_spends_the_budget_and_splits_prefix_from_suffix():
    task = _task()
    bank = _Bank(task)
    policy = route_b.AcquisitionPolicy()
    rollout = route_b.run_rollout(
        contract.ROUTE_B_GROUPS[3], task, bank, policy=policy, budget=contract.ROUTE_B_BUDGET
    )
    assert len(rollout.history) == contract.ROUTE_B_BUDGET == 96
    assert bank.lookups == contract.ROUTE_B_BUDGET
    assert rollout.prefix_steps == contract.ROUTE_B_BUDGET // 2
    prefix = [row for row in rollout.history if row["phase"] == "PREFIX"]
    suffix = [row for row in rollout.history if row["phase"] == "SUFFIX"]
    assert len(prefix) == rollout.prefix_steps
    assert len(suffix) == contract.ROUTE_B_BUDGET - rollout.prefix_steps


def test_policy_gradient_only_sees_prefix_decisions():
    task = _task()
    policy = route_b.AcquisitionPolicy()
    rollout = route_b.run_rollout(
        contract.ROUTE_B_GROUPS[3],
        task,
        _Bank(task),
        policy=policy,
        budget=contract.ROUTE_B_BUDGET,
    )
    assert policy.gradient_steps == rollout.prefix_steps
    assert policy.gradient_steps < contract.ROUTE_B_BUDGET
    assert len(policy.history) == policy.gradient_steps


def test_groups_without_adaptation_leave_the_policy_untouched():
    task = _task()
    for index in (0, 1):
        policy = route_b.AcquisitionPolicy()
        before = policy.snapshot()["weights"]
        route_b.run_rollout(
            contract.ROUTE_B_GROUPS[index],
            task,
            _Bank(task),
            policy=policy,
            budget=contract.ROUTE_B_BUDGET,
        )
        assert policy.snapshot()["weights"] == before
        assert policy.gradient_steps == 0


def test_a0_ablation_removes_target_adaptation_only():
    task = _task()
    adapted = route_b.AcquisitionPolicy()
    frozen = route_b.AcquisitionPolicy()
    route_b.run_rollout(
        contract.ROUTE_B_GROUPS[3], task, _Bank(task), policy=adapted, budget=48
    )
    route_b.run_rollout(
        contract.ROUTE_B_GROUPS[3],
        task,
        _Bank(task),
        policy=frozen,
        budget=48,
        allow_adaptation=False,
    )
    assert adapted.gradient_steps > 0
    assert frozen.gradient_steps == 0


def test_rollout_is_deterministic_for_a_fixed_policy():
    task = _task()
    first = route_b.run_rollout(
        contract.ROUTE_B_GROUPS[0], task, _Bank(task), policy=route_b.AcquisitionPolicy(), budget=32
    )
    second = route_b.run_rollout(
        contract.ROUTE_B_GROUPS[0], task, _Bank(task), policy=route_b.AcquisitionPolicy(), budget=32
    )
    assert [row["design_unit"] for row in first.history] == [
        row["design_unit"] for row in second.history
    ]


def test_unknown_group_and_short_budget_are_refused():
    task = _task()
    with pytest.raises(route_b.RouteBError):
        route_b.run_rollout("NOT_A_GROUP", task, _Bank(task), policy=route_b.AcquisitionPolicy())
    with pytest.raises(route_b.RouteBError):
        route_b.run_rollout(
            contract.ROUTE_B_GROUPS[0], task, _Bank(task), policy=route_b.AcquisitionPolicy(), budget=2
        )


def test_summary_keeps_one_row_per_group():
    task = _task()
    rollouts = [
        route_b.run_rollout(
            group, task, _Bank(task), policy=route_b.AcquisitionPolicy(), budget=16
        )
        for group in contract.ROUTE_B_GROUPS
    ]
    summary = route_b.summarise_rollouts(rollouts)
    assert set(summary["groups"]) == set(contract.ROUTE_B_GROUPS)
    for bucket in summary["groups"].values():
        assert bucket["n_rollouts"] == 1
        assert bucket["mean_best_cl"] is not None
