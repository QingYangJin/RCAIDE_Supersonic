"""Tests for the sealed test-query evaluation layer (no physics, no solver)."""

from __future__ import annotations

import json
import os
import shutil
import sys

import numpy as np
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import p2_eval
from research.concorde_metaopt.cmte1 import tasks as task_mod

_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(REPO_ROOT, "_pytmp", "cmte1_tests")
_COUNTER = [0]


def _fresh(tag):
    _COUNTER[0] += 1
    path = os.path.join(_ROOT, "p2_eval_%s_%03d" % (tag, _COUNTER[0]))
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


class _Predictor:
    """Deterministic stand-in: predicts the mean of the support labels."""

    def __init__(self, offset):
        self.offset = float(offset)
        self.conditioned = False

    def condition(self, task, support_designs, support_labels):
        self.conditioned = True
        self.level = float(np.mean(support_labels)) + self.offset

    def predict(self, task, designs):
        assert self.conditioned
        return np.full((len(designs),), self.level, dtype=np.float64)

    def info(self):
        return {"kind": "STUB"}


def _write_p2(p2_root, task, count=4, cl_offset=0.0):
    rows = []
    designs = task_mod.sample_designs(count, seed=11)
    for index, design in enumerate(designs):
        rows.append({
            "task_id": task.task_id,
            "query_index": index,
            "design": design,
            "feature": task_mod.design_feature(design).tolist(),
            "design_key": "k%d" % index,
            "alpha_deg": float(task.alpha_deg),
            "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
            "objective": -0.2,
            "cl": 0.2 + 0.01 * index + cl_offset,
            "status": "VALID",
        })
    os.makedirs(os.path.join(p2_root, "tasks"), exist_ok=True)
    path = os.path.join(p2_root, "tasks", "%s.json" % task.task_id)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"schema": "cmte1.stages.v1", "stage": "P2", "task_id": task.task_id,
                   "task_fingerprint": task_mod.task_fingerprint(task), "stratum": task.stratum,
                   "count": count, "rows": rows}, handle)
    return path


def _write_trajectory(trajectory_root, task, arm=contract.ARM_SOBOL, seed=contract.MODEL_SEEDS[0],
                      support_k=5):
    designs = task_mod.sample_designs(support_k, seed=12)
    history = []
    for index, design in enumerate(designs):
        history.append({"index": index, "design": design, "design_key": "h%d" % index,
                        "status": "VALID", "cl": 0.1 + 0.02 * index, "objective": -0.1})
    os.makedirs(trajectory_root, exist_ok=True)
    path = os.path.join(trajectory_root, "%s__%s__%d.json" % (task.task_id, arm, seed))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"task_id": task.task_id, "arm": arm, "seed": seed,
                   "history": history}, handle)
    return path


def test_sealed_queries_reads_the_block_and_rejects_a_bad_stage():
    root = _fresh("sealed")
    task = task_mod.CMTETask("tst_01", 5.0, 0.5, split="test", stratum="in_domain")
    _write_p2(root, task)
    block = p2_eval.sealed_queries(root, "tst_01")
    assert block["count"] == 4
    assert len(block["rows"]) == 4
    with pytest.raises(p2_eval.P2EvalError):
        p2_eval.sealed_queries(root, "tst_99")


def test_sealed_queries_rejects_a_wrong_stage_label():
    root = _fresh("stage")
    task = task_mod.CMTETask("tst_01", 5.0, 0.5, split="test")
    path = _write_p2(root, task)
    payload = json.load(open(path, encoding="utf-8"))
    payload["stage"] = "P4"
    json.dump(payload, open(path, "w", encoding="utf-8"))
    with pytest.raises(p2_eval.P2EvalError):
        p2_eval.sealed_queries(root, "tst_01")


def test_support_comes_from_the_first_recorded_evaluations():
    root = _fresh("support")
    task = task_mod.CMTETask("tst_02", 6.0, -0.5, split="test")
    _write_trajectory(root, task)
    support, labels = p2_eval.support_from_trajectory(root, "tst_02")
    assert support.shape == (5, 4)
    assert np.allclose(labels, [0.1, 0.12, 0.14, 0.16, 0.18])
    assert np.all((support >= 0.0) & (support <= 1.0))


def test_support_rejects_a_missing_trajectory_and_a_short_one():
    root = _fresh("short")
    task = task_mod.CMTETask("tst_03", 6.0, 0.0, split="test")
    with pytest.raises(p2_eval.P2EvalError):
        p2_eval.support_from_trajectory(root, "tst_03")
    _write_trajectory(root, task, support_k=2)
    with pytest.raises(p2_eval.P2EvalError):
        p2_eval.support_from_trajectory(root, "tst_03")


def test_evaluate_task_scores_every_arm_and_the_structural_baseline(monkeypatch):
    root = _fresh("eval")
    task = task_mod.CMTETask("tst_04", 5.0, 0.0, split="test", stratum="near_offset")
    block = {"rows": [
        {"design": {"a": 1}, "feature": [0.0, 0.0, 0.0, 0.0], "cl": 0.30, "status": "VALID"},
        {"design": {"a": 2}, "feature": [0.1, 0.0, 0.0, 0.0], "cl": 0.40, "status": "VALID"},
        {"design": {"a": 3}, "feature": [0.2, 0.0, 0.0, 0.0], "cl": 0.10, "status": "FAILED"},
    ]}
    monkeypatch.setattr(p2_eval.arms_mod, "build_predictor",
                        lambda arm, bundle: _Predictor(0.0 if arm == contract.ARM_COND_JT else 0.05))

    class _Structural:
        def predict(self, designs, alpha, twist):
            return np.asarray([0.3, 0.35, 0.2], dtype=np.float64)

    errors, targets, usable = p2_eval.evaluate_task(
        None, task, np.zeros((5, 4)), np.full(5, 0.35), block,
        arms=(contract.ARM_COND_JT, contract.ARM_CMTE), structural=_Structural(),
    )
    assert list(usable) == [True, True, False]
    assert errors[contract.ARM_COND_JT]["n_rows"] == 2
    # support mean is 0.35, so COND_JT predicts 0.35 flat and CMTE predicts 0.40 flat
    assert errors[contract.ARM_COND_JT]["mse"] == pytest.approx(0.5 * ((0.35 - 0.30) ** 2 + (0.35 - 0.40) ** 2))
    assert errors[contract.ARM_CMTE]["mse"] == pytest.approx(0.5 * ((0.40 - 0.30) ** 2 + (0.40 - 0.40) ** 2))
    assert errors[p2_eval.STRUCTURAL]["mse"] == pytest.approx(0.5 * ((0.3 - 0.3) ** 2 + (0.35 - 0.4) ** 2))


def test_evaluate_task_rejects_a_failed_query_block():
    task = task_mod.CMTETask("tst_05", 5.0, 0.0, split="test")
    block = {"rows": [{"design": {"a": 1}, "feature": [0.0, 0.0, 0.0, 0.0], "cl": None, "status": "FAILED"}]}
    with pytest.raises(p2_eval.P2EvalError):
        p2_eval.evaluate_task(None, task, np.zeros((5, 4)), np.zeros(5), block, arms=())


def test_summary_keeps_the_task_as_the_unit_and_splits_by_stratum():
    rows = [
        {"task_id": "t1", "stratum": "in_domain", "errors": {"A": {"mse": 1.0, "mae": 0.5, "n_rows": 4},
                                                             "B": {"mse": 3.0, "mae": 1.5, "n_rows": 4}}},
        {"task_id": "t2", "stratum": "far_offset", "errors": {"A": {"mse": 5.0, "mae": 2.0, "n_rows": 4},
                                                             "B": {"mse": 2.0, "mae": 1.0, "n_rows": 4}}},
    ]
    summary = p2_eval.summarise(rows, arms=("A", "B"), structural=False)
    assert summary["n_tasks"] == 2
    assert summary["per_arm"]["A"]["mean_task_mse"] == pytest.approx(3.0)
    assert summary["per_arm"]["A"]["median_task_mse"] == pytest.approx(3.0)
    assert summary["per_arm"]["B"]["mean_task_mse"] == pytest.approx(2.5)
    assert summary["by_stratum"]["in_domain"]["A"] == pytest.approx(1.0)
    assert summary["by_stratum"]["far_offset"]["B"] == pytest.approx(2.0)


def test_run_p2_eval_end_to_end_fits_support_from_trajectories(monkeypatch, tmp_path=None):
    root = _fresh("run")
    p2_root = os.path.join(root, "p2")
    p1_root = os.path.join(root, "p1")
    traj_root = os.path.join(root, "p4", "trajectories")
    os.makedirs(os.path.join(p1_root, "tasks"), exist_ok=True)
    # alpha and twist must not be collinear across tasks, or the alpha*twist block of the
    # structural baseline collapses onto the constant block and the fit is rank deficient
    twist = (-1.0, 0.9, -0.2, 1.5, 0.3, -0.7)
    source = [task_mod.CMTETask("src_%02d" % i, 3.0 + 0.8 * i, twist[i - 1], split="source")
              for i in range(1, 7)]
    tests = [task_mod.CMTETask("tst_01", 5.0, 0.0, split="test", stratum="in_domain"),
             task_mod.CMTETask("tst_02", 7.0, 1.5, split="test", stratum="far_offset")]
    for offset, task in enumerate(source):
        # every task gets its own lattice; reusing one lattice makes alpha*u and
        # twist*u collinear with u and the structural fit rank deficient
        designs = task_mod.sample_designs(20, seed=7 + offset)
        lines = []
        for index, design in enumerate(designs):
            lines.append(json.dumps({"design": design, "cl": 0.2 + 0.001 * index, "status": "VALID",
                                     "alpha_deg": task.alpha_deg,
                                     "fixed_spanwise_twist_deg": task.fixed_spanwise_twist_deg}))
        with open(os.path.join(p1_root, "tasks", "%s.jsonl" % task.task_id), "w",
                  encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    for task in tests:
        _write_p2(p2_root, task)
        _write_trajectory(traj_root, task)
    monkeypatch.setattr(p2_eval.arms_mod, "build_predictor",
                        lambda arm, bundle: _Predictor(0.0))
    payload = p2_eval.run_p2_eval(
        {"source": source, "test": tests}, p2_root=p2_root, p1_root=p1_root,
        trajectory_root=traj_root, bundle=None, arms=(contract.ARM_COND_JT,),
    )
    assert payload["summary"]["n_tasks"] == 2
    assert payload["structural_baseline"]["fitted"] is True
    assert payload["structural_baseline"]["n_train_rows"] == 120
    assert payload["support_k"] == 5
    assert set(payload["summary"]["by_stratum"]) == {"in_domain", "far_offset"}


def test_write_report_strips_prediction_vectors_and_is_deterministic():
    root = _fresh("write")
    payload = {"schema": p2_eval.SCHEMA, "rows": [{"errors": {"A": {"mse": 1.0}}}]}
    path = os.path.join(root, "p2_eval.json")
    first = p2_eval.write_report(payload, path)
    second = p2_eval.write_report(payload, path)
    assert first == second
    assert len(first) == 64
    stored = json.load(open(path, encoding="utf-8"))
    assert "predictions" not in stored["rows"][0]["errors"]["A"]
