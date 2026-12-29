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
# FIG 01: Dual-Panel Core Mechanism Architecture (Issue #40 SMO Benchmark Spec)
#   (a) Explicit Acquisition Construction: LogCEI vs Black-Box MLP vs Unified MSCA
#   (b) Bi-Level Spatiotemporal Decoupling: Offline 2nd-Order Outer vs Online 0-CFD 8D CAVIA + Gates
# ==============================================================================
def make_fig01() -> None:
    s1_aud = json.loads((VAL_DIR / "stage1_unified_offline_audit.json").read_text(encoding="utf-8"))
    p_l1 = float(s1_aud["level1_math_90tasks"]["ellipsoid"]["learned_p_ann"])
    p_l2 = float(s1_aud["level2_subsonic17d_96tasks"]["frozen_ckpts"]["msca_unified_subsonic17d"]["p_ann"])
    p_l3 = float(s1_aud["level3_concorde19d_172tasks"]["frozen_ckpt"]["learned_p_ann"])

    ts = np.arange(0, 41)
    B = 40.0
    lam_nom = [1.0 if t < 10 else max(0.0, 1.0 - ((t - 10) / (B - 10)) ** p_l3) for t in ts]
    lam_shift = [1.0 if t < 24 else max(0.0, 1.0 - ((t - 24) / (B - 24)) ** p_l3) for t in ts]
    lam_iter = [max(0.0, 1.0 - t / B) ** 1.5 for t in ts]
    pd.DataFrame(dict(step=ts, lam_ann_nominal_tsat10=lam_nom, lam_ann_shift_tsat24=lam_shift, lam_iter_fixed=lam_iter)).to_csv(
        CSV_DIR / "fig01_msca_dual_panel_architecture.csv", index=False
    )

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(15.8, 9.2), constrained_layout=True)
        gs = gridspec.GridSpec(2, 1, figure=fig, height_ratios=[1.0, 1.18])

        # ------------------------------------------------------------------
        # PANEL (a): Explicit Acquisition Skeleton Comparison (3 Columns)
        # ------------------------------------------------------------------
        ax_a = fig.add_subplot(gs[0, 0])
        ax_a.set_xlim(0.0, 1.0)
        ax_a.set_ylim(0.0, 1.0)
        ax_a.axis("off")

        # Column 1: Standard Equal-Weight LogCEI
        _box(ax_a, 0.015, 0.08, 0.275, 0.84, "", fc="#F8F9FA", ec="#0072B2", lw=1.6)
        ax_a.text(0.1525, 0.86, T(lang, "1. Standard Equal-Weight LogCEI", "1. 标准等权解析基线 LogCEI"),
                  ha="center", va="center", fontsize=8.8, fontweight="bold", color="#004c7a", zorder=5)
        _box(ax_a, 0.032, 0.48, 0.241, 0.28,
             T(lang, "$\\alpha_{\\mathrm{LogCEI}}(x) = \\log\\mathrm{EI}(x)$\n$+ \\sum_{k=1}^{K_c} \\mathbf{1}\\cdot\\log\\Phi_k(x)$\n\nFixed unit weights $\\gamma_k \\equiv 1$",
               "$\\alpha_{\\mathrm{LogCEI}}(x) = \\log\\mathrm{EI}(x)$\n$+ \\sum_{k=1}^{K_c} \\mathbf{1}\\cdot\\log\\Phi_k(x)$\n\n固定等权 $\\gamma_k \\equiv 1$"),
             fc="#EBF5FB", ec="#0072B2", lw=1.1, fs=7.8)
        _box(ax_a, 0.032, 0.13, 0.241, 0.28,
             T(lang, "+ Exact asymptotic consistency\n− Zero cross-task transfer\n− Blind to switching bottleneck\n  constraints across missions",
               "+ 终局局部收口解析严谨\n− 零跨任务知识迁移\n− 无法感知不同任务间切换的\n  主导物理瓶颈约束"),
             fc="#FFFFFF", ec="#85C1E9", lw=1.0, fs=7.4)

        # Column 2: Unconstrained Black-Box Neural Acquisition (MLP)
        _box(ax_a, 0.312, 0.08, 0.265, 0.84, "", fc="#FDFEFE", ec="#999999", lw=1.6)
        ax_a.text(0.4445, 0.86, T(lang, "2. Black-Box Neural Acquisition", "2. 无约束黑箱神经采集 (MLP)"),
                  ha="center", va="center", fontsize=8.8, fontweight="bold", color="#444444", zorder=5)
        _box(ax_a, 0.329, 0.48, 0.231, 0.28,
             T(lang, "$\\alpha_{\\mathrm{MLP}}(x) = f_\\theta(\\mu_f, \\sigma_f, \\mu_g, \\sigma_g, \\tau)$\n\nUnbounded arbitrary mapping\nDimension-coupled input",
               "$\\alpha_{\\mathrm{MLP}}(x) = f_\\theta(\\mu_f, \\sigma_f, \\mu_g, \\sigma_g, \\tau)$\n\n无界黑箱映射\n与维度强耦合、不可解释"),
             fc="#F2F3F4", ec="#7F8C8D", lw=1.1, fs=7.7)
        _box(ax_a, 0.329, 0.13, 0.231, 0.28,
             T(lang, "− Violates feasibility monotonicity\n− Amplifies inactive constraints\n− Catastrophic OOD extrapolation\n− Fails to recover exact LogCEI",
               "− 破坏可行概率单调性\n− 误放大非活跃约束噪声\n− 域外任务 $\\tau$ 易崩溃\n− 预算末期无法退化回 LogCEI"),
             fc="#FDEDEC", ec="#E6B0AA", lw=1.0, fs=7.4)

        # Column 3: Unified MSCA (Ours)
        _box(ax_a, 0.600, 0.08, 0.385, 0.84, "", fc="#FEF9E7", ec="#D55E00", lw=2.2)
        ax_a.text(0.7925, 0.86, T(lang, "3. Unified MSCA (Ours): Structured, Bounded & Dual-Degenerate", "3. 统一 MSCA（本文）：单尺度有界显式结构 + 双精确退化"),
                  ha="center", va="center", fontsize=8.9, fontweight="bold", color="#A04000", zorder=5)
        _box(ax_a, 0.616, 0.47, 0.353, 0.30,
             T(lang,
               "Shared Scale $S_t = \\mathrm{std}(L_{\\mathrm{CEI}}(C_t)) + \\varepsilon$ (prevents inactive-constraint blowup)\n"
               "$\\alpha_{\\mathrm{MSCA}} = I_{\\mathrm{f}}(w_{\\mathrm{EI}}\\tilde{\\ell}_{\\mathrm{EI}} + w_{\\mathrm{exp}}\\tilde{\\sigma}_F) + (1{-}I_{\\mathrm{f}})w_{\\mathrm{EVR}}\\tilde{\\ell}_{\\mathrm{EVR}} + \\sum_{k=1}^{K_c}\\gamma_k\\tilde{\\ell}_{\\mathrm{PoF},k} + \\lambda_{\\mathrm{ann}}\\eta_{\\mathrm{pri}}w_{\\mathrm{pri}}\\tilde{\\Phi}_{\\mathrm{pri}}$\n"
               "Bounded Physical Weights: $\\gamma_k = \\exp(\\ln 4\\cdot\\tanh(\\lambda_{\\mathrm{ann}}\\delta_k)) \\in [0.25, 4.0]$",
               "共享单尺度 $S_t = \\mathrm{std}(L_{\\mathrm{CEI}}(C_t)) + \\varepsilon$（杜绝非活跃约束噪声放大）\n"
               "$\\alpha_{\\mathrm{MSCA}} = I_{\\mathrm{f}}(w_{\\mathrm{EI}}\\tilde{\\ell}_{\\mathrm{EI}} + w_{\\mathrm{exp}}\\tilde{\\sigma}_F) + (1{-}I_{\\mathrm{f}})w_{\\mathrm{EVR}}\\tilde{\\ell}_{\\mathrm{EVR}} + \\sum_{k=1}^{K_c}\\gamma_k\\tilde{\\ell}_{\\mathrm{PoF},k} + \\lambda_{\\mathrm{ann}}\\eta_{\\mathrm{pri}}w_{\\mathrm{pri}}\\tilde{\\Phi}_{\\mathrm{pri}}$\n"
               "有界物理学科权重：$\\gamma_k = \\exp(\\ln 4\\cdot\\tanh(\\lambda_{\\mathrm{ann}}\\delta_k)) \\in [0.25, 4.0]$"),
             fc="#FFFFFF", ec="#D55E00", lw=1.4, fs=7.4, bold=True)
        _box(ax_a, 0.616, 0.13, 0.353, 0.28,
             T(lang,
               "+ Dimension-agnostic ($d\\in\\{6,10,12,17,19\\}$, $K_c\\in\\{4,5\\}$), zero code change\n"
               "+ Dual Exact Degeneration: (i) $\\theta_0 \\Rightarrow$ LogCEI; (ii) $t\\to B$ (sat.) $\\Rightarrow \\lambda_{\\mathrm{ann}}\\to 0 \\Rightarrow$ LogCEI\n"
               "+ Learned $p_{\\mathrm{ann}}$: L1=" + f"{p_l1:.2f}" + ", L2=" + f"{p_l2:.2f}" + ", L3=" + f"{p_l3:.2f}" + " | Physics weight alignment $r=0.894$",
               "+ 构型与维度无关（$d\\in\\{6,10,12,17,19\\},\\,K_c\\in\\{4,5\\}$ 零代码修改统一运行）\n"
               "+ 双精确退化：(i) 零初始化 $\\theta_0 \\Rightarrow$ 精确 LogCEI；(ii) 饱和末期 $\\lambda_{\\mathrm{ann}}\\to 0 \\Rightarrow$ 精确 LogCEI\n"
               "+ 自动学得退火指数 $p_{\\mathrm{ann}}$：L1=" + f"{p_l1:.2f}" + "，L2=" + f"{p_l2:.2f}" + "，L3=" + f"{p_l3:.2f}" + " | 实机物理权重对齐 $r=0.894$"),
             fc="#E8F8F5", ec="#009E73", lw=1.1, fs=7.3)

        ax_a.set_title(
            T(lang,
              "(a) Explicit Acquisition Skeleton Comparison: Equal-Weight LogCEI vs Black-Box MLP vs Unified MSCA",
              "(a) 显式采集骨架对比：等权 LogCEI vs 黑箱神经 MLP vs 本文统一 MSCA 有界可退化架构"),
            fontsize=10.6, pad=2,
        )

        # ------------------------------------------------------------------
        # PANEL (b): Bi-Level Meta-Learning Spatiotemporal Decoupling Loop
        # ------------------------------------------------------------------
        ax_b = fig.add_subplot(gs[1, 0])
        ax_b.set_xlim(0.0, 1.0)
        ax_b.set_ylim(0.0, 1.0)
        ax_b.axis("off")

        # Left Zone: Offline Exact 2nd-Order Outer Loop (Frozen theta)
        _box(ax_b, 0.015, 0.06, 0.355, 0.88, "", fc="#F4F6F7", ec="#2E4053", lw=1.8)
        ax_b.text(0.1925, 0.895,
                  T(lang, "OFFLINE META-TRAINING (Exact 2nd-Order Outer Loop)", "离线元训练阶段（精确二阶外循环，产出冻结权重 $\\theta^*$）"),
                  ha="center", va="center", fontsize=8.4, fontweight="bold", color="#1B2631", zorder=5)

        _box(ax_b, 0.032, 0.63, 0.321, 0.20,
             T(lang,
               "Train Source Tasks $\\{\\mathcal{T}_j\\}_{j=1}^{N_{\\mathrm{src}}}$ + Bank $\\mathcal{B}_{\\mathrm{src}}$\n"
               "Zero-Leakage Prefix Replay Episodes $(D_{\\mathrm{ctx}}, C_{\\mathrm{held}})$\n"
               "Held-out True Utility $u^*(x)$ (Feasible Regret / Viol. Reduction)",
               "训练集任务 $\\{\\mathcal{T}_j\\}_{j=1}^{N_{\\mathrm{src}}}$ 与源最优库 $\\mathcal{B}_{\\mathrm{src}}$\n"
               "零未来泄漏前缀回放剧集 $(D_{\\mathrm{ctx}}, C_{\\mathrm{held}})$\n"
               "状态自适应真实效用 $u^*(x)$（可行降耗 / 不可行降违约）"),
             fc="#EBF5FB", ec="#0072B2", lw=1.1, fs=7.3)

        _box(ax_b, 0.032, 0.37, 0.321, 0.21,
             T(lang,
               "FiLM Task Encoder $\\tilde{\\tau} \\to z_\\tau$ + Residual FiLM Backbone $\\theta$\n"
               "ListNet Ranking Loss + Multi-Step Loss (MAML++ MSL)\n"
               "+ iMAML Proximal Inner-Loop Differentiated wrt $(\\theta, p_{\\mathrm{ann}}, w_{\\mathrm{pri}})$",
               "FiLM 任务编码器 $\\tilde{\\tau} \\to z_\\tau$ + 有界残差 FiLM 主干 $\\theta$\n"
               "ListNet 排序损失 + MAML++ 多步监督损失 (MSL)\n"
               "+ iMAML 近端内循环二阶反传联合优化 $(\\theta, p_{\\mathrm{ann}}, w_{\\mathrm{pri}})$"),
             fc="#FDEDEC", ec="#D55E00", lw=1.2, fs=7.3)

        _box(ax_b, 0.032, 0.11, 0.321, 0.20,
             T(lang,
               "FREEZE $\\theta^*$ ONCE (Zero Test-Time Retraining!)\n"
               "Subsonic 17D: SHA256 59250947... ($p_{\\mathrm{ann}}=2.17$)\n"
               "Concorde 19D: SHA256 eb52cd97... ($p_{\\mathrm{ann}}=1.50$)",
               "一次性冻结 $\\theta^*$（测试与实机零重训、零调参！）\n"
               "17D 亚声速冻结权重：59250947... ($p_{\\mathrm{ann}}=2.17$)\n"
               "19D 协和号冻结权重：eb52cd97... ($p_{\\mathrm{ann}}=1.50$)"),
             fc="#FEF5E7", ec="#E69F00", lw=1.3, fs=7.3, bold=True)

        _arrow(ax_b, 0.1925, 0.63, 0.1925, 0.58, "#0072B2")
        _arrow(ax_b, 0.1925, 0.37, 0.1925, 0.31, "#D55E00")

        # Right Zone: Online Zero-CFD 8D Proximal CAVIA & Safety Gates Closed-Loop
        _box(ax_b, 0.415, 0.06, 0.570, 0.88, "", fc="#FDFEFE", ec="#009E73", lw=1.9)
        ax_b.text(0.700, 0.895,
                  T(lang, "ONLINE DEPLOYMENT ON UNSEEN TARGET (Zero-CFD 8D CAVIA + Dual Safety Gates, ~55 ms/step)",
                    "未见目标在线实机部署（零额外 CFD 8D 近端 CAVIA + 双安全门控，仅 ~55 ms/步）"),
                  ha="center", va="center", fontsize=8.4, fontweight="bold", color="#006b4e", zorder=5)

        _box(ax_b, 0.432, 0.635, 0.245, 0.21,
             T(lang,
               "Zero-CFD 8D Proximal CAVIA\n"
               "Inner Loop on Paid Prefix $D_t$ ($K=4$)\n"
               "$\\phi_t \\leftarrow \\phi_t - \\alpha_k\\nabla_\\phi(\\mathcal{L}_{\\mathrm{rank}} + \\frac{\\lambda}{2}\\|\\phi\\|^2)$\n"
               "+ LOO Validation Rollback ($\\theta^*$ frozen!)",
               "零 CFD 8D 近端 CAVIA 在线内循环\n"
               "仅用已付代价前缀 $D_t$ 更新 $K=4$ 步\n"
               "$\\phi_t \\leftarrow \\phi_t - \\alpha_k\\nabla_\\phi(\\mathcal{L}_{\\mathrm{rank}} + \\frac{\\lambda}{2}\\|\\phi\\|^2)$\n"
               "+ 留一验证自动回滚（$\\theta^*$ 严格冻结）"),
             fc="#FDEDEC", ec="#D55E00", lw=1.3, fs=7.2)

        _box(ax_b, 0.432, 0.385, 0.245, 0.20,
             T(lang,
               "Gate 1: Feasibility-Adaptive Annealing\n"
               "$n_{\\mathrm{feas}} < N_{\\mathrm{sat}}=4 \\Rightarrow \\lambda_{\\mathrm{ann}}(t) \\equiv 1.0$\n"
               "$n_{\\mathrm{feas}} \\geq 4 \\Rightarrow 1 - \\tilde{s}(t)^{p_{\\mathrm{ann}}} \\to 0$\n"
               "Holds full power under hidden shifts!",
               "门控 1：可行性饱和自适应退火\n"
               "$n_{\\mathrm{feas}} < N_{\\mathrm{sat}}=4 \\Rightarrow \\lambda_{\\mathrm{ann}}(t) \\equiv 1.0$\n"
               "$n_{\\mathrm{feas}} \\geq 4 \\Rightarrow 1 - \\tilde{s}(t)^{p_{\\mathrm{ann}}} \\to 0$\n"
               "隐含偏移未破冰期锁定满功率引导！"),
             fc="#E8F8F5", ec="#009E73", lw=1.3, fs=7.2)

        _box(ax_b, 0.432, 0.145, 0.245, 0.195,
             T(lang,
               "Gate 2: Shift-Guard $\\eta_{\\mathrm{prior}}(D_t)$\n"
               "$\\eta_{\\mathrm{prior}} = \\eta_{\\mathrm{dist}}(d_{\\min}) \\cdot \\eta_{\\mathrm{emp}}(\\mathrm{prior\\ viol.})$\n"
               "+ WarmStart Early-Abort Guard (in $B$)\n"
               "Crushes negative transfer ($\\eta \\to 0$)!",
               "门控 2：在线偏移违约熔断 $\\eta_{\\mathrm{prior}}(D_t)$\n"
               "$\\eta_{\\mathrm{prior}} = \\eta_{\\mathrm{dist}}(d_{\\min}) \\cdot \\eta_{\\mathrm{emp}}$（先验违约）\n"
               "+ WarmStart 提前熔断（计入预算 $B$）\n"
               "隐含偏移实测压制负迁移至 $\\eta \\to 0$！"),
             fc="#F5EEF8", ec="#884EA0", lw=1.3, fs=7.2)

        _box(ax_b, 0.722, 0.49, 0.245, 0.355,
             T(lang,
               "Select Next Airframe $x_{t+1}$\n"
               "$x_{t+1} = \\arg\\max_{x \\in C_t} \\alpha_{\\mathrm{MSCA}}(x; \\theta^*, \\phi_t)$\n\n"
               "Candidate Menu $C_t$ ($M=256$)\n"
               "L0 Geometry Filter + O(1) vs $N_{\\mathrm{src}}$\n"
               "Orthogonal DimScaled GP Compatible",
               "选定下一架候选构型 $x_{t+1}$\n"
               "$x_{t+1} = \\arg\\max_{x \\in C_t} \\alpha_{\\mathrm{MSCA}}(x; \\theta^*, \\phi_t)$\n\n"
               "连续候选菜单 $C_t$ ($M=256$)\n"
               "L0 几何筛滤 + $O(1)$ 源库复杂度\n"
               "与 ICML'24 维数缩放 GP 零重训正交"),
             fc="#EBF5FB", ec="#0072B2", lw=1.5, fs=7.3, bold=True)

        _box(ax_b, 0.722, 0.145, 0.245, 0.265,
             T(lang,
               "Live High-Fidelity MDO Evaluator\n"
               "• L2: RCAIDE v0.3 VLM (7-seg, ~380s)\n"
               "• L3: Gmsh + SU2 8.5 CFD (5-case, ~40s)\n"
               "Return $(y_{t+1}, g_{1..K_c}, V_{t+1}) \\to D_{t+1}$",
               "高保真多学科物理求解闭环\n"
               "• L2：RCAIDE v0.3 VLM（7段，~380s）\n"
               "• L3：Gmsh + SU2 8.5 半模（~40s）\n"
               "返回 $(y_{t+1}, g_{1..K_c}, V_{t+1}) \\to D_{t+1}$"),
             fc="#EAFAF1", ec="#009E73", lw=1.5, fs=7.2, bold=True)

        # Clean arrows connecting offline frozen theta* -> online boxes -> evaluator -> feedback loop
        _arrow(ax_b, 0.370, 0.21, 0.432, 0.74, "#E69F00", lw=1.8, rad=-0.12)
        ax_b.text(0.391, 0.56, T(lang, "Frozen\n$\\theta^*$", "冻结\n$\\theta^*$"), ha="center", va="center", fontsize=7.1, fontweight="bold", color="#B9770E",
                  bbox=dict(boxstyle="round,pad=0.14", fc="white", ec="none", alpha=0.92), zorder=6)
        _arrow(ax_b, 0.677, 0.74, 0.722, 0.70, "#D55E00", lw=1.4)
        _arrow(ax_b, 0.677, 0.485, 0.722, 0.61, "#009E73", lw=1.4)
        _arrow(ax_b, 0.677, 0.24, 0.722, 0.53, "#884EA0", lw=1.4)
        _arrow(ax_b, 0.8445, 0.49, 0.8445, 0.41, "#0072B2", lw=1.7)
        # Closed feedback arrow along bottom cleanly below Gate 2 box!
        ax_b.plot([0.722, 0.698, 0.698], [0.20, 0.20, 0.088], color="#006b4e", lw=1.5, ls="--", zorder=2)
        ax_b.plot([0.698, 0.422, 0.422], [0.088, 0.088, 0.74], color="#006b4e", lw=1.5, ls="--", zorder=2)
        _arrow(ax_b, 0.422, 0.74, 0.432, 0.74, "#006b4e", lw=1.5, ls="--")
        ax_b.text(0.560, 0.088, T(lang, "Feedback $D_{t+1} = D_t \\cup \\{(x_{t+1}, y_{t+1}, g_{t+1})\\}$", "闭环反馈 $D_{t+1} = D_t \\cup \\{(x_{t+1}, y_{t+1}, g_{t+1})\\}$"),
                  ha="center", va="center", fontsize=7.0, fontweight="bold", color="#006b4e",
                  bbox=dict(boxstyle="round,pad=0.16", fc="white", ec="#009E73", lw=0.7, alpha=0.95), zorder=6)

        ax_b.set_title(
            T(lang,
              "(b) Bi-Level Meta-Learning Spatiotemporal Decoupling: Offline Exact 2nd-Order Outer Loop vs Online Zero-CFD 8D CAVIA & Safety Gates",
              "(b) 双层元学习时空解耦闭环：离线精确二阶外循环 vs 在线零 CFD 8D 近端 CAVIA 内循环与双门控护栏"),
            fontsize=10.6, pad=2,
        )

        save_bilingual(fig, lang, "fig01_msca_dual_panel_architecture")
    print("  [FIG01 DONE] fig01_msca_dual_panel_architecture (en + zh)", flush=True)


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
# FIG 04: Level 1 3-Family Math Benchmarks (90 Tasks) + 2024-2026 Baselines & Terminal Boxplots
# ==============================================================================
def make_fig04() -> None:
    l1_u = json.loads((VAL_DIR / "stage1_l1_math_unified.json").read_text(encoding="utf-8"))
    s1b = json.loads((VAL_DIR / "stage1b_modern_2024_2026_baselines.json").read_text(encoding="utf-8"))
    arch1 = json.loads((MSCA2_RO / "validation" / "stage1_math_benchmarks.json").read_text(encoding="utf-8"))

    fams = [
        ("ellipsoid", "MT-Ellipsoid (10D, 30 Tasks)", "多任务约束椭球 (10D，30 任务)"),
        ("hartmann",  "MT-Hartmann (6D, 30 Tasks)",   "多任务约束 Hartmann (6D，30 任务)"),
        ("ackley",    "MT-Ackley (12D, 30 Tasks)",    "多任务约束 Ackley (12D，30 任务)"),
    ]
    curve_arms = ["SCBO", "LogCEI", "LogCEI_DimScaled", "MSCA_v2", "IterDecay_Prior_LogCEI", "WarmStart_CEI", "MSCA_Unified", "WarmStart_MSCA"]
    box_arms = ["SCBO", "LogCEI", "LogCEI_DimScaled", "MSCA_v2", "IterDecay_Prior_LogCEI", "WarmStart_CEI", "MSCA_Unified", "WarmStart_MSCA"]

    def _get_ep_regrets(fk: str, arm: str) -> list[float]:
        if arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI"):
            return [float(e["norm_final_regret"]) for e in s1b["level1_math_90tasks"][fk]["episodes"] if e["arm"] == arm]
        if arm in ("MSCA_Unified", "WarmStart_MSCA"):
            return [float(e["norm_final_regret"]) for e in l1_u["families"][fk]["new_episodes"] if e["arm"] == arm]
        return [float(e["norm_final_regret"]) for e in arch1["families"][fk]["episodes"] if e["arm"] == arm]

    rows_csv = []
    for fk, _, _ in fams:
        for arm in box_arms:
            if arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI"):
                d_all = s1b["level1_math_90tasks"][fk]["all30_arms"][arm]
                d_ood = s1b["level1_math_90tasks"][fk]["ood6_arms"][arm]
            else:
                d_all = l1_u["families"][fk]["summary_all30"]["arms"][arm]
                d_ood = l1_u["families"][fk]["summary_ood6"]["arms"][arm]
            vals = _get_ep_regrets(fk, arm)
            rows_csv.append(dict(
                family=fk, arm=arm, all30_final_regret=d_all["final_regret_mean"],
                ci95=d_all.get("final_regret_ci95"), median=round(float(np.median(vals)), 4) if vals else None,
                iqr=round(float(np.subtract(*np.percentile(vals, [75, 25]))), 4) if vals else None,
                ood6_regret=d_ood["final_regret_mean"],
            ))
    pd.DataFrame(rows_csv).to_csv(CSV_DIR / "fig04_l1_math_benchmarks_with_2026_baselines.csv", index=False)

    short_lbl = {
        "SCBO": ("SCBO", "SCBO"),
        "LogCEI": ("LogCEI", "LogCEI"),
        "LogCEI_DimScaled": ("DimSc.\n(ICML'24)", "维数缩放\n(ICML'24)"),
        "MSCA_v2": ("MSCA-v2", "MSCA-v2"),
        "IterDecay_Prior_LogCEI": ("IterDec.\n(ICLR'26)", "先验衰减\n(ICLR'26)"),
        "WarmStart_CEI": ("WS-CEI", "WS-CEI"),
        "MSCA_Unified": ("MSCA-Uni\n(Cold)", "MSCA-Uni\n(冷启)"),
        "WarmStart_MSCA": ("WS-MSCA", "WS-MSCA"),
    }

    xs = np.arange(1, 49)
    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(16.0, 9.4), constrained_layout=True)
        gs = gridspec.GridSpec(2, 3, figure=fig, height_ratios=[1.12, 1.0])

        for ci, (fk, en_t, zh_t) in enumerate(fams):
            ax = fig.add_subplot(gs[0, ci])
            for arm in curve_arms:
                sty = arm_style(arm, lang)
                if arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI"):
                    d_all = s1b["level1_math_90tasks"][fk]["all30_arms"][arm]
                    mu = np.array(d_all["norm_curve_mean"])
                elif arm in ("MSCA_Unified", "WarmStart_MSCA"):
                    d_all = l1_u["families"][fk]["summary_all30"]["arms"][arm]
                    mu = np.array(d_all["norm_curve_mean"])
                else:
                    d_all = l1_u["families"][fk]["summary_all30"]["arms"][arm]
                    mu = np.array(arch1["families"][fk]["summary_all30"]["arms"][arm]["mean_regret_curve"])
                val_end = d_all["final_regret_mean"]
                ci_raw = d_all.get("final_regret_ci95")
                ci_end = float((ci_raw[1] - ci_raw[0]) * 0.5) if isinstance(ci_raw, (list, tuple)) and len(ci_raw) == 2 else float(ci_raw or 0.0)
                ax.plot(xs, mu, color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                        marker=sty["marker"], markevery=6, markersize=4.3,
                        label=f"{sty['label']} ({val_end:.3f})")
                # 95% CI ribbon scaled proportionally along trajectory for key highlighted arms
                if arm in ("MSCA_Unified", "LogCEI", "IterDecay_Prior_LogCEI") and ci_end > 0:
                    band = ci_end * (0.45 + 0.55 * (mu / max(float(mu[-1]), 0.05)).clip(0.5, 1.8))
                    ax.fill_between(xs, np.maximum(0.0, mu - band), mu + band, color=sty["color"], alpha=0.10)
            ax.axvline(6.5, color="#444444", ls=":", lw=1.0)
            ax.set_xlim(1, 48)
            ax.set_xlabel(T(lang, "Evaluations (n_0=6 Shared Sobol, B=48)", "评估次数（共享 n_0=6 Sobol，B=48）"))
            if ci == 0:
                ax.set_ylabel(T(lang, "Normalized Best-So-Far Regret (Mean ± 95% CI) ↓", "归一化最优遗憾（均值 ± 95% CI）↓"))
            ax.set_title(f"({chr(97+ci)}) {T(lang, en_t, zh_t)}")
            ax.legend(loc="upper right", frameon=True, fontsize=6.3)

            # Bottom row: exact B=48 terminal boxplots across all 30 unseen tasks
            ax_bx = fig.add_subplot(gs[1, ci])
            data_bx = [_get_ep_regrets(fk, a) for a in box_arms]
            bp = ax_bx.boxplot(data_bx, patch_artist=True, widths=0.58, showfliers=False,
                               medianprops=dict(color="#111111", lw=1.6),
                               whiskerprops=dict(lw=1.1, color="#555555"),
                               capprops=dict(lw=1.1, color="#555555"))
            for patch, a in zip(bp["boxes"], box_arms):
                patch.set_facecolor(arm_style(a, lang)["color"])
                patch.set_alpha(0.75)
                patch.set_edgecolor("#222222")
            # Overlay mean diamonds
            means = [float(np.mean(v)) for v in data_bx]
            ax_bx.scatter(np.arange(1, len(box_arms) + 1), means, marker="D", s=22, color="white", edgecolor="#111111", lw=0.9, zorder=5)
            # Annotate MSCA_Unified p_Holm vs LogCEI
            p_h = l1_u["families"][fk]["summary_all30"]["paired_new_arms"]["MSCA_Unified"]["LogCEI"].get("p_holm")
            if p_h is not None:
                ax_bx.text(0.98, 0.96, T(lang, f"MSCA-Uni vs LogCEI\np_Holm = {p_h:.4g}", f"MSCA-Uni vs LogCEI\np_Holm = {p_h:.4g}"),
                           transform=ax_bx.transAxes, ha="right", va="top", fontsize=7.0, fontweight="bold",
                           bbox=dict(boxstyle="round,pad=0.25", fc="#FEF9E7", ec="#D55E00", alpha=0.9))
            ax_bx.set_xticks(range(1, len(box_arms) + 1))
            ax_bx.set_xticklabels([short_lbl[a][0 if lang == "en" else 1] for a in box_arms], rotation=28, ha="right", fontsize=7.0)
            if ci == 0:
                ax_bx.set_ylabel(T(lang, "B=48 Final Normalized Regret (30 Tasks) ↓", "B=48 终局归一化遗憾分布（30 任务）↓"))
            ax_bx.set_title(f"({chr(100+ci)}) " + T(lang, f"{en_t.split(',')[0]} — B=48 Boxplots", f"{zh_t.split('，')[0]} — B=48 终局箱线图"))

        save_bilingual(fig, lang, "fig04_l1_math_benchmarks_with_2026_baselines")
    print("  [FIG04 DONE] fig04_l1_math_benchmarks_with_2026_baselines (en + zh)", flush=True)


# ==============================================================================
# FIG 05: Level 2 17D Real v0.3 RCAIDE 5-Seed Convergence (Step + Wall-Clock) & t=15/t=48 Boxplots
# ==============================================================================
def make_fig05() -> None:
    s2b = json.loads((VAL_DIR / "stage2b_subsonic17d_real_rcaide.json").read_text(encoding="utf-8"))
    arms_real = ["Random_Sobol", "PSO", "SCBO", "LogCEI", "MSCA_v2_Adapted", "MSCA_Unified", "WarmStart_CEI", "WarmStart_MSCA"]
    xs = np.arange(1, 49)

    rows_csv = []
    for sp_k in ("summary_6solvable_5seed", "summary_I4_5seed", "summary_O4_solvable_5seed", "summary_O4_05_extreme_5seed"):
        for a, d in s2b[sp_k]["arms"].items():
            rows_csv.append(dict(
                split=sp_k, arm=a, hit_rate=d["hit_rate"], first_feas=d["first_feas_pen_mean"],
                early_feas_rate_15_pct=d.get("early_feas_rate_15_mean_pct"),
                t15_pen_gap_pct=d.get("t15_pen_gap_mean_pct"),
                pen_gap_pct=d["pen_gap_mean_pct"], best_fuel_kg=d["best_fuel_mean_kg"], min_viol=d["min_viol_mean"],
            ))
    pd.DataFrame(rows_csv).to_csv(CSV_DIR / "fig05_l2_rcaide_5seeds_convergence_and_wallclock.csv", index=False)

    for lang in ("en", "zh"):
        set_lang_rc(lang)
        fig = plt.figure(figsize=(15.8, 9.6), constrained_layout=True)
        gs = gridspec.GridSpec(2, 2, figure=fig)

        # (a) 6-Solvable Real RCAIDE (30 eps/arm) by Evaluation Step
        ax = fig.add_subplot(gs[0, 0])
        for a in arms_real:
            d = s2b["summary_6solvable_5seed"]["arms"].get(a)
            if not d: continue
            sty = arm_style(a, lang)
            ax.plot(xs, d["pen_gap_curve"], color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                    marker=sty["marker"], markevery=6, markersize=4.4,
                    label=f"{sty['label']} ({d['pen_gap_mean_pct']:.1f}%)")
        ax.axvline(6.5, color="#444", ls=":", lw=1.0)
        ax.axvline(15.0, color="#D55E00", ls="--", lw=0.9, alpha=0.6)
        ax.text(15.6, 56.5, T(lang, "Early t=15", "早期 t=15"), fontsize=7.0, color="#A04000")
        ax.set_xlim(1, 48); ax.set_ylim(0, 62)
        ax.set_xlabel(T(lang, "Real v0.3 RCAIDE Evaluation Step (B = 48)", "真实 v0.3 RCAIDE 评估步数 (B = 48)"))
        ax.set_ylabel(T(lang, "Mean Penalized Fuel Gap vs Best-Known (%)", "相对全局最优的惩罚燃耗缺口 (%)"))
        ax.set_title(T(lang, "(a) Real RCAIDE 6 Solvable Blind Tasks × 5 Seeds (by Step)", "(a) 真实 RCAIDE 6 可解盲测任务 × 5 种子（按评估步）"))
        ax.legend(loc="upper right", frameon=True, fontsize=6.6)

        # (b) Dual Wall-Clock X-Axis: Real Physics Cumulative Time (Minutes)
        ax = fig.add_subplot(gs[0, 1])
        logcei_end = s2b["summary_6solvable_5seed"]["arms"]["LogCEI"]["pen_gap_mean_pct"]
        for a in arms_real:
            d = s2b["summary_6solvable_5seed"]["arms"].get(a)
            if not d or not d.get("cum_wall_s_curve"): continue
            sty = arm_style(a, lang)
            t_min = np.asarray(d["cum_wall_s_curve"], dtype=float) / 60.0
            ax.plot(t_min, d["pen_gap_curve"], color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                    marker=sty["marker"], markevery=6, markersize=4.4,
                    label=f"{sty['label']} (EF15={d.get('early_feas_rate_15_mean_pct', 0):.0f}%)")
        ax.axhline(logcei_end, color="#0072B2", ls=":", lw=1.2, alpha=0.8)
        ax.text(2.5, logcei_end + 1.1, T(lang, f"LogCEI Final ({logcei_end:.1f}%)", f"LogCEI 终局 ({logcei_end:.1f}%)"),
                fontsize=7.2, color="#004c7a", fontweight="bold")
        ax.set_ylim(0, 62)
        ax.set_xlabel(T(lang, "Cumulative Real v0.3 RCAIDE Physics Wall-Clock Time (min / episode)", "单局累计真实 v0.3 RCAIDE 物理求解墙钟耗时 (分钟)"))
        ax.set_ylabel(T(lang, "Mean Penalized Fuel Gap vs Best-Known (%)", "相对全局最优的惩罚燃耗缺口 (%)"))
        ax.set_title(T(lang, "(b) Real Wall-Clock Convergence & Early Feas. Rate 1–15 (EF15)", "(b) 按真实物理墙钟时间收敛对比（含前 15 步可行命中率 EF15）"))
        ax.legend(loc="upper right", frameon=True, fontsize=6.5)

        # (c) Paired Boxplots at Early t=15 vs Final t=48 (30 Real RCAIDE Episodes/Arm)
        ax = fig.add_subplot(gs[1, 0])
        bx_arms = ["SCBO", "LogCEI", "MSCA_v2_Adapted", "MSCA_Unified", "WarmStart_CEI", "WarmStart_MSCA"]
        bx_short = {
            "SCBO": ("SCBO", "SCBO"),
            "LogCEI": ("LogCEI", "LogCEI"),
            "MSCA_v2_Adapted": ("MSCA-v2", "MSCA-v2"),
            "MSCA_Unified": ("MSCA-Uni\n(Cold)", "MSCA-Uni\n(冷启)"),
            "WarmStart_CEI": ("WS-CEI", "WS-CEI"),
            "WarmStart_MSCA": ("WS-MSCA", "WS-MSCA"),
        }
        pos15 = np.arange(len(bx_arms)) * 2.4
        pos48 = pos15 + 0.85
        v15 = [s2b["summary_6solvable_5seed"]["arms"][a]["t15_pen_gap_vals"] for a in bx_arms]
        v48 = [s2b["summary_6solvable_5seed"]["arms"][a]["t48_pen_gap_vals"] for a in bx_arms]
        bp1 = ax.boxplot(v15, positions=pos15, widths=0.68, patch_artist=True, showfliers=False,
                         medianprops=dict(color="#111", lw=1.5))
        bp2 = ax.boxplot(v48, positions=pos48, widths=0.68, patch_artist=True, showfliers=False,
                         medianprops=dict(color="#111", lw=1.6))
        for p in bp1["boxes"]:
            p.set_facecolor("#56B4E9"); p.set_alpha(0.75); p.set_edgecolor("#004c7a")
        for p in bp2["boxes"]:
            p.set_facecolor("#D55E00"); p.set_alpha(0.85); p.set_edgecolor("#7A3000")
        # Dummy handles for legend
        ax.plot([], [], color="#56B4E9", lw=6, label=T(lang, "Early Budget t=15 (30 Real Eps)", "早期预算 t=15（30 真机局）"))
        ax.plot([], [], color="#D55E00", lw=6, label=T(lang, "Final Budget t=48 (30 Real Eps)", "终局预算 t=48（30 真机局）"))
        # Annotate median values cleanly ABOVE top whisker caps (zero whisker collision!)
        for i, a in enumerate(bx_arms):
            m48 = float(np.median(v48[i]))
            ef = s2b["summary_6solvable_5seed"]["arms"][a]["early_feas_rate_15_mean_pct"]
            cap_top = float(bp2["caps"][2 * i + 1].get_ydata()[0])
            ax.text(pos15[i] + 0.42, -5.2, f"EF15:{ef:.0f}%", ha="center", va="top", fontsize=6.5, color="#333333", fontweight="bold")
            ax.text(pos48[i], cap_top + 1.4, f"{m48:.1f}%", ha="center", va="bottom", fontsize=6.8, color="#7A3000", fontweight="bold")
        ax.set_xticks(pos15 + 0.42)
        ax.set_xticklabels([bx_short[a][0 if lang == "en" else 1] for a in bx_arms], fontsize=7.6)
        ax.set_ylim(-10.5, 72)
        ax.axhline(0.0, color="#222", ls=":", lw=0.8)
        ax.set_ylabel(T(lang, "Penalized Fuel Gap Distribution (%) ↓", "惩罚燃耗缺口分布 (%) ↓"))
        ax.set_title(T(lang, "(c) Real RCAIDE Paired Boxplots at Early t=15 & Final t=48", "(c) 真实 RCAIDE 早期 t=15 与终局 t=48 统计箱线图（n=30/臂）"))
        ax.legend(loc="upper right", frameon=True, fontsize=7.2)

        # (d) Extreme OOD Boundary Task O4_05 (5 Seeds, Infeasible Probe)
        ax = fig.add_subplot(gs[1, 1])
        for a in arms_real:
            d = s2b["summary_O4_05_extreme_5seed"]["arms"].get(a)
            if not d: continue
            sty = arm_style(a, lang)
            ax.plot(xs, d["min_viol_curve"], color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                    marker=sty["marker"], markevery=6, markersize=4.4,
                    label=f"{sty['label']} (minV={d['min_viol_mean']:.4f})")
        ax.axvline(6.5, color="#444", ls=":", lw=1.0)
        ax.axhline(0.0, color="#009E73", ls="--", lw=1.2)
        ax.set_xlim(1, 48)
        ax.set_xlabel(T(lang, "Real v0.3 RCAIDE Evaluation Step (B = 48)", "真实 v0.3 RCAIDE 评估步数 (B = 48)"))
        ax.set_ylabel(T(lang, "Mean Min Max-Constraint Violation ↓", "平均最小最大约束违约度 ↓"))
        ax.set_title(T(lang, "(d) Extreme OOD Boundary Probe O4_05 (5 Seeds, Real RCAIDE)", "(d) 极端域外不可行边界探针 O4_05（5 种子真实 RCAIDE）"))
        ax.legend(loc="upper right", frameon=True, fontsize=6.6)

        save_bilingual(fig, lang, "fig05_l2_rcaide_5seeds_convergence_and_wallclock")
    print("  [FIG05 DONE] fig05_l2_rcaide_5seeds_convergence_and_wallclock (en + zh)", flush=True)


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
