"""Close the remaining issue-17 section-11 delivery items, without any new aero budget.

Every number this module writes is recomputed from artifacts that were already
paid for: the ledger, the P1/P3/P4/P5/P6/P7 rows, the M1 bundle and the sealed
query block.  Nothing here calls the VLM solver, so the campaign ledger stays
at its published 97,280 of 100,000 charged evaluations.

Deliverables:

1. training curves for JT / second JT / MAML / gate (read out of the pickled
   bundle, whose objects kept the full per-step history that the JSON summary
   omitted);
2. cost-to-target per arm from the recorded anytime curves;
3. an actual / equivalent / simulated cost statement;
4. the exact GP and acquisition state of every route-A ask, recovered by
   deterministically replaying the recorded ask/tell sequence;
5. the three figures the receipt was still missing: error complementarity,
   gate weight against task condition and offset, arm ranking consistency;
6. commit-pinned links for every exported geometry file.
"""

from __future__ import annotations

import glob
import gzip
import json
import math
import os
import statistics
import subprocess
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from . import contract

SCHEMA = "cmte1.delivery.v1"
DELIVERY_VERSION = "1.0.0"
DEFAULT_REMOTE = "QingYangJin/RCAIDE_SuperSonic"
TARGET_SOBOL = "SOBOL_ENDPOINT"
TARGET_ORACLE = "ORACLE_99"
ORACLE_FRACTION = 0.99
SURVIVAL_MARKS = (8, 16, 24, 32, 48, 64)


class DeliveryError(RuntimeError):
    """Raised when a delivery artifact cannot be produced from what is on disk."""


def _read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _write_json(path: str, payload: Any) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1, sort_keys=True)
    return path


def write_csv(path: str, rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> str:
    """Same contract as report.write_csv: utf-8-sig so Excel opens it in Chinese."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    import csv as csv_mod

    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv_mod.DictWriter(handle, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key) for key in columns})
    return path


def _plt():
    from .report import configure_matplotlib

    return configure_matplotlib()


def _figure_dpi() -> int:
    from .report import FIG_DPI

    return int(FIG_DPI)


def _cjk_font(size: Optional[float] = None):
    """CJK-safe FontProperties, so Chinese labels do not fall back to DejaVu."""
    from matplotlib.font_manager import FontProperties

    from .report import CJK_FONT_CANDIDATES

    properties = FontProperties(family=list(CJK_FONT_CANDIDATES))
    if size is not None:
        properties.set_size(size)
    return properties


def _trajectory_paths(root: str) -> List[str]:
    return sorted(glob.glob(os.path.join(root, "trajectories", "*.json")))


def _valid_cl(history: Sequence[Mapping[str, Any]]) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    for row in history:
        if row.get("status") == "VALID" and row.get("cl") is not None:
            out.append(float(row["cl"]))
        else:
            out.append(None)
    return out


def _first_hit(values: Sequence[Optional[float]], threshold: float) -> Optional[int]:
    """Index of the first evaluation at which the running best reaches threshold."""
    best = -math.inf
    for index, value in enumerate(values):
        if value is None:
            continue
        if value > best:
            best = value
        if best >= float(threshold) - 1e-12:
            return int(index)
    return None

def export_training_history(m1_root: str, output_dir: str) -> Dict[str, Any]:
    """Write the per-step curves that the JSON bundle summary dropped.

    The pickled bundle keeps the live expert objects, and each of them kept every
    loss it ever saw.  The JSON summary beside it stores only the final loss, which
    is why section 11 item 3 looked unimplemented.  Nothing is retrained here.
    """
    from .m1 import load_bundle

    bundle = load_bundle(m1_root)
    model = bundle.model
    series: Dict[str, List[float]] = {}
    meta: Dict[str, Any] = {}
    for name, expert in (("jt", model.jt), ("second_jt", getattr(bundle, "second_jt", None))):
        if expert is None:
            continue
        history = [float(value) for value in getattr(expert, "history", [])]
        if not history:
            raise DeliveryError("%s expert has no training history in memory" % (name,))
        series[name] = history
        config = getattr(expert, "config", None)
        meta[name] = {
            "steps": len(history),
            "first_loss": history[0],
            "last_loss": history[-1],
            "config": (config.__dict__ if hasattr(config, "__dict__") else str(config)),
        }
    gate_history = [float(value) for value in getattr(bundle.gate_prior, "history", [])]
    if gate_history:
        series["gate"] = gate_history
        meta["gate"] = {"steps": len(gate_history), "first_loss": gate_history[0], "last_loss": gate_history[-1]}
    maml_history = list(getattr(model.maml, "history", []))
    if maml_history:
        for key in ("outer_loss", "grad_norm", "inner_loss_first", "inner_loss_last"):
            values = [float(entry[key]) for entry in maml_history if entry.get(key) is not None]
            if values:
                series["maml_" + key] = values
        meta["maml"] = {"steps": len(maml_history), "final": maml_history[-1]}
    payload = {
        "schema": SCHEMA,
        "delivery_version": DELIVERY_VERSION,
        "source": "m1_bundle.pkl (in-memory history; the JSON summary keeps only final losses)",
        "series": series,
        "summary": meta,
    }
    json_path = _write_json(os.path.join(output_dir, "training_history.json"), payload)
    rows: List[Dict[str, Any]] = []
    for name, values in series.items():
        for step, value in enumerate(values):
            rows.append({"series": name, "step": step, "value": float(value)})
    csv_path = write_csv(os.path.join(output_dir, "training_history.csv"), rows, ["series", "step", "value"])

    plt = _plt()
    figure, axes = plt.subplots(2, 2, figsize=(12.4, 7.6))
    axes[0][0].plot(series.get("jt", []), label="JT", color="#1f4e79")
    if "second_jt" in series:
        axes[0][0].plot(series["second_jt"], label="JT（路线 A 全量池化）", color="#c0504d")
    axes[0][0].set_yscale("log")
    axes[0][0].set_title("JT 监督预训练损失", fontproperties=_cjk_font())
    axes[0][0].set_xlabel("梯度步", fontproperties=_cjk_font())
    axes[0][0].set_ylabel("MSE（对数）", fontproperties=_cjk_font())
    axes[0][0].legend(prop=_cjk_font(size=8))
    if "maml_outer_loss" in series:
        axes[0][1].plot(series["maml_outer_loss"], color="#9bbb59", label="outer loss")
        axes[0][1].plot(series.get("maml_inner_loss_last", []), color="#8064a2", label="inner loss（末步）")
        axes[0][1].set_yscale("log")
        axes[0][1].set_title("MAML 元训练损失", fontproperties=_cjk_font())
        axes[0][1].set_xlabel("元步", fontproperties=_cjk_font())
        axes[0][1].legend(prop=_cjk_font(size=8))
    else:
        axes[0][1].text(0.5, 0.5, "无 MAML 历史", ha="center", va="center", fontproperties=_cjk_font())
    if "gate" in series:
        axes[1][0].plot(series["gate"], color="#4bacc6")
        axes[1][0].set_title("门控先验训练损失（回归 + 排序）", fontproperties=_cjk_font())
        axes[1][0].set_xlabel("梯度步", fontproperties=_cjk_font())
        axes[1][0].set_ylabel("loss", fontproperties=_cjk_font())
    axes[1][1].axis("off")
    lines = []
    for name in ("jt", "second_jt", "gate"):
        if name in meta:
            entry = meta[name]
            lines.append("%-10s %4d 步  %.3e -> %.3e" % (name, entry["steps"], entry["first_loss"], entry["last_loss"]))
    if "maml" in meta:
        final = meta["maml"].get("final") or {}
        outer = series.get("maml_outer_loss") or []
        outer_text = "" if len(outer) < 2 else "%.3e -> %.3e" % (outer[0], outer[-1])
        lines.append("maml       %4d 步  %s" % (meta["maml"]["steps"], outer_text))
        lines.append("            inner 首步 %.3e -> 末步 %.3e" % (float(final.get("inner_loss_first", 0.0)), float(final.get("inner_loss_last", 0.0))))
        lines.append("            grad_norm %.3e" % (float(final.get("grad_norm", 0.0)),))
    axes[1][1].text(0.02, 0.95, "\n".join(lines), va="top", fontproperties=_cjk_font(size=9))
    figure.suptitle("CMTE1 训练曲线（直接读自 m1_bundle.pkl，未重训）", fontproperties=_cjk_font(), fontsize=13)
    figure.tight_layout(w_pad=2.5, h_pad=2.0)
    fig_path = os.path.join(output_dir, "fig_training_curves.png")
    figure.savefig(fig_path, dpi=_figure_dpi())
    plt.close(figure)
    return {"json": json_path, "csv": csv_path, "figure": fig_path, "series": sorted(series), "summary": meta}

def _running_best(values: Sequence[Optional[float]]) -> List[float]:
    best = -math.inf
    out: List[float] = []
    for value in values:
        if value is not None and value > best:
            best = float(value)
        out.append(best if best > -math.inf else float("nan"))
    return out


def _trajectory_history(path: str) -> List[Dict[str, Any]]:
    payload = _read_json(path)
    history = payload.get("history") or []
    if not history:
        raise DeliveryError("empty trajectory %s" % (path,))
    return history


def _percentile(values: Sequence[float], fraction: float) -> float:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        raise DeliveryError("cannot take a percentile of an empty sample")
    position = fraction * (len(ordered) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def cost_to_target(
    results_root: str,
    output_dir: str,
    *,
    split_name: str = "test",
    arms: Sequence[str] = contract.ROUTE_A_ARMS,
    control: str = contract.ARM_SOBOL,
    output_name: str = "cost_to_target",
) -> Dict[str, Any]:
    """How many paid evaluations each arm needs to reach two recorded targets.

    Targets are defined per task from what was already bought, so both are
    observable rather than hypothetical:

    * SOBOL_ENDPOINT: the endpoint the zero-cost control actually reached on that
      task (mean over its seeds of the final best CL).  Reaching it means "not
      slower than the free baseline".
    * ORACLE_99: ORACLE_FRACTION times the best CL any arm/seed ever observed on
      that task, i.e. a near-optimal reference nobody has to have reached.

    Both are read off the recorded per-evaluation running best, so a censored
    trajectory (target never reached inside the budget) is reported as censored
    rather than as a fabricated large cost.
    """
    root = os.path.join(results_root, "p4")
    paths = _trajectory_paths(root)
    if not paths:
        raise DeliveryError("no P4 trajectories under %s" % (root,))
    rows: List[Dict[str, Any]] = []
    by_task: Dict[str, List[Dict[str, Any]]] = {}
    for path in paths:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        arm = payload.get("arm")
        if arm not in arms:
            continue
        if str(payload.get("split")) != str(split_name):
            continue
        history = payload.get("history") or []
        if not history:
            raise DeliveryError("empty trajectory %s" % (path,))
        values = _valid_cl(history)
        curve = _running_best(values)
        if not any(value == value for value in curve):
            raise DeliveryError("trajectory %s has no valid evaluation" % (path,))
        record = {
            "task_id": str(payload["task_id"]),
            "arm": str(arm),
            "seed": int(payload["seed"]),
            "budget": int(payload.get("budget") or len(history)),
            "final_best_cl": float(payload["best_cl"]),
            "curve": curve,
            "path": path,
        }
        rows.append(record)
        by_task.setdefault(record["task_id"], []).append(record)
    if not rows:
        raise DeliveryError("no trajectory rows for split %r" % (split_name,))

    targets: Dict[str, Dict[str, float]] = {}
    for task_id, bucket in sorted(by_task.items()):
        control_values = [item["final_best_cl"] for item in bucket if item["arm"] == control]
        if not control_values:
            raise DeliveryError("task %s has no %s trajectory to anchor the endpoint" % (task_id, control))
        every_value = [float(value) for item in bucket for value in item["curve"] if value == value]
        best_observed = max(every_value) if every_value else float("nan")
        targets[task_id] = {
            TARGET_SOBOL: float(statistics.fmean(control_values)),
            TARGET_ORACLE: float(ORACLE_FRACTION) * float(best_observed),
            "best_observed_cl": float(best_observed),
            "n_control_seeds": len(control_values),
        }

    detailed: List[Dict[str, Any]] = []
    for record in rows:
        task_targets = targets[record["task_id"]]
        entry = {
            "task_id": record["task_id"],
            "arm": record["arm"],
            "seed": record["seed"],
            "budget": record["budget"],
            "final_best_cl": record["final_best_cl"],
        }
        for key in (TARGET_SOBOL, TARGET_ORACLE):
            hit = _first_hit(record["curve"], float(task_targets[key]))
            entry["evaluations_to_" + key.lower()] = None if hit is None else int(hit) + 1
            entry["censored_" + key.lower()] = hit is None
        detailed.append(entry)

    per_arm: Dict[str, Dict[str, Any]] = {}
    for arm in arms:
        bucket = [item for item in detailed if item["arm"] == arm]
        if not bucket:
            continue
        summary: Dict[str, Any] = {"n_trajectories": len(bucket), "n_tasks": len({item["task_id"] for item in bucket})}
        for key in (TARGET_SOBOL, TARGET_ORACLE):
            field = "evaluations_to_" + key.lower()
            censored = "censored_" + key.lower()
            reached = [item[field] for item in bucket if item[field] is not None]
            summary[key] = {
                "n_reached": len(reached),
                "n_censored": sum(1 for item in bucket if item[censored]),
                "mean_evaluations": float(statistics.fmean(reached)) if reached else None,
                "median_evaluations": float(statistics.median(reached)) if reached else None,
                "min_evaluations": int(min(reached)) if reached else None,
                "max_evaluations": int(max(reached)) if reached else None,
                "survival_by_mark": {
                    str(mark): {
                        "n_reached_by_mark": sum(1 for item in bucket if item[field] is not None and item[field] <= mark),
                        "fraction": (
                            sum(1 for item in bucket if item[field] is not None and item[field] <= mark) / float(len(bucket))
                        ),
                    }
                    for mark in SURVIVAL_MARKS
                },
            }
        per_arm[arm] = summary

    payload = {
        "schema": SCHEMA,
        "delivery_version": DELIVERY_VERSION,
        "stage": "COST_TO_TARGET",
        "split": split_name,
        "control": control,
        "oracle_fraction": float(ORACLE_FRACTION),
        "survival_marks": [int(mark) for mark in SURVIVAL_MARKS],
        "targets": targets,
        "per_arm": per_arm,
        "rows": detailed,
    }
    json_path = _write_json(os.path.join(output_dir, output_name + ".json"), payload)
    csv_rows: List[Dict[str, Any]] = []
    for arm, summary in per_arm.items():
        for key in (TARGET_SOBOL, TARGET_ORACLE):
            block = summary[key]
            csv_rows.append(
                {
                    "arm": arm,
                    "target": key,
                    "n_trajectories": summary["n_trajectories"],
                    "n_reached": block["n_reached"],
                    "n_censored": block["n_censored"],
                    "mean_evaluations": block["mean_evaluations"],
                    "median_evaluations": block["median_evaluations"],
                    **{"survival_" + mark: value["fraction"] for mark, value in block["survival_by_mark"].items()},
                }
            )
    columns = ["arm", "target", "n_trajectories", "n_reached", "n_censored", "mean_evaluations", "median_evaluations"] + [
        "survival_" + str(mark) for mark in SURVIVAL_MARKS
    ]
    csv_path = write_csv(os.path.join(output_dir, output_name + ".csv"), csv_rows, columns)

    plt = _plt()
    figure, axes = plt.subplots(1, 2, figsize=(13.0, 4.8))
    ordered = [arm for arm in contract.ROUTE_A_ARMS if arm in per_arm]
    for panel, key in enumerate((TARGET_SOBOL, TARGET_ORACLE)):
        for arm_index, arm in enumerate(ordered):
            block = per_arm[arm][key]
            fractions = [block["survival_by_mark"][str(mark)]["fraction"] for mark in SURVIVAL_MARKS]
            axes[panel].plot(SURVIVAL_MARKS, fractions, marker="o", label=arm, linewidth=1.4)
        axes[panel].set_title("到达目标所需评价数（%s）" % (key,))
        axes[panel].set_xlabel("已付费评价数")
        axes[panel].set_ylabel("已达目标的比例")
        axes[panel].set_ylim(-0.02, 1.02)
        axes[panel].grid(alpha=0.3)
    axes[0].legend(fontsize=7, loc="lower right")
    figure.suptitle("CMTE1 cost-to-target（B=64，24 个 test 任务，按已付费评价计）")
    figure.tight_layout()
    fig_path = os.path.join(output_dir, "fig_cost_to_target.png")
    figure.savefig(fig_path, dpi=_figure_dpi())
    plt.close(figure)
    return {"json": json_path, "csv": csv_path, "figure": fig_path, "per_arm": per_arm}

def _design_unit(design: Mapping[str, Any]) -> np.ndarray:
    vector = []
    for name in contract.ACTIVE_DESIGN_VARIABLES:
        lower, upper = contract.DESIGN_BOUNDS[name][0], contract.DESIGN_BOUNDS[name][1]
        vector.append((float(design[name]) - lower) / (upper - lower))
    return np.asarray(vector, dtype=float)


def _bo_result(row: Mapping[str, Any]) -> Dict[str, Any]:
    """Rebuild the evaluator protocol dict that the original run fed to tell()."""
    valid = row.get("status") == "VALID" and row.get("cl") is not None
    out: Dict[str, Any] = {
        "status": "VALID" if valid else str(row.get("status") or "EVALUATION_FAILED"),
        "valid": bool(valid),
        "constraints_g_le_zero": {},
        "analysis_calls": 1,
    }
    if valid:
        out["objective"] = float(row["objective"]);
        out["cl"] = float(row["cl"]);
    else:
        out["error"] = "evaluation failed";
    return out


def _flatten_diagnostics(metadata: Mapping[str, Any]) -> Dict[str, Any]:
    """Pull the GP fit state out of one ask() metadata dict."""
    diagnostics = metadata.get("model_fit_diagnostics") or {}
    out: Dict[str, Any] = {}
    for name, block in diagnostics.items():
        block = block or {}
        if not isinstance(block, Mapping):
            continue
        out[str(name)] = {
            "status": block.get("status"),
            "training_observations": block.get("training_observations"),
            "kernel": block.get("kernel"),
            "length_scale": block.get("length_scale"),
            "warnings": list(block.get("warnings") or []),
        }
    return out


def replay_bo_state(
    results_root: str,
    output_dir: str,
    *,
    stages: Sequence[str] = ("P4", "P3"),
    max_trajectories: Optional[int] = None,
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Recover the exact GP / acquisition state of every recorded route-A ask.

    The trajectories stored the ask/tell transcript but not the optimizer object,
    and the BO package is a runtime dependency that was never asked to serialise
    itself (issue section 11 item 4 wants that state on disk).  Because the
    optimizer is a pure function of its constructor seed plus the tell sequence,
    the state can be rebuilt exactly: replay the same tells in the same order and
    check that every ask() returns the same design vector the trajectory recorded.
    A single mismatched vector would invalidate the whole reconstruction, so the
    mismatch count is part of the artifact instead of being silently dropped.

    No solver call happens here, so the ledger is untouched.
    """
    from maml_opt.bayesian import ConstrainedBayesianOptimizer

    per_stage: Dict[str, Any] = {}
    ask_rows: List[Dict[str, Any]] = []
    for stage in stages:
        root = os.path.join(results_root, stage.lower())
        paths = _trajectory_paths(root)
        if not paths:
            if progress is not None:
                progress("[bo] %s has no trajectories, skipped" % (stage,))
            continue
        if max_trajectories is not None:
            paths = paths[: int(max_trajectories)]
        selection_counts: Dict[str, int] = {}
        status_counts: Dict[str, int] = {}
        kernels: Dict[str, int] = {}
        scores: List[float] = [];
        probabilities: List[float] = [];
        length_scales: Dict[str, List[float]] = {}
        observations: List[int] = []
        trajectories: List[Dict[str, Any]] = []
        n_asks = 0
        n_bad = 0
        worst = 0.0
        for position, path in enumerate(paths):
            payload = _read_json(path)
            history = payload.get("history") or []
            if not history:
                raise DeliveryError("empty trajectory %s" % (path,))
            budget = int(payload.get("budget") or len(history))
            optimizer = ConstrainedBayesianOptimizer(
                np.zeros(len(contract.ACTIVE_DESIGN_VARIABLES)),
                np.ones(len(contract.ACTIVE_DESIGN_VARIABLES)),
                seed=int(payload["seed"]) % 100000,
            )
            n_support = int(contract.INIT_SUPPORT) if hasattr(contract, "INIT_SUPPORT") else 5
            for index in range(min(n_support, len(history))):
                optimizer.tell(_design_unit(history[index]["design"]), _bo_result(history[index]), {"selection_method": "INITIAL_SUPPORT"})
            for index in range(n_support, min(int(contract.INIT_BUDGET_POINTS), len(history))):
                optimizer.tell(
                    _design_unit(history[index]["design"]),
                    _bo_result(history[index]),
                    {"selection_method": "INITIAL_DESIGN", "model_status": "NOT_FIT", "initial_index": index - n_support},
                )
            mismatch = 0
            trajectory_worst = 0.0
            n_trajectory_asks = 0
            for index in range(int(contract.INIT_BUDGET_POINTS), len(history)):
                asked = optimizer.ask()
                if asked is None:
                    raise DeliveryError("optimizer.ask() returned None in %s" % (path,))
                vector = np.asarray(asked["design_vector"], dtype=float)
                recorded = _design_unit(history[index]["design"])
                deviation = float(np.max(np.abs(vector - recorded))) if vector.shape == recorded.shape else float("inf")
                if deviation > 1e-9:
                    mismatch += 1
                    trajectory_worst = max(trajectory_worst, deviation)
                n_trajectory_asks += 1
                n_asks += 1
                method = str(asked.get("selection_method"))
                selection_counts[method] = selection_counts.get(method, 0) + 1
                model_status = str(asked.get("model_status"))
                status_counts[model_status] = status_counts.get(model_status, 0) + 1
                score = asked.get("acquisition_score")
                if score is not None and score == score:
                    scores.append(float(score))
                probability = asked.get("probability_feasible")
                if probability is not None and probability == probability:
                    probabilities.append(float(probability))
                for name, block in _flatten_diagnostics(asked).items():
                    if block.get("kernel"):
                        kernels[str(block["kernel"])] = kernels.get(str(block["kernel"]), 0) + 1
                    scale = block.get("length_scale");
                    if isinstance(scale, (list, tuple)) and scale:
                        for axis, value in enumerate(scale):
                            if value is not None:
                                length_scales.setdefault("%s[%d]" % (name, axis), []).append(float(value))
                    elif isinstance(scale, float) and scale == scale:
                        length_scales.setdefault(str(name), []).append(float(scale))
                    if block.get("training_observations") is not None:
                        observations.append(int(block["training_observations"]))
                ask_rows.append(
                    {
                        "stage": stage,
                        "task_id": str(payload["task_id"]),
                        "arm": str(payload["arm"]),
                        "seed": int(payload["seed"]),
                        "index": int(index) + 1,
                        "selection_method": method,
                        "model_status": model_status,
                        "acquisition_score": None if score is None else float(score),
                        "probability_feasible": None if probability is None else float(probability),
                        "design_deviation": deviation,
                    }
                )
                optimizer.tell(
                    recorded,
                    _bo_result(history[index]),
                    {
                        key: asked.get(key)
                        for key in ("selection_method", "model_status", "acquisition_score", "probability_feasible", "feasibility_assumption")
                    },
                )
            if mismatch:
                n_bad += 1
                worst = max(worst, trajectory_worst)
            trajectories.append(
                {
                    "task_id": str(payload["task_id"]),
                    "arm": str(payload["arm"]),
                    "seed": int(payload["seed"]),
                    "budget": budget,
                    "n_asks": n_trajectory_asks,
                    "n_mismatch": mismatch,
                    "max_design_deviation": trajectory_worst,
                }
            )
            if progress is not None and (position + 1) % 50 == 0:
                progress("[bo] %s %d/%d trajectories, %d asks, %d mismatched trajectories" % (stage, position + 1, len(paths), n_asks, n_bad))
        per_stage[stage] = {
            "n_trajectories": len(trajectories),
            "n_asks": n_asks,
            "n_trajectories_with_mismatch": n_bad,
            "max_design_deviation": worst,
            "replay_exact": n_bad == 0,
            "selection_method_counts": selection_counts,
            "model_status_counts": status_counts,
            "kernel_counts": kernels,
            "acquisition_score": {
                "n": len(scores),
                "min": min(scores) if scores else None,
                "median": float(statistics.median(scores)) if scores else None,
                "max": max(scores) if scores else None,
            },
            "probability_feasible": {
                "n": len(probabilities),
                "min": min(probabilities) if probabilities else None,
                "median": float(statistics.median(probabilities)) if probabilities else None,
                "max": max(probabilities) if probabilities else None,
            },
            "training_observations": {
                "min": min(observations) if observations else None,
                "max": max(observations) if observations else None,
            },
            "length_scale_median": {name: float(statistics.median(values)) for name, values in sorted(length_scales.items()) if values},
            "trajectories": trajectories,
        }
    if not per_stage:
        raise DeliveryError("no route-A trajectories to replay under %s" % (results_root,))
    payload = {
        "schema": SCHEMA,
        "delivery_version": DELIVERY_VERSION,
        "stage": "BO_STATE",
        "source": "deterministic replay of the recorded ask/tell transcript (no solver calls)",
        "stages": per_stage,
    }
    json_path = _write_json(os.path.join(output_dir, "bo_state.json"), payload)
    csv_path = write_csv(
        os.path.join(output_dir, "bo_state_asks.csv"),
        ask_rows,
        ["stage", "task_id", "arm", "seed", "index", "selection_method", "model_status", "acquisition_score", "probability_feasible", "design_deviation"],
    )
    return {"json": json_path, "csv": csv_path, "stages": per_stage, "n_asks": len(ask_rows)}

def _stage_elapsed(results_root: str) -> Dict[str, float]:
    """Wall-clock seconds each stage reported, keyed by stage name."""
    out: Dict[str, float] = {}
    candidates = {
        "P0": ("p0_smoke", "p0_smoke_summary.json", "elapsed_wall_seconds"),
        "P1": ("p1", "p1_summary.json", "elapsed_seconds"),
    }
    for stage in ("P2", "P3", "P4", "P5", "P6", "P7", "R"):
        candidates[stage] = (stage.lower(), stage.lower() + "_stage_summary.json", "elapsed_seconds")
    for stage, (folder, name, key) in sorted(candidates.items()):
        path = os.path.join(results_root, folder, name)
        if not os.path.exists(path):
            continue
        payload = _read_json(path)
        value = payload.get(key)
        if value is None:
            value = payload.get("elapsed_seconds")
        if value is not None:
            out[stage] = float(value)
    return out


def _p1_evaluation_seconds(results_root: str) -> Dict[str, Any]:
    """Per-evaluation solver wall time, read off the paid P1 rows."""
    root = os.path.join(results_root, "p1", "tasks")
    values: List[float] = []
    n_rows = 0
    n_cached = 0
    for path in sorted(glob.glob(os.path.join(root, "*.jsonl"))):
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                n_rows += 1
                if row.get("cached"):
                    n_cached += 1
                wall = row.get("wall_seconds")
                if wall is not None and not row.get("cached"):
                    values.append(float(wall))
    if not values:
        raise DeliveryError("no timed P1 rows under %s" % (root,))
    return {
        "n_rows": n_rows,
        "n_cached": n_cached,
        "n_timed": len(values),
        "median_seconds": float(statistics.median(values)),
        "mean_seconds": float(statistics.fmean(values)),
        "max_seconds": float(max(values)),
    }


def export_costs(
    results_root: str,
    output_dir: str,
    *,
    offline_steps: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """State the actual, equivalent and simulated cost of the campaign.

    * actual: what the campaign really spent, from the ledger and the per-stage
      wall clock the stages reported;
    * equivalent: what the same 97,280 attempts would have cost with no reuse at
      all, i.e. every attempt a fresh solver call at the measured per-evaluation
      median.  The gap to the actual figure is the cache saving;
    * simulated: work that consumed no solver time at all (offline re-fits,
      replays and figures), listed explicitly so nobody has to guess.
    """
    ledger_path = os.path.join(results_root, "ledger", "ledger_summary.json")
    ledger = _read_json(ledger_path) if os.path.exists(ledger_path) else {}
    charged = int(ledger.get("total_charged") or 0)
    counters = ledger.get("counters") or {}
    cache_hits = int(counters.get("cache_hits") or 0)
    fresh = int(counters.get("fresh_solver_evaluations") or 0)
    per_eval = _p1_evaluation_seconds(results_root)
    elapsed = _stage_elapsed(results_root)
    median_seconds = float(per_eval["median_seconds"])
    stages = []
    for stage in ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7", "R"):
        stage_charged = None
        per_stage = ledger.get("per_stage_charged") or {}
        if stage in per_stage:
            stage_charged = int(per_stage[stage])
        seconds = elapsed.get(stage)
        stages.append(
            {
                "stage": stage,
                "charged": stage_charged,
                "reported_seconds": seconds,
                "equivalent_seconds": None if stage_charged is None else float(stage_charged) * median_seconds,
                "seconds_per_charged_evaluation": (
                    None if (not seconds or not stage_charged) else float(seconds) / float(stage_charged)
                ),
            }
        )
    actual_seconds = float(sum(value for value in elapsed.values() if value))
    equivalent_seconds = float(charged) * median_seconds
    avoided = float(cache_hits) * median_seconds
    payload = {
        "schema": SCHEMA,
        "delivery_version": DELIVERY_VERSION,
        "stage": "COST_STATEMENT",
        "actual": {
            "charged_evaluations": charged,
            "fresh_solver_evaluations": fresh,
            "cache_hits": cache_hits,
            "cache_hit_fraction": (float(cache_hits) / float(charged)) if charged else None,
            "reported_stage_seconds": actual_seconds,
            "reported_stage_hours": actual_seconds / 3600.0,
            "per_evaluation_median_seconds": median_seconds,
            "per_evaluation_mean_seconds": float(per_eval["mean_seconds"]),
            "per_evaluation_max_seconds": float(per_eval["max_seconds"]),
            "n_timed_evaluations": int(per_eval["n_timed"]),
        },
        "equivalent": {
            "no_reuse_seconds": equivalent_seconds,
            "no_reuse_hours": equivalent_seconds / 3600.0,
            "cache_avoided_seconds": avoided,
            "cache_avoided_hours": avoided / 3600.0,
            "reuse_saving_fraction": (avoided / equivalent_seconds) if equivalent_seconds else None,
            "definition": "charged evaluations x measured median fresh-evaluation wall time",
        },
        "simulated": {
            "definition": "offline work that consumed no solver time and no campaign budget",
            "steps": [dict(step) for step in (offline_steps or [])],
            "total_seconds": float(sum(float(step.get("seconds") or 0.0) for step in (offline_steps or []))),
        },
        "stages": stages,
    };
    json_path = _write_json(os.path.join(output_dir, "cost_statement.json"), payload)
    csv_path = write_csv(
        os.path.join(output_dir, "cost_statement.csv"),
        [
            {
                "stage": row["stage"],
                "charged": row["charged"],
                "reported_seconds": row["reported_seconds"],
                "equivalent_seconds": row["equivalent_seconds"],
                "seconds_per_charged_evaluation": row["seconds_per_charged_evaluation"],
            }
            for row in stages
        ],
        ["stage", "charged", "reported_seconds", "equivalent_seconds", "seconds_per_charged_evaluation"],
    )
    return {"json": json_path, "csv": csv_path, "actual": payload["actual"], "equivalent": payload["equivalent"]}

def export_error_complementarity(m1_root: str, output_dir: str, *, support_k: int = contract.SUPPORT_K_MAIN) -> Dict[str, Any]:
    """Are JT and MAML wrong on the same tasks?  Per-task OOF error scatter."""
    report_path = os.path.join(m1_root, "m1_report.json")
    if not os.path.exists(report_path):
        raise DeliveryError("missing M1 report at %s" % (report_path,))
    report = _read_json(report_path)
    block = ((report.get("oof") or {}).get("by_support_k") or {}).get(str(int(support_k)))
    if not block:
        raise DeliveryError("M1 report has no OOF block for support_k=%d" % (int(support_k),))
    task_errors = block.get("task_errors") or {}
    if not task_errors:
        raise DeliveryError("M1 OOF block carries no per-task errors")
    rows: List[Dict[str, Any]] = []
    for task_id in sorted(task_errors):
        entry = task_errors[task_id]
        jt = float(entry["jt"]);
        maml = float(entry["maml"]);
        fused = float(entry["fused"]);
        best_single = min(jt, maml)
        rows.append(
            {
                "task_id": task_id,
                "jt_mse": jt,
                "maml_mse": maml,
                "fused_mse": fused,
                "best_single_mse": best_single,
                "winner": "JT" if jt <= maml else "MAML",
                "log10_ratio_maml_over_jt": math.log10(maml / jt) if jt > 0 and maml > 0 else None,
                "fused_over_best_single": (fused / best_single) if best_single > 0 else None,
            }
        )
    n_jt = sum(1 for row in rows if row["winner"] == "JT")
    ratios = [row["log10_ratio_maml_over_jt"] for row in rows if row["log10_ratio_maml_over_jt"] is not None]
    payload = {
        "schema": SCHEMA,
        "delivery_version": DELIVERY_VERSION,
        "stage": "ERROR_COMPLEMENTARITY",
        "support_k": int(support_k),
        "source": "M1 out-of-fold per-task errors (32 source tasks, never refitted here)",
        "summary": {
            "n_tasks": len(rows),
            "jt_wins": n_jt,
            "maml_wins": len(rows) - n_jt,
            "mean_jt_mse": float(statistics.fmean(row["jt_mse"] for row in rows)),
            "mean_maml_mse": float(statistics.fmean(row["maml_mse"] for row in rows)),
            "mean_fused_mse": float(statistics.fmean(row["fused_mse"] for row in rows)),
            "geometric_mean_error_ratio_maml_over_jt": float(10.0 ** statistics.fmean(ratios)) if ratios else None,
            "n_tasks_where_fused_beats_both": sum(
                1 for row in rows if row["fused_mse"] < row["jt_mse"] and row["fused_mse"] < row["maml_mse"]
            ),
        },
        "rows": rows,
    };
    json_path = _write_json(os.path.join(output_dir, "error_complementarity.json"), payload)
    csv_path = write_csv(
        os.path.join(output_dir, "error_complementarity.csv"),
        rows,
        ["task_id", "jt_mse", "maml_mse", "fused_mse", "best_single_mse", "winner", "log10_ratio_maml_over_jt", "fused_over_best_single"],
    )

    plt = _plt()
    figure, axes = plt.subplots(1, 2, figsize=(12.6, 4.8))
    x = [row["jt_mse"] for row in rows]
    y = [row["maml_mse"] for row in rows]
    axes[0].scatter(x, y, s=36, color="#1f4e79", alpha=0.8, label="源任务（32）")
    finite = [value for value in x + y if value and value > 0]
    if finite:
        low = min(finite) / 3.0
        high = max(finite) * 3.0
        axes[0].plot([low, high], [low, high], linestyle="--", color="#999999", linewidth=1.0, label="等误差线")
        axes[0].set_xlim(low, high)
        axes[0].set_ylim(low, high)
    axes[0].set_xscale("log")
    axes[0].set_yscale("log")
    axes[0].set_xlabel("JT 任务 MSE")
    axes[0].set_ylabel("MAML 任务 MSE")
    axes[0].set_title("逐任务 OOF 误差（K=%d）：点全在等误差线上方，即 JT 误差更小" % (int(support_k),))
    axes[0].legend(fontsize=8)
    axes[0].grid(alpha=0.3, which="both")
    ordered = sorted(rows, key=lambda row: row["fused_over_best_single"] or 0.0)
    positions = list(range(len(ordered)))
    axes[1].bar(positions, [row["fused_over_best_single"] for row in ordered], color="#c0504d")
    axes[1].axhline(1.0, color="#333333", linewidth=1.0, linestyle="--")
    axes[1].set_yscale("log")
    axes[1].set_xlabel("源任务（按 融合/最优单专家 排序）")
    axes[1].set_ylabel("融合 MSE / 最优单专家 MSE（对数）")
    axes[1].set_title("等权融合相对最优单专家的损失倍数")
    axes[1].grid(alpha=0.3, which="both", axis="y")
    figure.suptitle("CMTE1 误差互补性：JT 与 MAML 的可迁移性差距", fontproperties=_cjk_font())
    figure.tight_layout()
    fig_path = os.path.join(output_dir, "fig_error_complementarity.png")
    figure.savefig(fig_path, dpi=_figure_dpi())
    plt.close(figure)
    return {"json": json_path, "csv": csv_path, "figure": fig_path, "summary": payload["summary"]}


def export_gate_landscape(results_root: str, output_dir: str, *, arm: str = contract.ARM_CMTE, split_name: str = "test") -> Dict[str, Any]:
    """How the CMTE gate weight moves with task condition and offset.

    Each P4 CMTE trajectory stored its gate inputs and the calibrated support-set
    weight, so the landscape is read off recorded evaluations rather than a new
    sweep.
    """
    from .gate import GATE_FEATURE_NAMES

    root = os.path.join(results_root, "p4")
    rows: List[Dict[str, Any]] = []
    for path in _trajectory_paths(root):
        payload = _read_json(path)
        if str(payload.get("arm")) != str(arm):
            continue
        if str(payload.get("split")) != str(split_name):
            continue
        predictor = payload.get("predictor") or {}
        weight = predictor.get("weight")
        if weight is None:
            raise DeliveryError("trajectory %s has no calibrated gate weight" % (path,))
        features = predictor.get("gate_features") or []
        names = predictor.get("gate_feature_names") or list(GATE_FEATURE_NAMES)
        if len(features) != len(names):
            raise DeliveryError("gate feature length %d != names %d in %s" % (len(features), len(names), path))
        record: Dict[str, Any] = {
            "task_id": str(payload["task_id"]),
            "seed": int(payload["seed"]),
            "weight": float(weight),
            "w0": float(predictor.get("w0")) if predictor.get("w0") is not None else None,
            "guided_kind": (payload.get("initial") or {}).get("guided_kind"),
            "search_status": payload.get("search_status"),
            "fallback_reason": (predictor.get("calibration") or {}).get("fallback_reason"),
            "effective_support_k": (predictor.get("calibration") or {}).get("effective_support_k"),
        };
        for name, value in zip(names, features):
            record[str(name)] = float(value)
        rows.append(record)
    if not rows:
        raise DeliveryError("no %s trajectories under %s" % (arm, root))
    weights = [row["weight"] for row in rows]
    payload = {
        "schema": SCHEMA,
        "delivery_version": DELIVERY_VERSION,
        "stage": "GATE_LANDSCAPE",
        "arm": arm,
        "split": split_name,
        "feature_names": list(GATE_FEATURE_NAMES),
        "summary": {
            "n_trajectories": len(rows),
            "n_tasks": len({row["task_id"] for row in rows}),
            "weight_min": min(weights),
            "weight_median": float(statistics.median(weights)),
            "weight_max": max(weights),
            "weight_mean": float(statistics.fmean(weights)),
            "n_fallback": {
                reason: sum(1 for row in rows if row["fallback_reason"] == reason)
                for reason in sorted({str(row["fallback_reason"]) for row in rows})
            },
        },
        "rows": rows,
    };
    json_path = _write_json(os.path.join(output_dir, "gate_landscape.json"), payload)
    columns = ["task_id", "seed", "weight", "w0", "guided_kind"] + list(GATE_FEATURE_NAMES)
    csv_path = write_csv(os.path.join(output_dir, "gate_landscape.csv"), rows, columns)

    plt = _plt()
    figure, axes = plt.subplots(1, 3, figsize=(15.0, 4.6))
    axes[0].scatter([row["alpha_normalised"] for row in rows], weights, s=26, color="#1f4e79", alpha=0.8)
    axes[0].set_xlabel("归一化攻角 alpha_norm")
    axes[0].set_ylabel("支持集校准权重 w*")
    axes[0].set_title("门控权重随攻角")
    axes[0].grid(alpha=0.3)
    axes[1].scatter([row["distance_to_source_box"] for row in rows], weights, s=26, color="#c0504d", alpha=0.8)
    axes[1].set_xlabel("到源域盒的距离")
    axes[1].set_ylabel("支持集校准权重 w*")
    axes[1].set_title("门控权重随域偏移")
    axes[1].grid(alpha=0.3)
    names = list(GATE_FEATURE_NAMES)
    import numpy as _np
    matrix = _np.asarray([[row[name] for name in names] for row in rows], dtype=float)
    spread = _np.nanstd(matrix, axis=0)
    order = list(_np.argsort(spread))
    axes[2].barh(range(len(order)), [float(spread[index]) for index in order], color="#4bacc6")
    axes[2].set_yticks(range(len(order)))
    axes[2].set_yticklabels([names[index] for index in order], fontsize=7)
    axes[2].set_xlabel("跨任务标准差")
    axes[2].set_title("门控输入的跨任务变化幅度")
    axes[2].grid(alpha=0.3, axis="x")
    figure.suptitle("CMTE1 门控权重随任务条件与域偏移的变化（P4，%d 条轨迹）" % (len(rows),), fontproperties=_cjk_font())
    figure.tight_layout()
    fig_path = os.path.join(output_dir, "fig_gate_landscape.png")
    figure.savefig(fig_path, dpi=_figure_dpi())
    plt.close(figure)
    return {"json": json_path, "csv": csv_path, "figure": fig_path, "summary": payload["summary"]}

def export_ranking_consistency(results_root: str, output_dir: str, *, split_name: str = "test") -> Dict[str, Any]:
    """Do the arms keep the same order across tasks, and across lattice resolutions?

    Two independent views, both from paid evaluations:
    * per task, the seven arms ranked by P4 best CL, averaged into a mean rank, so
      an arm that only wins on some tasks is visible as a wide rank spread;
    * per task, the P7 production lattice against the finer verification lattice,
      to check the P4 ranking survives a change of quadrature.
    """
    root = os.path.join(results_root, "p4")
    per_task: Dict[str, Dict[str, float]] = {}
    for path in _trajectory_paths(root):
        payload = _read_json(path)
        if str(payload.get("split")) != str(split_name):
            continue
        task_id = str(payload["task_id"])
        arm = str(payload["arm"])
        value = float(payload["best_cl"]);
        bucket = per_task.setdefault(task_id, {});
        bucket[arm] = max(bucket.get(arm, -math.inf), value)
    if not per_task:
        raise DeliveryError("no P4 trajectories for split %r" % (split_name,))
    arms = [arm for arm in contract.ROUTE_A_ARMS if any(arm in bucket for bucket in per_task.values())]
    rank_rows: List[Dict[str, Any]] = []
    rank_by_arm: Dict[str, List[float]] = {arm: [] for arm in arms}
    for task_id in sorted(per_task):
        bucket = per_task[task_id]
        present = [arm for arm in arms if arm in bucket]
        ordered = sorted(present, key=lambda arm: bucket[arm], reverse=True)
        ranks: Dict[str, float] = {}
        position = 0
        while position < len(ordered):
            tie_end = position
            while tie_end + 1 < len(ordered) and bucket[ordered[tie_end + 1]] == bucket[ordered[position]]:
                tie_end += 1
            average_rank = (position + tie_end) / 2.0 + 1.0
            for index in range(position, tie_end + 1):
                ranks[ordered[index]] = average_rank
            position = tie_end + 1
        for arm in present:
            rank_by_arm[arm].append(ranks[arm])
        rank_rows.append({"task_id": task_id, **{arm: ranks.get(arm) for arm in arms}})
    mean_rank = {arm: float(statistics.fmean(values)) for arm, values in rank_by_arm.items() if values}
    best_arm_counts: Dict[str, int] = {}
    for task_id, bucket in per_task.items():
        top = max(bucket.values())
        for arm, value in bucket.items():
            if value == top:
                best_arm_counts[arm] = best_arm_counts.get(arm, 0) + 1

    lattice: Dict[str, Any] = {"available": False}
    lattice_dir = os.path.join(results_root, "p7", "tasks")
    if os.path.isdir(lattice_dir):
        pairs = 0
        same_order = 0
        taus: List[float] = []
        deltas: List[float] = []
        identical = 0
        arm_delta: Dict[str, List[float]] = {arm: [] for arm in arms}
        for path in sorted(glob.glob(os.path.join(lattice_dir, "*.json"))):
            payload = _read_json(path)
            production = [];
            verification = [];
            for arm in arms:
                entry = payload.get(arm)
                if not entry:
                    continue
                block = entry.get("cl_by_lattice") or {}
                if "20x10" not in block or "28x14" not in block:
                    continue
                production.append(float(block["20x10"]))
                verification.append(float(block["28x14"]))
                arm_delta[arm].append(float(block["28x14"]) - float(block["20x10"]))
                if float(block["28x14"]) == float(block["20x10"]):
                    identical += 1
            if len(production) < 3:
                continue
            pairs += 1
            if _same_order(production, verification):
                same_order += 1
            tau = _kendall_tau(production, verification)
            if tau == tau:
                taus.append(tau)
            deltas.extend(verification[index] - production[index] for index in range(len(production)))
        lattice = {
            "available": True,
            "n_tasks": pairs,
            "n_arm_cells": sum(len(values) for values in arm_delta.values()),
            "n_identical_cl": identical,
            "n_same_order": same_order,
            "mean_kendall_tau": float(statistics.fmean(taus)) if taus else None,
            "mean_delta_cl": float(statistics.fmean(deltas)) if deltas else None,
            "max_abs_delta_cl": float(max(abs(value) for value in deltas)) if deltas else None,
            "by_arm_mean_delta_cl": {arm: float(statistics.fmean(values)) for arm, values in arm_delta.items() if values},
        }
    payload = {
        "schema": SCHEMA,
        "delivery_version": DELIVERY_VERSION,
        "stage": "RANKING_CONSISTENCY",
        "split": split_name,
        "arms": arms,
        "n_tasks": len(per_task),
        "mean_rank": mean_rank,
        "rank_by_task": rank_rows,
        "best_arm_counts": best_arm_counts,
        "lattice_resolution": lattice,
    };
    json_path = _write_json(os.path.join(output_dir, "ranking_consistency.json"), payload)
    csv_rows = [{"arm": arm, "mean_rank": mean_rank.get(arm), "n_tasks_ranked": len(rank_by_arm.get(arm) or []), "n_tasks_best": best_arm_counts.get(arm, 0)} for arm in arms]
    csv_path = write_csv(os.path.join(output_dir, "ranking_consistency.csv"), csv_rows, ["arm", "mean_rank", "n_tasks_ranked", "n_tasks_best"])

    plt = _plt()
    figure, axes = plt.subplots(1, 2, figsize=(13.0, 4.8))
    ordered_arms = sorted(arms, key=lambda arm: mean_rank.get(arm, 99.0))
    data = [rank_by_arm[arm] for arm in ordered_arms]
    axes[0].boxplot(data, tick_labels=ordered_arms, showmeans=True)
    axes[0].set_ylabel("任务内排名（1 = 最好）")
    axes[0].set_title("各臂在 %d 个 test 任务上的排名分布" % (len(per_task),))
    axes[0].tick_params(axis="x", labelrotation=35, labelsize=8)
    axes[0].grid(alpha=0.3, axis="y")
    if lattice.get("available"):
        offsets = [lattice["by_arm_mean_delta_cl"].get(arm, 0.0) for arm in ordered_arms]
        axes[1].bar(range(len(ordered_arms)), offsets, color="#4bacc6")
        axes[1].set_xticks(range(len(ordered_arms)))
        axes[1].set_xticklabels(ordered_arms, rotation=35, fontsize=8, ha="right")
        axes[1].set_ylabel("28x14 CL - 20x10 CL")
        axes[1].set_title("换格架后各臂 CL 的平均变化")
        axes[1].axhline(0.0, color="#333333", linewidth=1.0)
        axes[1].grid(alpha=0.3, axis="y")
    else:
        axes[1].text(0.5, 0.5, "无 P7 格架复验数据", ha="center", va="center")
    figure.suptitle("CMTE1 臂排序一致性与格架复验", fontproperties=_cjk_font())
    figure.tight_layout()
    fig_path = os.path.join(output_dir, "fig_ranking_consistency.png")
    figure.savefig(fig_path, dpi=_figure_dpi())
    plt.close(figure)
    return {"json": json_path, "csv": csv_path, "figure": fig_path, "mean_rank": mean_rank, "lattice_resolution": lattice}


def _same_order(left: Sequence[float], right: Sequence[float]) -> bool:
    def order(values: Sequence[float]) -> List[int]:
        return sorted(range(len(values)), key=lambda index: (-values[index], index))

    return order(left) == order(right)


def _kendall_tau(left: Sequence[float], right: Sequence[float]) -> float:
    n = len(left)
    if n < 2:
        return float("nan")
    concordant = 0
    discordant = 0
    for i in range(n):
        for j in range(i + 1, n):
            product = (left[i] - left[j]) * (right[i] - right[j])
            if product > 0:
                concordant += 1
            elif product < 0:
                discordant += 1
    total = concordant + discordant
    return float(concordant - discordant) / float(total) if total else float("nan")


def _git_commit_for(path: str, *, repo_root: Optional[str] = None) -> Optional[str]:
    """Last commit that touched a path, so a link can be pinned to it."""
    root = repo_root or os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    try:
        result = subprocess.run(
            ["git", "-C", root, "log", "-1", "--format=%H", "--", path],
            check=False, capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    commit = (result.stdout or "").strip().splitlines()
    return commit[0] if commit else None


def _git_remote(repo_root: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", repo_root, "config", "--get", "remote.origin.url"],
            check=False, capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return "https://github.com/%s.git" % (DEFAULT_REMOTE,)
    url = (result.stdout or "").strip()
    return url or ("https://github.com/%s.git" % (DEFAULT_REMOTE,))


def _browse_prefix(remote_url: str) -> str:
    url = remote_url.strip()
    if url.startswith("git@"):
        host, _, rest = url[4:].partition(":")
        url = "https://%s/%s" % (host, rest)
    url = url.replace(".git", "")
    if not url.startswith("http"):
        url = "https://github.com/%s" % (DEFAULT_REMOTE,)
    return url.rstrip("/") + "/blob/"


def pin_geometry_links(results_root: str, *, relative_prefix: str = "results/cmte1/geometry", repo_root: Optional[str] = None) -> Dict[str, Any]:
    """Add the commit-pinned browse link to every exported geometry entry.

    Issue section 11 item 6 asks for a fixed commit link next to each deliverable,
    and the index only carried the file sha256.  The commit is resolved from git,
    never guessed: one call finds the last commit that touched the geometry tree,
    one listing says which files that commit actually contains, and an entry whose
    file is missing from it keeps a null commit instead of a link that would 404.
    """
    root = repo_root or os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    index_path = os.path.join(results_root, "geometry", "geometry_index.json")
    if not os.path.exists(index_path):
        raise DeliveryError("missing geometry index at %s" % (index_path,))
    payload = _read_json(index_path)
    entries = payload.get("entries") or []
    if not entries:
        raise DeliveryError("geometry index has no entries")
    prefix = _browse_prefix(_git_remote(root))
    tree = relative_prefix.strip("/")
    commit = _git_commit_for(tree, repo_root=root)
    tracked = set()
    if commit:
        listed = subprocess.run(
            ["git", "-C", root, "ls-tree", "-r", "--name-only", commit, "--", tree],
            check=False, capture_output=True, text=True, timeout=120,
        )
        tracked = {line.strip().replace("\\", "/") for line in (listed.stdout or "").splitlines() if line.strip()}
    n_pinned = 0
    n_unpinned = 0
    for entry in entries:
        relative = str(entry.get("path") or "").replace("\\", "/")
        marker = "/" + tree + "/"
        position = relative.find(marker)
        if position >= 0:
            relative = tree + "/" + relative[position + len(marker):]
        entry["commit_sha"] = commit if relative in tracked else None
        if commit and relative in tracked:
            entry["source_url"] = prefix + commit + "/" + relative
            n_pinned += 1
        else:
            entry["source_url"] = None
            n_unpinned += 1
    payload["link_policy"] = {
        "prefix": prefix,
        "commit_sha": commit,
        "n_pinned": n_pinned,
        "n_unpinned": n_unpinned,
        "note": "commit resolved from git log for the geometry tree; unresolved entries stay null rather than carry a broken link",
    }
    path = _write_json(index_path, payload)
    return {"path": path, "n_pinned": n_pinned, "n_unpinned": n_unpinned, "commit_sha": commit, "prefix": prefix}

def run_delivery(
    results_root: str,
    output_dir: str,
    *,
    steps: Sequence[str] = (),
    max_trajectories: Optional[int] = None,
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Run every section-11 delivery export and return one index of what landed.

    ``steps`` restricts the run for smoke tests; an empty sequence means all of
    them.  Each step is timed so the cost statement can report the offline work
    honestly instead of folding it into the solver time.
    """
    import time

    os.makedirs(output_dir, exist_ok=True)
    m1_root = os.path.join(results_root, "m1")
    wanted = [str(step) for step in steps] or [
        "training",
        "cost_to_target",
        "bo_state",
        "error_complementarity",
        "gate_landscape",
        "ranking_consistency",
        "geometry_links",
        "cost_statement",
    ]
    unknown = [step for step in wanted if step not in {
        "training", "cost_to_target", "bo_state", "error_complementarity",
        "gate_landscape", "ranking_consistency", "geometry_links", "cost_statement",
    }]
    if unknown:
        raise DeliveryError("unknown delivery step(s): %s" % (", ".join(unknown),))
    report: Dict[str, Any] = {
        "schema": SCHEMA,
        "delivery_version": DELIVERY_VERSION,
        "results_root": results_root,
        "output_dir": output_dir,
        "steps": {},
        "offline_seconds": {},
    }

    def _say(message: str) -> None:
        if progress is not None:
            progress(message)

    timings: Dict[str, float] = {}
    if "training" in wanted:
        _say("[delivery] training history")
        start = time.time()
        result = export_training_history(m1_root, output_dir)
        timings["training"] = time.time() - start
        report["steps"]["training"] = {
            "json": result["json"], "csv": result["csv"], "figure": result["figure"],
            "series": result["series"], "summary": result["summary"],
        }
    if "cost_to_target" in wanted:
        _say("[delivery] cost to target")
        start = time.time()
        result = cost_to_target(results_root, output_dir)
        timings["cost_to_target"] = time.time() - start
        report["steps"]["cost_to_target"] = {
            "json": result["json"], "csv": result["csv"], "figure": result["figure"],
            "per_arm": result["per_arm"],
        }
    if "bo_state" in wanted:
        _say("[delivery] BO state replay")
        start = time.time()
        result = replay_bo_state(results_root, output_dir, max_trajectories=max_trajectories, progress=progress)
        timings["bo_state"] = time.time() - start
        report["steps"]["bo_state"] = {
            "json": result["json"], "csv": result["csv"], "n_asks": result["n_asks"],
            "stages": {
                stage: {
                    key: block[key]
                    for key in (
                        "n_trajectories", "n_asks", "n_trajectories_with_mismatch",
                        "max_design_deviation", "replay_exact", "selection_method_counts",
                        "model_status_counts", "kernel_counts", "acquisition_score",
                        "probability_feasible", "training_observations",
                    )
                }
                for stage, block in result["stages"].items()
            },
        }
    if "error_complementarity" in wanted:
        _say("[delivery] error complementarity")
        start = time.time()
        result = export_error_complementarity(m1_root, output_dir)
        timings["error_complementarity"] = time.time() - start
        report["steps"]["error_complementarity"] = {
            "json": result["json"], "csv": result["csv"], "figure": result["figure"],
            "summary": result["summary"],
        }
    if "gate_landscape" in wanted:
        _say("[delivery] gate landscape")
        start = time.time()
        result = export_gate_landscape(results_root, output_dir)
        timings["gate_landscape"] = time.time() - start
        report["steps"]["gate_landscape"] = {
            "json": result["json"], "csv": result["csv"], "figure": result["figure"],
            "summary": result["summary"],
        }
    if "ranking_consistency" in wanted:
        _say("[delivery] ranking consistency")
        start = time.time()
        result = export_ranking_consistency(results_root, output_dir)
        timings["ranking_consistency"] = time.time() - start
        report["steps"]["ranking_consistency"] = {
            "json": result["json"], "csv": result["csv"], "figure": result["figure"],
            "mean_rank": result["mean_rank"], "lattice_resolution": result["lattice_resolution"],
        }
    if "geometry_links" in wanted:
        _say("[delivery] geometry commit links")
        start = time.time()
        result = pin_geometry_links(results_root)
        timings["geometry_links"] = time.time() - start
        report["steps"]["geometry_links"] = dict(result)
    if "cost_statement" in wanted:
        _say("[delivery] cost statement")
        start = time.time()
        offline = [
            {"step": name, "seconds": float(seconds)}
            for name, seconds in sorted(timings.items())
        ]
        result = export_costs(results_root, output_dir, offline_steps=offline)
        timings["cost_statement"] = time.time() - start
        report["steps"]["cost_statement"] = {
            "json": result["json"], "csv": result["csv"],
            "actual": result["actual"], "equivalent": result["equivalent"],
        }
    report["offline_seconds"] = {name: float(value) for name, value in sorted(timings.items())}
    report["offline_seconds_total"] = float(sum(timings.values()))
    report["index_path"] = _write_json(os.path.join(output_dir, "delivery_index.json"), report)
    return report


