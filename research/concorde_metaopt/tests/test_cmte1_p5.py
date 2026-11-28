"""P5 tests (stub evaluator and stub bundle, no physics, no torch training)."""

from __future__ import annotations

import os
import shutil
import sys

import numpy as np
import pytest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import arms, contract, ledger as ledger_mod, p5_backends, tasks as task_mod

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(REPO_ROOT, "_pytmp", "cmte1_tests")
_COUNTER = [0]


def _fresh_dir(tag):
    _COUNTER[0] += 1
    path = os.path.join(_TMP_ROOT, "p5_%s_%03d" % (tag, _COUNTER[0]))
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


class _StubEvaluator:
    """Analytic smooth CL bowl with the FixedAlphaEvaluator record contract."""

    def __init__(self):
        self.calls = 0
        self.reserved = []

    def evaluate(self, design, *, alpha_deg, fixed_spanwise_twist_deg, task_id="unset", purpose="search", ledger=None, stage=None, use_cache=True):
        self.calls += 1
        if ledger is not None:
            ledger.reserve(stage, note="p5 stub")
        u = task_mod.design_feature(design)
        cl = (
            0.55
            + 0.04 * float(alpha_deg)
            + 0.01 * float(fixed_spanwise_twist_deg)
            - 0.30 * float((u[0] - 0.35) ** 2 + (u[1] - 0.60) ** 2 + (u[2] - 0.50) ** 2 + (u[3] - 0.45) ** 2)
        )
        record = {
            "status": "VALID",
            "cl": float(cl),
            "objective": -float(cl),
            "design": dict(design),
            "task_id": task_id,
            "cached": False,
            "wall_seconds": 0.0,
        }
        if ledger is not None:
            ledger.settle(stage=stage, record=record, counters={"fresh_solver_evaluations": 1}, wall_seconds={"solver": 0.0, "total": 0.0}, outcome="VALID")
        return record

def _bind(evaluator, task, ledger=None, stage=None):
    def _call(design):
        return evaluator.evaluate(
            design,
            alpha_deg=float(task.alpha_deg),
            fixed_spanwise_twist_deg=float(task.fixed_spanwise_twist_deg),
            task_id=task.task_id,
            ledger=ledger,
            stage=stage,
        )

    return _call


class _Predictor:
    kind = contract.ARM_CMTE

    def __init__(self):
        self.conditioned = 0

    def condition(self, task, support_designs, support_labels):
        self.conditioned += 1

    def predict(self, task, designs):
        u = np.asarray(designs, dtype=float).reshape(-1, 4)
        return 0.55 + 0.04 * float(task.alpha_deg) - 0.30 * np.sum((u - np.array([0.35, 0.60, 0.50, 0.45])) ** 2, axis=1)

    def info(self):
        return {"kind": self.kind}


class _StubStacker:
    def predict(self, matrix):
        matrix = np.asarray(matrix, dtype=float)
        return matrix[:, 1]


def _bundle():
    return arms.ArmsBundle(model=None, gate_prior=None, second_jt=None, stacker=_StubStacker())


def _ledger(directory, caps):
    full = dict(contract.STAGE_BUDGETS)
    full.update(caps)
    return ledger_mod.CMTE1Ledger(directory, stage_caps=full, total_cap=contract.TOTAL_BUDGET, resume=False)


def test_p5_task_ids_are_the_first_six_test_tasks():
    split = task_mod.build_split()
    ids = p5_backends.p5_task_ids(split)
    assert ids == [task.task_id for task in split["test"]][:6]
    assert len(ids) == 6


def test_initial_population_is_sixteen_unique_unit_designs():
    split = task_mod.build_split()
    task = split["test"][0]
    matrix = p5_backends.initial_population(task, "SOBOL", seed=7)
    assert matrix.shape == (16, 4)
    assert np.all(matrix >= 0.0) and np.all(matrix <= 1.0)
    keys = {tuple(round(float(value), 9) for value in row) for row in matrix}
    assert len(keys) == 16


def test_the_three_methods_share_support_and_explore_points():
    split = task_mod.build_split()
    task = split["test"][1]
    labels = [0.3, 0.31, 0.32, 0.33, 0.34]
    sobol = p5_backends.initial_population(task, "SOBOL", seed=7)
    jt = p5_backends.initial_population(task, "COND_JT", predictor=_Predictor(), support_labels=labels, seed=7)
    cmte = p5_backends.initial_population(task, "CMTE", predictor=_Predictor(), support_labels=labels, seed=7)
    # 5 support + 3 explore are the same 8 points; only the 8 guided points differ.
    assert {p5_backends._key(row) for row in sobol}.intersection({p5_backends._key(row) for row in jt})
    shared_positions = [0, 1, 2, 3, 4, 13, 14, 15]
    for position in shared_positions:
        assert p5_backends._key(sobol[position]) == p5_backends._key(jt[position])
        assert p5_backends._key(sobol[position]) == p5_backends._key(cmte[position])
    assert [p5_backends._key(row) for row in jt[5:13]] != [p5_backends._key(row) for row in sobol[5:13]]


def test_unknown_method_and_backend_are_rejected():
    split = task_mod.build_split()
    task = split["test"][0]
    with pytest.raises(p5_backends.P5Error):
        p5_backends.initial_population(task, "EQUAL_JT_MAML", seed=7)
    with pytest.raises(p5_backends.P5Error):
        p5_backends.run_cell(task, "SA", "SOBOL", lambda design: {})


def test_protocol_record_maps_failure_to_a_feasibility_constraint():
    ok = p5_backends.protocol_record({"status": "VALID", "cl": 0.4, "objective": -0.4})
    assert ok["valid"] and ok["feasible"]
    assert ok["constraints_g_le_zero"] == {"g_solver_failure": 0.0}
    assert ok["objective"] == -0.4
    assert ok["analysis_calls"] == 1
    bad = p5_backends.protocol_record({"status": "FAILED", "cl": None, "objective": None, "diagnostics": "boom"})
    assert not bad["valid"] and not bad["feasible"]
    assert bad["constraints_g_le_zero"] == {"g_solver_failure": 1.0}
    assert "objective" not in bad
    assert bad["error"] == "boom"


def test_a_de_cell_charges_exactly_its_budget():
    split = task_mod.build_split()
    task = split["test"][0]
    directory = _fresh_dir("de")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P5": 64})
    evaluator = _StubEvaluator()
    payload = p5_backends.run_cell(
        task, "DE", "SOBOL", _bind(evaluator, task, ledger, "P5"), seed=7, budget=64
    )
    assert payload["evaluations"] == 64
    assert payload["budget"] == 64
    assert evaluator.calls == 64
    assert ledger.per_stage_charged["P5"] == 64
    assert ledger.counters["evaluation_attempts_charged"] == 64
    assert payload["initial_population_kind"] == "NON_LEARNING_POOL"


def test_a_pso_cell_charges_exactly_its_budget():
    split = task_mod.build_split()
    task = split["test"][1]
    directory = _fresh_dir("pso")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P5": 64})
    evaluator = _StubEvaluator()
    payload = p5_backends.run_cell(task, "PSO", "SOBOL", _bind(evaluator, task, ledger, "P5"), seed=7, budget=64)
    assert payload["evaluations"] == 64
    assert evaluator.calls == 64
    assert ledger.per_stage_charged["P5"] == 64
    assert len(payload["trace"]) == 64


def test_anytime_curve_is_monotone_and_matches_the_best_trace_value():
    split = task_mod.build_split()
    task = split["test"][2]
    payload = p5_backends.run_cell(task, "DE", "SOBOL", _bind(_StubEvaluator(), task), seed=7, budget=64)
    anytime = payload["anytime_best_cl"]
    values = [anytime[str(point)] for point in (5, 8, 16, 32, 64)]
    assert all(value is not None for value in values)
    assert all(values[index] <= values[index + 1] + 1e-12 for index in range(len(values) - 1))
    best_trace = max(row["cl"] for row in payload["trace"] if row["cl"] is not None)
    assert values[-1] == pytest.approx(best_trace)
    assert payload["best_cl"] == pytest.approx(best_trace)


def test_support_labels_are_recovered_from_the_paid_sobol_trace():
    split = task_mod.build_split()
    task = split["test"][0]
    support, _explore = p5_backends.route_a.build_support_and_explore(task, 7)
    payload = p5_backends.run_cell(task, "DE", "SOBOL", _bind(_StubEvaluator(), task), seed=7, budget=32)
    labels = p5_backends.support_labels_from_cell(payload, support)
    assert len(labels) == 5
    expected = []
    for unit in support:
        record = _StubEvaluator().evaluate(task_mod.design_from_feature(np.asarray(unit, dtype=float)), alpha_deg=task.alpha_deg, fixed_spanwise_twist_deg=task.fixed_spanwise_twist_deg)
        expected.append(record["cl"])
    assert labels == pytest.approx(expected)


def test_p5_refuses_a_matrix_that_does_not_fill_the_cap():
    split = task_mod.build_split()
    directory = _fresh_dir("cap")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P5": 9216})
    with pytest.raises(p5_backends.P5Error):
        p5_backends.run_p5(
            split, ledger, directory, _StubEvaluator(), _bundle(), repeats=1, budget=64
        )


def test_p5_requires_seeds_matching_the_repeat_count():
    split = task_mod.build_split()
    directory = _fresh_dir("seeds")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P5": 9216})
    with pytest.raises(p5_backends.P5Error):
        p5_backends.run_p5(
            split, ledger, directory, _StubEvaluator(), _bundle(), repeats=99, budget=128
        )
