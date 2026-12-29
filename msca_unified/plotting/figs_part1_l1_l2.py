# -*- coding: utf-8 -*-
"""SMO Bilingual Figures 01-06 (Architecture, XDSM & Airframes, Cross-Task Infeasibility, L1 Math, L2 RCAIDE)."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
from typing import Any

import matplotlib.gridspec as gridspec
import matplotlib.patches as patches
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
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
    MSCA1_RO,
    MSCA2_RO,
    VAL_DIR,
    T,
    arm_style,
    save_bilingual,
    set_lang_rc,
)
from concorde_airframe_v2 import (
    ConcordeDesign19D,
    L_FUSE_FIXED,
    X_ROOT_FIXED,
    X_TE_ROOT_FIXED,
    compute_concorde_v2_planform,
    fuselage_section_profiles,
)
from mission_concorde_5d import CONSTRAINT_NAMES_V2
from stage0b_equal_area_audit import _vtail_side_polygon


def _box(ax, x, y, w, h, text, fc="#F0F4F8", ec="#0072B2", lw=1.4, fs=8.2, bold=False, tc="#111111"):
    rect = FancyBboxPatch(
        (x, y), w, h, boxstyle="round,pad=0.015,rounding_size=0.025",
        facecolor=fc, edgecolor=ec, linewidth=lw, zorder=3,
    )
    ax.add_patch(rect)
    ax.text(
        x + w / 2, y + h / 2, text, ha="center", va="center",
        fontsize=fs, fontweight=("bold" if bold else "normal"), color=tc, zorder=4,
    )


def _arrow(ax, x0, y0, x1, y1, color="#333333", lw=1.35, ls="-", rad=0.0):
    arr = FancyArrowPatch(
        (x0, y0), (x1, y1),
        arrowstyle="-|>,head_length=5.5,head_width=3.2",
        connectionstyle=f"arc3,rad={rad}",
        color=color, linewidth=lw, linestyle=ls, zorder=5,
    )
    ax.add_patch(arr)


# ==============================================================================
# FIG 01: Unified MSCA Architecture, Feasibility-Adaptive Annealing & Shift-Guarded Prior
# ==============================================================================
def make_fig01() -> None:
    s1_aud = json.loads((VAL_DIR / "stage1_unified_offline_audit.json").read_text(encoding="utf-8"))
    p_l1 = float(s1_aud["level1_math_90tasks"]["ellipsoid"]["learned_p_ann"])
    p_l2 = float(s1_aud["level2_subsonic17d_96tasks"]["frozen_ckpts"]["msca_unified_subsonic17d"]["p_ann"])
    p_l3 = float(s1_aud["level3_concorde19d_172tasks"]["frozen_ckpt"]["learned_p_ann"])

    # Source CSV for annealing schedules
    ts = np.arange(0, 41)
    B = 40.0
    lam_nom = [1.0 if t < 10 else max(0.0, 1.0 - ((t - 10) / (B - 10)) ** p_l3) for t in ts]
    lam_shift = [1.0 if t < 24 else max(0.0, 1.0 - ((t - 24) / (B - 24)) ** p_l3) for t in ts]
    lam_iter = [max(0.0, 1.0 - t / B) ** 1.5 for t in ts]
    pd.DataFrame(dict(step=ts, lam_ann_nominal_tsat10=lam_nom, lam_ann_shift_tsat24=lam_shift, lam_iter_fixed=lam_iter)).to_csv(
        CSV_DIR / "fig01_msca_unified_architecture.csv", index=False
    )

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(15.4, 8.6), constrained_layout=True)
        gs = gridspec.GridSpec(2, 2, figure=fig, height_ratios=[1.35, 1.0], width_ratios=[1.15, 1.0])

        # Top row (spanning both columns): Clean block diagram of Unified MSCA
        ax = fig.add_subplot(gs[0, :])
        ax.set_xlim(0, 1.0)
        ax.set_ylim(0, 1.0)
        ax.axis("off")

        _box(ax, 0.015, 0.62, 0.175, 0.30,
             T(lang,
               "Online Prefix $D_t$\n$(U_{1:t}, y_{1:t}, g_{1:t})$\n+ Candidate Menu $C_t$\n($M$=256, any $d$, any $K_c$)",
               "在线已观测前缀 $D_t$\n$(U_{1:t}, y_{1:t}, g_{1:t})$\n+ 连续候选菜单 $C_t$\n($M$=256，任意维 $d$ / $K_c$)"),
             fc="#EBF5FB", ec="#0072B2", bold=True, fs=7.9)

        _box(ax, 0.225, 0.62, 0.215, 0.30,
             T(lang,
               "Shared Single-Scale Log Atoms\nRank-Normal Obj GP + $K_c$ Constr GPs\n$S_t = \\mathrm{std}(L_{\\mathrm{CEI}}(C_t)) + \\varepsilon$\n$\\rightarrow\\ \\tilde{\\ell}_{\\mathrm{EI}},\\ \\tilde{\\ell}_{\\mathrm{EVR}},\\ \\tilde{\\ell}_{\\mathrm{PoF},1..K_c},\\ \\tilde{\\sigma}_F$",
               "共享单尺度对数解析原子\n秩正态目标 GP + $K_c$ 约束 GP\n$S_t = \\mathrm{std}(L_{\\mathrm{CEI}}(C_t)) + \\varepsilon$\n$\\rightarrow\\ \\tilde{\\ell}_{\\mathrm{EI}},\\ \\tilde{\\ell}_{\\mathrm{EVR}},\\ \\tilde{\\ell}_{\\mathrm{PoF},1..K_c},\\ \\tilde{\\sigma}_F$"),
             fc="#F4F6F7", ec="#2E4053", fs=7.7)

        _box(ax, 0.015, 0.14, 0.175, 0.36,
             T(lang,
               "Task Physics $\\tilde{\\tau} \\in \\mathbb{R}^{d_\\tau}$\n+ Train Source Bank $\\mathcal{B}_{\\mathrm{src}}$\n$\\{(\\tilde{\\tau}_j, u_j^*)\\}$ (Zero Leakage)\nNearest-$m=8$ Retrieval",
               "无量纲任务特征 $\\tilde{\\tau} \\in \\mathbb{R}^{d_\\tau}$\n+ Train 源任务最优库 $\\mathcal{B}_{\\mathrm{src}}$\n$\\{(\\tilde{\\tau}_j, u_j^*)\\}$（零测试泄漏）\n最近邻 $m=8$ 相似度检索"),
             fc="#FEF5E7", ec="#E69F00", bold=True, fs=7.8)

        _box(ax, 0.225, 0.14, 0.215, 0.36,
             T(lang,
               "MMAML Residual FiLM + CAVIA\nTask Enc $\\tilde{\\tau}\\rightarrow z_\\tau$; 8D Latent $\\phi_\\tau$\n2-Layer LN(48) + Bounded FiLM\nInner iMAML Prox + LOO Rollback\n$\\rightarrow\\ \\delta_{\\mathrm{raw}} \\in \\mathbb{R}^{3+K_c}$",
               "MMAML 有界残差 FiLM + CAVIA\n任务编码 $\\tilde{\\tau}\\rightarrow z_\\tau$；8D 潜变量 $\\phi_\\tau$\n2 层 LN(48) + 零初始化有界 FiLM\n内循环 iMAML 近端 + LOO 回滚\n$\\rightarrow\\ \\delta_{\\mathrm{raw}} \\in \\mathbb{R}^{3+K_c}$"),
             fc="#FDEDEC", ec="#D55E00", fs=7.6)

        _box(ax, 0.478, 0.56, 0.225, 0.36,
             T(lang,
               "Upgrade (1): Feasibility-Adaptive\nBudget Annealing Gate $\\lambda_{\\mathrm{ann}}(t)$\n$n_{\\mathrm{feas}} < N_{\\mathrm{sat}}=4\\ \\Rightarrow\\ \\lambda_{\\mathrm{ann}} \\equiv 1.0$\n$n_{\\mathrm{feas}} \\geq 4\\ \\Rightarrow\\ 1 - \\tilde{s}(t)^{p_{\\mathrm{ann}}} \\rightarrow 0$\n$w_k = \\exp(\\ln 4 \\cdot \\tanh(\\lambda_{\\mathrm{ann}} \\delta_k))$",
               "核心升级 (1)：可行性自适应\n预算退火门控 $\\lambda_{\\mathrm{ann}}(t)$\n$n_{\\mathrm{feas}} < N_{\\mathrm{sat}}=4\\ \\Rightarrow\\ \\lambda_{\\mathrm{ann}} \\equiv 1.0$\n$n_{\\mathrm{feas}} \\geq 4\\ \\Rightarrow\\ 1 - \\tilde{s}(t)^{p_{\\mathrm{ann}}} \\rightarrow 0$\n$w_k = \\exp(\\ln 4 \\cdot \\tanh(\\lambda_{\\mathrm{ann}} \\delta_k))$"),
             fc="#E8F8F5", ec="#009E73", bold=True, fs=7.6)

        _box(ax, 0.478, 0.14, 0.225, 0.36,
             T(lang,
               "Upgrade (2): Shift-Guarded\nArchitecture-Agnostic $\\pi$BO Prior\n$\\Phi_{\\mathrm{prior}}(x|\\tau) = \\log\\sum w_j e^{-\\|x-u_j^*\\|^2/(2\\sigma^2 d)}$\nOnline Guard $\\eta_{\\mathrm{prior}}(D_t) = \\eta_{\\mathrm{dist}}\\cdot\\eta_{\\mathrm{emp}}$\n(Zero Extra Neural Params!)",
               "核心升级 (2)：偏移保护的\n构型无关 $\\pi$BO 核设计先验\n$\\Phi_{\\mathrm{prior}}(x|\\tau) = \\log\\sum w_j e^{-\\|x-u_j^*\\|^2/(2\\sigma^2 d)}$\n在线偏移门控 $\\eta_{\\mathrm{prior}}(D_t) = \\eta_{\\mathrm{dist}}\\cdot\\eta_{\\mathrm{emp}}$\n（零额外神经参数，任意维通用）"),
             fc="#F5EEF8", ec="#884EA0", bold=True, fs=7.5)

        _box(ax, 0.742, 0.32, 0.242, 0.58,
             T(lang,
               "Unified Explicit Acquisition $\\alpha_{\\mathrm{MSCA}}$\n\n$I_{\\mathrm{feas}}(w_{\\mathrm{EI}}\\tilde{\\ell}_{\\mathrm{EI}} + w_{\\mathrm{exp}}\\tilde{\\sigma}_F)$\n$+ (1-I_{\\mathrm{feas}})w_{\\mathrm{EVR}}\\tilde{\\ell}_{\\mathrm{EVR}} + \\sum_k \\gamma_k\\tilde{\\ell}_{\\mathrm{PoF},k}$\n$+ \\lambda_{\\mathrm{ann}}(t)\\,\\eta_{\\mathrm{prior}}\\,w_{\\mathrm{prior}}\\,\\tilde{\\Phi}_{\\mathrm{prior}}$\n\nDual Exact Degeneration:\n(1) $\\theta=\\theta_0,\\ w_{\\mathrm{pri}}=0\\ \\Rightarrow\\ \\mathrm{LogCEI}$\n(2) $t\\rightarrow B\\ (\\mathrm{sat.})\\ \\Rightarrow\\ \\lambda_{\\mathrm{ann}}\\rightarrow 0\\ \\Rightarrow\\ \\mathrm{LogCEI}$",
               "统一显式单调采集函数 $\\alpha_{\\mathrm{MSCA}}$\n\n$I_{\\mathrm{feas}}(w_{\\mathrm{EI}}\\tilde{\\ell}_{\\mathrm{EI}} + w_{\\mathrm{exp}}\\tilde{\\sigma}_F)$\n$+ (1-I_{\\mathrm{feas}})w_{\\mathrm{EVR}}\\tilde{\\ell}_{\\mathrm{EVR}} + \\sum_k \\gamma_k\\tilde{\\ell}_{\\mathrm{PoF},k}$\n$+ \\lambda_{\\mathrm{ann}}(t)\\,\\eta_{\\mathrm{prior}}\\,w_{\\mathrm{prior}}\\,\\tilde{\\Phi}_{\\mathrm{prior}}$\n\n双精确退化定理：\n(1) $\\theta=\\theta_0,\\ w_{\\mathrm{pri}}=0\\ \\Rightarrow$ 精确 LogCEI\n(2) $t\\rightarrow B$（饱和）$\\Rightarrow\\ \\lambda_{\\mathrm{ann}}\\rightarrow 0\\ \\Rightarrow$ LogCEI"),
             fc="#FDFEFE", ec="#D55E00", lw=2.1, bold=True, fs=7.5)

        _box(ax, 0.742, 0.06, 0.242, 0.18,
             T(lang,
               "Orthogonal WarmStart-MSCA (in B)\nTop-3 Train Optima + Early-Abort Guard",
               "正交模式 WarmStart-MSCA（计入预算 B）\nTop-3 源最优注入 + 偏移提前熔断护栏"),
             fc="#EAFAF1", ec="#009E73", lw=1.4, fs=7.5)

        _arrow(ax, 0.190, 0.77, 0.225, 0.77, "#0072B2")
        _arrow(ax, 0.190, 0.32, 0.225, 0.32, "#E69F00")
        _arrow(ax, 0.102, 0.62, 0.102, 0.50, "#555555", ls=":")
        _arrow(ax, 0.440, 0.77, 0.478, 0.74, "#2E4053")
        _arrow(ax, 0.440, 0.36, 0.478, 0.64, "#D55E00")
        # Clean orthogonal bottom routing from Source Bank (Box 3) to piBO Prior (Box 6) below Box 4!
        ax.plot([0.102, 0.102, 0.590], [0.14, 0.055, 0.055], color="#884EA0", lw=1.4, zorder=2)
        _arrow(ax, 0.590, 0.055, 0.590, 0.14, "#884EA0", lw=1.4)
        _arrow(ax, 0.703, 0.74, 0.742, 0.68, "#009E73")
        _arrow(ax, 0.703, 0.32, 0.742, 0.48, "#884EA0")
        _arrow(ax, 0.863, 0.32, 0.863, 0.24, "#009E73", ls="--")

        ax.set_title(
            T(lang,
              "(a) Unified MSCA Architecture: Dimension-Agnostic FiLM + Multi-Constraint CAVIA + Feasibility Annealing + Shift-Guarded Kernel Prior",
              "(a) 统一 MSCA 显式采集架构：构型无关 FiLM + 多约束 CAVIA + 可行性饱和退火 + 偏移保护核设计先验"),
            fontsize=10.6, pad=4,
        )

        # Bottom-Left: Feasibility-Adaptive Annealing vs Fixed Iteration Decay
        ax_b = fig.add_subplot(gs[1, 0])
        ax_b.plot(ts, lam_nom, color="#009E73", lw=2.4,
                  label=T(lang, f"MSCA-Unified Nominal (t_sat=10, p_ann={p_l3:.2f})", f"MSCA-Unified 标称任务（t_sat=10, p_ann={p_l3:.2f}）"))
        ax_b.plot(ts, lam_shift, color="#D55E00", lw=2.4,
                  label=T(lang, f"MSCA-Unified HiddenShift (t_sat=24: holds λ≡1!)", f"MSCA-Unified 隐含偏移（t_sat=24：未饱和锁定 λ≡1！）"))
        ax_b.plot(ts, lam_iter, color="#332288", ls="--", lw=2.0,
                  label=T(lang, "Fixed IterDecay (ICLR'26): (1−t/B)^1.5", "固定步数衰减（ICLR'26）：(1−t/B)^1.5"))
        ax_b.axvspan(6, 24, color="#D55E00", alpha=0.07)
        ax_b.annotate(
            T(lang, "Infeasible recovery:\nλ_ann ≡ 1.0 held\n(IterDecay already <0.3)", "不可行破冰期：\nλ_ann ≡ 1.0 满功率引导\n（固定衰减已跌破 0.3）"),
            xy=(17, 1.0), xytext=(13.5, 0.42),
            arrowprops=dict(arrowstyle="->", color="#D55E00", lw=1.3),
            fontsize=7.6, color="#A04000", bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#D55E00", alpha=0.9),
        )
        ax_b.axvline(40, color="#111111", ls=":", lw=1.2)
        ax_b.set_xlim(0, 41)
        ax_b.set_ylim(-0.04, 1.12)
        ax_b.set_xlabel(T(lang, "Evaluation Step t (Budget B = 40)", "评估步数 t（总预算 B = 40）"))
        ax_b.set_ylabel(T(lang, "Modulation / Prior Gate λ(t)", "调制与先验退火门控 λ(t)"))
        ax_b.set_title(
            T(lang,
              f"(b) Feasibility-Adaptive Annealing vs Fixed Decay (Learned p_ann: L1={p_l1:.2f}, L2={p_l2:.2f}, L3={p_l3:.2f})",
              f"(b) 可行性自适应退火 vs 固定步数衰减（学得 p_ann：L1={p_l1:.2f}, L2={p_l2:.2f}, L3={p_l3:.2f}）"),
        )
        ax_b.legend(loc="lower left", frameon=True, fontsize=7.3)

        # Bottom-Right: Shift-Guard eta_prior & WarmStart Early-Abort Decision Region
        ax_c = fig.add_subplot(gs[1, 1])
        d_rms = np.linspace(0.0, 2.5, 200)
        eta_dist = np.exp(-np.maximum(0.0, d_rms - 0.85) ** 2 / (2.0 * 0.65 ** 2))
        ax_c.plot(d_rms, eta_dist, color="#0072B2", lw=2.3,
                  label=T(lang, "Distance Gate η_dist(d_min): 0 feas / prior match", "距离门控 η_dist(d_min)（标称匹配）"))
        ax_c.plot(d_rms, eta_dist * 0.55, color="#E69F00", ls="--", lw=2.0,
                  label=T(lang, "Empirical Guard η_prior (1/2 prior pts infeasible)", "实测偏移门控（先验区部分不可行）"))
        ax_c.plot(d_rms, eta_dist * 0.15, color="#D55E00", ls="-.", lw=2.1,
                  label=T(lang, "Severe Hidden Shift (all prior pts worse than Sobol)", "严重隐含偏移（先验区全劣于全局探索）"))
        ax_c.axvline(0.85, color="#444444", ls=":", lw=1.1)
        ax_c.text(0.88, 0.88, T(lang, "OOD threshold\nd_0 = 0.85", "外推阈值\nd_0 = 0.85"), fontsize=7.5, color="#333333")
        ax_c.set_xlim(0, 2.5)
        ax_c.set_ylim(-0.04, 1.12)
        ax_c.set_xlabel(T(lang, "Normalized Task Distance to Nearest Train Task d_min", "目标任务至最近训练源任务的归一化距离 d_min"))
        ax_c.set_ylabel(T(lang, "Prior Trust Gate η_prior ∈ [0, 1]", "核设计先验信任门控 η_prior ∈ [0, 1]"))
        ax_c.set_title(T(lang, "(c) Online Shift-Guard Gate η_prior(D_t) Preventing Negative Transfer", "(c) 在线偏移保护门控 η_prior(D_t) 防负迁移机制"))
        ax_c.legend(loc="lower left", frameon=True, fontsize=7.2)

        save_bilingual(fig, lang, "fig01_msca_unified_architecture")
    print("  [FIG01 DONE] fig01_msca_unified_architecture (en + zh)", flush=True)


# ==============================================================================
# FIG 02: Standard MDO XDSM + 17D Subsonic & 19D Equal-Area Concorde Airframes
# ==============================================================================
def make_fig02() -> None:
    d_base = ConcordeDesign19D()
    pf_b = compute_concorde_v2_planform(d_base)
    xf = np.linspace(0.0, L_FUSE_FIXED, 200)
    ry_b, rz_b, zcl_b = fuselage_section_profiles(xf, d_base)
    vx_b, vz_b = _vtail_side_polygon(d_base, pf_b)

    # Save concise platform specs CSV
    pd.DataFrame([
        dict(platform="Level2_Subsonic17D", dim=17, tau_dim=6, n_constraints=4, solver="RCAIDE_v0.3_VLM_7seg", ref_area_m2="var_400_850", mach_range="0.60-0.85"),
        dict(platform="Level3_Concorde19D", dim=19, tau_dim=5, n_constraints=5, solver="Gmsh+SU2_8.5_HalfModel+RCAIDE1.5+Whitham", ref_area_m2="358.25_fixed", mach_range="1.25-2.40"),
    ]).to_csv(CSV_DIR / "fig02_mdo_xdsm_and_airframes.csv", index=False)

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(15.4, 8.8), constrained_layout=True)
        gs = gridspec.GridSpec(2, 2, figure=fig, height_ratios=[1.25, 1.0], width_ratios=[1.15, 1.0])

        # Panel (a): Standard XDSM Diagonal Architecture (spanning top-left & bottom-left)
        ax = fig.add_subplot(gs[:, 0])
        ax.set_xlim(-0.02, 1.02)
        ax.set_ylim(-0.02, 1.02)
        ax.axis("off")

        nodes = [
            (0.03, 0.82, 0.22, 0.12, "#D55E00", "#FDEDEC",
             T(lang, "0. Unified MSCA\nMeta-Optimizer\n(FiLM+CAVIA+λ_ann+Φ_pri)", "0. 统一 MSCA\n元优化器\n(FiLM+CAVIA+退火+先验)")),
            (0.21, 0.65, 0.21, 0.12, "#0072B2", "#EBF5FB",
             T(lang, "1. Geometry & L0\n17D Wing/Fuse or\n19D Equal-Area STL", "1. 参数化几何与 L0\n17D 翼身参数 / 19D\n等面积无缝半模 STL")),
            (0.39, 0.48, 0.21, 0.12, "#009E73", "#E8F8F5",
             T(lang, "2. Aerodynamics\nVLM (17D) / Half-Model\nSU2 CFD + L3 SA-RANS", "2. 气动求解器\nVLM (17D) / 半模\nSU2 CFD + L3 RANS")),
            (0.57, 0.31, 0.21, 0.12, "#E69F00", "#FEF5E7",
             T(lang, "3. Propulsion, Mass\n& Mission Closure\n(7-seg / 9-seg RCAIDE)", "3. 推进/质量与任务闭合\n7段 (17D) / 9段 (19D)\nRCAIDE MTOW 迭代")),
            (0.75, 0.14, 0.22, 0.12, "#884EA0", "#F5EEF8",
             T(lang, "4. Stability & Boom\nSM_low/cr, Cn_β, TOFL\nWhitham/Carlson Δp_max", "4. 操稳与声爆评估\n纵航向静稳定、起降\nWhitham/Carlson 声爆")),
        ]
        # Draw XDSM dataflow lines (upper triangle = feedforward, lower = feedback)
        for i in range(len(nodes)):
            xi, yi, wi, hi, ec, fc, txt = nodes[i]
            _box(ax, xi, yi, wi, hi, txt, fc=fc, ec=ec, lw=1.8, fs=7.5, bold=True)
            if i < len(nodes) - 1:
                xn, yn, wn, hn, *_ = nodes[i + 1]
                # Horizontal right then vertical down (classic XDSM feedforward)
                ax.plot([xi + wi, xn + wn / 2], [yi + hi / 2, yi + hi / 2], color="#444444", lw=1.2, zorder=1)
                _arrow(ax, xn + wn / 2, yi + hi / 2, xn + wn / 2, yn + hn, "#444444", lw=1.2)

        # Off-diagonal XDSM data labels (upper right feedforward)
        _box(ax, 0.44, 0.85, 0.26, 0.065, T(lang, "$x_t \\in [0,1]^d$, Task $\\tilde{\\tau}$", "候选构型 $x_t \\in [0,1]^d$，任务 $\\tilde{\\tau}$"), fc="#FFFFFF", ec="#888888", lw=0.9, fs=7.2)
        _box(ax, 0.62, 0.68, 0.26, 0.065, T(lang, "S_ref, MAC, A_V(x), Mesh", "参考面积、MAC、体分布与网格"), fc="#FFFFFF", ec="#888888", lw=0.9, fs=7.1)
        _box(ax, 0.72, 0.51, 0.26, 0.065, T(lang, "C_L, C_D, C_m, x_ac(M)", "气动极曲线与焦点随马赫移动"), fc="#FFFFFF", ec="#888888", lw=0.9, fs=7.1)

        # Feedback loop from disciplines 3 & 4 back to Optimizer 0 (lower left!)
        ax.plot([0.75, 0.14], [0.20, 0.20], color="#D55E00", lw=1.5, ls="--", zorder=1)
        _arrow(ax, 0.14, 0.20, 0.14, 0.82, "#D55E00", lw=1.5, ls="--")
        _box(ax, 0.04, 0.38, 0.27, 0.09,
             T(lang, "Feedback: Fuel y_t,\nConstraints g_1..Kc, V_t", "闭环反馈：任务燃耗 y_t、\n物理约束向量 g_1..Kc 与违约 V_t"),
             fc="#FDEDEC", ec="#D55E00", lw=1.2, fs=7.4, bold=True)

        # Coupled MTOW loop indicator between 2-3-4
        ax.plot([0.57, 0.495], [0.37, 0.37], color="#009E73", lw=1.3, ls=":", zorder=1)
        _arrow(ax, 0.495, 0.37, 0.495, 0.48, "#009E73", lw=1.3, ls=":")
        ax.text(0.495, 0.335, T(lang, "MTOW/Trim\nClosure", "MTOW/配平\n耦合闭合"), fontsize=6.9, color="#006b4e", ha="center", va="top")

        ax.set_title(
            T(lang, "(a) Standard MDO XDSM Coupling Architecture (Unified Across 17D Subsonic & 19D Supersonic)",
              "(a) 标准多学科设计优化 XDSM 耦合架构（17D 亚声速与 19D 超声速统一闭环）"),
            fontsize=10.2,
        )

        # Panel (b): Level 2 17D Subsonic Transport Planform Schematic (Parametric Geometry)
        ax_sub = fig.add_subplot(gs[0, 1])
        # Canonical B737/A320-class 17D transport top-view planform (reference x0, NaN-free!)
        L_s = 38.0
        xf_s = np.linspace(0.0, L_s, 200)
        nose_r = 1.95 * np.sin(0.5 * np.pi * np.clip(xf_s / 6.0, 0.0, 1.0))
        tail_r = 1.95 * np.maximum(0.0, 1.0 - np.maximum(0.0, (xf_s - 29.0) / 9.0) ** 1.35)
        rf_s = np.where(xf_s < 6.0, nose_r, np.where(xf_s <= 29.0, 1.95, tail_r))
        ax_sub.fill_between(xf_s, -rf_s, rf_s, color="#D6EAF8", edgecolor="#0072B2", lw=1.4, zorder=3)
        # Cranked trapezoidal wing (root -> kink -> tip)
        wy = np.array([1.95, 6.2, 17.8])
        w_le = np.array([13.2, 15.8, 22.8])
        w_te = np.array([20.6, 20.6, 24.7])
        for sgn in (-1.0, 1.0):
            ax_sub.fill(np.concatenate([w_le, w_te[::-1]]), sgn * np.concatenate([wy, wy[::-1]]), color="#56B4E9", alpha=0.45, edgecolor="#0072B2", lw=1.5)
            # Horizontal tail
            hy = np.array([0.8, 6.4])
            h_le = np.array([31.5, 34.8]); h_te = np.array([35.0, 36.4])
            ax_sub.fill(np.concatenate([h_le, h_te[::-1]]), sgn * np.concatenate([hy, hy[::-1]]), color="#AED6F1", alpha=0.7, edgecolor="#0072B2", lw=1.2)
            # Underwing turbofan nacelles
            ax_sub.add_patch(patches.Rectangle((13.4, sgn * 5.6 - 0.75), 3.6, 1.5, fc="#E69F00", ec="#7E5109", lw=1.1, zorder=4))
        ax_sub.annotate(T(lang, "17D Vars: W/S, AR, 3 Tapers,\n2 Sweeps, η_kink, Twists, t/c,\nT/W, Fineness, H-Tail Vol.",
                          "17D 变量：翼载、展弦比、3 尖削比、\n内外后掠、折转站位、扭转/上反、\n相对厚度、推重比、机身细长比、平尾容积"),
                        xy=(18.0, 10.5), xytext=(1.0, 12.0), fontsize=7.3,
                        bbox=dict(boxstyle="round,pad=0.3", fc="#FEF9E7", ec="#E69F00"))
        ax_sub.set_aspect("equal", adjustable="box")
        ax_sub.set_xlim(-1.0, 39.5)
        ax_sub.set_ylim(-19.5, 19.5)
        ax_sub.set_xlabel("X (m)")
        ax_sub.set_ylabel("Y (m)")
        ax_sub.set_title(T(lang, "(b) Level 2: 17D Subsonic Transport (RCAIDE v0.3 VLM + 4 Constraint Groups)", "(b) Level 2：17D 亚声速运输机（RCAIDE v0.3 VLM + 4 组约束）"))

        # Panel (c): Level 3 19D Strict Equal-Area Concorde Half-Model + Side View
        ax_c = fig.add_subplot(gs[1, 1])
        ax_c.fill(np.concatenate([pf_b["x_le_s"], pf_b["x_te_s"][::-1]]), np.concatenate([-pf_b["ys"], -pf_b["ys"][::-1]]),
                  color="#E8F8F5", edgecolor="#009E73", lw=1.5, ls="--", label=T(lang, "Mirrored Half (Symmetry Y=0)", "对称镜像半模 (Y=0)"))
        ax_c.fill(np.concatenate([pf_b["x_le_s"], pf_b["x_te_s"][::-1]]), np.concatenate([pf_b["ys"], pf_b["ys"][::-1]]),
                  color="#D55E00", alpha=0.30, edgecolor="#D55E00", lw=1.9, label=T(lang, "Active SU2 Half-Model (Y≥0)", "实时 SU2 计算半模 (Y≥0)"))
        ax_c.fill_between(xf, -ry_b, ry_b, color="#BDC3C7", alpha=0.6, edgecolor="#2C3E50", lw=1.1, zorder=3)
        ax_c.axhline(0.0, color="#111111", ls="-.", lw=1.2, zorder=5)
        ax_c.scatter([X_ROOT_FIXED, X_TE_ROOT_FIXED], [0.0, 0.0], color="#111111", s=26, zorder=6)
        ax_c.annotate(T(lang, "Fixed Root [14.0, 47.8] m\nS_ref ≡ 358.25 m² Exact!\n19D: Ogive+Nose+Waist+VTail+Prop+q_cr",
                        "固定翼根 [14.0, 47.8] m\n严格等翼面积 S_ref ≡ 358.25 m²\n19D：S形前缘+机头/蜂腰+垂尾+推进+动压"),
                      xy=(31.0, 6.0), xytext=(1.0, 9.2), fontsize=7.2,
                      bbox=dict(boxstyle="round,pad=0.3", fc="#FDEDEC", ec="#D55E00"))
        ax_c.set_aspect("equal", adjustable="box")
        ax_c.set_xlim(-1.5, 63.5)
        ax_c.set_ylim(-14.5, 16.5)
        ax_c.set_xlabel("X (m)")
        ax_c.set_ylabel("Y (m)")
        ax_c.set_title(T(lang, "(c) Level 3: 19D Equal-Area Concorde (Gmsh + SU2 Half-Model + 5 Constraint Groups)", "(c) Level 3：19D 严格等翼面积协和号（Gmsh + 半模 SU2 + 5 组约束）"))
        ax_c.legend(loc="lower left", frameon=True, fontsize=7.0)

        save_bilingual(fig, lang, "fig02_mdo_xdsm_and_airframes")
    print("  [FIG02 DONE] fig02_mdo_xdsm_and_airframes (en + zh)", flush=True)


# ==============================================================================
# FIG 03: Dual-Platform Cross-Task Infeasibility Matrix & Active Constraint Switching
# ==============================================================================
def make_fig03() -> None:
    # Level 2 17D 16x16 real transfer matrix
    tm17 = json.loads((MSCA1_RO / "validation" / "stage1_transfer_matrix.json").read_text(encoding="utf-8"))
    npz17 = np.load(MSCA1_RO / "validation" / "stage1_unified_dataset.npz", allow_pickle=False)
    tasks16 = [f"S4_{i:02d}" for i in range(1, 17)]
    top17 = tm17["tasks16"]["top_per_task"]
    lookup17 = {(str(t), str(des)): (bool(f), float(y) if np.isfinite(y) else math.nan)
                for t, des, f, y in zip(npz17["tasks"], npz17["designs"], npz17["feasible"], npz17["Y"])}
    mat17 = np.full((16, 16), np.nan)
    st17 = np.zeros((16, 16), dtype=int)
    for i, ts in enumerate(tasks16):
        des_s = top17[ts]["top1_design"]
        for j, tt in enumerate(tasks16):
            rec = lookup17.get((tt, des_s))
            if rec is None:
                st17[i, j] = 2
            elif not rec[0]:
                st17[i, j] = 1
            else:
                mat17[i, j] = (rec[1] - top17[tt]["top1_fuel"]) / top17[tt]["top1_fuel"] * 100.0
                st17[i, j] = 0
    infeas17 = int(np.sum((st17 == 1) & (~np.eye(16, dtype=bool))))
    eval17 = int(np.sum((st17 != 2) & (~np.eye(16, dtype=bool))))

    # Level 3 19D 12x12 transfer matrix
    diff19 = json.loads((CONCORDE_V2_DIR / "validation" / "task_diff_audit_v2.json").read_text(encoding="utf-8"))
    tids19 = diff19["task_ids"]
    short19 = [t.split("_", 1)[1] for t in tids19]
    deg19 = np.array([[np.nan if v is None else float(v) for v in r] for r in diff19["cross_task_transfer"]["top1_deg_pct_matrix"]])
    inf19 = np.array([[np.nan if v is None else float(v) for v in r] for r in diff19["cross_task_transfer"]["top1_infeas_matrix"]])

    pd.DataFrame(deg19, index=tids19, columns=tids19).to_csv(CSV_DIR / "fig03_cross_task_infeasibility_and_switching.csv")

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(15.2, 10.6), constrained_layout=True)
        gs = gridspec.GridSpec(2, 2, figure=fig, width_ratios=[1.25, 1.0])

        # (a) 17D 16x16 Transfer Matrix
        ax = fig.add_subplot(gs[0, 0])
        cmap = plt.cm.YlOrRd.copy(); cmap.set_bad("#EFEFEF")
        im1 = ax.imshow(np.ma.masked_where(st17 != 0, mat17), cmap=cmap, vmin=0, vmax=25, aspect="auto")
        for i in range(16):
            for j in range(16):
                if st17[i, j] == 1:
                    ax.add_patch(plt.Rectangle((j - 0.5, i - 0.5), 1, 1, fc="#2B2D42", ec="white", lw=0.4))
                    ax.text(j, i, "X", ha="center", va="center", color="#FF7675", fontsize=6.5, fontweight="bold")
                elif st17[i, j] == 0:
                    v = mat17[i, j]
                    ax.text(j, i, f"{v:.0f}" if i != j else "0", ha="center", va="center", color=("white" if v > 15 else "#111"), fontsize=5.8)
        ax.set_xticks(range(16)); ax.set_yticks(range(16))
        ax.set_xticklabels(tasks16, rotation=45, ha="right", fontsize=7.0)
        ax.set_yticklabels(tasks16, fontsize=7.0)
        ax.grid(False)
        ax.set_xlabel(T(lang, "Target 17D Mission (Real RCAIDE)", "目标 17D 亚声速任务（真实 RCAIDE）"))
        ax.set_ylabel(T(lang, "Source Mission (Top-1 Design)", "源任务（Top-1 最优构型）"))
        ax.set_title(T(lang, f"(a) 17D Subsonic: 16×16 Transfer Matrix (Off-Diag Infeas = {infeas17/max(eval17,1)*100:.1f}%)",
                       f"(a) 17D 亚声速：16×16 跨任务迁移矩阵（非对角不可行率 = {infeas17/max(eval17,1)*100:.1f}%）"))
        fig.colorbar(im1, ax=ax, fraction=0.042, pad=0.02, label=T(lang, "Fuel Deg. (%)", "燃耗退化 (%)"))

        # (b) 17D 4-Constraint Switching
        ax = fig.add_subplot(gs[0, 1])
        ac17 = tm17["tasks16"]["active_constraints"]
        c17_order = ("throttle", "mass", "tank", "stall_thrust")
        c17_cols = {"throttle": "#D55E00", "mass": "#0072B2", "tank": "#009E73", "stall_thrust": "#CC79A7"}
        c17_lbl = {
            "throttle": T(lang, "g1: Throttle", "g1: 推力/油门"),
            "mass": T(lang, "g2: Mass (MTOW/MZFW)", "g2: 质量上限"),
            "tank": T(lang, "g3: Wing Tank", "g3: 机翼油箱"),
            "stall_thrust": T(lang, "g4: Stall / Thrust", "g4: 失速/推力"),
        }
        x16 = np.arange(16); bot = np.zeros(16)
        for cn in c17_order:
            sh = np.array([ac17[t]["dominant_class_counts"].get(cn, 0) / max(sum(ac17[t]["dominant_class_counts"].values()), 1) * 100.0 for t in tasks16])
            ax.bar(x16, sh, bottom=bot, color=c17_cols[cn], label=c17_lbl[cn], width=0.72)
            bot += sh
        for ti, t in enumerate(tasks16):
            if ac17[t]["n_infeasible"] == 0:
                ax.bar(ti, 100.0, width=0.72, color="#F2F4F7", edgecolor="#CBD5E1", lw=0.6, zorder=1)
                ax.text(ti, 50.0, T(lang, "100%\nFeas", "全可行"), ha="center", va="center", color="#64748B", fontsize=5.6, rotation=90, zorder=3)
        ax.set_xticks(x16); ax.set_xticklabels(tasks16, rotation=45, ha="right", fontsize=7.0)
        ax.set_ylim(0, 118)
        ax.set_ylabel(T(lang, "Share of Infeasible Designs (%)", "不可行构型主导约束占比 (%)"))
        ax.set_title(T(lang, "(b) 17D Subsonic: 4-Discipline Active Constraint Switching", "(b) 17D 亚声速：4 学科主导约束跨任务切换"))
        ax.legend(loc="upper center", ncol=2, frameon=True, fontsize=7.0)

        # (c) 19D 12x12 Transfer Matrix
        ax = fig.add_subplot(gs[1, 0])
        disp19 = np.where(inf19 > 0.5, np.nan, np.clip(deg19, 0, 35.0))
        cmap2 = plt.cm.YlOrRd.copy(); cmap2.set_bad("#2B2D42")
        im2 = ax.imshow(disp19, cmap=cmap2, vmin=0, vmax=30, aspect="auto")
        for i in range(len(tids19)):
            for j in range(len(tids19)):
                if inf19[i, j] > 0.5:
                    ax.text(j, i, "INF", ha="center", va="center", color="white", fontsize=6.2, fontweight="bold")
                elif math.isfinite(deg19[i, j]):
                    ax.text(j, i, f"{deg19[i, j]:.1f}", ha="center", va="center", color=("white" if deg19[i, j] > 16 else "#111"), fontsize=6.2)
        ax.set_xticks(range(len(short19))); ax.set_yticks(range(len(short19)))
        ax.set_xticklabels(short19, rotation=45, ha="right", fontsize=7.0)
        ax.set_yticklabels(short19, fontsize=7.0)
        ax.grid(False)
        ax.set_xlabel(T(lang, "Target 19D Concorde 5D TLAR Task", "目标 19D 协和号 5D TLAR 任务"))
        ax.set_ylabel(T(lang, "Source Task (Top-1 Equal-Area Design)", "源任务（Top-1 等面积最优构型）"))
        ax.set_title(T(lang, f"(c) 19D Concorde: 12×12 Transfer Matrix (Off-Diag Infeas = {diff19['cross_task_transfer']['off_diag_top1_infeas_rate']*100:.1f}%)",
                       f"(c) 19D 协和号：12×12 跨任务迁移矩阵（非对角不可行率 = {diff19['cross_task_transfer']['off_diag_top1_infeas_rate']*100:.1f}%）"))
        fig.colorbar(im2, ax=ax, fraction=0.042, pad=0.02, label=T(lang, "Fuel Deg. (%)", "燃耗退化 (%)"))

        # (d) 19D 5-Constraint Switching
        ax = fig.add_subplot(gs[1, 1])
        c19_cols = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#D55E00"]
        c19_lbls = [
            T(lang, "g1: Tank & Cabin", "g1: 油箱/客舱"),
            T(lang, "g2: Transonic/Cruise Prop", "g2: 跨/超声速推进"),
            T(lang, "g3: TOFL/Vapp/Tailstrike", "g3: 起降/擦尾"),
            T(lang, "g4: Tailless Stab & Trim", "g4: 无尾纵航向操稳"),
            T(lang, "g5: Whitham Sonic Boom", "g5: Whitham 声爆"),
        ]
        x12 = np.arange(len(tids19)); bot = np.zeros(len(tids19))
        for ci, cn in enumerate(CONSTRAINT_NAMES_V2):
            sh = np.array([diff19["per_task"][tid]["dominant_infeasible_counts"][cn] / max(sum(diff19["per_task"][tid]["dominant_infeasible_counts"].values()), 1) * 100.0 for tid in tids19])
            ax.bar(x12, sh, bottom=bot, color=c19_cols[ci], label=c19_lbls[ci], width=0.70)
            bot += sh
        ax.set_xticks(x12); ax.set_xticklabels(short19, rotation=45, ha="right", fontsize=7.0)
        ax.set_ylim(0, 124)
        ax.set_ylabel(T(lang, "Share of Infeasible Designs (%)", "不可行构型主导约束占比 (%)"))
        ax.set_title(T(lang, "(d) 19D Concorde: All 5 Physical Constraint Groups Switching", "(d) 19D 协和号：全部 5 组物理约束（含操稳/声爆）主导切换"))
        ax.legend(loc="upper center", ncol=2, frameon=True, fontsize=6.7)

        save_bilingual(fig, lang, "fig03_cross_task_infeasibility_and_switching")
    print("  [FIG03 DONE] fig03_cross_task_infeasibility_and_switching (en + zh)", flush=True)


# ==============================================================================
# FIG 04: Level 1 3-Family Math Benchmarks Dual-Track (incl. 2024-2026 Baselines!)
# ==============================================================================
def make_fig04() -> None:
    l1_u = json.loads((VAL_DIR / "stage1_l1_math_unified.json").read_text(encoding="utf-8"))
    s1b = json.loads((VAL_DIR / "stage1b_modern_2024_2026_baselines.json").read_text(encoding="utf-8"))
    arch1 = json.loads((MSCA2_RO / "validation" / "stage1_math_benchmarks.json").read_text(encoding="utf-8"))

    fams = [
        ("ellipsoid", "MT-Ellipsoid (10D)", "多任务约束椭球 (10D)"),
        ("hartmann",  "MT-Hartmann (6D)",   "多任务约束 Hartmann (6D)"),
        ("ackley",    "MT-Ackley (12D)",    "多任务约束 Ackley (12D)"),
    ]
    curve_arms = ["SCBO", "LogCEI", "MSCA_v2", "LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "WarmStart_CEI", "MSCA_Unified", "WarmStart_MSCA"]
    bar_arms = ["LogCEI", "SCBO", "MSCA_v2", "LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "WarmStart_CEI", "MSCA_Unified", "WarmStart_MSCA"]

    # Source CSV
    rows_csv = []
    for fk, _, _ in fams:
        for arm in bar_arms:
            if arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI"):
                d_all = s1b["level1_math_90tasks"][fk]["all30_arms"][arm]
                d_ood = s1b["level1_math_90tasks"][fk]["ood6_arms"][arm]
            else:
                d_all = l1_u["families"][fk]["summary_all30"]["arms"][arm]
                d_ood = l1_u["families"][fk]["summary_ood6"]["arms"][arm]
            rows_csv.append(dict(family=fk, arm=arm, all30_final_regret=d_all["final_regret_mean"], auc=d_all["auc_regret_mean"], ood6_regret=d_ood["final_regret_mean"]))
    pd.DataFrame(rows_csv).to_csv(CSV_DIR / "fig04_l1_math_benchmarks_dualtrack.csv", index=False)

    xs = np.arange(1, 49)
    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(15.8, 9.2), constrained_layout=True)
        gs = gridspec.GridSpec(2, 3, figure=fig, height_ratios=[1.15, 1.0])

        for ci, (fk, en_t, zh_t) in enumerate(fams):
            ax = fig.add_subplot(gs[0, ci])
            for arm in curve_arms:
                sty = arm_style(arm, lang)
                if arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI"):
                    mu = np.array(s1b["level1_math_90tasks"][fk]["all30_arms"][arm]["norm_curve_mean"])
                    val_end = s1b["level1_math_90tasks"][fk]["all30_arms"][arm]["final_regret_mean"]
                elif arm in ("MSCA_Unified", "WarmStart_MSCA"):
                    mu = np.array(l1_u["families"][fk]["summary_all30"]["arms"][arm]["norm_curve_mean"])
                    val_end = l1_u["families"][fk]["summary_all30"]["arms"][arm]["final_regret_mean"]
                else:
                    mu = np.array(arch1["families"][fk]["summary_all30"]["arms"][arm]["mean_regret_curve"])
                    val_end = l1_u["families"][fk]["summary_all30"]["arms"][arm]["final_regret_mean"]
                ax.plot(xs, mu, color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                        marker=sty["marker"], markevery=6, markersize=4.4,
                        label=f"{sty['label']} ({val_end:.3f})")
            ax.axvline(6.5, color="#444444", ls=":", lw=1.0)
            ax.set_xlim(1, 48)
            ax.set_xlabel(T(lang, "Evaluations (n_0=6 Shared Sobol, B=48)", "评估次数（共享 n_0=6 Sobol，B=48）"))
            if ci == 0:
                ax.set_ylabel(T(lang, "Normalized Best-So-Far Regret ↓", "归一化最优遗憾 ↓"))
            ax.set_title(f"({chr(97+ci)}) {T(lang, en_t, zh_t)}")
            ax.legend(loc="upper right", frameon=True, fontsize=6.5)

        # Bottom-Left & Middle (spanning cols 0..1): All-30 & OOD-6 grouped comparison bar chart
        ax_b = fig.add_subplot(gs[1, :2])
        x = np.arange(len(fams))
        w = 0.095
        for ai, arm in enumerate(bar_arms):
            sty = arm_style(arm, lang)
            vals = [
                s1b["level1_math_90tasks"][fk]["ood6_arms"][arm]["final_regret_mean"]
                if arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI")
                else l1_u["families"][fk]["summary_ood6"]["arms"][arm]["final_regret_mean"]
                for fk, _, _ in fams
            ]
            bars = ax_b.bar(x + (ai - 3.5) * w, vals, width=w, color=sty["color"], label=sty["label"], edgecolor="white", lw=0.4)
            if arm in ("MSCA_Unified", "WarmStart_MSCA"):
                for r, v in zip(bars, vals):
                    ax_b.text(r.get_x() + r.get_width() / 2, v + 0.012, f"{v:.2f}", ha="center", va="bottom", fontsize=6.8, fontweight="bold", color=sty["color"])
        ax_b.set_xticks(x)
        ax_b.set_xticklabels([T(lang, e, z) for _, e, z in fams], fontsize=9.0)
        ax_b.set_ylabel(T(lang, "OOD-6 Mean Final Regret ↓", "OOD-6 域外测试最终遗憾 ↓"))
        ax_b.set_ylim(0, 0.72)
        ax_b.set_title(T(lang, "(d) Out-of-Distribution Extrapolation (OOD-6 Tasks per Family, 2015–2026 Baselines)", "(d) 域外外推对比（每族 6 个 OOD 任务，含 2024–2026 前沿基线）"))
        ax_b.legend(loc="upper left", ncol=4, frameon=True, fontsize=6.8)

        # Bottom-Right: Paired Win-Rate Heatmap of MSCA_Unified vs Key Baselines
        ax_h = fig.add_subplot(gs[1, 2])
        comp = ["LogCEI", "SCBO", "MSCA_v2", "WarmStart_CEI", "LogCEI_DimScaled", "IterDecay_Prior_LogCEI"]
        wmat = np.zeros((len(comp), 3))
        pmat = np.full((len(comp), 3), np.nan)
        for j, (fk, _, _) in enumerate(fams):
            for i, ca in enumerate(comp):
                if ca in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI"):
                    pr = s1b["level1_math_90tasks"][fk]["paired_msca_unified_vs"][ca]
                    wmat[i, j] = (pr["win"] + 0.5 * pr["tie"]) / max(pr["n"], 1) * 100.0
                    pmat[i, j] = pr["wilcoxon"]["p_two"] if pr["wilcoxon"]["p_two"] is not None else np.nan
                else:
                    pr = l1_u["families"][fk]["summary_all30"]["paired_new_arms"]["MSCA_Unified"][ca]
                    wmat[i, j] = pr["win_rate"] * 100.0
                    pmat[i, j] = pr["p_holm"] if pr.get("p_holm") is not None else np.nan
        im = ax_h.imshow(wmat, cmap="RdYlGn", vmin=30, vmax=90, aspect="auto")
        for i in range(len(comp)):
            for j in range(3):
                pv = pmat[i, j]
                star = "***" if (math.isfinite(pv) and pv < 0.001) else ("**" if (math.isfinite(pv) and pv < 0.01) else ("*" if (math.isfinite(pv) and pv < 0.05) else ""))
                ax_h.text(j, i, f"{wmat[i, j]:.0f}%{star}", ha="center", va="center", fontsize=8.0, fontweight="bold", color="#111111")
        ax_h.set_xticks(range(3))
        ax_h.set_xticklabels(["Ellip.\n10D", "Hart.\n6D", "Ack.\n12D"])
        ax_h.set_yticks(range(len(comp)))
        ax_h.set_yticklabels([arm_style(c, lang)["label"] for c in comp], fontsize=7.4)
        ax_h.grid(False)
        ax_h.set_title(T(lang, "(e) MSCA-Unified Paired Win Rate (%)\n(* p<.05, ** p<.01, *** p<.001)", "(e) MSCA-Unified 成对胜率 (%)\n(* p<.05, ** p<.01, *** p<.001)"))
        fig.colorbar(im, ax=ax_h, fraction=0.048, pad=0.03)

        save_bilingual(fig, lang, "fig04_l1_math_benchmarks_dualtrack")
    print("  [FIG04 DONE] fig04_l1_math_benchmarks_dualtrack (en + zh)", flush=True)


# ==============================================================================
# FIG 05: Level 2 17D Real v0.3 RCAIDE Convergence (I4 / O4 / O4_05) & Dual-Track
# ==============================================================================
def make_fig05() -> None:
    s2b = json.loads((VAL_DIR / "stage2b_subsonic17d_real_rcaide.json").read_text(encoding="utf-8"))
    l2_hgp = json.loads((VAL_DIR / "stage1_l2_subsonic17d_unified.json").read_text(encoding="utf-8"))
    s1b = json.loads((VAL_DIR / "stage1b_modern_2024_2026_baselines.json").read_text(encoding="utf-8"))

    arms_real = ["Random_Sobol", "PSO", "SCBO", "LogCEI", "MSCA_v2_Adapted", "MSCA_Unified", "WarmStart_CEI", "WarmStart_MSCA"]
    xs = np.arange(1, 49)

    rows_csv = []
    for sp_k in ("summary_I4_5seed", "summary_O4_solvable_5seed", "summary_6solvable_5seed", "summary_O4_05_extreme_5seed"):
        for a, d in s2b[sp_k]["arms"].items():
            rows_csv.append(dict(split=sp_k, arm=a, hit_rate=d["hit_rate"], first_feas=d["first_feas_pen_mean"],
                                 pen_gap_pct=d["pen_gap_mean_pct"], best_fuel_kg=d["best_fuel_mean_kg"], min_viol=d["min_viol_mean"]))
    pd.DataFrame(rows_csv).to_csv(CSV_DIR / "fig05_l2_rcaide_convergence_and_dualtrack.csv", index=False)

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(15.4, 9.4), constrained_layout=True)
        gs = gridspec.GridSpec(2, 2, figure=fig)

        # (a) Real RCAIDE I4_01..I4_04 (20 eps/arm)
        ax = fig.add_subplot(gs[0, 0])
        for a in arms_real:
            d = s2b["summary_I4_5seed"]["arms"].get(a)
            if not d: continue
            sty = arm_style(a, lang)
            ax.plot(xs, d["pen_gap_curve"], color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                    marker=sty["marker"], markevery=6, markersize=4.4, label=f"{sty['label']} ({d['pen_gap_mean_pct']:.1f}%)")
        ax.axvline(6.5, color="#444", ls=":", lw=1.0)
        ax.set_xlim(1, 48)
        ax.set_xlabel(T(lang, "Real v0.3 RCAIDE Eval Step (B = 48)", "真实 v0.3 RCAIDE 评估步数 (B = 48)"))
        ax.set_ylabel(T(lang, "Mean Penalized Fuel Gap vs Best-Known (%)", "相对全局最优的惩罚燃耗缺口 (%)"))
        ax.set_title(T(lang, "(a) Real RCAIDE In-Distribution I4 (4 Tasks × 5 Seeds)", "(a) 真实 RCAIDE 域内任务 I4（4 任务 × 5 种子）"))
        ax.legend(loc="upper right", frameon=True, fontsize=6.7)

        # (b) Real RCAIDE O4_01, O4_04 (10 eps/arm)
        ax = fig.add_subplot(gs[0, 1])
        for a in arms_real:
            d = s2b["summary_O4_solvable_5seed"]["arms"].get(a)
            if not d: continue
            sty = arm_style(a, lang)
            ax.plot(xs, d["pen_gap_curve"], color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                    marker=sty["marker"], markevery=6, markersize=4.4, label=f"{sty['label']} ({d['pen_gap_mean_pct']:.1f}%)")
        ax.axvline(6.5, color="#444", ls=":", lw=1.0)
        ax.set_xlim(1, 48)
        ax.set_ylim(0, 76)
        ax.set_xlabel(T(lang, "Real v0.3 RCAIDE Eval Step (B = 48)", "真实 v0.3 RCAIDE 评估步数 (B = 48)"))
        ax.set_ylabel(T(lang, "Mean Penalized Fuel Gap vs Best-Known (%)", "相对全局最优的惩罚燃耗缺口 (%)"))
        ax.set_title(T(lang, "(b) Real RCAIDE OOD Extrapolation O4_01 & O4_04 (2 × 5 Seeds)", "(b) 真实 RCAIDE 域外外推 O4_01 & O4_04（2 任务 × 5 种子）"))
        ax.legend(loc="upper right", frameon=True, fontsize=6.6, ncol=2)

        # (c) Real RCAIDE O4_05 Extreme Infeasible Boundary Min-Violation Approach
        ax = fig.add_subplot(gs[1, 0])
        for a in arms_real:
            d = s2b["summary_O4_05_extreme_5seed"]["arms"].get(a)
            if not d: continue
            sty = arm_style(a, lang)
            ax.plot(xs, d["min_viol_curve"], color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                    marker=sty["marker"], markevery=6, markersize=4.4, label=f"{sty['label']} (minV={d['min_viol_mean']:.4f})")
        ax.axvline(6.5, color="#444", ls=":", lw=1.0)
        ax.axhline(0.0, color="#009E73", ls="--", lw=1.2)
        ax.set_xlim(1, 48)
        ax.set_xlabel(T(lang, "Real v0.3 RCAIDE Eval Step (B = 48)", "真实 v0.3 RCAIDE 评估步数 (B = 48)"))
        ax.set_ylabel(T(lang, "Mean Min Max-Constraint Violation ↓", "平均最小最大约束违约度 ↓"))
        ax.set_title(T(lang, "(c) Extreme OOD Boundary Task O4_05 (5 Seeds, Infeasible Probe)", "(c) 极端域外边界任务 O4_05（5 种子不可行边界逼近）"))
        ax.legend(loc="upper right", frameon=True, fontsize=6.6)

        # (d) 17D HGP Dual-Track + 2024-2026 Baselines Summary Bar Chart (All-16 & OOD-4)
        ax = fig.add_subplot(gs[1, 1])
        hgp_arms = ["SCBO", "LogCEI", "LogCEI_DimScaled", "MSCA_v2_Full", "IterDecay_Prior_LogCEI", "MSCA_Unified", "MSCA_Unified_DimScaled", "WarmStart_CEI", "WarmStart_MSCA"]
        v_all, v_ood = [], []
        for a in hgp_arms:
            if a in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled"):
                v_all.append(s1b["level2_subsonic17d"]["all16"][a]["b48_pen_gap_mean"])
                v_ood.append(s1b["level2_subsonic17d"]["ood4"][a]["b48_pen_gap_mean"])
            else:
                v_all.append(l2_hgp["summaries"]["all16"]["arms"][a]["nodes"]["B48"]["pen_gap_pct_mean"])
                v_ood.append(l2_hgp["summaries"]["ood4"]["arms"][a]["nodes"]["B48"]["pen_gap_pct_mean"])
        y = np.arange(len(hgp_arms))
        ax.barh(y - 0.18, v_all, height=0.35, color="#0072B2", alpha=0.88, label=T(lang, "HGP All-16 (B=48)", "HGP 全 16 任务"))
        ax.barh(y + 0.18, v_ood, height=0.35, color="#D55E00", alpha=0.88, label=T(lang, "HGP OOD-4 (B=48)", "HGP 域外 4 任务"))
        for yi, va, vo in zip(y, v_all, v_ood):
            ax.text(va - 0.35, yi - 0.18, f"{va:.1f}%", va="center", ha="right", fontsize=6.6, color="#004c7a", fontweight="bold")
            ax.text(vo - 0.35, yi + 0.18, f"{vo:.1f}%", va="center", ha="right", fontsize=6.6, color="#9a4000", fontweight="bold")
        ax.set_yticks(y)
        ax.set_yticklabels([arm_style(a, lang)["label"] for a in hgp_arms], fontsize=7.4)
        ax.invert_yaxis()
        ax.set_xlabel(T(lang, "B=48 Mean Penalized Fuel Gap (%) (More Negative = Better)", "B=48 平均惩罚燃耗缺口 (%)（越负越优）"))
        ax.set_xlim(-33.5, 0.5)
        ax.set_title(T(lang, "(d) Level 2 17D HGP (16×3 Seeds, incl. 2024–2026 Baselines)", "(d) Level 2 17D 分层 GP 广谱对照（含 2024–2026 前沿基线）"))
        ax.legend(loc="lower left", frameon=True, fontsize=7.2)

        save_bilingual(fig, lang, "fig05_l2_rcaide_convergence_and_dualtrack")
    print("  [FIG05 DONE] fig05_l2_rcaide_convergence_and_dualtrack (en + zh)", flush=True)


# ==============================================================================
# FIG 06: Level 2 Real RCAIDE & HGP 6-Factor Ablations + Physics Weight Regression
# ==============================================================================
def make_fig06() -> None:
    s2b = json.loads((VAL_DIR / "stage2b_subsonic17d_real_rcaide.json").read_text(encoding="utf-8"))
    l2_hgp = json.loads((VAL_DIR / "stage1_l2_subsonic17d_unified.json").read_text(encoding="utf-8"))
    pc = s2b["physics_weight_correlation"]

    # Source CSV for physics weight scatter
    pd.DataFrame(pc.get("points", [])).to_csv(CSV_DIR / "fig06_l2_real_ablations_and_physics_weights.csv", index=False)

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(15.2, 6.2), constrained_layout=True)
        gs = gridspec.GridSpec(1, 2, figure=fig, width_ratios=[1.25, 1.0])

        # (a) 6-Factor Ablation Matrix (Real RCAIDE I4_04+O4_01 401-403 + HGP Tight/Loose/OOD/All)
        ax = fig.add_subplot(gs[0, 0])
        abl_specs = [
            ("MSCA_Unified",          "MSCA_Unified",       T(lang, "MSCA-Unified Full",         "MSCA-Unified 完整版")),
            ("MSCA_PolicyAnneal",     "MSCA_PolicyAnneal",  T(lang, "w/o Kernel Prior",          "去核设计先验")),
            ("MSCA_Uni_NoAnneal",     "MSCA_Uni_NoAnneal",  T(lang, "w/o Feasibility Annealing", "去可行性退火")),
            ("MSCA_Uni_Frozen",       "MSCA_v2_Frozen",     T(lang, "w/o CAVIA Inner (K=0)",     "去 CAVIA 在线适应")),
            ("MSCA_Uni_NoFiLM",       "MSCA_v2_NoFiLM",     T(lang, "w/o FiLM (Concat)",         "去 FiLM 任务条件化")),
            ("MSCA_Uni_ScalarFeas",   "MSCA_v2_ScalarFeas", T(lang, "w/o 4-Group (ScalarFeas)",  "去 4 组约束分解")),
            ("LogCEI",                "LogCEI",             T(lang, "LogCEI (No Meta)",          "LogCEI（无元学习）")),
        ]
        cols_lbl = [
            T(lang, "HGP\nAll-16", "HGP\n全16"),
            T(lang, "HGP\nTight",  "HGP\n紧约束"),
            T(lang, "HGP\nLoose",  "HGP\n宽松"),
            T(lang, "HGP\nOOD-4",  "HGP\n域外4"),
            T(lang, "Real RCAIDE\nI4_04+O4_01", "真实 RCAIDE\nI4_04+O4_01"),
        ]
        mat = np.zeros((len(abl_specs), 5))
        for i, (h_arm, r_arm, _) in enumerate(abl_specs):
            mat[i, 0] = l2_hgp["summaries"]["all16"]["arms"][h_arm]["nodes"]["B48"]["pen_gap_pct_mean"]
            mat[i, 1] = l2_hgp["summaries"]["tight"]["arms"][h_arm]["nodes"]["B48"]["pen_gap_pct_mean"]
            mat[i, 2] = l2_hgp["summaries"]["loose"]["arms"][h_arm]["nodes"]["B48"]["pen_gap_pct_mean"]
            mat[i, 3] = l2_hgp["summaries"]["ood4"]["arms"][h_arm]["nodes"]["B48"]["pen_gap_pct_mean"]
            ra_d = s2b["summary_real_ablations_401_403"]["arms"].get(r_arm)
            mat[i, 4] = ra_d["pen_gap_mean_pct"] if ra_d else np.nan
        rel = mat - mat[0:1, :]
        im = ax.imshow(rel, cmap="RdYlGn_r", vmin=-2.0, vmax=12.0, aspect="auto")
        for i in range(len(abl_specs)):
            for j in range(5):
                if math.isfinite(mat[i, j]):
                    ax.text(j, i, f"{mat[i, j]:.1f}%\n({rel[i, j]:+.1f})", ha="center", va="center", fontsize=7.2, fontweight="bold")
        ax.set_xticks(range(5)); ax.set_xticklabels(cols_lbl, fontsize=7.8)
        ax.set_yticks(range(len(abl_specs))); ax.set_yticklabels([s[2] for s in abl_specs], fontsize=7.8)
        ax.grid(False)
        ax.set_title(T(lang, "(a) Level 2 17D 6-Factor Ablation Matrix (HGP & Real RCAIDE, Δ vs Full)", "(a) Level 2 17D 六组单因子消融矩阵（HGP 与真实 RCAIDE，含 Δ）"))
        fig.colorbar(im, ax=ax, fraction=0.044, pad=0.02, label=T(lang, "Δ Pen. Gap vs Full (%)", "相对完整版退化量 (%)"))

        # (b) Cross-7-Task x 4-Constraint Real Online Physics Weight Regression
        ax = fig.add_subplot(gs[0, 1])
        pts = pc.get("points", [])
        c_cols = ["#D55E00", "#0072B2", "#009E73", "#CC79A7"]
        c_names = [
            T(lang, "c0: Throttle", "c0: 油门/推力"),
            T(lang, "c1: Mass (MTOW/MZFW)", "c1: 质量上限"),
            T(lang, "c2: Wing Tank", "c2: 机翼油箱"),
            T(lang, "c3: Stall / Thrust", "c3: 失速/推力"),
        ]
        xs_all, ys_all = [], []
        for k in range(4):
            sub = [p for p in pts if p["label"].endswith(f"_c{k}")]
            xk = [p["viol_freq"] * 100.0 for p in sub]
            yk = [p["pred_gamma"] for p in sub]
            xs_all.extend(xk); ys_all.extend(yk)
            ax.scatter(xk, yk, color=c_cols[k], s=58, alpha=0.90, edgecolor="white", lw=0.6, label=c_names[k], zorder=4)
        if len(xs_all) >= 4:
            xr = np.array(xs_all); yr = np.array(ys_all)
            m_sl, b_int = np.polyfit(xr, yr, 1)
            xgrid = np.linspace(0, max(xr) * 1.05, 100)
            ax.plot(xgrid, m_sl * xgrid + b_int, color="#222222", ls="--", lw=1.8, zorder=3,
                    label=f"OLS (r={pc['pearson_r']:.3f}, p={pc['pearson_p']:.2e})")
        ax.set_xlabel(T(lang, "Empirical Constraint Violation Frequency Across Real RCAIDE Tasks (%)", "真实 RCAIDE 任务实测物理约束违约频次 (%)"))
        ax.set_ylabel(T(lang, "MSCA-Unified Predicted Constraint Weight γ_k", "MSCA-Unified 在线预测约束权重 γ_k"))
        ax.set_title(
            T(lang, f"(b) Real Online Physics Weight Alignment (7 Tasks × 4 Constr)\nPearson r = {pc['pearson_r']}, Spearman ρ = {pc['spearman_rho']}, p = {pc['pearson_p']:.2e}",
              f"(b) 跨 7 任务 × 4 约束真实在线物理权重对齐\nPearson r = {pc['pearson_r']}，Spearman ρ = {pc['spearman_rho']}，p = {pc['pearson_p']:.2e}"),
        )
        ax.legend(loc="lower right", frameon=True, fontsize=7.2)

        save_bilingual(fig, lang, "fig06_l2_real_ablations_and_physics_weights")
    print("  [FIG06 DONE] fig06_l2_real_ablations_and_physics_weights (en + zh)", flush=True)
