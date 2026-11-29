"""Tests for the CMTE#2 S1 development stage (no aerodynamic evaluations)."""

from __future__ import annotations

import json
import math
import os

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import crossfit as crossfit1
from research.concorde_metaopt.cmte1 import m1 as m1_mod
from research.concorde_metaopt.cmte2 import contract, experts_v2, fusion, s1, split as split_mod

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")


def _tiny_config(seed: int = 7) -> experts_v2.ExpertConfigV2:
    return experts_v2.ExpertConfigV2(
        jt_steps=30,
        maml_steps=4,
        maml_inner_lr=1e-2,
        maml_inner_steps=3,
        maml_train_support_k=contract.SUPPORT_K_MAIN,
        maml_tasks_per_batch=2,
        eval_every=10,
        validate_on_val=False,
        seed=seed,
    )


@pytest.fixture(scope="module")
def mini():
    split = split_mod.build_split()
    ids = [task.task_id for task in split["source"]][:8]
    tasks = {task.task_id: task for task in split["source"] if task.task_id in ids}
    corpus = m1_mod.load_corpus(
        {"source": list(tasks.values())}, P1_ROOT, splits=("source",)
    )
    folds = crossfit1.build_folds(ids, seed=contract.CMTE1_SPLIT_SEED)
    config = _tiny_config()
    result = s1.cross_fit(corpus, folds[:2], config, query_size=8)
    return {
        "split": split,
        "corpus": corpus,
        "folds": folds,
        "config": config,
        "result": result,
    }


def test_selected_config_is_the_frozen_k5_choice():
    config = s1.selected_config()
    assert config.maml_train_support_k == contract.SUPPORT_K_MAIN == 5
    assert config.jt_steps == s1.JT_STEPS
    assert config.maml_steps == s1.MAML_STEPS
    assert config.maml_inner_lr == pytest.approx(1e-2)
    assert config.maml_inner_steps == 10
    assert tuple(config.hidden_sizes) == (64, 64)
    assert config.episode_mode == "dynamic"
    assert config.first_order is False
    assert config.validate_on_val is True
    assert config.fingerprint() == s1.selected_config().fingerprint()


def test_legacy_config_reproduces_the_cmte1_mismatch():
    config = s1.legacy_config()
    assert config.maml_train_support_k == 16
    assert config.episode_mode == "fixed"
    assert config.jt_steps == 600
    assert config.maml_steps == 400
    assert config.validate_on_val is False
    assert config.fingerprint() != s1.selected_config().fingerprint()


def test_condense_keeps_decisions_and_drops_curves(mini):
    _model, records, timing = s1.train_fold_model(
        mini["folds"][0], mini["corpus"], mini["config"]
    )
    condensed = s1._condense(records["jt"])
    assert "train_loss_curve" not in condensed
    assert "validation_history" not in condensed
    assert condensed["steps_run"] == 30
    assert set(timing) == {"jt_seconds", "maml_seconds", "n_rows", "n_tasks"}
    assert timing["n_rows"] == 6 * 256


def test_train_fold_model_never_trains_on_the_eval_tasks(mini):
    fold = mini["folds"][0]
    model, records, _timing = s1.train_fold_model(fold, mini["corpus"], mini["config"])
    assert isinstance(model, crossfit1.FoldModel)
    assert model.fold == fold.fold
    for task_id in fold.eval_task_ids:
        fold.assert_task_is_oof(task_id)
    with pytest.raises(crossfit1.CrossFitError):
        fold.assert_task_is_oof(fold.train_task_ids[0])
    labels = np.concatenate([
        np.asarray(mini["corpus"].task_labels[task_id], dtype=float)
        for task_id in fold.train_task_ids
    ])
    assert model.normalizer.mean == pytest.approx(float(np.mean(labels)))
    assert model.normalizer.std == pytest.approx(float(np.std(labels)))
    assert records["maml"]["meta_support_k"] == 5
    assert records["maml"]["second_order"] is True


def test_draw_instances_is_disjoint_and_reproducible(mini):
    fold = mini["folds"][0]
    rng_a = np.random.default_rng(11)
    rng_b = np.random.default_rng(11)
    first = s1.draw_instances(fold, mini["corpus"], rng_a, support_k=5, query_size=8)
    second = s1.draw_instances(fold, mini["corpus"], rng_b, support_k=5, query_size=8)
    for task_id in fold.eval_task_ids:
        a = first[task_id]
        b = second[task_id]
        assert list(a["support_index"]) == list(b["support_index"])
        assert list(a["query_index"]) == list(b["query_index"])
        assert len(a["support_index"]) == 5
        assert len(a["query_index"]) == 8
        assert not set(a["support_index"]) & set(a["query_index"])
        assert len(a["support_designs"]) == 5
        assert len(a["query_labels"]) == 8


def test_cross_fit_row_layout_and_neutral_mixture(mini):
    result = mini["result"]
    fold = mini["folds"][0]
    corpus = mini["corpus"]
    expected = sum(len(item) for item in [fold.eval_task_ids, mini["folds"][1].eval_task_ids]) * 8
    assert len(result["rows"]) == expected
    for row in result["rows"]:
        assert row.support_k == 5
        assert row.fused_prediction == pytest.approx(
            0.5 * (row.jt_prediction + row.maml_prediction)
        )
        assert row.weight == 0.5
        assert row.design_index in range(256)
        assert row.target == pytest.approx(
            float(corpus.task_labels[row.task_id][row.design_index])
        )
    assert len(result["models"]) == 2
    assert len(result["instances"]) == len(fold.eval_task_ids) * 2


def test_task_error_table_matches_manual_recomputation(mini):
    table = s1.task_error_table(mini["result"]["rows"])
    task_id = sorted(table)[0]
    rows = [row for row in mini["result"]["rows"] if row.task_id == task_id]
    target = np.asarray([row.target for row in rows], dtype=float)
    jt = np.asarray([row.jt_prediction for row in rows], dtype=float)
    expected = float(np.mean((jt - target) ** 2))
    assert table[task_id]["jt_mse"] == pytest.approx(expected)
    assert table[task_id]["n_rows"] == len(rows)
    assert "fused_spearman" in table[task_id]


def test_zero_shot_table_reports_both_experts(mini):
    table = s1.zero_shot_task_table(
        mini["result"]["zero_shot"], mini["result"]["instances"]
    )
    for task_id, block in table.items():
        assert block["jt_zero_shot_mse"] >= 0.0
        assert block["maml_zero_shot_mse"] >= 0.0
        assert math.isfinite(block["jt_zero_shot_mse"])


def test_gate_weight_table_is_bounded_and_source_only(mini):
    table, report, prior = s1.gate_weight_table(mini["result"]["rows"], mini["corpus"])
    assert table
    for value in table.values():
        assert 0.0 < value < 1.0
    assert report["n_rows"] == len(mini["result"]["rows"])
    assert report["w0_mean"] == pytest.approx(float(np.mean(list(table.values()))))
    assert prior.weights is not None


def test_lambda_key_formats_without_trailing_zeros():
    assert s1.lambda_key(0.0) == "0"
    assert s1.lambda_key(1e-3) == "0.001"
    assert s1.lambda_key(1.0) == "1"
    assert s1.lambda_key(1e-4) == "0.0001"


def test_calibration_grid_covers_every_lambda_and_the_legacy_rule(mini):
    corpus = mini["corpus"]
    result = mini["result"]
    w0_table, _report, _prior = s1.gate_weight_table(result["rows"], corpus)
    by_task = s1.models_by_task(result["models"], result["fold_records"])
    grid = (0.0, 1e-3, 1.0)
    calibration = s1.calibration_grid(
        result["rows"], by_task, result["instances"], corpus, w0_table, lambda_grid=grid
    )
    assert set(calibration) == set(result["instances"])
    for task_id, block in calibration.items():
        assert set(block["weights"]) == {s1.lambda_key(value) for value in grid}
        assert block["scale"] == pytest.approx(float(by_task[task_id].normalizer.std))
        assert block["effective_support_k"] <= block["requested_support_k"]
        assert "fallback_reason" in block["legacy"]
        scaled = block["mean_d_squared_scaled"]
        raw = block["mean_d_squared_raw"]
        assert scaled == pytest.approx(raw / block["scale"] ** 2, rel=1e-9)


def test_fused_errors_endpoints_recover_the_single_experts(mini):
    rows = mini["result"]["rows"]
    task_ids = sorted({row.task_id for row in rows})
    weights = {task_id: 0.0 for task_id in task_ids}
    zero = s1.fused_errors_for_weight(rows, weights)
    ones = s1.fused_errors_for_weight(rows, {task_id: 1.0 for task_id in task_ids})
    table = s1.task_error_table(rows)
    expected_jt = float(np.mean([table[task_id]["jt_mse"] for task_id in task_ids]))
    expected_maml = float(np.mean([table[task_id]["maml_mse"] for task_id in task_ids]))
    assert zero["mean_task_mse"] == pytest.approx(expected_jt)
    assert ones["mean_task_mse"] == pytest.approx(expected_maml)
    assert zero["n_tasks_better_than_jt"] == 0


def test_lambda_sweep_includes_legacy_control(mini):
    corpus = mini["corpus"]
    result = mini["result"]
    w0_table, _report, _prior = s1.gate_weight_table(result["rows"], corpus)
    by_task = s1.models_by_task(result["models"], result["fold_records"])
    grid = (0.0, 1e-3, 1.0)
    calibration = s1.calibration_grid(
        result["rows"], by_task, result["instances"], corpus, w0_table, lambda_grid=grid
    )
    sweep = s1.lambda_sweep(result["rows"], calibration, lambda_grid=grid)
    assert set(sweep) == {"0", "0.001", "1", "legacy_cmte1_rule"}
    legacy = sweep["legacy_cmte1_rule"]
    assert "legacy_reasons" in legacy
    assert legacy["n_tasks"] == len(calibration)
    for key in ("0", "0.001", "1"):
        assert sweep[key]["n_rejected"] + len(calibration) >= len(calibration)
        assert sweep[key]["n_rejected"] <= len(calibration)


def test_select_lambda_picks_the_lowest_mse_and_breaks_ties_upward():
    sweep = {
        "0": {"lambda_base": 0.0, "mean_task_mse": 1.0e-4, "n_tasks": 4, "n_rejected": 0},
        "0.001": {"lambda_base": 1e-3, "mean_task_mse": 9.0e-5, "n_tasks": 4, "n_rejected": 0},
        "0.01": {"lambda_base": 1e-2, "mean_task_mse": 9.0e-5, "n_tasks": 4, "n_rejected": 0},
        "legacy_cmte1_rule": {"lambda_base": 1.0, "mean_task_mse": 1e-9, "n_tasks": 4},
    }
    selection = s1.select_lambda(sweep)
    assert selection["selected_lambda_base"] == pytest.approx(1e-2)
    assert len(selection["ranking"]) == 3
    with pytest.raises(s1.S1Error):
        s1.select_lambda({"legacy_cmte1_rule": sweep["legacy_cmte1_rule"]})


def test_summarise_seeds_merges_rejection_counts(mini):
    corpus = mini["corpus"]
    result = mini["result"]
    block = s1.summarise_seed(7, result, corpus, lambda_grid=(0.0, 1e-3))
    assert block["n_tasks"] == len(result["instances"])
    assert block["totals"]["jt_mse"] > 0
    merged = s1.summarise_seeds([block, block], lambda_grid=(0.0, 1e-3))
    assert merged["n_seeds"] == 2
    assert merged["seeds"] == [7, 7]
    assert merged["experts"]["jt_mse"] == pytest.approx(block["totals"]["jt_mse"])
    assert merged["experts"]["maml_over_jt_error_ratio"] > 0
    key = s1.lambda_key(1e-3)
    assert merged["lambda_summary"][key]["n_rejected_total"] == 2 * block["lambda_sweep"][key]["n_rejected"]


def test_write_report_is_deterministic(tmp_path=None):
    directory = os.path.join(
        REPO_ROOT, "_pytmp", "cmte2_s1_reports"
    )
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "s1_report_test.json")
    payload = {"schema": "x", "value": 1.5, "nested": {"b": [1, 2, 3]}}
    first = s1.write_report(payload, path)
    second = s1.write_report(payload, path)
    assert first == second
    with open(path, encoding="utf-8") as handle:
        assert json.load(handle) == payload


def test_run_s1_end_to_end_reports_zero_aerodynamic_cost(monkeypatch, mini):
    source_tasks = [mini["corpus"].tasks[task_id] for task_id in sorted(mini["corpus"].tasks)]
    reduced = {"source": source_tasks, "val": [], "test": []}
    monkeypatch.setattr(s1.split_mod, "build_split", lambda: reduced)
    monkeypatch.setattr(
        s1.m1_mod,
        "load_corpus",
        lambda split, root, **kwargs: mini["corpus"],
    )
    payload = s1.run_s1(
        p1_root=P1_ROOT,
        seeds=(7,),
        config_factory=_tiny_config,
        lambda_grid=(0.0, 1e-3),
        query_size=8,
    )
    assert payload["schema"] == s1.SCHEMA
    assert payload["aerodynamic_evaluations"] == 0
    assert payload["support_k"] == 5
    assert payload["summary"]["n_seeds"] == 1
    assert len(payload["seeds"]) == 1
    assert payload["seeds"][0]["config"]["maml_train_support_k"] == 5
    assert payload["n_validation_tasks"] == 0
    assert set(payload["summary"]["lambda_summary"]) == {s1.lambda_key(0.0), s1.lambda_key(1e-3)}

def test_legacy_reproduction_extracts_the_published_block(monkeypatch):
    def fake_build_m1(split, root, **kwargs):
        report = {
            "fold_fingerprint": "abc123",
            "gate": {"gate_fingerprint": "def456"},
            "oof": {
                "by_support_k": {
                    5: {
                        "n_rows": 1024,
                        "n_tasks": 32,
                        "mean_task_mse_jt": 4.8e-06,
                        "mean_task_mse_maml": 1.6e-04,
                        "mean_task_mse_fused": 4.5e-05,
                        "maml_wins": 0,
                    }
                }
            },
        }
        return object(), report

    monkeypatch.setattr(s1.m1_mod, "build_m1", fake_build_m1)
    payload = s1.legacy_reproduction(p1_root=P1_ROOT)
    assert payload["fold_fingerprint"] == "abc123"
    assert payload["gate_fingerprint"] == "def456"
    assert payload["n_rows"] == 1024
    assert payload["maml_wins"] == 0
    assert payload["mean_task_mse_jt"] == pytest.approx(4.8e-06)
