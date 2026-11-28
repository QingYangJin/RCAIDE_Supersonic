"""Tests for the CMTE1 R-stage plan builder (no solver, no physics)."""
from __future__ import annotations

import json
import os

import pytest

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import ledger as ledger_mod
from research.concorde_metaopt.cmte1 import r_plan
from research.concorde_metaopt.cmte1 import r_stage
from research.concorde_metaopt.cmte1 import tasks as task_mod

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
_TMP = os.path.join(_REPO, "_pytmp", "cmte1_r_plan_tests")


def _fresh(tag):
    import shutil

    path = os.path.join(_TMP, tag)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


class _Corpus:
    """Small stand-in for m1.P1Corpus covering only what run_gap_fill reads."""

    def __init__(self, entries):
        self.tasks = {}
        self.task_designs = {}
        self.task_labels = {}
        for task_id, (task, designs, labels) in entries.items():
            self.tasks[task_id] = task
            self.task_designs[task_id] = list(designs)
            self.task_labels[task_id] = list(labels)


class _StubEvaluator:
    """Minimal fixed-alpha evaluator that books its own ledger rows."""

    def __init__(self, ledger, cl=0.25, fail_at=()):
        self.ledger = ledger
        self.cl = float(cl)
        self.fail_at = set(fail_at)
        self.calls = 0

    def evaluate(self, design, *, alpha_deg, fixed_spanwise_twist_deg, task_id="unset",
                 purpose="search", ledger=None, stage=None, use_cache=True):
        index = self.calls
        self.calls += 1
        if ledger is not None and stage is not None:
            ledger.reserve(stage, note="stub")
        if index in self.fail_at:
            record = {"status": "FAILED", "cl": None, "diagnostics": "stub failure"}
        else:
            record = {
                "status": "VALID",
                "cl": self.cl + 0.001 * float(alpha_deg),
                "sref_m2": contract.REFERENCE_AREA_M2,
                "alpha_deg": float(alpha_deg),
                "fixed_spanwise_twist_deg": float(fixed_spanwise_twist_deg),
            }
        if ledger is not None and stage is not None:
            counters = {"fresh_solver_evaluations": 1}
            if record["status"] != "VALID":
                counters = {"failed_attempts": 1}
            ledger.settle(stage=stage, record=record, counters=counters,
                          wall_seconds={"solver": 0.0, "total": 0.0})
        return record


def _ledger(directory, caps):
    full = dict(contract.STAGE_BUDGETS)
    full.update(caps)
    return ledger_mod.CMTE1Ledger(
        directory, stage_caps=full, total_cap=contract.TOTAL_BUDGET, resume=False
    )


def _p7_summary(directory, split):
    """Write a fake P7 summary with one entry per test task per arm."""
    arms = list(contract.ROUTE_A_ARMS) + ["BASELINE"]
    arm_best = {}
    for task in split["test"]:
        arm_best[task.task_id] = [
            {
                "arm": arm,
                "seed": 7,
                "design": {"aspect_ratio": 1.83, "sweep_1": 67.0,
                           "span_location_2": 0.480469, "chord_ratio_2": 0.408284},
                "cl": 0.3,
                "index": 5,
            }
            for arm in arms
        ]
    payload = {"schema": "cmte1.p7.v1", "stage": "P7", "arm_best": arm_best}
    path = os.path.join(directory, "p7_stage_summary.json")
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, indent=1, sort_keys=True))
        handle.write("\n")
    return path


def test_third_lattice_requests_cover_every_arm_best(tmp_path=None):
    split = task_mod.build_split()
    root = os.path.join(_TMP, "p7")
    path = _p7_summary(root, split)
    requests = r_plan.third_lattice_requests(path, split)
    assert len(requests) == contract.N_TEST_TASKS * (len(contract.ROUTE_A_ARMS) + 1)
    assert len(requests) == 192
    tags = {request["tag"] for request in requests}
    assert len(tags) == len(requests)
    for request in requests:
        assert set(request["design"]) == set(contract.ACTIVE_DESIGN_VARIABLES)


def test_third_lattice_requests_reject_missing_summary():
    split = task_mod.build_split()
    with pytest.raises(r_plan.RPlanError):
        r_plan.third_lattice_requests(os.path.join(_TMP, "does_not_exist.json"), split)


def test_replication_cells_are_frozen_and_fully_specified():
    split = task_mod.build_split()
    cells = r_plan.replication_cells(split)
    assert len(cells) == r_plan.REPLICATION_TASKS * len(r_plan.REPLICATION_ARMS) * len(r_plan.REPLICATION_SEEDS)
    assert len(cells) == 32
    total = sum(int(cell["budget"]) for cell in cells)
    assert total == 32 * r_plan.REPLICATION_BUDGET
    assert total <= r_stage.R_PURPOSES[r_plan.PURPOSE_MECHANISM_DEVELOPMENT]
    arms = sorted({cell["arm"] for cell in cells})
    assert arms == sorted(r_plan.REPLICATION_ARMS)
    seeds = sorted({cell["seed"] for cell in cells})
    assert seeds == sorted(r_plan.REPLICATION_SEEDS)
    for seed in seeds:
        assert seed not in contract.MODEL_SEEDS


def test_gap_fill_designs_are_unique_and_near_the_best():
    split = task_mod.build_split()
    task = split["source"][0]
    designs = task_mod.sample_designs(64, seed=4242, method="lhs")
    labels = [0.1 + 0.01 * index for index in range(len(designs))]
    out = r_plan.gap_fill_designs(task, designs, labels)
    assert len(out) == r_plan.GAP_FILL_PER_TASK
    keys = set()
    for design in out:
        assert set(design) == set(contract.ACTIVE_DESIGN_VARIABLES)
        for name in contract.ACTIVE_DESIGN_VARIABLES:
            lower, upper, _ = contract.DESIGN_BOUNDS[name]
            assert lower <= design[name] <= upper
        keys.add(tuple(round(design[name], 9) for name in contract.ACTIVE_DESIGN_VARIABLES))
    assert len(keys) == len(out)


def test_gap_fill_rejects_label_design_mismatch():
    split = task_mod.build_split()
    task = split["source"][0]
    designs = task_mod.sample_designs(8, seed=9, method="lhs")
    with pytest.raises(r_plan.RPlanError):
        r_plan.gap_fill_designs(task, designs, [1.0, 2.0])


def test_third_lattice_batch_books_exactly_one_evaluation_per_request():
    split = task_mod.build_split()
    directory = _fresh("third")
    ledger = _ledger(os.path.join(directory, "ledger"), {"R": 8})
    evaluator = _StubEvaluator(ledger)
    requests = [
        {
            "tag": "t1",
            "task_id": "tst_01",
            "design": {"aspect_ratio": 1.83, "sweep_1": 67.0,
                       "span_location_2": 0.480469, "chord_ratio_2": 0.408284},
            "alpha_deg": 5.0,
            "fixed_spanwise_twist_deg": 0.5,
        }
        for _ in range(4)
    ]
    rows = r_plan.run_third_lattice_batch(
        evaluator, ledger, requests, root_dir=os.path.join(directory, "r")
    )
    assert len(rows) == 4
    assert evaluator.calls == 4
    assert ledger.per_stage_charged["R"] == 4
    assert all(row["purpose"] == r_plan.PURPOSE_NUMERIC_REPAIR_REVERIFICATION for row in rows)
    assert ledger.assert_consistent()["problems"] == []


def test_gap_fill_batch_buys_the_frozen_number_of_designs():
    split = task_mod.build_split()
    directory = _fresh("gap")
    ledger = _ledger(os.path.join(directory, "ledger"), {"R": 50})
    evaluator = _StubEvaluator(ledger)
    designs = task_mod.sample_designs(32, seed=17, method="lhs")
    corpus = _Corpus({
        "src_01": (split["source"][0], designs, [0.2 + 0.001 * index for index in range(32)]),
        "src_02": (split["source"][1], designs, [0.3 + 0.001 * index for index in range(32)]),
    })
    rows = r_plan.run_gap_fill(
        corpus, evaluator, ledger, root_dir=os.path.join(directory, "r")
    )
    assert len(rows) == 2 * r_plan.GAP_FILL_PER_TASK
    assert ledger.per_stage_charged["R"] == len(rows)
    assert all(row["purpose"] == r_plan.PURPOSE_P1_GAP_FILL for row in rows)


def test_plan_document_lists_every_batch_and_fits_the_reserve():
    split = task_mod.build_split()
    directory = _fresh("plan")
    path = _p7_summary(os.path.join(directory, "p7"), split)
    requests = r_plan.third_lattice_requests(path, split)
    cells = r_plan.replication_cells(split)
    tasks = [task.task_id for task in split["source"]]
    digest = r_plan.write_plan(
        os.path.join(directory, "r_plan.json"),
        third_lattice_requests=requests,
        replication_cells=cells,
        gap_fill_tasks=tasks,
    )
    payload = json.load(open(os.path.join(directory, "r_plan.json"), encoding="utf-8"))
    assert payload["schema"] == r_plan.SCHEMA
    assert len(payload["batches"]) == 3
    total = sum(int(batch["count"]) for batch in payload["batches"])
    assert total == 192 + 1024 + 800
    assert total <= sum(r_stage.R_PURPOSES.values())
    assert len(digest) == 64


def test_replication_summary_reports_per_arm_means():
    rows = [
        {"arm": "CMTE", "best_cl": 0.30},
        {"arm": "CMTE", "best_cl": 0.32},
        {"arm": "COND_JT", "best_cl": 0.31},
    ]
    summary = r_plan.summarise_replication(rows)
    assert summary["n_rows"] == 3
    assert summary["by_arm"]["CMTE"]["n_cells"] == 2
    assert summary["by_arm"]["CMTE"]["mean_best_cl"] == pytest.approx(0.31)
    assert summary["by_arm"]["COND_JT"]["max_best_cl"] == pytest.approx(0.31)


def test_gap_fill_summary_ignores_failed_rows():
    rows = [{"cl": 0.2}, {"cl": None}, {"cl": 0.4}]
    summary = r_plan.summarise_gap_fill(rows)
    assert summary["n_rows"] == 3
    assert summary["n_valid"] == 2
    assert summary["best_cl"] == pytest.approx(0.4)