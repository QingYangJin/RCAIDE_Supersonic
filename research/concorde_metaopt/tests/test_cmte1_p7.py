"""Tests for the CMTE1 P7 independent re-verification stage."""

from __future__ import annotations

import json
import os
import shutil

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import p7
from research.concorde_metaopt.cmte1 import tasks as task_mod

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "_pytmp",
    "cmte1_tests",
)
_COUNTER = [0]


def _fresh_dir(tag):
    _COUNTER[0] += 1
    path = os.path.join(_TMP_ROOT, "p7_%s_%03d" % (tag, _COUNTER[0]))
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


class _StubEvaluator:
    def __init__(self, lattice, fail_every=0):
        self.lattice = tuple(lattice)
        self.calls = 0
        self.fail_every = int(fail_every)

    def evaluate(
        self,
        design,
        *,
        alpha_deg,
        fixed_spanwise_twist_deg,
        task_id,
        purpose,
        ledger,
        stage,
        use_cache,
    ):
        self.calls += 1
        record = {
            "task_id": task_id,
            "purpose": purpose,
            "design": dict(design),
            "status": contract.STATUS_VALID,
            "lattice": list(self.lattice),
            "sref_m2": contract.REFERENCE_AREA_M2,
            "cached": False,
        }
        if self.fail_every and self.calls % self.fail_every == 0:
            record["status"] = contract.STATUS_SOLVER_FAILED
        else:
            values = np.asarray(task_mod.design_vector(design), dtype=float)
            density = float(self.lattice[0] * self.lattice[1]) / 200.0
            record["cl"] = float(
                (0.05 * float(alpha_deg) + 0.08 * values[0]) * (1.0 + 0.01 * density)
            )
        ledger.reserve(stage, note="stub")
        ledger.settle(stage=stage, record=record, counters={"fresh_solver_evaluations": 1})
        return record


def _ledger(directory, caps):
    from research.concorde_metaopt.cmte1 import ledger as ledger_mod

    full = dict(contract.STAGE_BUDGETS)
    full.update(caps)
    return ledger_mod.CMTE1Ledger(
        directory, stage_caps=full, total_cap=contract.TOTAL_BUDGET, resume=False
    )


def _tiny_split():
    split = task_mod.build_split(seed=20261129)
    return {
        "source": list(split["source"])[:2],
        "val": list(split["val"])[:1],
        "test": list(split["test"])[:2],
    }


def _write_p4(root, split, seeds, cl_by_arm):
    os.makedirs(os.path.join(root, "trajectories"), exist_ok=True)
    for task in split["test"]:
        for arm in contract.ROUTE_A_ARMS:
            for seed in seeds:
                history = []
                for index in range(4):
                    values = np.asarray(task_mod.design_vector(
                        {"aspect_ratio": 1.5 + 0.2 * index, "sweep_1": 62.0 + index,
                         "span_location_2": 0.36 + 0.01 * index, "chord_ratio_2": 0.32 + 0.01 * index}
                    ), dtype=float)
                    cl = float(cl_by_arm.get(arm, 0.2) + 0.001 * seed + 0.01 * index)
                    history.append(
                        {
                            "index": index,
                            "status": contract.STATUS_VALID,
                            "cl": cl,
                            "design": {
                                "aspect_ratio": float(values[0]),
                                "sweep_1": float(values[1]),
                                "span_location_2": float(values[2]),
                                "chord_ratio_2": float(values[3]),
                            },
                        }
                    )
                path = os.path.join(
                    root, "trajectories", "%s__%s__%d.json" % (task.task_id, arm, seed)
                )
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump({"task_id": task.task_id, "arm": arm, "seed": seed, "history": history}, handle)


def test_p7_budget_decomposition_matches_the_cap():
    report = p7.assert_p7_budget()
    assert report["total"] == report["cap"] == 1536
    assert report["split"] == {
        "ARM_BEST": 384,
        "ARM_BEST_REPEAT": 192,
        "RANDOM": 576,
        "BOUNDARY": 384,
    }


def test_baseline_design_is_the_real_baseline_not_a_corner():
    design = p7.baseline_design()
    assert set(design) == set(contract.ACTIVE_DESIGN_VARIABLES)
    for name, value in design.items():
        lower, upper, baseline = contract.DESIGN_BOUNDS[name]
        assert abs(float(value) - float(baseline)) <= 1e-12
        assert float(lower) < float(value) < float(upper)


def test_boundary_designs_are_the_sixteen_box_corners():
    corners = p7.boundary_designs()
    assert len(corners) == 16
    features = {tuple(np.round(task_mod.design_feature(corner), 12)) for corner in corners}
    assert len(features) == 16
    for feature in features:
        assert all(abs(value - 0.0) <= 1e-12 or abs(value - 1.0) <= 1e-12 for value in feature)


def test_random_controls_are_deterministic_per_task():
    split = _tiny_split()
    first = p7.random_designs(split["test"][0])
    second = p7.random_designs(split["test"][0])
    other = p7.random_designs(split["test"][1])
    assert len(first) == p7.RANDOM_PER_TASK
    assert [d["aspect_ratio"] for d in first] == [d["aspect_ratio"] for d in second]
    assert [d["aspect_ratio"] for d in first] != [d["aspect_ratio"] for d in other]


def test_load_arm_bests_takes_the_best_paired_seed_and_keeps_the_baseline():
    split = _tiny_split()
    root = _fresh_dir("p4")
    _write_p4(root, split, (7, 19), {"CMTE": 0.5, "SOBOL": 0.1})
    best = p7.load_arm_bests(root, split, seeds=(7, 19))
    assert set(best) == {task.task_id for task in split["test"]}
    for task_id, rows in best.items():
        assert len(rows) == len(contract.ROUTE_A_ARMS) + 1
        assert rows[-1]["arm"] == "BASELINE"
        cmte = [row for row in rows if row["arm"] == "CMTE"][0]
        assert cmte["seed"] == 19
        assert abs(cmte["cl"] - (0.5 + 0.001 * 19 + 0.01 * 3)) <= 1e-12


def test_load_arm_bests_refuses_a_missing_trajectory():
    split = _tiny_split()
    root = _fresh_dir("p4_missing")
    _write_p4(root, split, (7,), {})
    os.remove(os.path.join(root, "trajectories", "%s__CMTE__7.json" % split["test"][0].task_id))
    with pytest.raises(p7.P7Error):
        p7.load_arm_bests(root, split, seeds=(7,))


def test_run_p7_charges_exactly_the_frozen_cap(monkeypatch):
    split = task_mod.build_split(seed=20261129)
    directory = _fresh_dir("cap")
    ledger = _ledger(directory, {"P7": 1536})
    p4_root = _fresh_dir("p4_full")
    _write_p4(p4_root, split, contract.MODEL_SEEDS, {"CMTE": 0.4})
    evaluators = {
        p7.PRODUCTION_LATTICE: _StubEvaluator(p7.PRODUCTION_LATTICE),
        p7.VERIFICATION_LATTICE: _StubEvaluator(p7.VERIFICATION_LATTICE),
    }
    summary = p7.run_p7(
        split, ledger, directory, evaluators, p4_root=p4_root, require_full_cap=True
    )
    assert summary["charged"] == 1536 == ledger.per_stage_charged["P7"]
    assert summary["n_tasks"] == 24
    assert summary["summary"]["n_rows"] == 1536
    assert summary["summary"]["rows_by_kind"] == {
        "ARM_BEST": 384,
        "ARM_BEST_REPEAT": 192,
        "RANDOM": 576,
        "BOUNDARY": 384,
    }
    assert summary["budget"]["total"] == 1536


def test_run_p7_refuses_a_decomposition_that_misses_the_cap():
    split = _tiny_split()
    directory = _fresh_dir("short")
    ledger = _ledger(directory, {"P7": 1536})
    evaluators = {
        p7.PRODUCTION_LATTICE: _StubEvaluator(p7.PRODUCTION_LATTICE),
        p7.VERIFICATION_LATTICE: _StubEvaluator(p7.VERIFICATION_LATTICE),
    }
    with pytest.raises(p7.P7Error):
        p7.run_p7(
            split,
            ledger,
            directory,
            evaluators,
            p4_root=_fresh_dir("p4_short"),
            require_full_cap=True,
        )
