"""Route-A tests: shared initialisation rule, arm-identity guards, budget bookkeeping.

The aerodynamic evaluator is stubbed by a smooth analytic surface here; the real
low-speed VLM path is covered by test_cmte1_evaluator.py.
"""

from __future__ import annotations

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import contract, route_a, tasks as task_mod


def _unit(design):
    return np.asarray(
        [
            (design[name] - contract.DESIGN_BOUNDS[name][0])
            / (contract.DESIGN_BOUNDS[name][1] - contract.DESIGN_BOUNDS[name][0])
            for name in contract.ACTIVE_DESIGN_VARIABLES
        ],
        dtype=float,
    )


class _StubEvaluator:
    def __init__(self, task, *, fail_indices=()):
        self.task = task
        self.calls = 0
        self.fail_indices = set(int(item) for item in fail_indices)

    def __call__(self, design):
        index = self.calls
        self.calls += 1
        if index in self.fail_indices:
            return {
                "status": contract.STATUS_SOLVER_FAILED,
                "cl": None,
                "objective": None,
                "design": dict(design),
                "design_key": "stub-%d" % index,
                "diagnostics": "stub failure %d" % index,
            }
        unit = _unit(design)
        cl = 0.55 + 0.14 * float(unit[0] - 0.5) - 0.09 * float(np.sum((unit - 0.65) ** 2))
        return {
            "status": contract.STATUS_VALID,
            "cl": cl,
            "objective": -cl,
            "design": dict(design),
            "design_key": "stub-%d" % index,
            "alpha_deg": self.task.alpha_deg,
            "fixed_spanwise_twist_deg": self.task.fixed_spanwise_twist_deg,
        }


class _LinearPredictor(route_a.ArmPredictor):
    kind = "TEST_LINEAR"

    def __init__(self):
        self.coef = None

    def condition(self, task, support_designs, support_labels):
        features = np.asarray([np.asarray(row, dtype=float) for row in support_designs])
        targets = np.asarray(list(support_labels), dtype=float)
        design = np.hstack([features, np.ones((features.shape[0], 1))])
        self.coef, *_ = np.linalg.lstsq(design, targets, rcond=None)

    def predict(self, task, designs):
        features = np.asarray([np.asarray(row, dtype=float) for row in designs])
        return np.hstack([features, np.ones((features.shape[0], 1))]) @ self.coef


def _task():
    return task_mod.build_split()["source"][0]


def test_baseline_feature_is_the_real_baseline_not_a_corner():
    feature = route_a.baseline_design_feature()
    expected = np.asarray(
        [
            (contract.DESIGN_BOUNDS[name][2] - contract.DESIGN_BOUNDS[name][0])
            / (contract.DESIGN_BOUNDS[name][1] - contract.DESIGN_BOUNDS[name][0])
            for name in contract.ACTIVE_DESIGN_VARIABLES
        ],
        dtype=float,
    )
    assert np.allclose(feature, expected)
    assert np.all(feature > 1e-6) and np.all(feature < 1.0 - 1e-6)


def test_shared_support_and_exploration_are_identical_across_arms():
    task = _task()
    support, explore = route_a.build_support_and_explore(task, 20261129)
    again_support, again_explore = route_a.build_support_and_explore(task, 20261129)
    assert np.allclose(np.asarray(support), np.asarray(again_support))
    assert np.allclose(np.asarray(explore), np.asarray(again_explore))
    assert len(support) == route_a.INIT_SUPPORT
    assert len(explore) == route_a.INIT_EXPLORE
    # the first support is the task baseline, the rest are distinct coordinates
    assert np.allclose(support[0], route_a.baseline_design_feature())
    assert route_a._unique_rows(support) == route_a.INIT_SUPPORT
    assert route_a._unique_rows(explore) == route_a.INIT_EXPLORE
    for point in support[1:] + explore:
        assert np.all(np.asarray(point) >= 0.0) and np.all(np.asarray(point) <= 1.0)


def test_initial_sets_carry_sixteen_unique_designs_for_every_arm():
    task = _task()
    predictor = _LinearPredictor()
    supports_seen = None
    explores_seen = None
    for arm in contract.ROUTE_A_ARMS:
        initial = route_a.build_initial_set(
            task,
            arm,
            predictor=predictor if arm != contract.ARM_SOBOL else None,
            support_labels=[0.5, 0.51, 0.52, 0.53, 0.54] if arm != contract.ARM_SOBOL else None,
        )
        assert len(initial.designs) == route_a.INIT_TOTAL == contract.INIT_BUDGET_POINTS
        assert route_a._unique_rows(initial.designs) == route_a.INIT_TOTAL
        assert initial.guided_kind == (
            "NON_LEARNING_POOL" if arm == contract.ARM_SOBOL else "MODEL_GUIDED_DIVERSE"
        )
        if supports_seen is None:
            supports_seen = np.asarray(initial.support)
            explores_seen = np.asarray(initial.explore)
        else:
            assert np.allclose(np.asarray(initial.support), supports_seen)
            assert np.allclose(np.asarray(initial.explore), explores_seen)


def test_learning_arms_take_different_guided_designs_than_sobol():
    task = _task()
    predictor = _LinearPredictor()
    sobol = route_a.build_initial_set(task, contract.ARM_SOBOL)
    cmte = route_a.build_initial_set(
        task, contract.ARM_CMTE, predictor=predictor, support_labels=[0.5, 0.51, 0.52, 0.53, 0.54]
    )
    assert not np.allclose(np.asarray(sobol.guided), np.asarray(cmte.guided))
    assert np.allclose(np.asarray(sobol.support), np.asarray(cmte.support))
    assert np.allclose(np.asarray(sobol.explore), np.asarray(cmte.explore))


def test_failed_support_falls_back_instead_of_buying_a_free_replacement():
    task = _task()
    initial = route_a.build_initial_set(
        task,
        contract.ARM_CMTE,
        predictor=_LinearPredictor(),
        support_labels=[0.5, 0.51],
    )
    assert initial.learning is False
    assert initial.guided_kind == "SUPPORT_INCOMPLETE_FALLBACK"
    assert len(initial.designs) == route_a.INIT_TOTAL


def test_unknown_arm_is_refused():
    with pytest.raises(route_a.RouteAError):
        route_a.build_initial_set(_task(), "NOT_AN_ARM")


def test_trajectory_spends_exactly_the_budget_and_records_anytime():
    task = _task()
    evaluator = _StubEvaluator(task)
    trajectory = route_a.run_trajectory(
        contract.ARM_CMTE,
        task,
        evaluator,
        predictor=_LinearPredictor(),
        budget=contract.ROUTE_A_BUDGET,
    )
    assert len(trajectory.history) == contract.ROUTE_A_BUDGET == 64
    assert evaluator.calls == contract.ROUTE_A_BUDGET
    anytime = trajectory.anytime()
    assert sorted(int(key) for key in anytime) == list(contract.ROUTE_A_CHECKPOINTS)
    values = [anytime[str(point)] for point in contract.ROUTE_A_CHECKPOINTS]
    assert all(value is not None for value in values)
    assert all(right >= left - 1e-12 for left, right in zip(values, values[1:]))
    assert trajectory.best_cl() is not None
    assert trajectory.search_result["termination_reason"] == "MAX_DESIGN_EVALUATIONS"


def test_budget_below_initialisation_is_refused():
    task = _task()
    with pytest.raises(route_a.RouteAError):
        route_a.run_trajectory(contract.ARM_SOBOL, task, _StubEvaluator(task), budget=8)


def test_failed_evaluations_are_still_charged_and_recorded():
    task = _task()
    evaluator = _StubEvaluator(task, fail_indices=(6, 7))
    trajectory = route_a.run_trajectory(
        contract.ARM_SOBOL, task, evaluator, budget=contract.ROUTE_A_BUDGET
    )
    assert len(trajectory.history) == contract.ROUTE_A_BUDGET
    failed = [row for row in trajectory.history if row["status"] != contract.STATUS_VALID]
    assert len(failed) == 2
    summary = route_a.summarise_trajectory(trajectory)
    assert summary["n_failed"] == 2
    assert summary["n_valid"] == contract.ROUTE_A_BUDGET - 2
