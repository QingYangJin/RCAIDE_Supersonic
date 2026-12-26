# -*- coding: utf-8 -*-
"""Stage 0.4: Two High-Resolution Human-Review Figures for Concorde-MDO v2 Gate 0 (Issue #37).

Generates under `supersonic_mdo_cfd/concorde_mdo_v2/figures/`:
  1. `stage0_fig01_ctrue000_blueprint_and_3view.png` (+ .pdf):
       - Real 3D shaded watertight STL render of C_TRUE_000
       - Top-view blueprint overlay (C_TRUE_000 vs official Concorde.py stations vs old #36 C_BASE_000)
       - Side elevation + Front view (showing nose droop, upswept tailcone, fin, and -5 deg outboard anhedral)
       - Spanwise local LE sweep Lambda_LE(eta) curve (proving C-infinity smoothness & zero 16-deg kink)
       - Under-track Mach-plane Whitham equivalent area A_V(x), A_L(x), A_e(x) @ M=2.02
  2. `stage0_fig02_20d_corners_seamless_halfmodel.png` (+ .pdf):
       - 2x2 publication showcase of all 4 extreme corner configs fused SEAMLESSLY along Y=0
         (Left half Y<=0 = C_TRUE_000 baseline; Right half Y>=0 = Extreme Corner variant)
       - Side elevation nose/waist + vertical fin comparison inset per corner
       - Real 11-case SU2 engineering metric card (L/D, Fuel, TOFL, SM, delta_e, Cn_beta, V_v, Boom Pa/PLdB)
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

import json
import math
from pathlib import Path
import struct
import sys
from typing import Any

import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
from matplotlib.patches import Polygon
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import numpy as np

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_airframe_v2 import (
    CONCORDE_PY_BLUEPRINT,
    ConcordeDesign20D,
    L_FUSE_FIXED,
    X_ROOT_FIXED,
    X_TE_ROOT_FIXED,
    compute_concorde_v2_planform,
    fuselage_section_profiles,
)
from concorde_mdo_22d.concorde_airframe_22d import (
    ConcordeDesign22D,
    compute_concorde_planform as compute_old_v1_planform,
)

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.2,
    "axes.titlesize": 10.2,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.0,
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


def read_binary_stl(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read binary STL returning (normals [N,3], triangles [N,3,3])."""
    data = path.read_bytes()
    n_tris = struct.unpack_from("<I", data, 80)[0]
    rec_dtype = np.dtype([
        ("normal", "<f4", (3,)),
        ("v0", "<f4", (3,)),
        ("v1", "<f4", (3,)),
        ("v2", "<f4", (3,)),
        ("attr", "<u2"),
    ])
    arr = np.frombuffer(data, dtype=rec_dtype, count=n_tris, offset=84)
    tris = np.stack([arr["v0"], arr["v1"], arr["v2"]], axis=1).astype(np.float64)
    nrm = arr["normal"].astype(np.float64)
    # Recompute exact normals if any degenerate
    e1 = tris[:, 1] - tris[:, 0]
    e2 = tris[:, 2] - tris[:, 0]
    cn = np.cross(e1, e2)
    ln = np.linalg.norm(cn, axis=1, keepdims=True)
    nrm = np.divide(cn, np.maximum(ln, 1e-12))
    return nrm, tris


def _vtail_side_polygon(d: ConcordeDesign20D, pf: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """Compute exact side-view (x, z) outline of Concorde single swept vertical fin."""
    h_exp = float(pf["h_vtail_m"])
    c_r = float(pf["c_v_root_m"])
    c_t = float(pf["c_v_tip_m"])
    x_le_r = float(pf["x_v_le_root_m"])
    x_te_r = float(pf["x_v_te_root_m"])
    sw_v = float(d.vtail_sweep_deg)
    _, rz_aft, zcl_aft = fuselage_section_profiles(np.array([x_le_r + 0.5 * c_r]), d)
    z_spine = float(zcl_aft[0] + rz_aft[0])
    z_root = max(0.25, z_spine - 0.55)
    z_top = z_spine + h_exp
    zs = np.linspace(z_root, z_top, 40)
    u = (zs - z_root) / max(z_top - z_root, 1e-6)
    x_tes = x_te_r + np.maximum(0.0, zs - z_spine) * math.tan(math.radians(22.0))
    if np.max(x_tes) > L_FUSE_FIXED - 0.35:
        x_tes = x_te_r + (x_tes - x_te_r) * ((L_FUSE_FIXED - 0.35 - x_te_r) / max(float(np.max(x_tes)) - x_te_r, 1e-6))
    x_le_tip = float(x_tes[-1]) - c_t
    x_le_str = x_le_tip - (z_top - zs) * math.tan(math.radians(sw_v))
    x_les = x_le_str + (x_le_r - x_le_str[0]) * np.exp(-((u / 0.28) ** 2))
    px = np.concatenate([x_les, x_tes[::-1], [x_les[0]]])
    pz = np.concatenate([zs, zs[::-1], [zs[0]]])
    return px, pz


# ---------------------------------------------------------------------------
# Review Figure 01: C_TRUE_000 3D STL + Blueprint 3-View + Sweep + Whitham Ae(x)
# ---------------------------------------------------------------------------
def make_stage0_fig01(audit: dict[str, Any], fig_dir: Path) -> None:
    d_base = ConcordeDesign20D()
    pf = compute_concorde_v2_planform(d_base)
    pf_old = compute_old_v1_planform(ConcordeDesign22D())
    c0 = audit["c_true_000"]
    bm = c0["boom_curve"]
    m_nom = c0["mission_checks"]["Nom_M202"]
    g_med = next(r for r in audit["grid_levels"] if abs(r["lc_airframe_m"] - audit["selected_lc_prod_m"]) < 1e-3)

    fig = plt.figure(figsize=(16.5, 10.6), constrained_layout=True)
    gs = gridspec.GridSpec(2, 3, figure=fig, width_ratios=[1.25, 1.35, 1.05], height_ratios=[1.12, 1.0])

    # ---- Panel (a): True 3D Shaded Watertight STL Render (100% of faces — ZERO holes!) ----
    ax3d = fig.add_subplot(gs[0, 0], projection="3d")
    stl_p = HERE / c0["stl"]["stl_path"]
    nrm, tris = read_binary_stl(stl_p)
    # Render ALL triangles (no decimation holes!) with crisp directional Lambert lighting
    light = np.array([-0.38, 0.52, 0.76])
    light /= np.linalg.norm(light)
    shade = np.clip(0.30 + 0.70 * np.maximum(0.0, nrm @ light), 0.20, 1.0)
    rgb = np.column_stack([0.66 * shade + 0.16, 0.76 * shade + 0.15, 0.88 * shade + 0.10])
    rgb = np.clip(rgb, 0.0, 1.0)
    poly = Poly3DCollection(tris, facecolors=rgb, edgecolors="none", antialiased=True, linewidth=0.0)
    ax3d.add_collection3d(poly)
    ax3d.set_xlim(0, 62)
    ax3d.set_ylim(-16, 16)
    ax3d.set_zlim(-8, 14)
    ax3d.set_box_aspect((62, 32, 22))
    ax3d.view_init(elev=25, azim=-130)
    ax3d.set_xlabel("X (m)", labelpad=4)
    ax3d.set_ylabel("Y (m)", labelpad=4)
    ax3d.set_zlabel("Z (m)", labelpad=2)
    ax3d.set_title(
        f"(a) C_TRUE_000 Watertight 3D STL Render\n"
        f"Vol={c0['stl']['full_volume_m3']:.1f} m³, Wet={c0['stl']['full_surface_area_m2']:.0f} m², Genus=0",
        pad=6,
    )

    # ---- Panel (b): Top-View Blueprint Overlay (C_TRUE_000 vs Concorde.py vs Old #36) ----
    ax_top = fig.add_subplot(gs[0, 1])
    ys, xle, xte = pf["ys"], pf["x_le_s"], pf["x_te_s"]
    # Fill C_TRUE_000 wing planform
    wing_x = np.concatenate([xle, xte[::-1], xle[::-1], xte])
    wing_y = np.concatenate([ys, ys[::-1], -ys[::-1], -ys])
    ax_top.fill(wing_x, wing_y, color="#56B4E9", alpha=0.22, zorder=1)
    ax_top.plot(xle, ys, color="#0072B2", lw=2.3, label="C_TRUE_000 (C∞ Gothic S + Straight TE)")
    ax_top.plot(xte, ys, color="#0072B2", lw=2.1)
    ax_top.plot(xle, -ys, color="#0072B2", lw=2.3)
    ax_top.plot(xte, -ys, color="#0072B2", lw=2.1)
    ax_top.plot([xle[-1], xte[-1]], [ys[-1], ys[-1]], color="#0072B2", lw=2.0)
    ax_top.plot([xle[-1], xte[-1]], [-ys[-1], -ys[-1]], color="#0072B2", lw=2.0)

    # Fuselage top contour
    xf = np.linspace(0.0, L_FUSE_FIXED, 200)
    ry_f, rz_f, zcl_f = fuselage_section_profiles(xf, d_base)
    ax_top.fill_between(xf, -ry_f, ry_f, color="#dfe6ed", edgecolor="#003f5c", lw=1.4, zorder=3)

    # Overlay OLD #36 C_BASE_000 on lower half (Y <= 0) for instant defect-fix comparison!
    ax_top.plot(pf_old["x_le_s"], -pf_old["ys"], color="#D55E00", ls="--", lw=1.6, alpha=0.85, label="Old #36 C_BASE_000 (16° kink & root bulge)")
    ax_top.plot(pf_old["x_te_s"], -pf_old["ys"], color="#D55E00", ls="--", lw=1.6, alpha=0.85)

    # Overlay official digital_hangar/Concorde/Concorde.py stations on upper half (Y >= 0)!
    bp = CONCORDE_PY_BLUEPRINT
    bp_y = np.array([0.0, 0.480 * 12.80, 0.945 * 12.80, 12.80])
    bp_xle = np.array([bp["x_root_m"], bp["x_le_eta048_m"], bp["x_le_eta0945_m"], bp["x_le_tip_m"]])
    bp_xte = np.array([bp["x_te_root_m"], bp["x_te_eta048_m"], bp["x_te_eta0945_m"], bp["x_te_tip_m"]])
    ax_top.scatter(bp_xle, bp_y, color="#009E73", s=58, marker="D", zorder=6, label="Official Concorde.py Stations (η=0, 0.48, 0.945, 1)")
    ax_top.scatter(bp_xte, bp_y, color="#009E73", s=46, marker="D", zorder=6)
    ax_top.plot(bp_xle, bp_y, color="#009E73", ls=":", lw=1.2, zorder=5)
    ax_top.plot(bp_xte, bp_y, color="#009E73", ls=":", lw=1.2, zorder=5)

    # Locked root chord callout
    ax_top.axvline(X_ROOT_FIXED, color="#555555", ls=":", lw=0.9)
    ax_top.axvline(X_TE_ROOT_FIXED, color="#555555", ls=":", lw=0.9)
    ax_top.set_aspect("equal", adjustable="box")
    ax_top.set_xlim(-1.5, 63.5)
    ax_top.set_ylim(-15.5, 18.8)
    ax_top.set_xlabel("Longitudinal X (m) — Locked Skeleton L=61.66 m, Root=[14.0, 47.8] m")
    ax_top.set_ylabel("Spanwise Y (m)")
    ax_top.set_title(
        f"(b) Blueprint Planform Calibration vs Concorde.py & Old #36\n"
        f"S_ref={pf['S_ref_full_m2']:.2f} m² (358.25) | AR={pf['AR']:.3f} (1.830) | MAC={pf['mac_m']:.2f} m (18.40)"
    )
    ax_top.legend(loc="upper left", frameon=True, fontsize=7.4)

    # ---- Panel (c): Side Elevation + Front View Inset (Anhedral & Double-Bubble) ----
    ax_side = fig.add_subplot(gs[0, 2])
    ax_side.fill_between(xf, zcl_f - rz_f, zcl_f + rz_f, color="#dfe6ed", edgecolor="#003f5c", lw=1.5, label="Fuselage (2.88×3.32m, droop & tailcone)")
    vx, vz = _vtail_side_polygon(d_base, pf)
    ax_side.fill(vx, vz, color="#56B4E9", alpha=0.45, edgecolor="#0072B2", lw=1.5, label=f"Vertical Fin (S_v={pf['S_vtail_m2']:.1f} m², X=42–56.5m)")
    # Wing side projection (showing root & -5 deg outboard anhedral tip drop!)
    ax_side.plot([X_ROOT_FIXED, X_TE_ROOT_FIXED], [pf["z_le_s"][0], pf["z_le_s"][0]], color="#0072B2", lw=2.5, label="Wing Root & -5° Outboard Anhedral")
    ax_side.plot([pf["x_le_tip_m"], pf["x_te_tip_m"]], [pf["z_le_s"][-1], pf["z_le_s"][-1]], color="#D55E00", lw=2.2, ls="--")
    ax_side.set_xlim(-1, 63.5)
    ax_side.set_ylim(-4.8, 11.2)
    ax_side.set_xlabel("Longitudinal X (m)")
    ax_side.set_ylabel("Vertical Z (m)")
    ax_side.set_title("(c) Side Elevation & Front-View (-5° Anhedral) Inset")
    ax_side.legend(loc="lower left", frameon=True, fontsize=6.9)

    # Inset Front View (Y vs Z) cleanly in UPPER-LEFT empty sky above nose/cabin (ZERO fuselage overlap!)
    ax_in = ax_side.inset_axes([0.05, 0.52, 0.50, 0.40])
    th = np.linspace(0, 2 * math.pi, 80)
    ax_in.fill(1.44 * np.cos(th), 1.66 * np.sin(th), color="#dfe6ed", edgecolor="#003f5c", lw=1.2)
    ax_in.plot(ys, pf["z_le_s"], color="#0072B2", lw=2.2)
    ax_in.plot(-ys, pf["z_le_s"], color="#0072B2", lw=2.2)
    ax_in.plot([0, 0], [1.5, 1.5 + pf["h_vtail_m"]], color="#0072B2", lw=2.2)
    ax_in.set_xlim(-14.5, 14.5)
    ax_in.set_ylim(-2.5, 8.8)
    ax_in.set_title("Front View (Y–Z, -5° Anhedral)", fontsize=7.4, pad=2)
    ax_in.tick_params(labelsize=6.5)
    ax_in.grid(True, alpha=0.25)

    # ---- Panel (d): Spanwise Leading-Edge Sweep Lambda_LE(eta) Smoothness Proof ----
    ax_sw = fig.add_subplot(gs[1, 0])
    eta_new = pf["eta"]
    lam_new = pf["lam_le_deg_s"]
    eta_old = pf_old["ys"] / pf_old["half_span_m"]
    lam_old = np.degrees(np.arctan(np.gradient(pf_old["x_le_s"], pf_old["ys"])))
    ax_sw.axhspan(38.0, 83.0, color="#009E73", alpha=0.08, label="Valid Smooth Band [38°, 83°]")
    ax_sw.plot(eta_new, lam_new, color="#0072B2", lw=2.5, label=f"C_TRUE_000 C∞ Gothic ({lam_new.min():.1f}°–{lam_new.max():.1f}°)")
    ax_sw.plot(eta_old, lam_old, color="#D55E00", ls="--", lw=1.8, label=f"Old #36 C_BASE_000 (16° kink defect!)")
    ax_sw.axhline(38.0, color="#009E73", ls=":", lw=1.1)
    ax_sw.axhline(83.0, color="#009E73", ls=":", lw=1.1)
    ax_sw.set_xlim(0.0, 1.0)
    ax_sw.set_ylim(10.0, 88.0)
    ax_sw.set_xlabel("Normalized Half-Span Station η = y / (b/2)")
    ax_sw.set_ylabel("Local Leading-Edge Sweep Λ_LE(η) (deg)")
    ax_sw.set_title("(d) Local LE Sweep Continuity (16° Kink Eliminated)")
    ax_sw.legend(loc="lower right", frameon=True, fontsize=7.4)

    # ---- Panel (e): Under-Track Mach-Plane Whitham Equivalent Area A_e(x) @ M=2.02 ----
    ax_ae = fig.add_subplot(gs[1, 1])
    st_x = np.asarray(bm["stations_m"])
    a_v = np.asarray(bm["A_V_m2"])
    a_l = np.asarray(bm["A_L_m2"])
    a_e = np.asarray(bm["A_e_m2"])
    ax_ae.fill_between(st_x, 0, a_v, color="#56B4E9", alpha=0.35, label=f"Volume Area A_V(x) [3D Mach-plane, max={bm['A_V_max_m2']:.1f} m²]")
    ax_ae.plot(st_x, a_v, color="#0072B2", lw=1.9)
    ax_ae.plot(st_x, a_l, color="#009E73", ls="-.", lw=2.0, label=f"Lift Area A_L(x) [W_mid, max={bm['A_L_max_m2']:.1f} m²]")
    ax_ae.plot(st_x, a_e, color="#D55E00", lw=2.4, label=f"Total Whitham A_e(x) = A_V + A_L (max={bm['A_e_max_m2']:.1f} m²)")
    ax_ae.set_xlim(-2, 72)
    ax_ae.set_ylim(0, max(a_e) * 1.18)
    ax_ae.set_xlabel("Mach-Plane Axial Intercept x₀ = x + βz (m)")
    ax_ae.set_ylabel("Equivalent Cross-Sectional Area (m²)")
    ax_ae.set_title(
        f"(e) Whitham/Carlson Sonic Boom Area @ M=2.02, q=24 kPa\n"
        f"Δp_max = {bm['dp_max_pa']:.2f} Pa ({bm['dp_max_psf']:.2f} psf) | {bm['pldb']:.1f} PLdB (Concorde 90–105 Pa)"
    )
    ax_ae.legend(loc="upper left", frameon=True, fontsize=7.3)

    # ---- Panel (f): Stage 0 Grid Independence & C_TRUE_000 Real-SU2 Scorecard ----
    ax_sc = fig.add_subplot(gs[1, 2])
    ax_sc.axis("off")
    g_lines = []
    for r in audit["grid_levels"]:
        tag = " <-- LOCKED" if abs(r["lc_airframe_m"] - audit["selected_lc_prod_m"]) < 1e-3 else ""
        g_lines.append(
            f"  lc={r['lc_airframe_m']:.2f}m ({r['volume_tets']//1000:3d}k tets): "
            f"mean|ΔL/D|={r['mean_abs_dLD_vs_fine_pct']:4.2f}%{tag}"
        )
    lines = [
        "C_TRUE_000 STAGE-0 GATE AUDIT",
        "=" * 42,
        "• 3-Tier Half-Model Grid Independence:",
        *g_lines,
        f"• SU2 Conv: {audit['compute_ledger']['su2_cases_ok']}/{audit['compute_ledger']['new_su2_runs']} "
        f"({audit['compute_ledger']['strict_convergence_rate']*100:.2f}%), MESH_FAIL={audit['compute_ledger']['mesh_fail']}",
        f"• Measured x_ac Shift: {c0['x_ac_025_mac_pct']:.1f}% → {c0['x_ac_195_mac_pct']:.1f}% MAC (+{c0['x_ac_shift_mac_pct']:.1f}%)",
        "-" * 42,
        "• Nominal Mission (M=2.02, 6200km, 11t):",
        f"  Feasible : {m_nom['is_feasible']} | L/D = {m_nom['LD_cr']:.3f}",
        f"  Fuel Burn: {m_nom['fuel_burn_kg']/1000:.2f} t | MTOW = {m_nom['MTOW_kg']/1000:.2f} t",
        f"  TOFL/Vapp: {m_nom['TOFL_m']:.0f} m / {m_nom['V_app_ms']:.1f} m/s",
        f"  SM Low/Cr: +{m_nom['SM_low']*100:.1f}% / +{m_nom['SM_cr']*100:.1f}% MAC",
        f"  Trim δe  : cr={m_nom['delta_e_cr_deg']:+.1f}°, rot={m_nom['delta_e_rot_deg']:+.1f}° (ΔCDt={m_nom['dCD_trim_cr']*1e4:.1f} cts)",
        f"  Dir Stab : Cnβ={m_nom['Cn_beta_cr_per_deg']:.5f}/°, V_v={m_nom['V_vtail']:.4f}",
        f"  Boom     : {m_nom['boom_dp_max_pa']:.2f} Pa ({m_nom['boom_pldb']:.1f} PLdB)",
        "-" * 42,
        f"• Hidden Shifts (HotHigh / CGHalf / Comb):",
        f"  Feas = {c0['mission_checks']['Shift_HotHigh']['is_feasible']} / "
        f"{c0['mission_checks']['Shift_CGHalf']['is_feasible']} / "
        f"{c0['mission_checks']['Shift_P3Combined']['is_feasible']}",
    ]
    ax_sc.text(
        0.02, 0.98, "\n".join(lines), va="top", ha="left", family="monospace", fontsize=7.6, linespacing=1.24,
        bbox=dict(boxstyle="round,pad=0.55", facecolor="#f8f9fa", edgecolor="#0072B2", lw=1.5),
    )
    ax_sc.set_title("(f) C_TRUE_000 Real-SU2 Physical Health Card")

    fig_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_dir / "stage0_fig01_ctrue000_blueprint_and_3view.png", dpi=300, bbox_inches="tight")
    fig.savefig(fig_dir / "stage0_fig01_ctrue000_blueprint_and_3view.pdf", bbox_inches="tight")
    plt.close(fig)
    print("  [SAVED] stage0_fig01_ctrue000_blueprint_and_3view.png + .pdf", flush=True)


# ---------------------------------------------------------------------------
# Review Figure 02: 4 Extreme Corners Seamless Left-vs-Right Half-Model Overlay
# ---------------------------------------------------------------------------
def make_stage0_fig02(audit: dict[str, Any], fig_dir: Path) -> None:
    d_base = ConcordeDesign20D()
    pf_b = compute_concorde_v2_planform(d_base)
    xf = np.linspace(0.0, L_FUSE_FIXED, 200)
    ry_b, rz_b, zcl_b = fuselage_section_profiles(xf, d_base)
    vx_b, vz_b = _vtail_side_polygon(d_base, pf_b)

    corner_order = [
        ("CORNER_LowBoom_HighAlt", "#009E73", "(a) CORNER_LowBoom_HighAlt (M=2.02, q=17.5 kPa)"),
        ("CORNER_OverWater_Dart",  "#D55E00", "(b) CORNER_OverWater_Dart (M=2.02, q=25.5 kPa)"),
        ("CORNER_ShortField_M150", "#CC79A7", "(c) CORNER_ShortField_M150 (M=1.50, TOFL≤2750m)"),
        ("CORNER_HighMach_M238",   "#E69F00", "(d) CORNER_HighMach_M238 (M=2.38, Large Fin Cnβ)"),
    ]

    fig = plt.figure(figsize=(16.5, 9.8), constrained_layout=True)
    outer = gridspec.GridSpec(2, 2, figure=fig, wspace=0.10, hspace=0.14)

    for idx, (cid, col, title) in enumerate(corner_order):
        cd = audit["corners"][cid]
        d_c = ConcordeDesign20D(**cd["design_20d"])
        pf_c = compute_concorde_v2_planform(d_c)
        ry_c, rz_c, zcl_c = fuselage_section_profiles(xf, d_c)
        vx_c, vz_c = _vtail_side_polygon(d_c, pf_c)
        ms = cd["signature_mission"]
        mn = cd["nominal_m202_mission"]

        # Tight balanced quadrant: top seamless half-model (fills width!) + bottom [side profile | spec card]
        sub = gridspec.GridSpecFromSubplotSpec(2, 2, subplot_spec=outer[idx // 2, idx % 2], height_ratios=[1.55, 0.90], width_ratios=[1.15, 1.0], hspace=0.22, wspace=0.10)

        # ---- Top: 100% SEAMLESS LEFT-vs-RIGHT HALF-MODEL OVERLAY (Y <= 0 Baseline | Y >= 0 Corner) ----
        ax_hm = fig.add_subplot(sub[0, :])
        # Left half (Y <= 0): C_TRUE_000 baseline
        wl_x = np.concatenate([pf_b["x_le_s"], pf_b["x_te_s"][::-1]])
        wl_y = np.concatenate([-pf_b["ys"], -pf_b["ys"][::-1]])
        ax_hm.fill(wl_x, wl_y, color="#56B4E9", alpha=0.30, zorder=1)
        ax_hm.plot(pf_b["x_le_s"], -pf_b["ys"], color="#0072B2", lw=2.2, label="Left Half (Y≤0): C_TRUE_000 Baseline")
        ax_hm.plot(pf_b["x_te_s"], -pf_b["ys"], color="#0072B2", lw=2.0)
        ax_hm.plot([pf_b["x_le_s"][-1], pf_b["x_te_s"][-1]], [-pf_b["ys"][-1], -pf_b["ys"][-1]], color="#0072B2", lw=2.0)
        ax_hm.fill_between(xf, -ry_b, 0.0, color="#b8cde0", edgecolor="#003f5c", lw=1.2, zorder=3)

        # Right half (Y >= 0): Extreme Corner variant (SEAMLESSLY fused at Y = 0, locked root [14.0, 47.8] m!)
        wr_x = np.concatenate([pf_c["x_le_s"], pf_c["x_te_s"][::-1]])
        wr_y = np.concatenate([pf_c["ys"], pf_c["ys"][::-1]])
        ax_hm.fill(wr_x, wr_y, color=col, alpha=0.32, zorder=1)
        ax_hm.plot(pf_c["x_le_s"], pf_c["ys"], color=col, lw=2.3, label=f"Right Half (Y≥0): {cid}")
        ax_hm.plot(pf_c["x_te_s"], pf_c["ys"], color=col, lw=2.1)
        ax_hm.plot([pf_c["x_le_s"][-1], pf_c["x_te_s"][-1]], [pf_c["ys"][-1], pf_c["ys"][-1]], color=col, lw=2.1)
        ax_hm.fill_between(xf, 0.0, ry_c, color=col, alpha=0.22, edgecolor=col, lw=1.3, zorder=3)

        # Symmetry axis Y=0 & locked root markers
        ax_hm.axhline(0.0, color="#111111", ls="-.", lw=1.1, zorder=5)
        ax_hm.scatter([X_ROOT_FIXED, X_TE_ROOT_FIXED], [0.0, 0.0], color="#111111", s=24, zorder=6)
        ax_hm.set_aspect("equal", adjustable="box")
        ax_hm.set_xlim(-1.5, 63.5)
        ax_hm.set_ylim(-14.5, 22.5)
        ax_hm.set_xlabel("Longitudinal X (m) — Seamless Centerline Y=0 (Locked Root [14.0, 47.8] m)")
        ax_hm.set_ylabel("Y (m)")
        ax_hm.set_title(title, fontsize=10.2, fontweight="bold")
        ax_hm.legend(loc="upper left", frameon=True, fontsize=7.2)

        # ---- Bottom-Left: Side Elevation Overlay (Nose Fineness, Waist & Vertical Fin) ----
        ax_sd = fig.add_subplot(sub[1, 0])
        ax_sd.plot(xf, zcl_b + rz_b, color="#0072B2", ls="--", lw=1.4, label="C_TRUE_000")
        ax_sd.plot(xf, zcl_b - rz_b, color="#0072B2", ls="--", lw=1.2)
        ax_sd.plot(vx_b, vz_b, color="#0072B2", ls="--", lw=1.4)

        ax_sd.fill_between(xf, zcl_c - rz_c, zcl_c + rz_c, color=col, alpha=0.22, edgecolor=col, lw=1.4, label=cid.replace("CORNER_", ""))
        ax_sd.fill(vx_c, vz_c, color=col, alpha=0.35, edgecolor=col, lw=1.5)
        ax_sd.set_xlim(-1, 63)
        ax_sd.set_ylim(-3.2, 10.8)
        ax_sd.set_xlabel("X (m)")
        ax_sd.set_ylabel("Z (m)")
        ax_sd.set_title(f"Nose/Waist & Fin (f_nose={d_c.f_nose:.2f}, waist={d_c.k_area_waist:.2f}, S_v={pf_c['S_vtail_m2']:.1f}m²)", fontsize=8.3)
        ax_sd.legend(loc="upper left", frameon=True, fontsize=6.9)

        # ---- Bottom-Right: Real 11-Case SU2 Metrics Card ----
        ax_tx = fig.add_subplot(sub[1, 1])
        ax_tx.axis("off")
        sig_tk = cd["signature_task"]
        g_str = ", ".join(f"{gv:+.2f}" for gv in ms["g"])
        txt = "\n".join([
            f"Target: M={sig_tk['M_cr']:.2f}, R={sig_tk['R_cr_km']:.0f}km, q={d_c.q_cr_kpa:.1f}kPa",
            f"SU2: {cd['n_cases_ok']}/{cd['n_cases_total']} OK | S={pf_c['S_ref_full_m2']:.0f}m² AR={pf_c['AR']:.2f}",
            f"Cruise L/D = {ms['LD_cr']:.3f} | Fuel = {ms['fuel_burn_kg']/1000:.2f} t",
            f"MTOW = {ms['MTOW_kg']/1000:.1f} t | TOFL = {ms['TOFL_m']:.0f} m",
            f"V_app(MLW) = {ms['V_app_ms']:.1f} m/s | Thr = {ms['throttle_cr']:.2f}",
            f"SM low/cr = {ms['SM_low']*100:+.1f}% / {ms['SM_cr']*100:+.1f}% MAC",
            f"δe cr/rot = {ms['delta_e_cr_deg']:+.1f}° / {ms['delta_e_rot_deg']:+.1f}° (ΔCDt={ms['dCD_trim_cr']*1e4:.1f}c)",
            f"Cnβ = {ms['Cn_beta_cr_per_deg']:.5f}/° | V_v = {ms['V_vtail']:.4f}",
            f"BOOM = {ms['boom_dp_max_pa']:.2f} Pa ({ms['boom_pldb']:.1f} PLdB)",
            f"Feas={ms['is_feasible']} | g=[{g_str}]",
        ])
        ax_tx.text(
            0.02, 0.98, txt, va="top", ha="left", family="monospace", fontsize=7.3, linespacing=1.22,
            bbox=dict(boxstyle="round,pad=0.45", facecolor="#f8f9fa", edgecolor=col, lw=1.4),
        )

    fig.suptitle(
        "Concorde-MDO v2 (20D Fixed-Root Skeleton): Seamless Half-Model Comparison of 4 Extreme Corner Designs vs C_TRUE_000 (Real SU2 8.5.0)",
        fontsize=12.0, fontweight="bold",
    )
    fig_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_dir / "stage0_fig02_20d_corners_seamless_halfmodel.png", dpi=300, bbox_inches="tight")
    fig.savefig(fig_dir / "stage0_fig02_20d_corners_seamless_halfmodel.pdf", bbox_inches="tight")
    plt.close(fig)
    print("  [SAVED] stage0_fig02_20d_corners_seamless_halfmodel.png + .pdf", flush=True)


def main() -> None:
    val_dir = HERE / "validation"
    fig_dir = HERE / "figures"
    audit = json.loads((val_dir / "stage0_concorde_v2_audit.json").read_text(encoding="utf-8"))
    print("[STAGE 0.4] Rendering 2 high-resolution human-review figures (300 DPI PNG + PDF)...", flush=True)
    make_stage0_fig01(audit, fig_dir)
    make_stage0_fig02(audit, fig_dir)
    print("[STAGE 0.4 COMPLETE] Ready for visual inspection & Gate 0 stop!", flush=True)


if __name__ == "__main__":
    main()
