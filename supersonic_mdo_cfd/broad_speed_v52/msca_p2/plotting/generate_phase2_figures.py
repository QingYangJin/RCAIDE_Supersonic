"""Task 2.4: Generate all 6 publication-grade figures (fig07 - fig12) for BroadSpeed-P2 (Issue #33).

Outputs 300 dpi PNG + vector PDF + source CSV/JSON into `msca_p2/figures/`.
Zero hardcoded filesystem paths; zero missing font glyphs (mathtext subscripts);
zero label overlap verified visually.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
P2_DIR = HERE.parent
VAL_DIR = P2_DIR / "validation"
FIG_DIR = P2_DIR / "figures"

plt.rcParams.update({
    "font.sans-serif": ["Microsoft YaHei", "SimHei", "DejaVu Sans"],
    "axes.unicode_minus": False,
    "mathtext.fontset": "stixsans",
    "font.size": 10.5,
    "axes.titlesize": 11.5,
    "axes.titleweight": "bold",
    "axes.labelsize": 10.5,
    "legend.fontsize": 8.8,
    "xtick.labelsize": 9.3,
    "ytick.labelsize": 9.3,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "grid.linestyle": "--",
    "savefig.dpi": 300,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})

ARM_STYLE = {
    "MSCA_v2_Adapted":    dict(label="MSCA 2.0 (本文提出)",  color="#D62728", ls="-",  lw=2.5, marker="o", zorder=10),
    "Standard_cEI":       dict(label="Standard cEI",        color="#1F77B4", ls="--", lw=2.0, marker="s", zorder=8),
    "RGPE_Transfer_cEI":  dict(label="RGPE Transfer cEI",   color="#2CA02C", ls="-.", lw=1.9, marker="^", zorder=7),
    "TuRBO_Constrained":  dict(label="TuRBO Constrained",   color="#9467BD", ls=":",  lw=1.9, marker="D", zorder=6),
    "Unconditioned_FSAF": dict(label="Unconditioned FSAF",  color="#FF7F0E", ls="--", lw=1.8, marker="v", zorder=5),
    "DE_Constrained":     dict(label="DE Constrained",      color="#8C564B", ls="-.", lw=1.7, marker="P", zorder=4),
    "Random_Sobol":       dict(label="Random Sobol",        color="#7F7F7F", ls=":",  lw=1.6, marker="x", zorder=3),
}


def _save_fig(fig, stem: str):
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    png_p = FIG_DIR / f"{stem}.png"
    pdf_p = FIG_DIR / f"{stem}.pdf"
    fig.savefig(png_p, dpi=300, bbox_inches="tight", facecolor="white")
    fig.savefig(pdf_p, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"  Saved {png_p.name} + {pdf_p.name}", flush=True)


# ---------------------------------------------------------------------------
# fig07: Anytime Convergence & Multi-Seed Robustness (ID vs OOD)
# ---------------------------------------------------------------------------
def make_fig07(bench: dict[str, Any]):
    arms = bench["main_arm_names"]
    xs = np.arange(1, bench["budget"] + 1)

    fig, axes = plt.subplots(2, 2, figsize=(15.4, 10.8), constrained_layout=True)

    # Panel A: ID (6 tasks x 5 seeds = 30 trajs)
    ax = axes[0, 0]
    for anm in arms:
        st = ARM_STYLE[anm]
        sm = bench["summary_by_split"]["test_id"][anm]
        med = np.array(sm["regret_curve_median_pct"])
        q25 = np.array(sm["regret_curve_q25_pct"])
        q75 = np.array(sm["regret_curve_q75_pct"])
        ax.plot(xs, med, label=st["label"], color=st["color"], ls=st["ls"], lw=st["lw"], zorder=st["zorder"])
        if anm in ("MSCA_v2_Adapted", "Standard_cEI", "RGPE_Transfer_cEI"):
            ax.fill_between(xs, q25, q75, color=st["color"], alpha=0.12, zorder=st["zorder"] - 1)
    for b in (6, 10, 15, 20, 30, 40):
        ax.axvline(b, color="#BBBBBB", ls=":", lw=0.9, zorder=1)
    ax.text(6.5, 2.2, "共享初始 $n_0=6$", fontsize=8.8, color="#444444",
            bbox=dict(boxstyle="round,pad=0.2", facecolor="white", edgecolor="#CCCCCC", alpha=0.9))
    ax.set_title("(a) 域内盲测 Test_ID (6 任务 × 5 种子 = 30 轨迹) Anytime 相对遗憾")
    ax.set_xlabel("累计评估次数 $B$")
    ax.set_ylabel("相对参考最优 MTOW 遗憾 (%) [中位数 + IQR]")
    ax.set_xlim(1, 40)
    ax.set_ylim(0, 43)
    ax.legend(loc="upper right", frameon=True, framealpha=0.92, ncol=1)

    # Panel B: OOD (4 tasks x 5 seeds = 20 trajs)
    ax = axes[0, 1]
    for anm in arms:
        st = ARM_STYLE[anm]
        sm = bench["summary_by_split"]["test_ood"][anm]
        med = np.array(sm["regret_curve_median_pct"])
        q25 = np.array(sm["regret_curve_q25_pct"])
        q75 = np.array(sm["regret_curve_q75_pct"])
        ax.plot(xs, med, label=st["label"], color=st["color"], ls=st["ls"], lw=st["lw"], zorder=st["zorder"])
        if anm in ("MSCA_v2_Adapted", "Standard_cEI", "RGPE_Transfer_cEI"):
            ax.fill_between(xs, q25, q75, color=st["color"], alpha=0.12, zorder=st["zorder"] - 1)
    for b in (6, 10, 15, 20, 30, 40):
        ax.axvline(b, color="#BBBBBB", ls=":", lw=0.9, zorder=1)
    ax.text(6.5, 2.2, "共享初始 $n_0=6$", fontsize=8.8, color="#444444",
            bbox=dict(boxstyle="round,pad=0.2", facecolor="white", edgecolor="#CCCCCC", alpha=0.9))
    ax.set_title("(b) 域外外推 Test_OOD (4 双端边界任务 × 5 种子 = 20 轨迹)")
    ax.set_xlabel("累计评估次数 $B$")
    ax.set_ylabel("相对参考最优 MTOW 遗憾 (%) [中位数 + IQR]")
    ax.set_xlim(1, 40)
    ax.set_ylim(0, 43)
    ax.legend(loc="upper right", frameon=True, framealpha=0.92, ncol=1)

    # Panel C: Cold-start Zoom (B = 6..15, ALL 50 trajectories mean curve + markers)
    ax = axes[1, 0]
    xs_z = np.arange(6, 16)
    for anm in arms:
        st = ARM_STYLE[anm]
        sm = bench["summary_by_split"]["all"][anm]
        mn = np.array(sm["regret_curve_mean_pct"])[5:15]
        ax.plot(xs_z, mn, label=st["label"], color=st["color"], ls=st["ls"], lw=st["lw"], marker=st["marker"], markersize=5.2, zorder=st["zorder"])
    ax.set_title("(c) 冷启动破冰期局部放大 ($B = 6 \\rightarrow 15$，全 50 配对轨迹均值)")
    ax.set_xlabel("累计评估次数 $B$（冷启动区间）")
    ax.set_ylabel("平均简单遗憾 (%)")
    ax.set_xticks(xs_z)
    ax.set_xlim(5.8, 15.3)
    ax.legend(loc="lower left", frameon=True, framealpha=0.94, ncol=2, fontsize=8.4)

    # Panel D: B=40 AUC Comparison (ID vs OOD) + Clean Non-Overlapping Stats Box in Upper-Right
    ax = axes[1, 1]
    order_arms = ["MSCA_v2_Adapted", "Standard_cEI", "RGPE_Transfer_cEI", "TuRBO_Constrained", "Unconditioned_FSAF", "DE_Constrained", "Random_Sobol"]
    short_labels = ["MSCA 2.0\n(本文)", "Standard\ncEI", "RGPE\ncEI", "TuRBO", "Uncond.\nFSAF", "DE", "Random\nSobol"]
    y_pos = np.arange(len(order_arms))
    h = 0.36
    auc_id = [bench["summary_by_split"]["test_id"][a]["auc_mean"] * 100.0 for a in order_arms]
    auc_ood = [bench["summary_by_split"]["test_ood"][a]["auc_mean"] * 100.0 for a in order_arms]
    ax.barh(y_pos - h / 2, auc_id, height=h, color="#2B6CB0", alpha=0.88, label="Test_ID 平均 AUC (%)")
    ax.barh(y_pos + h / 2, auc_ood, height=h, color="#DD6B20", alpha=0.88, label="Test_OOD 平均 AUC (%)")
    max_x = max(max(auc_id), max(auc_ood)) * 1.48
    for i in range(len(order_arms)):
        ax.text(auc_id[i] + 0.35, y_pos[i] - h / 2, f"{auc_id[i]:.2f}%", va="center", fontsize=8.4, color="#1A365D")
        ax.text(auc_ood[i] + 0.35, y_pos[i] + h / 2, f"{auc_ood[i]:.2f}%", va="center", fontsize=8.4, color="#7B341E")

    p_cei = bench["paired_msca_vs_baselines"]["all"]["Standard_cEI"]
    ax.text(
        0.98, 0.96,
        f"MSCA 2.0 vs Standard cEI (全 50 轨迹)\n"
        f"W/T/L = {p_cei['W']}/{p_cei['T']}/{p_cei['L']}\n"
        f"$\\Delta$MTOW = {p_cei['mtow_rel_diff_pct']:+.2f}% CI {p_cei['mtow_ci95_pct']}\n"
        f"$\\Delta$AUC = {p_cei['auc_diff_pct']:+.2f}% CI {p_cei['auc_ci95_pct']}\n"
        f"评估加速 = {p_cei['eval_speedup_x']:.2f}× (省 {p_cei['evals_saved_mean']:.1f} 步)",
        transform=ax.transAxes, ha="right", va="top", fontsize=8.2,
        bbox=dict(boxstyle="round,pad=0.38", facecolor="#FFF5F5", edgecolor="#D62728", alpha=0.95),
    )
    ax.set_yticks(y_pos)
    ax.set_yticklabels(short_labels)
    ax.invert_yaxis()
    ax.set_xlim(0, max_x)
    ax.set_xlabel("Anytime 累积平均遗憾 AUC (%) [越低越好]")
    ax.set_title("(d) 7 臂全过程 AUC 对比（ID vs OOD）与相对 cEI 配对统计")
    ax.legend(loc="upper right", bbox_to_anchor=(0.98, 0.58), frameon=True, framealpha=0.94, ncol=1, fontsize=8.4)

    fig.suptitle("宽速域 Ma 1.2–4.0 7 臂等预算 ($B=40, n_0=6$) Anytime 收敛与多种子鲁棒性对比", fontsize=13.5, fontweight="bold")
    _save_fig(fig, "fig07_p2_convergence_id_ood")

    rows = []
    for sp in ("test_id", "test_ood", "all"):
        for anm in arms:
            sm = bench["summary_by_split"][sp][anm]
            rows.append(dict(
                split=sp, arm=anm, hits_b40=sm["hits_b40"], n_ep=sm["n_episodes"],
                ttff_mean=sm["ttff_mean_pen"], auc_mean_pct=round(sm["auc_mean"] * 100.0, 3),
                b40_rel_gap_mean_pct=sm["b40_rel_gap_mean_pct"],
                b40_rel_gap_median_pct=sm["b40_rel_gap_median_pct"],
                b40_rel_gap_iqr_pct=sm["b40_rel_gap_iqr_pct"],
                b40_rel_gap_worst_pct=sm["b40_rel_gap_worst_pct"],
                l0_legal_rate=sm["l0_legal_rate_mean"],
            ))
    pd.DataFrame(rows).to_csv(FIG_DIR / "fig07_source_convergence.csv", index=False)


# ---------------------------------------------------------------------------
# fig08: Engineering Feasibility, Safety, TTFF & L0 Legality Rate
# ---------------------------------------------------------------------------
def make_fig08(bench: dict[str, Any]):
    order_arms = ["MSCA_v2_Adapted", "Standard_cEI", "RGPE_Transfer_cEI", "TuRBO_Constrained", "Unconditioned_FSAF", "DE_Constrained", "Random_Sobol"]
    short_labels = ["MSCA 2.0", "Std cEI", "RGPE", "TuRBO", "U-FSAF", "DE", "Random"]

    fig, axes = plt.subplots(2, 2, figsize=(15.4, 10.6), constrained_layout=True)

    # Panel A: TTFF Comparison (ID vs OOD) + zero-feas rate badge
    ax = axes[0, 0]
    x = np.arange(len(order_arms))
    w = 0.36
    t_id = [bench["summary_by_split"]["test_id"][a]["ttff_mean_pen"] for a in order_arms]
    t_ood = [bench["summary_by_split"]["test_ood"][a]["ttff_mean_pen"] for a in order_arms]
    ax.bar(x - w / 2, t_id, width=w, color="#2B6CB0", alpha=0.88, label="Test_ID 平均 TTFF")
    ax.bar(x + w / 2, t_ood, width=w, color="#DD6B20", alpha=0.88, label="Test_OOD 平均 TTFF")
    ymax = max(max(t_id), max(t_ood)) * 1.28
    for i, a in enumerate(order_arms):
        zf = bench["summary_by_split"]["all"][a]["zero_feas_rate"] * 100.0
        ax.text(x[i] - w / 2, t_id[i] + 0.3, f"{t_id[i]:.1f}", ha="center", va="bottom", fontsize=8.2)
        ax.text(x[i] + w / 2, t_ood[i] + 0.3, f"{t_ood[i]:.1f}", ha="center", va="bottom", fontsize=8.2)
        if zf > 0.0:
            ax.text(x[i], max(t_id[i], t_ood[i]) + 1.9, f"零可行:{zf:.0f}%", ha="center", fontsize=7.8, color="#C53030", fontweight="bold")
    ax.set_xticks(x)
    ax.set_xticklabels(short_labels)
    ax.set_ylim(0, ymax)
    ax.set_ylabel("首次命中全约束可行解步数 TTFF [越低越好]")
    ax.set_title("(a) 首次可行解步数 TTFF 对比（ID vs OOD，标注零可行回合占比）")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92)

    # Panel B: Max violation v(x) decay curve zoomed cleanly on active BO phase t = 6..40
    ax = axes[0, 1]
    xs_bo = np.arange(6, bench["budget"] + 1)
    for anm in order_arms:
        st = ARM_STYLE[anm]
        vc = np.array(bench["summary_by_split"]["all"][anm]["viol_curve_mean"])[5:]
        ax.plot(xs_bo, vc, label=st["label"], color=st["color"], ls=st["ls"], lw=st["lw"], zorder=st["zorder"])
    ax.axhline(0.0, color="#222222", lw=0.8)
    ax.set_xlim(6, 40)
    ax.set_ylim(-0.002, 0.082)
    ax.set_xlabel("累计评估次数 $B$（共享初始 $n_0=6$ 后的主动搜索阶段）")
    ax.set_ylabel("当前最优最小违约度 $v(x)$ [全 50 轨迹均值]")
    ax.set_title("(b) 不可行解最大违约度 $v(x)$ 主动优化阶段 ($B=6\\rightarrow 40$) 衰减轨迹")
    ax.legend(loc="upper right", frameon=True, framealpha=0.92, ncol=1)

    # Panel C: Stacked Effective Compute Utilization on Proposed Points (t=7..40)
    ax = axes[1, 0]
    feas_pct = np.array([bench["summary_by_split"]["all"][a]["feas_rate_prop_mean"] * 100.0 for a in order_arms])
    l0_pct = np.array([bench["summary_by_split"]["all"][a]["l0_legal_rate_mean"] * 100.0 for a in order_arms])
    l0_infeas_pct = np.maximum(0.0, l0_pct - feas_pct)
    l0_fail_pct = np.maximum(0.0, 100.0 - l0_pct)

    ax.bar(x, feas_pct, width=0.58, color="#2F855A", label="全约束可行解 (Feasible)")
    ax.bar(x, l0_infeas_pct, width=0.58, bottom=feas_pct, color="#ED8936", label="L0 合法但物理/任务不可行")
    ax.bar(x, l0_fail_pct, width=0.58, bottom=feas_pct + l0_infeas_pct, color="#E53E3E", alpha=0.82, label="L0 几何畸变失效 (L0_FAIL)")
    for i in range(len(order_arms)):
        ax.text(x[i], l0_pct[i] + 1.4, f"L0:{l0_pct[i]:.1f}%", ha="center", va="bottom", fontsize=8.2, fontweight="bold", color="#222222")
        if feas_pct[i] >= 12.0:
            ax.text(x[i], feas_pct[i] / 2.0, f"{feas_pct[i]:.1f}%", ha="center", va="center", fontsize=8.2, color="white", fontweight="bold")
    ax.set_xticks(x)
    ax.set_xticklabels(short_labels)
    ax.set_ylim(0, 118)
    ax.set_ylabel("提出候选点占比 (%) [$t = 7..40$]")
    ax.set_title("(c) 提出候选点 L0 几何合法率与有效算力利用率堆叠图")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.0), ncol=3, frameon=True, framealpha=0.94, fontsize=8.2)

    # Panel D: Cumulative Feasible Hit Rate across Budget Nodes
    ax = axes[1, 1]
    bnodes = [5, 10, 15, 20, 30, 40]
    for anm in order_arms:
        st = ARM_STYLE[anm]
        hr = [bench["summary_by_split"]["all"][anm]["nodes"][str(b)]["hit_rate"] * 100.0 for b in bnodes]
        ax.plot(bnodes, hr, label=st["label"], color=st["color"], ls=st["ls"], lw=st["lw"], marker=st["marker"], markersize=5.5, zorder=st["zorder"])
    ax.set_xticks(bnodes)
    ax.set_ylim(32, 106)
    ax.set_xlabel("评估预算节点 $B$")
    ax.set_ylabel("全约束可行解回合命中率 (%)")
    ax.set_title("(d) 分段预算节点全约束可行解命中率演化（全 50 轨迹）")
    ax.legend(loc="lower right", frameon=True, framealpha=0.92, ncol=2, fontsize=8.2)

    fig.suptitle("工程安全、约束避坑能力与 18D L0 几何有效算力利用率审计", fontsize=13.5, fontweight="bold")
    _save_fig(fig, "fig08_p2_feasibility_safety_ttff")

    rows = []
    for a in order_arms:
        s_all = bench["summary_by_split"]["all"][a]
        s_id = bench["summary_by_split"]["test_id"][a]
        s_ood = bench["summary_by_split"]["test_ood"][a]
        rows.append(dict(
            arm=a, ttff_id=s_id["ttff_mean_pen"], ttff_ood=s_ood["ttff_mean_pen"], ttff_all=s_all["ttff_mean_pen"],
            zero_feas_rate=s_all["zero_feas_rate"], feas_rate_prop=s_all["feas_rate_prop_mean"],
            l0_legal_rate=s_all["l0_legal_rate_mean"], b40_min_viol=s_all["b40_min_viol_mean"],
        ))
    pd.DataFrame(rows).to_csv(FIG_DIR / "fig08_source_safety.csv", index=False)


# ---------------------------------------------------------------------------
# fig09: Cross-Speed Transfer Radius & 5 Controlled Ablations
# ---------------------------------------------------------------------------
def make_fig09(bench: dict[str, Any], ablat: dict[str, Any]):
    fig, axes = plt.subplots(2, 2, figsize=(15.8, 11.0), constrained_layout=True)

    # Panel A: Mach / Transfer Distance vs Net Improvement over Standard_cEI
    ax = axes[0, 0]
    pt = bench["per_task_breakdown"]
    ax.axvspan(1.15, 1.45, color="#FED7D7", alpha=0.45, label="低超跨声速 OOD 外推区")
    ax.axvspan(1.45, 3.45, color="#E6FFFA", alpha=0.55, label="核心宽速域 ID 插值区 (train_48)")
    ax.axvspan(3.45, 4.12, color="#FEEBC8", alpha=0.45, label="近高超乘波 OOD 外推区")
    ax.axhline(0.0, color="#333333", ls="--", lw=1.0)

    machs = [r["M_cr"] for r in pt]
    auc_gain = [-r["msca_vs_cei"]["auc_diff_pct"] for r in pt]
    mtow_gain = [-(r["msca_vs_cei"]["mtow_rel_diff_pct"] or 0.0) for r in pt]
    ax.scatter(machs, auc_gain, s=85, color="#D62728", marker="o", zorder=6, label="Anytime AUC 净降低 (%) [+为正迁移]")
    ax.scatter(machs, mtow_gain, s=75, color="#1F77B4", marker="^", zorder=5, label="$B=40$ MTOW 净降低 (%) [+为正迁移]")
    ord_i = np.argsort(machs)
    ax.plot([machs[i] for i in ord_i], [auc_gain[i] for i in ord_i], color="#D62728", alpha=0.55, lw=1.4, zorder=4)

    # Hand-tuned non-overlapping label offsets for all 10 tasks
    offsets = {
        "OOD_M125_ShortField": (26, 10),
        "OOD_M135_HeavyPay":   (28, -14),
        "ID_M160_LongRange":   (0, -14),
        "ID_M200_Baseline":    (-4, 10),
        "ID_M200_ShortField":  (0, -14),
        "ID_M220_HeavyLong":   (42, -3),
        "ID_M280_MidRange":    (0, -14),
        "ID_M320_HighFast":    (0, 10),
        "OOD_M380_HeavyFast":  (-14, 10),
        "OOD_M400_Extreme":    (-24, 10),
    }
    for idx_t, r in enumerate(pt):
        m = r["M_cr"]
        yg = auc_gain[idx_t]
        short_id = r["task_id"].replace("OOD_", "").replace("ID_", "")
        dx, dy = offsets.get(r["task_id"], (0, 8))
        ax.annotate(short_id, (m, yg), xytext=(dx, dy), textcoords="offset points",
                    ha="center", fontsize=7.6, color="#222222", fontweight="bold" if r["split"] == "test_ood" else "normal")
    ax.set_xlim(1.15, 4.12)
    ax.set_ylim(-11.5, 12.2)
    ax.set_xlabel("目标任务巡航马赫数 $M_{\\mathrm{cr}}$（核心训练区间 $[1.45, 3.45]$）")
    ax.set_ylabel("相对 Standard cEI 净提升 (%) [+ 为正迁移]")
    ax.set_title("(a) 跨速域迁移半径（正迁移覆盖 Ma 1.25–3.80）与 Ma 4.00 负迁移边界")
    ax.legend(loc="lower left", frameon=True, framealpha=0.93, ncol=2, fontsize=7.8)

    # Panel B: Ablation 1 (MAML K) & Ablation 2 (NoAnneal vs Anneal vs HybridSwitch) — clean negative bars!
    ax = axes[0, 1]
    ab12_arms = [
        ("MSCA_v2_Adapted",   "MSCA 2.0\n(胜出K=0)"),
        ("MSCA_v2_K1",        "MSCA\nK=1"),
        ("MSCA_v2_K3",        "MSCA\nK=3"),
        ("MSCA_v2_K5",        "MSCA\nK=5"),
        ("Pretrain_FT_K3",    "Pretrain\nFT K=3"),
        ("MSCA_NoAnneal",     "NoAnneal\n(无退火)"),
        ("MSCA_HybridSwitch", "Hybrid\nSwitch"),
        ("Standard_cEI",      "Standard\ncEI"),
    ]
    g_all = {}
    for gname in ablat["groups"]:
        g_all.update(ablat["groups"][gname]["all"])
    g_all["MSCA_v2_Adapted"] = bench["summary_by_split"]["all"]["MSCA_v2_Adapted"]
    x = np.arange(len(ab12_arms))
    w = 0.36
    aucs = [g_all[a]["auc_mean"] * 100.0 for a, _ in ab12_arms]
    gaps = [g_all[a]["b40_rel_gap_mean_pct"] or 0.0 for a, _ in ab12_arms]
    ax.bar(x - w / 2, aucs, width=w, color="#C53030", alpha=0.86, label="全过程 AUC (%) [越低越好]")
    ax.bar(x + w / 2, gaps, width=w, color="#2B6CB0", alpha=0.86, label="$B=40$ 相对参考最优差距 (%) [<0 超越 Sobol 最优]")
    ax.axhline(0.0, color="#222222", lw=1.0)
    for i in range(len(ab12_arms)):
        ax.text(x[i] - w / 2, aucs[i] + 0.25, f"{aucs[i]:.1f}", ha="center", va="bottom", fontsize=7.8)
        if gaps[i] >= 0:
            ax.text(x[i] + w / 2, gaps[i] + 0.25, f"+{gaps[i]:.1f}", ha="center", va="bottom", fontsize=7.8, color="#1A365D")
        else:
            ax.text(x[i] + w / 2, gaps[i] - 0.30, f"{gaps[i]:.1f}", ha="center", va="top", fontsize=7.8, color="#1A365D", fontweight="bold")
    ax.axvline(4.5, color="#888888", ls="--", lw=1.0)
    ax.set_xticks(x)
    ax.set_xticklabels([lb for _, lb in ab12_arms], fontsize=8.3)
    ax.set_ylim(min(gaps) - 2.1, max(aucs) * 1.24)
    ax.set_ylabel("遗憾 / 相对参考最优差距 (%)")
    ax.set_title("(b) 消融 1 (MAML 适应步数 $K$) 与 消融 2 (退火 vs 无退火 vs 硬切换)")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92, fontsize=8.2)

    # Panel C: Ablation 3 — Physical Task Encoding (ID vs OOD)
    ax = axes[1, 0]
    ab3_arms = [
        ("MSCA_v2_Adapted", "完整 $\\phi_{\\mathrm{phys}}(\\tau)$\n(10D 物理编码)"),
        ("MSCA_RawTau4D",   "仅 4D 原始 $\\tau$\n(无相似性特征)"),
        ("MSCA_ConstTask",  "ConstTask\n(常量零任务)"),
        ("MSCA_ShufTask",   "ShufTask\n(错配任务向量)"),
        ("Standard_cEI",    "Standard cEI\n(单任务基线)"),
    ]
    x3 = np.arange(len(ab3_arms))
    id3 = [ablat["groups"]["ablation3_task_encoding"]["test_id"][a]["auc_mean"] * 100.0 for a, _ in ab3_arms]
    ood3 = [ablat["groups"]["ablation3_task_encoding"]["test_ood"][a]["auc_mean"] * 100.0 for a, _ in ab3_arms]
    ax.bar(x3 - w / 2, id3, width=w, color="#2B6CB0", alpha=0.88, label="Test_ID 平均 AUC (%)")
    ax.bar(x3 + w / 2, ood3, width=w, color="#DD6B20", alpha=0.88, label="Test_OOD 平均 AUC (%)")
    for i in range(len(ab3_arms)):
        ax.text(x3[i] - w / 2, id3[i] + 0.20, f"{id3[i]:.2f}%", ha="center", va="bottom", fontsize=8.2)
        ax.text(x3[i] + w / 2, ood3[i] + 0.20, f"{ood3[i]:.2f}%", ha="center", va="bottom", fontsize=8.2)
    ax.set_xticks(x3)
    ax.set_xticklabels([lb for _, lb in ab3_arms], fontsize=8.7)
    ax.set_ylim(0, max(max(id3), max(ood3)) * 1.24)
    ax.set_ylabel("Anytime 平均遗憾 AUC (%) [越低越好]")
    ax.set_title("(c) 消融 3：宽速域物理任务编码 $\\phi_{\\mathrm{phys}}(\\tau)$ 对 ID/OOD 迁移的净贡献")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92)

    # Panel D: Ablation 4 — 4-Class Physical Constraint Breakdown vs ScalarFeas (clean negative bars!)
    ax = axes[1, 1]
    ab4_arms = [
        ("MSCA_v2_Adapted",    "MSCA 2.0\n(4类物理约束头)"),
        ("MSCA_ScalarFeas",    "MSCA ScalarFeas\n(单标量可行概率)"),
        ("Unconditioned_FSAF", "Uncond. FSAF\n(无$\\tau$ + 无约束分解)"),
        ("Standard_cEI",       "Standard cEI\n(单任务解析基线)"),
    ]
    x4 = np.arange(len(ab4_arms))
    w3 = 0.25
    auc4 = [ablat["groups"]["ablation4_constraints"]["all"][a]["auc_mean"] * 100.0 for a, _ in ab4_arms]
    gap4 = [ablat["groups"]["ablation4_constraints"]["all"][a]["b40_rel_gap_mean_pct"] or 0.0 for a, _ in ab4_arms]
    ttff4 = [ablat["groups"]["ablation4_constraints"]["all"][a]["ttff_mean_pen"] for a, _ in ab4_arms]
    ax.bar(x4 - w3, auc4, width=w3, color="#C53030", alpha=0.88, label="全过程 AUC (%)")
    ax.bar(x4,      gap4, width=w3, color="#2B6CB0", alpha=0.88, label="$B=40$ 相对差距 (%)")
    ax.bar(x4 + w3, ttff4, width=w3, color="#38A169", alpha=0.88, label="平均 TTFF (步)")
    ax.axhline(0.0, color="#222222", lw=1.0)
    for i in range(len(ab4_arms)):
        ax.text(x4[i] - w3, auc4[i] + 0.25, f"{auc4[i]:.1f}", ha="center", va="bottom", fontsize=8.2)
        if gap4[i] >= 0:
            ax.text(x4[i], gap4[i] + 0.25, f"+{gap4[i]:.1f}", ha="center", va="bottom", fontsize=8.2, color="#1A365D")
        else:
            ax.text(x4[i], gap4[i] - 0.30, f"{gap4[i]:.1f}", ha="center", va="top", fontsize=8.2, color="#1A365D", fontweight="bold")
        ax.text(x4[i] + w3, ttff4[i] + 0.25, f"{ttff4[i]:.1f}", ha="center", va="bottom", fontsize=8.2)
    ax.set_xticks(x4)
    ax.set_xticklabels([lb for _, lb in ab4_arms], fontsize=8.7)
    ax.set_ylim(min(gap4) - 2.3, max(max(auc4), max(ttff4)) * 1.24)
    ax.set_ylabel("指标数值（越低越好）")
    ax.set_title("(d) 消融 4：4 项结构化物理约束分解 ($g_1$–$g_4$) vs 单标量可行率")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92, ncol=3, fontsize=8.2)

    fig.suptitle("宽速域跨任务迁移边界与 4 组控制变量结构消融审计", fontsize=13.5, fontweight="bold")
    _save_fig(fig, "fig09_p2_transfer_radius_and_ablations")

    (FIG_DIR / "fig09_source_transfer_ablations.json").write_text(
        json.dumps(dict(per_task=pt, paired_vs_msca=ablat["paired_vs_msca_v2"]), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# fig10: Sampling Behavior & Aerodynamic Physics Interpretability
# ---------------------------------------------------------------------------
def make_fig10(phys: dict[str, Any]):
    fig, axes = plt.subplots(2, 2, figsize=(15.6, 10.8), constrained_layout=True)

    f10 = phys["first10_samples"]
    low_tasks = ["OOD_M125_ShortField", "ID_M160_LongRange"]
    hi_tasks = ["OOD_M380_HeavyFast", "OOD_M400_Extreme"]
    vars_info = [
        ("sweep_in_deg", "内翼后掠角\nsweep_in (°)", 64.0, 79.0),
        ("half_span_m",  "半展长\nhalf_span (m)",   20.0, 30.0),
        ("d_shock_deg",  "激波裕度\nd_shock (°)",    2.5, 12.0),
        ("wing_tc",      "翼型厚度\nwing_tc",        0.030, 0.055),
        ("i_tail_deg",   "V尾安装角\ni_tail (°)",   -6.0,  2.0),
    ]

    def _pool_norm(arm_nm: str, tlist: list[str], col: str, lo: float, hi: float):
        vals = [v for tid in tlist for v in f10.get(arm_nm, {}).get(tid, {}).get(col, [])]
        arr = np.asarray(vals, dtype=np.float64)
        return (arr - lo) / (hi - lo), arr

    # Panel A: MSCA 2.0 First-10-Step Sampling Shift
    ax = axes[0, 0]
    x = np.arange(len(vars_info))
    w = 0.34
    lo_m_means, lo_m_ses, hi_m_means, hi_m_ses = [], [], [], []
    lo_raw_m, hi_raw_m = [], []
    for col, _, lo, hi in vars_info:
        n_lo, r_lo = _pool_norm("MSCA_v2_Adapted", low_tasks, col, lo, hi)
        n_hi, r_hi = _pool_norm("MSCA_v2_Adapted", hi_tasks, col, lo, hi)
        lo_m_means.append(float(np.mean(n_lo)))
        lo_m_ses.append(float(np.std(n_lo) / math.sqrt(max(len(n_lo), 1))) * 1.96)
        hi_m_means.append(float(np.mean(n_hi)))
        hi_m_ses.append(float(np.std(n_hi) / math.sqrt(max(len(n_hi), 1))) * 1.96)
        lo_raw_m.append(float(np.mean(r_lo)))
        hi_raw_m.append(float(np.mean(r_hi)))
    ax.bar(x - w / 2, lo_m_means, width=w, yerr=lo_m_ses, capsize=3, color="#2B6CB0", alpha=0.88, label="低超任务 (Ma 1.25 / 1.60)")
    ax.bar(x + w / 2, hi_m_means, width=w, yerr=hi_m_ses, capsize=3, color="#D62728", alpha=0.88, label="近高超任务 (Ma 3.80 / 4.00)")
    for i in range(len(vars_info)):
        fmt = "{:.3f}" if vars_info[i][0] == "wing_tc" else "{:.1f}"
        ax.text(x[i] - w / 2, lo_m_means[i] + lo_m_ses[i] + 0.025, fmt.format(lo_raw_m[i]), ha="center", va="bottom", fontsize=8.0, color="#1A365D")
        ax.text(x[i] + w / 2, hi_m_means[i] + hi_m_ses[i] + 0.025, fmt.format(hi_raw_m[i]), ha="center", va="bottom", fontsize=8.0, color="#9B2C2C")
    ax.set_xticks(x)
    ax.set_xticklabels([v[1] for v in vars_info], fontsize=8.8)
    ax.set_ylim(0, 1.15)
    ax.set_ylabel("归一化设计变量位置 [0, 1]（附物理均值 ± 95%CI）")
    ax.set_title("(a) MSCA 2.0 前 10 步采样分布偏移（自动“看马赫数下菜”）")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92)

    # Panel B: Standard cEI First-10-Step Sampling Shift
    ax = axes[0, 1]
    lo_c_means, lo_c_ses, hi_c_means, hi_c_ses = [], [], [], []
    lo_raw_c, hi_raw_c = [], []
    for col, _, lo, hi in vars_info:
        n_lo, r_lo = _pool_norm("Standard_cEI", low_tasks, col, lo, hi)
        n_hi, r_hi = _pool_norm("Standard_cEI", hi_tasks, col, lo, hi)
        lo_c_means.append(float(np.mean(n_lo)))
        lo_c_ses.append(float(np.std(n_lo) / math.sqrt(max(len(n_lo), 1))) * 1.96)
        hi_c_means.append(float(np.mean(n_hi)))
        hi_c_ses.append(float(np.std(n_hi) / math.sqrt(max(len(n_hi), 1))) * 1.96)
        lo_raw_c.append(float(np.mean(r_lo)))
        hi_raw_c.append(float(np.mean(r_hi)))
    ax.bar(x - w / 2, lo_c_means, width=w, yerr=lo_c_ses, capsize=3, color="#63B3ED", alpha=0.88, label="低超任务 (Ma 1.25 / 1.60)")
    ax.bar(x + w / 2, hi_c_means, width=w, yerr=hi_c_ses, capsize=3, color="#FC8181", alpha=0.88, label="近高超任务 (Ma 3.80 / 4.00)")
    for i in range(len(vars_info)):
        fmt = "{:.3f}" if vars_info[i][0] == "wing_tc" else "{:.1f}"
        ax.text(x[i] - w / 2, lo_c_means[i] + lo_c_ses[i] + 0.025, fmt.format(lo_raw_c[i]), ha="center", va="bottom", fontsize=8.0, color="#2A4365")
        ax.text(x[i] + w / 2, hi_c_means[i] + hi_c_ses[i] + 0.025, fmt.format(hi_raw_c[i]), ha="center", va="bottom", fontsize=8.0, color="#742A2A")
    ax.set_xticks(x)
    ax.set_xticklabels([v[1] for v in vars_info], fontsize=8.8)
    ax.set_ylim(0, 1.15)
    ax.set_ylabel("归一化设计变量位置 [0, 1]（附物理均值 ± 95%CI）")
    ax.set_title("(b) 对照：Standard cEI 前 10 步采样分布（缺乏先验，速域分化弱）")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92)

    # Panel C: Annealing Gate lambda_theta(t) Evolution Across Contrasting Tasks
    ax = axes[1, 0]
    task_styles = [
        ("ID_M200_Baseline",   "ID_M200_Baseline (宽可行域基准)",    "#1F77B4", "-"),
        ("ID_M200_ShortField", "ID_M200_ShortField ($g_3$ 起降主导)", "#2CA02C", "--"),
        ("ID_M220_HeavyLong",  "ID_M220_HeavyLong (极紧 $g_1$ 油箱)", "#9467BD", "-."),
        ("OOD_M125_ShortField","OOD_M125_ShortField (低超外推)",     "#FF7F0E", ":"),
        ("OOD_M380_HeavyFast", "OOD_M380_HeavyFast (近高超外推)",    "#D62728", "-"),
    ]
    pt_tr = phys.get("per_task_traces_anneal") or phys["per_task_traces"]
    for tid, lb, col, ls in task_styles:
        if tid in pt_tr:
            rows = pt_tr[tid]
            st_x = [r["step"] for r in rows]
            lam_y = [r["lambda_mean"] for r in rows]
            ax.plot(st_x, lam_y, label=lb, color=col, ls=ls, lw=2.1)
    ax.axhline(1.0, color="#777777", ls="--", lw=1.1, label="MSCA_NoAnneal (恒定 $\\lambda=1.0$)")
    ax.axvline(18, color="#AAAAAA", ls=":", lw=1.0)
    ax.annotate(
        "退火启动区\n($s > s_{\\mathrm{start}}$ 且可行域饱和)",
        xy=(29, 0.72), xytext=(15.5, 0.56),
        arrowprops=dict(arrowstyle="->", color="#555555", lw=1.2),
        fontsize=8.4, color="#333333",
        bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor="#CCCCCC", alpha=0.92),
    )
    ax.set_xlim(7, 40)
    ax.set_ylim(0.0, 1.08)
    ax.set_xlabel("优化评估步数 $t$")
    ax.set_ylabel("预算退火门控值 $\\lambda_\\theta(t) \\in [0, 1]$")
    ax.set_title("(c) MSCA 2.0 自适应预算退火门控 $\\lambda_\\theta(t)$ 随任务难度分化演化")
    ax.legend(loc="lower left", frameon=True, framealpha=0.94, fontsize=8.1)

    # Panel D: Structured Modulation Weights (w_EI, w_EVR, gamma_1..4) Evolution
    ax = axes[1, 1]
    tr_all = (phys.get("weight_traces_anneal") or phys["weight_traces_msca_v2"])["all"]
    st_x = [r["step"] for r in tr_all]
    W = np.array([r["w_mean"] for r in tr_all])
    w_specs = [
        (0, "$w_{\\mathrm{EI}}$ (主目标开发)",   "#1F77B4", "-"),
        (2, "$w_{\\mathrm{EVR}}$ (违约压降)",    "#FF7F0E", "--"),
        (3, "$\\gamma_1$ (油箱/航程 $g_1$)",     "#D62728", "-"),
        (4, "$\\gamma_2$ (静稳/配平 $g_2$)",     "#2CA02C", "-"),
        (5, "$\\gamma_3$ (起降场长 $g_3$)",      "#9467BD", "-."),
        (6, "$\\gamma_4$ (L0几何门控 $g_4$)",    "#8C564B", ":"),
    ]
    for wi, lb, col, ls in w_specs:
        ax.plot(st_x, W[:, wi], label=lb, color=col, ls=ls, lw=2.0)
    ax.axhline(1.0, color="#222222", ls="--", lw=1.0, alpha=0.75, label="解析 cEI 基准 (=1.0)")
    ax.set_xlim(7, 40)
    ax.set_ylim(0.40, 1.05)
    ax.set_xlabel("优化评估步数 $t$")
    ax.set_ylabel("结构化采集调制权重均值")
    ax.set_title("(d) MSCA 2.0 调制权重 ($w_{\\mathrm{EI}}, w_{\\mathrm{EVR}}, \\gamma_1$–$\\gamma_4$) 全周期演化与后期归中")
    ax.legend(loc="lower right", frameon=True, framealpha=0.94, ncol=2, fontsize=8.2)

    fig.suptitle("MSCA 2.0 采集行为学、宽速域“看马赫下菜”物理先验与退火权重演化机理", fontsize=13.5, fontweight="bold")
    _save_fig(fig, "fig10_p2_physics_sampling_interpretability")
    (FIG_DIR / "fig10_source_physics_interp.json").write_text(
        json.dumps(dict(
            msca_first10_low_raw={v[0]: round(r, 4) for v, r in zip(vars_info, lo_raw_m)},
            msca_first10_high_raw={v[0]: round(r, 4) for v, r in zip(vars_info, hi_raw_m)},
            cei_first10_low_raw={v[0]: round(r, 4) for v, r in zip(vars_info, lo_raw_c)},
            cei_first10_high_raw={v[0]: round(r, 4) for v, r in zip(vars_info, hi_raw_c)},
            weight_traces_all=tr_all,
        ), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# fig11: Compute Scaling & Offline-Online Break-Even Analysis
# ---------------------------------------------------------------------------
def make_fig11(comp: dict[str, Any]):
    fig, axes = plt.subplots(1, 2, figsize=(14.6, 5.8), constrained_layout=True)

    # Panel A: Per-step CPU Decision Latency vs N_src
    ax = axes[0]
    sc = comp["decision_latency_scaling"]
    ns = np.array([r["N_src"] for r in sc])
    cei_m = np.array([r["Standard_cEI_ms"] for r in sc])
    cei_s = np.array([r["Standard_cEI_std_ms"] for r in sc])
    msca_m = np.array([r["MSCA_v2_ms"] for r in sc])
    msca_s = np.array([r["MSCA_v2_std_ms"] for r in sc])
    rgpe_m = np.array([r["RGPE_ms"] for r in sc])
    rgpe_s = np.array([r["RGPE_std_ms"] for r in sc])

    ax.errorbar(ns, rgpe_m, yerr=rgpe_s, marker="^", lw=2.2, capsize=4, color="#2CA02C", label="RGPE Transfer cEI [$O(N_{\\mathrm{src}})$]")
    ax.errorbar(ns, msca_m, yerr=msca_s, marker="o", lw=2.2, capsize=4, color="#D62728", label="MSCA 2.0 Adapted [$O(1)$]")
    ax.errorbar(ns, cei_m,  yerr=cei_s,  marker="s", lw=2.0, capsize=4, color="#1F77B4", ls="--", label="Standard cEI [$O(1)$]")
    for i in range(len(ns)):
        ax.text(ns[i], rgpe_m[i] + rgpe_s[i] + 5.0, f"{rgpe_m[i]:.1f} ms", ha="center", va="bottom", fontsize=8.5, color="#1E6B1E")
        ax.text(ns[i], msca_m[i] + msca_s[i] + 5.0, f"{msca_m[i]:.1f} ms", ha="center", va="bottom", fontsize=8.3, color="#9B2C2C")
    ax.set_xticks(ns)
    ax.set_xlabel("源任务数量 $N_{\\mathrm{src}}$")
    ax.set_ylabel("单步采集决策 CPU 耗时 (ms / step)")
    ax.set_ylim(0, max(rgpe_m + rgpe_s) * 1.24)
    ax.set_title("(a) 单步采集决策 CPU 耗时随源任务数扩展曲线（单线程实测）")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92)

    # Panel B: Cumulative Core-Hours vs Number of New Design Tasks K
    ax = axes[1]
    c_off = float(comp["C_off_total_core_h"])
    be_nom = comp["breakeven_vs_cEI_all_nominal"]
    be_lo = comp["breakeven_vs_cEI_all_low"]
    be_hi = comp["breakeven_vs_cEI_all_high"]
    be_12 = comp["breakeven_vs_cEI_full12case"]

    k_star_nom = be_nom["K_star_tasks"]
    max_k = int(max(60, min(140, (k_star_nom * 2.1) if k_star_nom else 80)))
    K = np.arange(0, max_k + 1)

    eval_nom = float(comp["online_eval_core_h_nominal"])
    c_cei_per_task = 40.0 * eval_nom
    c_msca_per_task = (40.0 - be_nom["evals_saved_per_task"]) * eval_nom
    c_msca_lo_band = (40.0 - be_nom["evals_saved_per_task"]) * float(comp["online_eval_core_h_band"][0])
    c_msca_hi_band = (40.0 - be_nom["evals_saved_per_task"]) * float(comp["online_eval_core_h_band"][1])

    cum_cei = K * c_cei_per_task
    cum_msca = c_off + K * c_msca_per_task

    ax.plot(K, cum_cei, color="#1F77B4", ls="--", lw=2.3, label=f"从零优化 Standard cEI ({c_cei_per_task:.1f} core·h/任务)")
    ax.plot(K, cum_msca, color="#D62728", ls="-", lw=2.5, label=f"MSCA 2.0 (离线 {c_off:.1f} + {c_msca_per_task:.1f} core·h/任务)")
    ax.fill_between(K, c_off + K * c_msca_lo_band, c_off + K * c_msca_hi_band, color="#D62728", alpha=0.12, label="在线单次 0.25–0.30 core·h 灵敏度带")

    if k_star_nom is not None and k_star_nom <= max_k:
        y_star = k_star_nom * c_cei_per_task
        ax.scatter([k_star_nom], [y_star], s=110, color="#D62728", edgecolor="black", zorder=10)
        ax.axvline(k_star_nom, color="#D62728", ls=":", lw=1.2)
        ax.annotate(
            f"盈亏平衡点 $K^* = {k_star_nom:.1f}$ 任务\n"
            f"(单任务省 {be_nom['evals_saved_per_task']:.1f} 次 SU2 = {be_nom['c_save_core_h_per_task']:.2f} core·h)\n"
            f"[0.25–0.30 区间: $K^* = {be_hi['K_star_tasks']:.1f}$–${be_lo['K_star_tasks']:.1f}$]\n"
            f"[12 工况全扫口径: $K^* = {be_12['K_star_tasks']:.1f}$ 任务]",
            xy=(k_star_nom, y_star),
            xytext=(min(max_k * 0.48, k_star_nom + 8), y_star * 0.42),
            arrowprops=dict(arrowstyle="->", color="#D62728", lw=1.4),
            fontsize=8.3,
            bbox=dict(boxstyle="round,pad=0.35", facecolor="#FFF5F5", edgecolor="#D62728", alpha=0.95),
        )
    ax.set_xlim(0, max_k)
    ax.set_ylim(bottom=0)
    ax.set_xlabel("新设计任务累计数量 $K$")
    ax.set_ylabel("系统累计总核时 (core·h)")
    ax.set_title("(b) 离线建库 (107.4 core·h) + 在线求解总核时盈亏平衡曲线")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92, fontsize=8.4)

    fig.suptitle("系统工程算力复杂度扩展与“元学习 vs 从零优化”盈亏平衡分析", fontsize=13.5, fontweight="bold")
    _save_fig(fig, "fig11_p2_compute_breakeven_analysis")
    (FIG_DIR / "fig11_source_compute_breakeven.json").write_text(json.dumps(comp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# fig12: 18D Broad-Speed Surrogate 5-Fold Cross-Validation Fidelity Audit
# ---------------------------------------------------------------------------
def make_fig12(cv: dict[str, Any]):
    df_aero = pd.read_csv(VAL_DIR / "p2_surrogate_cv_aero_scatter.csv")
    df_coup = pd.read_csv(VAL_DIR / "p2_surrogate_cv_coupled_scatter.csv")

    fig, axes = plt.subplots(2, 2, figsize=(15.4, 10.6), constrained_layout=True)

    # Panel A: CL 5-fold OOF Scatter across all 6 Machs
    ax = axes[0, 0]
    machs = sorted(df_aero["mach"].unique())
    cmap = plt.cm.viridis(np.linspace(0.08, 0.92, len(machs)))
    for m, col in zip(machs, cmap):
        sub = df_aero[np.isclose(df_aero["mach"], m)]
        ax.scatter(sub["CL_true"], sub["CL_pred"], s=14, alpha=0.62, color=col, label=f"Ma {m:.2f}")
    lo_cl, hi_cl = df_aero["CL_true"].min(), df_aero["CL_true"].max()
    ax.plot([lo_cl, hi_cl], [lo_cl, hi_cl], "k--", lw=1.2, label="理想 $y = x$")
    ax.set_xlabel("真实半模 SU2 升力系数 $C_L$")
    ax.set_ylabel("5 折 OOF 代理预测 $C_L$")
    ax.set_title(f"(a) 全宽速域 1,884 算例 $C_L$ 5 折交叉验证回归 (均值 $R^2 = {cv['mean_aero_R2']['CL']:.4f}$)")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92, ncol=2, fontsize=8.3, markerscale=1.4)

    # Panel B: Per-Mach 5-Fold R2 for CL, CD_pressure, CMy
    ax = axes[0, 1]
    m_keys = list(cv["per_mach_aero"].keys())
    x = np.arange(len(m_keys))
    w = 0.25
    r2_cl = [cv["per_mach_aero"][mk]["CL"]["R2"] for mk in m_keys]
    r2_cd = [cv["per_mach_aero"][mk]["CD_pressure"]["R2"] for mk in m_keys]
    r2_cm = [cv["per_mach_aero"][mk]["CMy"]["R2"] for mk in m_keys]
    ax.bar(x - w, r2_cl, width=w, color="#1F77B4", alpha=0.88, label=f"$C_L$ (均值 {cv['mean_aero_R2']['CL']:.3f})")
    ax.bar(x,     r2_cd, width=w, color="#D62728", alpha=0.88, label=f"$C_{{D,p}}$ (均值 {cv['mean_aero_R2']['CD_pressure']:.3f})")
    ax.bar(x + w, r2_cm, width=w, color="#2CA02C", alpha=0.88, label=f"$C_{{My}}$ (均值 {cv['mean_aero_R2']['CMy']:.3f})")
    for i in range(len(m_keys)):
        ax.text(x[i] - w, r2_cl[i] + 0.008, f"{r2_cl[i]:.2f}", ha="center", va="bottom", fontsize=7.2)
        ax.text(x[i],     r2_cd[i] + 0.008, f"{r2_cd[i]:.2f}", ha="center", va="bottom", fontsize=7.2)
        ax.text(x[i] + w, r2_cm[i] + 0.008, f"{r2_cm[i]:.2f}", ha="center", va="bottom", fontsize=7.2)
    ax.axhline(0.90, color="#666666", ls=":", lw=1.0)
    ax.set_xticks(x)
    ax.set_xticklabels([f"Ma {mk}" for mk in m_keys])
    ax.set_ylim(0.75, 1.07)
    ax.set_ylabel("5 折交叉验证决定系数 $R^2$")
    ax.set_title("(b) 逐马赫 ARD Matérn-5/2 代理气动保真度 ($C_L$ / $C_{D,p}$ / $C_{My}$)")
    ax.legend(loc="lower right", frameon=True, framealpha=0.92)

    # Panel C: Coupled Mission MTOW OOF vs Real SU2 Scatter
    ax = axes[1, 0]
    tids = list(cv["coupled_mission_audit"].keys())
    tcols = ["#E53E3E", "#DD6B20", "#2B6CB0", "#38A169", "#805AD5"]
    for tid, col in zip(tids, tcols):
        sub = df_coup[df_coup["task_id"] == tid]
        r2_m = cv["coupled_mission_audit"][tid]["MTOW_R2"]
        rho_m = cv["coupled_mission_audit"][tid]["MTOW_spearman_all"]
        ax.scatter(sub["MTOW_true_t"], sub["MTOW_pred_t"], s=16, alpha=0.60, color=col,
                   label=f"{tid.replace('OOD_', '').replace('ID_', '')} ($R^2$={r2_m:.2f}, $\\rho$={rho_m:.2f})")
    lo_m = min(df_coup["MTOW_true_t"].min(), df_coup["MTOW_pred_t"].min())
    hi_m = max(df_coup["MTOW_true_t"].max(), df_coup["MTOW_pred_t"].max())
    ax.plot([lo_m, hi_m], [lo_m, hi_m], "k--", lw=1.2)
    ax.set_xlabel("真 SU2 + 精确 mission_tlar 起飞总重 MTOW (t)")
    ax.set_ylabel("5 折 OOF 代理 + 精确 mission_tlar 预测 MTOW (t)")
    ax.set_title(f"(c) 物理耦合后 MTOW 5 折保真度 (均值 $R^2 = {cv['mean_coupled_R2']['MTOW']:.3f}, \\rho = {cv['mean_coupled_R2']['MTOW_spearman_all']:.3f}$)")
    ax.legend(loc="upper left", frameon=True, framealpha=0.92, fontsize=8.0, markerscale=1.4)

    # Panel D: Structured Quantitative Audit Table Card (wider first column, zero overflow!)
    ax = axes[1, 1]
    ax.axis("off")
    col_labels = ["代表任务 (Ma)", "MTOW $R^2$", "RMSE(t)", "全排序 $\\rho$", "SM MAE", "TOFL $R^2$", "可行分类"]
    short_names = {
        "OOD_M125_ShortField": "M125 ShortField",
        "ID_M160_LongRange":   "M160 LongRange",
        "ID_M200_Baseline":    "M200 Baseline",
        "ID_M280_MidRange":    "M280 MidRange",
        "OOD_M380_HeavyFast":  "M380 HeavyFast",
    }
    cell_text = []
    for tid in tids:
        d = cv["coupled_mission_audit"][tid]
        cell_text.append([
            short_names.get(tid, tid),
            f"{d['MTOW_R2']:.3f}",
            f"{d['MTOW_RMSE_t']:.1f}",
            f"{d['MTOW_spearman_all']:.3f}",
            f"{d['SM_MAE_pct']:.2f}%",
            f"{d['TOFL_R2']:.3f}",
            f"{d['feas_classification_acc']*100:.1f}%",
        ])
    cell_text.append([
        "5 任务均值",
        f"{cv['mean_coupled_R2']['MTOW']:.3f}",
        f"{np.mean([cv['coupled_mission_audit'][t]['MTOW_RMSE_t'] for t in tids]):.1f}",
        f"{cv['mean_coupled_R2']['MTOW_spearman_all']:.3f}",
        f"{np.mean([cv['coupled_mission_audit'][t]['SM_MAE_pct'] for t in tids]):.2f}%",
        f"{cv['mean_coupled_R2']['TOFL']:.3f}",
        f"{np.mean([cv['coupled_mission_audit'][t]['feas_classification_acc'] for t in tids])*100:.1f}%",
    ])
    col_widths = [0.24, 0.13, 0.12, 0.13, 0.12, 0.13, 0.13]
    tbl = ax.table(cellText=cell_text, colLabels=col_labels, colWidths=col_widths, loc="center", cellLoc="center")
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(8.9)
    tbl.scale(1.0, 2.05)
    for (r, c), cell in tbl.get_celld().items():
        if r == 0:
            cell.set_facecolor("#2B6CB0")
            cell.set_text_props(color="white", fontweight="bold")
        elif r == len(cell_text):
            cell.set_facecolor("#EDF2F7")
            cell.set_text_props(fontweight="bold")
        else:
            cell.set_facecolor("#FFFFFF" if r % 2 == 1 else "#F7FAFC")
    ax.set_title("(d) 物理混合代理模型 5 折耦合保真度定量审计表（157 构型严格 OOF）", pad=12)

    fig.suptitle("18D 宽速域物理-代理混合练习场 5 折交叉验证保真度审计", fontsize=13.5, fontweight="bold")
    _save_fig(fig, "fig12_p2_surrogate_cv_audit")

    rows = [dict(task_id=tid, **cv["coupled_mission_audit"][tid]) for tid in tids]
    pd.DataFrame(rows).to_csv(FIG_DIR / "fig12_source_cv_summary.csv", index=False)


def main():
    print("=== Generating BroadSpeed-P2 Publication Figures (fig07 - fig12) ===", flush=True)
    cv = json.loads((VAL_DIR / "p2_surrogate_cv_audit.json").read_text(encoding="utf-8"))
    bench = json.loads((VAL_DIR / "p2_benchmark_results.json").read_text(encoding="utf-8"))
    ablat = json.loads((VAL_DIR / "p2_ablations_results.json").read_text(encoding="utf-8"))
    phys = json.loads((VAL_DIR / "p2_physics_traces.json").read_text(encoding="utf-8"))
    comp = json.loads((VAL_DIR / "p2_compute_breakeven.json").read_text(encoding="utf-8"))

    make_fig07(bench)
    make_fig08(bench)
    make_fig09(bench, ablat)
    make_fig10(phys)
    make_fig11(comp)
    make_fig12(cv)
    print("All 6 Phase 2 figures + source data generated successfully!", flush=True)


if __name__ == "__main__":
    main()
