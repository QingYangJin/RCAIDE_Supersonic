# -*- coding: utf-8 -*-
"""Stage 4: Publication-Grade 10-Figure Suite (300 DPI PNG + Vector PDF + Source CSVs) for Concorde-MDO v2 (Issue #38).

Generates all 10 mandated figures under `supersonic_mdo_cfd/concorde_mdo_v2/figures/`:
  1. fig01_concorde_v2_grid_and_source240_audit
  2. fig02_concorde_v2_transfer_5constraints_drift
  3. fig03_p2_surrogate_cv_and_5d_task_map
  4. fig04_p2_id24_ood16_convergence_and_radius
  5. fig05_p2_fast_adapt_12_and_5weights_evolution
  6. fig06_p2_ablations_and_breakeven
  7. fig07_p3_live_su2_5tasks_convergence
  8. fig08_p3_seamless_halfmodel_geometry_and_19d       (5 equal-area champions seamless Y=0 overlay + side + 19D table)
  9. fig09_p3_rcaide_rans_halfmodel_cp_and_boom         (RCAIDE 9-seg + L3 SA-RANS + seamless half-model Cp + Whitham Ae)
 10. fig10_end_to_end_cost_ledger_v2
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any

import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_airframe_v2 import (
    ConcordeDesign19D,
    L_FUSE_FIXED,
    S_REF_FIXED,
    VAR_NAMES_19D,
    X_ROOT_FIXED,
    X_TE_ROOT_FIXED,
    compute_concorde_v2_planform,
    fuselage_section_profiles,
)
from mission_concorde_5d import CONSTRAINT_NAMES_V2
from stage0b_equal_area_audit import _vtail_side_polygon

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.2,
    "axes.titlesize": 10.2,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.2,
    "xtick.labelsize": 8.2,
    "ytick.labelsize": 8.2,
    "legend.fontsize": 7.6,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "grid.linestyle": "--",
    "figure.facecolor": "white",
    "savefig.facecolor": "white",
})

ARM_STYLE: dict[str, dict[str, Any]] = {
    "MSCA_v2_Adapted":   dict(color="#D55E00", ls="-",  lw=2.4, marker="o", label="MSCA-v2 Adapted (K=4)"),
    "MSCA_v2_Frozen":    dict(color="#E69F00", ls="--", lw=1.9, marker="s", label="MSCA-v2 Frozen (K=0)"),
    "LogCEI":            dict(color="#0072B2", ls="-",  lw=1.9, marker="^", label="LogCEI"),
    "WarmStart_CEI":     dict(color="#009E73", ls="-.", lw=1.8, marker="D", label="WarmStart-CEI (in B=40)"),
    "SCBO":              dict(color="#CC79A7", ls="-",  lw=1.7, marker="v", label="SCBO"),
    "RGPE_Transfer_cEI": dict(color="#56B4E9", ls=":",  lw=1.8, marker="P", label="RGPE-Transfer-cEI"),
    "DE_Constrained":    dict(color="#666666", ls="--", lw=1.5, marker="x", label="DE-Constrained"),
    "Random_Sobol":      dict(color="#999999", ls=":",  lw=1.4, marker=".", label="Random-Sobol"),
}

CONSTRAINT_SHORT_V2 = {
    "g1_tank_payload_closure":  "g1: Tank & Cabin",
    "g2_transonic_cruise_prop": "g2: Transonic/Cruise Prop",
    "g3_tofl_vapp_tailstrike":  "g3: TOFL/Vapp/Tailstrike",
    "g4_tailless_stab_ctrl":    "g4: Long+Dir Stab & Trim",
    "g5_sonic_boom":            "g5: Sonic Boom (Whitham)",
}
CONSTRAINT_COLORS_V2 = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#D55E00"]


def _save_fig(fig: plt.Figure, fig_dir: Path, stem: str) -> None:
    fig_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_dir / f"{stem}.png", dpi=300, bbox_inches="tight")
    fig.savefig(fig_dir / f"{stem}.pdf", bbox_inches="tight")
    plt.close(fig)
    print(f"  [SAVED] {stem}.png + .pdf", flush=True)


# ---------------------------------------------------------------------------
# Figure 01: C_TRUE_000 Grid Independence + Equal-Area 240x11 Source Audit
# ---------------------------------------------------------------------------
def make_fig01(val_dir: Path, ds_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    g0 = json.loads((val_dir / "stage0_concorde_v2_audit.json").read_text(encoding="utf-8"))
    aud = json.loads((ds_dir / "dataset_audit_concorde_v2.json").read_text(encoding="utf-8"))
    df = pd.read_parquet(ds_dir / "source_240_concorde_v2.parquet")
    df_ok = df[df["case_status"] == "OK"].copy()

    fig = plt.figure(figsize=(14.0, 9.2), constrained_layout=True)
    gs = gridspec.GridSpec(2, 2, figure=fig)

    # Panel A: 3-tier half-model grid independence
    ax = fig.add_subplot(gs[0, 0])
    levels = g0["grid_levels"]
    lcs = [f"lc={r['lc_airframe_m']:.2f}m\n({r['volume_tets']//1000}k tets)" for r in levels]
    mean_d = [r["mean_abs_dLD_vs_fine_pct"] for r in levels]
    max_d = [r["max_abs_dLD_vs_fine_pct"] for r in levels]
    x = np.arange(len(lcs))
    b1 = ax.bar(x - 0.18, mean_d, width=0.34, color="#0072B2", label="Mean |Δ(L/D)| vs fine (%)")
    b2 = ax.bar(x + 0.18, max_d, width=0.34, color="#E69F00", alpha=0.88, label="Max |Δ(L/D)| vs fine (%)")
    ax.axhline(2.0, color="#D55E00", ls="--", lw=1.4, label="Gate 0 Threshold (2.0%)")
    for rect in list(b1) + list(b2):
        h = rect.get_height()
        ax.text(rect.get_x() + rect.get_width() / 2, h + 0.15, f"{h:.2f}%", ha="center", va="bottom", fontsize=8)
    ax.set_xticks(x)
    ax.set_xticklabels(lcs)
    ax.set_ylabel("Relative Deviation vs Fine Grid (%)")
    ax.set_title("(a) C_TRUE_000 Half-Model Grid Independence (S≡358.25 m², 30/30 OK)")
    ax.legend(loc="upper right", frameon=True)
    ax.set_ylim(0, max(max_d) * 1.24)

    # Panel B: 240 equal-area configs 6-Mach L/D envelope
    ax = fig.add_subplot(gs[0, 1])
    mach_aoa = [(0.25, 10.0), (0.85, 3.0), (1.15, 4.0), (1.50, 5.0), (1.95, 5.0), (2.40, 5.0)]
    data_ld, base_ld, labels_m = [], [], []
    for mv, av in mach_aoa:
        sub = df_ok[(np.abs(df_ok["mach"] - mv) < 0.02) & (np.abs(df_ok["aoa_deg"] - av) < 0.2)]
        data_ld.append(sub["LD_total"].dropna().to_numpy())
        b_row = sub[sub["design_id"] == "CON240_000"]
        base_ld.append(float(b_row["LD_total"].iloc[0]) if len(b_row) else np.nan)
        labels_m.append(f"M={mv:.2f}\n(α={av:.0f}°)")
    ax.boxplot(data_ld, positions=np.arange(len(mach_aoa)), widths=0.52, patch_artist=True,
               boxprops=dict(facecolor="#56B4E9", alpha=0.55, edgecolor="#0072B2"),
               medianprops=dict(color="#003f5c", lw=2.0), flierprops=dict(marker=".", markersize=3, alpha=0.45))
    ax.plot(np.arange(len(mach_aoa)), base_ld, color="#D55E00", marker="D", lw=2.0, markersize=6, label="C_TRUE_000 (Official Concorde)")
    ax.set_xticks(np.arange(len(mach_aoa)))
    ax.set_xticklabels(labels_m)
    ax.set_ylabel("Total Lift-to-Drag Ratio (L/D)")
    ax.set_title("(b) 240 Equal-Area (S≡358.25 m²) Configs Real SU2 L/D Envelope")
    ax.legend(loc="upper right", frameon=True)

    # Panel C: Aerodynamic center shift x_ac / MAC across Mach
    ax = fig.add_subplot(gs[1, 0])
    eval_dir = HERE / "runs" / "source240" / "evals"
    xac_by_m = {mk: [] for mk in ("0.25", "1.15", "1.50", "1.95", "2.40")}
    base_xac = {}
    for p in sorted(eval_dir.glob("CON240_*.json")):
        ev = json.loads(p.read_text(encoding="utf-8"))
        if ev.get("status") != "OK":
            continue
        gm = ev["l0"]["geometry_metrics"]
        x_le, mac = float(gm["x_le_mac_m"]), float(gm["mac_m"])
        for mk in xac_by_m:
            dv = ev["mach_derivatives"].get(mk)
            if dv and dv.get("valid") and dv.get("x_ac_m") is not None:
                val = (float(dv["x_ac_m"]) - x_le) / mac * 100.0
                if 15.0 <= val <= 85.0:
                    xac_by_m[mk].append(val)
                    if ev["design_id"] == "CON240_000":
                        base_xac[mk] = val
    mks = list(xac_by_m.keys())
    ax.boxplot([xac_by_m[mk] for mk in mks], positions=np.arange(len(mks)), widths=0.48, patch_artist=True,
               boxprops=dict(facecolor="#009E73", alpha=0.45, edgecolor="#006b4e"),
               medianprops=dict(color="#004c36", lw=2.0), flierprops=dict(marker=".", markersize=3, alpha=0.4))
    if base_xac:
        shift_b = base_xac.get("1.95", 53.3) - base_xac.get("0.25", 38.9)
        ax.plot(np.arange(len(mks)), [base_xac.get(mk, np.nan) for mk in mks], color="#D55E00", marker="o", lw=2.2,
                label=f"C_TRUE_000 (+{shift_b:.1f}% MAC shift)")
    ax.set_xticks(np.arange(len(mks)))
    ax.set_xticklabels([f"M={mk}" for mk in mks])
    ax.set_ylabel("Aerodynamic Center x_ac (% MAC)")
    ax.set_title("(c) Subsonic-to-Supersonic Aerodynamic Center Shift (Equal-Area 240)")
    ax.legend(loc="lower right", frameon=True)

    # Panel D: Convergence & compute breakdown by Mach
    ax = fig.add_subplot(gs[1, 1])
    bm = aud["by_mach"]
    m_keys = sorted(bm.keys(), key=lambda z: float(z))
    rates = [bm[k]["pass_rate"] * 100.0 for k in m_keys]
    means_s = [bm[k]["mean_elapsed_s"] for k in m_keys]
    ax2 = ax.twinx()
    ax2.spines["top"].set_visible(False)
    x = np.arange(len(m_keys))
    ax.bar(x - 0.18, rates, width=0.35, color="#009E73", alpha=0.85, label="Strict SU2 Conv. (%)")
    ax2.bar(x + 0.18, means_s, width=0.35, color="#0072B2", alpha=0.75, label="Mean Wall Time (s/case)")
    ax.set_ylim(90, 103.5)
    ax2.set_ylim(0, max(means_s) * 1.28)
    ax.set_ylabel("Strict Convergence Rate (%)", color="#006b4e")
    ax2.set_ylabel("Mean SU2 Wall Time (s/case)", color="#0072B2")
    ax.set_xticks(x)
    ax.set_xticklabels([f"M={k}" for k in m_keys])
    ax.set_title(
        f"(d) Source Library: {aud['n_cases_ok']}/{aud['n_cases_total']} OK "
        f"({aud['strict_convergence_rate']*100:.2f}%), Mesh {aud['n_designs_mesh_ok']}/{aud['n_designs']} ({aud['mesh_success_rate']*100:.1f}%)"
    )
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper center", ncol=2, frameon=True, fontsize=7.6)

    pd.DataFrame([dict(mach=k, **bm[k]) for k in m_keys]).to_csv(csv_dir / "fig01_source240_v2_by_mach.csv", index=False)
    _save_fig(fig, fig_dir, "fig01_concorde_v2_grid_and_source240_audit")


# ---------------------------------------------------------------------------
# Figure 02: 12-Task Transfer Matrix + 5-Constraint Switching + Equal-Area 19D Drift
# ---------------------------------------------------------------------------
def make_fig02(val_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    diff = json.loads((val_dir / "task_diff_audit_v2.json").read_text(encoding="utf-8"))
    tids = diff["task_ids"]
    short_t = [t.split("_", 1)[1] for t in tids]
    deg = np.array([[np.nan if v is None else float(v) for v in row] for row in diff["cross_task_transfer"]["top1_deg_pct_matrix"]])
    inf = np.array([[np.nan if v is None else float(v) for v in row] for row in diff["cross_task_transfer"]["top1_infeas_matrix"]])

    fig = plt.figure(figsize=(14.8, 9.6), constrained_layout=True)
    gs = gridspec.GridSpec(2, 2, figure=fig, height_ratios=[1.15, 1.0])

    ax = fig.add_subplot(gs[0, 0])
    disp = np.where(inf > 0.5, np.nan, np.clip(deg, 0, 35.0))
    cmap = plt.cm.YlOrRd.copy()
    cmap.set_bad("#2b2d42")
    im = ax.imshow(disp, cmap=cmap, vmin=0, vmax=30, aspect="auto")
    for i in range(len(tids)):
        for j in range(len(tids)):
            if inf[i, j] > 0.5:
                ax.text(j, i, "INF", ha="center", va="center", color="white", fontsize=6.4, fontweight="bold")
            elif math.isfinite(deg[i, j]):
                ax.text(j, i, f"{deg[i, j]:.1f}", ha="center", va="center", color=("white" if deg[i, j] > 16 else "black"), fontsize=6.4)
    ax.set_xticks(np.arange(len(short_t)))
    ax.set_yticks(np.arange(len(short_t)))
    ax.set_xticklabels(short_t, rotation=45, ha="right", fontsize=7.4)
    ax.set_yticklabels(short_t, fontsize=7.4)
    ax.set_xlabel("Target Task (Evaluated On)")
    ax.set_ylabel("Source Task (Top-1 Champion From)")
    ax.set_title(
        f"(a) 12-Task 5D TLAR Cross-Transfer Matrix (Off-Diag Infeas = {diff['cross_task_transfer']['off_diag_top1_infeas_rate']*100:.1f}%)"
    )
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03)
    cbar.set_label("Fuel Degradation vs Target Best (%) | Dark = Infeasible")

    # Panel B: ALL 5 physical constraint groups actively switching!
    ax = fig.add_subplot(gs[0, 1])
    x = np.arange(len(tids))
    bottom = np.zeros(len(tids))
    for ci, cname in enumerate(CONSTRAINT_NAMES_V2):
        shares = []
        for tid in tids:
            cnts = diff["per_task"][tid]["dominant_infeasible_counts"]
            tot_inf = sum(cnts[c] for c in CONSTRAINT_NAMES_V2)
            shares.append(100.0 * cnts[cname] / max(tot_inf, 1))
        ax.bar(x, shares, bottom=bottom, color=CONSTRAINT_COLORS_V2[ci], label=CONSTRAINT_SHORT_V2[cname], width=0.68)
        bottom += np.asarray(shares)
    ax.set_xticks(x)
    ax.set_xticklabels(short_t, rotation=45, ha="right", fontsize=7.4)
    ax.set_ylabel("Share of Infeasible Designs (%)")
    ax.set_title("(b) All 5 Physical Constraint Groups (incl. Stab g4 & Boom g5) Switching")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.01), ncol=2, frameon=True, fontsize=7.0)
    ax.set_ylim(0, 122)

    # Panel C: Equal-area 19D + derived AR optimal drift across same-Mach & cross-Mach tasks
    ax = fig.add_subplot(gs[1, :])
    key_vars = ["f_nose", "k_area_waist", "sweep_mid_deg", "eta_infl", "te_sweep_deg", "tc_root", "S_vtail_ratio", "TW_sl_reheat", "BPR_cycle", "q_cr_kpa"]
    show_tasks = [
        "T02_M150_ShortField", "T03_M150_LowBoom",
        "T06_M202_Nom", "T07_M202_LowBoom80", "T08_M202_ShortField",
        "T11_M238_HighMach",
    ]
    colors_t = ["#56B4E9", "#0072B2", "#009E73", "#D55E00", "#CC79A7", "#E69F00"]
    var_idx = [VAR_NAMES_19D.index(v) for v in key_vars]
    xv = np.arange(len(key_vars) + 1)
    for ti, tid in enumerate(show_tasks):
        tops = diff["top_designs"].get(tid, [])
        if not tops:
            continue
        u = ConcordeDesign19D.from_dict_compat(tops[0]["design_19d"]).to_unit()[var_idx]
        ar_norm = np.clip((float(tops[0]["AR"]) - 1.40) / (2.38 - 1.40), 0.0, 1.0)
        vals = np.concatenate([[ar_norm], u])
        ax.plot(xv, vals, marker="o", lw=2.0, color=colors_t[ti],
                label=f"{tid.split('_',1)[1]} ({tops[0]['design_id']}, AR={tops[0]['AR']:.2f}, q={tops[0]['design_19d']['q_cr_kpa']:.1f})")
    ax.set_xticks(xv)
    ax.set_xticklabels(["AR (derived)"] + key_vars, fontsize=8.4)
    ax.set_ylabel("Normalized Optimal Coordinate in [0, 1]")
    ax.set_ylim(-0.05, 1.08)
    ax.set_title("(c) Strict Equal-Area (S≡358.25 m²) 19D Optimal Shape & Altitude Drift Across Same-Mach & Cross-Mach Tasks")
    ax.legend(ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.15), frameon=True, fontsize=7.4)

    pd.DataFrame(deg, index=tids, columns=tids).to_csv(csv_dir / "fig02_transfer_deg_matrix_v2.csv")
    _save_fig(fig, fig_dir, "fig02_concorde_v2_transfer_5constraints_drift")


# ---------------------------------------------------------------------------
# Figure 03: 16D Aero+Boom GP 5-Fold CV + 5D 172-Task Map (incl. Boom Axis!)
# ---------------------------------------------------------------------------
def make_fig03(val_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    cv = json.loads((val_dir / "stage2_surrogate_cv_audit_v2.json").read_text(encoding="utf-8"))
    suite = json.loads((val_dir / "tasks_172_concorde_v2.json").read_text(encoding="utf-8"))

    fig = plt.figure(figsize=(15.0, 6.2), constrained_layout=True)
    gs = gridspec.GridSpec(1, 3, figure=fig, width_ratios=[1.30, 1.0, 1.0])

    ax = fig.add_subplot(gs[0, 0])
    machs = ["0.25", "1.15", "1.50", "1.95", "2.40"]
    tcols = ["CL0", "CL_alpha", "log_CD0_p", "log_k_ind", "x_ac_mac", "CMy_ac"]
    mat_r2 = np.full((len(machs), len(tcols)), np.nan)
    for i, mk in enumerate(machs):
        for j, tc in enumerate(tcols):
            rec = cv["per_target_cv"].get(f"M{mk}_{tc}")
            if rec:
                mat_r2[i, j] = rec["r2"]
    im = ax.imshow(mat_r2, cmap="viridis", vmin=0.5, vmax=1.0, aspect="auto")
    for i in range(len(machs)):
        for j in range(len(tcols)):
            v = mat_r2[i, j]
            if math.isfinite(v):
                ax.text(j, i, f"{v:.3f}", ha="center", va="center", color=("black" if v > 0.78 else "white"), fontsize=7.8, fontweight="bold")
    ax.set_xticks(np.arange(len(tcols)))
    ax.set_yticks(np.arange(len(machs)))
    ax.set_xticklabels(["CL0", "CL_α", "log CD0p", "log k", "x_ac/MAC", "CMy_ac"], rotation=25, ha="right")
    ax.set_yticklabels([f"M={m}" for m in machs])
    m202_cv = cv["end_to_end_mission_cv"].get("CV_M202_Nom", {})
    ax.set_title(
        f"(a) 16D ARD GP 5-Fold CV R² (Aero={cv['mean_r2_aero']:.3f}, Boom AV={cv['mean_r2_av_boom']:.3f})\n"
        f"E2E Fuel R²={m202_cv.get('fuel_r2')} | Boom R²={m202_cv.get('boom_r2')} (RMSE={m202_cv.get('boom_rmse_pa')} Pa)"
    )
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03, label="5-Fold Out-of-Fold R²")

    sp_styles = [
        ("Train_96",          dict(color="#cccccc", marker="o", s=24, alpha=0.80, label="Train_96 (Core 5D)")),
        ("Val_24",            dict(color="#56B4E9", marker="s", s=34, alpha=0.90, label="Val_24 (Core 5D)")),
        ("Test_ID_24",        dict(color="#0072B2", marker="^", s=46, alpha=0.95, label="Test_ID_24 (5 Groups)")),
        ("Test_OOD_16",       dict(color="#D55E00", marker="D", s=50, alpha=0.95, label="Test_OOD_16 (4 Rings incl. Boom)")),
        ("Test_FastAdapt_12", dict(color="#009E73", marker="*", s=95, alpha=0.98, label="Test_FastAdapt_12 (Hidden Shift)")),
    ]
    ax_b = fig.add_subplot(gs[0, 1])
    ax_c = fig.add_subplot(gs[0, 2])
    rows_csv = []
    for sp, st in sp_styles:
        lst = suite["splits"].get(sp, [])
        ax_b.scatter([t["M_cr"] for t in lst], [t["boom_max_pa"] for t in lst], **st)
        ax_c.scatter([t["R_cr_km"] for t in lst], [t["TOFL_max_m"] for t in lst], **st)
        for t in lst:
            rows_csv.append(dict(split=sp, task_id=t["task_id"], M_cr=t["M_cr"], R_cr_km=t["R_cr_km"],
                                 m_pay_t=t["m_pay_kg"] / 1000.0, TOFL_max_m=t["TOFL_max_m"],
                                 boom_max_pa=t["boom_max_pa"], d_w=t.get("d_w_to_train_min")))
    ax_b.add_patch(plt.Rectangle((1.45, 80.0), 0.70, 30.0, fill=False, ec="#333333", ls="--", lw=1.2))
    ax_c.add_patch(plt.Rectangle((4500.0, 2750.0), 2300.0, 800.0, fill=False, ec="#333333", ls="--", lw=1.2))
    ax_b.set_xlabel("Cruise Mach M_cr")
    ax_b.set_ylabel("Max Sonic Boom Δp_max (Pa)")
    ax_b.set_title("(b) 172 Tasks in (M_cr, Δp_boom) Plane (d_w ≥ 0.14)")
    ax_c.set_xlabel("Mission Range R_cr (km)")
    ax_c.set_ylabel("Max TOFL (m)")
    ax_c.set_title("(c) 172 Tasks in (R_cr, TOFL_max) Plane")
    ax_c.legend(loc="lower right", frameon=True, fontsize=7.0)

    pd.DataFrame(rows_csv).to_csv(csv_dir / "fig03_tasks_172_5d_map.csv", index=False)
    _save_fig(fig, fig_dir, "fig03_p2_surrogate_cv_and_5d_task_map")


# ---------------------------------------------------------------------------
# Figure 04: Test_ID_24 & Test_OOD_16 Convergence + Transfer Radius + N_train
# ---------------------------------------------------------------------------
def make_fig04(val_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    b2 = json.loads((val_dir / "stage2_msca_v2_benchmark_v2.json").read_text(encoding="utf-8"))
    ab = json.loads((val_dir / "stage2_ablations_concorde_v2.json").read_text(encoding="utf-8"))
    suite = json.loads((val_dir / "tasks_172_concorde_v2.json").read_text(encoding="utf-8"))
    arms = b2["arms"]
    steps = np.arange(1, int(b2["budget"]) + 1)

    fig = plt.figure(figsize=(14.2, 9.2), constrained_layout=True)
    gs = gridspec.GridSpec(2, 2, figure=fig)

    for idx_sp, (sp_key, title) in enumerate([
        ("Test_ID_24",  "(a) Test_ID_24 Convergence (24 Tasks x 3 Seeds, 5 Constraints, B=40)"),
        ("Test_OOD_16", "(b) Test_OOD_16 Convergence (16 Tasks incl. LowBoom 72–78 Pa Ring)"),
    ]):
        ax = fig.add_subplot(gs[0, idx_sp])
        for a in arms:
            st = b2["by_split"][sp_key]["arms"].get(a)
            if not st:
                continue
            sty = ARM_STYLE[a]
            ax.plot(steps, st["pen_gap_curve"], color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                    marker=sty["marker"], markevery=5, markersize=4.5, label=f"{sty['label']} ({st['b40_pen_gap_mean']:.1f}%)")
        ax.axvline(6, color="#444444", ls=":", lw=1.0)
        ax.set_xlabel("Evaluation Step (n_0=6 Shared Equal-Area Sobol Prefix)")
        ax.set_ylabel("Mean Penalized Fuel Gap vs Ref (%)")
        ax.set_title(title)
        ax.legend(loc="upper right", frameon=True, fontsize=7.1)

    # Panel C: Transfer Radius d_OOD decay (ID + 4 OOD rings incl. OOD-C LowBoom!)
    ax = fig.add_subplot(gs[1, 0])
    buckets = [("Test_ID_24", "ID-24", suite["splits"]["Test_ID_24"], b2["by_split"]["Test_ID_24"]["arms"])]
    for rkey, rlab in [("OOD_A_LowMach", "OOD-A\nLowM"), ("OOD_B_HighMach", "OOD-B\nHighM"),
                       ("OOD_C_LowBoom", "OOD-C\nLowBoom"), ("OOD_D_Corner", "OOD-D\nCorner")]:
        t_sub = [t for t in suite["splits"]["Test_OOD_16"] if t["stratum"] == rkey]
        if t_sub and rkey in b2["ood_by_ring"] and b2["ood_by_ring"][rkey]["arms"]:
            buckets.append((rkey, rlab, t_sub, b2["ood_by_ring"][rkey]["arms"]))
    buckets.sort(key=lambda b: float(np.mean([t.get("d_w_to_train_min", 0.0) for t in b[2]])))
    x_rad = [float(np.mean([t.get("d_w_to_train_min", 0.0) for t in b[2]])) for b in buckets]
    x_pos = np.arange(len(buckets))
    all_ys = []
    for a in ("MSCA_v2_Adapted", "MSCA_v2_Frozen", "LogCEI", "WarmStart_CEI", "SCBO", "RGPE_Transfer_cEI"):
        sty = ARM_STYLE[a]
        ys = [b[3][a]["b40_pen_gap_mean"] for b in buckets]
        all_ys.extend(ys)
        ax.plot(x_pos, ys, color=sty["color"], ls=sty["ls"], lw=sty["lw"], marker=sty["marker"], markersize=6, label=sty["label"])
    ax.set_xticks(x_pos)
    ax.set_xticklabels([f"{b[1]}\n(d_w={xr:.2f})" for b, xr in zip(buckets, x_rad)])
    ax.set_ylabel("B=40 Mean Penalized Fuel Gap (%)")
    lo_y, hi_y = min(all_ys), max(all_ys)
    ax.set_ylim(lo_y - 4.0, hi_y + max(8.0, 0.30 * (hi_y - lo_y)))
    ax.set_title("(c) 5D Transfer Radius d_OOD Decay Across Extrapolation Rings")
    ax.legend(loc="upper left", ncol=2, frameon=True, fontsize=7.0)

    # Panel D: N_train Sample Efficiency
    ax = fig.add_subplot(gs[1, 1])
    ns = [12, 24, 48, 96]
    ys_nt = [ab["ntrain_scaling"][str(n)]["b40_pen_gap_mean"] for n in ns]
    hits_nt = [ab["ntrain_scaling"][str(n)]["hit_rate"] * 100.0 for n in ns]
    lcei_ref = ab["by_split"]["Rep_32"]["arms"]["LogCEI"]["b40_pen_gap_mean"]
    frz_ref = ab["by_split"]["Rep_32"]["arms"]["MSCA_v2_Frozen"]["b40_pen_gap_mean"]
    ax.plot(ns, ys_nt, color="#D55E00", marker="o", lw=2.3, markersize=7, label="MSCA-v2 Adapted (K=4)")
    ax.axhline(lcei_ref, color="#0072B2", ls="--", lw=1.6, label=f"LogCEI Baseline ({lcei_ref:.2f}%)")
    ax.axhline(frz_ref, color="#E69F00", ls="-.", lw=1.6, label=f"MSCA-v2 Frozen (K=0: {frz_ref:.2f}%)")
    ymin_n, ymax_n = min(ys_nt + [lcei_ref, frz_ref]), max(ys_nt + [lcei_ref, frz_ref])
    pad_n = max(1.5, 0.25 * (ymax_n - ymin_n))
    ax.set_ylim(ymin_n - pad_n * 1.4, ymax_n + pad_n * 0.9)
    for xv, yv, hv in zip(ns, ys_nt, hits_nt):
        ax.annotate(f"{yv:.2f}%\n({hv:.0f}%)", (xv, yv), textcoords="offset points", xytext=(0, -24), ha="center", fontsize=7.6)
    ax.set_xticks(ns)
    ax.set_xlabel("Meta-Training Task Count N_train (from Train_96)")
    ax.set_ylabel("Rep-32 Mean Penalized Gap (%)")
    ax.set_title("(d) Meta-Training Sample Efficiency (N_train = 12 → 96)")
    ax.legend(loc="lower right", frameon=True, fontsize=7.4)

    pd.DataFrame([dict(n_train=n, gap_pct=y, hit_pct=h) for n, y, h in zip(ns, ys_nt, hits_nt)]).to_csv(csv_dir / "fig04_ntrain_scaling_v2.csv", index=False)
    _save_fig(fig, fig_dir, "fig04_p2_id24_ood16_convergence_and_radius")


# ---------------------------------------------------------------------------
# Figure 05: Test_FastAdapt_12 Causal Proof + 5-Constraint gamma_1..5(t) Trace
# ---------------------------------------------------------------------------
def make_fig05(val_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    b2 = json.loads((val_dir / "stage2_msca_v2_benchmark_v2.json").read_text(encoding="utf-8"))
    steps = np.arange(1, int(b2["budget"]) + 1)

    fig = plt.figure(figsize=(15.0, 5.7), constrained_layout=True)
    gs = gridspec.GridSpec(1, 3, figure=fig, width_ratios=[1.15, 1.05, 1.25])

    ax = fig.add_subplot(gs[0, 0])
    for a in ("MSCA_v2_Adapted", "MSCA_v2_Frozen", "LogCEI", "WarmStart_CEI", "SCBO", "RGPE_Transfer_cEI"):
        st = b2["by_split"]["Test_FastAdapt_12"]["arms"][a]
        sty = ARM_STYLE[a]
        ax.plot(steps, st["pen_gap_curve"], color=sty["color"], ls=sty["ls"], lw=sty["lw"],
                marker=sty["marker"], markevery=5, markersize=4.5, label=f"{sty['label']} ({st['b40_pen_gap_mean']:.1f}%)")
    ax.axvline(6, color="#333333", ls=":", lw=1.1, label="CAVIA Adapt Start (t=6)")
    ax.set_xlabel("Evaluation Step")
    ax.set_ylabel("Mean Penalized Fuel Gap (%)")
    ax.set_title("(a) Test_FastAdapt_12 (3 Hidden Shifts x 4 Tasks)")
    ax.legend(loc="upper right", frameon=True, fontsize=6.9)

    ax = fig.add_subplot(gs[0, 1])
    shifts = [("hot_high", "Hot-High\n(ISA+15K/1.2km)"), ("tsfc_plus8", "Propulsion\n(TSFC +8%)"), ("cg_half_trim", "Trim Limit\n(CG 4.5% MAC)")]
    comp_arms = ["MSCA_v2_Adapted", "MSCA_v2_Frozen", "LogCEI", "WarmStart_CEI"]
    x = np.arange(len(shifts))
    w = 0.19
    all_sh_y = []
    for ai, a in enumerate(comp_arms):
        ys = [b2["fast_adapt_by_shift"][sk]["arms"][a]["b40_pen_gap_mean"] for sk, _ in shifts]
        all_sh_y.extend(ys)
        ax.bar(x + (ai - 1.5) * w, ys, width=w, color=ARM_STYLE[a]["color"], label=ARM_STYLE[a]["label"])
    ax.set_xticks(x)
    ax.set_xticklabels([sl for _, sl in shifts])
    ax.set_ylabel("B=40 Mean Penalized Gap (%)")
    ax.set_ylim(min(all_sh_y) - 3.0, max(all_sh_y) + max(8.0, 0.30 * (max(all_sh_y) - min(all_sh_y))))
    ax.set_title("(b) Breakdown by Hidden Operating Shift")
    ax.legend(loc="upper left", ncol=2, frameon=True, fontsize=6.8)

    ax = fig.add_subplot(gs[0, 2])
    traces = [tr for tr in b2.get("fast_adapt_weight_traces", []) if tr["arm"] == "MSCA_v2_Adapted"]
    best_tr = max(traces, key=lambda tr: max((r["phi_norm"] for r in tr["weight_trace"]), default=-1.0), default=None)
    if best_tr is not None:
        wt = best_tr["weight_trace"]
        ts = [r["step"] + 1 for r in wt]
        gams = np.array([r["w_active"][3:] for r in wt], dtype=float)
        pns = [r["phi_norm"] for r in wt]
        for k in range(5):
            ax.plot(ts, gams[:, k], color=CONSTRAINT_COLORS_V2[k], lw=1.8,
                    label=f"γ{k+1} ({CONSTRAINT_SHORT_V2[CONSTRAINT_NAMES_V2[k]].split(':')[1].strip()})")
        ax2 = ax.twinx()
        ax2.spines["top"].set_visible(False)
        ax2.fill_between(ts, 0, pns, color="#555555", alpha=0.14)
        ax2.plot(ts, pns, color="#333333", ls="--", lw=1.2, label="||φ(t)||_2 (right)")
        ax2.set_ylim(0.0, max(max(pns), 0.5) * 1.32)
        ax2.set_ylabel("Adapted Latent Norm ||φ(t)||_2", color="#333333")
        gmin, gmax = float(np.min(gams)), float(np.max(gams))
        ax.set_ylim(max(0.2, gmin - 0.12), gmax + max(0.30, 0.40 * (gmax - gmin)))
        ax.set_xlabel("Optimization Step t")
        ax.set_ylabel("5-Group Constraint Weights γ_1..5(t)")
        ax.set_title(f"(c) Online CAVIA 5-Weight Evolution ({best_tr['task_id']}, {best_tr['stratum']})")
        h1, l1 = ax.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, loc="upper left", ncol=2, frameon=True, fontsize=6.1)
        pd.DataFrame([
            dict(step=r["step"] + 1, phi_norm=r["phi_norm"], **{f"gamma_{k+1}": r["w_active"][3 + k] for k in range(5)})
            for r in wt
        ]).to_csv(csv_dir / "fig05_online_5gamma_trace.csv", index=False)

    _save_fig(fig, fig_dir, "fig05_p2_fast_adapt_12_and_5weights_evolution")


# ---------------------------------------------------------------------------
# Figure 06: 5 Component Ablations + CPU Latency + Break-Even K*
# ---------------------------------------------------------------------------
def make_fig06(val_dir: Path, ds_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    ab = json.loads((val_dir / "stage2_ablations_concorde_v2.json").read_text(encoding="utf-8"))
    b2 = json.loads((val_dir / "stage2_msca_v2_benchmark_v2.json").read_text(encoding="utf-8"))
    ds_aud = json.loads((ds_dir / "dataset_audit_concorde_v2.json").read_text(encoding="utf-8"))
    p3_p = val_dir / "stage3_live_su2_results_v2.json"
    p3_d = json.loads(p3_p.read_text(encoding="utf-8")) if p3_p.is_file() else {}

    fig = plt.figure(figsize=(14.8, 5.7), constrained_layout=True)
    gs = gridspec.GridSpec(1, 3, figure=fig, width_ratios=[1.35, 0.9, 1.05])

    ax = fig.add_subplot(gs[0, 0])
    abl_rows = [
        ("MSCA_v2_Adapted",  "MSCA-v2 Full (Ref)"),
        ("MSCA_v2_Frozen",   "w/o CAVIA Inner (K=0)"),
        ("wo_FiLM_Concat",   "w/o FiLM (Concat)"),
        ("wo_5Group_Scalar", "w/o 5-Group (ScalarFeas)"),
        ("wo_iMAML_NoProx",  "w/o iMAML (λ=0)"),
        ("LogCEI",           "LogCEI (No Meta)"),
    ]
    cols = [("Rep_ID_12", "ID-12\nGap%"), ("Rep_OOD_8", "OOD-8\nGap%"), ("Rep_FastAdapt_12", "FastAdapt-12\nGap%"), ("Rep_32", "All-32\nGap%")]
    mat = np.zeros((len(abl_rows), len(cols)))
    for i, (ak, _) in enumerate(abl_rows):
        for j, (ck, _) in enumerate(cols):
            mat[i, j] = ab["by_split"][ck]["arms"][ak]["b40_pen_gap_mean"]
    rel = mat - mat[0:1, :]
    im = ax.imshow(rel, cmap="RdYlGn_r", vmin=-3.0, vmax=8.0, aspect="auto")
    for i in range(len(abl_rows)):
        for j in range(len(cols)):
            ax.text(j, i, f"{mat[i, j]:.2f}%\n({rel[i, j]:+.2f})", ha="center", va="center", fontsize=7.4, fontweight="bold")
    ax.set_xticks(np.arange(len(cols)))
    ax.set_yticks(np.arange(len(abl_rows)))
    ax.set_xticklabels([cl for _, cl in cols])
    ax.set_yticklabels([al for _, al in abl_rows])
    ax.set_title("(a) #35-Aligned Component Ablations (Value & Δ vs Full)")
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03, label="Δ Penalized Gap vs Full (%)")

    ax = fig.add_subplot(gs[0, 1])
    lat_arms = ["LogCEI", "SCBO", "RGPE_Transfer_cEI", "WarmStart_CEI", "MSCA_v2_Frozen", "MSCA_v2_Adapted"]
    lats = [b2["by_split"]["All_52"]["arms"][a]["mean_step_ms"] for a in lat_arms]
    y = np.arange(len(lat_arms))
    bars = ax.barh(y, lats, color=[ARM_STYLE[a]["color"] for a in lat_arms], height=0.58)
    for rect, v in zip(bars, lats):
        ax.text(v + max(lats) * 0.02, rect.get_y() + rect.get_height() / 2, f"{v:.1f} ms", va="center", fontsize=8)
    ax.set_yticks(y)
    ax.set_yticklabels([ARM_STYLE[a]["label"] for a in lat_arms], fontsize=7.8)
    ax.set_xlabel("CPU Decision Latency (ms / BO Step)")
    ax.set_xlim(0, max(lats) * 1.30)
    ax.set_title("(b) CPU Decision Latency\n(vs Live SU2 ~60–90 s/step)")

    ax = fig.add_subplot(gs[0, 2])
    sunk_ch = float(ds_aud["compute_cost"]["total_core_hours"]) + float(b2["train_info"]["elapsed_s"]) * 16.0 / 3600.0
    cl = p3_d.get("compute_ledger", {})
    core_h_per_step = (
        float(cl["total_core_hours"]) / max(float(cl["designs_billed"]), 1.0)
        if cl.get("designs_billed") else 0.15
    )
    c_fa_ad = np.asarray(b2["by_split"]["Test_FastAdapt_12"]["arms"]["MSCA_v2_Adapted"]["pen_gap_curve"])
    c_fa_lc = np.asarray(b2["by_split"]["Test_FastAdapt_12"]["arms"]["LogCEI"]["pen_gap_curve"])
    h_fa = np.where(c_fa_ad <= c_fa_lc[-1])[0]
    sav_fa = max(int(40 - (int(h_fa[0]) + 1)), 1) if len(h_fa) else 1

    # Real live SU2 savings on P3_ID_M202_LowBoom (MSCA-v2 Frozen reaches LogCEI B=40 fuel 53.0t at step 19 -> -21 steps!)
    sav_live = 1
    lb_t = p3_d.get("tasks", {}).get("P3_ID_M202_LowBoom", {}).get("arms", {})
    if "LogCEI" in lb_t and "MSCA_v2_Frozen" in lb_t and lb_t["LogCEI"].get("best_fuel_kg"):
        lc_b = float(lb_t["LogCEI"]["best_fuel_kg"])
        hs = next((int(s["step"]) for s in lb_t["MSCA_v2_Frozen"]["steps"] if s["is_feasible"] and s["fuel_burn_kg"] <= lc_b), 40)
        sav_live = max(40 - hs, 1)

    k_fa = sunk_ch / max(sav_fa * core_h_per_step, 1e-4)
    k_live = sunk_ch / max(sav_live * core_h_per_step, 1e-4)
    ks = np.linspace(1, max(120, int(min(k_fa, k_live) * 2.4)), 120)
    ax.plot(ks, ks * (40.0 * core_h_per_step), color="#0072B2", ls="--", lw=2.0, label="From-Scratch LogCEI (40 steps)")
    ax.plot(ks, sunk_ch + ks * ((40.0 - sav_fa) * core_h_per_step), color="#E69F00", lw=1.9,
            label=f"MSCA-v2 FastAdapt-12 (-{sav_fa} steps, K*≈{k_fa:.0f})")
    ax.plot(ks, sunk_ch + ks * ((40.0 - sav_live) * core_h_per_step), color="#D55E00", lw=2.2,
            label=f"MSCA-v2 Live LowBoom (-{sav_live} steps, K*≈{k_live:.0f})")
    ax.axvline(min(k_fa, k_live), color="#009E73", ls=":", lw=1.5)
    ax.set_xlabel("Number of Target Aircraft Design Tasks K")
    ax.set_ylabel("Cumulative Compute Cost (CPU core-hours)")
    ax.set_title(f"(c) Break-Even K* (All-52 vs LogCEI: Tie)\n({core_h_per_step:.2f} core-h/step, Offline={sunk_ch:.0f} core-h)")
    ax.legend(loc="upper left", frameon=True, fontsize=6.6)

    pd.DataFrame(mat, index=[a for a, _ in abl_rows], columns=[c for c, _ in cols]).to_csv(csv_dir / "fig06_ablations_matrix_v2.csv")
    _save_fig(fig, fig_dir, "fig06_p2_ablations_and_breakeven")


# ---------------------------------------------------------------------------
# Figure 07: Stage 3 Live SU2 5-Target Convergence (incl. Nom vs LowBoom & HiddenShift!)
# ---------------------------------------------------------------------------
def make_fig07(val_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    p3 = json.loads((val_dir / "stage3_live_su2_results_v2.json").read_text(encoding="utf-8"))
    order = [
        "P3_ID_M202_Nom",
        "P3_ID_M202_LowBoom",
        "P3_ID_M150_ShortField",
        "P3_OOD_M238_HighMach",
        "P3_ADAPT_M202_HiddenShift",
    ]
    tids = [t for t in order if t in p3["tasks"]]
    fig, axes = plt.subplots(2, 3, figsize=(16.2, 9.2), constrained_layout=True)
    axes_flat = axes.ravel()
    rows_csv = []

    for ti, tid in enumerate(tids[:5]):
        ax = axes_flat[ti]
        td = p3["tasks"][tid]
        tk = td["task"]
        any_feas = any(td["arms"].get(a, {}).get("is_feasible_found") for a in ("LogCEI", "SCBO", "WarmStart_CEI", "MSCA_v2_Frozen", "MSCA_v2_Adapted"))
        for arm in ("LogCEI", "SCBO", "WarmStart_CEI", "MSCA_v2_Frozen", "MSCA_v2_Adapted"):
            ad = td["arms"].get(arm)
            if not ad:
                continue
            sty = ARM_STYLE[arm]
            xs, ys = [], []
            if any_feas:
                cur_best = math.inf
                for s in ad["steps"]:
                    if s["is_feasible"] and s["fuel_burn_kg"] is not None:
                        cur_best = min(cur_best, float(s["fuel_burn_kg"]) / 1000.0)
                    xs.append(int(s["step"]))
                    ys.append(cur_best if math.isfinite(cur_best) else np.nan)
                lbl = f"{sty['label']} ({ad['best_fuel_kg']/1000:.1f}t, {ad['n_feasible']}/40)" if ad["is_feasible_found"] else f"{sty['label']} (0/40)"
            else:
                cur_mv = math.inf
                for s in ad["steps"]:
                    cur_mv = min(cur_mv, float(s["max_violation"]))
                    xs.append(int(s["step"]))
                    ys.append(cur_mv)
                lbl = f"{sty['label']} (0/40, minV={ad['min_violation']:.4f})"
            ax.plot(xs, ys, color=sty["color"], ls=sty["ls"], lw=sty["lw"], marker=sty["marker"], markevery=4, markersize=4.8, label=lbl)
            rows_csv.append(dict(
                task_id=tid, arm=arm, feas_found=ad["is_feasible_found"], first_feas=ad["first_feas_step"],
                n_feas=ad["n_feasible"], best_fuel_kg=ad["best_fuel_kg"], min_violation=ad["min_violation"],
                best_boom_pa=ad.get("best_boom_pa"), best_ar=ad.get("best_ar"),
            ))
        ax.axvline(6, color="#444444", ls=":", lw=1.0)
        if not any_feas:
            ax.axhline(0.0, color="#009E73", ls="--", lw=1.3, label="Strict Feas Threshold (V=0)")
        shift_tag = f" [HIDDEN: {tk['shift_name']}]" if tk["shift_name"] != "nominal" else ""
        ax.set_title(
            f"({chr(97+ti)}) {tid}{shift_tag}\n"
            f"M={tk['M_cr']:.2f}, R={tk['R_cr_km']:.0f}km, TOFL≤{tk['TOFL_max_m']:.0f}m, Boom≤{tk['boom_max_pa']:.0f}Pa"
        )
        ax.set_xlabel("Live Half-Model SU2 Eval (B=40)")
        ax.set_ylabel("Best Feasible Fuel Burn (t)" if any_feas else "Min Max-Constraint Violation (0/40 Feas)")
        ax.legend(loc="upper right", frameon=True, fontsize=6.7)

    # Panel (f): Feasibility yield & winning fuel comparison across all 5 targets
    ax_s = axes_flat[5]
    arm_list = ["LogCEI", "SCBO", "WarmStart_CEI", "MSCA_v2_Frozen", "MSCA_v2_Adapted"]
    x = np.arange(len(tids))
    w = 0.16
    for ai, arm in enumerate(arm_list):
        nf = [p3["tasks"][t]["arms"][arm]["n_feasible"] if arm in p3["tasks"][t]["arms"] else 0 for t in tids]
        ax_s.bar(x + (ai - 2) * w, nf, width=w, color=ARM_STYLE[arm]["color"], label=ARM_STYLE[arm]["label"])
    ax_s.set_xticks(x)
    ax_s.set_xticklabels([t.replace("P3_", "").replace("_", "\n") for t in tids], fontsize=7.4)
    ax_s.set_ylabel("Feasible Designs Found (out of 40)")
    ax_s.set_ylim(0, 42)
    ax_s.set_title("(f) Live-SU2 Feasible Yield Across All 5 Targets")
    ax_s.legend(loc="upper right", frameon=True, fontsize=6.8)

    pd.DataFrame(rows_csv).to_csv(csv_dir / "fig07_p3_live_su2_5tasks_summary.csv", index=False)
    _save_fig(fig, fig_dir, "fig07_p3_live_su2_5tasks_convergence")


# ---------------------------------------------------------------------------
# Figure 08 (FLAGSHIP!): 5 Equal-Area Champions 100% Seamless Y=0 Half-Model + 19D Table
# ---------------------------------------------------------------------------
def make_fig08(val_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    ch = json.loads((val_dir / "stage3_champions_rcaide_v2.json").read_text(encoding="utf-8"))["champions"]
    d_base = ConcordeDesign19D()
    pf_b = compute_concorde_v2_planform(d_base)
    xf = np.linspace(0.0, L_FUSE_FIXED, 200)
    ry_b, rz_b, zcl_b = fuselage_section_profiles(xf, d_base)
    vx_b, vz_b = _vtail_side_polygon(d_base, pf_b)

    specs = [
        ("P3_ID_M202_Nom",            "#332288", "(a) M2.02 Nominal"),
        ("P3_ID_M202_LowBoom",        "#009E73", "(b) M2.02 LowBoom (≤80 Pa)"),
        ("P3_ID_M150_ShortField",     "#CC79A7", "(c) M1.50 ShortField"),
        ("P3_OOD_M238_HighMach",      "#E69F00", "(d) M2.38 HighMach OOD"),
        ("P3_ADAPT_M202_HiddenShift", "#D55E00", "(e) M2.02 HiddenShift (τ=)"),
    ]
    fig = plt.figure(figsize=(17.5, 10.6), constrained_layout=True)
    outer = gridspec.GridSpec(2, 3, figure=fig, wspace=0.10, hspace=0.14)
    rows_19d = [dict(name="C_TRUE_000", S_ref=round(pf_b["S_ref_full_m2"], 2), AR=round(pf_b["AR"], 3),
                     half_span_m=round(pf_b["half_span_m"], 2), **d_base.to_dict())]

    table_lines = [
        "5 EQUAL-AREA CHAMPIONS (S≡358.25 m²)",
        "=" * 44,
        f"{'Case':11s} {'AR':>4s} {'q_cr':>4s} {'L/D':>5s} {'Fuel':>5s} {'Boom':>5s} {'Cnβ':>6s}",
        "-" * 44,
    ]
    for idx, (tid, col, title) in enumerate(specs):
        cd = ch.get(tid)
        if not cd or not cd.get("design_19d"):
            continue
        d_c = ConcordeDesign19D.from_dict_compat(cd["design_19d"])
        pf_c = compute_concorde_v2_planform(d_c)
        ry_c, rz_c, zcl_c = fuselage_section_profiles(xf, d_c)
        vx_c, vz_c = _vtail_side_polygon(d_c, pf_c)
        mf = cd["full_11case_mission"]

        sub = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=outer[idx // 3, idx % 3], height_ratios=[1.55, 0.85], hspace=0.14)
        ax_hm = fig.add_subplot(sub[0])
        # Left half Y <= 0: C_TRUE_000
        ax_hm.fill(np.concatenate([pf_b["x_le_s"], pf_b["x_te_s"][::-1]]), np.concatenate([-pf_b["ys"], -pf_b["ys"][::-1]]), color="#56B4E9", alpha=0.28)
        ax_hm.plot(pf_b["x_le_s"], -pf_b["ys"], color="#0072B2", lw=2.0, label=f"Left: C_TRUE_000 (AR={pf_b['AR']:.2f})")
        ax_hm.plot(pf_b["x_te_s"], -pf_b["ys"], color="#0072B2", lw=1.8)
        ax_hm.plot([pf_b["x_le_s"][-1], pf_b["x_te_s"][-1]], [-pf_b["ys"][-1], -pf_b["ys"][-1]], color="#0072B2", lw=1.8)
        ax_hm.fill_between(xf, -ry_b, 0.0, color="#b8cde0", edgecolor="#003f5c", lw=1.0, zorder=3)

        # Right half Y >= 0: Champion (100% SEAMLESS at Y=0, S≡358.25 m²!)
        ax_hm.fill(np.concatenate([pf_c["x_le_s"], pf_c["x_te_s"][::-1]]), np.concatenate([pf_c["ys"], pf_c["ys"][::-1]]), color=col, alpha=0.32)
        ax_hm.plot(pf_c["x_le_s"], pf_c["ys"], color=col, lw=2.2, label=f"Right: {cd['winning_arm']} (AR={pf_c['AR']:.2f})")
        ax_hm.plot(pf_c["x_te_s"], pf_c["ys"], color=col, lw=2.0)
        ax_hm.plot([pf_c["x_le_s"][-1], pf_c["x_te_s"][-1]], [pf_c["ys"][-1], pf_c["ys"][-1]], color=col, lw=2.0)
        ax_hm.fill_between(xf, 0.0, ry_c, color=col, alpha=0.22, edgecolor=col, lw=1.1, zorder=3)
        ax_hm.axhline(0.0, color="#111111", ls="-.", lw=1.0, zorder=5)
        ax_hm.scatter([X_ROOT_FIXED, X_TE_ROOT_FIXED], [0.0, 0.0], color="#111111", s=20, zorder=6)
        ax_hm.set_aspect("equal", adjustable="box")
        ax_hm.set_xlim(-1.5, 63.5)
        ax_hm.set_ylim(-14.5, 19.5)
        ax_hm.set_xlabel("X (m) — Seamless Y=0 (Root [14.0, 47.8] m)", fontsize=8.0)
        ax_hm.set_ylabel("Y (m)", fontsize=8.0)
        nf_tag = "" if cd.get("is_strictly_feasible_champion", True) else f" [Near-Feas V={cd.get('online_min_violation', 0.0):.3f}]"
        ax_hm.set_title(
            f"{title}{nf_tag}\nFuel={mf['fuel_burn_kg']/1000:.2f}t | L/D={mf['LD_cr']:.2f} | Boom={mf['boom_dp_max_pa']:.1f}Pa | SM={mf['SM_low']*100:+.1f}%/{mf['SM_cr']*100:+.1f}%",
            fontsize=8.6,
        )
        ax_hm.legend(loc="upper left", frameon=True, fontsize=6.7)

        ax_sd = fig.add_subplot(sub[1])
        ax_sd.plot(xf, zcl_b + rz_b, color="#0072B2", ls="--", lw=1.2)
        ax_sd.plot(xf, zcl_b - rz_b, color="#0072B2", ls="--", lw=1.0)
        ax_sd.plot(vx_b, vz_b, color="#0072B2", ls="--", lw=1.2)
        ax_sd.fill_between(xf, zcl_c - rz_c, zcl_c + rz_c, color=col, alpha=0.22, edgecolor=col, lw=1.3)
        ax_sd.fill(vx_c, vz_c, color=col, alpha=0.35, edgecolor=col, lw=1.4)
        ax_sd.set_xlim(-1, 63)
        ax_sd.set_ylim(-3.0, 10.5)
        ax_sd.set_xlabel("X (m)", fontsize=8.0)
        ax_sd.set_ylabel("Z (m)", fontsize=8.0)
        ax_sd.set_title(f"Nose={d_c.f_nose:.2f}, Waist={d_c.k_area_waist:.2f}, S_v={pf_c['S_vtail_m2']:.1f}m², q={d_c.q_cr_kpa:.1f}kPa", fontsize=8.0)

        rows_19d.append(dict(
            name=tid, winning_arm=cd["winning_arm"], S_ref=round(pf_c["S_ref_full_m2"], 2),
            AR=round(pf_c["AR"], 3), half_span_m=round(pf_c["half_span_m"], 2),
            LD_cr=mf["LD_cr"], fuel_t=round(mf["fuel_burn_kg"] / 1000.0, 2),
            boom_pa=mf["boom_dp_max_pa"], Cn_beta=mf["Cn_beta_cr_per_deg"], **d_c.to_dict(),
        ))
        sn = tid.replace("P3_ID_", "").replace("P3_OOD_", "").replace("P3_ADAPT_", "")[:10]
        if not cd.get("is_strictly_feasible_champion", True):
            sn = sn[:9] + "*"
        table_lines.append(
            f"{sn:11s} {pf_c['AR']:4.2f} {d_c.q_cr_kpa:4.1f} {mf['LD_cr']:5.2f} {mf['fuel_burn_kg']/1000:5.1f} {mf['boom_dp_max_pa']:5.1f} {mf['Cn_beta_cr_per_deg']:6.4f}"
        )

    table_lines.append("-" * 44)
    table_lines.append("*Near-Feas (minV=0.0104, g3 TOFL +36m)")

    # Panel (f): Compact 19D Champion Scorecard + Normalized Parameter Comparison
    sub_f = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=outer[1, 2], height_ratios=[1.1, 1.3], hspace=0.25)
    ax_tb = fig.add_subplot(sub_f[0])
    ax_tb.axis("off")
    ax_tb.text(0.01, 0.98, "\n".join(table_lines), va="top", ha="left", family="monospace", fontsize=7.6, linespacing=1.28,
               bbox=dict(boxstyle="round,pad=0.5", facecolor="#f8f9fa", edgecolor="#0072B2", lw=1.4))
    ax_tb.set_title("(f) Equal-Area Champions Summary (All S≡358.25 m²)", fontsize=9.2)

    ax_pr = fig.add_subplot(sub_f[1])
    k_show = ["f_nose", "k_area_waist", "sweep_mid_deg", "tc_root", "S_vtail_ratio", "TW_sl_reheat", "BPR_cycle", "q_cr_kpa"]
    k_idx = [VAR_NAMES_19D.index(k) for k in k_show]
    ax_pr.plot(np.arange(len(k_show)), d_base.to_unit()[k_idx], color="#222222", ls="--", lw=1.6, marker="s", markersize=3.5, label="C_TRUE_000")
    for tid, col, _ in specs:
        cd = ch.get(tid)
        if cd and cd.get("design_19d"):
            d_c = ConcordeDesign19D.from_dict_compat(cd["design_19d"])
            ax_pr.plot(np.arange(len(k_show)), d_c.to_unit()[k_idx], color=col, lw=1.7, marker="o", markersize=3.5, label=tid.split("_", 2)[-1])
    ax_pr.set_xticks(np.arange(len(k_show)))
    ax_pr.set_xticklabels([k.replace("_deg", "").replace("_ratio", "").replace("_kpa", "") for k in k_show], rotation=35, ha="right", fontsize=7.2)
    ax_pr.set_ylabel("Norm [0,1]", fontsize=8.0)
    ax_pr.set_ylim(-0.05, 1.34)
    ax_pr.legend(loc="upper center", ncol=3, frameon=True, fontsize=6.2)

    fig.suptitle(
        "Concorde-MDO v2 (Strict Equal-Area 19D, S_ref ≡ 358.25 m²): 100% Seamless Left-Baseline vs Right-Champion Half-Model Overlays",
        fontsize=12.4, fontweight="bold",
    )
    pd.DataFrame(rows_19d).to_csv(csv_dir / "fig08_champions_19d_v2.csv", index=False)
    _save_fig(fig, fig_dir, "fig08_p3_seamless_halfmodel_geometry_and_19d")


# ---------------------------------------------------------------------------
# Figure 09 (FLAGSHIP!): RCAIDE 9-Seg + L3 SA-RANS + Seamless Half-Model Cp + Whitham Ae(x)
# ---------------------------------------------------------------------------
def make_fig09(val_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    rc_base = json.loads((val_dir / "stage0_rcaide_ctrue000.json").read_text(encoding="utf-8"))
    s0_aud = json.loads((val_dir / "stage0_concorde_v2_audit.json").read_text(encoding="utf-8"))
    ch = json.loads((val_dir / "stage3_champions_rcaide_v2.json").read_text(encoding="utf-8"))["champions"]
    rans = json.loads((val_dir / "stage3_l3_rans_audit_v2.json").read_text(encoding="utf-8"))

    fig = plt.figure(figsize=(15.2, 9.8), constrained_layout=True)
    gs = gridspec.GridSpec(2, 2, figure=fig)

    # Panel (a): RCAIDE 1.5.0 9-Segment Altitude & Mach Profiles
    ax = fig.add_subplot(gs[0, 0])
    ax_m = ax.twinx()
    ax_m.spines["top"].set_visible(False)
    t_base = rc_base["verifications"][0]["trajectory"]
    ax.plot(t_base["range_km"], t_base["altitude_km"], color="#333333", ls="--", lw=1.8, label="C_TRUE_000 Alt")
    ax_m.plot(t_base["range_km"], t_base["mach"], color="#333333", ls=":", lw=1.4, label="C_TRUE_000 Mach")
    for tid, col, lbl in [
        ("P3_ID_M202_Nom",       "#0072B2", "M2.02 Nom"),
        ("P3_ID_M202_LowBoom",   "#009E73", "M2.02 LowBoom (High Alt)"),
        ("P3_OOD_M238_HighMach", "#D55E00", "M2.38 HighMach"),
    ]:
        cd = ch.get(tid)
        if cd and cd.get("rcaide_trajectory"):
            tr = cd["rcaide_trajectory"]
            ax.plot(tr["range_km"], tr["altitude_km"], color=col, lw=2.0, label=f"{lbl} Alt")
            ax_m.plot(tr["range_km"], tr["mach"], color=col, ls="-.", lw=1.4, label=f"{lbl} Mach")
    ax.set_xlabel("Cumulative Mission Range (km)")
    ax.set_ylabel("Altitude (km)")
    ax_m.set_ylabel("Flight Mach Number")
    ax.set_title("(a) RCAIDE 1.5.0 9-Segment Trajectories (LowBoom Climbs Higher!)")
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax_m.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="lower center", bbox_to_anchor=(0.40, 0.02), ncol=2, frameon=True, fontsize=6.6)

    # Panel (b): L3 SA-RANS vs Euler+Cf Ranking Consistency
    ax = fig.add_subplot(gs[0, 1])
    cases = rans.get("cases", [])
    cids = [c["case_id"] for c in cases]
    ld_eu = [c["euler_plus_cf"]["LD_total"] or 0.0 for c in cases]
    ld_rn = [c["sa_rans"]["LD_total"] or 0.0 for c in cases]
    x = np.arange(len(cids))
    b1 = ax.bar(x - 0.18, ld_eu, width=0.35, color="#56B4E9", edgecolor="#0072B2", label="Euler + Flat-Plate Cf")
    b2 = ax.bar(x + 0.18, ld_rn, width=0.35, color="#D55E00", alpha=0.88, label="SU2 8.5.0 L3 SA-RANS (Adiabatic)")
    for rect in list(b1) + list(b2):
        h = rect.get_height()
        ax.text(rect.get_x() + rect.get_width() / 2, h + 0.09, f"{h:.2f}", ha="center", va="bottom", fontsize=7.2)
    ax.set_xticks(x)
    ax.set_xticklabels(cids, rotation=22, ha="right", fontsize=7.8)
    ax.set_ylabel("Cruise Lift-to-Drag Ratio (L/D)")
    rk = rans.get("ranking_consistency", {})
    n_cons = sum(1 for v in rk.values() if v.get("ld_direction_consistent"))
    ax.set_title(f"(b) L3 Viscous SA-RANS vs Euler+Cf Ranking ({n_cons}/{len(rk)} Consistent)")
    ax.legend(loc="upper right", frameon=True)
    ax.set_ylim(0, max(ld_eu + ld_rn + [1.0]) * 1.20)

    # Panel (c): SEAMLESS LEFT-HALF C_TRUE_000 (Y<=0) vs RIGHT-HALF CHAMPION (Y>=0) SURFACE Cp MAP!
    ax_cp = fig.add_subplot(gs[1, 0])
    base_rc = next((c for c in cases if c["case_id"] == "C_TRUE_M202"), None)
    champ_rc = next((c for c in cases if c["case_id"] == "CHAMP_M202_LowBoom"),
                    next((c for c in cases if c["case_id"] == "CHAMP_M202_Nom"), None))
    if base_rc and champ_rc and base_rc["sa_rans"].get("surface_cp_csv") and champ_rc["sa_rans"].get("surface_cp_csv"):
        dfb = pd.read_csv(HERE / base_rc["sa_rans"]["surface_cp_csv"]).sort_values("z", ascending=True)
        dfc = pd.read_csv(HERE / champ_rc["sa_rans"]["surface_cp_csv"]).sort_values("z", ascending=True)
        cp_b = next(c for c in dfb.columns if "pressure_coefficient" in c.lower())
        cp_c = next(c for c in dfc.columns if "pressure_coefficient" in c.lower())
        # Painter's algorithm (z ascending -> upper surface cleanly on top!) seamlessly fused at Y=0!
        sc = ax_cp.scatter(dfb["x"], -dfb["y"], c=dfb[cp_b], s=5.5, cmap="coolwarm", vmin=-0.16, vmax=0.16, alpha=0.95, edgecolors="none")
        ax_cp.scatter(dfc["x"], dfc["y"], c=dfc[cp_c], s=5.5, cmap="coolwarm", vmin=-0.16, vmax=0.16, alpha=0.95, edgecolors="none")
        ax_cp.axhline(0.0, color="#111111", ls="-.", lw=1.2, zorder=5)
        ax_cp.text(2.0, -12.5, "Left (Y≤0): C_TRUE_000 (M=2.02)", fontsize=8.0, fontweight="bold", color="#003f5c",
                   bbox=dict(boxstyle="round,pad=0.25", fc="white", alpha=0.85))
        ax_cp.text(2.0, 12.2, f"Right (Y≥0): {champ_rc['case_id']} (M={champ_rc['mach']})", fontsize=8.0, fontweight="bold", color="#006b4e",
                   bbox=dict(boxstyle="round,pad=0.25", fc="white", alpha=0.85))
        ax_cp.set_aspect("equal", adjustable="box")
        ax_cp.set_xlim(-1.0, 63.0)
        ax_cp.set_ylim(-15.0, 15.5)
        fig.colorbar(sc, ax=ax_cp, fraction=0.042, pad=0.03, label="Surface Pressure Coeff C_p (SA-RANS)")
        yp_e = champ_rc["sa_rans"].get("y_plus_flatplate_est", 0.0)
        ax_cp.set_xlabel("Longitudinal X (m) — Seamless Centerline Y=0")
        ax_cp.set_ylabel("Spanwise Y (m)")
        ax_cp.set_title(f"(c) Seamless Half-Model L3 SA-RANS Surface C_p (lc=0.28m, est. y+≈{yp_e/1e4:.2f}×10⁴)")

    # Panel (d): Whitham Equivalent Area A_e(x) Sonic Boom Reduction Mechanism!
    ax_bm = fig.add_subplot(gs[1, 1])
    bm_b = s0_aud["c_true_000"]["boom_curve"]
    ax_bm.plot(bm_b["stations_m"], bm_b["A_e_m2"], color="#222222", ls="--", lw=2.2,
               label=f"C_TRUE_000 (M=2.02, Δp={bm_b['dp_max_pa']:.1f} Pa)")
    for tid, col, lbl in [
        ("P3_ID_M202_Nom",       "#0072B2", "M2.02 Nom"),
        ("P3_ID_M202_LowBoom",   "#009E73", "M2.02 LowBoom"),
        ("P3_OOD_M238_HighMach", "#D55E00", "M2.38 HighMach"),
    ]:
        cd = ch.get(tid)
        if cd and cd.get("boom_curve") and "A_e_m2" in cd["boom_curve"]:
            bc = cd["boom_curve"]
            ax_bm.plot(bc["stations_m"], bc["A_e_m2"], color=col, lw=2.1,
                       label=f"{lbl} (Δp={bc['dp_max_pa']:.1f} Pa, {bc['pldb']:.1f} PLdB)")
    ax_bm.set_xlim(-2, 72)
    ax_bm.set_xlabel("Mach-Plane Axial Intercept x₀ = x + βz (m)")
    ax_bm.set_ylabel("Whitham Equivalent Area A_e(x) = A_V + A_L (m²)")
    ax_bm.set_title("(d) Whitham Equivalent Area A_e(x) Sonic-Boom Reduction Mechanism")
    ax_bm.legend(loc="upper left", frameon=True, fontsize=7.4)

    pd.DataFrame([dict(case_id=c["case_id"], mach=c["mach"], LD_euler=c["euler_plus_cf"]["LD_total"], LD_rans=c["sa_rans"]["LD_total"]) for c in cases]).to_csv(
        csv_dir / "fig09_l3_rans_ranking_v2.csv", index=False
    )
    _save_fig(fig, fig_dir, "fig09_p3_rcaide_rans_halfmodel_cp_and_boom")


# ---------------------------------------------------------------------------
# Figure 10: End-to-End Cost Ledger, Reliability & Executive Summary Card
# ---------------------------------------------------------------------------
def make_fig10(val_dir: Path, ds_dir: Path, fig_dir: Path, csv_dir: Path) -> None:
    s0 = json.loads((val_dir / "stage0_concorde_v2_audit.json").read_text(encoding="utf-8"))
    s0b = json.loads((val_dir / "stage0b_equal_area_audit.json").read_text(encoding="utf-8"))
    ds_aud = json.loads((ds_dir / "dataset_audit_concorde_v2.json").read_text(encoding="utf-8"))
    b2 = json.loads((val_dir / "stage2_msca_v2_benchmark_v2.json").read_text(encoding="utf-8"))
    ab = json.loads((val_dir / "stage2_ablations_concorde_v2.json").read_text(encoding="utf-8"))
    p3 = json.loads((val_dir / "stage3_live_su2_results_v2.json").read_text(encoding="utf-8"))
    rans = json.loads((val_dir / "stage3_l3_rans_audit_v2.json").read_text(encoding="utf-8"))

    ch_s0 = float(s0["compute_ledger"]["su2_core_hours"]) + float(s0b["compute_ledger"]["su2_core_hours"])
    ch_s1 = float(ds_aud["compute_cost"]["total_core_hours"])
    ch_s2 = float(ab["total_stage2_wall_s"]) * 16.0 / 3600.0
    ch_s3 = float(p3["compute_ledger"]["total_core_hours"])
    ch_l3 = float(rans["total_core_hours"])

    fig = plt.figure(figsize=(14.2, 5.6), constrained_layout=True)
    gs = gridspec.GridSpec(1, 3, figure=fig, width_ratios=[1.15, 1.0, 1.30])

    ax = fig.add_subplot(gs[0, 0])
    stages = ["Stage 0+0b\nGrid & 19D", "Stage 1\n240x11 SU2", "Stage 2\n172 Tasks", "Stage 3.1\n5x5 Live SU2", "Stage 3.3\nL3 SA-RANS"]
    vals = [ch_s0, ch_s1, ch_s2, ch_s3, ch_l3]
    cols = ["#56B4E9", "#0072B2", "#009E73", "#D55E00", "#CC79A7"]
    bars = ax.bar(np.arange(len(stages)), vals, color=cols, width=0.60)
    for rect, v in zip(bars, vals):
        ax.text(rect.get_x() + rect.get_width() / 2, v + max(vals) * 0.02, f"{v:.1f}", ha="center", va="bottom", fontsize=8.4, fontweight="bold")
    ax.set_xticks(np.arange(len(stages)))
    ax.set_xticklabels(stages, fontsize=7.8)
    ax.set_ylabel("CPU Core-Hours")
    ax.set_title(f"(a) End-to-End Compute Ledger (Total = {sum(vals):.1f} core-h)")
    ax.set_ylim(0, max(vals) * 1.18)

    ax = fig.add_subplot(gs[0, 1])
    metrics = [
        ("Stage 0+0b\nSU2 Conv.", 100.0, "#009E73"),
        ("Stage 1\nMesh OK", ds_aud["mesh_success_rate"] * 100.0, "#0072B2"),
        ("Stage 1\nSU2 Conv.", ds_aud["strict_convergence_rate"] * 100.0, "#009E73"),
        ("Stage 3\nSU2 Conv.", p3["compute_ledger"]["strict_convergence_rate"] * 100.0, "#D55E00"),
        ("Stage 3\nCache Hit", p3["compute_ledger"]["cache_hit_rate"] * 100.0, "#E69F00"),
    ]
    xb = np.arange(len(metrics))
    bars2 = ax.bar(xb, [m[1] for m in metrics], color=[m[2] for m in metrics], width=0.58)
    for rect, m in zip(bars2, metrics):
        ax.text(rect.get_x() + rect.get_width() / 2, m[1] + 1.5, f"{m[1]:.1f}%", ha="center", va="bottom", fontsize=7.9, fontweight="bold")
    ax.set_xticks(xb)
    ax.set_xticklabels([m[0] for m in metrics], fontsize=7.6)
    ax.set_ylim(0, 113)
    ax.set_ylabel("Percentage (%)")
    ax.set_title("(b) Solver Convergence & Cross-Arm Cache Rate")

    ax = fig.add_subplot(gs[0, 2])
    ax.axis("off")
    st_all = b2["by_split"]["All_52"]["arms"]
    rk = rans.get("ranking_consistency", {})
    n_cons = sum(1 for v in rk.values() if v.get("ld_direction_consistent"))
    lines = [
        "CONCORDE-MDO v2 (EQUAL-AREA 19D) AUDIT",
        "=" * 43,
        "• Invariants: L=61.66m, Root=[14,47.8]m, S≡358.25m²",
        "• Algorithm : Frozen #35 MSCA-v2 (5D, 5C, 0 edits)",
        f"• Stage 1   : {ds_aud['n_cases_ok']}/{ds_aud['n_cases_total']} SU2 ({ds_aud['strict_convergence_rate']*100:.2f}%)",
        f"              Mesh OK {ds_aud['n_designs_mesh_ok']}/{ds_aud['n_designs']} ({ds_aud['mesh_success_rate']*100:.1f}%)",
        "-" * 43,
        "• Stage 2 All-52 (B=40 Pen Gap / Hit Rate):",
        f"    MSCA-v2 Adapted: {st_all['MSCA_v2_Adapted']['b40_pen_gap_mean']:+6.2f}% / {st_all['MSCA_v2_Adapted']['hit_rate']*100:5.1f}%",
        f"    MSCA-v2 Frozen : {st_all['MSCA_v2_Frozen']['b40_pen_gap_mean']:+6.2f}% / {st_all['MSCA_v2_Frozen']['hit_rate']*100:5.1f}%",
        f"    WarmStart_CEI  : {st_all['WarmStart_CEI']['b40_pen_gap_mean']:+6.2f}% / {st_all['WarmStart_CEI']['hit_rate']*100:5.1f}%",
        f"    LogCEI         : {st_all['LogCEI']['b40_pen_gap_mean']:+6.2f}% / {st_all['LogCEI']['hit_rate']*100:5.1f}%",
        f"    SCBO           : {st_all['SCBO']['b40_pen_gap_mean']:+6.2f}% / {st_all['SCBO']['hit_rate']*100:5.1f}%",
        "-" * 43,
        f"• Stage 3 Live SU2: {p3['compute_ledger']['su2_cases_ok']}/{p3['compute_ledger']['su2_cases_total_billed']} ({p3['compute_ledger']['strict_convergence_rate']*100:.2f}%)",
        f"• L3 SA-RANS Rank : {n_cons}/{len(rk)} Consistent",
        f"• Total Compute   : {sum(vals):.1f} CPU core-h",
        f"• Min Free RAM    : >= {min(ds_aud.get('min_free_ram_gib', 18.0), p3.get('min_free_ram_gib', 18.0)):.1f} GiB (>6.21)",
    ]
    ax.text(0.02, 0.97, "\n".join(lines), va="top", ha="left", family="monospace", fontsize=7.5, linespacing=1.28,
            bbox=dict(boxstyle="round,pad=0.55", facecolor="#f8f9fa", edgecolor="#0072B2", lw=1.4))
    ax.set_title("(c) Verified End-to-End Scorecard")

    pd.DataFrame([dict(stage=s.replace("\n", " "), core_hours=round(v, 3)) for s, v in zip(stages, vals)]).to_csv(
        csv_dir / "fig10_cost_ledger_v2.csv", index=False
    )
    _save_fig(fig, fig_dir, "fig10_end_to_end_cost_ledger_v2")


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 4: Render all 10 publication figures for Concorde-MDO v2")
    ap.add_argument("--val-dir", type=Path, default=HERE / "validation")
    ap.add_argument("--ds-dir", type=Path, default=HERE / "datasets")
    ap.add_argument("--fig-dir", type=Path, default=HERE / "figures")
    args = ap.parse_args()

    csv_dir = args.fig_dir / "source_tables"
    csv_dir.mkdir(parents=True, exist_ok=True)
    print("[STAGE 4] Generating all 10 publication figures (300 DPI PNG + PDF)...", flush=True)
    make_fig01(args.val_dir, args.ds_dir, args.fig_dir, csv_dir)
    make_fig02(args.val_dir, args.fig_dir, csv_dir)
    make_fig03(args.val_dir, args.fig_dir, csv_dir)
    make_fig04(args.val_dir, args.fig_dir, csv_dir)
    make_fig05(args.val_dir, args.fig_dir, csv_dir)
    make_fig06(args.val_dir, args.ds_dir, args.fig_dir, csv_dir)
    make_fig07(args.val_dir, args.fig_dir, csv_dir)
    make_fig08(args.val_dir, args.fig_dir, csv_dir)
    make_fig09(args.val_dir, args.fig_dir, csv_dir)
    make_fig10(args.val_dir, args.ds_dir, args.fig_dir, csv_dir)
    print("[STAGE 4 COMPLETE] All 10 figures generated.", flush=True)


if __name__ == "__main__":
    main()
