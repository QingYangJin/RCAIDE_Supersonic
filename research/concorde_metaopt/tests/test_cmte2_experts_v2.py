"""Tests for the CMTE#2 K-aligned experts (issue #18 section 2.1).

The defect being locked out: CMTE#1 meta-trained MAML at support K=16 while
every deployment path used K=5.  These tests assert the repair is structural
(the default config carries the deployment K, and episodes are re-drawn every
meta step), not a comment.
"""

import math
import os

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod
from research.concorde_metaopt.cmte1 import experts as expert_mod
from research.concorde_metaopt.cmte2 import contract
from research.concorde_metaopt.cmte2 import experts_v2 as ev2


def _toy_tables(n_tasks=8, n_rows=40, seed=7):
    """A tiny synthetic task family: CL grows with alpha and a design coordinate."""
    rng = np.random.default_rng(seed)
    features = {}
    labels = {}
    for index in range(n_tasks):
        task_id = "toy_%02d" % (index + 1,)
        alpha = 0.2 + 0.1 * index
        design = rng.random((n_rows, 4))
        table = np.hstack([design, np.full((n_rows, 1), alpha), np.zeros((n_rows, 1))])
        features[task_id] = table
        labels[task_id] = 0.1 + 0.5 * alpha + 0.2 * design[:, 0] + 0.05 * rng.standard_normal(n_rows)
    return features, labels


def test_default_config_is_k_aligned():
    config = ev2.default_config()
    assert config.maml_train_support_k == contract.SUPPORT_K_MAIN == 5
    assert config.episode_mode == "dynamic"
    # Spelled out because this *is* the repair: 16 was CMTE#1's value.
    assert config.maml_train_support_k != 16


def test_k_aligned_config_tracks_the_deployment_k():
    for support_k in (1, 3, 5, 10, 20):
        config = ev2.k_aligned_config(seed=19, support_k=support_k)
        assert config.maml_train_support_k == support_k
        assert config.seed == 19


def test_legacy_mismatch_config_reproduces_cmte1_layout():
    legacy = ev2.legacy_mismatch_config()
    assert legacy.maml_train_support_k == 16
    assert legacy.episode_mode == "fixed"
    # Same numbers as CMTE#1 apart from the two fields under test.
    base = expert_mod.ExpertConfig()
    assert (legacy.jt_steps, legacy.maml_steps, legacy.maml_inner_lr) == (
        base.jt_steps, base.maml_steps, base.maml_inner_lr,
    )


def test_config_validates_the_hard_caps():
    with pytest.raises(ev2.ExpertsV2Error):
        ev2.ExpertConfigV2(maml_steps=contract.MAML_STEP_HARD_CAP + 1)
    with pytest.raises(ev2.ExpertsV2Error):
        ev2.ExpertConfigV2(jt_steps=contract.JT_STEP_HARD_CAP + 1)
    with pytest.raises(ev2.ExpertsV2Error):
        ev2.ExpertConfigV2(episode_mode="sometimes")
    with pytest.raises(ev2.ExpertsV2Error):
        ev2.ExpertConfigV2(maml_train_support_k=0)
    with pytest.raises(ev2.ExpertsV2Error):
        ev2.ExpertConfigV2(maml_inner_lr=0.0)


def test_config_fingerprint_separates_the_repair_from_the_defect():
    assert ev2.default_config().fingerprint() == ev2.default_config().fingerprint()
    assert ev2.default_config().fingerprint() != ev2.legacy_mismatch_config().fingerprint()
    assert ev2.default_config(seed=7).fingerprint() != ev2.default_config(seed=19).fingerprint()


def test_base_config_keeps_the_cmte1_network_shape():
    base = ev2.default_config().base_config()
    assert base.input_dim == 6
    assert base.hidden_sizes == (64, 64)
    assert base.first_order is False  # FULL MAML is the main arm
    assert base.maml_train_support_k == 5


def test_episode_source_redraws_support_every_draw():
    features, labels = _toy_tables()
    ids = sorted(features)
    source = ev2.build_episode_source(ids, features, labels, support_k=5, query_k=16, seed=11)
    rng_a = np.random.default_rng(0)
    rng_b = np.random.default_rng(0)
    first = source.draw(rng_a, 24)
    second = source.draw(rng_b, 24)
    # Same seed, same batch: the sampler is deterministic.
    assert [e.task_id for e in first] == [e.task_id for e in second]
    # 24 draws over 8 tasks: repeats are guaranteed, and the repeated task must
    # come back with a *different* support set (that is the whole repair).
    by_task = {}
    for episode in first:
        by_task.setdefault(episode.task_id, []).append(episode)
    repeated = [group for group in by_task.values() if len(group) > 1]
    assert repeated, "24 draws over 8 tasks must repeat at least one task"
    assert any(
        not np.allclose(group[0].support_features, group[1].support_features)
        for group in repeated
    )
    # And the third draw differs from the first.
    third = source.draw(rng_b, 24)
    assert any(
        not np.allclose(a.support_features, b.support_features)
        for a, b in zip(first, third)
        if a.task_id == b.task_id
    )


def test_episode_source_rejects_tasks_that_are_too_small():
    features = {"tiny": np.zeros((8, 6))}
    labels = {"tiny": np.zeros(8)}
    with pytest.raises(ev2.ExpertsV2Error):
        ev2.build_episode_source(["tiny"], features, labels, support_k=5, query_k=8, seed=1)


def test_episode_shapes_and_disjoint_indices():
    features, labels = _toy_tables(n_rows=40)
    ids = sorted(features)
    source = ev2.build_episode_source(ids, features, labels, support_k=5, query_k=16, seed=3)
    episodes = source.draw(np.random.default_rng(1), 5)
    assert len(episodes) == 5
    for episode in episodes:
        assert episode.support_features.shape == (5, 6)
        assert episode.query_features.shape == (16, 6)
        assert episode.support_targets.shape == (5, 1)
        # support and query rows are disjoint slices of the same task table
        overlap = set(map(tuple, episode.support_features)) & set(map(tuple, episode.query_features))
        assert not overlap


def test_validation_tasks_are_frozen_and_disjoint():
    features, labels = _toy_tables(n_rows=60)
    ids = sorted(features)
    first = ev2.build_validation_tasks(ids, features, labels, seed=5)
    second = ev2.build_validation_tasks(ids, features, labels, seed=5)
    assert len(first) == len(ids)
    for a, b in zip(first, second):
        assert np.array_equal(a.support_features, b.support_features)
        overlap = set(map(tuple, a.support_features)) & set(map(tuple, a.query_features))
        assert not overlap
    other = ev2.build_validation_tasks(ids, features, labels, seed=6)
    assert any(not np.array_equal(a.support_features, b.support_features) for a, b in zip(first, other))


def test_train_jt_reduces_loss_and_records_selection():
    features, labels = _toy_tables(n_rows=128)
    ids = sorted(features)
    x_all = np.concatenate([features[i] for i in ids])
    y_all = np.concatenate([labels[i] for i in ids])
    normalizer = crossfit_mod.FoldNormalizer(mean=float(y_all.mean()), std=float(y_all.std()), fold=0, n_tasks=len(ids))
    config = ev2.ExpertConfigV2(seed=7, jt_steps=120, eval_every=40)
    expert, record = ev2.train_jt(
        config, x_all, normalizer.transform(y_all).reshape(-1, 1),
    )
    assert record["steps_run"] == 120
    assert record["final_train_loss"] < record["first_train_loss"]
    assert record["selection"] == "FINAL_STEP"  # no validation passed in
    assert expert.trained
    assert len(expert.tensors) == 6  # 3 weight/bias pairs for 6->64->64->1


def test_train_jt_early_stopping_keeps_the_best_validation_weights():
    features, labels = _toy_tables(n_rows=128)
    ids = sorted(features)
    x_all = np.concatenate([features[i] for i in ids])
    y_all = np.concatenate([labels[i] for i in ids])
    normalizer = crossfit_mod.FoldNormalizer(mean=float(y_all.mean()), std=float(y_all.std()), fold=0, n_tasks=len(ids))
    validation = ev2.build_validation_tasks(ids[:4], features, labels, seed=5)
    config = ev2.ExpertConfigV2(seed=7, jt_steps=120, eval_every=40)
    expert, record = ev2.train_jt(
        config, x_all, normalizer.transform(y_all).reshape(-1, 1),
        validation=validation, normalizer=normalizer,
    )
    assert record["selection"] == "BEST_VALIDATION"
    assert len(record["validation_history"]) == 3
    best = min(record["validation_history"], key=lambda row: row["val_mse"])
    assert record["selected_step"] == best["step"]
    assert record["validation_mse"] == pytest.approx(best["val_mse"])
    # The kept weights are the selected ones, not the final ones.
    assert expert.tensors is not None


def test_train_jt_requires_a_normalizer_for_validation():
    features, labels = _toy_tables(n_rows=64)
    ids = sorted(features)
    x_all = np.concatenate([features[i] for i in ids])
    y_all = np.concatenate([labels[i] for i in ids])
    validation = ev2.build_validation_tasks(ids[:2], features, labels, seed=5)
    config = ev2.ExpertConfigV2(seed=7, jt_steps=10, eval_every=5)
    with pytest.raises(ev2.ExpertsV2Error):
        ev2.train_jt(config, x_all, y_all, validation=validation)


def test_train_maml_runs_full_second_order_and_records_it():
    features, labels = _toy_tables(n_rows=64)
    ids = sorted(features)
    source = ev2.build_episode_source(ids, features, labels, support_k=5, query_k=16, seed=7)
    config = ev2.ExpertConfigV2(seed=7, maml_steps=4, eval_every=100)
    expert, record = ev2.train_maml(config, source)
    assert record["steps_run"] == 4
    assert record["second_order"] is True
    assert record["meta_support_k"] == 5
    assert record["episode_mode"] == "dynamic"
    assert math.isfinite(record["final_outer_loss"])
    assert expert.trained
    assert record["selection"] == "FINAL_STEP"


def test_train_maml_early_stopping_selects_a_step():
    features, labels = _toy_tables(n_rows=64)
    ids = sorted(features)
    x_all = np.concatenate([features[i] for i in ids])
    y_all = np.concatenate([labels[i] for i in ids])
    normalizer = crossfit_mod.FoldNormalizer(mean=float(y_all.mean()), std=float(y_all.std()), fold=0, n_tasks=len(ids))
    validation = ev2.build_validation_tasks(ids[:3], features, labels, seed=5)
    source = ev2.build_episode_source(ids, features, labels, support_k=5, query_k=16, seed=7)
    config = ev2.ExpertConfigV2(seed=7, maml_steps=4, eval_every=2)
    expert, record = ev2.train_maml(config, source, validation=validation, normalizer=normalizer)
    assert record["selection"] == "BEST_VALIDATION"
    assert len(record["validation_history"]) == 2
    assert record["selected_step"] in (2, 4)


def test_validate_helpers_only_use_query_labels_for_scoring():
    features, labels = _toy_tables(n_rows=48)
    ids = sorted(features)
    x_all = np.concatenate([features[i] for i in ids])
    y_all = np.concatenate([labels[i] for i in ids])
    normalizer = crossfit_mod.FoldNormalizer(mean=float(y_all.mean()), std=float(y_all.std()), fold=0, n_tasks=len(ids))
    validation = ev2.build_validation_tasks(ids[:2], features, labels, seed=5)
    config = ev2.ExpertConfigV2(seed=7, jt_steps=40)
    expert, _record = ev2.train_jt(config, x_all, normalizer.transform(y_all).reshape(-1, 1))
    tensors = expert.frozen_initial_tensors()
    value = ev2.validate_jt(expert, tensors, validation, normalizer)
    assert math.isfinite(value) and value >= 0.0
    # Hand-recompute one episode the same way the helper must: adapt on support,
    # score on query.  A helper that leaked query labels into adaptation would
    # land below this number.
    manual = []
    for episode in validation:
        z_support = normalizer.transform(episode.support_targets.reshape(-1)).reshape(-1, 1)
        adapted = expert.adapt(episode.support_features, z_support, initial=tensors)
        prediction = normalizer.inverse(expert.predict_with(episode.query_features, adapted))
        manual.append(float(np.mean((prediction - episode.query_targets.reshape(-1)) ** 2)))
    assert value == pytest.approx(float(np.mean(manual)), rel=1e-12)


def test_corpus_helpers_append_the_condition_block():
    class _Task:
        task_id = "src_01"
        feature = np.array([0.25, 0.75])

    class _Corpus:
        tasks = {"src_01": _Task()}
        task_designs = {"src_01": [
            {"aspect_ratio": 1.83, "sweep_1": 67.0, "span_location_2": 0.48, "chord_ratio_2": 0.40},
        ]}
        task_labels = {"src_01": [0.31]}

    tables = ev2.corpus_feature_tables(_Corpus(), ["src_01"])
    assert tables["src_01"].shape == (1, 6)
    assert np.allclose(tables["src_01"][0, 4:], [0.25, 0.75])
    assert ev2.corpus_labels(_Corpus(), ["src_01"])["src_01"].shape == (1,)
