"""CMTE1 cross-fitting: 32 source tasks -> 4 folds -> out-of-fold (OOF) predictions.

Contract (§2.1, §12):

* every fold trains the tier-1 experts on 24 source tasks only and produces
  K-shot predictions plus an independent query error on the other 8;
* normalisation is *fold-local*: mean/std come from the 24 training tasks of
  that fold and are never shared between folds;
* after fusion the two experts are mapped back to one physical / frozen scale,
  so normalisation constants are never spliced across folds;
* the gate is trained on out-of-fold predictions, therefore it never sees a
  label of the task whose weight it must predict.

This module is the anti-leak spine of the campaign.  Every array it hands out
carries the fold index it came from, and predict_oof() refuses to return a
prediction for a task that was inside the training half of that fold.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract, experts as expert_mod, tasks as task_mod
from research.concorde_metaopt.meta_learning import maml as maml_mod

SCHEMA = "cmte1.crossfit.v1"


class CrossFitError(RuntimeError):
    """Raised on an illegal fold layout or a detected leakage attempt."""


@dataclass(frozen=True)
class FoldNormalizer:
    """Fold-local z-scoring of the CL target; never shared across folds."""

    mean: float
    std: float
    fold: int
    n_tasks: int

    def __post_init__(self) -> None:
        if not (math.isfinite(self.mean) and math.isfinite(self.std)):
            raise CrossFitError("normaliser constants must be finite")
        if self.std <= 0.0:
            raise CrossFitError("normaliser std must be positive, got %r" % (self.std,))

    @classmethod
    def fit(cls, fold: int, values: Sequence[float], n_tasks: int) -> "FoldNormalizer":
        array = np.asarray(list(values), dtype=float)
        if array.size == 0:
            raise CrossFitError("cannot fit a normaliser on zero labels")
        std = float(np.std(array))
        if std <= 0.0:
            std = 1.0
        return cls(mean=float(np.mean(array)), std=std, fold=int(fold), n_tasks=int(n_tasks))

    def transform(self, values: Any) -> np.ndarray:
        return (np.asarray(values, dtype=float) - self.mean) / self.std

    def inverse(self, values: Any) -> np.ndarray:
        return np.asarray(values, dtype=float) * self.std + self.mean

    def to_dict(self) -> Dict[str, Any]:
        return {
            "fold": self.fold,
            "mean": self.mean,
            "std": self.std,
            "n_tasks": self.n_tasks,
        }


@dataclass(frozen=True)
class SourceFold:
    """One cross-fitting fold: which tasks train, which are evaluated out-of-fold."""

    fold: int
    train_task_ids: Tuple[str, ...]
    eval_task_ids: Tuple[str, ...]

    def __post_init__(self) -> None:
        overlap = set(self.train_task_ids) & set(self.eval_task_ids)
        if overlap:
            raise CrossFitError(
                "fold %d has tasks in both halves: %s" % (self.fold, sorted(overlap))
            )
        if not self.train_task_ids or not self.eval_task_ids:
            raise CrossFitError("fold %d must have both halves non-empty" % (self.fold,))
        object.__setattr__(self, "train_task_ids", tuple(str(t) for t in self.train_task_ids))
        object.__setattr__(self, "eval_task_ids", tuple(str(t) for t in self.eval_task_ids))

    def assert_task_is_oof(self, task_id: str) -> None:
        if task_id in self.train_task_ids:
            raise CrossFitError(
                "leakage refused: task %r trained fold %d and cannot be predicted out-of-fold"
                % (task_id, self.fold)
            )
        if task_id not in self.eval_task_ids:
            raise CrossFitError(
                "task %r is not part of fold %d at all" % (task_id, self.fold)
            )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "fold": self.fold,
            "train_task_ids": list(self.train_task_ids),
            "eval_task_ids": list(self.eval_task_ids),
        }


def build_folds(source_task_ids: Sequence[str], *, seed: int = 20261129) -> List[SourceFold]:
    """Balanced 4-fold split over the 32 source tasks (24 train / 8 eval)."""
    ids = [str(task_id) for task_id in source_task_ids]
    assignment = task_mod.fold_assignment(len(ids), contract.N_FOLDS, seed)
    folds: List[SourceFold] = []
    for fold in range(contract.N_FOLDS):
        train = tuple(sorted(ids[i] for i in range(len(ids)) if assignment[i] != fold))
        evaluate = tuple(sorted(ids[i] for i in range(len(ids)) if assignment[i] == fold))
        folds.append(SourceFold(fold=fold, train_task_ids=train, eval_task_ids=evaluate))
    return folds


def assert_folds_disjoint(folds: Sequence[SourceFold]) -> None:
    """Every task appears in exactly one eval half, and folds cover the whole set."""
    seen: List[str] = []
    for fold in folds:
        seen.extend(fold.eval_task_ids)
    if len(seen) != len(set(seen)):
        raise CrossFitError("a source task is evaluated out-of-fold more than once")
    train_union = set()
    for fold in folds:
        train_union.update(fold.train_task_ids)
    if not set(seen) <= train_union:
        missing = sorted(set(seen) - train_union)
        raise CrossFitError("tasks never trained in any fold: %s" % (missing,))


@dataclass
class OOFPrediction:
    """Out-of-fold prediction for one (task, design, support size) cell."""

    task_id: str
    fold: int
    support_k: int
    design_index: int
    jt_prediction: float
    maml_prediction: float
    fused_prediction: float
    weight: float
    target: float
    target_normalised: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "fold": self.fold,
            "support_k": self.support_k,
            "design_index": self.design_index,
            "jt_prediction": self.jt_prediction,
            "maml_prediction": self.maml_prediction,
            "fused_prediction": self.fused_prediction,
            "weight": self.weight,
            "target": self.target,
            "target_normalised": self.target_normalised,
        }


@dataclass
class FoldModel:
    """The two trained experts plus the normaliser of one fold."""

    fold: int
    normalizer: FoldNormalizer
    jt: "expert_mod.JTSupervisedExpert"
    maml: "expert_mod.MAMLExpert"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "fold": self.fold,
            "normalizer": self.normalizer.to_dict(),
            "jt": self.jt.save(),
            "maml": self.maml.save(),
        }


def train_pooled_model(
    task_ids: Sequence[str],
    task_designs: Mapping[str, Sequence[Mapping[str, float]]],
    task_labels: Mapping[str, Sequence[float]],
    tasks: Mapping[str, "task_mod.CMTETask"],
    config: "expert_mod.ExpertConfig",
    *,
    fold: int = -1,
) -> FoldModel:
    """Train both experts on a pool of source tasks.

    Used by the cross-fitting folds (24 tasks) and, with fold=-1, by the
    route-A arms that train on all 32 source tasks once.  The pooled label set
    must belong to the given tasks only; anything else is a contract error.
    """
    train_ids = [str(task_id) for task_id in task_ids]
    allowed = set(train_ids)
    stray = set(task_designs) - allowed
    if stray:
        raise CrossFitError(
            "fold %d was handed designs for non-training tasks: %s"
            % (fold, sorted(stray)[:5])
        )
    pooled_features: List[np.ndarray] = []
    pooled_targets: List[np.ndarray] = []
    for task_id in train_ids:
        task = tasks[task_id]
        designs = list(task_designs[task_id])
        labels = np.asarray(task_labels[task_id], dtype=float).reshape(-1)
        pooled_features.append(task_mod.stack_features(designs, task))
        pooled_targets.append(labels)
    features = np.vstack(pooled_features)
    targets = np.concatenate(pooled_targets)

    normalizer = FoldNormalizer.fit(fold, targets, len(train_ids))
    z_targets = normalizer.transform(targets)

    jt = expert_mod.JTSupervisedExpert(config).fit(features, z_targets.reshape(-1, 1))
    slices = _episode_slices(train_ids, task_labels)
    episodes = expert_mod.build_maml_episodes(
        {task_id: task_designs[task_id] for task_id in train_ids},
        {task_id: z_targets[s:e] for task_id, (s, e) in slices.items()},
        {task_id: tasks[task_id] for task_id in train_ids},
        support_k=config.maml_train_support_k,
        seed=config.seed,
    )
    maml = expert_mod.MAMLExpert(config).fit(episodes)
    return FoldModel(fold=fold, normalizer=normalizer, jt=jt, maml=maml)


def train_fold_model(
    fold: SourceFold,
    task_designs: Mapping[str, Sequence[Mapping[str, float]]],
    task_labels: Mapping[str, Sequence[float]],
    tasks: Mapping[str, "task_mod.CMTETask"],
    config: "expert_mod.ExpertConfig",
) -> FoldModel:
    """Train both experts on the 24 training tasks of one fold (fold-local labels only)."""
    return train_pooled_model(
        fold.train_task_ids,
        task_designs,
        task_labels,
        tasks,
        config,
        fold=fold.fold,
    )


def _episode_slices(
    task_ids: Sequence[str], task_labels: Mapping[str, Sequence[float]]
) -> Dict[str, Tuple[int, int]]:
    """Offsets of each task inside the concatenated pooled target vector."""
    slices: Dict[str, Tuple[int, int]] = {}
    cursor = 0
    for task_id in task_ids:
        size = len(np.asarray(task_labels[task_id], dtype=float).reshape(-1))
        slices[task_id] = (cursor, cursor + size)
        cursor += size
    return slices


def oof_support_prediction(
    fold_model: FoldModel,
    fold: SourceFold,
    task: "task_mod.CMTETask",
    support_designs: Sequence[Mapping[str, float]],
    support_labels: Sequence[float],
    query_designs: Sequence[Mapping[str, float]],
) -> Tuple[np.ndarray, np.ndarray]:
    """K-shot JT / MAML predictions on a *held-out* source task."""
    fold.assert_task_is_oof(task.task_id)
    support_x = task_mod.stack_features(list(support_designs), task)
    query_x = task_mod.stack_features(list(query_designs), task)
    z_support = fold_model.normalizer.transform(list(support_labels)).reshape(-1, 1)
    jt_tensors = fold_model.jt.adapt(support_x, z_support)
    jt_prediction = fold_model.normalizer.inverse(fold_model.jt.predict_with(query_x, jt_tensors))
    maml_tensors = fold_model.maml.adapt(support_x, z_support)
    maml_prediction = fold_model.normalizer.inverse(
        fold_model.maml.predict(query_x, parameters=maml_tensors)
    )
    return jt_prediction, maml_prediction


def cross_fit_oof(
    task_designs: Mapping[str, Sequence[Mapping[str, float]]],
    task_labels: Mapping[str, Sequence[float]],
    tasks: Mapping[str, "task_mod.CMTETask"],
    folds: Sequence[SourceFold],
    config: "expert_mod.ExpertConfig",
    *,
    support_sizes: Sequence[int] = (5,),
    query_size: int = 32,
    seed: int = 20261129,
    on_fold_model=None,
) -> Tuple[List[OOFPrediction], List[FoldModel]]:
    """Run the full 4-fold cross-fitting and collect out-of-fold predictions.

    For each fold:
      1. train JT + MAML on the 24 training tasks;
      2. for every one of the 8 evaluation tasks draw disjoint support/query
         subsets from that task's pre-registered 256 designs;
      3. predict query designs from K support labels only.

    The fusion weight is left at the neutral 0.5 here; the gate learns it from
    these very predictions in gate.py.  Keeping the raw two expert columns is the
    point: the gate must be able to learn *not* to trust MAML.
    """
    rng = np.random.default_rng(int(seed))
    predictions: List[OOFPrediction] = []
    models: List[FoldModel] = []
    for fold in folds:
        train_ids = list(fold.train_task_ids)
        model = train_fold_model(
            fold,
            {task_id: task_designs[task_id] for task_id in train_ids},
            {task_id: task_labels[task_id] for task_id in train_ids},
            tasks,
            config,
        )
        models.append(model)
        if on_fold_model is not None:
            on_fold_model(model)
        for task_id in fold.eval_task_ids:
            task = tasks[task_id]
            designs = list(task_designs[task_id])
            labels = np.asarray(task_labels[task_id], dtype=float).reshape(-1)
            n = len(designs)
            for support_k in support_sizes:
                if support_k + query_size > n:
                    raise CrossFitError(
                        "task %s has %d designs, cannot draw K=%d support + %d query"
                        % (task_id, n, support_k, query_size)
                    )
                order = rng.permutation(n)
                support_index = order[: int(support_k)]
                query_index = order[int(support_k): int(support_k) + int(query_size)]
                jt_pred, maml_pred = oof_support_prediction(
                    model,
                    fold,
                    task,
                    [designs[i] for i in support_index],
                    labels[support_index],
                    [designs[i] for i in query_index],
                )
                for slot, design_index in enumerate(query_index):
                    target = float(labels[design_index])
                    predictions.append(
                        OOFPrediction(
                            task_id=task_id,
                            fold=fold.fold,
                            support_k=int(support_k),
                            design_index=int(design_index),
                            jt_prediction=float(jt_pred[slot]),
                            maml_prediction=float(maml_pred[slot]),
                            fused_prediction=float(0.5 * (jt_pred[slot] + maml_pred[slot])),
                            weight=0.5,
                            target=target,
                            target_normalised=float(model.normalizer.transform([target])[0]),
                        )
                    )
    return predictions, models


def summarise_oof(predictions: Sequence[OOFPrediction]) -> Dict[str, Any]:
    """Per-support-size error table; the primary unit is the task, not the row."""
    by_k: Dict[int, Dict[str, Any]] = {}
    grouped: Dict[int, List[OOFPrediction]] = {}
    for row in predictions:
        grouped.setdefault(row.support_k, []).append(row)
    for support_k, rows in sorted(grouped.items()):
        task_ids = sorted({row.task_id for row in rows})
        task_errors: Dict[str, Dict[str, float]] = {}
        for task_id in task_ids:
            subset = [row for row in rows if row.task_id == task_id]
            jt_mse = float(np.mean([(row.jt_prediction - row.target) ** 2 for row in subset]))
            maml_mse = float(np.mean([(row.maml_prediction - row.target) ** 2 for row in subset]))
            fused_mse = float(np.mean([(row.fused_prediction - row.target) ** 2 for row in subset]))
            task_errors[task_id] = {"jt": jt_mse, "maml": maml_mse, "fused": fused_mse}
        by_k[int(support_k)] = {
            "n_rows": len(rows),
            "n_tasks": len(task_ids),
            "task_errors": task_errors,
            "mean_task_mse_jt": float(np.mean([v["jt"] for v in task_errors.values()])),
            "mean_task_mse_maml": float(np.mean([v["maml"] for v in task_errors.values()])),
            "mean_task_mse_fused": float(np.mean([v["fused"] for v in task_errors.values()])),
            "maml_wins": sum(
                1 for v in task_errors.values() if v["maml"] < v["jt"]
            ),
        }
    return {"schema": SCHEMA, "by_support_k": by_k}


def fold_fingerprint(folds: Sequence[SourceFold]) -> str:
    payload = "|".join(
        "%d:%s:%s" % (fold.fold, ",".join(fold.train_task_ids), ",".join(fold.eval_task_ids))
        for fold in folds
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
