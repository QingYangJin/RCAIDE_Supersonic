"""Tests for the CMTE#2 route-A predictors (no aerodynamic evaluations)."""

from __future__ import annotations

import os

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import crossfit as crossfit1
from research.concorde_metaopt.cmte1 import m1 as m1_mod
from research.concorde_metaopt.cmte2 import arms_v2, contract, fusion, models, s1, split as split_mod

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")


def _tiny_config(seed: int = 7):
    from research.concorde_metaopt.cmte2 import experts_v2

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
def bundle():
    split = split_mod.build_split()
    ids = [task.task_id for task in split["source"]][:8]
    tasks = {task.task_id: task for task in split["source"] if task.task_id in ids}
    corpus = m1_mod.load_corpus({"source": list(tasks.values())}, P1_ROOT, splits=("source",))
    folds = crossfit1.build_folds(ids, seed=contract.CMTE1_SPLIT_SEED)[:2]
    built, record = models.build_seed_bundle(
        corpus, folds, seed=7, config=_tiny_config(), lambda_base=1.0, support_k=contract.SUPPORT_K_MAIN, query_size=8
    )
    support_task = split["val"][0]
    # corpus.task_features stores the 4-D unit design encoding, which is exactly
    # what the arm predictors take; the 6-D stack is only for the expert nets.
    support_rows = np.asarray(corpus.task_features[ids[0]], dtype=float)[: contract.SUPPORT_K_MAIN]
    support_labels = np.asarray(corpus.task_labels[ids[0]], dtype=float)[: contract.SUPPORT_K_MAIN]
    query_rows = np.asarray(corpus.task_features[ids[0]], dtype=float)[-8:]
    return {
        "split": split,
        "corpus": corpus,
        "folds": folds,
        "bundle": built,
        "record": record,
        "task": support_task,
        "support": [row.tolist() for row in support_rows],
        "labels": [float(v) for v in support_labels],
        "query": [row.tolist() for row in query_rows],
    }


def test_bundle_rejects_a_non_positive_scale(bundle):
    with pytest.raises(arms_v2.ArmsV2Error):
        arms_v2.ArmsBundleV2(model=bundle["bundle"].model, gate_prior=None, scale=0.0, lambda_base=1.0)


def test_bundle_rejects_a_negative_lambda(bundle):
    with pytest.raises(arms_v2.ArmsV2Error):
        arms_v2.ArmsBundleV2(model=bundle["bundle"].model, gate_prior=None, scale=0.1, lambda_base=-1e-3)


def test_bundle_to_dict_records_the_frozen_scale(bundle):
    payload = bundle["bundle"].to_dict()
    assert payload["schema"] == arms_v2.SCHEMA
    assert payload["scale"] == pytest.approx(bundle["bundle"].scale)
    assert payload["lambda_base"] == pytest.approx(1.0)
    assert set(payload) >= {"normalizer", "jt", "maml", "gate_prior", "metadata"}


def test_build_predictor_returns_none_only_for_the_sobol_reference(bundle):
    assert arms_v2.build_predictor(contract.ARM_SOBOL, None) is None
    assert arms_v2.build_predictor(contract.ARM_SOBOL, bundle["bundle"]) is None


def test_build_predictor_requires_a_bundle_for_a_learning_arm():
    with pytest.raises(arms_v2.ArmsV2Error):
        arms_v2.build_predictor(contract.ARM_COND_JT, None)


def test_build_predictor_rejects_an_arm_that_is_not_in_this_campaign(bundle):
    with pytest.raises(arms_v2.ArmsV2Error):
        arms_v2.build_predictor("TWO_JT_GATED_RANK", bundle["bundle"])


def test_validate_arms_accepts_the_four_contract_arms():
    assert arms_v2.validate_arms() == list(contract.ROUTE_A_ARMS)
    assert len(arms_v2.validate_arms()) == 4


def test_validate_arms_refuses_a_fifth_ensemble_arm():
    with pytest.raises(arms_v2.ArmsV2Error):
        arms_v2.validate_arms(list(contract.ROUTE_A_ARMS) + ["EQUAL_JT_MAML"])


def test_predicting_before_conditioning_is_refused(bundle):
    predictor = arms_v2.build_predictor(contract.ARM_COND_JT, bundle["bundle"])
    with pytest.raises(arms_v2.ArmsV2Error):
        predictor.predict(bundle["task"], bundle["query"])


def test_jt_and_maml_predictors_read_the_two_experts_separately(bundle):
    jt_arm = arms_v2.build_predictor(contract.ARM_COND_JT, bundle["bundle"])
    maml_arm = arms_v2.build_predictor(contract.ARM_COND_MAML, bundle["bundle"])
    for arm in (jt_arm, maml_arm):
        arm.condition(bundle["task"], bundle["support"], bundle["labels"])
    jt_prediction = jt_arm.predict(bundle["task"], bundle["query"])
    maml_prediction = maml_arm.predict(bundle["task"], bundle["query"])
    assert jt_prediction.shape == maml_prediction.shape == (8,)
    shared_jt, shared_maml = jt_arm._expert_pair(bundle["task"], bundle["query"])
    assert np.allclose(jt_prediction, shared_jt)
    assert np.allclose(maml_prediction, shared_maml)


def test_cmte_predictor_solves_the_same_rule_as_fusion_code(bundle):
    predictor = arms_v2.build_predictor(contract.ARM_CMTE, bundle["bundle"])
    predictor.condition(bundle["task"], bundle["support"], bundle["labels"])
    designs = arms_v2.designs_from_features(bundle["support"])
    points = fusion.calibration_points(
        bundle["bundle"].model, bundle["task"], designs, bundle["labels"], scale=bundle["bundle"].scale
    )
    expected = fusion.weight_for_lambda(points, w0=predictor.w0, lambda_base=bundle["bundle"].lambda_base)
    assert predictor.weight == pytest.approx(fusion.predicted_weight(expected))
    assert predictor.calibration["lambda_k"] == pytest.approx(expected["lambda_k"])


def test_cmte_prediction_is_the_weighted_pair(bundle):
    predictor = arms_v2.build_predictor(contract.ARM_CMTE, bundle["bundle"])
    predictor.condition(bundle["task"], bundle["support"], bundle["labels"])
    jt, maml = predictor._expert_pair(bundle["task"], bundle["query"])
    fused = predictor.predict(bundle["task"], bundle["query"])
    assert np.allclose(fused, fusion.fuse(jt, maml, predictor.weight))
    if predictor.calibration.get("accepted"):
        assert 0.0 <= predictor.weight <= 1.0
    else:
        assert predictor.weight in (0.0, 1.0)


def test_cmte_predictor_reports_whether_the_fusion_was_accepted(bundle):
    predictor = arms_v2.build_predictor(contract.ARM_CMTE, bundle["bundle"])
    predictor.condition(bundle["task"], bundle["support"], bundle["labels"])
    info = predictor.info()
    assert info["kind"] == contract.ARM_CMTE
    assert "accepted" in info and "rejection_reason" in info
    assert info["lambda_base"] == pytest.approx(bundle["bundle"].lambda_base)
    assert len(info["gate_features"]) == 9