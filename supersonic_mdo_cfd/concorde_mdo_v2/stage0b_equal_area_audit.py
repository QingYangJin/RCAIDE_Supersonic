# -*- coding: utf-8 -*-
"""Stage 0b: Strict Equal-Area 19D (S_ref ≡ 358.25 m^2) 4-Corner Real-SU2 Audit & Seamless Half-Model Figure (Issue #38).

Reuses the locked Stage 0 production grid `lc_prod = 0.36 m` (`mean |Delta(L/D)| = 1.328% < 2.0%`),
evaluates `C_TRUE_000` + 4 strict equal-area extreme corner configs (5 x 11 = 55 real SU2 cases + 6-Mach A_V(x)),
exports watertight STLs, saves `validation/stage0b_equal_area_audit.json`, and renders
`figures/stage0_fig02_19d_equal_area_corners.png` (+ .pdf).
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
from hashlib import sha256
import json
import math
from pathlib import Path
import shutil
import sys
import time
from typing import Any

import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
import numpy as np

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_airframe_v2 import (
    ConcordeDesign19D,
    L_FUSE_FIXED,
    S_REF_FIXED,
    X_ROOT_FIXED,
    X_TE_ROOT_FIXED,
    build_concorde_v2_watertight_half_stl,
    compute_concorde_v2_planform,
    fuselage_section_profiles,
)
from mission_concorde_5d import (
    ConcordeV2TLARTask,
    SHIFT_NOMINAL,
    compute_whitham_carlson_sonic_boom,
    evaluate_concorde_v2_mission,
)
from su2_concorde_v2_runner import (
    SOURCE_240_MACH_GRID,
    SU2ConcordeV2Runner,
    now_iso,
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


def get_free_ram_gib() -> float:
    if os.name == "nt":
        class _MEMSTAT(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = _MEMSTAT()
        st.dwLength = ctypes.sizeof(_MEMSTAT)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return float(st.ullAvailPhys) / (1024.0 ** 3)
    return -1.0


def official_equal_area_19d_corners() -> list[tuple[str, str, ConcordeDesign19D, ConcordeV2TLARTask]]:
    """4 Strict Equal-Area (S_ref ≡ 358.25 m^2) Extreme Corner Configs spanning AR in [1.43, 2.27]."""
    return [
        (
            "CORNER_LowBoom_HighAlt",
            "Equal-area wide-AR Gothic + long sharp nose + deep Whitcomb waist + q_cr=17.5 kPa",
            ConcordeDesign19D(
                f_nose=0.28, nose_exp=1.20, k_area_waist=0.20,
                sweep_in_deg=79.50, sweep_mid_deg=44.00, sweep_tip_deg=68.50,
                eta_infl=0.64, te_sweep_deg=-2.50,
                tc_root=0.026, tc_tip_ratio=0.72, cst_camber_in=-0.002, cst_camber_out=0.006,
                cst_thick_pos=0.50, twist_washout_deg=-3.50,
                S_vtail_ratio=0.108, vtail_sweep_deg=60.00,
                TW_sl_reheat=0.42, BPR_cycle=0.08, q_cr_kpa=17.50,
            ),
            ConcordeV2TLARTask("T_LowBoom_M202", M_cr=2.02, R_cr_km=5800.0, m_pay_kg=10500.0, TOFL_max_m=3400.0, boom_max_pa=80.0),
        ),
        (
            "CORNER_OverWater_Dart",
            "Equal-area low-AR high-sweep dart (AR~1.48) + high q_cr=25.5 kPa",
            ConcordeDesign19D(
                f_nose=0.23, nose_exp=0.95, k_area_waist=0.10,
                sweep_in_deg=79.20, sweep_mid_deg=56.50, sweep_tip_deg=78.50,
                eta_infl=0.50, te_sweep_deg=-7.40,
                tc_root=0.028, tc_tip_ratio=0.70, cst_camber_in=0.004, cst_camber_out=0.010,
                cst_thick_pos=0.48, twist_washout_deg=-2.50,
                S_vtail_ratio=0.095, vtail_sweep_deg=64.00,
                TW_sl_reheat=0.38, BPR_cycle=0.07, q_cr_kpa=25.50,
            ),
            ConcordeV2TLARTask("T_OverWater_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=11000.0, TOFL_max_m=3500.0, boom_max_pa=105.0),
        ),
        (
            "CORNER_ShortField_M150",
            "Equal-area high-AR (AR~2.32) low-sweep short-runway wing + high T/W + moderate BPR",
            ConcordeDesign19D(
                f_nose=0.20, nose_exp=0.78, k_area_waist=0.04,
                sweep_in_deg=79.80, sweep_mid_deg=43.00, sweep_tip_deg=66.50,
                eta_infl=0.72, te_sweep_deg=+0.80,
                tc_root=0.036, tc_tip_ratio=0.75, cst_camber_in=0.012, cst_camber_out=0.018,
                cst_thick_pos=0.45, twist_washout_deg=-3.80,
                S_vtail_ratio=0.108, vtail_sweep_deg=56.00,
                TW_sl_reheat=0.45, BPR_cycle=0.24, q_cr_kpa=22.00,
            ),
            ConcordeV2TLARTask("T_ShortField_M150", M_cr=1.50, R_cr_km=5000.0, m_pay_kg=10500.0, TOFL_max_m=2750.0, boom_max_pa=112.0),
        ),
        (
            "CORNER_HighMach_M238",
            "Equal-area slender M2.38 dart (AR~1.43) + sharp nose + enlarged high-sweep fin",
            ConcordeDesign19D(
                f_nose=0.27, nose_exp=1.15, k_area_waist=0.14,
                sweep_in_deg=79.50, sweep_mid_deg=57.50, sweep_tip_deg=78.50,
                eta_infl=0.48, te_sweep_deg=-6.80,
                tc_root=0.027, tc_tip_ratio=0.72, cst_camber_in=0.002, cst_camber_out=0.008,
                cst_thick_pos=0.50, twist_washout_deg=-2.20,
                S_vtail_ratio=0.128, vtail_sweep_deg=64.00,
                TW_sl_reheat=0.44, BPR_cycle=0.06, q_cr_kpa=23.50,
            ),
            ConcordeV2TLARTask("T_HighMach_M238", M_cr=2.38, R_cr_km=6600.0, m_pay_kg=10500.0, TOFL_max_m=3550.0, boom_max_pa=95.0),
        ),
    ]


def _vtail_side_polygon(d: ConcordeDesign19D, pf: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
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


def render_stage0b_fig02(audit: dict[str, Any], fig_dir: Path) -> None:
    d_base = ConcordeDesign19D()
    pf_b = compute_concorde_v2_planform(d_base)
    xf = np.linspace(0.0, L_FUSE_FIXED, 200)
    ry_b, rz_b, zcl_b = fuselage_section_profiles(xf, d_base)
    vx_b, vz_b = _vtail_side_polygon(d_base, pf_b)

    corner_order = [
        ("CORNER_LowBoom_HighAlt", "#009E73", "(a) CORNER_LowBoom_HighAlt (S≡358.25 m², q=17.5 kPa)"),
        ("CORNER_OverWater_Dart",  "#D55E00", "(b) CORNER_OverWater_Dart (S≡358.25 m², q=25.5 kPa)"),
        ("CORNER_ShortField_M150", "#CC79A7", "(c) CORNER_ShortField_M150 (S≡358.25 m², M=1.50)"),
        ("CORNER_HighMach_M238",   "#E69F00", "(d) CORNER_HighMach_M238 (S≡358.25 m², M=2.38)"),
    ]

    fig = plt.figure(figsize=(16.5, 9.8), constrained_layout=True)
    outer = gridspec.GridSpec(2, 2, figure=fig, wspace=0.10, hspace=0.14)

    for idx, (cid, col, title) in enumerate(corner_order):
        cd = audit["corners"][cid]
        d_c = ConcordeDesign19D.from_dict_compat(cd["design_19d"])
        pf_c = compute_concorde_v2_planform(d_c)
        ry_c, rz_c, zcl_c = fuselage_section_profiles(xf, d_c)
        vx_c, vz_c = _vtail_side_polygon(d_c, pf_c)
        ms = cd["signature_mission"]

        sub = gridspec.GridSpecFromSubplotSpec(
            2, 2, subplot_spec=outer[idx // 2, idx % 2],
            height_ratios=[1.55, 0.90], width_ratios=[1.15, 1.0], hspace=0.22, wspace=0.10,
        )

        ax_hm = fig.add_subplot(sub[0, :])
        wl_x = np.concatenate([pf_b["x_le_s"], pf_b["x_te_s"][::-1]])
        wl_y = np.concatenate([-pf_b["ys"], -pf_b["ys"][::-1]])
        ax_hm.fill(wl_x, wl_y, color="#56B4E9", alpha=0.30, zorder=1)
        ax_hm.plot(pf_b["x_le_s"], -pf_b["ys"], color="#0072B2", lw=2.2, label=f"Left (Y≤0): C_TRUE_000 (S=358.25 m², AR={pf_b['AR']:.2f})")
        ax_hm.plot(pf_b["x_te_s"], -pf_b["ys"], color="#0072B2", lw=2.0)
        ax_hm.plot([pf_b["x_le_s"][-1], pf_b["x_te_s"][-1]], [-pf_b["ys"][-1], -pf_b["ys"][-1]], color="#0072B2", lw=2.0)
        ax_hm.fill_between(xf, -ry_b, 0.0, color="#b8cde0", edgecolor="#003f5c", lw=1.2, zorder=3)

        wr_x = np.concatenate([pf_c["x_le_s"], pf_c["x_te_s"][::-1]])
        wr_y = np.concatenate([pf_c["ys"], pf_c["ys"][::-1]])
        ax_hm.fill(wr_x, wr_y, color=col, alpha=0.32, zorder=1)
        ax_hm.plot(pf_c["x_le_s"], pf_c["ys"], color=col, lw=2.3, label=f"Right (Y≥0): {cid} (S={pf_c['S_ref_full_m2']:.2f} m², AR={pf_c['AR']:.2f})")
        ax_hm.plot(pf_c["x_te_s"], pf_c["ys"], color=col, lw=2.1)
        ax_hm.plot([pf_c["x_le_s"][-1], pf_c["x_te_s"][-1]], [pf_c["ys"][-1], pf_c["ys"][-1]], color=col, lw=2.1)
        ax_hm.fill_between(xf, 0.0, ry_c, color=col, alpha=0.22, edgecolor=col, lw=1.3, zorder=3)

        ax_hm.axhline(0.0, color="#111111", ls="-.", lw=1.1, zorder=5)
        ax_hm.scatter([X_ROOT_FIXED, X_TE_ROOT_FIXED], [0.0, 0.0], color="#111111", s=24, zorder=6)
        ax_hm.set_aspect("equal", adjustable="box")
        ax_hm.set_xlim(-1.5, 63.5)
        ax_hm.set_ylim(-14.5, 22.5)
        ax_hm.set_xlabel("Longitudinal X (m) — Seamless Y=0 (Locked Root [14.0, 47.8] m, S_ref≡358.25 m²)")
        ax_hm.set_ylabel("Y (m)")
        ax_hm.set_title(title, fontsize=10.0, fontweight="bold")
        ax_hm.legend(loc="upper left", frameon=True, fontsize=7.1)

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

        ax_tx = fig.add_subplot(sub[1, 1])
        ax_tx.axis("off")
        sig_tk = cd["signature_task"]
        g_str = ", ".join(f"{gv:+.2f}" for gv in ms["g"])
        txt = "\n".join([
            f"Target: M={sig_tk['M_cr']:.2f}, R={sig_tk['R_cr_km']:.0f}km, q={d_c.q_cr_kpa:.1f}kPa",
            f"SU2: {cd['n_cases_ok']}/{cd['n_cases_total']} OK | S={pf_c['S_ref_full_m2']:.2f}m² b/2={pf_c['half_span_m']:.2f}m AR={pf_c['AR']:.2f}",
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
            0.02, 0.98, txt, va="top", ha="left", family="monospace", fontsize=7.2, linespacing=1.22,
            bbox=dict(boxstyle="round,pad=0.45", facecolor="#f8f9fa", edgecolor=col, lw=1.4),
        )

    fig.suptitle(
        "Concorde-MDO v2 (Strict Equal-Area 19D, S_ref ≡ 358.25 m²): Seamless Half-Model Comparison of 4 Extreme Corners vs C_TRUE_000 (Real SU2 8.5.0)",
        fontsize=11.8, fontweight="bold",
    )
    fig_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_dir / "stage0_fig02_19d_equal_area_corners.png", dpi=300, bbox_inches="tight")
    fig.savefig(fig_dir / "stage0_fig02_19d_equal_area_corners.pdf", bbox_inches="tight")
    plt.close(fig)
    print("  [SAVED] stage0_fig02_19d_equal_area_corners.png + .pdf", flush=True)


def export_watertight_stl(design: ConcordeDesign19D, dest: Path) -> dict[str, Any]:
    tmp = HERE / "runs" / "stage0b" / f"_stl_{dest.stem}"
    _, info = build_concorde_v2_watertight_half_stl(tmp, design=design, n_chord=45, n_span_half=37, export_full_stl=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(tmp / "concorde_v2_full_unioned.stl", dest)
    shutil.rmtree(tmp, ignore_errors=True)
    info["stl_path"] = str(dest.relative_to(HERE)).replace("\\", "/")
    info["stl_sha256"] = sha256(dest.read_bytes()).hexdigest()
    return info


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 0b: Strict Equal-Area 19D 4-Corner Real-SU2 Audit")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--ranks", type=int, default=4)
    args = ap.parse_args()

    t0 = time.perf_counter()
    min_free_ram = get_free_ram_gib()
    # Share Stage 1's source240 su2_cache so C_TRUE_000 & all 4 equal-area corners give immediate 100% cache hits in Stage 1!
    src_run_dir = HERE / "runs" / "source240"
    run_dir = HERE / "runs" / "stage0b"
    val_dir = HERE / "validation"
    champ_dir = HERE / "champions"
    fig_dir = HERE / "figures"
    for d in (src_run_dir, run_dir, val_dir, champ_dir, fig_dir):
        d.mkdir(parents=True, exist_ok=True)

    runner = SU2ConcordeV2Runner(
        cache_dir=src_run_dir / "su2_cache",
        work_dir=run_dir / "su2_work",
        ledger_path=run_dir / "stage0b_su2_ledger.jsonl",
        ranks=args.ranks,
        gmsh_threads=1,
        lc_airframe=0.36,
        use_warm_start=True,
    )

    base = ConcordeDesign19D()
    corners = official_equal_area_19d_corners()
    jobs = [("C_TRUE_000", base)] + [(cid, des) for cid, _, des, _ in corners]
    print(f"[STAGE 0b] Running 11-case SU2 at locked lc_prod=0.36m on C_TRUE_000 + 4 equal-area 19D corners (workers={args.workers}x{args.ranks})...", flush=True)

    evals: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {
            ex.submit(runner.evaluate_design, des, cid, SOURCE_240_MACH_GRID, 0.36, True): cid
            for cid, des in jobs
        }
        for f in as_completed(futs):
            cid = futs[f]
            ev = f.result()
            evals[cid] = ev
            fr = get_free_ram_gib()
            if fr > 0:
                min_free_ram = min(min_free_ram, fr)
            tets = ev["mesh"]["mesh"]["volume_tets"] if ev.get("mesh") and "mesh" in ev["mesh"] else "FAIL"
            print(
                f"  [{cid:24s}] status={ev['status']} ok={ev['n_cases_ok']}/{ev['n_cases_total']} "
                f"S={ev['l0']['geometry_metrics']['S_ref_full_m2']:.2f}m2 AR={ev['l0']['geometry_metrics']['AR']:.3f} "
                f"tets={tets} su2_core_s={ev['timing']['su2_core_s']:.1f} freeRAM={fr:.1f}GiB",
                flush=True,
            )

    stl_manifest = {cid: export_watertight_stl(des, champ_dir / f"{cid}_eq19d_watertight.stl") for cid, des in jobs}

    tk_nom = ConcordeV2TLARTask("T_Nom_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=11000.0, TOFL_max_m=3500.0, boom_max_pa=105.0, shift=SHIFT_NOMINAL)
    m_base_nom = evaluate_concorde_v2_mission(evals["C_TRUE_000"], tk_nom, design_override=base).to_dict()
    pf_base = compute_concorde_v2_planform(base)

    corners_report = {}
    for cid, desc, des, sig_tk in corners:
        ev = evals[cid]
        m_sig = evaluate_concorde_v2_mission(ev, sig_tk, design_override=des).to_dict()
        m_nom = evaluate_concorde_v2_mission(ev, tk_nom, design_override=des).to_dict()
        pf_c = compute_concorde_v2_planform(des)
        corners_report[cid] = dict(
            description=desc,
            design_19d=des.to_dict(),
            stl=stl_manifest[cid],
            planform_scalars={k: v for k, v in pf_c.items() if not isinstance(v, np.ndarray)},
            su2_status=ev["status"],
            n_cases_ok=ev["n_cases_ok"],
            n_cases_total=ev["n_cases_total"],
            volume_tets=(ev["mesh"]["mesh"]["volume_tets"] if ev.get("mesh") and "mesh" in ev["mesh"] else None),
            signature_task=sig_tk.to_dict(),
            signature_mission=m_sig,
            nominal_m202_mission=m_nom,
            mach_derivatives=ev["mach_derivatives"],
        )

    # Ledger stats
    ledger_p = run_dir / "stage0b_su2_ledger.jsonl"
    recs = [json.loads(l) for l in ledger_p.read_text(encoding="utf-8").splitlines() if l.strip()] if ledger_p.is_file() else []
    su2_recs = [r for r in recs if r.get("event") == "SU2_CASE"]
    n_ok = sum(1 for r in su2_recs if r.get("status") == "OK")
    core_h = sum(float(r.get("core_s", 0.0)) for r in su2_recs) / 3600.0

    audit = dict(
        schema="concorde_v2_stage0b_equal_area_audit_v1",
        generated_at=now_iso(),
        S_ref_fixed_m2=S_REF_FIXED,
        lc_prod_m=0.36,
        total_wall_s=round(time.perf_counter() - t0, 2),
        min_free_ram_gib=round(min_free_ram, 3),
        compute_ledger=dict(
            new_su2_runs=len(su2_recs),
            su2_cases_ok=n_ok,
            strict_convergence_rate=round(n_ok / max(len(su2_recs), 1), 4),
            cfd_diverged=sum(1 for r in su2_recs if r.get("status") == "CFD_DIVERGED"),
            cfd_unconverged=sum(1 for r in su2_recs if r.get("status") == "CFD_UNCONVERGED"),
            mesh_fail=sum(1 for r in recs if r.get("event") == "MESH_FAIL"),
            l0_fail=sum(1 for r in recs if r.get("event") == "L0_FAIL"),
            su2_core_hours=round(core_h, 3),
        ),
        c_true_000=dict(
            design_19d=base.to_dict(),
            stl=stl_manifest["C_TRUE_000"],
            planform_scalars={k: v for k, v in pf_base.items() if not isinstance(v, np.ndarray)},
            nominal_m202_mission=m_base_nom,
            mach_derivatives=evals["C_TRUE_000"]["mach_derivatives"],
        ),
        corners=corners_report,
    )
    out_p = val_dir / "stage0b_equal_area_audit.json"
    out_p.write_text(json.dumps(audit, indent=2), encoding="utf-8")

    # Render updated Stage 0b seamless half-model figure
    render_stage0b_fig02(audit, fig_dir)

    print("\n=== STAGE 0b EQUAL-AREA 19D SUMMARY ===", flush=True)
    print(f"SU2: {n_ok}/{len(su2_recs)} ({100*n_ok/max(len(su2_recs),1):.2f}%) | {core_h:.2f} core-h | wall={audit['total_wall_s']}s | minRAM={min_free_ram:.2f}GiB", flush=True)
    for nm, mr, pf_x in [("C_TRUE_000 (Nom M2.02)", m_base_nom, pf_base)] + [
        (f"{cid} ({c['signature_task']['task_id']})", c["signature_mission"], c["planform_scalars"])
        for cid, c in corners_report.items()
    ]:
        print(
            f"  {nm:42s}: S={pf_x['S_ref_full_m2']:.2f} b/2={pf_x['half_span_m']:.2f} AR={pf_x['AR']:.2f} | "
            f"feas={str(mr['is_feasible']):5s} | L/D={mr['LD_cr']:.3f} | fuel={mr['fuel_burn_kg']/1000:.2f}t | "
            f"TOFL={mr['TOFL_m']:.0f}m | SM={mr['SM_low']*100:+.1f}%/{mr['SM_cr']*100:+.1f}% | "
            f"Cnb={mr['Cn_beta_cr_per_deg']:.5f} | boom={mr['boom_dp_max_pa']:.2f}Pa | g={mr['g']}",
            flush=True,
        )


if __name__ == "__main__":
    main()
