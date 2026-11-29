"""Tests for the frozen CMTE#2 route-A models (no aerodynamic evaluations)."""

from __future__ import annotations

import json
import os

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import crossfit as crossfit1
from research.concorde_metaopt.cmte1 import m1 as m1_mod
from research.concorde_metaopt.cmte2 import arms_v2, contract, experts_v2, models, s1, split as split_mod

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")


def _tiny_config(seed: int) -> "experts_v2.ExpertConfigV2":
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
def small_corpus():
    split = split_mod.build_split()
    ids = [task.task_id for task in split["source"]][:8]
    tasks = {task.task_id: task for task in split["source"] if task.task_id in ids}
    corpus = m1_mod.load_corpus({"source": list(tasks.values())}, P1_ROOT, splits=("source",))
    folds = crossfit1.build_folds(ids, seed=contract.CMTE1_SPLIT_SEED)[:2]
    return {"split": split, "corpus": corpus, "folds": folds, "ids": ids}


def test_pooled_experts_share_one_normaliser(small_corpus):
    model, record = models.train_pooled_experts(
        small_corpus["corpus"], _tiny_config(7), task_ids=small_corpus["ids"]
    )
    assert model.fold == -1
    assert record["n_tasks"] == len(small_corpus["ids"])
    assert record["n_rows"] == len(small_corpus["ids"]) * 256
    labels = np.concatenate([small_corpus["corpus"].task_labels[tid] for tid in small_corpus["ids"]])
    assert model.normalizer.mean == pytest.approx(float(np.mean(labels)))
    assert model.normalizer.std == pytest.approx(float(np.std(labels)))
    assert record["jt_seconds"] >= 0.0 and record["maml_seconds"] >= 0.0


def test_pooled_experts_refuse_an_unknown_task(small_corpus):
    with pytest.raises(models.ModelError):
        models.train_pooled_experts(
            small_corpus["corpus"], _tiny_config(7), task_ids=["src_99"]
        )


def test_seed_bundle_reports_the_frozen_scale_and_gate(small_corpus):
    bundle, record = models.build_seed_bundle(
        small_corpus["corpus"],
        small_corpus["folds"],
        seed=7,
        config=_tiny_config(7),
        lambda_base=1.0,
        support_k=contract.SUPPORT_K_MAIN,
        query_size=8,
    )
    assert isinstance(bundle, arms_v2.ArmsBundleV2)
    assert bundle.scale == pytest.approx(bundle.model.normalizer.std)
    assert record["config_fingerprint"] == _tiny_config(7).fingerprint()
    assert record["fold_fingerprint"] == crossfit1.fold_fingerprint(small_corpus["folds"])
    assert record["n_tasks_oof"] == 4
    assert 0.0 < record["w0_mean"] < 1.0
    assert bundle.gate_prior is not None and bundle.gate_prior.weights is not None
    assert bundle.metadata["lambda_base"] == pytest.approx(1.0)


def test_seed_bundle_refuses_a_mismatched_config_seed(small_corpus):
    with pytest.raises(models.ModelError):
        models.build_seed_bundle(
            small_corpus["corpus"],
            small_corpus["folds"],
            seed=7,
            config=_tiny_config(19),
        )


def test_write_and_load_bundle_round_trip(small_corpus, root_dir=None):
    import tempfile

    directory = tempfile.mkdtemp(prefix="cmte2_models_")
    try:
        bundle, record = models.build_seed_bundle(
            small_corpus["corpus"],
            small_corpus["folds"],
            seed=7,
            config=_tiny_config(7),
            query_size=8,
        )
        payload = models.write_bundle(bundle, record, directory)
        assert payload["bundle_pickle"] == "bundle.pkl"
        assert os.path.exists(os.path.join(directory, "bundle.pkl"))
        reloaded = models.load_bundle(directory)
        assert reloaded.scale == pytest.approx(bundle.scale)
        assert reloaded.lambda_base == pytest.approx(bundle.lambda_base)
        report = models.load_report(directory)
        assert report["seed"] == 7
        with open(os.path.join(directory, "model_report.json"), encoding="utf-8") as handle:
            assert json.load(handle)["bundle_pickle"] == "bundle.pkl"
    finally:
        import shutil

        shutil.rmtree(directory, ignore_errors=True)


def test_load_bundle_reports_a_missing_directory():
    import tempfile

    directory = tempfile.mkdtemp(prefix="cmte2_models_empty_")
    import shutil

    shutil.rmtree(directory, ignore_errors=True)
    with pytest.raises(models.ModelError):
        models.load_bundle(directory)


def test_bundle_directory_is_seeded():
    assert models.bundle_directory("/tmp/models", 19).replace("\\", "/").endswith("models/seed_19")


def test_build_all_writes_one_bundle_per_seed_and_resumes(small_corpus):
    import shutil
    import tempfile

    root = tempfile.mkdtemp(prefix="cmte2_models_all_")
    try:
        first = models.build_all(
            P1_ROOT,
            root,
            seeds=(7,),
            split=small_corpus["split"],
            config_factory=_tiny_config,
            query_size=8,
        )
        assert first["aerodynamic_evaluations"] == 0
        assert first["n_seeds"] == 1
        assert first["split_fingerprint"] == split_mod.split_fingerprint()
        index_path = os.path.join(root, "models_index.json")
        assert os.path.exists(index_path)
        bundle_path = os.path.join(models.bundle_directory(root, 7), "bundle.pkl")
        assert os.path.exists(bundle_path)
        before = os.path.getmtime(bundle_path)
        second = models.build_all(
            P1_ROOT,
            root,
            seeds=(7,),
            split=small_corpus["split"],
            config_factory=_tiny_config,
            query_size=8,
        )
        assert second["n_seeds"] == 1
        assert os.path.getmtime(bundle_path) == before
        assert second["models"][0]["seed"] == 7
    finally:
        shutil.rmtree(root, ignore_errors=True)
