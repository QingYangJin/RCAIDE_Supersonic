"""Route-A analysis for CMTE#2: task-level paired statistics with provenance.

Issue #18 section 6 fixes the reading of the route-A matrix:

* the task is the primary unit of replication, so the repeated model seeds are
  averaged inside a task before any test is run;
* the two pre-registered endpoints are the normalised anytime area over B=5..64
  and the best feasible CL at B=64, both reported;
* the primary direct comparisons are CMTE - JT and CMTE - MAML.  Sobol anchors
  the absolute optimisation level but is not an acceptance gate;
* every interval is a task-level bootstrap and every family of p-values is
  Holm corrected inside the family that was pre-registered before the stage ran.

Nothing here spends aerodynamic budget: every number is recomputed from the
trajectories the stage already paid for.
"""

from __future__ import annotations

import glob
import json
import os
from collections import Counter, defaultdict
from typing import Any, Dict, List, Mapping, Optional, Sequence

import numpy as np

from research.concorde_metaopt.cmte1 import stats as stats_mod

from . import contract

SCHEMA = "cmte2.analysis.v1"
ANALYSIS_VERSION = "1.0.0"
DEFAULT_CONTROL = contract.ARM_SOBOL
PRIMARY_CONTRASTS = (contract.ARM_COND_JT, contract.ARM_COND_MAML)


class AnalysisError(RuntimeError):
    """Raised when a stage artefact is missing or inconsistent."""


def load_trajectories(
    root_dir: str,
    *,
    split_name: str,
    arms: Sequence[str] = contract.ROUTE_A_ARMS,
    stage: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Read every recorded route-A trajectory of one stage matrix."""
    pattern = os.path.join(root_dir, "trajectories", "*.json")
    paths = sorted(glob.glob(pattern))
    if not paths:
        raise AnalysisError("no trajectories under %s" % (root_dir,))
    wanted = set(arms)
    rows: List[Dict[str, Any]] = []
    for path in paths:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        arm = payload.get("arm")
        if arm not in wanted:
            continue
        if stage is not None and str(payload.get("stage")) != str(stage):
            raise AnalysisError(
                "trajectory %s belongs to stage %r, expected %r"
                % (path, payload.get("stage"), stage)
            )
        rows.append(
            {
                "split": split_name,
                "stage": payload.get("stage"),
                "task_id": str(payload["task_id"]),
                "arm": str(arm),
                "seed": int(payload["seed"]),
                "budget": int(payload.get("budget") or 0),
                "best_cl": payload.get("best_cl"),
                "anytime": payload.get("anytime_best_cl") or {},
                "n_valid": int(payload.get("n_valid") or 0),
                "n_failed": int(payload.get("n_failed") or 0),
                "guided_kind": (payload.get("initial") or {}).get("guided_kind"),
                "weight": (payload.get("predictor") or {}).get("weight"),
                "w0": (payload.get("predictor") or {}).get("w0"),
                "accepted": (payload.get("predictor") or {}).get("accepted"),
                "rejection_reason": (payload.get("predictor") or {}).get("rejection_reason"),
                "fallback_to": (payload.get("predictor") or {}).get("fallback_to"),
                "path": path,
            }
        )
    if not rows:
        raise AnalysisError(
            "no trajectory rows for the requested arms under %s" % (root_dir,)
        )
    budgets = sorted({int(row["budget"]) for row in rows})
    if len(budgets) != 1:
        raise AnalysisError("mixed trajectory budgets %s under %s" % (budgets, root_dir))
    return rows


def add_anytime_area(
    rows: Sequence[Mapping[str, Any]],
    *,
    checkpoints: Sequence[int] = contract.ROUTE_A_CHECKPOINTS,
) -> List[Dict[str, Any]]:
    """Attach the pre-registered anytime area to every trajectory row."""
    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        anytime = row.get("anytime") or {}
        item["anytime_area"] = stats_mod.anytime_area(
            {str(key): value for key, value in anytime.items()},
            int(row.get("budget") or contract.ROUTE_A_BUDGET),
            checkpoints=tuple(int(point) for point in checkpoints),
        )
        out.append(item)
    return out


def task_level_table(rows: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Average the repeated model seeds inside a task, one row per (task, arm)."""
    grouped: Dict[Any, List[Mapping[str, Any]]] = {}
    for row in rows:
        grouped.setdefault((str(row["task_id"]), str(row["arm"])), []).append(row)
    table: List[Dict[str, Any]] = []
    for (task_id, arm), bucket in sorted(grouped.items()):
        best = [float(row["best_cl"]) for row in bucket if row.get("best_cl") is not None]
        area = [
            float(row["anytime_area"])
            for row in bucket
            if row.get("anytime_area") is not None
        ]
        weights = [
            float(row["weight"])
            for row in bucket
            if row.get("weight") is not None
        ]
        table.append(
            {
                "task_id": task_id,
                "arm": arm,
                "n_repeats": len(bucket),
                "best_cl_mean": float(np.mean(best)) if best else None,
                "best_cl_max": float(np.max(best)) if best else None,
                "best_cl_min": float(np.min(best)) if best else None,
                "anytime_area_mean": float(np.mean(area)) if area else None,
                "weight_mean": float(np.mean(weights)) if weights else None,
                "n_failed": int(sum(int(row.get("n_failed") or 0) for row in bucket)),
                "guided_kinds": sorted({str(row.get("guided_kind")) for row in bucket}),
            }
        )
    return table


# The task-level table stores the averaged columns, so a canonical metric name
# has to be resolved to the column the table actually carries.
_TABLE_COLUMNS = {
    "best_cl": "best_cl_mean",
    "anytime_area": "anytime_area_mean",
    "weight": "weight_mean",
}


def _table_column(value_key: str) -> str:
    return _TABLE_COLUMNS.get(str(value_key), str(value_key))


def _contrast_rows(
    table: Sequence[Mapping[str, Any]],
    *,
    value_key: str,
    left: str,
    right: str,
) -> Dict[str, float]:
    column = _table_column(value_key)
    values: Dict[str, Dict[str, float]] = defaultdict(dict)
    for row in table:
        value = row.get(column)
        if value is None or not np.isfinite(float(value)):
            continue
        values[str(row["task_id"])][str(row["arm"])] = float(value)
    differences: Dict[str, float] = {}
    for task_id, by_arm in values.items():
        if left in by_arm and right in by_arm:
            differences[task_id] = by_arm[left] - by_arm[right]
    return differences


def _describe_contrast(
    differences: Mapping[str, float],
    *,
    resamples: int,
    seed: int,
) -> Dict[str, Any]:
    summary = stats_mod.paired_summary(differences)
    summary["bootstrap"] = stats_mod.bootstrap_interval(
        differences, resamples=resamples, seed=seed
    )
    summary["p_value_raw"] = stats_mod.paired_permutation_p_value(
        differences, resamples=resamples, seed=seed
    )
    return summary


def paired_endpoint(
    table: Sequence[Mapping[str, Any]],
    *,
    value_key: str,
    control: str = DEFAULT_CONTROL,
    resamples: int = contract.BOOTSTRAP_RESAMPLES,
    seed: int = contract.CMTE1_SPLIT_SEED,
) -> Dict[str, Any]:
    """Paired comparison of every arm against the non-learning anchor.

    This family is descriptive: Sobol is the absolute optimisation level, not
    an acceptance gate, so its Holm correction is reported but never used to
    declare the validation hypothesis met.
    """
    arms = sorted({str(row["arm"]) for row in table})
    if control not in arms:
        raise AnalysisError("control arm %r is missing from the table" % (control,))
    comparisons: Dict[str, Any] = {}
    names: List[str] = []
    p_values: List[float] = []
    for arm in arms:
        if arm == control:
            continue
        differences = _contrast_rows(table, value_key=value_key, left=arm, right=control)
        if not differences:
            continue
        comparisons[arm] = _describe_contrast(
            differences, resamples=resamples, seed=seed
        )
        names.append(arm)
        p_values.append(comparisons[arm]["p_value_raw"])
    if p_values:
        holm = stats_mod.holm_adjust(p_values)
        for index, arm in enumerate(names):
            comparisons[arm]["p_value_holm"] = holm["adjusted"][index]
            comparisons[arm]["significant_at_0.05"] = bool(holm["rejected_at_0.05"][index])
    return {
        "schema": SCHEMA,
        "value_key": value_key,
        "control": control,
        "n_tasks": len({str(row["task_id"]) for row in table}),
        "comparisons": comparisons,
    }


def primary_contrasts(
    table: Sequence[Mapping[str, Any]],
    *,
    value_key: str,
    resamples: int = contract.BOOTSTRAP_RESAMPLES,
    seed: int = contract.CMTE1_SPLIT_SEED,
    reference: str = contract.ARM_CMTE,
) -> Dict[str, Any]:
    """CMTE - JT and CMTE - MAML, the two pre-registered direct comparisons.

    The family has exactly two members per endpoint, which is what makes the
    Holm correction over this family the pre-registered one for the acceptance
    decision.  A positive difference means CMTE found a better value than the
    single expert it is compared against.
    """
    comparisons: Dict[str, Any] = {}
    names: List[str] = []
    p_values: List[float] = []
    for arm in PRIMARY_CONTRASTS:
        differences = _contrast_rows(table, value_key=value_key, left=reference, right=arm)
        if not differences:
            comparisons[arm] = {"n_tasks": 0, "missing": True}
            continue
        comparisons[arm] = _describe_contrast(
            differences, resamples=resamples, seed=seed
        )
        comparisons[arm]["contrast"] = "%s - %s" % (reference, arm)
        names.append(arm)
        p_values.append(comparisons[arm]["p_value_raw"])
    if p_values:
        holm = stats_mod.holm_adjust(p_values)
        for index, arm in enumerate(names):
            comparisons[arm]["p_value_holm"] = holm["adjusted"][index]
            comparisons[arm]["significant_at_0.05"] = bool(holm["rejected_at_0.05"][index])
    return {
        "schema": SCHEMA,
        "value_key": value_key,
        "reference": reference,
        "family": ["%s - %s" % (reference, arm) for arm in PRIMARY_CONTRASTS],
        "comparisons": comparisons,
    }


def best_index(path: str) -> Dict[str, Any]:
    """Where in the budget the recorded best design was actually bought."""
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    history = payload.get("history") or []
    if not history:
        return {"index": None, "design_key": None}
    best = max(
        range(len(history)),
        key=lambda i: history[i].get("cl") if history[i].get("cl") is not None else float("-inf"),
    )
    return {"index": int(best), "design_key": history[best].get("design_key")}


def provenance(
    rows: Sequence[Mapping[str, Any]],
    *,
    init_points: int = contract.INIT_POINTS,
    control: str = DEFAULT_CONTROL,
) -> Dict[str, Any]:
    """Split every best design into the shared initialisation or the BO segment.

    This is the honest complement of the endpoint: if most best designs are
    bought inside the 16 shared points, the arm difference is an initialisation
    effect rather than a search effect, and the receipt has to say so.
    """
    by_arm: Dict[str, Counter] = defaultdict(Counter)
    histogram: Counter = Counter()
    best_keys: Dict[str, Dict[str, Any]] = defaultdict(dict)
    for row in rows:
        found = best_index(str(row["path"]))
        index = found["index"]
        if index is None:
            continue
        by_arm[str(row["arm"])]["initial" if index < int(init_points) else "search"] += 1
        histogram[index] += 1
        best_keys[str(row["task_id"])][str(row["arm"])] = found["design_key"]
    agreement: Dict[str, Any] = {}
    for arm in sorted(by_arm):
        if arm == control:
            continue
        same = 0
        total = 0
        for _task_id, mapping in best_keys.items():
            if arm not in mapping or control not in mapping:
                continue
            total += 1
            if mapping[arm] == mapping[control]:
                same += 1
        agreement[arm] = {"same_as_control": same, "n_paired_tasks": total}
    shared = sum(counter.get("initial", 0) for counter in by_arm.values())
    total = sum(sum(counter.values()) for counter in by_arm.values())
    return {
        "init_points": int(init_points),
        "per_arm": {arm: dict(counter) for arm, counter in sorted(by_arm.items())},
        "best_in_initial": int(shared),
        "best_in_search": int(total - shared),
        "n_trajectories": int(total),
        "initial_fraction": (float(shared) / float(total)) if total else None,
        "index_histogram": {str(key): value for key, value in sorted(histogram.items())},
        "best_design_agreement_with_control": agreement,
    }


def weight_diagnostics(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Distribution of the deployed CMTE weight across tasks and repeats."""
    weights: List[float] = []
    accepted: Counter = Counter()
    reasons: Counter = Counter()
    fallback: Counter = Counter()
    for row in rows:
        if str(row["arm"]) != contract.ARM_CMTE:
            continue
        if row.get("weight") is not None:
            weights.append(float(row["weight"]))
        accepted[str(row.get("accepted"))] += 1
        reasons[str(row.get("rejection_reason"))] += 1
        fallback[str(row.get("fallback_to"))] += 1
    if not weights:
        return {"n": 0}
    values = np.asarray(weights, dtype=float)
    return {
        "n": int(values.size),
        "mean": float(np.mean(values)),
        "median": float(np.median(values)),
        "min": float(np.min(values)),
        "max": float(np.max(values)),
        "n_zero_weight": int(np.sum(values <= 0.0)),
        "n_unit_weight": int(np.sum(values >= 1.0)),
        "accepted_counts": dict(accepted),
        "rejection_reasons": dict(reasons),
        "fallback_to": dict(fallback),
    }


def per_arm_means(table: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Task-mean best CL and anytime area for every arm."""
    grouped: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)
    for row in table:
        grouped[str(row["arm"])].append(row)
    out: Dict[str, Any] = {}
    for arm, bucket in sorted(grouped.items()):
        best = [float(row["best_cl_mean"]) for row in bucket if row.get("best_cl_mean") is not None]
        area = [
            float(row["anytime_area_mean"])
            for row in bucket
            if row.get("anytime_area_mean") is not None
        ]
        out[arm] = {
            "n_tasks": len(bucket),
            "best_cl_mean": float(np.mean(best)) if best else None,
            "anytime_area_mean": float(np.mean(area)) if area else None,
        }
    return out


def analyse_route_a(
    root_dir: str,
    *,
    stage: str,
    split_name: str,
    control: str = DEFAULT_CONTROL,
    arms: Sequence[str] = contract.ROUTE_A_ARMS,
    resamples: int = contract.BOOTSTRAP_RESAMPLES,
    seed: int = contract.CMTE1_SPLIT_SEED,
) -> Dict[str, Any]:
    """Full route-A analysis payload for one stage directory."""
    rows = add_anytime_area(load_trajectories(root_dir, split_name=split_name, arms=arms, stage=stage))
    table = task_level_table(rows)
    if not table:
        raise AnalysisError("task-level table of %s is empty" % (root_dir,))
    payload = {
        "schema": SCHEMA,
        "analysis_version": ANALYSIS_VERSION,
        "stage": str(stage),
        "split": split_name,
        "root_dir": root_dir,
        "n_trajectories": len(rows),
        "n_tasks": len({str(row["task_id"]) for row in rows}),
        "budget": sorted({int(row["budget"]) for row in rows})[0],
        "checkpoints": list(contract.ROUTE_A_CHECKPOINTS),
        "arms": sorted({str(row["arm"]) for row in rows}),
        "control": control,
        "per_arm": per_arm_means(table),
        "paired_vs_control": {
            "best_cl": paired_endpoint(table, value_key="best_cl", control=control, resamples=resamples, seed=seed),
            "anytime_area": paired_endpoint(
                table, value_key="anytime_area", control=control, resamples=resamples, seed=seed
            ),
        },
        "primary_contrasts": {
            "best_cl": primary_contrasts(table, value_key="best_cl", resamples=resamples, seed=seed),
            "anytime_area": primary_contrasts(
                table, value_key="anytime_area", resamples=resamples, seed=seed
            ),
        },
        "provenance": provenance(rows, control=control),
        "weight_diagnostics": weight_diagnostics(rows),
        "task_table": table,
    }
    return payload


def write_analysis(payload: Mapping[str, Any], path: str) -> str:
    import hashlib

    text = json.dumps(dict(payload), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()