"""Tests for the S5 DE/PSO backend matrix (CMTE#2 issue #18 section 5).

S5 is a backend robustness replication of the four-arm route-A matrix on the
six pre-registered test tasks.  These tests pin the frozen shape (6 x 2 x 4 x
2 x 128 == 12,288), the shared support/explore points under one common
optimisation seed, the sealed-test-only task set and an exact charge.
"""

from __future__ import annotations

import json
import os
import sys

import numpy as np
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import crossfit as crossfit1  # noqa: E402
from research.concorde_metaopt.cmte1 import m1 as m1_mod  # noqa: E402
from research.concorde_metaopt.cmte1 import p5_backends as p5  # noqa: E402
from research.concorde_metaopt.cmte2 import arms_v2, contract, experts_v2, models, s5  # noqa: E402
from research.concorde_metaopt.cmte2 import split as split_mod  # noqa: E402

P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")
TEST_SEEDS = (int(contract.MODEL_SEEDS[0]), int(contract.MODEL_SEEDS[1]))
S6_TASK_IDS = (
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


class _FixedLedger:
    def __init__(self, caps=None, total_cap=contract.TOTAL_BUDGET):
        self.stage_caps = dict(caps or contract.STAGE_BUDGETS)
        self.per_stage_charged = {name: 0 for name in self.stage_caps}
        self.total_cap = int(total_cap)

    def remaining(self, stage=None):
        if stage is None:
            return self.total_cap - sum(self.per_stage_charged.values())
        return self.stage_caps[stage] - self.per_stage_charged[stage]

    def reserve(self, stage, *, n=1, note=""):
        self.per_stage_charged[stage] += int(n)
        return sum(self.per_stage_charged.values())

    def assert_consistent(self):
        charged = sum(self.per_stage_charged.values())
        return {"charged": charged, "stage_sum": charged, "campaign_cap": self.total_cap, "problems": []}


class _FakeEvaluator:
    """Deterministic CL field over the four active variables, no solver."""

    def __init__(self, ledger=None, peak=None):
        self.ledger = ledger
        self.calls = 0
        self.peak = np.asarray(peak if peak is not None else [0.5, 0.5, 0.5, 0.5], dtype=float)

    def evaluate(self, design, **kwargs):
        self.calls += 1
        if self.ledger is not None:
            self.ledger.reserve(str(kwargs.get("stage") or "S5"), n=1, note="fake")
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
            "design_key": "key-%d" % self.calls,
            "cached": False,
            "alpha_deg": kwargs.get("alpha_deg"),
            "fixed_spanwise_twist_deg": kwargs.get("fixed_spanwise_twist_deg"),
        }


def _tiny_config(seed: int):
    return experts_v2.ExpertConfigV2(
        jt_steps=20,
        maml_steps=2,
        maml_inner_lr=1e-2,
        maml_inner_steps=2,
        maml_train_support_k=contract.SUPPORT_K_MAIN,
        maml_tasks_per_batch=2,
        eval_every=10,
        validate_on_val=False,
        seed=seed,
    )


@pytest.fixture(scope="module")
def bundles():
    split = split_mod.build_split()
    ids = [task.task_id for task in split["source"]][:8]
    tasks = {task.task_id: task for task in split["source"] if task.task_id in ids}
    corpus = m1_mod.load_corpus({"source": list(tasks.values())}, P1_ROOT, splits=("source",))
    folds = crossfit1.build_folds(ids, seed=contract.CMTE1_SPLIT_SEED)[:2]
    built = {}
    for seed in TEST_SEEDS:
        bundle, _record = models.build_seed_bundle(
            corpus, folds, seed=int(seed), config=_tiny_config(int(seed)), query_size=8
        )
        built[int(seed)] = bundle
    return built


def _scratch(name: str) -> str:
    import shutil

    path = os.path.join(REPO_ROOT, "_pytmp", name)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def _key(vector):
    return tuple(round(float(value), 9) for value in vector)


def test_task_ids_are_the_frozen_six_and_a_subset_of_the_s6_twelve():
    assert s5.TASK_IDS == ("tst2_06", "tst2_02", "tst2_05", "tst2_07", "tst2_12", "tst2_13")
    assert set(s5.TASK_IDS) <= set(S6_TASK_IDS)
    assert len(s5.TASK_IDS) == 6


def test_requested_budget_matches_the_frozen_product():
    requested = s5.requested_budget()
    assert requested == 6 * 2 * 4 * 2 * 128 == contract.STAGE_BUDGETS["S5"]


def test_repeat_seeds_backends_and_arms_are_the_frozen_ones():
    assert s5.REPEAT_SEEDS == (7, 19)
    assert s5.BACKENDS == ("DE", "PSO")
    assert tuple(s5.ARMS) == tuple(contract.ROUTE_A_ARMS)
    assert s5.BUDGET == int(contract.DE_PSO_BUDGET) == 128
    assert s5.S5_OPT_SEED == int(contract.CMTE1_SPLIT_SEED)


def test_initial_population_is_sixteen_unique_unit_designs():
    split = split_mod.build_split()
    task = split["test"][0]
    initial = s5.initial_population(task, contract.ARM_SOBOL)
    matrix = np.asarray(list(initial.designs), dtype=float)
    assert matrix.shape == (16, 4)
    assert np.all(matrix >= 0.0) and np.all(matrix <= 1.0)
    assert len({_key(row) for row in matrix}) == 16
    assert initial.guided_kind == "NON_LEARNING_POOL"


def test_the_four_arms_share_support_and_explore_points_under_one_seed():
    split = split_mod.build_split()
    task = split["test"][1]
    labels = [0.30, 0.31, 0.32, 0.33, 0.34]

    class _Predictor:
        def condition(self, task, support_designs, support_labels):
            self.conditioned = True

        def predict(self, task, designs):
            matrix = np.asarray(designs, dtype=float).reshape(-1, 4)
            return 0.5 - 0.1 * np.sum((matrix - 0.5) ** 2, axis=1)

        def info(self):
            return {"kind": "stub"}

    sobol = s5.initial_population(task, contract.ARM_SOBOL)
    shared = [_key(row) for row in sobol.designs]
    for arm in (contract.ARM_COND_JT, contract.ARM_COND_MAML, contract.ARM_CMTE):
        other = s5.initial_population(
            task, arm, predictor=_Predictor(), support_labels=labels
        )
        other_keys = [_key(row) for row in other.designs]
        # 5 support + 3 explore are the same eight points in the same places.
        for position in (0, 1, 2, 3, 4, 13, 14, 15):
            assert other_keys[position] == shared[position]
        assert other_keys[5:13] != shared[5:13]
        assert other.guided_kind == "MODEL_GUIDED_DIVERSE"


def test_the_optimisation_seed_not_the_model_seed_drives_the_initial_set():
    split = split_mod.build_split()
    task = split["test"][2]
    first = s5.initial_population(task, contract.ARM_SOBOL, optimisation_seed=s5.S5_OPT_SEED)
    second = s5.initial_population(task, contract.ARM_SOBOL, optimisation_seed=s5.S5_OPT_SEED + 1)
    assert [_key(row) for row in first.designs] != [_key(row) for row in second.designs]
    again = s5.initial_population(task, contract.ARM_SOBOL, optimisation_seed=s5.S5_OPT_SEED)
    assert [_key(row) for row in first.designs] == [_key(row) for row in again.designs]


def test_unknown_backend_and_arm_are_rejected():
    split = split_mod.build_split()
    task = split["test"][0]
    with pytest.raises(s5.S5Error):
        s5.initial_population(task, "EQUAL_JT_MAML")
    with pytest.raises(s5.S5Error):
        s5.run_cell(task, "SA", contract.ARM_SOBOL, lambda design: {})


def test_a_de_cell_charges_exactly_its_budget():
    split = split_mod.build_split()
    task = split["test"][0]
    ledger = _FixedLedger()
    evaluator = _FakeEvaluator(ledger)

    def _evaluate(design):
        return evaluator.evaluate(
            design, alpha_deg=task.alpha_deg, fixed_spanwise_twist_deg=task.fixed_spanwise_twist_deg, ledger=ledger, stage="S5"
        )

    payload = s5.run_cell(task, "DE", contract.ARM_SOBOL, _evaluate, budget=16)
    assert payload["evaluations"] == 16
    assert payload["budget"] == 16
    assert evaluator.calls == 16
    assert ledger.per_stage_charged["S5"] == 16
    assert payload["initial_population_kind"] == "NON_LEARNING_POOL"
    assert payload["arm"] == contract.ARM_SOBOL


def test_anytime_curve_is_monotone_and_matches_the_best_trace_value():
    split = split_mod.build_split()
    task = split["test"][2]
    evaluator = _FakeEvaluator()

    def _evaluate(design):
        return evaluator.evaluate(design, alpha_deg=task.alpha_deg, fixed_spanwise_twist_deg=task.fixed_spanwise_twist_deg)

    payload = s5.run_cell(task, "PSO", contract.ARM_SOBOL, _evaluate, budget=32)
    anytime = payload["anytime_best_cl"]
    values = [anytime[str(point)] for point in (5, 8, 16, 32)]
    assert all(value is not None for value in values)
    assert all(values[index] <= values[index + 1] + 1e-12 for index in range(len(values) - 1))
    best_trace = max(row["cl"] for row in payload["trace"] if row["cl"] is not None)
    assert values[-1] == pytest.approx(best_trace)
    assert payload["best_cl"] == pytest.approx(best_trace)


def test_support_labels_are_recovered_from_the_paid_sobol_trace():
    from research.concorde_metaopt.cmte1 import route_a as route_a1

    split = split_mod.build_split()
    task = split["test"][0]
    support, _explore = route_a1.build_support_and_explore(task, s5.S5_OPT_SEED)
    evaluator = _FakeEvaluator()

    def _evaluate(design):
        return evaluator.evaluate(design, alpha_deg=task.alpha_deg, fixed_spanwise_twist_deg=task.fixed_spanwise_twist_deg)

    payload = s5.run_cell(task, "DE", contract.ARM_SOBOL, _evaluate, budget=32)
    labels = s5.support_labels_from_cell(payload, support)
    assert len(labels) == 5
    expected = []
    for unit in support:
        from research.concorde_metaopt.cmte1 import tasks as task_mod

        record = _FakeEvaluator().evaluate(
            task_mod.design_from_feature(np.asarray(unit, dtype=float)),
            alpha_deg=task.alpha_deg,
            fixed_spanwise_twist_deg=task.fixed_spanwise_twist_deg,
        )
        expected.append(record["cl"]);
    assert labels == pytest.approx(expected)


def test_frozen_tasks_refuse_a_non_test_task():
    split = split_mod.build_split()
    with pytest.raises(s5.S5Error):
        s5.frozen_tasks(split, task_ids=("tst2_06", "src_01"))
    with pytest.raises(s5.S5Error):
        s5.frozen_tasks(split, task_ids=("tst2_99",))
    tasks = s5.frozen_tasks(split)
    assert [task.task_id for task in tasks] == list(s5.TASK_IDS)


def test_run_s5_refuses_a_partial_matrix_when_the_cap_must_be_spent(bundles):
    split = split_mod.build_split()
    with pytest.raises(s5.S5Error):
        s5.run_s5(
            split, _FixedLedger(), _scratch("cmte2_s5_partial"), _FakeEvaluator(), bundles,
            seeds=TEST_SEEDS, budget=16, require_full_cap=True
        )


def test_run_s5_refuses_a_missing_bundle():
    split = split_mod.build_split()
    with pytest.raises(s5.S5Error) as info:
        s5.run_s5(
            split, _FixedLedger(), _scratch("cmte2_s5_missing"), _FakeEvaluator(), {},
            seeds=TEST_SEEDS, budget=16, require_full_cap=False
        )
    assert "bundle" in str(info.value)


def test_run_s5_writes_one_cell_per_task_backend_arm_and_seed(bundles):
    split = split_mod.build_split()
    ledger = _FixedLedger()
    output = _scratch("cmte2_s5_run")
    summary = s5.run_s5(
        split, ledger, output, _FakeEvaluator(ledger), bundles,
        task_ids=("tst2_06",), seeds=TEST_SEEDS, budget=16, require_full_cap=False
    )
    assert summary["n_cells"] == 1 * 2 * 4 * 2
    assert summary["charged"] == 1 * 2 * 4 * 2 * 16
    assert len(os.listdir(os.path.join(output, "cells"))) == summary["n_cells"]
    assert summary["ledger_consistency"]["problems"] == []
    assert {row["backend"] for row in summary["rows"]} == {"DE", "PSO"}
    assert {row["model_seed"] for row in summary["rows"]} == set(TEST_SEEDS)
    assert {row["arm"] for row in summary["rows"]} == set(contract.ROUTE_A_ARMS)
    with open(os.path.join(output, "s5_summary.json"), encoding="utf-8") as handle:
        assert json.load(handle)["stage"] == "S5"


def test_resume_does_not_buy_the_same_cell_twice(bundles):
    split = split_mod.build_split()
    ledger = _FixedLedger()
    output = _scratch("cmte2_s5_resume")
    first = s5.run_s5(
        split, ledger, output, _FakeEvaluator(ledger), bundles,
        task_ids=("tst2_06",), seeds=TEST_SEEDS, budget=16, require_full_cap=False
    )
    charged = dict(ledger.per_stage_charged)
    second = s5.run_s5(
        split, ledger, output, _FakeEvaluator(ledger), bundles,
        task_ids=("tst2_06",), seeds=TEST_SEEDS, budget=16, require_full_cap=False, resume=True
    )
    assert dict(ledger.per_stage_charged) == charged
    assert second["n_cells"] == first["n_cells"]


def test_s5_progress_reports_the_running_charge(bundles, capsys):
    split = split_mod.build_split()
    ledger = _FixedLedger()
    s5.run_s5(
        split, ledger, _scratch("cmte2_s5_progress"), _FakeEvaluator(ledger), bundles,
        task_ids=("tst2_06",), seeds=(TEST_SEEDS[0],), budget=16, require_full_cap=False,
        progress=s5.make_progress()
    )
    out = capsys.readouterr().out.strip().splitlines()
    assert out and out[0].startswith("[S5] ")
    assert json.loads(out[-1].split(" ", 1)[1])["charged"] == 2 * 4 * 16
