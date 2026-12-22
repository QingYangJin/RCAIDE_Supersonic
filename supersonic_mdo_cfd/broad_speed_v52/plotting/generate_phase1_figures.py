"""Task 1.5: Publication-Grade High-Resolution (>= 300 dpi) Figure Suite for BroadSpeed-P1.

Generates all 6 mandatory figures (PNG 300 dpi + vector PDF + plotting source CSV/JSON) under
supersonic_mdo_cfd/broad_speed_v52/plotting/figures/:
  - fig01_grid_independence_broad_speed.{png,pdf}
  - fig02_source160_aero_envelope_audit.{png,pdf}
  - fig03_cross_task_transfer_and_constraints.{png,pdf}
  - fig04_design_var_physics_sensitivity.{png,pdf}
  - fig05_rcaide_full_mission_profiles.{png,pdf}
  - fig06_compute_cost_breakdown.{png,pdf}

Each figure gracefully checks for its input JSON/Parquet and writes both figure files and
reproducible plotting source tables. Zero hardcoded filesystem paths.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

import argparse
import json
from pathlib import Path
import sys
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# Configure crisp CJK + sans-serif fallback fonts & publication rcParams
plt.rcParams.update({
    "font.sans-serif": ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"],
    "axes.unicode_minus": False,
    "figure.dpi": 300,
    "savefig.dpi": 300,
    "axes.titlesize": 10.5,
    "axes.labelsize": 9.5,
    "xtick.labelsize": 8.5,
    "ytick.labelsize": 8.5,
    "legend.fontsize": 8.0,
    "axes.grid": True,
    "grid.alpha": 0.25,
})


def _save_fig(fig: plt.Figure, out_stem: Path) -> dict[str, str]:
    out_stem.parent.mkdir(parents=True, exist_ok=True)
    png_p = out_stem.with_suffix(".png")
    pdf_p = out_stem.with_suffix(".pdf")
    fig.savefig(png_p, dpi=300, bbox_inches="tight")
    fig.savefig(pdf_p, bbox_inches="tight")
    plt.close(fig)
    return {"png": str(png_p), "pdf": str(pdf_p)}


def plot_fig01_grid_independence(task11_json: Path, out_dir: Path) -> dict[str, Any]:
    """fig01: Grid independence relative errors across 5 Machs, residual histories, & warm-start speedup."""
    doc = json.loads(task11_json.read_text(encoding="utf-8"))
    fig, axes = plt.subplots(1, 3, figsize=(15.0, 4.6), dpi=300)

    # Panel A: Max |Delta(L/D_tot)| & |Delta(CL)| vs finest grid across Mach
    ax = axes[0]
    fine_tag = doc["finest_reference"]
    colors = {"lc_0.60": "#d95f02", "lc_0.45": "#1b9e77", "lc_0.35": "#7570b3"}
    src_rows = []
    for tag, rows in doc["relative_errors_vs_finest"].items():
        if tag == fine_tag or not rows:
            continue
        df_r = pd.DataFrame(rows)
        grp = df_r.groupby("mach")[["LD_tot_err_pct", "CL_err_pct", "CDp_err_pct"]].max().reset_index()
        ax.plot(grp["mach"], grp["LD_tot_err_pct"], "o-", color=colors.get(tag, "#1f77b4"),
                linewidth=2.0, label=f"{tag} |ΔL/D_tot| (%)")
        ax.plot(grp["mach"], grp["CL_err_pct"], "s--", color=colors.get(tag, "#1f77b4"),
                linewidth=1.3, alpha=0.7, label=f"{tag} |ΔCL| (%)")
        for _, r in grp.iterrows():
            src_rows.append({"grid": tag, **r.to_dict()})
    ax.axhline(2.0, color="#c0392b", linestyle=":", linewidth=1.4, label="2.0% 工程验收红线")
    ymax_a = max([r["LD_tot_err_pct"] for r in src_rows] + [r["CL_err_pct"] for r in src_rows] + [3.0])
    ax.set_ylim(0.0, ymax_a * 1.28)
    ax.set_xlabel("马赫数 Ma")
    ax.set_ylabel(f"相对细网格 ({fine_tag}) 最大误差 (%)")
    ax.set_title("(a) 宽速域网格无关性相对误差")
    ax.legend(loc="upper right", fontsize=7.2, framealpha=0.92, ncol=1)

    # Panel B: Residual convergence histories on production/medium grid across 5 Machs
    ax = axes[1]
    rec_tag = f"lc_{doc['recommended_lc_prod_m']:.2f}"
    if rec_tag not in doc["grids"]:
        rec_tag = list(doc["grids"].keys())[0]
    m_palette = plt.cm.viridis(np.linspace(0.08, 0.92, 5))
    seen_m = []
    for c in doc["grids"][rec_tag]["cases"]:
        if c["mach"] in seen_m or not c.get("history_rms"):
            continue
        seen_m.append(c["mach"])
        ci = len(seen_m) - 1
        hist = c["history_rms"]
        ax.plot(np.arange(1, len(hist) + 1), hist, color=m_palette[ci % 5], linewidth=1.8,
                label=f"Ma={c['mach']:.2f}, α={c['aoa_deg']:.0f}°")
    ax.set_xlabel("SU2 迭代步 (Iteration)")
    ax.set_ylabel("残差 log10(RMS)")
    ax.set_title(f"(b) 生产网格 ({rec_tag}) 宽速域残差收敛")
    ax.legend(loc="upper right", fontsize=7.5)

    # Panel C: Cold-Start vs Warm-Start wall time for second AoA
    ax = axes[2]
    wc = doc.get("warm_vs_cold_benchmark", {}).get("second_aoa_cases", [])
    if wc:
        df_wc = pd.DataFrame(wc)
        x = np.arange(len(df_wc))
        w = 0.36
        ax.bar(x - w / 2, df_wc["cold_elapsed_s"], width=w, color="#7f8c8d", label="冷启动 (Cold)")
        ax.bar(x + w / 2, df_wc["warm_elapsed_s"], width=w, color="#27ae60", label="热启动 (RESTART_SOL)")
        ymax_c = float(max(df_wc["cold_elapsed_s"].max(), df_wc["warm_elapsed_s"].max()))
        ax.set_ylim(0.0, ymax_c * 1.32)
        for i, r in df_wc.iterrows():
            ax.text(
                i + w / 2,
                r["warm_elapsed_s"] + ymax_c * 0.025,
                f"{r['speedup']:.2f}x",
                ha="center",
                va="bottom",
                fontsize=7.8,
                fontweight="bold",
                color="#1e8449",
            )
        ax.set_xticks(x)
        ax.set_xticklabels([f"Ma {m:.2f}\n(α={a:.0f}°)" for m, a in zip(df_wc["mach"], df_wc["aoa_deg"])])
        ax.set_ylabel("单算例挂钟耗时 (s)")
        ax.set_title(f"(c) 同马赫跨攻角热启动提速 (lc={doc['warm_vs_cold_benchmark']['lc_m']:.2f} m)")
        ax.legend(loc="upper left", framealpha=0.92)

    fig.suptitle("BroadSpeed v5.2 半模 SU2 网格无关性与宽速域求解鲁棒性验证", fontsize=11.5, y=1.02)
    plt.tight_layout()
    paths = _save_fig(fig, out_dir / "fig01_grid_independence_broad_speed")
    pd.DataFrame(src_rows).to_csv(out_dir / "fig01_source_data.csv", index=False)
    return paths


def plot_fig02_source160_envelope(parquet_path: Path, audit_json: Path, out_dir: Path) -> dict[str, Any]:
    """fig02: 160-design aero envelope (L/D_tot, CL, CMy) across Mach + convergence rate & runtime audit."""
    df = pd.read_parquet(parquet_path)
    audit = json.loads(audit_json.read_text(encoding="utf-8"))
    df_ok = df[df["case_status"] == "OK"].copy()

    fig, axes = plt.subplots(2, 2, figsize=(13.5, 8.6), dpi=300)
    machs = sorted(df_ok["mach"].unique())

    # Panel A: L/D_tot distribution across Mach (high AoA / cruise-like) + v5.2 baseline highlight
    ax = axes[0, 0]
    data_ld = [df_ok[(df_ok["mach"] == m)]["LD_total"].dropna().values for m in machs]
    bp = ax.boxplot(data_ld, positions=np.arange(len(machs)), widths=0.52, patch_artist=True,
                    boxprops=dict(facecolor="#aed6f1", alpha=0.8), medianprops=dict(color="#1b4f72", linewidth=1.8))
    base_df = df_ok[df_ok["design_id"] == "BS160_000"].groupby("mach")["LD_total"].max()
    base_y = [base_df.get(m, np.nan) for m in machs]
    ax.plot(np.arange(len(machs)), base_y, "D-", color="#c0392b", linewidth=2.0, markersize=5.5, label="v5.2 基准构型")
    ax.set_xticks(np.arange(len(machs)))
    ax.set_xticklabels([f"{m:.2f}" for m in machs])
    ax.set_xlabel("马赫数 Ma")
    ax.set_ylabel("总升阻比 (L/D)_tot")
    ax.set_title("(a) 160 构型宽速域总升阻比包络分布")
    ax.legend(loc="upper right")

    # Panel B: CMy distribution across Mach
    ax = axes[0, 1]
    data_cm = [df_ok[df_ok["mach"] == m]["CMy"].dropna().values for m in machs]
    ax.boxplot(data_cm, positions=np.arange(len(machs)), widths=0.52, patch_artist=True,
               boxprops=dict(facecolor="#f9e79f", alpha=0.85), medianprops=dict(color="#7d6608", linewidth=1.8))
    ax.axhline(0.0, color="black", linestyle=":", linewidth=1.0)
    ax.set_xticks(np.arange(len(machs)))
    ax.set_xticklabels([f"{m:.2f}" for m in machs])
    ax.set_xlabel("马赫数 Ma")
    ax.set_ylabel("俯仰力矩系数 CMy (绕 X_ref=44.82 m)")
    ax.set_title("(b) 宽速域俯仰力矩系数分布")

    # Panel C: Per-Mach strict convergence pass rate & fallback count
    ax = axes[1, 0]
    bm = audit["by_mach"]
    m_keys = sorted(bm.keys(), key=lambda x: float(x))
    rates = [bm[k]["pass_rate"] * 100.0 for k in m_keys]
    x = np.arange(len(m_keys))
    bars = ax.bar(x, rates, color="#2ecc71", width=0.55, edgecolor="#1e8449")
    for b, r in zip(bars, rates):
        ax.text(b.get_x() + b.get_width() / 2, r + 0.8, f"{r:.1f}%", ha="center", va="bottom", fontsize=8.0)
    ax.axhline(95.0, color="#c0392b", linestyle="--", linewidth=1.2, label="95% 门禁线")
    ax.set_ylim(0, 108)
    ax.set_xticks(x)
    ax.set_xticklabels([f"Ma {k}" for k in m_keys])
    ax.set_ylabel("SU2 严格收敛通过率 (%)")
    ax.set_title(
        f"(c) 分马赫收敛率审计 (已划网 {audit['n_designs_all_ok']}/{audit['n_designs']} 构型, "
        f"SU2 收敛率 {audit['strict_convergence_rate']*100:.1f}%)"
    )
    ax.legend(loc="lower right")

    # Panel D: Single-case wall time histogram + final RMS residual inset summary
    ax = axes[1, 1]
    el = df_ok["elapsed_s"].dropna().values
    ax.hist(el, bins=28, color="#5499c7", edgecolor="white", alpha=0.9)
    ax.axvline(float(np.median(el)), color="#c0392b", linestyle="--", linewidth=1.6,
               label=f"中位数 {np.median(el):.1f} s (均值 {np.mean(el):.1f} s)")
    ax.set_xlabel("单工况 SU2 挂钟耗时 (s)")
    ax.set_ylabel("算例频次")
    ax.set_title("(d) 单算例 SU2 求解耗时分布")
    ax.legend(loc="upper right")

    fig.suptitle("BroadSpeed-P1: 160 构型 × 12 工况真实半模 SU2 气动包络与收敛质量审计", fontsize=11.5, y=1.01)
    plt.tight_layout()
    paths = _save_fig(fig, out_dir / "fig02_source160_aero_envelope_audit")
    df_ok.groupby(["mach", "aoa_deg"])[["CL", "CD_total", "LD_total", "CMy", "elapsed_s"]].describe().to_csv(
        out_dir / "fig02_source_summary.csv"
    )
    return paths


def plot_fig03_cross_task_transfer(diff_json: Path, out_dir: Path) -> dict[str, Any]:
    """fig03: Cross-task transfer infeasible/degradation heatmaps & per-task active constraint stack."""
    doc = json.loads(diff_json.read_text(encoding="utf-8"))
    tids = doc["task_ids"]
    short_lbl = [t.replace("BS_", "") for t in tids]
    ct = doc["cross_task_transfer"]

    fig, axes = plt.subplots(1, 3, figsize=(17.5, 5.4), dpi=300)

    # Panel A: Top-3 transfer infeasible rate heatmap
    ax = axes[0]
    mat_inf = np.array([[np.nan if v is None else v * 100.0 for v in row] for row in ct["top3_infeas_matrix"]])
    im1 = ax.imshow(mat_inf, cmap="YlOrRd", vmin=0, vmax=100, aspect="auto")
    ax.set_xticks(np.arange(len(short_lbl)))
    ax.set_yticks(np.arange(len(short_lbl)))
    ax.set_xticklabels(short_lbl, rotation=45, ha="right", fontsize=7.0)
    ax.set_yticklabels(short_lbl, fontsize=7.0)
    ax.set_xlabel("目标任务 j")
    ax.set_ylabel("源任务 i (Top-3 最优)")
    ax.set_title(f"(a) 跨任务迁移不可行率 (%)\nTop-1 不可行率={ct['top1_infeasible_rate']*100:.1f}%")
    plt.colorbar(im1, ax=ax, fraction=0.046, pad=0.04)

    # Panel B: Top-1 MTOW degradation (%) heatmap
    ax = axes[1]
    mat_deg = np.array([[np.nan if v is None else v for v in row] for row in ct["top1_deg_pct_matrix"]])
    vmax = float(np.nanpercentile(mat_deg, 95)) if np.any(np.isfinite(mat_deg)) else 20.0
    im2 = ax.imshow(mat_deg, cmap="PuBu", vmin=0, vmax=max(vmax, 5.0), aspect="auto")
    ax.set_xticks(np.arange(len(short_lbl)))
    ax.set_yticks(np.arange(len(short_lbl)))
    ax.set_xticklabels(short_lbl, rotation=45, ha="right", fontsize=7.0)
    ax.set_yticklabels(short_lbl, fontsize=7.0)
    ax.set_xlabel("目标任务 j")
    ax.set_ylabel("源任务 i (Top-1 最优)")
    ax.set_title("(b) 可行迁移 MTOW 劣化 (%) [空白=不可行]")
    plt.colorbar(im2, ax=ax, fraction=0.046, pad=0.04)

    # Panel C: Per-task feasibility rate & dominant active constraint stacked bar
    ax = axes[2]
    pts = doc["per_task_summary"]
    x = np.arange(len(tids))
    feas_pct = [pts[t]["feasible_rate"] * 100.0 for t in tids]
    c_keys = ("g1_tank_range", "g2_stability_trim", "g3_tofl_vapp", "g4_l0_geometry")
    c_colors = {"feasible": "#27ae60", "g1_tank_range": "#e67e22", "g2_stability_trim": "#8e44ad",
                "g3_tofl_vapp": "#e74c3c", "g4_l0_geometry": "#7f8c8d"}
    c_labels = {"feasible": "全约束可行", "g1_tank_range": "g1: 航程/油箱", "g2_stability_trim": "g2: 静稳定/配平",
                "g3_tofl_vapp": "g3: 起降TOFL/Vapp", "g4_l0_geometry": "g4: L0几何"}

    bottom = np.zeros(len(tids))
    ax.bar(x, feas_pct, bottom=bottom, color=c_colors["feasible"], label=c_labels["feasible"], width=0.65)
    bottom += np.array(feas_pct)
    for ck in c_keys:
        vals = [pts[t]["dominant_infeasible_counts"].get(ck, 0) / max(pts[t]["n_status_ok"], 1) * 100.0 for t in tids]
        ax.bar(x, vals, bottom=bottom, color=c_colors[ck], label=c_labels[ck], width=0.65)
        bottom += np.array(vals)
    ax.set_xticks(x)
    ax.set_xticklabels(short_lbl, rotation=45, ha="right", fontsize=7.0)
    ax.set_ylabel("已收敛构型占比 (%)")
    ax.set_ylim(0, 126)
    ax.set_title("(c) 分任务可行率与主导激活约束分布")
    ax.legend(loc="upper center", ncol=2, fontsize=7.0, framealpha=0.94)

    fig.suptitle("BroadSpeed-P1: 宽速域 (Ma 1.25–4.00) 跨任务分化度与约束瓶颈切换体检", fontsize=11.5, y=1.02)
    plt.tight_layout()
    paths = _save_fig(fig, out_dir / "fig03_cross_task_transfer_and_constraints")
    (out_dir / "fig03_source_summary.json").write_text(
        json.dumps({"task_ids": tids, "cross_task_transfer": ct}, indent=2), encoding="utf-8"
    )
    return paths


def plot_fig04_physics_sensitivity(diff_json: Path, out_dir: Path) -> dict[str, Any]:
    """fig04: 18D design variable Spearman sensitivity heatmap across 3 speed regimes + optimal drift."""
    doc = json.loads(diff_json.read_text(encoding="utf-8"))
    key_vars = [
        "sweep_in_deg", "sweep_out_deg", "half_span_m", "wing_tc",
        "M_des_fb", "d_shock_deg", "dH_upper_m", "x_root_m",
        "tip_droop_deg", "i_tail_deg", "tail_cant_deg", "wing_camber",
    ]
    regimes = [("low_sup_M125", "低超\nMa 1.25"), ("mid_sup_M220", "中超\nMa 2.20"), ("hyp_sup_M380", "近高超\nMa 3.80")]
    sens = doc.get("regime_18d_sensitivity", {})

    fig, axes = plt.subplots(1, 2, figsize=(15.0, 5.8), dpi=300, gridspec_kw={"width_ratios": [1.42, 1.0]})

    # Panel A: Spearman correlation heatmap (rows=key_vars, cols=regime x metric)
    ax = axes[0]
    col_labels = []
    mat_cols = []
    for rk, rtitle in regimes:
        if rk not in sens:
            continue
        for mk, mshort in (("LD_cr", "L/D"), ("MTOW_kg", "MTOW"), ("SM", "SM")):
            col_labels.append(f"{rtitle}\n{mshort}")
            mat_cols.append([sens[rk].get(mk, {}).get(v, 0.0) for v in key_vars])
    if mat_cols:
        mat = np.array(mat_cols).T  # [n_vars, n_cols]
        im = ax.imshow(mat, cmap="RdBu_r", vmin=-0.85, vmax=0.85, aspect="auto")
        ax.set_xticks(np.arange(len(col_labels)))
        ax.set_yticks(np.arange(len(key_vars)))
        ax.set_xticklabels(col_labels, fontsize=7.2)
        ax.set_yticklabels(key_vars, fontsize=8.2)
        for i in range(mat.shape[0]):
            for j in range(mat.shape[1]):
                ax.text(j, i, f"{mat[i, j]:+.2f}", ha="center", va="center", fontsize=6.6,
                        color=("white" if abs(mat[i, j]) > 0.45 else "black"))
        plt.colorbar(im, ax=ax, fraction=0.046, pad=0.03, label="Spearman 秩相关系数 ρ")
    ax.set_title("(a) 关键外形变量在低超/中超/近高超下的物理敏感性")

    # Panel B: Optimal airframe key parameter drift vs cruise Mach (grouped by distinct M_cr, normalized [0, 1])
    ax = axes[1]
    drift = doc.get("optimal_airframe_drift", {}).get("by_task", [])
    if drift:
        df_d = (
            pd.DataFrame([{"M_cr": r["M_cr"], **r["top3_mean_18d"]} for r in drift])
            .groupby("M_cr", as_index=False)
            .mean(numeric_only=True)
            .sort_values("M_cr")
        )
        track_vars = [
            ("sweep_in_deg", "内翼后掠 sweep_in (ρ=+0.79)", "#e74c3c", (64.0, 79.0)),
            ("x_root_m", "翼根位置 x_root (ρ=+0.83)", "#e67e22", (20.0, 34.0)),
            ("half_span_m", "半展长 half_span (ρ=-0.70)", "#2980b9", (20.0, 30.0)),
            ("wing_tc", "相对厚度 wing_tc (ρ=-0.64)", "#27ae60", (0.030, 0.055)),
            ("d_shock_deg", "激波裕度 d_shock (ρ=-0.88)", "#8e44ad", (2.5, 12.0)),
        ]
        for vn, lbl, col, (lo, hi) in track_vars:
            norm_v = (df_d[vn].values - lo) / (hi - lo)
            ax.plot(df_d["M_cr"].values, norm_v, "o-", color=col, linewidth=2.0, markersize=4.8, label=lbl)
        ax.set_xlabel("任务巡航马赫数 M_cr")
        ax.set_ylabel("Top-3 最优构型参数均值 (归一化 [0, 1])")
        ax.set_ylim(-0.04, 1.18)
        ax.set_title("(b) 最优外形物理参数随巡航马赫漂移轨迹")
        ax.legend(loc="upper right", fontsize=7.2, framealpha=0.92)

    fig.suptitle("BroadSpeed-P1: 18 维外形参数宽速域气动敏感性与最优构型物理漂移", fontsize=11.5, y=1.02)
    plt.tight_layout()
    paths = _save_fig(fig, out_dir / "fig04_design_var_physics_sensitivity")
    (out_dir / "fig04_source_sensitivity.json").write_text(json.dumps(sens, indent=2), encoding="utf-8")
    return paths


def plot_fig05_rcaide_profiles(task14_json: Path, out_dir: Path) -> dict[str, Any]:
    """fig05: RCAIDE full-mission profiles (Ma 2.0 & Ma 3.5) — altitude/Mach, mass, T/D balance & CG track."""
    doc = json.loads(task14_json.read_text(encoding="utf-8"))
    verifs = [v for v in doc.get("verifications", []) if v.get("status") == "OK"]
    fig, axes = plt.subplots(2, 2, figsize=(13.8, 8.4), dpi=300)
    palette = ["#1f77b4", "#d62728", "#2ca02c"]

    for idx, v in enumerate(verifs):
        col = palette[idx % len(palette)]
        tr = v["trajectory"]
        t = np.asarray(tr["time_min"], dtype=float)
        lbl = f"{v['task']['task_id']} (Ma {v['task']['M_cr']:.1f}, R={v['task']['R_cr_km']:.0f}km)"

        # Panel A: Altitude & Mach vs time
        axes[0, 0].plot(t, tr["altitude_km"], color=col, linewidth=2.0, label=f"{lbl} 高度")
        axes[0, 1].plot(t, tr["mach"], color=col, linewidth=2.0, label=f"{lbl} Ma")
        # Panel C: Mass burn & CG trajectory
        axes[1, 0].plot(t, tr["mass_t"], color=col, linewidth=2.0, label=f"{lbl} 总重 (t)")
        axes[1, 1].plot(t, tr["x_cg_m"], color=col, linewidth=2.0, label=f"{lbl} CG (m)")

    axes[0, 0].set_ylabel("飞行高度 (km)")
    axes[0, 0].set_xlabel("任务时间 (min)")
    axes[0, 0].set_title("(a) RCAIDE 全剖面高度-时间轨迹")
    axes[0, 0].legend(fontsize=7.5)

    axes[0, 1].set_ylabel("飞行马赫数 Ma")
    axes[0, 1].set_xlabel("任务时间 (min)")
    axes[0, 1].set_title("(b) 全剖面马赫数加速与巡航曲线")
    axes[0, 1].legend(fontsize=7.5)

    axes[1, 0].set_ylabel("飞行器实时质量 (t)")
    axes[1, 0].set_xlabel("任务时间 (min)")
    axes[1, 0].set_title("(c) 全剖面燃油消耗与质量演化")
    axes[1, 0].legend(fontsize=7.5)

    axes[1, 1].set_ylabel("纵向重心位置 X_cg (m)")
    axes[1, 1].set_xlabel("任务时间 (min)")
    axes[1, 1].set_title("(d) 燃油配平与燃耗纵向重心移动轨迹")
    axes[1, 1].legend(fontsize=7.5)

    # Annotate quantitative comparison summary card
    card_lines = []
    for v in verifs:
        c = v["comparison"]
        rm = v["rcaide_mission"]
        card_lines.append(
            f"{v['task']['task_id']}: Fuel fast={c['fuel_fast_kg']/1000:.1f}t vs RCAIDE={c['fuel_rcaide_kg']/1000:.1f}t "
            f"({c['fuel_diff_pct']:+.1f}%) | TOFL_bal={rm['tofl_balanced_est_m']:.0f}m | LdgRoll={rm['landing_ground_roll_m']:.0f}m"
        )
    fig.suptitle("BroadSpeed v5.2 基准构型 Stage-2 RCAIDE 全任务剖面闭环验收\n" + " ;  ".join(card_lines), fontsize=10.0, y=1.03)
    plt.tight_layout()
    paths = _save_fig(fig, out_dir / "fig05_rcaide_full_mission_profiles")
    (out_dir / "fig05_source_comparison.json").write_text(
        json.dumps([{"task": v["task"], "comparison": v["comparison"], "rcaide_mission": v["rcaide_mission"]} for v in verifs], indent=2),
        encoding="utf-8",
    )
    return paths


def plot_fig06_compute_cost(audit_json: Path, out_dir: Path) -> dict[str, Any]:
    """fig06: End-to-end compute cost breakdown (L0, Boolean, Gmsh, per-Mach SU2 core-time & wall-time)."""
    audit = json.loads(audit_json.read_text(encoding="utf-8"))
    cc = audit["compute_cost"]
    n_d = max(int(audit["n_designs"]), 1)

    fig, axes = plt.subplots(1, 2, figsize=(13.2, 4.8), dpi=300)

    # Panel A: Per-design average core-seconds breakdown by pipeline stage
    ax = axes[0]
    stages = ["L0 几何门控", "Boolean 半模切割", "Gmsh 体网格", "SU2 12 工况求解"]
    core_per_d = [
        cc["l0_s"] / n_d,
        cc["boolean_s"] / n_d,
        cc["gmsh_core_s"] / n_d,
        cc["su2_core_s"] / n_d,
    ]
    colors = ["#95a5a6", "#3498db", "#9b59b6", "#e67e22"]
    bars = ax.barh(stages, core_per_d, color=colors)
    tot_cd = sum(core_per_d)
    max_cd = max(core_per_d) if core_per_d else 1.0
    ax.set_xlim(0.0, max_cd * 1.42)
    for b, val in zip(bars, core_per_d):
        ax.text(val + max_cd * 0.02, b.get_y() + b.get_height() / 2,
                f"{val:.1f} core·s ({val / max(tot_cd, 1e-6) * 100:.1f}%)", va="center", fontsize=8.2)
    ax.set_xlabel("单构型平均核时消耗 (core·s)")
    ax.set_title(f"(a) 单构型端到端算力拆解 (总计 {cc['total_core_hours']:.2f} core·h / {n_d} 构型)")

    # Panel B: Per-Mach mean SU2 wall time per case
    ax = axes[1]
    bm = audit["by_mach"]
    m_keys = sorted(bm.keys(), key=lambda x: float(x))
    mean_ws = [bm[k]["mean_elapsed_s"] for k in m_keys]
    x = np.arange(len(m_keys))
    bars2 = ax.bar(x, mean_ws, color="#2980b9", width=0.55)
    max_ws = max(mean_ws) if mean_ws else 1.0
    ax.set_ylim(0.0, max_ws * 1.18)
    for b, val in zip(bars2, mean_ws):
        ax.text(b.get_x() + b.get_width() / 2, val + max_ws * 0.02, f"{val:.1f}s", ha="center", va="bottom", fontsize=8.0)
    ax.set_xticks(x)
    ax.set_xticklabels([f"Ma {k}" for k in m_keys])
    ax.set_ylabel("单工况平均挂钟耗时 (s)")
    ax.set_title(f"(b) 各马赫 SU2 单工况平均耗时 (缓存命中 {cc['cache_hits']} 次)")

    fig.suptitle("BroadSpeed-P1: 端到端物理评估流水线计算成本与核时账本拆解", fontsize=11.5, y=1.02)
    plt.tight_layout()
    paths = _save_fig(fig, out_dir / "fig06_compute_cost_breakdown")
    (out_dir / "fig06_source_cost.json").write_text(json.dumps(cc, indent=2), encoding="utf-8")
    return paths


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate all 6 publication-grade figures for BroadSpeed Phase 1")
    base = Path(__file__).resolve().parent.parent
    ap.add_argument("--datasets-dir", type=Path, default=base / "datasets")
    ap.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parent / "figures")
    args = ap.parse_args()

    d = args.datasets_dir
    out = args.out_dir
    generated = {}

    if (d / "task11_grid_independence.json").is_file():
        generated["fig01"] = plot_fig01_grid_independence(d / "task11_grid_independence.json", out)
    if (d / "source_160_broad_speed.parquet").is_file() and (d / "dataset_audit.json").is_file():
        generated["fig02"] = plot_fig02_source160_envelope(d / "source_160_broad_speed.parquet", d / "dataset_audit.json", out)
        generated["fig06"] = plot_fig06_compute_cost(d / "dataset_audit.json", out)
    if (d / "task_differentiation_audit.json").is_file():
        generated["fig03"] = plot_fig03_cross_task_transfer(d / "task_differentiation_audit.json", out)
        generated["fig04"] = plot_fig04_physics_sensitivity(d / "task_differentiation_audit.json", out)
    if (d / "task14_rcaide_v52_verify.json").is_file():
        generated["fig05"] = plot_fig05_rcaide_profiles(d / "task14_rcaide_v52_verify.json", out)

    print("GENERATED FIGURES:", json.dumps(generated, indent=2))


if __name__ == "__main__":
    main()
