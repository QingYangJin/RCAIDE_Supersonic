"""Offline K-shot diagnostic for the two experts and their fusion.

Issue section 6 asks for an offline K = 1/3/5/10/20 diagnostic so that the
main K = 5 choice is defensible instead of assumed.  The diagnostic reuses
the frozen P1 lattice, so it charges no aerodynamic evaluation: it only
re-trains the same cross-fitted experts and re-draws smaller or larger
support sets from the same 256 pre-registered designs per task.

Every number here is an out-of-fold prediction: the experts of a fold never
saw the evaluation tasks during training.  The fusion weight is the neutral
0.5 of crossfit, exactly as in the M1 corpus, because this file measures the
experts and not the gate.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Sequence

import numpy as np

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod
from research.concorde_metaopt.cmte1 import experts as expert_mod

SCHEMA = "cmte1.kshot.v1"
KSHOT_VERSION = "1.0.0"
DEFAULT_SUPPORT_SIZES = tuple(int(value) for value in contract.OFFLINE_K_DIAGNOSTICS)
QUERY_SIZE = 32


class KShotError(RuntimeError):
    """Raised when the offline K-shot diagnostic cannot be computed."""


def _mse(errors: Sequence[float]) -> float:
    values = np.asarray(list(errors), dtype=float)
    if values.size == 0:
        return float("nan")
    return float(np.mean(values * values))


def summarise_predictions(predictions: Sequence[Any]) -> Dict[str, Any]:
    """Group the out-of-fold rows by support size and score each expert."""
    by_k: Dict[int, List[Any]] = {}
    for row in predictions:
        by_k.setdefault(int(row.support_k), []).append(row)
    table: Dict[str, Dict[str, Any]] = {}
    for k in sorted(by_k):
        rows = by_k[k]
        targets = np.asarray([row.target for row in rows], dtype=float)
        jt = np.asarray([row.jt_prediction for row in rows], dtype=float)
        maml = np.asarray([row.maml_prediction for row in rows], dtype=float)
        fused = np.asarray([row.fused_prediction for row in rows], dtype=float)
        tasks: Dict[str, Dict[str, float]] = {}
        for task_id in sorted({row.task_id for row in rows}):
            mask = np.asarray([row.task_id == task_id for row in rows], dtype=bool)
            tasks[task_id] = {
                "jt_mse": _mse(targets[mask] - jt[mask]),
                "maml_mse": _mse(targets[mask] - maml[mask]),
                "fused_mse": _mse(targets[mask] - fused[mask]),
            }
        maml_wins = sum(
            1
            for entry in tasks.values()
            if entry["maml_mse"] < entry["jt_mse"]
        )
        fused_wins = sum(
            1
            for entry in tasks.values()
            if entry["fused_mse"] < min(entry["jt_mse"], entry["maml_mse"])
        )
        table[str(k)] = {
            "support_k": int(k),
            "n_rows": int(len(rows)),
            "n_tasks": int(len(tasks)),
            "jt_mse": _mse(targets - jt),
            "maml_mse": _mse(targets - maml),
            "fused_mse": _mse(targets - fused),
            "maml_wins": int(maml_wins),
            "fused_wins": int(fused_wins),
            "best_expert": "MAML" if maml_wins * 2 > len(tasks) else "JT",
            "tasks": tasks,
        }
    return table


def run_kshot(
    corpus: Any,
    *,
    config: Any = None,
    support_sizes: Sequence[int] = DEFAULT_SUPPORT_SIZES,
    query_size: int = QUERY_SIZE,
    seed: int = 20261129,
    folds: Any = None,
) -> Dict[str, Any]:
    """Run the frozen 4-fold cross-fit once per support size."""
    source_ids = [task_id for task_id in corpus.task_designs if task_id.startswith("src_")]
    if not source_ids:
        raise KShotError("corpus holds no source task")
    for task_id in source_ids:
        if len(corpus.task_designs[task_id]) < max(support_sizes) + int(query_size):
            raise KShotError(
                "task %s has fewer than %d designs"
                % (task_id, max(support_sizes) + int(query_size))
            )
    fold_list = list(folds) if folds is not None else crossfit_mod.build_folds(sorted(source_ids), seed=seed)
    crossfit_mod.assert_folds_disjoint(fold_list)
    settings = config if config is not None else expert_mod.ExpertConfig(seed=int(contract.MODEL_SEEDS[0]))
    # One cross-fit call serves every support size: each fold model is trained
    # exactly once and then re-queried with K = 1, 3, 5, 10, 20 draws, so the
    # diagnostic costs no extra aerodynamic evaluation and no extra training.
    predictions, models = crossfit_mod.cross_fit_oof(
        corpus.task_designs,
        corpus.task_labels,
        corpus.tasks,
        fold_list,
        settings,
        support_sizes=tuple(int(k) for k in support_sizes),
        query_size=int(query_size),
        seed=int(seed),
    )
    table = summarise_predictions(predictions)
    return {
        "schema": SCHEMA,
        "kshot_version": KSHOT_VERSION,
        "support_sizes": [int(k) for k in support_sizes],
        "query_size": int(query_size),
        "seed": int(seed),
        "n_folds": len(fold_list),
        "fold_fingerprint": crossfit_mod.fold_fingerprint(fold_list),
        "config": settings.to_dict(),
        "table": table,
        "n_rows": int(len(predictions)),
        "fold_models": [model.to_dict() for model in models],
    }


def write_report(payload: Mapping[str, Any], path: str) -> str:
    """Write the diagnostic JSON and return its SHA-256 digest."""
    import hashlib

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    text = json.dumps(dict(payload), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256((text + "\n").encode("utf-8")).hexdigest()
