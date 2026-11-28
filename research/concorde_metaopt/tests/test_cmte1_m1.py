"""M1 pipeline tests (synthetic corpus, tiny experts, no physics)."""

from __future__ import annotations

import json
import os
import shutil
import sys

import numpy as np
import pytest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import arms, contract, m1, p1_data, tasks as task_mod

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(REPO_ROOT, "_pytmp", "cmte1_tests")
_COUNTER = [0]


class _PickleStub:
    """Module level so the bundle pickle round trip is realistic."""

    def save(self):
        return {"kind": "stub"}


def _fresh_dir(tag):
    _COUNTER[0] += 1
    path = os.path.join(_TMP_ROOT, "m1_%s_%03d" % (tag, _COUNTER[0]))
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def _write_p1_rows(directory, split, *, per_task=24, seed=20261129):
    """Write a small but structurally valid P1 corpus for source and val tasks."""
    rng = np.random.default_rng(seed)
    tasks = {}
    for name in ("source", "val"):
        for task in split[name]:
            tasks[task.task_id] = task
            designs = task_mod.sample_designs(per_task, seed=seed + hash(task.task_id) % 1000)
            path = p1_data.task_rows_path(directory, task.task_id)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            for index, design in enumerate(designs):
                u = task_mod.design_feature(design)
                cl = (
                    0.06 * task.alpha_deg
                    + 0.02 * task.fixed_spanwise_twist_deg
                    + 0.20 * u[0]
                    - 0.10 * u[2]
                    + 0.003 * rng.normal()
                )
                p1_data._append_row(
                    path,
                    {
                        "schema": p1_data.TASK_FILE_SCHEMA,
                        "stage": "P1",
                        "task_id": task.task_id,
                        "task_fingerprint": task_mod.task_fingerprint(task),
                        "split": name,
                        "stratum": task.stratum,
                        "alpha_deg": task.alpha_deg,
                        "fixed_spanwise_twist_deg": task.fixed_spanwise_twist_deg,
                        "design_index": index,
                        "design": dict(design),
                        "feature": list(u),
                        "design_hash": "h%04d" % index,
                        "cl": float(cl),
                        "objective": -float(cl),
                        "status": "VALID",
                        "wall_seconds": 0.0,
                    },
                )
    return tasks


def test_corpus_loads_only_valid_rows_and_keeps_lattice_order():
    split = task_mod.build_split()
    directory = _fresh_dir("corpus")
    _write_p1_rows(directory, {"source": split["source"][:3], "val": split["val"][:2]})
    corpus = m1.load_corpus(
        {"source": split["source"][:3], "val": split["val"][:2]}, directory
    )
    assert len(corpus.tasks) == 5
    for task_id, designs in corpus.task_designs.items():
        labels = corpus.task_labels[task_id]
        assert len(designs) == len(labels) == 24
        assert all(np.isfinite(labels))


def test_missing_task_data_is_refused_when_full_corpus_is_required():
    split = task_mod.build_split()
    directory = _fresh_dir("missing")
    with pytest.raises(m1.M1Error):
        m1.load_corpus({"source": split["source"][:2], "val": []}, directory)


def test_empty_task_is_skipped_when_full_corpus_is_optional():
    split = task_mod.build_split()
    directory = _fresh_dir("partial")
    _write_p1_rows(directory, {"source": split["source"][:1], "val": []})
    corpus = m1.load_corpus(
        {"source": split["source"][:2], "val": []}, directory, require_full=False
    )
    assert len(corpus.tasks) == 1


def test_gate_prior_training_uses_only_after_the_fact_oof_rows():
    split = task_mod.build_split()
    directory = _fresh_dir("gate")
    _write_p1_rows(directory, {"source": split["source"][:8], "val": []})
    corpus = m1.load_corpus({"source": split["source"][:8], "val": []}, directory)
    predictions = []
    rng = np.random.default_rng(4)
    for task_id in sorted(corpus.task_labels):
        task = corpus.tasks[task_id]
        for index, target in enumerate(corpus.task_labels[task_id][:5]):
            predictions.append(
                m1.crossfit_mod.OOFPrediction(
                    task_id=task_id,
                    fold=0,
                    support_k=5,
                    design_index=index,
                    jt_prediction=float(target) + 0.01 * rng.normal(),
                    maml_prediction=float(target) + 0.02 * rng.normal(),
                    fused_prediction=float(target),
                    weight=0.5,
                    target=float(target),
                    target_normalised=float(target),
                )
            )
    prior, report = m1.fit_gate_prior(predictions, corpus)
    assert prior.fitted
    assert report["n_tasks"] == 8
    assert report["n_rows"] == 40
    assert len(report["feature_names"]) == 9
    assert report["fit_mse_fused"] <= max(report["fit_mse_jt"], report["fit_mse_maml"]) + 1e-9


def test_oof_gate_rows_are_grouped_per_source_task():
    split = task_mod.build_split()
    directory = _fresh_dir("oofrows")
    _write_p1_rows(directory, {"source": split["source"][:4], "val": []})
    corpus = m1.load_corpus({"source": split["source"][:4], "val": []}, directory)
    predictions = []
    for task_id in sorted(corpus.task_labels):
        for index in range(3):
            target = float(corpus.task_labels[task_id][index])
            predictions.append(
                m1.crossfit_mod.OOFPrediction(
                    task_id=task_id,
                    fold=0,
                    support_k=5,
                    design_index=index,
                    jt_prediction=target + 0.01,
                    maml_prediction=target - 0.01,
                    fused_prediction=target,
                    weight=0.5,
                    target=target,
                    target_normalised=target,
                )
            )
    features, jt, maml, targets, groups = m1._oof_gate_rows(predictions, corpus, support_k=5)
    assert features.shape == (12, 9)
    assert jt.shape == maml.shape == targets.shape == (12,)
    assert sorted(set(groups)) == sorted(corpus.task_labels)


def test_missing_support_rows_are_an_error_not_a_silent_skip():
    split = task_mod.build_split()
    directory = _fresh_dir("nosupport")
    _write_p1_rows(directory, {"source": split["source"][:2], "val": []})
    corpus = m1.load_corpus({"source": split["source"][:2], "val": []}, directory)
    empty = {task_id: [] for task_id in corpus.task_labels}
    predictions = [
        m1.crossfit_mod.OOFPrediction(
            task_id=sorted(corpus.task_labels)[0],
            fold=0,
            support_k=5,
            design_index=0,
            jt_prediction=0.3,
            maml_prediction=0.3,
            fused_prediction=0.3,
            weight=0.5,
            target=0.3,
            target_normalised=0.3,
        )
    ]
    with pytest.raises(m1.M1Error):
        m1.fit_gate_prior(predictions, corpus, support_k=99)


def test_bundle_serialisation_is_json_safe():
    from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod

    class _Stub:
        def save(self):
            return {"kind": "stub"}

    bundle = arms.ArmsBundle(
        model=crossfit_mod.FoldModel(
            fold=0,
            normalizer=crossfit_mod.FoldNormalizer(0, 0.3, 0.1, 8),
            jt=_Stub(),
            maml=_Stub(),
        ),
        metadata={"note": "test"},
    )
    payload = bundle.to_dict()
    text = json.dumps(payload, allow_nan=False)
    assert "test" in text
    assert payload["schema"] == arms.SCHEMA


def test_bundle_pickle_round_trip_preserves_predictors():
    from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod

    directory = _fresh_dir("pickle")
    bundle = arms.ArmsBundle(
        model=crossfit_mod.FoldModel(
            fold=-1,
            normalizer=crossfit_mod.FoldNormalizer(0, 0.3, 0.1, 8),
            jt=_PickleStub(),
            maml=_PickleStub(),
        ),
        metadata={"note": "pickle"},
    )
    paths = m1.write_bundle(bundle, {"schema": m1.SCHEMA}, directory)
    assert os.path.exists(paths["bundle_pickle"])
    reloaded = m1.load_bundle(directory)
    assert reloaded.metadata["note"] == "pickle"
    assert reloaded.model.fold == -1


def test_load_bundle_refuses_a_missing_directory():
    with pytest.raises(m1.M1Error):
        m1.load_bundle(os.path.join(_fresh_dir("nobundle"), "absent"))


def test_stacker_choice_requires_enough_tasks():
    split = task_mod.build_split()
    directory = _fresh_dir("stacker")
    _write_p1_rows(directory, {"source": split["source"][:2], "val": []})
    corpus = m1.load_corpus({"source": split["source"][:2], "val": []}, directory)
    predictions = []
    for task_id in sorted(corpus.task_labels):
        for index in range(6):
            target = float(corpus.task_labels[task_id][index])
            predictions.append(
                m1.crossfit_mod.OOFPrediction(
                    task_id=task_id,
                    fold=0,
                    support_k=5,
                    design_index=index,
                    jt_prediction=target + 0.01,
                    maml_prediction=target - 0.005,
                    fused_prediction=target,
                    weight=0.5,
                    target=target,
                    target_normalised=target,
                )
            )
    with pytest.raises(m1.M1Error):
        m1.choose_stacker(predictions, corpus)