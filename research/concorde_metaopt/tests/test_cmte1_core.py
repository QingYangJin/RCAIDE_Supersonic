"""Zero-physics tests for the CMTE1 core: tasks, experts, cross-fitting, calibration, gate.

Nothing here touches the aerodynamic solver: these tests must be runnable in
seconds and must fail loudly if the anti-leak rules rot.  The physics-facing
checks (fixed alpha, fixed area, L = qSCL) live in test_cmte1_evaluator.py.
"""

from __future__ import annotations

import math
import os

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import (
    contract,
    crossfit as crossfit_mod,
    experts as expert_mod,
    gate as gate_mod,
    support_calibration as calib_mod,
    tasks as task_mod,
)
from research.concorde_metaopt.meta_learning import maml as maml_mod

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


# -- task family ---------------------------------------------------------------


def test_split_sizes_and_strata():
    split = task_mod.build_split()
    assert len(split["source"]) == contract.N_SOURCE_TASKS == 32
    assert len(split["val"]) == contract.N_VAL_TASKS == 8
    assert len(split["test"]) == contract.N_TEST_TASKS == 24
    strata = [task.stratum for task in split["test"]]
    assert strata.count("in_domain") == 8
    assert strata.count("near_offset") == 8
    assert strata.count("far_offset") == 8
    # source tasks must be inside the source-condition box
    for task in split["source"] + split["val"]:
        assert task_mod.task_in_source_domain(task.alpha_deg, task.fixed_spanwise_twist_deg)
    # far-offset tasks must genuinely be further out than in-domain ones
    def score(task):
        return task_mod._offset_score(task.alpha_deg, task.fixed_spanwise_twist_deg)

    in_domain = [score(t) for t in split["test"] if t.stratum == "in_domain"]
    far = [score(t) for t in split["test"] if t.stratum == "far_offset"]
    assert max(in_domain) <= min(far)


def test_design_feature_roundtrip_and_bounds():
    designs = task_mod.sample_designs(16, seed=3, method="lhs")
    for design in designs:
        feature = task_mod.design_feature(design)
        assert feature.shape == (task_mod.DESIGN_DIM,)
        assert np.all(feature >= 0.0) and np.all(feature <= 1.0)
        restored = task_mod.design_from_feature(feature)
        for name in contract.ACTIVE_DESIGN_VARIABLES:
            assert math.isclose(restored[name], design[name], rel_tol=0.0, abs_tol=1e-12)


def test_sampler_methods_are_deterministic():
    for method in ("lhs", "uniform", "sobol"):
        first = task_mod.sample_designs(8, seed=11, method=method)
        second = task_mod.sample_designs(8, seed=11, method=method)
        assert first == second
    sobol = task_mod.sample_designs(64, seed=5, method="sobol")
    matrix = np.vstack([task_mod.design_feature(d) for d in sobol])
    assert np.all(matrix >= 0.0) and np.all(matrix <= 1.0)


def test_folds_balanced_and_disjoint():
    split = task_mod.build_split()
    ids = [task.task_id for task in split["source"]]
    folds = crossfit_mod.build_folds(ids)
    assert len(folds) == 4
    for fold in folds:
        assert len(fold.train_task_ids) == 24
        assert len(fold.eval_task_ids) == 8
    crossfit_mod.assert_folds_disjoint(folds)
    with pytest.raises(crossfit_mod.CrossFitError):
        folds[0].assert_task_is_oof(folds[0].train_task_ids[0])
    folds[0].assert_task_is_oof(folds[0].eval_task_ids[0])


# -- calibration maths ---------------------------------------------------------


def test_closed_form_weight_matches_optimum():
    deltas = [0.2, -0.1, 0.3, 0.05]
    residuals = [0.2, -0.1, 0.3, 0.05]
    w0 = 0.5
    lambda_k = 1.0
    weight = calib_mod.closed_form_weight(deltas, residuals, w0, lambda_k)
    # with b == d the unconstrained optimum is 1.0, shrunk towards w0
    d = np.asarray(deltas)
    expected = (np.mean(d * d) + lambda_k * w0) / (np.mean(d * d) + lambda_k)
    assert math.isclose(weight, expected, rel_tol=1e-12)


def test_closed_form_weight_clips_and_handles_empty():
    assert calib_mod.closed_form_weight([1.0], [10.0], 0.5, 0.0) == 1.0
    assert calib_mod.closed_form_weight([1.0], [-10.0], 0.5, 0.0) == 0.0
    assert calib_mod.closed_form_weight([], [], 0.37, 1.0) == pytest.approx(0.37)


def test_shrinkage_lambda_grows_for_small_k():
    assert calib_mod.shrinkage_lambda(5) == pytest.approx(1.0)
    assert calib_mod.shrinkage_lambda(2) > calib_mod.shrinkage_lambda(5)
    assert calib_mod.shrinkage_lambda(20) < calib_mod.shrinkage_lambda(5)


# -- gate ----------------------------------------------------------------------


def test_gate_features_whitelist_and_distance():
    task = task_mod.CMTETask("src_01", 5.0, 0.0)
    support = [task_mod.design_feature(task_mod.sample_designs(1, seed=1)[0]) for _ in range(5)]
    feature = gate_mod.gate_features(
        task,
        support,
        loo_error_jt=0.01,
        loo_error_maml=0.02,
        expert_disagreement=0.03,
        effective_support_k=5,
    )
    assert feature.shape == (len(gate_mod.GATE_FEATURE_NAMES),)
    assert np.all(np.isfinite(feature))
    inside = task_mod.CMTETask("tst_in", 5.0, 0.0)
    outside = task_mod.CMTETask("tst_out", 8.0, 2.0)
    d_in = gate_mod.gate_features(inside, support, loo_error_jt=0, loo_error_maml=0, expert_disagreement=0, effective_support_k=5)
    d_out = gate_mod.gate_features(outside, support, loo_error_jt=0, loo_error_maml=0, expert_disagreement=0, effective_support_k=5)
    assert d_out[2] > d_in[2]


def test_gate_prior_training_reduces_loss_and_stays_in_unit_interval():
    rng = np.random.default_rng(0)
    n = 240
    features = rng.random((n, len(gate_mod.GATE_FEATURE_NAMES)))
    jt = rng.normal(0.4, 0.05, size=n)
    maml = jt + rng.normal(0.0, 0.1, size=n)
    # the truth sits mostly on the JT side for small alpha
    truth = np.where(features[:, 0] < 0.5, jt, maml)
    config = gate_mod.GateConfig(steps=400, lr=5e-3, seed=3)
    prior = gate_mod.GatePrior(config).fit(features, jt, maml, truth)
    assert prior.fitted
    assert prior.history[-1] < prior.history[0]
    w = prior.prior(features)
    assert np.all(w >= 0.0) and np.all(w <= 1.0)
    # the ranking pairs must honour the frozen resolution
    targets = np.array([0.0, 5e-5, 1e-3])
    left, right, sign = gate_mod._ranking_pairs(targets, None, gate_mod.CL_RESOLUTION)
    # (0,1) differs by 5e-5 < resolution and is dropped; (0,2) and (1,2) are kept
    assert left.size == 2 and right.size == 2
    assert set(zip(left.tolist(), right.tolist())) == {(0, 2), (1, 2)}
    # index 0 is the lower target, so sign(y_0 - y_2) is negative
    assert np.all(sign == -1.0)


def test_gate_rejects_label_columns_outside_whitelist():
    task = task_mod.CMTETask("src_02", 4.0, -0.5)
    support = [task_mod.design_feature(task_mod.sample_designs(1, seed=2)[0])]
    with pytest.raises(gate_mod.GateError):
        gate_mod.gate_features(
            task,
            support,
            loo_error_jt=0.0,
            loo_error_maml=0.0,
            expert_disagreement=0.0,
            effective_support_k=-1,
        )


# -- experts and leave-one-out isolation ---------------------------------------


def _toy_fold_model(seed: int = 7):
    config = expert_mod.ExpertConfig(
        hidden_sizes=(16, 16),
        jt_steps=60,
        maml_steps=30,
        maml_inner_steps=3,
        maml_tasks_per_batch=4,
        maml_train_support_k=8,
        seed=seed,
    )
    split = task_mod.build_split()
    tasks = {task.task_id: task for task in split["source"][:8]}
    task_ids = sorted(tasks)
    designs = {task_id: task_mod.sample_designs(16, seed=100 + i) for i, task_id in enumerate(task_ids)}
    labels = {}
    for i, task_id in enumerate(task_ids):
        task = tasks[task_id]
        base = 0.35 + 0.01 * task.alpha_deg
        labels[task_id] = np.asarray(
            [base + 0.02 * v for v in task_mod.design_feature(designs[task_id][j])[0] for j in range(1)]
        ) if False else np.asarray(
            [
                base + 0.02 * task_mod.design_feature(design)[0] + 0.01 * task.fixed_spanwise_twist_deg
                for design in designs[task_id]
            ]
        )
    ids = task_ids[:6]
    fold = crossfit_mod.SourceFold(fold=0, train_task_ids=tuple(ids), eval_task_ids=tuple(task_ids[6:]))
    model = crossfit_mod.train_fold_model(
        fold,
        {task_id: designs[task_id] for task_id in ids},
        {task_id: labels[task_id] for task_id in ids},
        tasks,
        config,
    )
    return model, fold, tasks, designs, labels


def test_jt_adaptation_moves_predictions_but_keeps_frozen_weights():
    model, _fold, tasks, designs, labels = _toy_fold_model()
    task = tasks[sorted(tasks)[0]]
    support = designs[task.task_id][:5]
    y = labels[task.task_id][:5]
    frozen_before = [array.copy() for array in model.jt.frozen_initial_tensors()]
    adapted = model.jt.adapt(
        task_mod.stack_features(support, task),
        model.normalizer.transform(y).reshape(-1, 1),
    )
    frozen_after = model.jt.frozen_initial_tensors()
    for before, after in zip(frozen_before, frozen_after):
        assert np.array_equal(before, after), "adaptation must not mutate the frozen initialisation"
    assert any(not np.array_equal(a, b) for a, b in zip(frozen_before, adapted))


def test_leave_one_out_never_sees_the_held_out_label():
    model, _fold, tasks, designs, labels = _toy_fold_model()
    task = tasks[sorted(tasks)[0]]
    support = designs[task.task_id][:5]
    base = labels[task.task_id][:5].copy()
    first = calib_mod.loo_predictions(model, task, support, base)
    perturbed = base.copy()
    perturbed[2] = perturbed[2] + 10.0
    second = calib_mod.loo_predictions(model, task, support, perturbed)
    # Point 2 is excluded from its own refit, so its own prediction cannot move.
    # (The other points legitimately see y_2: it sits in *their* support sets.)
    a = first["jt_points"][2]
    b = second["jt_points"][2]
    assert a is not None and b is not None
    assert math.isclose(a, b, rel_tol=0.0, abs_tol=1e-12), (
        "leave-one-out leaked the held-out label into its own prediction"
    )
    c = first["maml_points"][2]
    d = second["maml_points"][2]
    assert c is not None and d is not None
    assert math.isclose(c, d, rel_tol=0.0, abs_tol=1e-12)
    # but the calibration weight must react, because y_2 enters the residual b_2
    w1 = calib_mod.calibrate(model, task, support, base, w0=0.5)["weight"]
    w2 = calib_mod.calibrate(model, task, support, perturbed, w0=0.5)["weight"]
    assert w1 != pytest.approx(w2)


def test_calibrate_degenerate_paths_are_deterministic():
    model, _fold, tasks, designs, labels = _toy_fold_model()
    task = tasks[sorted(tasks)[0]]
    # K < 3 -> prior only
    result = calib_mod.calibrate(
        model, task, designs[task.task_id][:2], labels[task.task_id][:2], w0=0.42
    )
    assert result["weight"] == pytest.approx(0.42)
    assert result["fallback_reason"].startswith("PRIOR_ONLY")
    assert result["frozen_initialisation"]["jt_fingerprint"]


def test_crossfit_returns_oof_rows_and_refuses_leaks():
    config = expert_mod.ExpertConfig(
        hidden_sizes=(16, 16),
        jt_steps=40,
        maml_steps=20,
        maml_inner_steps=2,
        maml_tasks_per_batch=3,
        maml_train_support_k=6,
        seed=5,
    )
    split = task_mod.build_split()
    ids = [task.task_id for task in split["source"][:8]]
    tasks = {task.task_id: task for task in split["source"][:8]}
    designs = {task_id: task_mod.sample_designs(64, seed=200 + i) for i, task_id in enumerate(ids)}
    labels = {
        task_id: np.asarray(
            [
                0.3 + 0.01 * tasks[task_id].alpha_deg + 0.02 * task_mod.design_feature(d)[0]
                for d in designs[task_id]
            ]
        )
        for task_id in ids
    }
    folds = crossfit_mod.build_folds(ids, seed=7)
    rows, models = crossfit_mod.cross_fit_oof(
        designs, labels, tasks, folds[:1], config, support_sizes=(5,), query_size=8, seed=3
    )
    assert models and rows
    assert all(row.task_id in folds[0].eval_task_ids for row in rows)
    assert all(math.isfinite(row.jt_prediction) for row in rows)
    summary = crossfit_mod.summarise_oof(rows)
    assert summary["by_support_k"][5]["n_rows"] == len(rows)


# -- FULL MAML gradient reachability ------------------------------------------


def test_full_maml_second_order_gradient_is_reachable():
    # build_small_model() is the FOMAML default; FULL_MAML needs first_order=False
    # explicitly, which is exactly what ExpertConfig(first_order=False) produces.
    config = maml_mod.MAMLConfig(
        input_dim=12,
        output_dim=2,
        hidden_sizes=(8, 8),
        inner_steps=1,
        tasks_per_batch=2,
        first_order=False,
        seed=11,
    )
    assert config.first_order is False
    model = maml_mod.MAMLModel(config, maml_mod.init_parameters(config, seed=11))
    rng = np.random.default_rng(0)
    episodes = []
    for index in range(2):
        support_x = rng.normal(size=(4, 12))
        support_y = rng.normal(size=(4, 2))
        query_x = rng.normal(size=(4, 12))
        query_y = rng.normal(size=(4, 2))
        episodes.append(
            maml_mod.TaskEpisode(support_x, support_y, query_x, query_y, task_id="toy_%d" % index)
        )
    result = maml_mod.finite_difference_gradient_check(model, episodes, mode="full")
    # the maml.py gate reports PASS (not VALID) when every coordinate clears the
    # relative tolerance; a NEGATIVE transfer between FULL and FOMAML is what the
    # ablation in test_fomaml_ablation_is_a_different_configuration guards.
    assert result["status"] == "PASS", result
    assert result["mode"] == "full"
    assert result["max_relative_error"] <= result["tolerance"]
    assert result["checks"], "FULL_MAML gate must report per-coordinate checks"


def test_fomaml_ablation_is_a_different_configuration():
    config = expert_mod.ExpertConfig(first_order=True, seed=3)
    assert config.maml_config().first_order is True
    main = expert_mod.ExpertConfig(first_order=False, seed=3)
    assert main.maml_config().first_order is False
    assert config.fingerprint() != main.fingerprint()
