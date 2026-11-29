"""Tests for the CMTE#2 S3A development matrix."""

from __future__ import annotations

import json
import os

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import crossfit as crossfit1
from research.concorde_metaopt.cmte1 import m1 as m1_mod
from research.concorde_metaopt.cmte2 import arms_v2, contract, experts_v2, models, s3a, split as split_mod

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")


class _FixedLedger(object):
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


class _FakeEvaluator(object):
    # Deterministic stand-in: CL peaks at a known unit design.
    def __init__(self, ledger=None, peak=None):
        self.ledger = ledger
        self.calls = 0
        self.peak = np.asarray(peak if peak is not None else [0.5, 0.5, 0.5, 0.5], dtype=float)

    def evaluate(self, design, **kwargs):
        self.calls += 1
        if self.ledger is not None:
            self.ledger.reserve(str(kwargs.get("stage") or "S3A"), n=1, note="fake")
        unit = -np.ones(4)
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
    for seed in s3a.REPEAT_SEEDS:
        bundle, _record = models.build_seed_bundle(
            corpus, folds, seed=int(seed), config=_tiny_config(int(seed)), query_size=8
        )
        built[int(seed)] = bundle
    return built


def test_repeat_seeds_are_two_independent_model_seeds():
    assert s3a.REPEAT_SEEDS == tuple(contract.MODEL_SEEDS[:2])
    assert len(set(s3a.REPEAT_SEEDS)) == 2


def test_requested_budget_matches_the_frozen_product():
    split = split_mod.build_split()
    requested = s3a.requested_budget(
        split, arms=contract.ROUTE_A_ARMS, seeds=s3a.REPEAT_SEEDS, budget=s3a.BUDGET
    )
    assert requested == 8 * 4 * 2 * 64 == contract.STAGE_BUDGETS["S3A"]


def test_run_s3a_refuses_a_partial_matrix_when_the_cap_must_be_spent():
    split = split_mod.build_split()
    ledger = _FixedLedger()
    with pytest.raises(s3a.S3AError):
        s3a.run_s3a(
            split, ledger, os.path.join(REPO_ROOT, "_pytmp", "cmte2_s3a_partial"), _FakeEvaluator(), {},
            seeds=s3a.REPEAT_SEEDS, budget=16, require_full_cap=True
        )


def test_run_s3a_refuses_a_missing_bundle():
    split = split_mod.build_split()
    ledger = _FixedLedger()
    with pytest.raises(s3a.S3AError):
        s3a.run_s3a(
            split, ledger, os.path.join(REPO_ROOT, "_pytmp", "cmte2_s3a_missing"), _FakeEvaluator(), {},
            seeds=s3a.REPEAT_SEEDS, budget=16, require_full_cap=False
        )


def test_run_s3a_rejects_an_arm_outside_the_four(bundles):
    split = split_mod.build_split()
    ledger = _FixedLedger()
    with pytest.raises(arms_v2.ArmsV2Error):
        s3a.run_s3a(
            split, ledger, os.path.join(REPO_ROOT, "_pytmp", "cmte2_s3a_arms"), _FakeEvaluator(), bundles,
            seeds=s3a.REPEAT_SEEDS, budget=16, require_full_cap=False,
            arms=list(contract.ROUTE_A_ARMS) + ["TWO_JT_GATED_RANK"]
        )


def test_run_s3a_only_touches_validation_tasks(bundles):
    split = split_mod.build_split()
    sealed = {"source": split["source"], "val": list(split["test"]), "test": split["test"]}
    ledger = _FixedLedger()
    with pytest.raises(s3a.S3AError):
        s3a.run_s3a(
            sealed, ledger, os.path.join(REPO_ROOT, "_pytmp", "cmte2_s3a_sealed"), _FakeEvaluator(), bundles,
            seeds=s3a.REPEAT_SEEDS, budget=16, require_full_cap=False
        )


def test_run_s3a_writes_one_trajectory_per_cell(bundles):
    split = split_mod.build_split()
    two = {"source": split["source"], "val": list(split["val"])[:2], "test": split["test"]}
    ledger = _FixedLedger()
    evaluator = _FakeEvaluator(ledger)
    output = os.path.join(REPO_ROOT, "_pytmp", "cmte2_s3a_run")
    summary = s3a.run_s3a(
        two, ledger, output, evaluator, bundles,
        seeds=s3a.REPEAT_SEEDS, budget=16, require_full_cap=False
    )
    assert summary["n_trajectories"] == 2 * 4 * 2
    assert summary["charged"] == 2 * 4 * 2 * 16
    assert len(os.listdir(os.path.join(output, "trajectories"))) == summary["n_trajectories"]
    assert summary["ledger_consistency"]["problems"] == []
    for arm in contract.ROUTE_A_ARMS:
        assert sum(1 for row in summary["rows"] if row["arm"] == arm) == 4
    assert {row["seed"] for row in summary["rows"]} == set(s3a.REPEAT_SEEDS)
    with open(os.path.join(output, "s3a_summary.json"), encoding="utf-8") as handle:
        assert json.load(handle)["stage"] == "S3A"


def test_s3a_progress_reports_the_running_charge(bundles, capsys):
    split = split_mod.build_split()
    one = {"source": split["source"], "val": list(split["val"])[:1], "test": split["test"]}
    ledger = _FixedLedger()
    reporter = s3a.make_progress()
    s3a.run_s3a(
        one, ledger, os.path.join(REPO_ROOT, "_pytmp", "cmte2_s3a_progress"), _FakeEvaluator(ledger), bundles,
        seeds=s3a.REPEAT_SEEDS, budget=16, require_full_cap=False, progress=reporter
    )
    out = capsys.readouterr().out.strip().splitlines()
    assert out and out[0].startswith("[S3A] ")
    assert json.loads(out[-1].split(" ", 1)[1])["charged"] == 8 * 16