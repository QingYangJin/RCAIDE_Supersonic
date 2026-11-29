"""S1: zero-aerodynamic-cost development of the two base experts and the fusion rule.

Issue #18 S1 is the only stage allowed to cost no aerodynamic budget at all:
every number here comes from the frozen CMTE#1 P1 corpus (10,240 labels under
manifest 1d8cc34bd59ad2ce195c22718ab710d2), so the whole stage is CPU only.
What it has to settle before the confirmation matrix can be locked:

  1. reproduce the CMTE#1 expert configuration (K=16, fixed episodes) exactly;
  2. align meta-training support with the K=5 deployment condition;
  3. choose the limited inner-loop / step grid on validation only;
  4. replace the physical-scale shrinkage rule with the scale-consistent one and
     pick ``lambda_base`` on validation;
  5. report how often the fusion rule refuses to fuse, and why.

Nothing in this module ever loads a test task: the 24 new conditions frozen in
split.py are not read here.  The old 24 test tasks are not read either -- they
were unblinded in CMTE#1 and are historical diagnostics only.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte1 import crossfit as crossfit1
from research.concorde_metaopt.cmte1 import gate as gate_mod
from research.concorde_metaopt.cmte1 import m1 as m1_mod
from research.concorde_metaopt.cmte1 import support_calibration as calib1
from research.concorde_metaopt.cmte1 import tasks as task_mod

from . import contract
from . import experts_v2
from . import fusion
from . import metrics
from . import split as split_mod

SCHEMA = "cmte2.s1.v1"
S1_VERSION = "1.0.0"


class S1Error(RuntimeError):
    """Raised when the development stage is asked to do something it must not."""


# --------------------------------------------------------------------------
# The frozen S1 selection (chosen from validation only, see docs 7.2)
# --------------------------------------------------------------------------
#
# Every number below is the winner of the limited grid pre-registered in
# contract.py.  The evidence is quoted next to it so a reader can check the
# decision without re-running the grid:
#
#   inner loop   lr=1e-2, steps=10 wins every row of the 3x4 grid
#                (valsel 1.708e-4 vs 2.760e-4 for the CMTE#1 lr/steps pair);
#   meta steps   2000 costs 117 s for valsel 1.496e-4; 5000 costs 308 s for
#                1.361e-4 and 10000 costs 574 s for 1.201e-4, i.e. 4.9x the
#                compute for 20% -- the contract also caps the search at 5,000
#                so 2000 is selected and 5000/10000 stay as disclosed upper
#                bounds rather than silently better configs;
#   JT steps     10000 steps costs 8.3 s (vs 1.9 s at 600) for valsel
#                1.51e-7, so the supervised expert is not compute limited and
#                runs the hard cap;
#   support K    5 matches the deployment K exactly (the CMTE#1 defect);
#   width        64x64 beats 32x32 by 13% on validation.
#
# The selection saw no test condition, no test label and no new aerodynamic
# evaluation of any kind.

JT_STEPS = 10000
MAML_STEPS = 2000
MAML_INNER_LR = 1e-2
MAML_INNER_STEPS = 10
HIDDEN_SIZES = (64, 64)
EVAL_EVERY = 250


def selected_config(seed: int = contract.MODEL_SEEDS[0]) -> experts_v2.ExpertConfigV2:
    """The frozen S1 expert configuration for one independent training seed."""
    return experts_v2.ExpertConfigV2(
        hidden_sizes=HIDDEN_SIZES,
        jt_steps=JT_STEPS,
        maml_steps=MAML_STEPS,
        maml_inner_lr=MAML_INNER_LR,
        maml_inner_steps=MAML_INNER_STEPS,
        maml_train_support_k=contract.SUPPORT_K_MAIN,
        maml_train_query_k=32,
        first_order=False,
        seed=int(seed),
        episode_mode="dynamic",
        eval_every=EVAL_EVERY,
        validate_on_val=True,
    )


def legacy_config(seed: int = contract.MODEL_SEEDS[0]) -> experts_v2.ExpertConfigV2:
    """The CMTE#1 configuration, reproduced for the S1 reproduction row.

    K=16 with a fixed episode list and JT/MAML at 600/400 steps: this is what
    the previous round actually ran, and reproducing it bit for bit is the only
    way to claim the audit started from the published numbers.
    """
    return experts_v2.ExpertConfigV2(
        hidden_sizes=(64, 64),
        jt_steps=600,
        maml_steps=400,
        maml_inner_lr=1e-2,
        maml_inner_steps=5,
        maml_train_support_k=16,
        maml_train_query_k=32,
        first_order=False,
        seed=int(seed),
        episode_mode="fixed",
        eval_every=50,
        validate_on_val=False,
    )


def _condense(record: Mapping[str, Any]) -> Dict[str, Any]:
    """Drop the per-step curves so the S1 report stays readable.

    The full curves are written separately by the caller under
    ``results/cmte2/s1/curves``; the report only keeps the decisions.
    """
    keep = (
        "expert",
        "steps_run",
        "step_budget",
        "selection",
        "selected_step",
        "validation_mse",
        "final_train_loss",
        "first_train_loss",
        "final_outer_loss",
        "first_outer_loss",
        "final_grad_norm",
        "episode_mode",
        "meta_support_k",
        "second_order",
        "config_fingerprint",
    )
    return {key: record[key] for key in keep if key in record}


def _curves(record: Mapping[str, Any]) -> Dict[str, Any]:
    """The full per-step curves, written next to the report for later plotting."""
    return {
        "expert": record.get("expert"),
        "train_loss_curve": record.get("train_loss_curve"),
        "outer_loss_curve": record.get("outer_loss_curve"),
        "inner_loss_last_curve": record.get("inner_loss_last_curve"),
        "validation_history": record.get("validation_history"),
    }


def corpus_feature_tables(
    corpus: "m1_mod.P1Corpus", task_ids: Sequence[str]
) -> Dict[str, np.ndarray]:
    """6-dim design+condition feature table per task (P1Corpus stores 4 dims)."""
    return experts_v2.corpus_feature_tables(corpus, task_ids)


def corpus_label_tables(
    corpus: "m1_mod.P1Corpus", task_ids: Sequence[str]
) -> Dict[str, np.ndarray]:
    return experts_v2.corpus_labels(corpus, task_ids)


def train_fold_model(
    fold: "crossfit1.SourceFold",
    corpus: "m1_mod.P1Corpus",
    config: experts_v2.ExpertConfigV2,
    *,
    validation: Optional[Sequence[Any]] = None,
    progress=None,
) -> Tuple["crossfit1.FoldModel", Dict[str, Any], Dict[str, Any]]:
    """Train both experts on one fold's 24 tasks with fold-local normalisation.

    This is deliberately *not* ``crossfit.train_pooled_model``: that helper
    hands MAML the CMTE#1 fixed episode list, which is one of the defects this
    round has to remove.  Everything else (the pooled feature matrix, the fold
    normaliser, the Adam loop) is the CMTE#1 code path unchanged.
    """
    train_ids = list(fold.train_task_ids)
    features_by_task = corpus_feature_tables(corpus, train_ids)
    labels_by_task = corpus_label_tables(corpus, train_ids)
    features = np.vstack([features_by_task[task_id] for task_id in train_ids])
    targets = np.concatenate([labels_by_task[task_id] for task_id in train_ids])
    normalizer = crossfit1.FoldNormalizer.fit(fold.fold, targets, len(train_ids))
    z_targets = normalizer.transform(targets)
    if progress:
        progress("fold %d: JT %d steps on %d rows" % (fold.fold, config.jt_steps, features.shape[0]))
    start = time.time()
    jt, jt_record = experts_v2.train_jt(
        config, features, z_targets, validation=validation, normalizer=normalizer
    )
    jt_seconds = time.time() - start
    if progress:
        progress(
            "fold %d: JT %.1f s val %.3e; MAML %d steps"
            % (fold.fold, jt_seconds, jt_record["validation_mse"], config.maml_steps)
        )
    source = experts_v2.build_episode_source(
        train_ids,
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
        progress(
            "fold %d: MAML %.1f s val %.3e"
            % (fold.fold, maml_seconds, maml_record["validation_mse"])
        )
    model = crossfit1.FoldModel(
        fold=fold.fold, normalizer=normalizer, jt=jt, maml=maml
    )
    timing = {
        "jt_seconds": jt_seconds,
        "maml_seconds": maml_seconds,
        "n_rows": int(features.shape[0]),
        "n_tasks": len(train_ids),
    }
    records = {"jt": jt_record, "maml": maml_record, "timing": timing}
    return model, records, timing


# --------------------------------------------------------------------------
# Out-of-fold instances: the K support points every arm is allowed to see
# --------------------------------------------------------------------------


def draw_instances(
    fold: "crossfit1.SourceFold",
    corpus: "m1_mod.P1Corpus",
    rng: np.random.Generator,
    *,
    support_k: int,
    query_size: int,
) -> Dict[str, Dict[str, Any]]:
    """One disjoint support/query split per held-out task of this fold.

    Same rule as CMTE#1 (a single permutation, support first, query next, both
    sorted) so the two rounds are comparable, but the designs are the task's own
    pre-registered 256 P1 lattice points -- no new evaluation is bought.
    """
    instances: Dict[str, Dict[str, Any]] = {}
    for task_id in fold.eval_task_ids:
        designs = list(corpus.task_designs[task_id])
        labels = np.asarray(corpus.task_labels[task_id], dtype=float).reshape(-1)
        order = rng.permutation(labels.size)
        support_index = np.sort(order[: int(support_k)])
        query_index = np.sort(order[int(support_k) : int(support_k) + int(query_size)])
        instances[task_id] = {
            "designs": designs,
            "labels": labels,
            "support_index": support_index,
            "query_index": query_index,
            "support_designs": [designs[int(i)] for i in support_index],
            "support_labels": [float(labels[int(i)]) for i in support_index],
            "query_designs": [designs[int(i)] for i in query_index],
            "query_labels": np.asarray([float(labels[int(i)]) for i in query_index]),
        }
    return instances


def oof_predictions(
    fold: "crossfit1.SourceFold",
    model: "crossfit1.FoldModel",
    task: "task_mod.CMTETask",
    instance: Mapping[str, Any],
    *,
    support_k: int,
) -> Tuple[List[float], List[float], List[float], List[float]]:
    """Adapt on the K support labels and predict the held-out query designs.

    Returns (jt, maml, jt_zero_shot, maml_zero_shot).  The zero-shot columns are
    the same networks *without* adaptation: the difference between the two is
    the only honest way to say how much the K labels are worth.
    """
    fold = fold  # the model already carries the fold index
    normalizer = model.normalizer
    support_x = task_mod.stack_features(instance["support_designs"], task)
    query_x = task_mod.stack_features(instance["query_designs"], task)
    z_support = normalizer.transform(instance["support_labels"]).reshape(-1, 1)
    jt_tensors = model.jt.adapt(support_x, z_support)
    jt_prediction = normalizer.inverse(model.jt.predict_with(query_x, jt_tensors))
    maml_parameters = model.maml.adapt(support_x, z_support)
    maml_prediction = normalizer.inverse(
        model.maml.predict(query_x, parameters=maml_parameters)
    )
    jt_frozen = model.jt.frozen_initial_tensors()
    jt_zero = normalizer.inverse(model.jt.predict_with(query_x, jt_frozen))
    maml_frozen = model.maml.frozen_initial_parameters()
    maml_zero = normalizer.inverse(model.maml.predict(query_x, parameters=maml_frozen))
    return (
        [float(v) for v in np.asarray(jt_prediction).reshape(-1)],
        [float(v) for v in np.asarray(maml_prediction).reshape(-1)],
        [float(v) for v in np.asarray(jt_zero).reshape(-1)],
        [float(v) for v in np.asarray(maml_zero).reshape(-1)],
    )


def cross_fit(
    corpus: "m1_mod.P1Corpus",
    folds: Sequence["crossfit1.SourceFold"],
    config: experts_v2.ExpertConfigV2,
    *,
    support_k: int = contract.SUPPORT_K_MAIN,
    query_size: int = 32,
    seed: int = contract.CMTE1_SPLIT_SEED,
    validation: Optional[Sequence[Any]] = None,
    progress=None,
) -> Dict[str, Any]:
    """Four-fold cross-fitting with the CMTE#2 expert trainer.

    Each fold retrains both experts from scratch on its 24 training tasks; the 8
    evaluation tasks are only ever adapted to, never trained on.  The fold
    normaliser is refit inside every fold, so no statistic crosses a fold
    boundary.
    """
    rng = np.random.default_rng(int(seed))
    rows: List["crossfit1.OOFPrediction"] = []
    models: List["crossfit1.FoldModel"] = []
    fold_records: List[Dict[str, Any]] = []
    instances: Dict[str, Dict[str, Any]] = {}
    zero_shot: Dict[str, Dict[str, List[float]]] = {}
    for fold in folds:
        if progress:
            progress("fold %d/%d" % (fold.fold + 1, len(folds)))
        model, records, timing = train_fold_model(
            fold, corpus, config, validation=validation, progress=progress
        )
        models.append(model)
        fold_records.append(
            {
                "fold": int(fold.fold),
                "train_task_ids": list(fold.train_task_ids),
                "eval_task_ids": list(fold.eval_task_ids),
                "normalizer": model.normalizer.to_dict(),
                "jt": _condense(records["jt"]),
                "maml": _condense(records["maml"]),
                "timing": timing,
            }
        )
        drawn = draw_instances(
            fold, corpus, rng, support_k=support_k, query_size=query_size
        )
        for task_id, instance in drawn.items():
            task = corpus.tasks[task_id]
            jt_values, maml_values, jt_zero, maml_zero = oof_predictions(
                fold, model, task, instance, support_k=support_k
            )
            instances[task_id] = instance
            zero_shot[task_id] = {"jt": jt_zero, "maml": maml_zero}
            for position, design_index in enumerate(instance["query_index"]):
                jt_value = jt_values[position]
                maml_value = maml_values[position]
                target = float(instance["query_labels"][position])
                rows.append(
                    crossfit1.OOFPrediction(
                        task_id=task_id,
                        fold=int(fold.fold),
                        support_k=int(support_k),
                        design_index=int(design_index),
                        jt_prediction=jt_value,
                        maml_prediction=maml_value,
                        fused_prediction=0.5 * (jt_value + maml_value),
                        weight=0.5,
                        target=target,
                        target_normalised=float(model.normalizer.transform(target)),
                    )
                )
    return {
        "rows": rows,
        "models": models,
        "fold_records": fold_records,
        "instances": instances,
        "zero_shot": zero_shot,
    }


def task_error_table(
    rows: Sequence["crossfit1.OOFPrediction"],
) -> Dict[str, Dict[str, float]]:
    """Per-task MSE / MAE for each expert and the neutral 0.5 mixture."""
    by_task: Dict[str, List["crossfit1.OOFPrediction"]] = {}
    for row in rows:
        by_task.setdefault(row.task_id, []).append(row)
    table: Dict[str, Dict[str, float]] = {}
    for task_id, subset in by_task.items():
        target = np.asarray([row.target for row in subset], dtype=float)
        jt = np.asarray([row.jt_prediction for row in subset], dtype=float)
        maml = np.asarray([row.maml_prediction for row in subset], dtype=float)
        fused = np.asarray([row.fused_prediction for row in subset], dtype=float)
        entry = {
            "n_rows": int(target.size),
            "jt_mse": float(np.mean((jt - target) ** 2)),
            "maml_mse": float(np.mean((maml - target) ** 2)),
            "fused_mse": float(np.mean((fused - target) ** 2)),
            "jt_mae": float(np.mean(np.abs(jt - target))),
            "maml_mae": float(np.mean(np.abs(maml - target))),
            "fused_mae": float(np.mean(np.abs(fused - target))),
        }
        jt_rank = metrics.rank_metrics(jt, target, top_k=5)
        maml_rank = metrics.rank_metrics(maml, target, top_k=5)
        fused_rank = metrics.rank_metrics(fused, target, top_k=5)
        for name, block in (
            ("jt", jt_rank),
            ("maml", maml_rank),
            ("fused", fused_rank),
        ):
            for key, value in block.items():
                entry["%s_%s" % (name, key)] = float(value)
        table[task_id] = entry
    return table


def zero_shot_task_table(
    zero_shot: Mapping[str, Mapping[str, Sequence[float]]],
    instances: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Dict[str, float]]:
    """Pre-adaptation error on the same query designs, for the adaptation gain."""
    table: Dict[str, Dict[str, float]] = {}
    for task_id, block in zero_shot.items():
        if task_id not in instances:
            continue
        target = np.asarray(instances[task_id]["query_labels"], dtype=float)
        table[task_id] = {
            "jt_zero_shot_mse": float(
                np.mean((np.asarray(block["jt"], dtype=float) - target) ** 2)
            ),
            "maml_zero_shot_mse": float(
                np.mean((np.asarray(block["maml"], dtype=float) - target) ** 2)
            ),
        }
    return table


# --------------------------------------------------------------------------
# Gate prior w0: learned from source folds only, never from the fused tasks
# --------------------------------------------------------------------------


def gate_weight_table(
    predictions: Sequence["crossfit1.OOFPrediction"],
    corpus: "m1_mod.P1Corpus",
    *,
    config: Optional["gate_mod.GateConfig"] = None,
    support_k: int = contract.SUPPORT_K_MAIN,
) -> Tuple[Dict[str, float], Dict[str, Any], "gate_mod.GatePrior"]:
    """Fit the gate on source-task out-of-fold rows and read w0 per task.

    The gate is the only place a prior weight can come from without touching a
    held-out label: it is trained on the same cross-fitted source predictions and
    its input vector is the task-level diagnostic set, not the K labels.
    """
    prior, report = m1_mod.fit_gate_prior(
        predictions, corpus, config=config, support_k=support_k
    )
    features, _jt, _maml, _targets, groups = m1_mod._oof_gate_rows(
        predictions, corpus, support_k
    )
    first_row: Dict[str, np.ndarray] = {}
    for row, group in zip(features, groups):
        first_row.setdefault(str(group), row)
    table: Dict[str, float] = {}
    for task_id, row in first_row.items():
        table[task_id] = float(prior.prior(row.reshape(1, -1))[0])
    report["w0_mean"] = float(np.mean(list(table.values()))) if table else float("nan")
    report["w0_min"] = float(np.min(list(table.values()))) if table else float("nan")
    report["w0_max"] = float(np.max(list(table.values()))) if table else float("nan")
    return table, report, prior


# --------------------------------------------------------------------------
# Scale-consistent calibration and the lambda grid
# --------------------------------------------------------------------------


def lambda_key(value: float) -> str:
    """Stable string key for a lambda value (0.0 -> '0')."""
    if value == 0.0:
        return "0"
    text = ("%.10f" % float(value)).rstrip("0").rstrip(".")
    return text


def calibration_grid(
    rows: Sequence["crossfit1.OOFPrediction"],
    models_by_task: Mapping[str, "crossfit1.FoldModel"],
    instances: Mapping[str, Mapping[str, Any]],
    corpus: "m1_mod.P1Corpus",
    w0_table: Mapping[str, float],
    *,
    lambda_grid: Sequence[float] = contract.LAMBDA_GRID,
    policy: "fusion.RejectionPolicy" = fusion.DEFAULT_POLICY,
    progress=None,
) -> Dict[str, Any]:
    """Calibrate every held-out task once and re-solve it for each lambda.

    The leave-one-out refits are the expensive part and do not depend on lambda,
    so they run once per task; each lambda is then a closed-form re-solve on the
    same residuals.  The CMTE#1 rule is evaluated alongside through its own
    original function, which is what makes the two rules comparable number for
    number.
    """
    by_task: Dict[str, List["crossfit1.OOFPrediction"]] = {}
    for row in rows:
        by_task.setdefault(row.task_id, []).append(row)
    per_task: Dict[str, Dict[str, Any]] = {}
    for task_id in sorted(by_task):
        if task_id not in models_by_task:
            raise S1Error("no fold model recorded for task %r" % (task_id,))
        if task_id not in instances:
            raise S1Error("no support/query split recorded for task %r" % (task_id,))
        if task_id not in w0_table:
            raise S1Error("no gate prior recorded for task %r" % (task_id,))
        model = models_by_task[task_id]
        task = corpus.tasks[task_id]
        instance = instances[task_id]
        scale = float(model.normalizer.std)
        points = fusion.calibration_points(
            model,
            task,
            instance["support_designs"],
            instance["support_labels"],
            scale=scale,
        )
        weights: Dict[str, Dict[str, Any]] = {}
        for lambda_base in lambda_grid:
            record = fusion.weight_for_lambda(
                points, w0=w0_table[task_id], lambda_base=float(lambda_base), policy=policy
            )
            weights[lambda_key(float(lambda_base))] = record
        legacy = calib1.calibrate(
            model,
            task,
            instance["support_designs"],
            instance["support_labels"],
            w0=float(w0_table[task_id]),
        )
        per_task[task_id] = {
            "task_id": task_id,
            "fold": int(model.fold),
            "scale": scale,
            "w0": float(w0_table[task_id]),
            "requested_support_k": int(points["requested_support_k"]),
            "effective_support_k": int(points["effective_support_k"]),
            "failed_points": list(points["failed_points"]),
            "mean_d_squared_raw": float(points["mean_d_squared_raw"]),
            "mean_d_squared_scaled": float(points["mean_d_squared_scaled"]),
            "lambda_k_legacy": float(calib1.shrinkage_lambda(max(1, points["effective_support_k"]))),
            "weights": weights,
            "legacy": {
                "weight": float(legacy["weight"]),
                "fallback_reason": legacy["fallback_reason"],
                "lambda_k": legacy["lambda_k"],
                "mean_delta_squared": float(legacy["mean_delta_squared"]),
            },
        }
        if progress:
            progress(
                "calibrate %s: w0 %.3f raw d2 %.2e scaled d2 %.2e"
                % (
                    task_id,
                    float(w0_table[task_id]),
                    float(points["mean_d_squared_raw"]),
                    float(points["mean_d_squared_scaled"]),
                )
            )
    return per_task


def fused_errors_for_weight(
    rows: Sequence["crossfit1.OOFPrediction"],
    weights: Mapping[str, float],
) -> Dict[str, Any]:
    """Task-level error of (1-w)*JT + w*MAML, with ranking diagnostics."""
    by_task: Dict[str, List["crossfit1.OOFPrediction"]] = {}
    for row in rows:
        by_task.setdefault(row.task_id, []).append(row)
    per_task: Dict[str, Dict[str, float]] = {}
    for task_id, subset in by_task.items():
        weight = float(weights[task_id])
        target = np.asarray([row.target for row in subset], dtype=float)
        jt = np.asarray([row.jt_prediction for row in subset], dtype=float)
        maml = np.asarray([row.maml_prediction for row in subset], dtype=float)
        fused = (1.0 - weight) * jt + weight * maml
        entry = {
            "weight": weight,
            "mse": float(np.mean((fused - target) ** 2)),
            "mae": float(np.mean(np.abs(fused - target))),
            "jt_mse": float(np.mean((jt - target) ** 2)),
            "maml_mse": float(np.mean((maml - target) ** 2)),
        }
        ranks = metrics.rank_metrics(fused, target, top_k=5)
        entry["spearman"] = float(ranks["spearman"])
        entry["kendall_tau"] = float(ranks["kendall_tau"])
        entry["top_k_overlap"] = float(ranks["top_k_overlap"])
        per_task[task_id] = entry
    values = np.asarray([entry["mse"] for entry in per_task.values()], dtype=float)
    jt_values = np.asarray([entry["jt_mse"] for entry in per_task.values()], dtype=float)
    maml_values = np.asarray([entry["maml_mse"] for entry in per_task.values()], dtype=float)
    return {
        "n_tasks": int(values.size),
        "mean_task_mse": float(np.mean(values)) if values.size else float("nan"),
        "median_task_mse": float(np.median(values)) if values.size else float("nan"),
        "mean_task_mae": float(
            np.mean([entry["mae"] for entry in per_task.values()])
        )
        if per_task
        else float("nan"),
        "mean_weight": float(np.mean([entry["weight"] for entry in per_task.values()]))
        if per_task
        else float("nan"),
        "n_tasks_better_than_jt": int(np.sum(values < jt_values)),
        "n_tasks_better_than_maml": int(np.sum(values < maml_values)),
        "n_tasks_better_than_both": int(np.sum((values < jt_values) & (values < maml_values))),
        "per_task": per_task,
    }


def lambda_sweep(
    rows: Sequence["crossfit1.OOFPrediction"],
    per_task_calibration: Mapping[str, Mapping[str, Any]],
    *,
    lambda_grid: Sequence[float] = contract.LAMBDA_GRID,
) -> Dict[str, Any]:
    """One fused-error table per lambda, plus the CMTE#1 rule as a control."""
    table: Dict[str, Any] = {}
    for lambda_base in lambda_grid:
        key = lambda_key(float(lambda_base))
        weights = {
            task_id: float(block["weights"][key]["weight"])
            for task_id, block in per_task_calibration.items()
        }
        rejected = {
            task_id: block["weights"][key]
            for task_id, block in per_task_calibration.items()
            if not block["weights"][key]["accepted"]
        }
        block = fused_errors_for_weight(rows, weights)
        block["lambda_base"] = float(lambda_base)
        block["n_rejected"] = len(rejected)
        block["rejection_reasons"] = _count_reasons(
            item["rejection_reason"] for item in rejected.values()
        )
        block["fallback_to"] = _count_reasons(
            item["fallback_to"] for item in rejected.values()
        )
        block["lambda_ratio_scaled_median"] = float(
            np.median(
                [float(item["weights"][key]["lambda_ratio_scaled"]) for item in per_task_calibration.values()]
            )
        )
        table[key] = block
    legacy_weights = {
        task_id: float(block["legacy"]["weight"])
        for task_id, block in per_task_calibration.items()
    }
    legacy_block = fused_errors_for_weight(rows, legacy_weights)
    legacy_block["n_rejected"] = 0
    legacy_block["legacy_reasons"] = _count_reasons(
        block["legacy"]["fallback_reason"] for block in per_task_calibration.values()
    )
    table["legacy_cmte1_rule"] = legacy_block
    return table


def _count_reasons(values: Any) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for value in values:
        key = "NONE" if value is None else str(value)
        counts[key] = counts.get(key, 0) + 1
    return counts


def select_lambda(sweep: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
    """Pick lambda_base on the held-out tasks by mean task MSE.

    Ties are broken towards the *larger* lambda (more shrinkage), which is the
    conservative direction: a tie means the data cannot distinguish the two, so
    prefer the rule that leans on the prior.
    """
    candidates = {
        key: block
        for key, block in sweep.items()
        if key != "legacy_cmte1_rule" and block.get("n_tasks", 0) > 0
    }
    if not candidates:
        raise S1Error("empty lambda sweep")
    ordered = sorted(
        candidates.items(),
        key=lambda item: (float(item[1]["mean_task_mse"]), -float(item[1]["lambda_base"])),
    )
    best_key, best_block = ordered[0]
    ranking = [
        {
            "lambda_key": key,
            "lambda_base": float(block["lambda_base"]),
            "mean_task_mse": float(block["mean_task_mse"]),
            "n_rejected": int(block["n_rejected"]),
        }
        for key, block in ordered
    ]
    return {
        "selected_key": best_key,
        "selected_lambda_base": float(best_block["lambda_base"]),
        "selected_mean_task_mse": float(best_block["mean_task_mse"]),
        "ranking": ranking,
    }


# --------------------------------------------------------------------------
# One seed, end to end
# --------------------------------------------------------------------------


def models_by_task(
    models: Sequence["crossfit1.FoldModel"],
    fold_records: Sequence[Mapping[str, Any]],
) -> Dict[str, "crossfit1.FoldModel"]:
    """Map every held-out task back to the fold model that never trained on it."""
    table: Dict[str, "crossfit1.FoldModel"] = {}
    for model, record in zip(models, fold_records):
        for task_id in record["eval_task_ids"]:
            table[str(task_id)] = model
    return table


def summarise_seed(
    seed: int,
    result: Mapping[str, Any],
    corpus: "m1_mod.P1Corpus",
    *,
    lambda_grid: Sequence[float] = contract.LAMBDA_GRID,
    policy: "fusion.RejectionPolicy" = fusion.DEFAULT_POLICY,
    progress=None,
) -> Dict[str, Any]:
    """Turn one seed's cross-fit into the S1 read-out for that seed."""
    rows = result["rows"]
    task_errors = task_error_table(rows)
    zero_table = zero_shot_task_table(result["zero_shot"], result["instances"])
    w0_table, gate_report, _prior = gate_weight_table(rows, corpus)
    by_task = models_by_task(result["models"], result["fold_records"])
    calibration = calibration_grid(
        rows,
        by_task,
        result["instances"],
        corpus,
        w0_table,
        lambda_grid=lambda_grid,
        policy=policy,
        progress=progress,
    )
    sweep = lambda_sweep(rows, calibration, lambda_grid=lambda_grid)
    selection = select_lambda(sweep)
    totals = {
        "jt_mse": float(np.mean([block["jt_mse"] for block in task_errors.values()])),
        "maml_mse": float(np.mean([block["maml_mse"] for block in task_errors.values()])),
        "fused_mse": float(np.mean([block["fused_mse"] for block in task_errors.values()])),
        "jt_mae": float(np.mean([block["jt_mae"] for block in task_errors.values()])),
        "maml_mae": float(np.mean([block["maml_mae"] for block in task_errors.values()])),
        "fused_mae": float(np.mean([block["fused_mae"] for block in task_errors.values()])),
    }
    zero_totals = {
        "jt_zero_shot_mse": float(
            np.mean([block["jt_zero_shot_mse"] for block in zero_table.values()])
        ),
        "maml_zero_shot_mse": float(
            np.mean([block["maml_zero_shot_mse"] for block in zero_table.values()])
        ),
    }
    return {
        "seed": int(seed),
        "n_rows": len(rows),
        "n_tasks": len(task_errors),
        "totals": totals,
        "zero_shot": zero_totals,
        "fold_records": list(result["fold_records"]),
        "task_errors": task_errors,
        "zero_shot_by_task": zero_table,
        "gate": gate_report,
        "calibration": calibration,
        "lambda_sweep": sweep,
        "selection": selection,
    }


def summarise_seeds(
    per_seed: Sequence[Mapping[str, Any]],
    *,
    lambda_grid: Sequence[float] = contract.LAMBDA_GRID,
) -> Dict[str, Any]:
    """Average the per-seed read-outs; task identity is preserved throughout."""
    if not per_seed:
        raise S1Error("no seeds were run")
    keys = [lambda_key(float(value)) for value in lambda_grid]
    experts = {
        "jt_mse": float(np.mean([block["totals"]["jt_mse"] for block in per_seed])),
        "maml_mse": float(np.mean([block["totals"]["maml_mse"] for block in per_seed])),
        "fused_mse": float(np.mean([block["totals"]["fused_mse"] for block in per_seed])),
        "jt_mae": float(np.mean([block["totals"]["jt_mae"] for block in per_seed])),
        "maml_mae": float(np.mean([block["totals"]["maml_mae"] for block in per_seed])),
        "fused_mae": float(np.mean([block["totals"]["fused_mae"] for block in per_seed])),
        "jt_zero_shot_mse": float(
            np.mean([block["zero_shot"]["jt_zero_shot_mse"] for block in per_seed])
        ),
        "maml_zero_shot_mse": float(
            np.mean([block["zero_shot"]["maml_zero_shot_mse"] for block in per_seed])
        ),
    }
    experts["maml_over_jt_error_ratio"] = (
        float(experts["maml_mse"] / experts["jt_mse"]) if experts["jt_mse"] > 0 else float("inf")
    )
    experts["adaptation_gain_jt"] = (
        float(1.0 - experts["jt_mse"] / experts["jt_zero_shot_mse"])
        if experts["jt_zero_shot_mse"] > 0
        else float("nan")
    )
    experts["adaptation_gain_maml"] = (
        float(1.0 - experts["maml_mse"] / experts["maml_zero_shot_mse"])
        if experts["maml_zero_shot_mse"] > 0
        else float("nan")
    )
    lambda_summary: Dict[str, Any] = {}
    for key in keys:
        blocks = [block["lambda_sweep"][key] for block in per_seed]
        lambda_summary[key] = {
            "lambda_base": float(blocks[0]["lambda_base"]),
            "mean_task_mse": float(np.mean([item["mean_task_mse"] for item in blocks])),
            "mean_task_mae": float(np.mean([item["mean_task_mae"] for item in blocks])),
            "mean_weight": float(np.mean([item["mean_weight"] for item in blocks])),
            "n_rejected_total": int(sum(item["n_rejected"] for item in blocks)),
            "n_tasks_total": int(sum(item["n_tasks"] for item in blocks)),
            "n_tasks_better_than_jt_total": int(
                sum(item["n_tasks_better_than_jt"] for item in blocks)
            ),
            "n_tasks_better_than_both_total": int(
                sum(item["n_tasks_better_than_both"] for item in blocks)
            ),
            "lambda_ratio_scaled_median": float(
                np.median([item["lambda_ratio_scaled_median"] for item in blocks])
            ),
            "rejection_reasons": _merge_counts(
                item["rejection_reasons"] for item in blocks
            ),
        }
    legacy_blocks = [block["lambda_sweep"]["legacy_cmte1_rule"] for block in per_seed]
    legacy_summary = {
        "mean_task_mse": float(np.mean([item["mean_task_mse"] for item in legacy_blocks])),
        "mean_task_mae": float(np.mean([item["mean_task_mae"] for item in legacy_blocks])),
        "mean_weight": float(np.mean([item["mean_weight"] for item in legacy_blocks])),
        "n_tasks_better_than_jt_total": int(
            sum(item["n_tasks_better_than_jt"] for item in legacy_blocks)
        ),
        "n_tasks_better_than_both_total": int(
            sum(item["n_tasks_better_than_both"] for item in legacy_blocks)
        ),
        "fallback_reasons": _merge_counts(
            item["legacy_reasons"] for item in legacy_blocks
        ),
    }
    best = min(
        keys,
        key=lambda key: (lambda_summary[key]["mean_task_mse"], -lambda_summary[key]["lambda_base"]),
    )
    return {
        "n_seeds": len(per_seed),
        "seeds": [int(block["seed"]) for block in per_seed],
        "experts": experts,
        "lambda_summary": lambda_summary,
        "legacy_cmte1_rule": legacy_summary,
        "best_lambda_key": best,
        "best_lambda_base": float(lambda_summary[best]["lambda_base"]),
        "best_lambda_mean_task_mse": float(lambda_summary[best]["mean_task_mse"]),
        "selections": [
            {
                "seed": int(block["seed"]),
                "selected_key": block["selection"]["selected_key"],
                "selected_lambda_base": block["selection"]["selected_lambda_base"],
                "selected_mean_task_mse": block["selection"]["selected_mean_task_mse"],
            }
            for block in per_seed
        ],
    }


def _merge_counts(values: Any) -> Dict[str, int]:
    merged: Dict[str, int] = {}
    for block in values:
        for key, count in block.items():
            merged[str(key)] = merged.get(str(key), 0) + int(count)
    return merged


# --------------------------------------------------------------------------
# Stage driver
# --------------------------------------------------------------------------


def run_s1(
    *,
    p1_root: str,
    split: Optional[Mapping[str, Any]] = None,
    seeds: Sequence[int] = contract.MODEL_SEEDS,
    config_factory=selected_config,
    lambda_grid: Sequence[float] = contract.LAMBDA_GRID,
    query_size: int = 32,
    instance_seed: int = contract.CMTE1_SPLIT_SEED,
    progress=None,
) -> Dict[str, Any]:
    """Run the whole zero-cost development stage over the five model seeds.

    The support/query draw is deliberately *common* across model seeds: the same
    K points and the same query designs for every seed, so a seed-to-seed spread
    is a training-seed spread and not a re-draw of the evaluation instances.
    """
    split = split_mod.build_split() if split is None else split
    corpus = m1_mod.load_corpus(split, p1_root, splits=("source", "val"))
    source_ids = [task.task_id for task in split["source"]]
    folds = crossfit1.build_folds(source_ids, seed=contract.CMTE1_SPLIT_SEED)
    validation_ids = [task.task_id for task in split["val"] if task.task_id in corpus.tasks]
    validation = experts_v2.build_validation_tasks(
        validation_ids,
        corpus_feature_tables(corpus, validation_ids),
        corpus_label_tables(corpus, validation_ids),
        support_k=contract.SUPPORT_K_MAIN,
        query_k=32,
        seed=contract.CMTE2_SPLIT_SEED,
    )
    per_seed: List[Dict[str, Any]] = []
    started = time.time()
    for seed in seeds:
        config = config_factory(int(seed))
        if progress:
            progress("seed %d: config %s" % (int(seed), config.fingerprint()))
        result = cross_fit(
            corpus,
            folds,
            config,
            query_size=query_size,
            seed=instance_seed,
            validation=validation,
            progress=progress,
        )
        block = summarise_seed(
            int(seed), result, corpus, lambda_grid=lambda_grid, progress=progress
        )
        block["config"] = config.to_dict()
        block["config_fingerprint"] = config.fingerprint()
        per_seed.append(block)
        if progress:
            progress(
                "seed %d: jt %.4e maml %.4e fused %.4e best lambda %s"
                % (
                    int(seed),
                    block["totals"]["jt_mse"],
                    block["totals"]["maml_mse"],
                    block["totals"]["fused_mse"],
                    block["selection"]["selected_key"],
                )
            )
    summary = summarise_seeds(per_seed, lambda_grid=lambda_grid)
    return {
        "schema": SCHEMA,
        "s1_version": S1_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "base_sha": contract.BASE_SHA,
        "p1_root": str(p1_root),
        "p1_manifest_digest": contract.REUSED_P1_MANIFEST_DIGEST,
        "split_fingerprint": split_mod.split_fingerprint(split),
        "instance_seed": int(instance_seed),
        "query_size": int(query_size),
        "support_k": contract.SUPPORT_K_MAIN,
        "lambda_grid": [float(value) for value in lambda_grid],
        "fold_fingerprint": crossfit1.fold_fingerprint(folds),
        "n_validation_tasks": len(validation),
        "validation_seed": int(contract.CMTE2_SPLIT_SEED),
        "aerodynamic_evaluations": 0,
        "elapsed_seconds": float(time.time() - started),
        "summary": summary,
        "seeds": per_seed,
    }


def legacy_reproduction(
    *,
    p1_root: str,
    split: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Re-run the CMTE#1 M1 configuration unchanged, as the S1 control row.

    This is the only way to prove the new trainer did not silently move the
    baseline: the numbers here must reproduce the published CMTE#1 M1 report.
    """
    split = split_mod.build_split() if split is None else split
    started = time.time()
    _bundle, report = m1_mod.build_m1(split, p1_root)
    oof = report["oof"]["by_support_k"][int(contract.SUPPORT_K_MAIN)]
    return {
        "schema": "cmte2.s1_legacy.v1",
        "p1_manifest_digest": contract.REUSED_P1_MANIFEST_DIGEST,
        "fold_fingerprint": report["fold_fingerprint"],
        "gate_fingerprint": report["gate"]["gate_fingerprint"],
        "n_rows": int(oof["n_rows"]),
        "n_tasks": int(oof["n_tasks"]),
        "mean_task_mse_jt": float(oof["mean_task_mse_jt"]),
        "mean_task_mse_maml": float(oof["mean_task_mse_maml"]),
        "mean_task_mse_fused": float(oof["mean_task_mse_fused"]),
        "maml_wins": int(oof["maml_wins"]),
        "elapsed_seconds": float(time.time() - started),
    }


def write_report(payload: Mapping[str, Any], path: str) -> str:
    """Write the S1 report and return its sha256."""
    import hashlib
    import json
    import os

    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    blob = json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(blob + "\n")
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()

