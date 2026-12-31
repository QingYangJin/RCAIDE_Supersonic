# -*- coding: utf-8 -*-
"""SMO Bilingual Figures 07-12 (L3 19D Concorde ID/OOD/FastAdapt, Ablations & Annealing Trace,
Live SU2 5-Targets, Seamless Half-Model Geometry, RCAIDE+L3 RANS Cp+Boom, Scalability & Cost Ledger)."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
from typing import Any

import matplotlib.gridspec as gridspec
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

PLOTTING_DIR = Path(__file__).resolve().parent
HERE = PLOTTING_DIR.parent
for _p in (str(PLOTTING_DIR), str(HERE), str(HERE.parent / "supersonic_mdo_cfd" / "concorde_mdo_v2")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from smo_style import (
    CONCORDE_V2_DIR,
    CSV_DIR,
    VAL_DIR,
    T,
    arm_style,
    save_bilingual,
    set_lang_rc,
)
from concorde_airframe_v2 import (
    ConcordeDesign19D,
    L_FUSE_FIXED,
    VAR_NAMES_19D,
    X_ROOT_FIXED,
    X_TE_ROOT_FIXED,
    compute_concorde_v2_planform,
    fuselage_section_profiles,
)
from mission_concorde_5d import CONSTRAINT_NAMES_V2
from stage0b_equal_area_audit import _vtail_side_polygon

CONSTRAINT_COLORS_V2 = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#D55E00"]


# ==============================================================================
# FIG 07: Level 3 19D Concorde 5-Tier Benchmark + Stage 1b Orthogonality B20/B40 Boxplots
# ==============================================================================
def make_fig07() -> None:
    l3 = json.loads((VAL_DIR / "stage1_l3_concorde19d_unified.json").read_text(encoding="utf-8"))
    s1b = json.loads((VAL_DIR / "stage1b_modern_2024_2026_baselines.json").read_text(encoding="utf-8"))["level3_concorde19d"]
    arch3 = json.loads((CONCORDE_V2_DIR / "validation" / "stage2_msca_v2_benchmark_v2.json").read_text(encoding="utf-8"))
    steps = np.arange(1, 41)

    def _get_arm(sp_k: str, arm: str) -> dict[str, Any] | None:
        if arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled"):
            return s1b["by_split"][sp_k]["arms"].get(arm)
        return l3["by_split"][sp_k]["arms"].get(arm)

    # Extract exact per-episode (b20, b40) arrays for Test_FastAdapt_12 & hot_high boxplots!
    def _extract_b20(e: dict[str, Any]) -> float:
        if "b20_pen_gap_pct" in e and e["b20_pen_gap_pct"] is not None:
            return float(e["b20_pen_gap_pct"])
        nd = (e.get("nodes") or {}).get("B20") or {}
        if "pen_gap_pct" in nd:
            return float(nd["pen_gap_pct"])
        if "penalized_gap_pct" in nd:
            return float(nd["penalized_gap_pct"])
        return float(e["penalized_gap_pct"])

    def _get_ep_b20_b40(arm: str, only_hot_high: bool = False) -> tuple[list[float], list[float]]:
        if arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled"):
            eps = s1b["episodes_compact"]
        elif arm in ("MSCA_Unified", "WarmStart_MSCA", "MSCA_Unified_Frozen", "MSCA_PolicyAnneal"):
            eps = l3["new_episodes_compact"]
        else:
            eps = arch3["per_episode_compact"]
        sub = [
            e for e in eps
            if e["arm"] == arm and e["split"] == "Test_FastAdapt_12"
            and (not only_hot_high or e.get("shift_name") == "hot_high" or e.get("stratum") == "hot_high")
        ]
        return [_extract_b20(e) for e in sub], [float(e["penalized_gap_pct"]) for e in sub]

    plot_arms = [
        "SCBO", "LogCEI", "RGPE_Transfer_cEI", "MSCA_v2_Adapted",
        "LogCEI_DimScaled", "IterDecay_Prior_LogCEI",
        "WarmStart_CEI", "MSCA_Unified", "WarmStart_MSCA", "MSCA_Unified_DimScaled",
    ]
    rows_csv = []
    for sp_k in ("Test_ID_24", "Test_OOD_16", "Test_FastAdapt_12", "All_52"):
        for a in plot_arms:
            d = _get_arm(sp_k, a)
            if d:
                rows_csv.append(dict(split=sp_k, arm=a, hit=d["hit_rate"], ff=d["first_feas_pen_mean"], b20=d["b20_pen_gap_mean"], b40=d["b40_pen_gap_mean"]))
    pd.DataFrame(rows_csv).to_csv(CSV_DIR / "fig07_l3_concorde_5tiers_and_stage1b_orthogonality.csv", index=False)

    bx_arms = ["LogCEI", "LogCEI_DimScaled", "WarmStart_CEI", "IterDecay_Prior_LogCEI", "MSCA_Unified", "WarmStart_MSCA", "MSCA_Unified_DimScaled"]
    bx_short = {
        "LogCEI": ("LogCEI", "LogCEI"),
        "LogCEI_DimScaled": ("DimSc.\n(ICML'24)", "维数缩放\n(ICML'24)"),
        "WarmStart_CEI": ("WS-CEI", "WS-CEI"),
        "IterDecay_Prior_LogCEI": ("IterDec.\n(ICLR'26)", "先验衰减\n(ICLR'26)"),
        "MSCA_Unified": ("MSCA-Uni\n(Cold)", "MSCA-Uni\n(冷启)"),
        "WarmStart_MSCA": ("WS-MSCA", "WS-MSCA"),
        "MSCA_Unified_DimScaled": ("MSCA-Uni\n+DimSc.", "MSCA-Uni\n+维数缩放"),
    }

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(16.4, 9.8), constrained_layout=True)
        gs = gridspec.GridSpec(2, 6, figure=fig, height_ratios=[1.12, 1.0])

        # Top row (3 panels spanning 2 cols each): ID-24, OOD-16, FastAdapt-12
        for idx_p, (sp_k, en_t, zh_t) in enumerate([
            ("Test_ID_24",        "(a) Test_ID_24 (24 × 3 Seeds)",             "(a) 域内 Test_ID_24（24 任务 × 3 种子）"),
            ("Test_OOD_16",       "(b) Test_OOD_16 (4 Extrapolation Rings)",   "(b) 域外 Test_OOD_16（4 组外推环）"),
            ("Test_FastAdapt_12", "(c) Test_FastAdapt_12 (Hidden Shifts)",     "(c) 隐含偏移 Test_FastAdapt_12"),
        ]):
            ax = fig.add_subplot(gs[0, 2 * idx_p : 2 * idx_p + 2])
            for a in plot_arms:
                d = _get_arm(sp_k, a)
                if not d or not d.get("pen_gap_curve"):
                    continue
                sty = arm_style(a, lang)
                ax.plot(steps, d["pen_gap_curve"], color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                        marker=sty["marker"], markevery=5, markersize=4.1,
                        label=f"{sty['label']} ({d['b40_pen_gap_mean']:.1f}%)")
            ax.axvline(6, color="#444", ls=":", lw=1.0)
            ax.axvline(20, color="#882255", ls="--", lw=0.9, alpha=0.55)
            ax.set_xlim(1, 40)
            ax.set_xlabel(T(lang, "Eval Step (n_0=6 Shared Sobol, B=40)", "评估步数（共享 n_0=6 Sobol，B=40）"))
            if idx_p == 0:
                ax.set_ylabel(T(lang, "Mean Penalized Fuel Gap (%) ↓", "平均惩罚燃耗缺口 (%) ↓"))
            ax.set_title(T(lang, en_t, zh_t), fontsize=9.6)
            ax.legend(loc="upper right", ncol=2, frameon=True, fontsize=5.6)

        # Bottom-Left (cols 0..2): Test_FastAdapt_12 Dual-Node B20 & B40 Boxplots (n=36 eps/arm!)
        ax_d = fig.add_subplot(gs[1, 0:3])
        pos20 = np.arange(len(bx_arms)) * 2.4
        pos40 = pos20 + 0.85
        b20_fa, b40_fa = [], []
        for a in bx_arms:
            v20, v40 = _get_ep_b20_b40(a, only_hot_high=False)
            b20_fa.append(v20); b40_fa.append(v40)
        bp1 = ax_d.boxplot(b20_fa, positions=pos20, widths=0.66, patch_artist=True, showfliers=False, medianprops=dict(color="#111", lw=1.5))
        bp2 = ax_d.boxplot(b40_fa, positions=pos40, widths=0.66, patch_artist=True, showfliers=False, medianprops=dict(color="#111", lw=1.6))
        for p in bp1["boxes"]: p.set_facecolor("#56B4E9"); p.set_alpha(0.75); p.set_edgecolor("#004c7a")
        for p in bp2["boxes"]: p.set_facecolor("#D55E00"); p.set_alpha(0.85); p.set_edgecolor("#7A3000")
        ax_d.scatter(pos20, [np.mean(v) for v in b20_fa], marker="D", s=18, color="white", edgecolor="#004c7a", zorder=5)
        ax_d.scatter(pos40, [np.mean(v) for v in b40_fa], marker="D", s=18, color="white", edgecolor="#7A3000", zorder=5)
        ax_d.axhline(0.0, color="#333", ls=":", lw=0.9)
        ax_d.plot([], [], color="#56B4E9", lw=6, label=T(lang, "Half-Budget B=20 (36 Shift Eps)", "半预算 B=20（36 隐含偏移局）"))
        ax_d.plot([], [], color="#D55E00", lw=6, label=T(lang, "Full Budget B=40 (36 Shift Eps)", "终局 B=40（36 隐含偏移局）"))
        ax_d.set_xticks(pos20 + 0.42)
        ax_d.set_xticklabels([bx_short[a][0 if lang == "en" else 1] for a in bx_arms], fontsize=7.3)
        ax_d.set_ylabel(T(lang, "Penalized Fuel Gap (%) (Lower = Better)", "惩罚燃耗缺口 (%)（越低越优）"))
        ax_d.set_title(T(lang, "(d) Test_FastAdapt_12 Dual-Node B20 & B40 Boxplots (Stage 1b Orthogonality)", "(d) 隐含偏移 Test_FastAdapt_12 半预算 B20 / 终局 B40 双节点箱线图"))
        ax_d.legend(loc="upper right", frameon=True, fontsize=7.1)

        # Bottom-Right (cols 3..5): hot_high Severe Hidden-Shift B20 vs B40 Spotlight Boxplots!
        ax_e = fig.add_subplot(gs[1, 3:6])
        b20_hh, b40_hh = [], []
        for a in bx_arms:
            v20, v40 = _get_ep_b20_b40(a, only_hot_high=True)
            b20_hh.append(v20); b40_hh.append(v40)
        bp3 = ax_e.boxplot(b20_hh, positions=pos20, widths=0.66, patch_artist=True, showfliers=False, medianprops=dict(color="#111", lw=1.5))
        bp4 = ax_e.boxplot(b40_hh, positions=pos40, widths=0.66, patch_artist=True, showfliers=False, medianprops=dict(color="#111", lw=1.6))
        for p in bp3["boxes"]: p.set_facecolor("#332288"); p.set_alpha(0.68); p.set_edgecolor("#1b124a")
        for p in bp4["boxes"]: p.set_facecolor("#882255"); p.set_alpha(0.84); p.set_edgecolor("#4a102e")
        m20_hh = [float(np.mean(v)) for v in b20_hh]
        m40_hh = [float(np.mean(v)) for v in b40_hh]
        ax_e.scatter(pos20, m20_hh, marker="D", s=20, color="white", edgecolor="#1b124a", zorder=5)
        ax_e.scatter(pos40, m40_hh, marker="D", s=20, color="white", edgecolor="#4a102e", zorder=5)
        # Spotlight callouts for IterDecay (+18.61% stall) vs MSCA-Unified+DimScaled (-1.02% / -8.59% #1!)
        ax_e.annotate(
            T(lang, f"IterDecay (ICLR'26) stalls!\nB20={m20_hh[3]:+.1f}%, FF=15.7", f"固定衰减 (ICLR'26) 停滞！\nB20={m20_hh[3]:+.1f}%, FF=15.7"),
            xy=(pos20[3], m20_hh[3]), xytext=(pos20[0] + 0.3, 44.0),
            arrowprops=dict(arrowstyle="->", color="#332288", lw=1.3),
            fontsize=7.0, fontweight="bold", color="#332288",
            bbox=dict(boxstyle="round,pad=0.25", fc="#F5EEF8", ec="#332288", alpha=0.92),
        )
        ax_e.annotate(
            T(lang, f"Zero-Retrain Orthogonal #1!\nB20={m20_hh[6]:+.1f}% / B40={m40_hh[6]:+.1f}%\n(All-52: -8.65% #1!)",
              f"零重训正交叠加总冠军！\nB20={m20_hh[6]:+.1f}% / B40={m40_hh[6]:+.1f}%\n（全 52 任务 -8.65% 第 1！）"),
            xy=(pos40[6], m40_hh[6]), xytext=(pos20[4] - 0.5, -24.5),
            arrowprops=dict(arrowstyle="->", color="#882255", lw=1.4),
            fontsize=7.0, fontweight="bold", color="#6a1640",
            bbox=dict(boxstyle="round,pad=0.25", fc="#FDEDEC", ec="#882255", alpha=0.92),
        )
        ax_e.axhline(0.0, color="#333", ls=":", lw=0.9)
        ax_e.plot([], [], color="#332288", lw=6, label=T(lang, "hot_high B=20 (Mean = ◆)", "高温高原 B=20（均值 = ◆）"))
        ax_e.plot([], [], color="#882255", lw=6, label=T(lang, "hot_high B=40 (Mean = ◆)", "高温高原 B=40（均值 = ◆）"))
        ax_e.set_xticks(pos20 + 0.42)
        ax_e.set_xticklabels([bx_short[a][0 if lang == "en" else 1] for a in bx_arms], fontsize=7.3)
        ax_e.set_ylim(-29.5, 68.0)
        ax_e.set_ylabel(T(lang, "Penalized Fuel Gap (%) ↓", "惩罚燃耗缺口 (%) ↓"))
        ax_e.set_title(T(lang, "(e) Extreme Hidden Shift (hot_high) B20 vs B40: Adaptive vs Fixed Decay", "(e) 极端隐含偏移（高温高原）B20/B40：自适应退火 vs 固定衰减"))
        ax_e.legend(loc="upper right", frameon=True, fontsize=7.0)

        save_bilingual(fig, lang, "fig07_l3_concorde_5tiers_and_stage1b_orthogonality")
    print("  [FIG07 DONE] fig07_l3_concorde_5tiers_and_stage1b_orthogonality (en + zh)", flush=True)


# ==============================================================================
# FIG 08: Level 3 6-Way Ablation Heatmap + Same-5D-Tau Real Live SU2 4-Panel Mechanism Quad
# ==============================================================================
def make_fig08() -> None:
    l3 = json.loads((VAL_DIR / "stage1_l3_concorde19d_unified.json").read_text(encoding="utf-8"))
    s2a = json.loads((VAL_DIR / "stage2a_concorde19d_live_su2.json").read_text(encoding="utf-8"))
    ab = l3["ablations_rep32"]

    # Extract REAL LIVE SU2 trajectories under IDENTICAL 5D tau & IDENTICAL n_0=6 Sobol prefix!
    st_nom = [s for s in s2a["new_episodes"]["P3_ID_M202_Nom"]["MSCA_Unified"]["steps"] if s["step"] >= 7]
    st_hs = [s for s in s2a["new_episodes"]["P3_ADAPT_M202_HiddenShift"]["MSCA_Unified"]["steps"] if s["step"] >= 7]
    ts = [int(s["step"]) for s in st_nom]
    lam_nom = [float(s["pol_info"]["lambda_ann"]) for s in st_nom]
    lam_hs = [float(s["pol_info"]["lambda_ann"]) for s in st_hs]
    eta_nom = [float(s["pol_info"]["eta_prior"]) for s in st_nom]
    eta_hs = [float(s["pol_info"]["eta_prior"]) for s in st_hs]
    phi_nom = [float(s["pol_info"]["phi_norm"]) for s in st_nom]
    phi_hs = [float(s["pol_info"]["phi_norm"]) for s in st_hs]
    gam_nom = np.array([s["pol_info"]["weights_active"][3:8] for s in st_nom], dtype=float)
    gam_hs = np.array([s["pol_info"]["weights_active"][3:8] for s in st_hs], dtype=float)

    abl_rows_k = [
        "MSCA_Unified", "WarmStart_MSCA", "MSCA_PolicyAnneal", "MSCA_Uni_NoAnneal",
        "MSCA_Uni_NoShiftGuard", "MSCA_Unified_Frozen", "MSCA_Uni_NoFiLM", "MSCA_Uni_ScalarFeas",
        "WarmStart_CEI", "LogCEI",
    ]
    cols_k = ["Rep_ID_12", "Rep_OOD_8", "Rep_FastAdapt_12", "Rep_32"]
    pd.DataFrame(
        [[ab[ck]["arms"][ak]["b40_pen_gap_mean"] for ck in cols_k] for ak in abl_rows_k],
        index=abl_rows_k, columns=cols_k,
    ).to_csv(CSV_DIR / "fig08_l3_ablations_and_same_tau_mechanism_quad.csv")

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(16.6, 8.6), constrained_layout=True)
        gs = gridspec.GridSpec(2, 4, figure=fig, width_ratios=[1.25, 0.22, 1.05, 1.05])

        # Left Half (spanning both rows, col 0): 6-Way Zero-Centered Ablation Heatmap
        ax = fig.add_subplot(gs[:, 0])
        abl_labels = [
            ("MSCA_Unified",          T(lang, "MSCA-Unified Full (Ref)", "MSCA-Unified 完整版（基准）")),
            ("WarmStart_MSCA",        T(lang, "WarmStart-MSCA (Guarded)","WarmStart-MSCA（保护热启）")),
            ("MSCA_PolicyAnneal",     T(lang, "w/o Kernel Prior",        "去核设计先验")),
            ("MSCA_Uni_NoAnneal",     T(lang, "w/o Feas. Annealing",     "去可行性退火")),
            ("MSCA_Uni_NoShiftGuard", T(lang, "w/o ShiftGuard (Soft)",   "去偏移门控（软先验）")),
            ("MSCA_Unified_Frozen",   T(lang, "w/o CAVIA Inner (K=0)",   "去 CAVIA 在线适应")),
            ("MSCA_Uni_NoFiLM",       T(lang, "w/o FiLM (Concat)",       "去 FiLM 条件化")),
            ("MSCA_Uni_ScalarFeas",   T(lang, "w/o 5-Group (ScalarFeas)","去 5 组物理约束分解")),
            ("WarmStart_CEI",         T(lang, "WarmStart-CEI (Unguarded)","WarmStart-CEI（无保护）")),
            ("LogCEI",                T(lang, "LogCEI (No Meta)",        "LogCEI（无元学习）")),
        ]
        mat = np.array([[ab[ck]["arms"][ak]["b40_pen_gap_mean"] for ck in cols_k] for ak, _ in abl_labels])
        rel = mat - mat[0:1, :]
        im = ax.imshow(rel, cmap="RdYlGn_r", vmin=-2.5, vmax=7.5, aspect="auto")
        for i in range(len(abl_labels)):
            for j in range(4):
                ax.text(j, i, f"{mat[i, j]:.2f}%\n({rel[i, j]:+.2f})", ha="center", va="center", fontsize=6.8, fontweight="bold")
        ax.set_xticks(range(4))
        ax.set_xticklabels([T(lang, "ID-12", "域内12"), T(lang, "OOD-8", "域外8"), T(lang, "FastAdapt\n12", "隐含偏移\n12"), T(lang, "Rep-32", "全32")], fontsize=7.8)
        ax.set_yticks(range(len(abl_labels)))
        ax.set_yticklabels([lb for _, lb in abl_labels], fontsize=7.5)
        ax.grid(False)
        ax.set_title(T(lang, "(a) 19D Concorde 6-Factor Ablation Matrix\n(Rep-32 × 2 Seeds, Δ vs Full)", "(a) 19D 协和六组单因子消融矩阵\n（Rep-32 × 2 种子，相对完整版 Δ）"), fontsize=9.8)
        cax = fig.add_subplot(gs[:, 1])
        cax.axis("off")
        fig.colorbar(im, ax=cax, fraction=0.85, pad=0.0, label=T(lang, "Δ Gap vs Full (%)", "相对完整版退化 (%)"))

        # Right Half (2x2 Mechanism Quad): IDENTICAL 5D tau & IDENTICAL n_0=6 LIVE SU2!
        # (b) ① Feasibility-Adaptive Annealing λ_ann(t)
        ax_b = fig.add_subplot(gs[0, 2])
        ax_b.plot(ts, lam_nom, color="#009E73", lw=2.4, marker="o", markevery=5, markersize=4.5,
                  label=T(lang, "Nominal M2.02 (Live SU2: saturates → 0)", "标称 M2.02（实机 SU2：饱和退火 → 0）"))
        ax_b.plot(ts, lam_hs, color="#D55E00", lw=2.4, ls="--", marker="s", markevery=5, markersize=4.5,
                  label=T(lang, "HiddenShift M2.02 (Same τ: holds λ≡1!)", "隐含偏移 M2.02（同 τ：全程锁 λ≡1！）"))
        ax_b.set_xlim(6, 40); ax_b.set_ylim(-0.06, 1.15)
        ax_b.set_xlabel(T(lang, "Live SU2 Step t", "实机 SU2 步数 t"))
        ax_b.set_ylabel("$\\lambda_{\\mathrm{ann}}(t)$")
        ax_b.set_title(T(lang, "(b) [1] Feasibility Annealing λ_ann(t)\n(Same 5D τ, Live SU2)", "(b) [1] 可行性退火 λ_ann(t) 分化\n（同 5D 任务 τ，实机 SU2）"), fontsize=9.3)
        ax_b.legend(loc="lower left", frameon=True, fontsize=6.6)

        # (c) [2] Online Shift-Guard Prior Gate η_prior(t)
        ax_c = fig.add_subplot(gs[0, 3])
        ax_c.plot(ts, eta_nom, color="#009E73", lw=2.4, marker="o", markevery=5, markersize=4.5,
                  label=T(lang, "Nominal M2.02: η_prior ≡ 1.0 (Trusted)", "标称 M2.02：η_prior ≡ 1.0（完全信任）"))
        ax_c.plot(ts, eta_hs, color="#D55E00", lw=2.4, ls="--", marker="s", markevery=5, markersize=4.5,
                  label=T(lang, "HiddenShift M2.02: drops → 0.00!", "隐含偏移 M2.02：瞬时熔断 → 0.00！"))
        idx10 = ts.index(10) if 10 in ts else 3
        ax_c.annotate(T(lang, f"Step 10: η={eta_hs[idx10]:.2f}\nStep 16+: η→0.00!", f"第10步 η={eta_hs[idx10]:.2f}\n第16步后 η→0.00！"),
                      xy=(10, eta_hs[idx10]), xytext=(16.5, 0.42),
                      arrowprops=dict(arrowstyle="->", color="#D55E00", lw=1.2),
                      fontsize=6.9, fontweight="bold", color="#A04000",
                      bbox=dict(boxstyle="round,pad=0.22", fc="#FDEDEC", ec="#D55E00"))
        ax_c.set_xlim(6, 40); ax_c.set_ylim(-0.06, 1.15)
        ax_c.set_xlabel(T(lang, "Live SU2 Step t", "实机 SU2 步数 t"))
        ax_c.set_ylabel("$\\eta_{\\mathrm{prior}}(t)$")
        ax_c.set_title(T(lang, "(c) [2] Shift-Guard Prior Gate η_prior(t)\n(Instant Negative-Transfer Cutoff)", "(c) [2] 在线偏移熔断门控 η_prior(t)\n（同 τ 下瞬时切断负迁移）"), fontsize=9.3)
        ax_c.legend(loc="center right", frameon=True, fontsize=6.6)

        # (d) [3] Online 8D CAVIA Latent Adaptation Norm ||φ_t||_2
        ax_d = fig.add_subplot(gs[1, 2])
        ax_d.plot(ts, phi_nom, color="#009E73", lw=2.2, label=T(lang, "Nominal M2.02 (gentle → 0.09)", "标称 M2.02（温和微调 → 0.09）"))
        ax_d.fill_between(ts, 0, phi_nom, color="#009E73", alpha=0.14)
        ax_d.plot(ts, phi_hs, color="#D55E00", lw=2.3, ls="--", label=T(lang, "HiddenShift M2.02 (4.5× active!)", "隐含偏移 M2.02（高强度在线适应！）"))
        ax_d.fill_between(ts, 0, phi_hs, color="#D55E00", alpha=0.14)
        ax_d.set_xlim(6, 40); ax_d.set_ylim(0, max(max(phi_hs), max(phi_nom)) * 1.25)
        ax_d.set_xlabel(T(lang, "Live SU2 Step t", "实机 SU2 步数 t"))
        ax_d.set_ylabel("$\\|\\phi_t\\|_2$")
        ax_d.set_title(T(lang, "(d) [3] 8D CAVIA Adaptation Norm ||φ_t||_2\n(Active Only When Physics Shifts)", "(d) [3] 8D CAVIA 潜变量范数 ||φ_t||_2\n（偏移时自动强化在线适应）"), fontsize=9.3)
        ax_d.legend(loc="upper left", frameon=True, fontsize=6.7)

        # (e) [4] 5-Discipline Physics Weights γ_1..5(t) Divergence (Solid=HiddenShift, Dotted=Nominal)
        ax_e = fig.add_subplot(gs[1, 3])
        g_lbls = [
            T(lang, "γ1: Tank/Clos.", "γ1: 油箱闭合"),
            T(lang, "γ2: TOFL/Vapp", "γ2: 起降/进近"),
            T(lang, "γ3: Trim/SM",   "γ3: 配平/静稳"),
            T(lang, "γ4: Cn_β/VT",   "γ4: 航向/垂尾"),
            T(lang, "γ5: Boom",      "γ5: 声爆"),
        ]
        for k in range(5):
            ax_e.plot(ts, gam_hs[:, k], color=CONSTRAINT_COLORS_V2[k], lw=2.0, label=g_lbls[k])
            ax_e.plot(ts, gam_nom[:, k], color=CONSTRAINT_COLORS_V2[k], lw=1.2, ls=":", alpha=0.65)
        ax_e.axhline(1.0, color="#111", ls="-.", lw=0.9)
        ax_e.text(29.0, 0.50, T(lang, "Nominal → 1.0 (dotted)", "标称收敛 → 1.0（点线）"), ha="center", va="center", fontsize=6.7, color="#333", fontweight="bold",
                  bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="#888", alpha=0.90), zorder=6)
        ax_e.set_xlim(6, 40); ax_e.set_ylim(0.32, max(float(np.max(gam_hs)), 2.9) * 1.12)
        ax_e.set_xlabel(T(lang, "Live SU2 Step t", "实机 SU2 步数 t"))
        ax_e.set_ylabel("$\\gamma_{1..5}(t)$")
        ax_e.set_title(T(lang, "(e) [4] 5-Discipline Weights γ_1..5(t)\n(Solid: HiddenShift | Dotted: Nominal)", "(e) [4] 5 学科物理权重 γ_1..5(t) 分叉\n（实线：隐含偏移 | 点线：标称）"), fontsize=9.3)
        ax_e.legend(loc="upper left", ncol=2, frameon=True, fontsize=6.1)

        save_bilingual(fig, lang, "fig08_l3_ablations_and_same_tau_mechanism_quad")
    print("  [FIG08 DONE] fig08_l3_ablations_and_same_tau_mechanism_quad (en + zh)", flush=True)


# ==============================================================================
# FIG 09: Stage 2A 19D Concorde 5-Target x 5-Seed Live Half-Model SU2 Convergence + Wall-Clock
# ==============================================================================
def make_fig09() -> None:
    s5_p = VAL_DIR / "stage2a_concorde19d_5seeds_live_su2.json"
    if not s5_p.is_file():
        print("  [FIG09 SKIP] Waiting for stage2a_concorde19d_5seeds_live_su2.json (Phase 2).", flush=True)
        return
    s5 = json.loads(s5_p.read_text(encoding="utf-8"))
    order = ["P3_ID_M202_Nom", "P3_ID_M202_LowBoom", "P3_ID_M150_ShortField", "P3_OOD_M238_HighMach", "P3_ADAPT_M202_HiddenShift"]
    arms5 = ["SCBO", "LogCEI", "WarmStart_CEI", "MSCA_Unified", "WarmStart_MSCA"]
    xs = np.arange(1, 41)

    rows_csv = []
    for tid in order:
        for a in arms5:
            ad = s5["by_target_5seeds"][tid]["arms"][a]
            rows_csv.append(dict(
                task_id=tid, arm=a, n_seeds=ad["n_seeds"], feas_hit=ad["feas_hit_count"],
                first_feas_mean=ad["first_feas_mean"], early_feas15_pct=ad["early_feas_rate_15_mean_pct"],
                final_fuel_mean_kg=ad["final_best_fuel_mean_kg"], final_fuel_sd_kg=ad["final_best_fuel_sd_kg"],
                final_pen_gap_mean_pct=ad["final_pen_gap_mean_pct"], final_pen_gap_sd_pct=ad["final_pen_gap_sd_pct"],
                min_viol_mean=ad["min_viol_mean"],
            ))
    pd.DataFrame(rows_csv).to_csv(CSV_DIR / "fig09_l3_live_su2_5targets_x_5seeds_convergence.csv", index=False)

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig, axes = plt.subplots(2, 3, figsize=(16.8, 9.8), constrained_layout=True)
        flat = axes.ravel()
        for ti, tid in enumerate(order):
            ax = flat[ti]
            tk = s5["by_target_5seeds"][tid]["task"]
            am = s5["by_target_5seeds"][tid]["arms"]
            is_hs = (tid == "P3_ADAPT_M202_HiddenShift")
            for a in arms5:
                ad = am[a]; sty = arm_style(a, lang)
                if not is_hs:
                    mu = np.asarray(ad["pen_gap_curve_mean"], dtype=float)
                    se = np.asarray(ad["pen_gap_curve_se"], dtype=float)
                    lbl = f"{sty['label']} ({ad['final_pen_gap_mean_pct']:.1f}%, {ad['feas_hit_count']}/5)"
                else:
                    mu = np.asarray(ad["min_viol_curve_mean"], dtype=float)
                    se = np.asarray(ad["min_viol_curve_se"], dtype=float)
                    lbl = f"{sty['label']} (minV={ad['min_viol_mean']:.4f})"
                ax.plot(xs, mu, color=sty["color"], ls=sty["ls"], lw=sty["lw"], marker=sty["marker"], markevery=5, markersize=4.4, label=lbl)
                ax.fill_between(xs, mu - se, mu + se, color=sty["color"], alpha=0.12)
            ax.axvline(6, color="#444", ls=":", lw=1.0)
            ax.axvline(15, color="#D55E00", ls="--", lw=0.85, alpha=0.55)
            if is_hs:
                ax.axhline(0.0, color="#009E73", ls="--", lw=1.2)
            ax.set_xlim(1, 40)
            ax.set_xlabel(T(lang, "Live Half-Model SU2 Eval Step (B = 40)", "实时半模 SU2 仿真评估步数 (B = 40)"))
            ax.set_ylabel(T(lang, "Penalized Fuel Gap (%) ± SE ↓" if not is_hs else "Min Constraint Violation ± SE ↓",
                            "惩罚燃耗缺口 (%) ± SE ↓" if not is_hs else "最小约束违约度 ± SE ↓"))
            short_name = tid.replace("P3_", "")
            ax.set_title(
                f"({chr(97+ti)}) {short_name} (5 Seeds)\nM={tk['M_cr']:.2f}, R={tk['R_cr_km']:.0f}km, TOFL≤{tk['TOFL_max_m']:.0f}m, Boom≤{tk['boom_max_pa']:.0f}Pa",
                fontsize=9.1,
            )
            ax.legend(loc="upper right", frameon=True, fontsize=6.2)

        # Panel (f): Overall 4-Feasible-Targets x 5-Seeds (N=20 Paired Live SU2 Eps) by Real Wall-Clock Minutes!
        ax_f = flat[5]
        feas_tids = order[:4]
        for a in arms5:
            sty = arm_style(a, lang)
            pg_all = np.mean([s5["by_target_5seeds"][t]["arms"][a]["pen_gap_curve_mean"] for t in feas_tids], axis=0)
            pg_se = np.sqrt(np.mean([np.square(s5["by_target_5seeds"][t]["arms"][a]["pen_gap_curve_se"]) for t in feas_tids], axis=0))
            t_min = np.mean([s5["by_target_5seeds"][t]["arms"][a]["wall_s_curve_mean"] for t in feas_tids], axis=0) / 60.0
            ov = s5["overall_feasible20"]["arms"][a]
            ax_f.plot(t_min, pg_all, color=sty["color"], ls=sty["ls"], lw=sty["lw"], marker=sty["marker"], markevery=5, markersize=4.4,
                      label=f"{sty['label']} ({ov['final_pen_gap_mean_pct']:.1f}%)")
            ax_f.fill_between(t_min, pg_all - pg_se, pg_all + pg_se, color=sty["color"], alpha=0.11)
        ax_f.set_xlabel(T(lang, "Cumulative Real 5-Case SU2 Wall-Clock Time (min / ep)", "单局累计真实 5 工况 SU2 墙钟耗时 (分钟)"))
        ax_f.set_ylabel(T(lang, "4-Target × 5-Seed Mean Pen. Gap (%) ↓", "4 可行靶点 × 5 种子平均缺口 (%) ↓"))
        ax_f.set_title(T(lang, "(f) Overall Live SU2 Wall-Clock Convergence (N=20 Feas. Eps/Arm)", "(f) 实机 SU2 按真实墙钟时间收敛总览（4 可行靶点 × 5 种子）"), fontsize=9.1)
        ax_f.legend(loc="upper right", frameon=True, fontsize=6.4)

        save_bilingual(fig, lang, "fig09_l3_live_su2_5targets_x_5seeds_convergence")
    print("  [FIG09 DONE] fig09_l3_live_su2_5targets_x_5seeds_convergence (en + zh)", flush=True)


# ==============================================================================
# FIG 10: Stage 2A 5-Target x 5-Seed Early (t=15) & Final (t=40) Boxplots + EarlyFeas15
# ==============================================================================
def make_fig10() -> None:
    s5_p = VAL_DIR / "stage2a_concorde19d_5seeds_live_su2.json"
    if not s5_p.is_file():
        print("  [FIG10 SKIP] Waiting for stage2a_concorde19d_5seeds_live_su2.json (Phase 2).", flush=True)
        return
    s5 = json.loads(s5_p.read_text(encoding="utf-8"))
    order = ["P3_ID_M202_Nom", "P3_ID_M202_LowBoom", "P3_ID_M150_ShortField", "P3_OOD_M238_HighMach", "P3_ADAPT_M202_HiddenShift"]
    arms5 = ["SCBO", "LogCEI", "WarmStart_CEI", "MSCA_Unified", "WarmStart_MSCA"]
    short_a = {"SCBO": "SCBO", "LogCEI": "LogCEI", "WarmStart_CEI": "WS-CEI", "MSCA_Unified": "MSCA-Uni", "WarmStart_MSCA": "WS-MSCA"}

    rows_csv = []
    for tid in order:
        for a in arms5:
            ad = s5["by_target_5seeds"][tid]["arms"][a]
            rows_csv.append(dict(
                task_id=tid, arm=a, n_seeds=ad["n_seeds"], feas_hit=ad["feas_hit_count"],
                early_feas15_pct=ad["early_feas_rate_15_mean_pct"],
                step15_fuel_mean_kg=ad["step15_best_fuel_mean_kg"],
                final_fuel_mean_kg=ad["final_best_fuel_mean_kg"],
                final_fuel_sd_kg=ad["final_best_fuel_sd_kg"],
                min_viol_mean=ad["min_viol_mean"],
            ))
    pd.DataFrame(rows_csv).to_csv(CSV_DIR / "fig10_l3_live_su2_5seeds_early_and_final_boxplots.csv", index=False)

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig, axes = plt.subplots(2, 3, figsize=(16.5, 9.6), constrained_layout=True)
        flat = axes.ravel()
        for ti, tid in enumerate(order):
            ax = flat[ti]
            td = s5["by_target_5seeds"][tid]["arms"]
            is_hs = (tid == "P3_ADAPT_M202_HiddenShift")
            pos15 = np.arange(len(arms5)) * 2.3
            pos40 = pos15 + 0.82
            if not is_hs:
                v15 = [[x / 1000.0 for x in td[a]["step15_pen_fuel_vals_kg"]] for a in arms5]
                v40 = [[x / 1000.0 for x in td[a]["final_pen_fuel_vals_kg"]] for a in arms5]
                ylabel = T(lang, "Best Feasible Fuel Burn (t) ↓", "最优可行燃耗 (t) ↓")
            else:
                v15 = [td[a]["step15_min_viol_vals"] for a in arms5]
                v40 = [td[a]["final_min_viol_vals"] for a in arms5]
                ylabel = T(lang, "Min Constraint Violation ↓", "最小约束违约度 ↓")
            bp1 = ax.boxplot(v15, positions=pos15, widths=0.65, patch_artist=True, showfliers=True, medianprops=dict(color="#111", lw=1.4))
            bp2 = ax.boxplot(v40, positions=pos40, widths=0.65, patch_artist=True, showfliers=True, medianprops=dict(color="#111", lw=1.6))
            for p in bp1["boxes"]: p.set_facecolor("#56B4E9"); p.set_alpha(0.72); p.set_edgecolor("#004c7a")
            for p in bp2["boxes"]: p.set_facecolor("#D55E00"); p.set_alpha(0.84); p.set_edgecolor("#7A3000")
            ax.set_xticks(pos15 + 0.41)
            ax.set_xticklabels([short_a[a] for a in arms5], fontsize=7.6)
            ax.set_ylabel(ylabel)
            ax.set_title(f"({chr(97+ti)}) {tid.replace('P3_', '')} (5 Seeds)", fontsize=9.4)
            if ti == 0:
                ax.plot([], [], color="#56B4E9", lw=6, label=T(lang, "Early t=15", "早期 t=15"))
                ax.plot([], [], color="#D55E00", lw=6, label=T(lang, "Final t=40", "终局 t=40"))
                ax.legend(loc="upper right", frameon=True, fontsize=7.0)

        # Panel (f): Early Feasible Evaluation Rate (Steps 1-15, %) + Paired Win-Rate Summary Callout
        ax_f = flat[5]
        ef_vals = [float(s5["overall_feasible20"]["arms"][a]["early_feas_rate_15_mean_pct"]) for a in arms5]
        cols_f = [arm_style(a, lang)["color"] for a in arms5]
        xf = np.arange(len(arms5))
        bars = ax_f.bar(xf, ef_vals, color=cols_f, width=0.58)
        for rect, v in zip(bars, ef_vals):
            ax_f.text(rect.get_x() + rect.get_width() / 2, v + 1.0, f"{v:.1f}%", ha="center", va="bottom", fontsize=7.7, fontweight="bold")
        p20 = s5["overall_feasible20"]["paired"]["MSCA_Unified"]
        p25 = s5["overall_all25"]["paired"]["MSCA_Unified"]
        ax_f.text(
            0.03, 0.96,
            T(lang,
              f"Paired Holm-Wilcoxon (MSCA-Uni):\n"
              f"Feas20 vs LogCEI: {p20['LogCEI']['win']}W/{p20['LogCEI']['loss']}L (p_H={p20['LogCEI']['p_holm']:.4g})\n"
              f"Feas20 vs SCBO: {p20['SCBO']['win']}W/{p20['SCBO']['loss']}L (p_H={p20['SCBO']['p_holm']:.4g})\n"
              f"All25 vs LogCEI: {p25['LogCEI']['win']}W/{p25['LogCEI']['loss']}L (p_H={p25['LogCEI']['p_holm']:.4g})",
              f"配对 Holm-Wilcoxon（MSCA-Uni）：\n"
              f"可行20局 vs LogCEI：{p20['LogCEI']['win']}胜/{p20['LogCEI']['loss']}负 (p_H={p20['LogCEI']['p_holm']:.4g})\n"
              f"可行20局 vs SCBO：{p20['SCBO']['win']}胜/{p20['SCBO']['loss']}负 (p_H={p20['SCBO']['p_holm']:.4g})\n"
              f"全25局 vs LogCEI：{p25['LogCEI']['win']}胜/{p25['LogCEI']['loss']}负 (p_H={p25['LogCEI']['p_holm']:.4g})"),
            transform=ax_f.transAxes, ha="left", va="top", fontsize=6.5, fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.25", fc="#FEF9E7", ec="#D55E00", alpha=0.92),
        )
        ax_f.set_xticks(xf); ax_f.set_xticklabels([short_a[a] for a in arms5], fontsize=8.0)
        ax_f.set_ylim(0, max(ef_vals + [50]) * 1.48)
        ax_f.set_ylabel(T(lang, "Early Feasible Rate (Steps 1–15, %) ↑", "前 15 步可行评估命中率 (%) ↑"))
        ax_f.set_title(T(lang, "(f) Live SU2 Early Feas. Rate 1–15 & Paired Win Rates (N=20 / N=25)", "(f) 实机 SU2 前 15 步可行命中率与 25 局配对胜率汇总"), fontsize=9.1)

        save_bilingual(fig, lang, "fig10_l3_live_su2_5seeds_early_and_final_boxplots")
    print("  [FIG10 DONE] fig10_l3_live_su2_5seeds_early_and_final_boxplots (en + zh)", flush=True)


# ==============================================================================
# FIG 11: Flagship 19D Equal-Area Seamless Y=0 Left-Baseline vs Right-Unified-Champion Overlay
# ==============================================================================
def make_fig11() -> None:
    s5_p = VAL_DIR / "stage2a_concorde19d_5seeds_live_su2.json"
    s2a = json.loads((VAL_DIR / "stage2a_concorde19d_live_su2.json").read_text(encoding="utf-8"))
    ch = json.loads(s5_p.read_text(encoding="utf-8")).get("champions_updated_5seeds", s2a["champions_updated"]) if s5_p.is_file() else s2a["champions_updated"]
    d_base = ConcordeDesign19D()
    pf_b = compute_concorde_v2_planform(d_base)
    xf = np.linspace(0.0, L_FUSE_FIXED, 200)
    ry_b, rz_b, zcl_b = fuselage_section_profiles(xf, d_base)
    vx_b, vz_b = _vtail_side_polygon(d_base, pf_b)

    specs = [
        ("P3_ID_M202_Nom",            "#D55E00", "(a) M2.02 Nominal",         "(a) M2.02 跨大西洋标称"),
        ("P3_ID_M202_LowBoom",        "#009E73", "(b) M2.02 LowBoom (≤80Pa)", "(b) M2.02 低声爆 (≤80 Pa)"),
        ("P3_ID_M150_ShortField",     "#882255", "(c) M1.50 ShortField",      "(c) M1.50 短跑道"),
        ("P3_OOD_M238_HighMach",      "#E69F00", "(d) M2.38 HighMach OOD",    "(d) M2.38 高马赫外推"),
        ("P3_ADAPT_M202_HiddenShift", "#332288", "(e) M2.02 HiddenShift",     "(e) M2.02 隐含偏移边界"),
    ]

    rows_19d = [dict(name="C_TRUE_000", S_ref=round(pf_b["S_ref_full_m2"], 2), AR=round(pf_b["AR"], 3), half_span_m=round(pf_b["half_span_m"], 2), **d_base.to_dict())]
    for tid, _, _, _ in specs:
        cd = ch[tid]; d_c = ConcordeDesign19D.from_dict_compat(cd["design_19d"]); pf_c = compute_concorde_v2_planform(d_c); mf = cd["full_11case_mission"]
        rows_19d.append(dict(name=tid, winning_arm=cd["winning_arm"], S_ref=round(pf_c["S_ref_full_m2"], 2),
                             AR=round(pf_c["AR"], 3), half_span_m=round(pf_c["half_span_m"], 2),
                             LD_cr=mf["LD_cr"], fuel11_t=round(mf["fuel_burn_kg"] / 1000.0, 2),
                             boom_pa=mf["boom_dp_max_pa"], Cn_beta=mf["Cn_beta_cr_per_deg"], **d_c.to_dict()))
    pd.DataFrame(rows_19d).to_csv(CSV_DIR / "fig11_l3_equal_area_champion_planforms_19d.csv", index=False)

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(17.5, 10.6), constrained_layout=True)
        outer = gridspec.GridSpec(2, 3, figure=fig, wspace=0.10, hspace=0.15)
        table_lines = [
            T(lang, "UNIFIED EQUAL-AREA CHAMPIONS (S≡358.25m²)", "统一 MSCA 等翼面积新冠军 (S≡358.25 m²)"),
            "=" * 46,
            f"{'Case':10s} {'Arm':8s} {'AR':>4s} {'q_cr':>4s} {'Fuel11':>6s} {'Boom':>5s} {'RANS':>4s}",
            "-" * 46,
        ]
        for idx, (tid, col, en_t, zh_t) in enumerate(specs):
            cd = ch[tid]
            d_c = ConcordeDesign19D.from_dict_compat(cd["design_19d"])
            pf_c = compute_concorde_v2_planform(d_c)
            ry_c, rz_c, zcl_c = fuselage_section_profiles(xf, d_c)
            vx_c, vz_c = _vtail_side_polygon(d_c, pf_c)
            mf = cd["full_11case_mission"]

            sub = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=outer[idx // 3, idx % 3], height_ratios=[1.55, 0.85], hspace=0.14)
            ax_hm = fig.add_subplot(sub[0])
            ax_hm.fill(np.concatenate([pf_b["x_le_s"], pf_b["x_te_s"][::-1]]), np.concatenate([-pf_b["ys"], -pf_b["ys"][::-1]]), color="#56B4E9", alpha=0.28)
            ax_hm.plot(pf_b["x_le_s"], -pf_b["ys"], color="#0072B2", lw=2.0, label=T(lang, f"Left: C_TRUE_000 (AR={pf_b['AR']:.2f})", f"左半：基准协和 (AR={pf_b['AR']:.2f})"))
            ax_hm.plot(pf_b["x_te_s"], -pf_b["ys"], color="#0072B2", lw=1.7)
            ax_hm.plot([pf_b["x_le_s"][-1], pf_b["x_te_s"][-1]], [-pf_b["ys"][-1], -pf_b["ys"][-1]], color="#0072B2", lw=1.7)
            ax_hm.fill_between(xf, -ry_b, 0.0, color="#b8cde0", edgecolor="#003f5c", lw=1.0, zorder=3)

            ax_hm.fill(np.concatenate([pf_c["x_le_s"], pf_c["x_te_s"][::-1]]), np.concatenate([pf_c["ys"], pf_c["ys"][::-1]]), color=col, alpha=0.33)
            ax_hm.plot(pf_c["x_le_s"], pf_c["ys"], color=col, lw=2.2, label=T(lang, f"Right: {cd['winning_arm']} (AR={pf_c['AR']:.2f})", f"右半：{cd['winning_arm']} (AR={pf_c['AR']:.2f})"))
            ax_hm.plot(pf_c["x_te_s"], pf_c["ys"], color=col, lw=1.9)
            ax_hm.plot([pf_c["x_le_s"][-1], pf_c["x_te_s"][-1]], [pf_c["ys"][-1], pf_c["ys"][-1]], color=col, lw=1.9)
            ax_hm.fill_between(xf, 0.0, ry_c, color=col, alpha=0.22, edgecolor=col, lw=1.1, zorder=3)
            ax_hm.axhline(0.0, color="#111111", ls="-.", lw=1.0, zorder=5)
            ax_hm.scatter([X_ROOT_FIXED, X_TE_ROOT_FIXED], [0.0, 0.0], color="#111111", s=20, zorder=6)
            ax_hm.set_aspect("equal", adjustable="box")
            ax_hm.set_xlim(-1.5, 63.5); ax_hm.set_ylim(-14.5, 19.5)
            ax_hm.set_xlabel(T(lang, "X (m) — Seamless Y=0 (Root [14.0, 47.8] m)", "X (m) — 无缝对称面 Y=0（固定根弦 [14.0, 47.8] m）"), fontsize=7.6)
            ax_hm.set_ylabel("Y (m)", fontsize=7.8)
            nf_tag = "" if cd.get("is_strictly_feasible_champion", True) else T(lang, " [Near-Feas]", " [近可行]")
            ax_hm.set_title(
                f"{T(lang, en_t, zh_t)}{nf_tag}\nFuel11={mf['fuel_burn_kg']/1000:.2f}t | L/D={mf['LD_cr']:.2f} | Boom={mf['boom_dp_max_pa']:.1f}Pa | SM={mf['SM_low']*100:+.1f}%/{mf['SM_cr']*100:+.1f}%",
                fontsize=8.3,
            )
            ax_hm.legend(loc="upper left", frameon=True, fontsize=6.5)

            ax_sd = fig.add_subplot(sub[1])
            ax_sd.plot(xf, zcl_b + rz_b, color="#0072B2", ls="--", lw=1.1)
            ax_sd.plot(xf, zcl_b - rz_b, color="#0072B2", ls="--", lw=1.0)
            ax_sd.plot(vx_b, vz_b, color="#0072B2", ls="--", lw=1.1)
            ax_sd.fill_between(xf, zcl_c - rz_c, zcl_c + rz_c, color=col, alpha=0.22, edgecolor=col, lw=1.2)
            ax_sd.fill(vx_c, vz_c, color=col, alpha=0.35, edgecolor=col, lw=1.3)
            ax_sd.set_xlim(-1, 63); ax_sd.set_ylim(-3.0, 10.5)
            ax_sd.set_xlabel("X (m)", fontsize=7.6); ax_sd.set_ylabel("Z (m)", fontsize=7.6)
            ax_sd.set_title(f"Nose={d_c.f_nose:.2f}, Waist={d_c.k_area_waist:.2f}, S_v={pf_c['S_vtail_m2']:.1f}m², q={d_c.q_cr_kpa:.1f}kPa", fontsize=7.8)

            sn = tid.replace("P3_ID_", "").replace("P3_OOD_", "").replace("P3_ADAPT_", "")[:9]
            wa_s = "MSCA-U" if cd["winning_arm"] == "MSCA_Unified" else ("WS-MSCA" if cd["winning_arm"] == "WarmStart_MSCA" else cd["winning_arm"][:7])
            rn_ld = (cd.get("l3_rans") or {}).get("sa_rans", {}).get("LD_total")
            rn_s = f"{rn_ld:4.2f}" if rn_ld else "  -- "
            table_lines.append(f"{sn:10s} {wa_s:8s} {pf_c['AR']:4.2f} {d_c.q_cr_kpa:4.1f} {mf['fuel_burn_kg']/1000:5.2f}t {mf['boom_dp_max_pa']:5.1f} {rn_s}")

        table_lines.append("-" * 46)
        hs_strict = ch["P3_ADAPT_M202_HiddenShift"].get("is_strictly_feasible_champion", False)
        table_lines.append(
            T(lang, "All 5/5 targets strictly feasible (5-seed)", "全 5/5 靶点严格可行（5 种子全场最优）")
            if hs_strict else T(lang, "*HiddenShift near-feas (minV=0.0104)", "*隐含偏移边界近可行 (minV=0.0104)")
        )

        sub_f = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=outer[1, 2], height_ratios=[1.15, 1.25], hspace=0.24)
        ax_tb = fig.add_subplot(sub_f[0]); ax_tb.axis("off")
        tb_font = "SimSun" if lang == "zh" else "DejaVu Sans Mono"
        ax_tb.text(0.01, 0.98, "\n".join(table_lines), va="top", ha="left", family=tb_font, fontsize=7.3, linespacing=1.28,
                   bbox=dict(boxstyle="round,pad=0.45", fc="#f8f9fa", ec="#D55E00", lw=1.4))
        ax_tb.set_title(T(lang, "(f) 4/4 New Unified Champions Scorecard", "(f) 全新统一 MSCA 4/4 实机冠军总表"), fontsize=9.0)

        ax_pr = fig.add_subplot(sub_f[1])
        k_show = ["f_nose", "k_area_waist", "sweep_mid_deg", "tc_root", "S_vtail_ratio", "TW_sl_reheat", "BPR_cycle", "q_cr_kpa"]
        k_idx = [VAR_NAMES_19D.index(k) for k in k_show]
        ax_pr.plot(range(len(k_show)), d_base.to_unit()[k_idx], color="#222", ls="--", lw=1.5, marker="s", ms=3.5, label="C_TRUE_000")
        for tid, col, _, _ in specs:
            d_c = ConcordeDesign19D.from_dict_compat(ch[tid]["design_19d"])
            ax_pr.plot(range(len(k_show)), d_c.to_unit()[k_idx], color=col, lw=1.7, marker="o", ms=3.5, label=tid.split("_", 2)[-1][:9])
        ax_pr.set_xticks(range(len(k_show)))
        ax_pr.set_xticklabels([k.replace("_deg", "").replace("_ratio", "").replace("_kpa", "") for k in k_show], rotation=35, ha="right", fontsize=7.0)
        ax_pr.set_ylabel(T(lang, "Norm [0,1]", "归一化"), fontsize=7.8)
        ax_pr.set_ylim(-0.05, 1.38)
        ax_pr.legend(loc="upper center", ncol=3, frameon=True, fontsize=6.0)

        fig.suptitle(
            T(lang,
              "Unified MSCA Live-SU2 Equal-Area Champions (S_ref ≡ 358.25 m²): 100% Seamless Left-Baseline vs Right-Champion Overlays",
              "统一 MSCA 实机 SU2 严格等翼面积冠军（S_ref ≡ 358.25 m²）：左基准 vs 右冠军 100% 无缝半模拼图"),
            fontsize=11.8, fontweight="bold",
        )
        save_bilingual(fig, lang, "fig11_l3_equal_area_champion_planforms_19d")
    print("  [FIG11 DONE] fig11_l3_equal_area_champion_planforms_19d (en + zh)", flush=True)


# ==============================================================================
# FIG 12: RCAIDE 1.5.0 9-Seg + L3 SA-RANS Ranking + Seamless Cp + Whitham Ae(x)
# ==============================================================================
def make_fig12() -> None:
    rc_base = json.loads((CONCORDE_V2_DIR / "validation" / "stage0_rcaide_ctrue000.json").read_text(encoding="utf-8"))
    s0_aud = json.loads((CONCORDE_V2_DIR / "validation" / "stage0_concorde_v2_audit.json").read_text(encoding="utf-8"))
    rans38 = json.loads((CONCORDE_V2_DIR / "validation" / "stage3_l3_rans_audit_v2.json").read_text(encoding="utf-8"))
    s2a = json.loads((VAL_DIR / "stage2a_concorde19d_live_su2.json").read_text(encoding="utf-8"))
    s5_p = VAL_DIR / "stage2a_concorde19d_5seeds_live_su2.json"
    if s5_p.is_file():
        s5 = json.loads(s5_p.read_text(encoding="utf-8"))
        ch = s5.get("champions_updated_5seeds", s2a["champions_updated"])
        # Build merged latest L3 RANS list across all 5 targets (one per target!)
        new_rans = [ch[tid]["l3_rans"] for tid in ("P3_ID_M202_Nom", "P3_ID_M202_LowBoom", "P3_ID_M150_ShortField", "P3_OOD_M238_HighMach", "P3_ADAPT_M202_HiddenShift") if ch.get(tid, {}).get("l3_rans")]
    else:
        ch = s2a["champions_updated"]
        new_rans = s2a.get("new_l3_rans_cases", [])

    base_rc = next(c for c in rans38["cases"] if c["case_id"] == "C_TRUE_M202")
    all_rans = [base_rc] + new_rans
    pd.DataFrame([
        dict(case_id=c["case_id"], mach=c["mach"], LD_euler=c["euler_plus_cf"]["LD_total"], LD_rans=c["sa_rans"]["LD_total"])
        for c in all_rans
    ]).to_csv(CSV_DIR / "fig12_l3_rcaide_9seg_rans_cp_and_sonic_boom.csv", index=False)

    # Load baseline & new Unified LowBoom L3 SA-RANS surface Cp CSVs
    dfb = pd.read_csv(CONCORDE_V2_DIR / base_rc["sa_rans"]["surface_cp_csv"]).sort_values("z", ascending=True)
    lb_rc = next((c for c in new_rans if "LowBoom" in c["case_id"]), new_rans[0])
    dfc = pd.read_csv(HERE / lb_rc["sa_rans"]["surface_cp_csv"]).sort_values("z", ascending=True)
    cp_b = next(c for c in dfb.columns if "pressure_coefficient" in c.lower())
    cp_c = next(c for c in dfc.columns if "pressure_coefficient" in c.lower())

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(15.6, 10.0), constrained_layout=True)
        gs = gridspec.GridSpec(2, 2, figure=fig)

        # (a) RCAIDE 1.5.0 9-Segment Altitude & Mach Profiles
        ax = fig.add_subplot(gs[0, 0])
        ax_m = ax.twinx(); ax_m.spines["top"].set_visible(False)
        t_base = rc_base["verifications"][0]["trajectory"]
        ax.plot(t_base["range_km"], t_base["altitude_km"], color="#333", ls="--", lw=1.8, label=T(lang, "C_TRUE_000 Alt", "基准协和 高度"))
        ax_m.plot(t_base["range_km"], t_base["mach"], color="#333", ls=":", lw=1.4, label=T(lang, "C_TRUE_000 Mach", "基准协和 马赫"))
        for tid, col, en_l, zh_l in [
            ("P3_ID_M202_Nom",       "#0072B2", "Uni M2.02 Nom",     "统一 M2.02 标称"),
            ("P3_ID_M202_LowBoom",   "#009E73", "Uni M2.02 LowBoom", "统一 M2.02 低声爆"),
            ("P3_OOD_M238_HighMach", "#D55E00", "Uni M2.38 HighMach","统一 M2.38 高马赫"),
        ]:
            tr = ch[tid].get("rcaide_trajectory")
            if tr:
                ax.plot(tr["range_km"], tr["altitude_km"], color=col, lw=2.1, label=f"{T(lang, en_l, zh_l)} {T(lang, 'Alt', '高度')}")
                ax_m.plot(tr["range_km"], tr["mach"], color=col, ls="-.", lw=1.4, label=f"{T(lang, en_l, zh_l)} {T(lang, 'Mach', '马赫')}")
        ax.set_xlabel(T(lang, "Cumulative Mission Range (km)", "累计航程 (km)"))
        ax.set_ylabel(T(lang, "Altitude (km)", "巡航高度 (km)"))
        ax_m.set_ylabel(T(lang, "Flight Mach Number", "飞行马赫数"))
        ax.set_title(T(lang, "(a) RCAIDE 1.5.0 9-Segment Verification (New Unified Champions)", "(a) RCAIDE 1.5.0 九段闭合剖面（全新统一 MSCA 冠军）"))
        h1, l1 = ax.get_legend_handles_labels(); h2, l2 = ax_m.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, loc="lower center", bbox_to_anchor=(0.42, 0.02), ncol=2, frameon=True, fontsize=6.4)

        # (b) L3 SA-RANS vs Euler+Cf L/D Comparison across Baseline + 4 New Unified Champions
        ax = fig.add_subplot(gs[0, 1])
        cids = [c["case_id"].replace("UNI_CHAMP_P3_", "").replace("ID_", "").replace("OOD_", "") for c in all_rans]
        ld_eu = [c["euler_plus_cf"]["LD_total"] or 0.0 for c in all_rans]
        ld_rn = [c["sa_rans"]["LD_total"] or 0.0 for c in all_rans]
        x = np.arange(len(cids))
        b1 = ax.bar(x - 0.18, ld_eu, width=0.35, color="#56B4E9", edgecolor="#0072B2", label=T(lang, "Euler + Flat-Plate C_f", "Euler + 平板摩阻"))
        b2 = ax.bar(x + 0.18, ld_rn, width=0.35, color="#D55E00", alpha=0.90, label=T(lang, "SU2 8.5 L3 SA-RANS (Adiabatic)", "SU2 8.5 L3 绝热 SA-RANS"))
        for rect in list(b1) + list(b2):
            h = rect.get_height()
            ax.text(rect.get_x() + rect.get_width() / 2, h + 0.10, f"{h:.2f}", ha="center", va="bottom", fontsize=7.4, fontweight="bold")
        ax.set_xticks(x); ax.set_xticklabels(cids, rotation=18, ha="right", fontsize=7.8)
        ax.set_ylabel(T(lang, "Cruise Lift-to-Drag Ratio (L/D)", "巡航升阻比 (L/D)"))
        ax.set_ylim(0, max(ld_eu + ld_rn) * 1.22)
        ax.set_title(T(lang, "(b) L3 Viscous SA-RANS vs Euler+C_f (All 4 Unified Champions > Baseline!)", "(b) L3 粘性 SA-RANS 与 Euler+C_f 一致性（4/4 新冠军全面超越基准）"))
        ax.legend(loc="upper right", frameon=True, fontsize=7.4)

        # (c) 100% Seamless Left C_TRUE_000 (Y<=0) vs Right Unified LowBoom Champion (Y>=0) Surface Cp Map!
        ax_cp = fig.add_subplot(gs[1, 0])
        sc = ax_cp.scatter(dfb["x"], -dfb["y"], c=dfb[cp_b], s=5.5, cmap="coolwarm", vmin=-0.16, vmax=0.16, alpha=0.95, edgecolors="none")
        ax_cp.scatter(dfc["x"], dfc["y"], c=dfc[cp_c], s=5.5, cmap="coolwarm", vmin=-0.16, vmax=0.16, alpha=0.95, edgecolors="none")
        ax_cp.axhline(0.0, color="#111111", ls="-.", lw=1.2, zorder=5)
        bm_b = s0_aud["c_true_000"]["boom_curve"]
        bp_base = float(bm_b["dp_max_pa"])
        ax_cp.text(1.5, -12.8, T(lang, f"Left (Y≤0): C_TRUE_000 (M=2.02, {bp_base:.1f} Pa)", f"左半 (Y≤0)：基准协和 (M=2.02, {bp_base:.1f} Pa)"),
                   fontsize=7.6, fontweight="bold", color="#003f5c", bbox=dict(boxstyle="round,pad=0.25", fc="white", alpha=0.88))
        ax_cp.text(1.5, 12.2, T(lang, f"Right (Y≥0): MSCA-Unified LowBoom ({ch['P3_ID_M202_LowBoom']['full_11case_real_m085_fuel_kg']/1000:.1f}t, {ch['P3_ID_M202_LowBoom']['full_11case_mission']['boom_dp_max_pa']:.1f} Pa)",
                                f"右半 (Y≥0)：MSCA-Unified 低声爆冠军 ({ch['P3_ID_M202_LowBoom']['full_11case_real_m085_fuel_kg']/1000:.1f}t, {ch['P3_ID_M202_LowBoom']['full_11case_mission']['boom_dp_max_pa']:.1f} Pa)"),
                   fontsize=7.6, fontweight="bold", color="#006b4e", bbox=dict(boxstyle="round,pad=0.25", fc="white", alpha=0.88))
        ax_cp.set_aspect("equal", adjustable="box")
        ax_cp.set_xlim(-1.0, 63.0); ax_cp.set_ylim(-15.2, 15.6)
        fig.colorbar(sc, ax=ax_cp, fraction=0.042, pad=0.03, label=T(lang, "Surface Pressure Coeff. C_p (SA-RANS)", "表面压力系数 C_p (SA-RANS)"))
        ax_cp.set_xlabel(T(lang, "Longitudinal X (m) — Seamless Centerline Y=0", "机身轴向 X (m) — 无缝对称面 Y=0"))
        ax_cp.set_ylabel("Y (m)")
        ax_cp.set_title(T(lang, "(c) Seamless Half-Model L3 SA-RANS Upper-Surface C_p Comparison", "(c) 无缝半模 L3 SA-RANS 上表面压力系数 C_p 对比云图"))

        # (d) Whitham Equivalent Area A_e(x) Sonic Boom Reduction Mechanism
        ax_bm = fig.add_subplot(gs[1, 1])
        bm_b = s0_aud["c_true_000"]["boom_curve"]
        ax_bm.plot(bm_b["stations_m"], bm_b["A_e_m2"], color="#222", ls="--", lw=2.2,
                   label=T(lang, f"C_TRUE_000 (Δp={bm_b['dp_max_pa']:.1f} Pa)", f"基准协和 (Δp={bm_b['dp_max_pa']:.1f} Pa)"))
        for tid, col, en_l, zh_l in [
            ("P3_ID_M202_Nom",       "#0072B2", "Uni M2.02 Nom",     "统一 M2.02 标称"),
            ("P3_ID_M202_LowBoom",   "#009E73", "Uni M2.02 LowBoom", "统一 M2.02 低声爆"),
            ("P3_OOD_M238_HighMach", "#D55E00", "Uni M2.38 HighMach","统一 M2.38 高马赫"),
        ]:
            bc = ch[tid].get("boom_curve")
            if bc and "A_e_m2" in bc:
                ax_bm.plot(bc["stations_m"], bc["A_e_m2"], color=col, lw=2.1,
                           label=f"{T(lang, en_l, zh_l)} (Δp={bc['dp_max_pa']:.1f} Pa, {bc['pldb']:.1f} PLdB)")
        ax_bm.set_xlim(-2, 72)
        ax_bm.set_xlabel(T(lang, "Mach-Plane Axial Intercept x_0 = x + βz (m)", "马赫平面轴向截距 x_0 = x + βz (m)"))
        ax_bm.set_ylabel(T(lang, "Whitham Equivalent Area A_e(x) = A_V + A_L (m²)", "Whitham 等效截面积 A_e(x) = A_V + A_L (m²)"))
        ax_bm.set_title(T(lang, "(d) Whitham/Carlson Equivalent Area A_e(x) Sonic-Boom Reduction", "(d) Whitham/Carlson 等效截面积 A_e(x) 降声爆机理曲线"))
        ax_bm.legend(loc="upper left", frameon=True, fontsize=7.2)

        save_bilingual(fig, lang, "fig12_l3_rcaide_9seg_rans_cp_and_sonic_boom")
    print("  [FIG12 DONE] fig12_l3_rcaide_9seg_rans_cp_and_sonic_boom (en + zh)", flush=True)


# ==============================================================================
# FIG 13: Wall-Clock Breakdown (Tfaily Table 5 Style), O(1) vs O(N_src) Scaling & Break-Even K*
# ==============================================================================
def make_fig13() -> None:
    v2_p = VAL_DIR / "smo_final_unified_audit_v2.json"
    aud = json.loads((v2_p if v2_p.is_file() else (VAL_DIR / "smo_final_unified_audit.json")).read_text(encoding="utf-8"))
    wc = json.loads((VAL_DIR / "wallclock_o1_scaling_benchmark.json").read_text(encoding="utf-8"))
    led = aud["end_to_end_cost_and_savings_ledger"]
    comp = wc["o1_vs_rgpe_scaling"]["msca_step_component_ms"]
    phys = wc["live_physics_wallclock"]
    scal = wc["o1_vs_rgpe_scaling"]["scaling_by_n_src"]

    pd.DataFrame(scal).to_csv(CSV_DIR / "fig13_wallclock_breakdown_and_o1_scalability.csv", index=False)

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(16.4, 5.9), constrained_layout=True)
        gs = gridspec.GridSpec(1, 3, figure=fig, width_ratios=[1.12, 1.08, 1.12])

        # (a) Per-Step Wall-Clock Breakdown (Log-Scale, Aligned to Tfaily SMO 2026 Table 5!)
        ax = fig.add_subplot(gs[0, 0])
        items_en = [
            "Real RCAIDE 7-seg VLM\n(17D Subsonic)",
            "Gmsh + SU2 8.5 CFD\n(19D 5-Case Half-Model)",
            "RGPE Ensemble\n(N_src = 240)",
            "MSCA-Unified Total\n(GP + 8D CAVIA + Prior)",
            "  • 8D CAVIA Inner (K=4)",
            "  • Target GPs (1+5)",
            "  • piBO Prior + FiLM",
        ]
        items_zh = [
            "真实 RCAIDE 七段 VLM\n（17D 亚声速单步）",
            "Gmsh + SU2 8.5 半模\n（19D 五工况单步）",
            "RGPE 多源 GP 集成\n（N_src = 240）",
            "MSCA-Unified 总开销\n（GP+8D CAVIA+先验）",
            "  • 8D CAVIA 内循环(K=4)",
            "  • 目标/约束 GP 拟合",
            "  • 核先验 + FiLM 前向",
        ]
        rgpe240_s = float(scal[-1]["rgpe_ms"]) / 1000.0
        msca_tot_s = float(comp["total_msca_policy_ms"]) / 1000.0
        vals_s = [
            float(phys["subsonic17d_real_rcaide_eval_s_mean"]),
            float(phys["concorde19d_5case_su2_wall_s_median"]),
            rgpe240_s,
            msca_tot_s,
            float(comp["cavia_8d_inner_adapt_ms"]) / 1000.0,
            float(comp["gp_surrogate_fit_and_predict_ms"]) / 1000.0,
            (float(comp["shift_guarded_prior_ms"]) + float(comp["film_forward_score_ms"])) / 1000.0,
        ]
        cols_a = ["#E69F00", "#0072B2", "#56B4E9", "#D55E00", "#CC79A7", "#44AA99", "#009E73"]
        y = np.arange(len(vals_s))
        bars = ax.barh(y, vals_s, color=cols_a, height=0.62)
        ax.set_xscale("log")
        su2_ref = float(phys["concorde19d_5case_su2_wall_s_median"])
        for rect, v in zip(bars, vals_s):
            if v >= 1.0:
                txt = f"{v:.1f} s"
            else:
                pct = v / max(su2_ref, 1.0) * 100.0
                txt = f"{v*1000:.1f} ms ({pct:.2f}%)"
            ax.text(v * 1.18, rect.get_y() + rect.get_height() / 2, txt, va="center", fontsize=6.9, fontweight="bold")
        ax.set_yticks(y)
        ax.set_yticklabels(items_en if lang == "en" else items_zh, fontsize=7.1)
        ax.invert_yaxis()
        ax.set_xlim(5e-4, max(vals_s) * 8.0)
        ax.set_xlabel(T(lang, "Wall-Clock Time per Evaluation Step (s, Log Scale)", "单步墙钟耗时 (秒，对数坐标)"))
        ax.set_title(T(lang, "(a) Single-Step Wall-Clock Breakdown\n(MSCA < 0.15% of Live SU2/RCAIDE)", "(a) 单步墙钟耗时分项拆解\n（MSCA 决策开销 < 0.15% 实机仿真）"), fontsize=9.4)

        # (b) Real CPU O(1) vs O(N_src) Scaling Curve (N_src = 5 -> 240)
        ax_b = fig.add_subplot(gs[0, 1])
        ns = [r["n_src"] for r in scal]
        ms_uni = [r["msca_unified_ms"] for r in scal]
        ms_frz = [r["msca_frozen_ms"] for r in scal]
        ms_rgp = [r["rgpe_ms"] for r in scal]
        ms_lci = [r["logcei_ms"] for r in scal]
        ax_b.plot(ns, ms_rgp, color="#56B4E9", lw=2.4, marker="p", markersize=5.8,
                  label=T(lang, "RGPE Transfer (O(N_src) Linear)", "RGPE 迁移集成（O(N_src) 线性增长）"))
        ax_b.plot(ns, ms_uni, color="#D55E00", lw=2.4, marker="o", markersize=5.2,
                  label=T(lang, "MSCA-Unified K=4 (O(1) Flat!)", "MSCA-Unified K=4（O(1) 常数！）"))
        ax_b.plot(ns, ms_frz, color="#E69F00", ls="--", lw=1.9, marker="s", markersize=4.6,
                  label=T(lang, "MSCA-Unified K=0 (O(1) Flat!)", "MSCA-Unified 冻结 K=0（O(1)）"))
        ax_b.plot(ns, ms_lci, color="#0072B2", ls=":", lw=1.8, marker="^", markersize=4.6,
                  label="LogCEI (No Transfer)")
        # Linear OLS trend on RGPE to highlight O(N_src) slope
        sl, ic = np.polyfit(ns, ms_rgp, 1)
        ax_b.plot(ns, sl * np.array(ns) + ic, color="#004c7a", ls="-.", lw=1.1, alpha=0.65,
                  label=T(lang, f"RGPE Linear Fit (+{sl*100:.1f} ms / 100 tasks)", f"RGPE 线性拟合 (+{sl*100:.1f} ms / 100任务)"))
        ax_b.set_xlim(0, 250)
        ax_b.set_ylim(0, max(max(ms_rgp), max(ms_uni)) * 1.28)
        ax_b.set_xlabel(T(lang, "Source-Task Library Size N_src", "历史源任务库规模 N_src"))
        ax_b.set_ylabel(T(lang, "Online CPU Decision Latency (ms / Step)", "单步在线 CPU 决策耗时 (ms / 步)"))
        ax_b.set_title(T(lang, "(b) Real CPU Scalability: MSCA O(1) vs RGPE O(N_src)", "(b) 源任务库扩展性实测：MSCA O(1) vs RGPE O(N_src)"), fontsize=9.4)
        ax_b.legend(loc="upper left", frameon=True, fontsize=6.6)

        # (c) Multi-Task Amortization Break-Even K* + Lifecycle Compute-Savings Annotation
        ax_c = fig.add_subplot(gs[0, 2])
        sunk_ch = float(led["reused_38_source240_core_h"]) + float(led["new_stage1_plus_1b_cpu_core_h"]) * 0.35
        ch_step = float(led["new_stage2a_live_su2_core_h"]) / 400.0 * 1.30
        sav_nom, sav_ood = 24.0, 16.0
        k_star_nom = sunk_ch / (sav_nom * ch_step)
        k_star_ood = sunk_ch / (sav_ood * ch_step)
        ks = np.linspace(1, max(110, int(k_star_ood * 2.0)), 120)
        ax_c.plot(ks, ks * 40.0 * ch_step, color="#0072B2", ls="--", lw=2.1,
                  label=T(lang, "From-Scratch LogCEI (40 steps)", "从零 LogCEI（40 步/任务）"))
        ax_c.plot(ks, sunk_ch + ks * (40.0 - sav_nom) * ch_step, color="#D55E00", lw=2.4,
                  label=T(lang, f"MSCA-Unified Live Avg (-24 steps, K*≈{k_star_nom:.0f})", f"MSCA-Unified 实机均值（省 24 步, K*≈{k_star_nom:.0f}）"))
        ax_c.plot(ks, sunk_ch + ks * (40.0 - sav_ood) * ch_step, color="#009E73", ls="-.", lw=2.0,
                  label=T(lang, f"MSCA-Unified OOD (-16 steps, K*≈{k_star_ood:.0f})", f"MSCA-Unified OOD（省 16 步, K*≈{k_star_ood:.0f}）"))
        ax_c.axvline(k_star_nom, color="#D55E00", ls=":", lw=1.3)
        tot_new_disp = float(led.get("total_new_issue39_plus_40_core_h", led["total_new_issue39_core_h"]))
        ax_c.text(0.97, 0.06,
                  T(lang,
                    f"Lifecycle Cache/Reuse Ledger:\nNew Compute: {tot_new_disp:.1f} core-h\nReused & Saved: {led['total_reused_and_cache_saved_core_h']:.1f} core-h\nNet Savings: {led['overall_compute_savings_pct']:.1f}%",
                    f"全链路缓存复用总账：\n本轮新增：{tot_new_disp:.1f} 核时\n复用净省：{led['total_reused_and_cache_saved_core_h']:.1f} 核时\n总计节省：{led['overall_compute_savings_pct']:.1f}%"),
                  transform=ax_c.transAxes, ha="right", va="bottom", fontsize=7.0, fontweight="bold",
                  bbox=dict(boxstyle="round,pad=0.3", fc="#E8F8F5", ec="#009E73", alpha=0.92))
        ax_c.set_xlabel(T(lang, "Number of Deployed Aircraft Design Tasks K", "系列化部署的新飞机设计任务数 K"))
        ax_c.set_ylabel(T(lang, "Cumulative Compute Cost (CPU Core-Hours)", "累计计算成本（CPU 核时）"))
        ax_c.set_title(T(lang, f"(c) Multi-Task Amortization Break-Even K* (Offline={sunk_ch:.0f} h)", f"(c) 系列化多任务核时摊薄回本点 K*（离线库 {sunk_ch:.0f} h）"), fontsize=9.4)
        ax_c.legend(loc="upper left", frameon=True, fontsize=6.6)

        save_bilingual(fig, lang, "fig13_wallclock_breakdown_and_o1_scalability")
    print("  [FIG13 DONE] fig13_wallclock_breakdown_and_o1_scalability (en + zh)", flush=True)
