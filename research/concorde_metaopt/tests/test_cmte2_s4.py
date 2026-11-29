"""Tests for the S4 primary route-A matrix (CMTE#2 issue #18 section 5).

The stage is the only place where the five repeats of the primary A experiment
must differ *only* in the frozen model bundle.  These tests pin that property:
the same optimisation seed, a sealed-test-only task split, an exact cap, and a
payload that records both seeds.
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
from research.concorde_metaopt.cmte2 import arms_v2, contract, experts_v2, models, s4  # noqa: E402
from research.concorde_metaopt.cmte2 import split as split_mod  # noqa: E402

P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")
TEST_SEEDS = (int(contract.MODEL_SEEDS[0]), int(contract.MODEL_SEEDS[1]))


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
            self.ledger.reserve(str(kwargs.get("stage") or "S4"), n=1, note="fake")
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


def test_repeat_seeds_are_the_five_model_seeds_and_one_optimisation_seed():
    assert s4.REPEAT_SEEDS == tuple(int(value) for value in contract.MODEL_SEEDS)
    assert len(set(s4.REPEAT_SEEDS)) == 5
    assert s4.S4_OPT_SEED == int(contract.CMTE1_SPLIT_SEED)


def test_requested_budget_matches_the_frozen_product():
    split = split_mod.build_split()
    requested = s4.requested_budget(
        split, arms=contract.ROUTE_A_ARMS, seeds=s4.REPEAT_SEEDS, budget=s4.BUDGET
    )
    assert requested == 24 * 4 * 5 * 64 == contract.STAGE_BUDGETS["S4"]


def test_run_s4_refuses_a_partial_matrix_when_the_cap_must_be_spent():
    split = split_mod.build_split()
    with pytest.raises(s4.S4Error):
        s4.run_s4(
            split, _FixedLedger(), _scratch("cmte2_s4_partial"), _FakeEvaluator(), {},
            seeds=TEST_SEEDS, budget=16, require_full_cap=True
        )


def test_run_s4_refuses_a_missing_bundle():
    split = split_mod.build_split()
    with pytest.raises(s4.S4Error) as info:
        s4.run_s4(
            split, _FixedLedger(), _scratch("cmte2_s4_missing"), _FakeEvaluator(), {},
            seeds=TEST_SEEDS, budget=16, require_full_cap=False
        )
    assert "bundle" in str(info.value)


def test_run_s4_only_accepts_the_sealed_test_split(bundles):
    split = split_mod.build_split()
    leaked = {"source": split["source"], "val": split["val"], "test": list(split["val"])[:2]}
    with pytest.raises(s4.S4Error) as info:
        s4.run_s4(
            leaked, _FixedLedger(), _scratch("cmte2_s4_leak"), _FakeEvaluator(), bundles,
            seeds=TEST_SEEDS, budget=16, require_full_cap=False
        )
    assert "sealed test split" in str(info.value)


def test_run_s4_writes_one_trajectory_per_cell_with_both_seeds(bundles):
    split = split_mod.build_split()
    two = {"source": split["source"], "val": split["val"], "test": list(split["test"])[:2]}
    ledger = _FixedLedger()
    output = _scratch("cmte2_s4_run")
    summary = s4.run_s4(
        two, ledger, output, _FakeEvaluator(ledger), bundles,
        seeds=TEST_SEEDS, budget=16, require_full_cap=False
    )
    assert summary["n_trajectories"] == 2 * 4 * 2
    assert summary["charged"] == 2 * 4 * 2 * 16
    assert summary["optimisation_seed"] == s4.S4_OPT_SEED
    assert len(os.listdir(os.path.join(output, "trajectories"))) == summary["n_trajectories"]
    assert summary["ledger_consistency"]["problems"] == []
    assert {row["model_seed"] for row in summary["rows"]} == set(TEST_SEEDS)
    assert {row["optimisation_seed"] for row in summary["rows"]} == {s4.S4_OPT_SEED}
    with open(os.path.join(output, "s4_summary.json"), encoding="utf-8") as handle:
        assert json.load(handle)["stage"] == "S4"


def test_repeats_share_the_initial_set_and_only_the_bundle_differs(bundles):
    split = split_mod.build_split()
    one = {"source": split["source"], "val": split["val"], "test": list(split["test"])[:1]}
    output = _scratch("cmte2_s4_pair")
    summary = s4.run_s4(
        one, _FixedLedger(), output, _FakeEvaluator(), bundles,
        seeds=TEST_SEEDS, budget=16, require_full_cap=False
    )
    assert summary["n_trajectories"] == 4 * 2
    support = {}
    for seed in TEST_SEEDS:
        path = os.path.join(
            output, "trajectories", "%s__%s__%d.json" % (one["test"][0].task_id, contract.ARM_SOBOL, seed)
        )
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
        assert payload["seed"] == seed and payload["model_seed"] == seed
        assert payload["optimisation_seed"] == s4.S4_OPT_SEED
        support[int(seed)] = [tuple(round(float(value), 12) for value in row) for row in payload["initial"]["support"]]
    assert support[TEST_SEEDS[0]] == support[TEST_SEEDS[1]]


def test_resume_does_not_buy_the_same_cell_twice(bundles):
    split = split_mod.build_split()
    one = {"source": split["source"], "val": split["val"], "test": list(split["test"])[:1]}
    output = _scratch("cmte2_s4_resume")
    ledger = _FixedLedger()
    first = s4.run_s4(
        one, ledger, output, _FakeEvaluator(ledger), bundles,
        seeds=TEST_SEEDS, budget=16, require_full_cap=False
    )
    charged = dict(ledger.per_stage_charged)
    second = s4.run_s4(
        one, ledger, output, _FakeEvaluator(ledger), bundles,
        seeds=TEST_SEEDS, budget=16, require_full_cap=False, resume=True
    )
    assert dict(ledger.per_stage_charged) == charged
    assert second["n_trajectories"] == first["n_trajectories"]


def test_s4_progress_reports_the_running_charge(bundles, capsys):
    split = split_mod.build_split()
    one = {"source": split["source"], "val": split["val"], "test": list(split["test"])[:1]}
    ledger = _FixedLedger()
    s4.run_s4(
        one, ledger, _scratch("cmte2_s4_progress"), _FakeEvaluator(ledger), bundles,
        seeds=TEST_SEEDS, budget=16, require_full_cap=False, progress=s4.make_progress()
    )
    out = capsys.readouterr().out.strip().splitlines()
    assert out and out[0].startswith("[S4] ")
    assert json.loads(out[-1].split(" ", 1)[1])["charged"] == 4 * 2 * 16

