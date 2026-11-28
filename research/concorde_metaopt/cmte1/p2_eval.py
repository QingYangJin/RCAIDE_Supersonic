"""CMTE1 test-split predictive evaluation on the already-paid P2 sealed queries.

P2 bought 128 sealed query designs for each of the 24 test tasks.  Those labels were
never allowed to touch any fitting step; here they are used once, as an evaluation
set, to answer a question the optimisation endpoints cannot: how accurate is each
arm as a predictor of CL on the test conditions, and does the structural baseline
CL ~ c(x) + a(x) alpha + b(x) twist already explain the same variance?

The support set for a test task is taken from the recorded P4 trajectories: every arm
spends its first five evaluations on the same five shared support designs, so those
five labels are already paid for and are identical across arms.
"""

from __future__ import annotations

import json
import os

import numpy as np

from research.concorde_metaopt.cmte1 import arms as arms_mod
from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import structural_baseline as baseline_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod

SCHEMA = 'cmte1.p2_eval.v1'
P2_EVAL_VERSION = '1.0.0'
SUPPORT_K = contract.SUPPORT_K_MAIN
STRUCTURAL = 'STRUCTURAL_BASELINE'
EVAL_ARMS = (
    contract.ARM_COND_JT,
    contract.ARM_COND_MAML,
    contract.ARM_EQUAL_JT_MAML,
    contract.ARM_PAPER_INSPIRED_STACKING,
    contract.ARM_TWO_JT_GATED_RANK,
    contract.ARM_CMTE,
)


class P2EvalError(RuntimeError):
    """Raised when the sealed query set or the recorded support cannot be read."""


def sealed_queries(p2_root, task_id):
    """Read one test task's sealed query block written by the P2 runner."""
    path = os.path.join(p2_root, "tasks", "%s.json" % task_id)
    if not os.path.isfile(path):
        raise P2EvalError("sealed query block missing: %s" % path)
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    rows = payload.get("rows") or []
    if not rows:
        raise P2EvalError("sealed query block is empty: %s" % path)
    if str(payload.get("stage")) != "P2":
        raise P2EvalError("unexpected stage %r in %s" % (payload.get("stage"), path))
    return payload


def support_from_trajectory(trajectory_root, task_id, *, seed=None, arm=contract.ARM_SOBOL,
                            support_k=SUPPORT_K):
    """Recover the shared K support designs and labels from a recorded P4 trajectory."""
    seed = contract.MODEL_SEEDS[0] if seed is None else int(seed)
    path = os.path.join(trajectory_root, "%s__%s__%d.json" % (task_id, arm, seed))
    if not os.path.isfile(path):
        raise P2EvalError("trajectory missing for support extraction: %s" % path)
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    history = payload.get("history") or []
    if len(history) < support_k:
        raise P2EvalError("trajectory %s has %d rows, need %d support points"
                          % (path, len(history), support_k))
    support = []
    labels = []
    for row in history[:support_k]:
        if str(row.get("status")) != "VALID" or row.get("cl") is None:
            raise P2EvalError("support point %r in %s is not a valid label"
                              % (row.get("index"), path))
        support.append(task_mod.design_feature(row["design"]))
        labels.append(float(row["cl"]))
    return np.asarray(support, dtype=np.float64), np.asarray(labels, dtype=np.float64)


def fit_structural(p1_root, task_ids):
    """Fit the structural baseline on pooled P1 source rows (labels already bought)."""
    rows = []
    for task_id in task_ids:
        path = os.path.join(p1_root, "tasks", "%s.jsonl" % task_id)
        if not os.path.isfile(path):
            raise P2EvalError("P1 rows missing for structural fit: %s" % path)
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                if str(row.get("status")) == "VALID" and row.get("cl") is not None:
                    rows.append(row)
    if not rows:
        raise P2EvalError("no P1 rows available for the structural fit")
    return baseline_mod.StructuralBaseline().fit(rows), len(rows)


def _query_row_feature(row):
    """Prefer the feature recorded with the query; recompute only if it is absent."""
    recorded = row.get("feature")
    if recorded is not None:
        return [float(value) for value in recorded]
    return task_mod.design_feature(row["design"])


def _query_block(block, task):
    designs = [row["design"] for row in block["rows"]]
    features = np.asarray([_query_row_feature(row) for row in block["rows"]], dtype=np.float64)
    targets = np.asarray(
        [
            float("nan") if row.get("cl") is None else float(row["cl"])
            for row in block["rows"]
        ],
        dtype=np.float64,
    )
    statuses = [str(row.get("status")) for row in block["rows"]]
    return designs, features, targets, statuses


def evaluate_task(bundle, task, support, labels, block, *, arms=EVAL_ARMS, structural=None,
                  seed=contract.MODEL_SEEDS[0]):
    """Predict one test task's sealed queries with every arm plus the structural baseline."""
    designs, features, targets, statuses = _query_block(block, task)
    usable = np.asarray([s == "VALID" for s in statuses], dtype=bool)
    if not np.any(usable):
        raise P2EvalError("sealed query block for %s has no valid rows" % task.task_id)
    out = {}
    for arm in arms:
        predictor = arms_mod.build_predictor(arm, bundle)
        if predictor is None:
            continue
        predictor.condition(task, support, labels)
        prediction = np.asarray(predictor.predict(task, features), dtype=np.float64).reshape(-1)
        if prediction.shape[0] != features.shape[0]:
            raise P2EvalError("arm %s returned %d predictions for %d queries"
                              % (arm, prediction.shape[0], features.shape[0]))
        error = prediction[usable] - targets[usable]
        out[arm] = {
            "mse": float(np.mean(error ** 2)),
            "mae": float(np.mean(np.abs(error))),
            "max_abs_error": float(np.max(np.abs(error))) if error.size else None,
            "n_rows": int(error.size),
            "predictions": prediction,
        }
    if structural is not None:
        prediction = np.asarray(
            structural.predict(designs, task.alpha_deg, task.fixed_spanwise_twist_deg),
            dtype=np.float64,
        ).reshape(-1)
        error = prediction[usable] - targets[usable]
        out[STRUCTURAL] = {
            "mse": float(np.mean(error ** 2)),
            "mae": float(np.mean(np.abs(error))),
            "max_abs_error": float(np.max(np.abs(error))) if error.size else None,
            "n_rows": int(error.size),
            "predictions": prediction,
        }
    return out, targets, usable


def summarise(rows, *, arms=EVAL_ARMS, structural=True):
    """Aggregate per-task errors into per-arm, per-stratum means (task is the unit)."""
    labels = list(arms) + ([STRUCTURAL] if structural else [])
    per_arm = {}
    for arm in labels:
        mse = [r["errors"][arm]["mse"] for r in rows if arm in r["errors"]]
        mae = [r["errors"][arm]["mae"] for r in rows if arm in r["errors"]]
        if not mse:
            continue
        per_arm[arm] = {
            "n_tasks": len(mse),
            "mean_task_mse": float(np.mean(mse)),
            "median_task_mse": float(np.median(mse)),
            "mean_task_mae": float(np.mean(mae)),
            "max_task_mse": float(np.max(mse)),
        }
    strata = {}
    for stratum in sorted({r["stratum"] for r in rows}):
        selected = [r for r in rows if r["stratum"] == stratum]
        strata[stratum] = {}
        for arm in labels:
            mse = [r["errors"][arm]["mse"] for r in selected if arm in r["errors"]]
            if mse:
                strata[stratum][arm] = float(np.mean(mse))
    return {
        "schema": SCHEMA,
        "p2_eval_version": P2_EVAL_VERSION,
        "n_tasks": len(rows),
        "n_rows": int(sum(r["errors"][list(r["errors"])[0]]["n_rows"] for r in rows)) if rows else 0,
        "per_arm": per_arm,
        "by_stratum": strata,
    }


def run_p2_eval(split, *, p2_root, p1_root, trajectory_root, bundle,
                task_ids=None, seed=contract.MODEL_SEEDS[0], arms=EVAL_ARMS,
                fit_structural_baseline=True, progress=None):
    """Evaluate every arm (and the structural baseline) on the sealed test queries."""
    test_tasks = list(split["test"])
    selected = test_tasks if task_ids is None else [t for t in test_tasks if t.task_id in set(task_ids)]
    if not selected:
        raise P2EvalError("no test tasks selected for the sealed-query evaluation")
    structural = None
    structural_rows = 0
    if fit_structural_baseline:
        source_ids = [t.task_id for t in split["source"]]
        structural, structural_rows = fit_structural(p1_root, source_ids)
    rows = []
    for index, task in enumerate(selected, start=1):
        support, labels = support_from_trajectory(trajectory_root, task.task_id, seed=seed)
        block = sealed_queries(p2_root, task.task_id)
        errors, _targets, usable = evaluate_task(
            bundle, task, support, labels, block, arms=arms, structural=structural, seed=seed,
        )
        rows.append({
            "task_id": task.task_id,
            "stratum": task.stratum,
            "alpha_deg": float(task.alpha_deg),
            "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
            "n_queries": int(np.sum(usable)),
            "errors": errors,
        })
        if progress is not None:
            progress(index, len(selected), task)
    summary = summarise(rows, arms=arms, structural=fit_structural_baseline)
    payload = {
        "schema": SCHEMA,
        "p2_eval_version": P2_EVAL_VERSION,
        "support_k": int(SUPPORT_K),
        "seed": int(seed),
        "support_source": "recorded P4 shared support (first %d evaluations per task)" % SUPPORT_K,
        "structural_baseline": {
            "fitted": structural is not None,
            "n_train_rows": int(structural_rows),
            "r2": None if structural is None else structural.r2,
            "information": None if structural is None else structural.to_dict(),
        },
        "summary": summary,
        "rows": rows,
    }
    return payload


def strip_predictions(payload):
    """Drop the raw prediction vectors before serialising (they are not needed twice)."""
    for row in payload.get("rows", []):
        for entry in row.get("errors", {}).values():
            entry.pop("predictions", None)
    return payload


def write_report(payload, path):
    import hashlib
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    cleaned = strip_predictions(payload)
    text = json.dumps(cleaned, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
