"""Tests for the CMTE1 P6 sequential acquisition stage."""

from __future__ import annotations

import os
import shutil

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import p6
from research.concorde_metaopt.cmte1 import route_b
from research.concorde_metaopt.cmte1 import tasks as task_mod

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "_pytmp",
    "cmte1_tests",
)
_COUNTER = [0]


def _fresh_dir(tag):
    _COUNTER[0] += 1
    path = os.path.join(_TMP_ROOT, "p6_%s_%03d" % (tag, _COUNTER[0]))
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


class _StubEvaluator:
    """Deterministic surrogate CL, well conditioned on the design coordinates."""

    def __init__(self, fail_every=0):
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
            "design": dict(design),
            "status": contract.STATUS_VALID,
            "cached": False,
        }
        if self.fail_every and self.calls % self.fail_every == 0:
            record["status"] = contract.STATUS_SOLVER_FAILED
            record["diagnostics"] = "stub failure"
        else:
            values = np.asarray(task_mod.design_vector(design), dtype=float)
            record["cl"] = float(
                0.05 * float(alpha_deg)
                + 0.02 * float(fixed_spanwise_twist_deg)
                + 0.08 * values[0]
                + 0.02 * values[1]
            )
        ledger.reserve(stage, note="stub")
        ledger.settle(
            stage=stage,
            record=record,
            counters={"fresh_solver_evaluations": 1},
        )
        return record


def _split():
    return task_mod.build_split(seed=20261129)


def _tiny_split():
    split = _split()
    return {
        "source": list(split["source"])[:3],
        "val": list(split["val"])[:1],
        "test": list(split["test"])[:2],
    }


def _corpus(split):
    """A frozen-looking P1 corpus: 24 designs per source task."""
    from research.concorde_metaopt.cmte1 import m1

    tasks = {task.task_id: task for task in split["source"]}
    designs, labels, features = {}, {}, {}
    for offset, task in enumerate(split["source"]):
        grid = task_mod.sample_designs(24, seed=90 + offset, method="lhs")
        designs[task.task_id] = grid
        labels[task.task_id] = [
            0.05 * float(task.alpha_deg)
            + 0.02 * float(task.fixed_spanwise_twist_deg)
            + 0.08 * float(task_mod.design_vector(design)[0])
            for design in grid
        ]
        features[task.task_id] = [
            list(task_mod.design_feature(design)) for design in grid
        ]
    return m1.P1Corpus(tasks, designs, labels, features, manifest_digest="test")


def _ledger(directory, caps):
    from research.concorde_metaopt.cmte1 import ledger as ledger_mod

    full = dict(contract.STAGE_BUDGETS)
    full.update(caps)
    return ledger_mod.CMTE1Ledger(
        directory,
        stage_caps=full,
        total_cap=contract.TOTAL_BUDGET,
        resume=False,
    )


def test_p6_task_ids_are_the_frozen_first_twelve():
    split = _split()
    ids = p6.p6_task_ids(split)
    assert len(ids) == p6.N_TASKS == 12
    assert ids == [task.task_id for task in split["test"][:12]]
    assert len(set(ids)) == 12


def test_uses_model_bonus_separates_a0_from_a1():
    for group in contract.ROUTE_B_GROUPS:
        expected = group.startswith("A1")
        assert p6.uses_model_bonus(group) is expected
    with pytest.raises(p6.P6Error):
        p6.uses_model_bonus("A2_B9")


def test_cell_lattice_is_deterministic_and_seed_sensitive():
    split = _split()
    task = split["test"][0]
    first = p6.cell_lattice(task, 7)
    second = p6.cell_lattice(task, 7)
    assert first.shape == (p6.BUDGET, 4)
    assert np.array_equal(first, second)
    assert np.all(first >= 0.0) and np.all(first <= 1.0)
    other = p6.cell_lattice(task, 19)
    assert not np.array_equal(first, other)
    assert p6.cell_lattice(split["test"][1], 7).shape == (p6.BUDGET, 4)
    unique = {tuple(np.round(row, 9)) for row in first}
    assert len(unique) == first.shape[0]


def test_class_constant_bonus_carries_no_task_information():
    split = _split()
    lattice = p6.cell_lattice(split["test"][0], 7, size=32)
    bonus = p6.class_constant_bonus(lattice)
    assert bonus.shape == (32,)
    centre = np.full(4, 0.5)
    distance = np.sum((lattice - centre) ** 2, axis=1)
    assert int(np.argmax(bonus)) == int(np.argmin(distance))
    assert float(np.max(np.abs(bonus))) <= p6.BONUS_SCALE + 1e-12


def test_source_bank_lookup_is_a_pure_table_read():
    split = _tiny_split()
    corpus = _corpus(split)
    task = split["source"][0]
    lookup = p6.source_bank_lookup(corpus, task.task_id)
    design = corpus.task_designs[task.task_id][3]
    result = lookup(design)
    assert result["status"] == contract.STATUS_VALID
    assert result["bank_index"] == 3
    assert abs(result["cl"] - corpus.task_labels[task.task_id][3]) <= 1e-12
    with pytest.raises(p6.P6Error):
        p6.source_bank_lookup(corpus, "no_such_task")


def test_train_policy_updates_only_on_the_prefix():
    split = _tiny_split()
    corpus = _corpus(split)
    source = list(split["source"])
    policy, report = p6.train_policy(
        "A1_B1",
        corpus,
        task_order=source,
        bundle=None,
        epochs=1,
        budget=16,
        scale_by_task={
            task.task_id: p6.task_scale(corpus, task.task_id) for task in source
        },
    )
    assert report["episodes"] == len(source)
    assert report["config"]["meta_objective"] is True
    assert policy.gradient_steps > 0
    prefix_steps = max(1, int(round(16 * route_b.PREFIX_FRACTION)))
    assert policy.gradient_steps == prefix_steps * len(source)


def test_a0_groups_buy_no_model_signal_and_b0_never_adapts():
    split = _tiny_split()
    corpus = _corpus(split)
    source = list(split["source"])
    quiet, quiet_report = p6.train_policy(
        "A0_B0", corpus, task_order=source, bundle=None, epochs=1, budget=16
    )
    assert quiet.gradient_steps == 0
    assert quiet_report["config"]["adaptation_in_training"] is False

    adaptive, adaptive_report = p6.train_policy(
        "A0_B1", corpus, task_order=source, bundle=None, epochs=1, budget=16
    )
    assert p6.uses_model_bonus("A0_B1") is False
    assert adaptive_report["config"]["adaptation_in_training"] is True
    assert adaptive.gradient_steps > 0


def test_supervised_group_clones_instead_of_policy_gradient():
    split = _tiny_split()
    corpus = _corpus(split)
    source = list(split["source"])
    policy, report = p6.train_policy(
        "A1_SUPERVISED_POLICY_WITHOUT_META_OBJECTIVE",
        corpus,
        task_order=source,
        bundle=None,
        epochs=1,
        budget=16,
    )
    assert policy.gradient_steps == 0
    assert report["config"]["supervised_training"] is True
    assert np.any(np.abs(policy.weights) > 0.0)


def test_evaluate_cell_spends_exactly_the_frozen_budget():
    split = _tiny_split()
    task = split["test"][0]
    directory = _fresh_dir("cell")
    ledger = _ledger(directory, {"P6": 64})
    evaluator = _StubEvaluator()
    payload = p6.evaluate_cell(
        task,
        "A0_B0",
        route_b.AcquisitionPolicy(),
        p6._bind(evaluator, ledger, task),
        seed=7,
        budget=16,
        source_scale=0.5,
    )
    assert evaluator.calls == 16
    assert ledger.per_stage_charged["P6"] == 16
    assert payload["n_valid"] + payload["n_failed"] == 16
    assert payload["bonus"] == "NONE"
    assert len(payload["history"]) == 16
    assert payload["stage"] == "P6"
    assert payload["seed"] == 7


def test_evaluate_cell_buys_each_design_at_most_once():
    split = _tiny_split()
    task = split["test"][0]
    directory = _fresh_dir("unique")
    ledger = _ledger(directory, {"P6": 64})
    evaluator = _StubEvaluator()
    payload = p6.evaluate_cell(
        task,
        "A1_B1",
        route_b.AcquisitionPolicy(),
        p6._bind(evaluator, ledger, task),
        seed=19,
        budget=16,
        source_scale=0.4,
    )
    rows = [tuple(np.round(row["design_unit"], 12)) for row in payload["history"]]
    assert len(set(rows)) == len(rows) == 16


def test_evaluate_cell_raises_when_the_same_lattice_index_returns(monkeypatch):
    split = _tiny_split()
    task = split["test"][0]
    lattice = p6.cell_lattice(task, 7, size=16)
    repeat = dict(task_mod.design_from_feature(lattice[0]))

    def _fake_rollout(group, task_arg, lookup, **kwargs):
        lookup(repeat)
        lookup(repeat)
        raise AssertionError("the duplicate guard did not fire")

    monkeypatch.setattr(p6.route_b, "run_rollout", _fake_rollout)
    with pytest.raises(p6.P6Error):
        p6.evaluate_cell(
            task,
            "A0_B0",
            route_b.AcquisitionPolicy(),
            lambda design: {"status": contract.STATUS_VALID, "cl": 0.1},
            seed=7,
            budget=16,
        )


def test_prefix_scorer_falls_back_to_the_constant_while_warming_up():
    split = _tiny_split()
    task = split["test"][0]
    lattice = p6.cell_lattice(task, 7, size=16)
    history = [
        {
            "design_unit": list(lattice[i]),
            "cl": 0.1 + 0.01 * i,
            "status": contract.STATUS_VALID,
        }
        for i in range(3)
    ]
    scorer = p6.PrefixScorer(None, task, lattice)
    warm = scorer(4, history)
    assert np.allclose(warm, p6.class_constant_bonus(lattice))


def test_summarise_cells_reports_one_row_per_group():
    cells = [
        {"group": "A0_B0", "best_cl": 0.2, "suffix_return": 1.0, "n_failed": 0},
        {"group": "A0_B0", "best_cl": 0.4, "suffix_return": 2.0, "n_failed": 1},
        {"group": "A1_B1", "best_cl": 0.6, "suffix_return": 3.0, "n_failed": 0},
    ]
    summary = p6.summarise_cells(cells)
    assert set(summary["groups"]) == {"A0_B0", "A1_B1"}
    assert summary["groups"]["A0_B0"]["n_cells"] == 2
    assert abs(summary["groups"]["A0_B0"]["mean_best_cl"] - 0.3) <= 1e-12
    assert summary["groups"]["A0_B0"]["n_failed"] == 1
    assert abs(summary["groups"]["A1_B1"]["mean_suffix_return"] - 3.0) <= 1e-12


def test_run_p6_refuses_a_matrix_that_misses_the_frozen_cap():
    split = _tiny_split()
    directory = _fresh_dir("cap")
    ledger = _ledger(directory, {"P6": 10000})
    with pytest.raises(p6.P6Error):
        p6.run_p6(
            split,
            ledger,
            directory,
            _StubEvaluator(),
            _corpus(split),
            None,
            repeats=1,
            budget=16,
            require_full_cap=True,
        )
