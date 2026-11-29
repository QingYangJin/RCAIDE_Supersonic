"""Frozen route-A models for CMTE#2: one bundle per independent model seed.

The route-A arms of this round are conditioned predictors.  They need two
things the S1 development report never persisted:

1. a *pooled* expert pair trained on all 32 source tasks (the deployable
   model), with the normaliser refit over that same pool;
2. a gate prior fitted on the cross-fitted source predictions of the same
   seed, so w0 is a function of task condition and support diagnostics only.

Both are built here once per model seed and written to disk, because every
later stage (S3A, S4, S5) must condition the *same* frozen models.  Retraining
per stage would silently make the arms incomparable.

Aerodynamic evaluations: zero.  Everything below runs on the reused CMTE#1 P1
corpus.
"""

from __future__ import annotations

import json
import os
import pickle
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import crossfit as crossfit1
from research.concorde_metaopt.cmte1 import m1 as m1_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod

from . import arms_v2, contract, experts_v2, s1, split as split_mod

SCHEMA = "cmte2.models.v1"
MODELS_VERSION = "1.0.0"


class ModelError(RuntimeError):
    """Raised when a frozen route-A bundle cannot be built or reloaded."""


def train_pooled_experts(
    corpus: "m1_mod.P1Corpus",
    config: experts_v2.ExpertConfigV2,
    *,
    task_ids: Optional[Sequence[str]] = None,
    validation: Optional[Sequence[Any]] = None,
    progress=None,
) -> Tuple["crossfit1.FoldModel", Dict[str, Any]]:
    """Train both experts on every listed task with one shared normaliser.

    This mirrors ``s1.train_fold_model`` but for the deployable pool: fold
    index -1 and no evaluation half, because the pooled model is not asked to
    predict any task out of fold.  The scale it returns is the fold training
    target scale the fusion rule has to divide by.
    """
    ids = list(task_ids) if task_ids is not None else list(corpus.tasks.keys())
    ids = [str(task_id) for task_id in ids]
    missing = [task_id for task_id in ids if task_id not in corpus.tasks]
    if missing:
        raise ModelError("pooled training asked for unknown tasks: %s" % (missing,))
    features_by_task = s1.corpus_feature_tables(corpus, ids)
    labels_by_task = s1.corpus_label_tables(corpus, ids)
    features = np.vstack([features_by_task[task_id] for task_id in ids])
    targets = np.concatenate([labels_by_task[task_id] for task_id in ids])
    normalizer = crossfit1.FoldNormalizer.fit(-1, targets, len(ids))
    z_targets = normalizer.transform(targets)
    if progress:
        progress("pooled: JT %d steps on %d rows" % (config.jt_steps, features.shape[0]))
    start = time.time()
    jt, jt_record = experts_v2.train_jt(
        config, features, z_targets, validation=validation, normalizer=normalizer
    )
    jt_seconds = time.time() - start
    if progress:
        progress("pooled: JT %.1f s val %.3e; MAML %d steps" % (jt_seconds, jt_record["validation_mse"], config.maml_steps))
    source = experts_v2.build_episode_source(
        ids,
        features_by_task,
        labels_by_task,
        support_k=config.maml_train_support_k,
        query_k=config.maml_train_query_k,
        seed=config.seed,
    )
    start = time.time()
    maml, maml_record = experts_v2.train_maml(
        config, source, validation=validation, normalizer=normalizer
    )
    maml_seconds = time.time() - start
    if progress:
        progress("pooled: MAML %.1f s val %.3e" % (maml_seconds, maml_record["validation_mse"]))
    model = crossfit1.FoldModel(fold=-1, normalizer=normalizer, jt=jt, maml=maml)
    record = {
        "n_tasks": len(ids),
        "n_rows": int(features.shape[0]),
        "jt_seconds": jt_seconds,
        "maml_seconds": maml_seconds,
        "normalizer": normalizer.to_dict(),
        "jt": s1._condense(jt_record),
        "maml": s1._condense(maml_record),
        "jt_curves": s1._curves(jt_record),
        "maml_curves": s1._curves(maml_record),
    }
    return model, record


def build_seed_bundle(
    corpus: "m1_mod.P1Corpus",
    folds: Sequence["crossfit1.SourceFold"],
    *,
    seed: int,
    config: Optional[experts_v2.ExpertConfigV2] = None,
    lambda_base: float = 1.0,
    validation: Optional[Sequence[Any]] = None,
    support_k: int = contract.SUPPORT_K_MAIN,
    query_size: int = 32,
    progress=None,
) -> Tuple["arms_v2.ArmsBundleV2", Dict[str, Any]]:
    """Cross-fit for the gate, pool for the deployable experts, one bundle.

    The cross-fit half is what allows a w0 to exist without looking at a held
    out label: every source task is predicted by a model that never trained on
    it.  The pooled half is what the arms actually deploy.
    """
    cfg = config if config is not None else s1.selected_config(seed)
    if int(cfg.seed) != int(seed):
        raise ModelError(
            "config seed %r does not match the bundle seed %r" % (cfg.seed, seed)
        )
    start = time.time()
    oof = s1.cross_fit(
        corpus,
        folds,
        cfg,
        support_k=int(support_k),
        query_size=int(query_size),
        seed=int(contract.CMTE1_SPLIT_SEED),
        validation=validation,
        progress=progress,
    )
    oof_seconds = time.time() - start
    w0_table, gate_report, prior = s1.gate_weight_table(
        oof["rows"], corpus, support_k=int(support_k)
    )
    model, pooled_record = train_pooled_experts(
        corpus, cfg, validation=validation, progress=progress
    )
    scale = float(model.normalizer.std)
    bundle = arms_v2.ArmsBundleV2(
        model=model,
        gate_prior=prior,
        scale=scale,
        lambda_base=float(lambda_base),
        metadata={
            "campaign_id": contract.CAMPAIGN_ID,
            "seed": int(seed),
            "config_fingerprint": cfg.fingerprint(),
            "fold_fingerprint": crossfit1.fold_fingerprint(folds),
            "gate_fingerprint": gate_report.get("gate_fingerprint"),
            "lambda_base": float(lambda_base),
            "support_k": int(support_k),
            "query_size": int(query_size),
            "p1_manifest_digest": corpus.manifest_digest,
        },
    )
    record = {
        "schema": SCHEMA,
        "models_version": MODELS_VERSION,
        "seed": int(seed),
        "support_k": int(support_k),
        "query_size": int(query_size),
        "lambda_base": float(lambda_base),
        "scale": scale,
        "normalizer": model.normalizer.to_dict(),
        "config": cfg.to_dict(),
        "config_fingerprint": cfg.fingerprint(),
        "fold_fingerprint": crossfit1.fold_fingerprint(folds),
        "gate": gate_report,
        "w0_table": {str(key): float(value) for key, value in w0_table.items()},
        "w0_mean": float(np.mean(list(w0_table.values()))) if w0_table else float("nan"),
        "pooled": pooled_record,
        "oof_seconds": oof_seconds,
        "pooled_seconds": float(pooled_record["jt_seconds"] + pooled_record["maml_seconds"]),
        "elapsed_seconds": time.time() - start,
        "n_oof_rows": len(oof["rows"]),
        "n_tasks_oof": len(w0_table),
    }
    return bundle, record


def json_safe(value: Any) -> Any:
    """Recursively replace non-finite floats with None so the report can be written.

    A pooled model that never ran validation early stopping legitimately has a
    NaN validation error; NaN is not JSON and must not be smuggled into a
    committed artifact.
    """
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, float):
        return value if np.isfinite(value) else None
    if isinstance(value, np.floating):
        converted = float(value)
        return converted if np.isfinite(converted) else None
    if isinstance(value, np.integer):
        return int(value)
    return value


def write_bundle(bundle: "arms_v2.ArmsBundleV2", record: Dict[str, Any], directory: str) -> Dict[str, Any]:
    """Persist one frozen bundle (pickle) plus a JSON report beside it."""
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "bundle.pkl"), "wb") as handle:
        pickle.dump(bundle, handle)
    payload = json_safe(dict(record))
    payload["bundle_pickle"] = "bundle.pkl"
    path = os.path.join(directory, "model_report.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
    return payload


def load_bundle(directory: str) -> "arms_v2.ArmsBundleV2":
    path = os.path.join(directory, "bundle.pkl")
    if not os.path.exists(path):
        raise ModelError("no frozen route-A bundle at %r" % (path,))
    with open(path, "rb") as handle:
        bundle = pickle.load(handle)
    if not isinstance(bundle, arms_v2.ArmsBundleV2):
        raise ModelError("bundle at %r is not an ArmsBundleV2" % (path,))
    return bundle


def load_report(directory: str) -> Dict[str, Any]:
    path = os.path.join(directory, "model_report.json")
    if not os.path.exists(path):
        raise ModelError("no frozen route-A report at %r" % (path,))
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def bundle_directory(root_dir: str, seed: int) -> str:
    return os.path.join(root_dir, "models", "seed_%d" % int(seed))


def build_all(
    p1_root: str,
    root_dir: str,
    *,
    seeds: Sequence[int] = contract.MODEL_SEEDS,
    split: Optional[Dict[str, Any]] = None,
    lambda_base: float = 1.0,
    config_factory=s1.selected_config,
    support_k: int = contract.SUPPORT_K_MAIN,
    query_size: int = 32,
    progress=None,
) -> Dict[str, Any]:
    """Build and persist one bundle per independent model seed."""
    split_payload = split if split is not None else split_mod.build_split()
    corpus = m1_mod.load_corpus(split_payload, p1_root, splits=("source", "val"))
    source_ids = [task.task_id for task in split_payload["source"]]
    folds = crossfit1.build_folds(source_ids, seed=contract.CMTE1_SPLIT_SEED)
    validation_ids = [task.task_id for task in split_payload["val"] if task.task_id in corpus.tasks]
    validation = experts_v2.build_validation_tasks(
        validation_ids,
        s1.corpus_feature_tables(corpus, validation_ids),
        s1.corpus_label_tables(corpus, validation_ids),
        support_k=int(support_k),
        query_k=32,
        seed=int(contract.CMTE2_SPLIT_SEED),
    )
    rows: List[Dict[str, Any]] = []
    for seed in seeds:
        directory = bundle_directory(root_dir, seed)
        if os.path.exists(os.path.join(directory, "bundle.pkl")):
            rows.append(load_report(directory))
            continue
        if progress:
            progress("seed %d: cross-fit for the gate, then pooled experts" % int(seed))
        cfg = config_factory(int(seed))
        bundle, record = build_seed_bundle(
            corpus,
            folds,
            seed=int(seed),
            config=cfg,
            lambda_base=float(lambda_base),
            validation=validation,
            support_k=int(support_k),
            query_size=int(query_size),
            progress=progress,
        )
        record["bundle_path"] = os.path.relpath(directory, root_dir)
        write_bundle(bundle, record, directory)
        rows.append(record)
    payload = {
        "schema": SCHEMA,
        "models_version": MODELS_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "base_sha": contract.BASE_SHA,
        "split_fingerprint": split_mod.split_fingerprint(split_payload),
        "p1_root": p1_root,
        "p1_manifest_digest": corpus.manifest_digest,
        "lambda_base": float(lambda_base),
        "support_k": int(support_k),
        "query_size": int(query_size),
        "n_seeds": len(rows),
        "aerodynamic_evaluations": 0,
        "models": rows,
    }
    os.makedirs(root_dir, exist_ok=True)
    path = os.path.join(root_dir, "models_index.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(json_safe(payload), handle, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
    return payload
