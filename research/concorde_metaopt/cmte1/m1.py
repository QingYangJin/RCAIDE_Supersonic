"""M1: turn the frozen P1 lattice into trained experts, cross-fitted OOF rows and a gate.

This is the module that connects the three pieces that already exist:

  p1_data rows  ->  crossfit.train_pooled_model  ->  experts (JT + FULL MAML)
                 ->  cross_fit_oof                ->  out-of-fold prediction rows
                 ->  GatePrior.fit                ->  w0 prior over the 9-D features
                 ->  ArmsBundle                   ->  route_a.ArmPredictor for all six
                                                    learning arms

Nothing here touches the test split: the 32 source tasks are cross-fitted, the
8 validation tasks choose the stacker family, and the 24 test tasks are simply
not visible to this module.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pickle
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import arms as arms_mod
from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod
from research.concorde_metaopt.cmte1 import gate as gate_mod
from research.concorde_metaopt.cmte1 import p1_data
from research.concorde_metaopt.cmte1 import tasks as task_mod

SCHEMA = "cmte1.m1.v1"
M1_VERSION = "1.0.0"
GATE_SUPPORT_K = contract.SUPPORT_K_MAIN
OOF_QUERY_SIZE = 32
STACKER_SEED = 7


class M1Error(RuntimeError):
    """Raised when the M1 pipeline is handed inconsistent P1 data."""


@dataclass(frozen=True)
class P1Corpus:
    """The source/val label tables, already validated against the ledger plan."""

    tasks: Dict[str, Any]
    task_designs: Dict[str, List[Dict[str, float]]]
    task_labels: Dict[str, List[float]]
    task_features: Dict[str, List[List[float]]]
    manifest_digest: Optional[str] = None

    def source_ids(self, split: Mapping[str, Sequence[Any]]) -> List[str]:
        return [task.task_id for task in split["source"]]


def load_corpus(
    split: Mapping[str, Sequence[Any]],
    root_dir: str,
    *,
    splits: Sequence[str] = ("source", "val"),
    require_full: bool = True,
) -> P1Corpus:
    """Read the sealed P1 rows for the requested splits.

    Only rows with status VALID carry a label, so a failed attempt simply does
    not contribute a design.  Designs keep their lattice order, which is what
    makes the support/query draws reproducible.
    """
    tasks: Dict[str, Any] = {}
    designs: Dict[str, List[Dict[str, float]]] = {}
    labels: Dict[str, List[float]] = {}
    features: Dict[str, List[List[float]]] = {}
    for split_name in splits:
        for task in split[split_name]:
            path = p1_data.task_rows_path(root_dir, task.task_id)
            rows = p1_data.read_task_rows(path) if os.path.exists(path) else []
            valid = [row for row in rows if str(row.get("status")) == "VALID"]
            if require_full and len(valid) == 0:
                raise M1Error(
                    "task %s has no VALID P1 rows under %s" % (task.task_id, root_dir)
                )
            if not valid:
                continue
            tasks[task.task_id] = task
            designs[task.task_id] = [dict(row["design"]) for row in valid]
            labels[task.task_id] = [float(row["cl"]) for row in valid]
            features[task.task_id] = [list(row["feature"]) for row in valid]
    return P1Corpus(
        tasks=tasks,
        task_designs=designs,
        task_labels=labels,
        task_features=features,
    )


def _oof_gate_rows(
    predictions: Sequence[crossfit_mod.OOFPrediction],
    corpus: P1Corpus,
    support_k: int = GATE_SUPPORT_K,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, List[str]]:
    """Gate feature matrix and the expert columns it must fuse.

    The leave-one-out errors are estimated from the same out-of-fold rows, which
    is legitimate: those rows are source-task predictions produced by a model
    that never saw the task, so they are exactly the deployment-time signal.
    """
    rows = [row for row in predictions if int(row.support_k) == int(support_k)]
    if not rows:
        raise M1Error("no out-of-fold rows at support K=%d" % (support_k,))
    feature_rows: List[np.ndarray] = []
    jt_values: List[float] = []
    maml_values: List[float] = []
    targets: List[float] = []
    groups: List[str] = []
    by_task: Dict[str, List[crossfit_mod.OOFPrediction]] = {}
    for row in rows:
        by_task.setdefault(row.task_id, []).append(row)
    for task_id in sorted(by_task):
        subset = by_task[task_id]
        task = corpus.tasks[task_id]
        jt_error = float(np.mean([(r.jt_prediction - r.target) ** 2 for r in subset]))
        maml_error = float(np.mean([(r.maml_prediction - r.target) ** 2 for r in subset]))
        disagreement = float(
            np.mean([abs(r.maml_prediction - r.jt_prediction) for r in subset])
        )
        support_features = corpus.task_features[task_id][: int(support_k)]
        for row in subset:
            feature = gate_mod.gate_features(
                task,
                support_features,
                loo_error_jt=jt_error,
                loo_error_maml=maml_error,
                expert_disagreement=disagreement,
                effective_support_k=int(support_k),
            )
            feature_rows.append(feature)
            jt_values.append(float(row.jt_prediction))
            maml_values.append(float(row.maml_prediction))
            targets.append(float(row.target))
            groups.append(str(task_id))
    return (
        np.vstack(feature_rows),
        np.asarray(jt_values, dtype=float),
        np.asarray(maml_values, dtype=float),
        np.asarray(targets, dtype=float),
        groups,
    )


def fit_gate_prior(
    predictions: Sequence[crossfit_mod.OOFPrediction],
    corpus: P1Corpus,
    *,
    config: Optional[gate_mod.GateConfig] = None,
    support_k: int = GATE_SUPPORT_K,
) -> Tuple[gate_mod.GatePrior, Dict[str, Any]]:
    """Train the low-capacity gate on source-task out-of-fold rows only."""
    config = config or gate_mod.GateConfig(seed=contract.MODEL_SEEDS[0])
    features, jt, maml, targets, groups = _oof_gate_rows(predictions, corpus, support_k)
    prior = gate_mod.GatePrior(config).fit(
        features, jt, maml, targets, groups=groups
    )
    fused = prior.prior(features) * maml + (1.0 - prior.prior(features)) * jt
    return prior, {
        "n_rows": int(features.shape[0]),
        "n_tasks": int(len(set(groups))),
        "support_k": int(support_k),
        "fit_mse_jt": float(np.mean((jt - targets) ** 2)),
        "fit_mse_maml": float(np.mean((maml - targets) ** 2)),
        "fit_mse_fused": float(np.mean((fused - targets) ** 2)),
        "final_loss": None if not prior.history else float(prior.history[-1]),
        "gate_fingerprint": gate_mod.gate_fingerprint(config, prior),
        "feature_names": list(gate_mod.GATE_FEATURE_NAMES),
    }


def train_second_jt(
    corpus: P1Corpus,
    config: Any,
    *,
    normalizer: Any,
    task_ids: Optional[Sequence[str]] = None,
) -> Any:
    """A second JT net on exactly the same data, capacity and budget.

    It shares the primary fold normaliser on purpose: the two-JT arm is meant to
    isolate the *fusion machinery*, so the only difference from the primary JT is
    the initialisation seed.  Any normaliser mismatch here would leak into the
    comparison as an artificial scale difference.
    """
    from research.concorde_metaopt.cmte1 import experts as expert_mod

    ids = list(task_ids) if task_ids is not None else sorted(corpus.task_designs)
    features: List[np.ndarray] = []
    targets: List[float] = []
    for task_id in ids:
        task = corpus.tasks[task_id]
        features.append(task_mod.stack_features(corpus.task_designs[task_id], task))
        targets.extend(float(value) for value in corpus.task_labels[task_id])
    pooled = np.asarray(targets, dtype=float).reshape(-1)
    z = normalizer.transform(pooled).reshape(-1, 1)
    second_config = dataclasses.replace(config, seed=int(config.seed) + 101)
    second = expert_mod.JTSupervisedExpert(second_config).fit(np.vstack(features), z)
    return second


def choose_stacker(
    predictions: Sequence[crossfit_mod.OOFPrediction],
    corpus: P1Corpus,
    *,
    seed: int = STACKER_SEED,
) -> Dict[str, Any]:
    """Validation choice between gradient boosting and random forest.

    The two candidates are scored by leave-one-source-task-out error on the
    cross-fitted rows only.  This is the val-stage choice the protocol asks for;
    the test split is never consulted.
    """
    candidates = {}
    for kind in ("GB", "RF"):
        scored = arms_mod.stacking_validation_error(
            predictions, corpus.tasks, kind=kind, seed=seed
        )
        candidates[kind] = scored
    usable = {
        kind: value["mae"]
        for kind, value in candidates.items()
        if value.get("mae") is not None
    }
    if not usable:
        raise M1Error("neither stacker candidate could be scored")
    chosen = min(usable, key=lambda kind: usable[kind])
    stacker = arms_mod.fit_stacker(predictions, corpus.tasks, kind=chosen, seed=seed)
    return {
        "chosen": chosen,
        "candidates": candidates,
        "mae": usable,
        "stacker": stacker,
    }


def build_m1(
    split: Mapping[str, Sequence[Any]],
    p1_root: str,
    *,
    config: Any = None,
    seed: int = 20261129,
    support_k: int = GATE_SUPPORT_K,
    query_size: int = OOF_QUERY_SIZE,
    progress: Optional[Any] = None,
) -> Tuple[ArmsBundle, Dict[str, Any]]:
    """Train the experts, cross-fit the OOF table, then fit gate and stacker."""
    from research.concorde_metaopt.cmte1 import experts as expert_mod

    config = config or expert_mod.ExpertConfig(seed=int(contract.MODEL_SEEDS[0]))
    corpus = load_corpus(split, p1_root)
    source_ids = [task.task_id for task in split["source"]]
    missing = [task_id for task_id in source_ids if task_id not in corpus.tasks]
    if missing:
        raise M1Error("source tasks missing from the P1 corpus: %s" % (missing[:5],))
    folds = crossfit_mod.build_folds(source_ids, seed=seed)
    crossfit_mod.assert_folds_disjoint(folds)
    if progress is not None:
        progress({"stage": "crossfit_start", "folds": len(folds), "tasks": len(source_ids)})
    predictions, fold_models = crossfit_mod.cross_fit_oof(
        corpus.task_designs,
        corpus.task_labels,
        corpus.tasks,
        folds,
        config,
        support_sizes=(int(support_k),),
        query_size=int(query_size),
        seed=seed,
        on_fold_model=None if progress is None else (
            lambda model: progress({"stage": "fold_trained", "fold": model.fold})
        ),
    )
    summary = crossfit_mod.summarise_oof(predictions)
    if progress is not None:
        progress({"stage": "crossfit_done", "rows": len(predictions)})
    gate_prior, gate_report = fit_gate_prior(
        predictions, corpus, support_k=int(support_k)
    )
    if progress is not None:
        progress({"stage": "gate_fitted", "tasks": gate_report["n_tasks"]})
    stacker_report = choose_stacker(predictions, corpus)
    final_model = crossfit_mod.train_pooled_model(
        source_ids,
        {task_id: corpus.task_designs[task_id] for task_id in source_ids},
        {task_id: corpus.task_labels[task_id] for task_id in source_ids},
        corpus.tasks,
        config,
        fold=-1,
    )
    second_jt = train_second_jt(
        corpus, config, normalizer=final_model.normalizer, task_ids=source_ids
    )
    bundle = arms_mod.ArmsBundle(
        model=final_model,
        gate_prior=gate_prior,
        second_jt=second_jt,
        stacker=stacker_report["stacker"],
        metadata={
            "schema": SCHEMA,
            "m1_version": M1_VERSION,
            "seed": int(seed),
            "support_k": int(support_k),
            "query_size": int(query_size),
            "n_source_tasks": len(source_ids),
            "n_oof_rows": len(predictions),
            "folds": [fold.to_dict() for fold in folds],
            "fold_fingerprint": crossfit_mod.fold_fingerprint(folds),
            "gate": gate_report,
            "stacker": {
                "chosen": stacker_report["chosen"],
                "mae": stacker_report["mae"],
                "candidates": stacker_report["candidates"],
            },
            "second_jt_seed": int(config.seed) + 101,
            "expert_config": config.to_dict(),
        },
    )
    report = {
        "schema": SCHEMA,
        "m1_version": M1_VERSION,
        "oof": summary,
        "gate": gate_report,
        "stacker": {
            "chosen": stacker_report["chosen"],
            "mae": stacker_report["mae"],
            "candidates": stacker_report["candidates"],
        },
        "folds": [fold.to_dict() for fold in folds],
        "fold_fingerprint": crossfit_mod.fold_fingerprint(folds),
        "n_oof_rows": len(predictions),
    }
    return bundle, report


def write_bundle(bundle: ArmsBundle, report: Mapping[str, Any], directory: str) -> Dict[str, str]:
    """Persist the fitted bundle and the M1 report next to the P1 data."""
    os.makedirs(directory, exist_ok=True)
    paths: Dict[str, str] = {}
    payload = bundle.to_dict()
    bundle_path = os.path.join(directory, "m1_bundle.json")
    with open(bundle_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    paths["bundle"] = bundle_path
    report_path = os.path.join(directory, "m1_report.json")
    with open(report_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(dict(report), handle, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    paths["report"] = report_path
    bundle_pickle = os.path.join(directory, "m1_bundle.pkl")
    with open(bundle_pickle, "wb") as handle:
        pickle.dump(bundle, handle, protocol=pickle.HIGHEST_PROTOCOL)
        handle.flush()
        os.fsync(handle.fileno())
    paths["bundle_pickle"] = bundle_pickle
    return paths


def load_bundle(directory: str) -> ArmsBundle:
    """Reload the fitted predictors from disk for a stage run."""
    path = os.path.join(directory, "m1_bundle.pkl")
    if not os.path.exists(path):
        raise M1Error("bundle pickle missing: %s" % path)
    with open(path, "rb") as handle:
        bundle = pickle.load(handle)
    if not isinstance(bundle, arms_mod.ArmsBundle):
        raise M1Error("bundle pickle does not hold an ArmsBundle")
    return bundle