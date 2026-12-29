# -*- coding: utf-8 -*-
"""Shared Okabe-Ito SMO publication styling, bilingual font/text helper, and path registry."""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

PLOTTING_DIR = Path(__file__).resolve().parent
HERE = PLOTTING_DIR.parent
REPO_ROOT = HERE.parent
VAL_DIR = HERE / "validation"
FIG_ROOT = HERE / "figures"
EN_DIR = FIG_ROOT / "en"
ZH_DIR = FIG_ROOT / "zh"
CSV_DIR = FIG_ROOT / "source_tables"

MSCA2_RO = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2")
MSCA1_RO = MSCA2_RO.parent / "msca_1"
CONCORDE_V2_DIR = REPO_ROOT / "supersonic_mdo_cfd" / "concorde_mdo_v2"


def T(lang: str, en: str, zh: str) -> str:
    return en if lang == "en" else zh


def set_lang_rc(lang: str) -> None:
    if lang == "zh":
        plt.rcParams.update({
            "font.family": "sans-serif",
            "font.sans-serif": ["Microsoft YaHei", "DejaVu Sans", "SimHei"],
            "axes.unicode_minus": False,
        })
    else:
        plt.rcParams.update({
            "font.family": "sans-serif",
            "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
            "axes.unicode_minus": True,
        })
    plt.rcParams.update({
        "font.size": 9.2,
        "axes.titlesize": 10.2,
        "axes.titleweight": "bold",
        "axes.labelsize": 9.2,
        "xtick.labelsize": 8.2,
        "ytick.labelsize": 8.2,
        "legend.fontsize": 7.5,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.alpha": 0.25,
        "grid.linestyle": "--",
        "figure.facecolor": "white",
        "savefig.facecolor": "white",
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    })


def save_bilingual(fig: plt.Figure, lang: str, stem: str) -> None:
    EN_DIR.mkdir(parents=True, exist_ok=True)
    ZH_DIR.mkdir(parents=True, exist_ok=True)
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    if lang == "en":
        fig.savefig(EN_DIR / f"{stem}.png", dpi=300, bbox_inches="tight", facecolor="white")
        fig.savefig(EN_DIR / f"{stem}.pdf", bbox_inches="tight", facecolor="white")
    else:
        fig.savefig(ZH_DIR / f"{stem}.png", dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# Unified Okabe-Ito colorblind-safe method styles across all 12 figures
ARM_META: dict[str, dict[str, Any]] = {
    "MSCA_Unified":           dict(color="#D55E00", ls="-",  lw=2.5, marker="o", en="MSCA-Unified (Cold)",      zh="MSCA-Unified（冷启动）"),
    "WarmStart_MSCA":         dict(color="#009E73", ls="-",  lw=2.4, marker="D", en="WarmStart-MSCA (Guarded)", zh="WarmStart-MSCA（偏移保护热启）"),
    "MSCA_Unified_DimScaled": dict(color="#882255", ls="-",  lw=2.4, marker="*", en="MSCA-Unified + DimScaled", zh="MSCA-Unified+维数缩放GP"),
    "MSCA_Unified_Frozen":    dict(color="#E69F00", ls="--", lw=1.9, marker="s", en="MSCA-Unified Frozen (K=0)",zh="MSCA-Unified 冻结（K=0）"),
    "MSCA_PolicyAnneal":      dict(color="#CC79A7", ls="--", lw=1.7, marker="v", en="MSCA w/o Prior",           zh="MSCA 去核先验"),
    "IterDecay_Prior_LogCEI": dict(color="#332288", ls="-.", lw=1.9, marker="P", en="IterDecay-Prior (ICLR'26)",zh="IterDecay 先验衰减（ICLR'26）"),
    "LogCEI_DimScaled":       dict(color="#117733", ls=":",  lw=2.0, marker="X", en="LogCEI-DimScaled (ICML'24)",zh="LogCEI 维数缩放（ICML'24）"),
    "WarmStart_CEI":          dict(color="#44AA99", ls="-.", lw=1.8, marker="d", en="WarmStart-CEI",            zh="WarmStart-CEI"),
    "LogCEI":                 dict(color="#0072B2", ls="-",  lw=1.8, marker="^", en="LogCEI",                   zh="LogCEI"),
    "MSCA_v2":                dict(color="#E69F00", ls=":",  lw=1.7, marker="s", en="MSCA-v2 (#35)",            zh="MSCA-v2（旧版）"),
    "MSCA_v2_Full":           dict(color="#E69F00", ls=":",  lw=1.7, marker="s", en="MSCA-v2 (#35)",            zh="MSCA-v2（旧版）"),
    "MSCA_v2_Adapted":        dict(color="#E69F00", ls=":",  lw=1.7, marker="s", en="MSCA-v2 Adapted (#35/#38)",zh="MSCA-v2 适应（旧版）"),
    "MSCA_v2_Frozen":         dict(color="#DDCC77", ls=":",  lw=1.6, marker="h", en="MSCA-v2 Frozen (#35/#38)", zh="MSCA-v2 冻结（旧版）"),
    "RGPE_Transfer_cEI":      dict(color="#56B4E9", ls="--", lw=1.7, marker="p", en="RGPE-Transfer-cEI",        zh="RGPE 迁移 cEI"),
    "SCBO":                   dict(color="#AA4499", ls="-",  lw=1.6, marker="v", en="SCBO",                     zh="SCBO"),
    "MSCA_v1":                dict(color="#56B4E9", ls=":",  lw=1.4, marker="<", en="MSCA-v1 (#31)",            zh="MSCA-v1"),
    "PSO":                    dict(color="#666666", ls="--", lw=1.3, marker="x", en="PSO",                      zh="PSO 粒子群"),
    "DE_Constrained":         dict(color="#666666", ls="--", lw=1.3, marker="x", en="DE-Constrained",           zh="DE 差分进化"),
    "Random_Sobol":           dict(color="#999999", ls=":",  lw=1.2, marker=".", en="Random-Sobol",             zh="Random-Sobol"),
}


def arm_style(arm: str, lang: str) -> dict[str, Any]:
    m = ARM_META.get(arm, dict(color="#555555", ls="-", lw=1.5, marker="o", en=arm, zh=arm))
    return dict(color=m["color"], ls=m["ls"], lw=m["lw"], marker=m["marker"], label=m[lang])
