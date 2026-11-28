"""Stage runner tests (stub evaluator, no physics)."""

from __future__ import annotations

import json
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

from research.concorde_metaopt.cmte1 import arms, contract, ledger as ledger_mod, stages, tasks as task_mod

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(REPO_ROOT, "_pytmp", "cmte1_tests")
_COUNTER = [0]


def _fresh_dir(tag):
    _COUNTER[0] += 1
    path = os.path.join(_TMP_ROOT, "stages_%s_%03d" % (tag, _COUNTER[0]))
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


class _StubEvaluator:
    """Analytic CL with the same record contract as FixedAlphaEvaluator."""

    def __init__(self, fail_every=0):
        self.calls = 0
        self.fail_every = int(fail_every)

    def evaluate(self, design, *, alpha_deg, fixed_spanwise_twist_deg, task_id="unset", purpose="search", ledger=None, stage=None, use_cache=True):
        self.calls += 1
        if ledger is not None:
            ledger.reserve(stage, note="stub stage test")
        if self.fail_every and self.calls % self.fail_every == 0:
            record = {"status": "FAILED", "cl": None, "objective": None, "design": dict(design), "diagnostics": "stub", "wall_seconds": 0.0}
            if ledger is not None:
                ledger.settle(stage=stage, record=record, counters={"failed_attempts": 1}, wall_seconds={"solver": 0.0, "total": 0.0}, outcome="FAILED")
            return record
        u = task_mod.design_feature(design)
        cl = (
            0.06 * float(alpha_deg)
            + 0.02 * float(fixed_spanwise_twist_deg)
            + 0.18 * u[0]
            - 0.07 * u[2]
            + 0.03 * u[3]
        )
        record = {
            "status": "VALID",
            "cl": float(cl),
            "objective": -float(cl),
            "design": dict(design),
            "design_key": "k%d" % self.calls,
            "alpha_deg": float(alpha_deg),
            "fixed_spanwise_twist_deg": float(fixed_spanwise_twist_deg),
            "task_id": task_id,
            "cached": False,
            "wall_seconds": 0.001,
        }
        if ledger is not None:
            ledger.settle(stage=stage, record=record, counters={"fresh_solver_evaluations": 1}, wall_seconds={"solver": 0.001, "total": 0.001}, outcome="VALID")
        return record


def _ledger(directory, caps):
    full = dict(contract.STAGE_BUDGETS)
    full.update(caps)
    return ledger_mod.CMTE1Ledger(directory, stage_caps=full, total_cap=contract.TOTAL_BUDGET, resume=False)


def test_sealed_query_lattice_is_deterministic_and_unique():
    split = task_mod.build_split()
    task = split["test"][0]
    first = stages.sealed_query_designs(task, count=16)
    second = stages.sealed_query_designs(task, count=16)
    assert first == second
    keys = {tuple(round(value, 9) for value in task_mod.design_feature(design).tolist()) for design in first}
    assert len(keys) == 16


def test_sealed_query_lattices_differ_between_tasks():
    split = task_mod.build_split()
    a = stages.sealed_query_designs(split["test"][0], count=8)
    b = stages.sealed_query_designs(split["test"][1], count=8)
    assert a != b


def test_p2_refuses_a_count_that_breaks_the_frozen_cap():
    split = task_mod.build_split()
    directory = _fresh_dir("p2cap")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P2": contract.STAGE_BUDGETS["P2"]})
    with pytest.raises(stages.StageError):
        stages.run_p2(split, ledger, directory, _StubEvaluator(), count=16)


def test_p2_writes_one_sealed_task_file_per_test_task():
    split = task_mod.build_split()
    directory = _fresh_dir("p2run")
    # The full P2 cap is 3,072, exercised here at the real size on a stub.
    ledger = _ledger(os.path.join(directory, "ledger"), {"P2": contract.STAGE_BUDGETS["P2"]})
    evaluator = _StubEvaluator()
    summary = stages.run_p2(split, ledger, directory, evaluator)
    assert summary["rows_total"] == contract.STAGE_BUDGETS["P2"] == 3072
    assert summary["n_tasks"] == len(split["test"]) == 24
    assert summary["charged"] == 3072
    for task in split["test"]:
        path = os.path.join(directory, "tasks", "%s.json" % task.task_id)
        assert os.path.exists(path)
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        assert payload["count"] == 128
        assert payload["task_id"] == task.task_id
        assert len(payload["rows"]) == 128
    assert ledger.per_stage_charged["P2"] == 3072


def test_p2_ledger_cap_is_enforced_by_the_real_ledger():
    split = task_mod.build_split()
    directory = _fresh_dir("p2over")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P2": 100})
    with pytest.raises(ledger_mod.StageBudgetExceeded):
        stages.run_p2(split, ledger, directory, _StubEvaluator(), require_full_cap=False)


def test_arm_matrix_refuses_a_matrix_that_does_not_match_the_cap():
    split = task_mod.build_split()
    directory = _fresh_dir("p4cap")
    ledger = _ledger(
        os.path.join(directory, "ledger"),
        {"P4": contract.STAGE_BUDGETS["P4"], "P3": contract.STAGE_BUDGETS["P3"]},
    )
    bundle = _bundle()
    with pytest.raises(stages.StageError):
        stages.run_arm_matrix(
            split, ledger, directory, _StubEvaluator(), bundle,
            stage="P4", split_name="test", seeds=(7,), budget=16,
        )
    # The same matrix runs once the caller admits it is not the frozen stage.
    subset = {"test": split["test"][:2]}
    summary = stages.run_arm_matrix(
        subset, ledger, directory, _StubEvaluator(), bundle,
        stage="P4", split_name="test", seeds=(7,), budget=16, arms=("SOBOL",),
        require_full_cap=False,
    )
    assert summary["n_trajectories"] == 2


def test_p3_matrix_runs_eight_val_tasks_seven_arms_two_seeds():
    split = task_mod.build_split()
    directory = _fresh_dir("p3run")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P3": contract.STAGE_BUDGETS["P3"]})
    bundle = _bundle()
    summary = stages.run_arm_matrix(
        split,
        ledger,
        directory,
        _StubEvaluator(),
        bundle,
        stage="P3",
        split_name="val",
        seeds=stages.P3_SEEDS,
        budget=stages.P3_BUDGET,
    )
    assert summary["n_trajectories"] == 8 * 7 * 2 == 112
    assert summary["charged"] == contract.STAGE_BUDGETS["P3"] == 3584
    assert set(summary["arms"]) == set(contract.ROUTE_A_ARMS)
    assert {row["task_id"] for row in summary["rows"]} == {task.task_id for task in split["val"]}
    for row in summary["rows"]:
        assert row["budget"] == 32
        assert 0 <= row["n_valid"] <= 32


def test_arm_matrix_records_which_arms_actually_learned():
    split = task_mod.build_split()
    directory = _fresh_dir("p3learn")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P3": contract.STAGE_BUDGETS["P3"]})
    summary = stages.run_arm_matrix(
        split, ledger, directory, _StubEvaluator(), _bundle(),
        stage="P3", split_name="val", seeds=(7,), budget=16,
        arms=(contract.ARM_SOBOL, contract.ARM_CMTE), require_full_cap=False,
    )
    by_arm = {row["arm"]: row for row in summary["rows"]}
    assert by_arm[contract.ARM_SOBOL]["initial_guided_kind"] == "NON_LEARNING_POOL"
    assert by_arm[contract.ARM_CMTE]["initial_guided_kind"] == "MODEL_GUIDED_DIVERSE"


def test_stage_failure_rows_still_consume_their_budget():
    split = task_mod.build_split()
    directory = _fresh_dir("p3fail")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P3": contract.STAGE_BUDGETS["P3"]})
    summary = stages.run_arm_matrix(
        split, ledger, directory, _StubEvaluator(fail_every=3), _bundle(),
        stage="P3", split_name="val", seeds=(7,), budget=16, arms=(contract.ARM_SOBOL,),
        require_full_cap=False,
    )
    assert summary["charged"] == 8 * 16
    assert all(row["n_failed"] > 0 for row in summary["rows"])


def test_task_evaluate_fn_forwards_alpha_and_twist_not_a_solved_value():
    split = task_mod.build_split()
    task = split["test"][0]
    directory = _fresh_dir("bind")
    ledger = _ledger(os.path.join(directory, "ledger"), {"P2": 10})
    evaluate = stages.task_evaluate_fn(_StubEvaluator(), ledger, "P2", task)
    design = stages.sealed_query_designs(task, count=1)[0]
    record = evaluate(design)
    assert record["alpha_deg"] == pytest.approx(task.alpha_deg)
    assert record["fixed_spanwise_twist_deg"] == pytest.approx(task.fixed_spanwise_twist_deg)
    assert ledger.per_stage_charged["P2"] == 1


def _bundle():
    from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod

    class _ParamExpert:
        def __init__(self, offset):
            self.offset = float(offset)

        def frozen_initial_tensors(self):
            return [np.asarray([self.offset], dtype=float)]

        def frozen_initial_parameters(self):
            return [np.asarray([self.offset], dtype=float)]

        def adapt(self, features, targets, *, initial=None):
            base = self.offset if initial is None else float(np.asarray(initial[0]).reshape(-1)[0])
            return [np.asarray([base + 0.01 * float(np.mean(targets))], dtype=float)]

        def predict_with(self, features, tensors):
            base = float(np.asarray(tensors[0]).reshape(-1)[0])
            return base + 0.3 * np.asarray(features, dtype=float)[:, 0]

        def predict(self, features, *, parameters=None):
            values = self.frozen_initial_tensors() if parameters is None else parameters
            return self.predict_with(features, values)

        def save(self):
            return {"kind": "PARAM", "offset": self.offset}

    class _StubStacker:
        def predict(self, features):
            values = np.asarray(features, dtype=float)
            return 0.5 * values[:, 0] + 0.5 * values[:, 1]

        def to_dict(self):
            return {"kind": "STUB_LINEAR_STACKER"}

    model = crossfit_mod.FoldModel(
        fold=-1,
        normalizer=crossfit_mod.FoldNormalizer(-1, 0.25, 0.08, 32),
        jt=_ParamExpert(0.0),
        maml=_ParamExpert(0.05),
    )
    return arms.ArmsBundle(model=model, second_jt=_ParamExpert(0.02), stacker=_StubStacker())