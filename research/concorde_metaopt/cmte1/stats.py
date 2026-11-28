"""Paired statistics for CMTE1: task as the unit, Holm correction, bootstrap.

Contract (issue #17, section 10):

* the task is the primary unit of replication - seeds are never independent
  tasks, so repeats are first averaged inside a task;
* the primary endpoint is the task-level paired difference of the best
  feasible CL at a fixed budget;
* multiple comparisons use Holm, and intervals come from a task-level bootstrap.

Nothing here invents a global regret: every number is a difference of recorded
per-task outcomes.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

SCHEMA = "cmte1.stats.v1"
BOOTSTRAP_RESAMPLES = 4000


class StatsError(RuntimeError):
    """Raised when a paired test is handed mismatched or empty task sets."""


def average_within_task(rows: Sequence[Mapping[str, Any]], value_key: str) -> Dict[str, float]:
    """Collapse repeats to one value per task (seeds are not independent tasks)."""
    buckets: Dict[str, List[float]] = {}
    for row in rows:
        value = row.get(value_key)
        if value is None:
            continue
        if not np.isfinite(float(value)):
            continue
        buckets.setdefault(str(row["task_id"]), []).append(float(value))
    if not buckets:
        raise StatsError("no finite values for key %r" % (value_key,))
    return {task: float(np.mean(values)) for task, values in buckets.items()}


def paired_differences(
    treatment: Mapping[str, float], control: Mapping[str, float]
) -> Dict[str, float]:
    """Per-task difference treatment - control; the task order is preserved."""
    shared = sorted(set(treatment) & set(control))
    if not shared:
        raise StatsError("no tasks are shared between the two arms")
    return {task: float(treatment[task]) - float(control[task]) for task in shared}


def paired_summary(differences: Mapping[str, float]) -> Dict[str, Any]:
    """Mean paired difference, standard error and a sign count."""
    values = np.asarray([float(value) for value in differences.values()], dtype=float)
    if values.size == 0:
        raise StatsError("paired summary needs at least one task")
    count = int(values.size)
    mean = float(np.mean(values))
    if count > 1:
        stderr = float(np.std(values, ddof=1) / np.sqrt(count))
    else:
        stderr = float("nan")
    return {
        "n_tasks": count,
        "mean_difference": mean,
        "median_difference": float(np.median(values)),
        "standard_error": stderr,
        "n_positive": int(np.sum(values > 0.0)),
        "n_negative": int(np.sum(values < 0.0)),
        "min_difference": float(np.min(values)),
        "max_difference": float(np.max(values)),
    }


def bootstrap_interval(
    differences: Mapping[str, float],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    level: float = 0.95,
    seed: int = 20261129,
) -> Dict[str, Any]:
    """Task-level bootstrap CI: resample tasks, never individual repeats."""
    values = np.asarray(list(differences.values()), dtype=float)
    if values.size == 0:
        raise StatsError("bootstrap needs at least one task")
    if values.size == 1:
        return {
            "n_tasks": 1,
            "mean_difference": float(values[0]),
            "lower": float(values[0]),
            "upper": float(values[0]),
            "level": float(level),
            "resamples": 0,
        }
    rng = np.random.default_rng(int(seed))
    draws = np.empty(int(resamples), dtype=float)
    for index in range(int(resamples)):
        sample = rng.integers(0, values.size, size=values.size)
        draws[index] = float(np.mean(values[sample]))
    alpha = (1.0 - float(level)) / 2.0
    return {
        "n_tasks": int(values.size),
        "mean_difference": float(np.mean(values)),
        "lower": float(np.quantile(draws, alpha)),
        "upper": float(np.quantile(draws, 1.0 - alpha)),
        "level": float(level),
        "resamples": int(resamples),
    }


def holm_adjust(p_values: Sequence[float]) -> Dict[str, Any]:
    """Holm step-down correction; the order of the input is preserved."""
    raw = [float(value) for value in p_values]
    if not raw:
        raise StatsError("Holm needs at least one p-value")
    for value in raw:
        if not np.isfinite(value) or value < 0.0 or value > 1.0:
            raise StatsError("p-values must lie in [0, 1], got %r" % (value,))
    count = len(raw)
    order = sorted(range(count), key=lambda index: raw[index])
    adjusted = [0.0] * count
    running = 0.0
    for rank, index in enumerate(order):
        candidate = (count - rank) * raw[index]
        running = max(running, candidate)
        adjusted[index] = min(1.0, running)
    return {"raw": raw, "adjusted": adjusted, "rejected_at_0.05": [value <= 0.05 for value in adjusted]}


def paired_permutation_p_value(
    differences: Mapping[str, float],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = 20261129,
) -> float:
    """Two-sided sign-flip permutation test on the paired differences."""
    values = np.asarray(list(differences.values()), dtype=float)
    if values.size == 0:
        raise StatsError("permutation test needs at least one task")
    observed = abs(float(np.mean(values)))
    if observed == 0.0:
        return 1.0
    rng = np.random.default_rng(int(seed))
    extreme = 0
    for _ in range(int(resamples)):
        signs = rng.integers(0, 2, size=values.size) * 2 - 1
        if abs(float(np.mean(values * signs))) >= observed - 1e-15:
            extreme += 1
    return float((extreme + 1) / (int(resamples) + 1))


def compare_arms(
    rows: Sequence[Mapping[str, Any]],
    *,
    value_key: str = "best_cl",
    higher_is_better: bool = True,
    control: str = "SOBOL",
    arm_key: str = "arm",
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = 20261129,
) -> Dict[str, Any]:
    """Task-level paired comparison of every arm against one control arm."""
    by_arm: Dict[str, List[Mapping[str, Any]]] = {}
    for row in rows:
        by_arm.setdefault(str(row[arm_key]), []).append(row)
    if control not in by_arm:
        raise StatsError("control arm %r is missing from the rows" % (control,))
    control_values = average_within_task(by_arm[control], value_key)
    comparisons: Dict[str, Any] = {}
    names: List[str] = []
    p_values: List[float] = []
    for arm in sorted(by_arm):
        if arm == control:
            continue
        arm_values = average_within_task(by_arm[arm], value_key)
        differences = paired_differences(arm_values, control_values)
        if not higher_is_better:
            differences = {task: -value for task, value in differences.items()}
        summary = paired_summary(differences)
        summary["bootstrap"] = bootstrap_interval(differences, resamples=resamples, seed=seed)
        p_value = paired_permutation_p_value(differences, resamples=resamples, seed=seed)
        summary["p_value_raw"] = p_value
        comparisons[arm] = summary
        names.append(arm)
        p_values.append(p_value)
    holm = holm_adjust(p_values)
    for index, arm in enumerate(names):
        comparisons[arm]["p_value_holm"] = holm["adjusted"][index]
        comparisons[arm]["significant_at_0.05"] = bool(holm["rejected_at_0.05"][index])
    return {
        "schema": SCHEMA,
        "value_key": value_key,
        "higher_is_better": bool(higher_is_better),
        "control": control,
        "n_tasks_control": len(control_values),
        "comparisons": comparisons,
    }


def anytime_area(
    anytime: Mapping[str, Optional[float]],
    budget: int,
    *,
    checkpoints: Sequence[int] = (5, 8, 16, 32, 64),
) -> Optional[float]:
    """Area under the best-so-far CL curve (a discrete anytime score)."""
    points = [int(point) for point in checkpoints if 0 < int(point) <= int(budget)]
    if not points:
        return None
    values: List[float] = []
    for point in points:
        value = anytime.get(str(point))
        if value is None:
            return None
        values.append(float(value))
    if len(points) == 1:
        return float(values[0])
    # Step-function integral of the best-so-far curve, normalised by the horizon:
    # the value found at checkpoint i holds until checkpoint i+1, so a jump at a
    # checkpoint is credited only from that checkpoint onwards.
    total = 0.0
    for index in range(len(points) - 1):
        width = float(points[index + 1] - points[index])
        total += width * float(values[index])
    return float(total / float(points[-1] - points[0]))


def paired_metrics_table(
    rows: Sequence[Mapping[str, Any]],
    *,
    control: str = "SOBOL",
    arm_key: str = "arm",
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = 20261129,
) -> Dict[str, Any]:
    """Best-CL table plus the anytime area table, both paired on tasks."""
    best = compare_arms(
        rows, value_key="best_cl", control=control, arm_key=arm_key, resamples=resamples, seed=seed
    )
    area_rows: List[Dict[str, Any]] = []
    for row in rows:
        anytime = row.get("anytime_best_cl") or row.get("anytime") or {}
        area = anytime_area(anytime, int(row.get("budget") or 64))
        if area is None:
            continue
        area_rows.append({"task_id": row["task_id"], arm_key: row[arm_key], "anytime_area": area})
    area = compare_arms(
        area_rows, value_key="anytime_area", control=control, arm_key=arm_key, resamples=resamples, seed=seed
    )
    return {"schema": SCHEMA, "best_cl": best, "anytime_area": area}
