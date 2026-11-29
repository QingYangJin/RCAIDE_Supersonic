"""Tests for the split-seed route-A runner used by the primary A experiment."""

from __future__ import annotations

import os
import sys

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import tasks as task_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import contract, route_a2  # noqa: E402


class CountingEvaluator:
    """Deterministic CL field; counts how many paid designs it was asked about."""

    def __init__(self, peak=(0.5, 0.5, 0.5, 0.5)):
        self.calls = 0
        self.peak = np.asarray(peak, dtype=float)

    def __call__(self, design):
        self.calls += 1
        unit = np.zeros(4)
        for index, name in enumerate(contract.ACTIVE_DESIGN_VARIABLES):
            low, high, _base = contract.DESIGN_BOUNDS[name]
            unit[index] = (float(design[name]) - low) / (high - low)
        cl = float(0.30 - 0.10 * np.sum((unit - self.peak) ** 2))
        return {
            "status": contract.STATUS_VALID,
            "cl": cl,
            "objective": -cl,
            "design": dict(design),
            "design_key": "k-%d" % self.calls,
            "cached": False,
        }


def _task(task_id="val_01", alpha=5.0, twist=0.0):
    return task_mod.CMTETask(task_id, alpha, twist, split="val", stratum="val")


def _designs(payload):
    return [tuple(round(float(value), 12) for value in design) for design in payload]


def test_optimisation_seed_drives_the_shared_initial_set():
    task = _task()
    first = route_a2.run_trajectory(
        contract.ARM_SOBOL, task, CountingEvaluator(), budget=16, optimisation_seed=20261129
    )
    second = route_a2.run_trajectory(
        contract.ARM_SOBOL, task, CountingEvaluator(), budget=16, optimisation_seed=20261129
    )
    other = route_a2.run_trajectory(
        contract.ARM_SOBOL, task, CountingEvaluator(), budget=16, optimisation_seed=7
    )
    assert _designs(first.initial["support"]) == _designs(second.initial["support"])
    assert _designs(first.initial["explore"]) == _designs(second.initial["explore"])
    assert _designs(first.initial["support"]) != _designs(other.initial["support"]) or _designs(
        first.initial["explore"]
    ) != _designs(other.initial["explore"])


def test_model_seed_is_relabelled_but_does_not_move_the_stream():
    task = _task()
    seven = route_a2.run_trajectory(
        contract.ARM_SOBOL, task, CountingEvaluator(), model_seed=7, optimisation_seed=20261129, budget=16
    )
    nineteen = route_a2.run_trajectory(
        contract.ARM_SOBOL, task, CountingEvaluator(), model_seed=19, optimisation_seed=20261129, budget=16
    )
    assert seven.seed == 7 and seven.optimisation_seed == 20261129
    assert nineteen.seed == 19 and nineteen.optimisation_seed == 20261129
    assert _designs([row["design"].values() for row in seven.history]) == _designs(
        [row["design"].values() for row in nineteen.history]
    )
    assert [row["cl"] for row in seven.history] == [row["cl"] for row in nineteen.history]


def test_payload_records_both_seeds_and_keeps_the_arm_label():
    task = _task("tst2_01")
    trajectory = route_a2.run_trajectory(
        contract.ARM_CMTE, task, CountingEvaluator(), model_seed=43, optimisation_seed=20261129, budget=16
    )
    payload = route_a2.trajectory_payload(trajectory, schema="cmte2.s4.v1")
    assert payload["schema"] == "cmte2.s4.v1"
    assert payload["arm"] == contract.ARM_CMTE
    assert payload["seed"] == 43 and payload["model_seed"] == 43
    assert payload["optimisation_seed"] == 20261129
    assert payload["budget"] == 16 and len(payload["history"]) == 16
    summary = route_a2.summarise_trajectory(trajectory)
    assert summary["model_seed"] == 43 and summary["optimisation_seed"] == 20261129


def test_negative_optimisation_seed_is_rejected():
    task = _task()
    try:
        route_a2.run_trajectory(
            contract.ARM_SOBOL, task, CountingEvaluator(), optimisation_seed=-1, budget=16
        )
    except route_a2.RouteA2Error as error:
        assert "non-negative" in str(error)
    else:  # pragma: no cover - the guard has to fire
        raise AssertionError("a negative optimisation seed must be rejected")


def test_default_optimisation_seed_is_the_frozen_campaign_seed():
    assert route_a2.DEFAULT_OPTIMISATION_SEED == int(contract.CMTE1_SPLIT_SEED)
    assert route_a2.initial_set_size() == int(contract.INIT_POINTS)

