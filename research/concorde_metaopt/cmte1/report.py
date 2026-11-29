"""CMTE1 reporting: paired statistics, CSV tables and Chinese result figures.

The report layer never decides anything; it only formats what the frozen stages
already produced.  Everything it writes is derived from the recorded trajectories
so a later reader can recompute it from the stage artefacts.

Deliverables produced here (issue section 11):

* per-task, per-arm CSV tables with the task-level mean over paired seeds;
* paired metrics against each control arm with bootstrap intervals and Holm
  correction, so the report never claims a win from an unpaired comparison;
* Chinese-labelled figures with the plotting script next to them.

The task stays the unit of replication: seeds are averaged inside a task before
any difference is formed, and the bootstrap resamples tasks, not seeds.
"""

from __future__ import annotations

import csv
import glob
import json
import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import stats as stats_mod

SCHEMA = "cmte1.report.v1"
REPORT_VERSION = "1.0.0"
CJK_FONT_CANDIDATES = ("Microsoft YaHei", "SimHei", "SimSun", "DejaVu Sans")
FIG_DPI = 160


class ReportError(RuntimeError):
    """Raised when an artefact the report needs is missing or malformed."""


def configure_matplotlib():
    """Import pyplot lazily and make Chinese labels render on this host."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    available = {font.name for font in font_manager.fontManager.ttflist}
    chosen = next((name for name in CJK_FONT_CANDIDATES if name in available), None)
    if chosen is not None:
        matplotlib.rcParams["font.sans-serif"] = [chosen]
    matplotlib.rcParams["axes.unicode_minus"] = False
    return plt


def load_trajectories(
    root_dir: str,
    *,
    split_name: str,
    arms: Sequence[str] = contract.ROUTE_A_ARMS,
) -> List[Dict[str, Any]]:
    """Read every recorded arm trajectory of one stage matrix."""
    pattern = os.path.join(root_dir, "trajectories", "*.json")
    paths = sorted(glob.glob(pattern))
    if not paths:
        raise ReportError("no trajectories under %s" % (root_dir,))
    rows: List[Dict[str, Any]] = []
    for path in paths:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        arm = payload.get("arm")
        if arm not in arms:
            continue
        rows.append(
            {
                "split": split_name,
                "task_id": payload["task_id"],
                "arm": arm,
                "seed": int(payload["seed"]),
                "budget": int(payload.get("budget") or 0),
                "best_cl": payload.get("best_cl"),
                "anytime": payload.get("anytime_best_cl") or {},
                "n_valid": int(payload.get("n_valid") or 0),
                "n_failed": int(payload.get("n_failed") or 0),
                "guided_kind": payload.get("initial_guided_kind"),
                "path": path,
            }
        )
    if not rows:
        raise ReportError("no trajectory rows for the requested arms under %s" % (root_dir,))
    return rows


def add_anytime_area(rows: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Attach the pre-registered anytime area to every trajectory row."""
    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        anytime = row.get("anytime") or {}
        item["anytime_area"] = stats_mod.anytime_area(
            {str(key): value for key, value in anytime.items()},
            int(row.get("budget") or contract.ROUTE_A_BUDGET),
        )
        out.append(item)
    return out


def task_level_table(rows: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Average the paired seeds inside a task, then keep one row per (task, arm)."""
    grouped: Dict[Tuple[str, str], List[Mapping[str, Any]]] = {}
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
        table.append(
            {
                "task_id": task_id,
                "arm": arm,
                "n_seeds": len(bucket),
                "best_cl_mean": float(np.mean(best)) if best else None,
                "best_cl_max": float(np.max(best)) if best else None,
                "best_cl_min": float(np.min(best)) if best else None,
                "anytime_area_mean": float(np.mean(area)) if area else None,
                "n_failed": int(sum(int(row.get("n_failed") or 0) for row in bucket)),
            }
        )
    return table


def write_csv(path: str, rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> str:
    """Write a deterministic UTF-8 CSV (a BOM keeps Excel honest about Chinese)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key) for key in columns})
    return path


def paired_report(
    table: Sequence[Mapping[str, Any]],
    *,
    control: str = contract.ARM_SOBOL,
    resamples: int = stats_mod.BOOTSTRAP_RESAMPLES,
    seed: int = 20261129,
) -> Dict[str, Any]:
    """Paired metrics of every arm against one control, at both pre-registered endpoints."""
    rows = [
        {
            "task_id": row["task_id"],
            "arm": row["arm"],
            "best_cl": row["best_cl_mean"],
            "anytime_area": row["anytime_area_mean"],
        }
        for row in table
    ]
    best = stats_mod.compare_arms(
        rows,
        value_key="best_cl",
        control=control,
        resamples=resamples,
        seed=seed,
    )
    area_rows = [row for row in rows if row.get("anytime_area") is not None]
    if area_rows:
        area = stats_mod.compare_arms(
            area_rows,
            value_key="anytime_area",
            control=control,
            resamples=resamples,
            seed=seed,
        )
    else:
        area = None
    return {"schema": stats_mod.SCHEMA, "best_cl": best, "anytime_area": area}


def _arm_order(arms: Iterable[str]) -> List[str]:
    known = [arm for arm in contract.ROUTE_A_ARMS if arm in set(arms)]
    extra = sorted(set(arms) - set(known))
    return known + extra


def figure_best_cl(table: Sequence[Mapping[str, Any]], path: str) -> str:
    """Box plot of the task-level best CL per arm."""
    plt = configure_matplotlib()
    by_arm: Dict[str, List[float]] = {}
    for row in table:
        if row.get("best_cl_mean") is None:
            continue
        by_arm.setdefault(str(row["arm"]), []).append(float(row["best_cl_mean"]))
    arms = _arm_order(by_arm)
    data = [by_arm[arm] for arm in arms]
    figure, axes = plt.subplots(figsize=(max(7.0, 1.15 * len(arms) + 3.0), 4.4))
    axes.boxplot(data, tick_labels=arms, showmeans=True)
    axes.set_ylabel("任务级最好可行 CL（每个任务先对配对种子取均值）")
    axes.set_title("路线A：各臂在 24 个测试任务上的最好 CL")
    axes.grid(True, axis="y", alpha=0.3)
    for tick in axes.get_xticklabels():
        tick.set_rotation(20)
        tick.set_horizontalalignment("right")
    figure.tight_layout()
    figure.savefig(path, dpi=FIG_DPI)
    plt.close(figure)
    return path


def figure_anytime_curves(rows: Sequence[Mapping[str, Any]], path: str) -> str:
    """Mean anytime best CL against the evaluation budget."""
    plt = configure_matplotlib()
    budget = max(int(row.get("budget") or contract.ROUTE_A_BUDGET) for row in rows)
    checkpoints = [point for point in contract.ROUTE_A_CHECKPOINTS if point <= budget]
    if not checkpoints:
        raise ReportError("no pre-registered anytime checkpoint fits budget %d" % budget)
    by_arm: Dict[str, List[List[float]]] = {}
    for row in rows:
        anytime = row.get("anytime") or {}
        series: List[float] = []
        for point in checkpoints:
            value = anytime.get(str(point))
            series.append(float(value) if value is not None else float("nan"))
        by_arm.setdefault(str(row["arm"]), []).append(series)
    arms = _arm_order(by_arm)
    figure, axes = plt.subplots(figsize=(7.6, 4.6))
    for arm in arms:
        matrix = np.asarray(by_arm[arm], dtype=float)
        with np.errstate(invalid="ignore"):
            mean = np.nanmean(matrix, axis=0)
        axes.plot(checkpoints, mean, marker="o", linewidth=1.6, label=arm)
    axes.set_xlabel("已用评价预算 B")
    axes.set_ylabel("平均 anytime 最好可行 CL")
    axes.set_title("路线A：anytime 曲线（24 个测试任务）")
    axes.set_xscale("log", base=2)
    axes.set_xticks(checkpoints)
    axes.set_xticklabels([str(point) for point in checkpoints])
    axes.grid(True, alpha=0.3)
    axes.legend(fontsize=7, ncol=2)
    figure.tight_layout()
    figure.savefig(path, dpi=FIG_DPI)
    plt.close(figure)
    return path


def figure_paired_differences(
    comparison: Mapping[str, Any],
    path: str,
    *,
    value_key: str = "best_cl",
    title: str = "路线A：相对 SOBOL 的任务级配对差（最好 CL）",
) -> str:
    """Forest plot of paired differences with the bootstrap interval."""
    plt = configure_matplotlib()
    entries = comparison.get("comparisons") or {}
    arms = [arm for arm in entries if arm != comparison.get("control")]
    means: List[float] = []
    lows: List[float] = []
    highs: List[float] = []
    labels: List[str] = []
    for arm in arms:
        item = entries[arm]
        interval = item.get("bootstrap") or {}
        mean = item.get("mean_difference")
        if mean is None or not np.isfinite(float(mean)):
            continue
        labels.append(arm)
        means.append(float(mean))
        lows.append(float(interval.get("lower", mean)))
        highs.append(float(interval.get("upper", mean)))
    if not labels:
        raise ReportError("no paired comparison entries to plot")
    positions = np.arange(len(labels))
    figure, axes = plt.subplots(figsize=(7.4, 0.5 * len(labels) + 2.2))
    axes.errorbar(
        means,
        positions,
        xerr=[np.asarray(means) - np.asarray(lows), np.asarray(highs) - np.asarray(means)],
        fmt="o",
        capsize=4,
        linewidth=1.4,
    )
    axes.axvline(0.0, color="black", linewidth=1.0, linestyle="--")
    axes.set_yticks(positions)
    axes.set_yticklabels(labels)
    axes.set_xlabel("配对差（处理臂 - 对照臂），95% 任务级 bootstrap 区间")
    axes.set_title(title)
    axes.grid(True, axis="x", alpha=0.3)
    figure.tight_layout()
    figure.savefig(path, dpi=FIG_DPI)
    plt.close(figure)
    return path


def figure_p5_backends(p5_root: str, path: str) -> str:
    """Initialiser effect under DE and PSO - the P5 question in one panel."""
    plt = configure_matplotlib()
    pattern = os.path.join(p5_root, "cells", "*.json")
    paths = sorted(glob.glob(pattern))
    if not paths:
        raise ReportError("no P5 cells under %s" % (p5_root,))
    buckets: Dict[Tuple[str, str], List[float]] = {}
    for item in paths:
        with open(item, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        key = (str(payload["backend"]), str(payload["method"]))
        value = payload.get("best_cl")
        if value is None:
            continue
        buckets.setdefault(key, []).append(float(value))
    backends = sorted({key[0] for key in buckets})
    methods = [method for method in contract.P5_METHODS if any(key[1] == method for key in buckets)]
    width = 0.8 / max(1, len(methods))
    figure, axes = plt.subplots(figsize=(7.4, 4.4))
    positions = np.arange(len(backends))
    for index, method in enumerate(methods):
        means = [float(np.mean(buckets.get((backend, method), [np.nan]))) for backend in backends]
        errors = [
            float(np.std(buckets.get((backend, method), [0.0]))) for backend in backends
        ]
        axes.bar(positions + index * width, means, width, yerr=errors, label=method, capsize=3)
    axes.set_xticks(positions + width * (len(methods) - 1) / 2.0)
    axes.set_xticklabels(backends)
    axes.set_ylabel("最好可行 CL")
    axes.set_title("P5：DE / PSO 下不同初始化方式的最好 CL")
    axes.grid(True, axis="y", alpha=0.3)
    axes.legend(fontsize=8)
    figure.tight_layout()
    figure.savefig(path, dpi=FIG_DPI)
    plt.close(figure)
    return path


def figure_p5_anytime_curves(p5_root: str, path: str) -> str:
    """Anytime best-CL curves under DE and PSO, one panel per backend.

    Issue section 11 asks for A/DE/PSO curves, not just endpoints: this plots the
    recorded checkpoints so the reader can see how early each initialiser pays
    off under each optimiser.
    """
    plt = configure_matplotlib()
    paths = sorted(glob.glob(os.path.join(p5_root, "cells", "*.json")))
    if not paths:
        raise ReportError("no P5 cells under %s" % (p5_root,))
    buckets: Dict[Tuple[str, str, int], List[float]] = {}
    for item in paths:
        with open(item, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        backend = str(payload["backend"])
        method = str(payload["method"])
        seed = int(payload["seed"])
        anytime = payload.get("anytime_best_cl") or {}
        for mark, value in anytime.items():
            if value is None:
                continue
            buckets.setdefault((backend, method, int(mark)), []).append(float(value))
    if not buckets:
        raise ReportError("P5 cells carry no anytime checkpoints")
    backends = sorted({key[0] for key in buckets})
    marks = sorted({key[2] for key in buckets})
    methods = [method for method in contract.P5_METHODS if any(key[1] == method for key in buckets)]
    figure, axes = plt.subplots(1, len(backends), figsize=(6.6 * len(backends), 4.4), squeeze=False)
    for index, backend in enumerate(backends):
        panel = axes[0][index]
        for method in methods:
            means = []
            for mark in marks:
                values = buckets.get((backend, method, mark)) or []
                means.append(float(np.mean(values)) if values else float("nan"))
            panel.plot(marks, means, marker="o", linewidth=1.5, label=method)
        panel.set_title("%s：最好可行 CL 的 anytime 曲线" % (backend,))
        panel.set_xlabel("已付费评价数")
        panel.set_ylabel("当时最好可行 CL")
        panel.grid(alpha=0.3)
        panel.legend(fontsize=8)
    figure.suptitle("P5：DE / PSO 下三种初始化方式的 anytime 曲线（6 个任务 x 2 个种子）")
    figure.tight_layout()
    figure.savefig(path, dpi=FIG_DPI)
    plt.close(figure)
    return path

def figure_p6_groups(p6_summary: Mapping[str, Any], path: str) -> str:
    """Route-B group comparison: best CL and held-out suffix return."""
    plt = configure_matplotlib()
    groups = p6_summary.get("groups") or {}
    if not groups:
        raise ReportError("no P6 group summary to plot")
    names = [name for name in contract.ROUTE_B_GROUPS if name in groups]
    best = [groups[name].get("mean_best_cl") for name in names]
    suffix = [groups[name].get("mean_suffix_return") for name in names]
    positions = np.arange(len(names))
    figure, axes = plt.subplots(1, 2, figsize=(11.0, 4.4))
    axes[0].bar(positions, [0.0 if value is None else value for value in best])
    axes[0].set_title("P6：各组的平均最好可行 CL")
    axes[0].set_ylabel("CL")
    axes[1].bar(positions, [0.0 if value is None else value for value in suffix], color="tab:orange")
    axes[1].set_title("P6：各组后缀（held-out）回报")
    axes[1].set_ylabel("后缀回报")
    for axis in axes:
        axis.set_xticks(positions)
        axis.set_xticklabels(names, rotation=25, ha="right", fontsize=7)
        axis.grid(True, axis="y", alpha=0.3)
    figure.tight_layout()
    figure.savefig(path, dpi=FIG_DPI)
    plt.close(figure)
    return path


def figure_p7_resolution(p7_root: str, path: str) -> str:
    """Production vs verification lattice: is the ranking an artefact of the grid?"""
    plt = configure_matplotlib()
    paths = sorted(glob.glob(os.path.join(p7_root, "tasks", "*.json")))
    if not paths:
        raise ReportError("no P7 task tables under %s" % (p7_root,))
    production: List[float] = []
    verification: List[float] = []
    for item in paths:
        with open(item, "r", encoding="utf-8") as handle:
            table = json.load(handle)
        for label, entry in table.items():
            if label == "BASELINE":
                continue
            values = entry.get("cl_by_lattice") or {}
            first = values.get("20x10")
            second = values.get("28x14")
            if first is None or second is None:
                continue
            production.append(float(first))
            verification.append(float(second))
    if not production:
        raise ReportError("no paired lattice solutions to compare")
    figure, axes = plt.subplots(figsize=(5.4, 5.0))
    axes.scatter(production, verification, s=14, alpha=0.65)
    low = float(min(min(production), min(verification)))
    high = float(max(max(production), max(verification)))
    axes.plot([low, high], [low, high], color="black", linewidth=1.0, linestyle="--")
    axes.set_xlabel("生产格架 20x10 的 CL")
    axes.set_ylabel("复核格架 28x14 的 CL")
    axes.set_title("P7：格架数值分辨率（各臂最好构型）")
    axes.grid(True, alpha=0.3)
    figure.tight_layout()
    figure.savefig(path, dpi=FIG_DPI)
    plt.close(figure)
    return path


def _stage_summary(results_root: str, stage: str) -> Optional[str]:
    """Locate a stage summary written either by run_stage or by the module itself."""
    candidates = [
        os.path.join(results_root, stage, "%s_stage_summary.json" % stage),
        os.path.join(results_root, stage, "%s_summary.json" % stage),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def figure_kshot(table: Sequence[Mapping[str, Any]], path: str) -> str:
    """Offline K-shot diagnostic: both experts and the neutral fusion on one axis."""
    plt = configure_matplotlib()
    if not table:
        raise ReportError("no K-shot table to plot")
    ks = [int(row["support_k"]) for row in table]
    figure, axes = plt.subplots(figsize=(7.0, 4.2))
    for key, label, colour in (
        ("jt_mse", "JT 监督专家", "tab:blue"),
        ("maml_mse", "MAML 专家", "tab:red"),
        ("fused_mse", "等权融合", "tab:green"),
    ):
        values = [row.get(key) for row in table]
        axes.plot(ks, [float("nan") if value is None else float(value) for value in values],
                  marker="o", label=label, color=colour)
    axes.set_yscale("log")
    axes.set_xscale("log", base=2)
    axes.set_xticks(ks)
    axes.set_xticklabels([str(k) for k in ks])
    axes.set_xlabel("支持集大小 K（离线诊断，不额外消耗气动评价）")
    axes.set_ylabel("折外 query MSE（对数）")
    axes.set_title("K-shot 折外误差：监督先验与元学习专家")
    axes.grid(True, which="both", alpha=0.25)
    axes.legend(fontsize=8)
    figure.tight_layout()
    figure.savefig(path, dpi=FIG_DPI)
    plt.close(figure)
    return path

def figure_route_a_provenance(
    analysis: Mapping[str, Any],
    path: str,
    *,
    stage: str = "P4",
) -> str:
    """Stacked bars: was each arm's best design bought in the shared init or in BO?"""
    plt = configure_matplotlib()
    provenance = analysis.get("best_index_provenance") or {}
    if not provenance:
        raise ReportError("no route-A provenance to plot for %s" % (stage,))
    arms = _arm_order(provenance)
    initial = [int((provenance[arm] or {}).get("initial", 0)) for arm in arms]
    search = [int((provenance[arm] or {}).get("search", 0)) for arm in arms]
    positions = np.arange(len(arms))
    figure, axes = plt.subplots(figsize=(max(7.4, 1.15 * len(arms) + 3.0), 4.4))
    axes.bar(positions, initial, label="共享初始化段（前 16 点）", color="tab:blue")
    axes.bar(positions, search, bottom=initial, label="BO 搜索段（第 17 点后）", color="tab:orange")
    axes.set_xticks(positions)
    axes.set_xticklabels(arms, rotation=20, ha="right")
    axes.set_ylabel("轨迹条数")
    axes.set_title("%s：各臂最好构型出现在预算的哪一段" % (stage,))
    axes.grid(True, axis="y", alpha=0.3)
    axes.legend(fontsize=8)
    figure.tight_layout()
    figure.savefig(path, dpi=FIG_DPI)
    plt.close(figure)
    return path


def route_a_provenance_table(analysis: Mapping[str, Any], *, stage: str) -> List[Dict[str, Any]]:
    """One row per arm: where its best design came from and how it scored."""
    provenance = analysis.get("best_index_provenance") or {}
    per_arm = analysis.get("per_arm") or {}
    agreement = analysis.get("best_design_agreement_with_sobol") or {}
    rows: List[Dict[str, Any]] = []
    for arm in _arm_order(provenance):
        counter = provenance[arm] or {}
        initial = int(counter.get("initial", 0))
        search = int(counter.get("search", 0))
        total = initial + search
        scored = per_arm.get(arm) or {}
        same = agreement.get(arm) or {}
        rows.append(
            {
                "stage": stage,
                "arm": arm,
                "n_trajectories": total,
                "best_in_initial": initial,
                "best_in_search": search,
                "initial_fraction": (float(initial) / total) if total else None,
                "best_cl_mean": scored.get("best_cl_mean"),
                "anytime_area_mean": scored.get("anytime_area_mean"),
                "same_best_design_as_control": same.get("same_as_control"),
                "n_paired_tasks": same.get("n_paired_tasks"),
            }
        )
    return rows

def factor_analysis_table(payload: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Flatten the P5/P6/P7 contrasts into one long table, one row per contrast."""
    rows: List[Dict[str, Any]] = []
    p5 = payload.get("P5") or {}
    for backend, block in (p5.get("backends") or {}).items():
        for metric, key in (
            ("best_cl", "paired_best_cl_vs_sobol"),
            ("anytime_area", "paired_anytime_area_vs_sobol"),
        ):
            for arm, entry in (block.get(key) or {}).items():
                rows.append(
                    {
                        "stage": "P5",
                        "unit": backend,
                        "contrast": "%s_MINUS_SOBOL" % (arm,),
                        "metric": metric,
                        "mean_difference": entry.get("mean_difference"),
                        "ci_lower": entry.get("ci_lower"),
                        "ci_upper": entry.get("ci_upper"),
                        "n_positive": entry.get("n_positive"),
                        "n_negative": entry.get("n_negative"),
                        "p_value_holm": entry.get("p_value_holm"),
                        "n_tasks": entry.get("n_tasks"),
                    }
                )
    for name, entry in (p5.get("optimizer_consistency", {}).get("contrasts") or {}).items():
        rows.append(
            {
                "stage": "P5",
                "unit": "sign_agreement",
                "contrast": name,
                "metric": "best_cl",
                "mean_difference": entry.get("mean_by_backend", {}).get("DE"),
                "ci_lower": None,
                "ci_upper": None,
                "n_positive": entry.get("n_same_sign"),
                "n_negative": entry.get("n_tasks"),
                "p_value_holm": None,
                "n_tasks": entry.get("n_tasks"),
            }
        )
    p6 = payload.get("P6") or {}
    for metric, key in (
        ("best_cl", "paired_contrasts"),
        ("anytime_area", "paired_contrasts_anytime_area"),
        ("suffix_return", "paired_contrasts_suffix_return"),
    ):
        for name, entry in (p6.get(key) or {}).items():
            if entry is None:
                continue
            rows.append(
                {
                    "stage": "P6",
                    "unit": "factorial",
                    "contrast": name,
                    "metric": metric,
                    "mean_difference": entry.get("mean_difference"),
                    "ci_lower": (entry.get("bootstrap") or {}).get("lower"),
                    "ci_upper": (entry.get("bootstrap") or {}).get("upper"),
                    "n_positive": entry.get("n_positive"),
                    "n_negative": entry.get("n_negative"),
                    "p_value_holm": entry.get("p_value_holm"),
                    "n_tasks": entry.get("n_tasks"),
                }
            )
    for metric, entry in (p6.get("interaction") or {}).items():
        if entry is None:
            continue
        rows.append(
            {
                "stage": "P6",
                "unit": "interaction",
                "contrast": "AB_interaction",
                "metric": metric,
                "mean_difference": entry.get("mean_difference"),
                "ci_lower": (entry.get("bootstrap") or {}).get("lower"),
                "ci_upper": (entry.get("bootstrap") or {}).get("upper"),
                "n_positive": entry.get("n_positive"),
                "n_negative": entry.get("n_negative"),
                "p_value_holm": None,
                "n_tasks": entry.get("n_tasks"),
            }
        )
    p7 = payload.get("P7") or {}
    resolution = p7.get("paired_lattice_delta")
    if resolution is not None:
        rows.append(
            {
                "stage": "P7",
                "unit": "lattice_resolution",
                "contrast": "28x14_MINUS_20x10",
                "metric": "best_cl",
                "mean_difference": resolution.get("mean_difference"),
                "ci_lower": (resolution.get("bootstrap") or {}).get("lower"),
                "ci_upper": (resolution.get("bootstrap") or {}).get("upper"),
                "n_positive": resolution.get("n_positive"),
                "n_negative": resolution.get("n_negative"),
                "p_value_holm": None,
                "n_tasks": resolution.get("n_tasks"),
            }
        )
    for kind, entry in (p7.get("controls") or {}).items():
        rows.append(
            {
                "stage": "P7",
                "unit": "control",
                "contrast": kind,
                "metric": "best_cl_mean",
                "mean_difference": entry.get("mean_best_cl"),
                "ci_lower": None,
                "ci_upper": None,
                "n_positive": None,
                "n_negative": None,
                "p_value_holm": None,
                "n_tasks": entry.get("n_tasks"),
            }
        )
    return rows


def build_report(
    *,
    results_root: str,
    output_dir: str,
    control: str = contract.ARM_SOBOL,
) -> Dict[str, Any]:
    """Assemble every available table and figure; missing stages are reported, not faked."""
    os.makedirs(output_dir, exist_ok=True)
    report: Dict[str, Any] = {
        "schema": SCHEMA,
        "report_version": REPORT_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "issue_number": contract.ISSUE_NUMBER,
        "control": control,
        "stages": {},
        "files": [],
        "missing": [],
    }
    p4_root = os.path.join(results_root, "p4")
    if os.path.isdir(p4_root):
        rows = add_anytime_area(load_trajectories(p4_root, split_name="test"))
        table = task_level_table(rows)
        csv_path = write_csv(
            os.path.join(output_dir, "p4_task_level.csv"),
            table,
            [
                "task_id",
                "arm",
                "n_seeds",
                "best_cl_mean",
                "best_cl_max",
                "best_cl_min",
                "anytime_area_mean",
                "n_failed",
            ],
        )
        comparison = paired_report(table, control=control)
        report["stages"]["P4"] = {
            "n_trajectories": len(rows),
            "n_task_arm_rows": len(table),
            "comparison": comparison,
        }
        report["files"].append(csv_path)
        report["files"].append(
            write_csv(
                os.path.join(output_dir, "p4_trajectories.csv"),
                rows,
                ["task_id", "arm", "seed", "budget", "best_cl", "anytime_area", "n_valid", "n_failed", "guided_kind"],
            )
        )
        report["files"].append(figure_best_cl(table, os.path.join(output_dir, "fig_p4_best_cl.png")))
        report["files"].append(
            figure_anytime_curves(rows, os.path.join(output_dir, "fig_p4_anytime.png"))
        )
        report["files"].append(
            figure_paired_differences(
                comparison["best_cl"],
                os.path.join(output_dir, "fig_p4_paired_best_cl.png"),
            )
        )
    else:
        report["missing"].append("P4")

    p3_root = os.path.join(results_root, "p3")
    if os.path.isdir(p3_root):
        rows = add_anytime_area(load_trajectories(p3_root, split_name="val"))
        table = task_level_table(rows)
        report["stages"]["P3"] = {
            "n_trajectories": len(rows),
            "n_task_arm_rows": len(table),
            "comparison": paired_report(table, control=control),
        }
        report["files"].append(
            write_csv(
                os.path.join(output_dir, "p3_task_level.csv"),
                table,
                ["task_id", "arm", "n_seeds", "best_cl_mean", "anytime_area_mean", "n_failed"],
            )
        )
    else:
        report["missing"].append("P3")

    route_a_sections: Dict[str, Any] = {}
    route_a_rows: List[Dict[str, Any]] = []
    for stage_name in ("P4", "P3"):
        analysis_path = os.path.join(output_dir, "%s_route_a_analysis.json" % stage_name.lower())
        if not os.path.exists(analysis_path):
            continue
        with open(analysis_path, "r", encoding="utf-8") as handle:
            analysis = json.load(handle)
        table = route_a_provenance_table(analysis, stage=stage_name)
        shared = sum(row["best_in_initial"] for row in table)
        total = sum(row["n_trajectories"] for row in table)
        route_a_sections[stage_name] = {
            "n_trajectories": analysis.get("n_trajectories"),
            "n_tasks": analysis.get("n_tasks"),
            "budget": analysis.get("budget"),
            "shared_init_points": contract.INIT_BUDGET_POINTS,
            "best_in_initial": shared,
            "best_in_search": total - shared,
            "initial_fraction": (float(shared) / total) if total else None,
            "by_arm": table,
            "by_stratum": analysis.get("by_stratum"),
        }
        route_a_rows.extend(table)
        report["files"].append(
            figure_route_a_provenance(
                analysis, os.path.join(output_dir, "fig_%s_provenance.png" % stage_name.lower()), stage=stage_name
            )
        )
    if route_a_rows:
        report["stages"]["ROUTE_A_PROVENANCE"] = route_a_sections
        report["files"].append(
            write_csv(
                os.path.join(output_dir, "route_a_provenance.csv"),
                route_a_rows,
                [
                    "stage",
                    "arm",
                    "n_trajectories",
                    "best_in_initial",
                    "best_in_search",
                    "initial_fraction",
                    "best_cl_mean",
                    "anytime_area_mean",
                    "same_best_design_as_control",
                    "n_paired_tasks",
                ],
            )
        )
    else:
        report["missing"].append("ROUTE_A_PROVENANCE")

    p5_root = os.path.join(results_root, "p5")
    if os.path.isdir(os.path.join(p5_root, "cells")):
        report["files"].append(
            figure_p5_backends(p5_root, os.path.join(output_dir, "fig_p5_backends.png"))
        )
        report["files"].append(
            figure_p5_anytime_curves(p5_root, os.path.join(output_dir, "fig_p5_anytime.png"))
        )
    else:
        report["missing"].append("P5")

    p6_summary_path = _stage_summary(results_root, "p6")
    if p6_summary_path is not None:
        with open(p6_summary_path, "r", encoding="utf-8") as handle:
            p6_summary = json.load(handle)
        report["stages"]["P6"] = p6_summary.get("summary")
        report["files"].append(
            figure_p6_groups(p6_summary.get("summary") or {}, os.path.join(output_dir, "fig_p6_groups.png"))
        )
    else:
        report["missing"].append("P6")

    p7_root = os.path.join(results_root, "p7")
    if os.path.isdir(os.path.join(p7_root, "tasks")):
        report["files"].append(
            figure_p7_resolution(p7_root, os.path.join(output_dir, "fig_p7_resolution.png"))
        )
    else:
        report["missing"].append("P7")

    factor_path = os.path.join(output_dir, "factor_analysis.json")
    if os.path.exists(factor_path):
        with open(factor_path, "r", encoding="utf-8") as handle:
            factor_payload = json.load(handle)
        table = factor_analysis_table(factor_payload)
        report["stages"]["FACTOR_ANALYSIS"] = {
            "P5": (factor_payload.get("P5") or {}).get("n_cells"),
            "P6": (factor_payload.get("P6") or {}).get("n_cells"),
            "P7": (factor_payload.get("P7") or {}).get("n_tasks"),
            "n_contrasts": len(table),
        }
        if table:
            report["files"].append(
                write_csv(
                    os.path.join(output_dir, "factor_analysis.csv"),
                    table,
                    [
                        "stage",
                        "unit",
                        "contrast",
                        "metric",
                        "mean_difference",
                        "ci_lower",
                        "ci_upper",
                        "n_positive",
                        "n_negative",
                        "p_value_holm",
                        "n_tasks",
                    ],
                )
            )
    else:
        report["missing"].append("FACTOR_ANALYSIS")

    kshot_path = os.path.join(results_root, "kshot", "kshot_report.json")
    if os.path.exists(kshot_path):
        with open(kshot_path, "r", encoding="utf-8") as handle:
            kshot = json.load(handle)
        table = []
        for support_k, entry in sorted((kshot.get("table") or {}).items(), key=lambda item: int(item[0])):
            table.append(
                {
                    "support_k": int(support_k),
                    "jt_mse": entry.get("jt_mse"),
                    "maml_mse": entry.get("maml_mse"),
                    "fused_mse": entry.get("fused_mse"),
                    "maml_wins": entry.get("maml_wins"),
                    "n_tasks": entry.get("n_tasks"),
                }
            )
        report["stages"]["KSHOT"] = {"n_rows": kshot.get("n_rows"), "table": table}
        report["files"].append(
            write_csv(
                os.path.join(output_dir, "kshot_table.csv"),
                table,
                ["support_k", "jt_mse", "maml_mse", "fused_mse", "maml_wins", "n_tasks"],
            )
        )
        report["files"].append(figure_kshot(table, os.path.join(output_dir, "fig_kshot.png")))
    else:
        report["missing"].append("KSHOT")

    r_summary_path = os.path.join(results_root, "r", "r_stage_summary.json")
    if os.path.exists(r_summary_path):
        with open(r_summary_path, "r", encoding="utf-8") as handle:
            r_summary = json.load(handle)
        report["stages"]["R"] = {
            "withdrawals": r_summary.get("withdrawals"),
            "batches": {
                name: {key: value for key, value in batch.items() if key not in ("rows", "cells")}
                for name, batch in (r_summary.get("batches") or {}).items()
            },
        }
    else:
        report["missing"].append("R")

    p2_eval_path = os.path.join(results_root, "p2_eval", "p2_eval_report.json")
    if os.path.exists(p2_eval_path):
        with open(p2_eval_path, "r", encoding="utf-8") as handle:
            p2_eval = json.load(handle)
        summary = p2_eval.get("summary") or {}
        rows = []
        for arm, entry in (summary.get("per_arm") or {}).items():
            rows.append(
                {
                    "arm": arm,
                    "n_tasks": entry.get("n_tasks"),
                    "mean_task_mse": entry.get("mean_task_mse"),
                    "median_task_mse": entry.get("median_task_mse"),
                    "mean_task_mae": entry.get("mean_task_mae"),
                    "max_task_mse": entry.get("max_task_mse"),
                }
            )
        rows.sort(key=lambda item: item["mean_task_mse"] if item["mean_task_mse"] is not None else float("inf"))
        report["stages"]["P2_EVAL"] = {
            "n_tasks": summary.get("n_tasks"),
            "n_rows": summary.get("n_rows"),
            "support_k": p2_eval.get("support_k"),
            "structural_baseline": p2_eval.get("structural_baseline"),
            "per_arm": rows,
            "by_stratum": summary.get("by_stratum"),
        }
        report["files"].append(
            write_csv(
                os.path.join(output_dir, "p2_eval_table.csv"),
                rows,
                ["arm", "n_tasks", "mean_task_mse", "median_task_mse", "mean_task_mae", "max_task_mse"],
            )
        )
    else:
        report["missing"].append("P2_EVAL")

    delivery_index = os.path.join(results_root, "delivery", "delivery_index.json")
    if os.path.exists(delivery_index):
        with open(delivery_index, "r", encoding="utf-8") as handle:
            delivery = json.load(handle)
        steps = delivery.get("steps") or {}
        bo_stages = ((steps.get("bo_state") or {}).get("stages") or {})
        report["stages"]["DELIVERY"] = {
            "n_steps": len(steps),
            "offline_seconds_total": delivery.get("offline_seconds_total"),
            "training_series": (steps.get("training") or {}).get("series"),
            "cost_to_target_arms": sorted(((steps.get("cost_to_target") or {}).get("per_arm") or {}).keys()),
            "error_complementarity": (steps.get("error_complementarity") or {}).get("summary"),
            "gate_landscape": (steps.get("gate_landscape") or {}).get("summary"),
            "ranking_mean_rank": (steps.get("ranking_consistency") or {}).get("mean_rank"),
            "lattice_resolution": {
                key: value
                for key, value in ((steps.get("ranking_consistency") or {}).get("lattice_resolution") or {}).items()
                if key != "by_arm_mean_delta_cl"
            },
            "bo_replay": {
                stage: {
                    "n_trajectories": block.get("n_trajectories"),
                    "n_asks": block.get("n_asks"),
                    "n_trajectories_with_mismatch": block.get("n_trajectories_with_mismatch"),
                    "replay_exact": block.get("replay_exact"),
                }
                for stage, block in bo_stages.items()
            },
            "geometry_links": {
                key: (steps.get("geometry_links") or {}).get(key)
                for key in ("n_pinned", "n_unpinned", "commit_sha")
            },
            "cost_statement": {
                "actual": (steps.get("cost_statement") or {}).get("actual"),
                "equivalent": (steps.get("cost_statement") or {}).get("equivalent"),
            },
        }
        for name, block in sorted(steps.items()):
            for key in ("figure", "csv", "json"):
                path = block.get(key)
                if path and os.path.exists(path):
                    report["files"].append(path)
    else:
        report["missing"].append("DELIVERY")

    geometry_index = os.path.join(results_root, "geometry", "geometry_index.json")
    if os.path.exists(geometry_index):
        with open(geometry_index, "r", encoding="utf-8") as handle:
            geometry = json.load(handle)
        report["stages"]["GEOMETRY"] = {
            "n_entries": geometry.get("n_entries"),
            "n_failures": geometry.get("n_failures"),
            "all_checks_passed": geometry.get("all_checks_passed"),
        }
    else:
        report["missing"].append("GEOMETRY")

    with open(os.path.join(output_dir, "report.json"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    report["report_path"] = os.path.join(output_dir, "report.json")
    return report