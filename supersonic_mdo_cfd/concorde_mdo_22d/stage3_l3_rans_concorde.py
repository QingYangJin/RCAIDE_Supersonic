# -*- coding: utf-8 -*-
"""Stage 3.3: Concorde 22D SU2 8.5.0 L3 Viscous SA-RANS Audit & Flow-Field Slice Extraction (Issue #36 v1.1).

Uses #34's verified high-Mach SU2 8.5.0 adiabatic no-slip SA-RANS recipe:
  - MARKER_HEATFLUX= ( airframe, 0.0 )  (NO STANDARD_WALL_FUNCTION at high Mach!)
  - HLLC + MUSCL + VENKATAKRISHNAN(0.05) + CFL_ADAPT + finite trailing edge te_gap=0.001
  - Honestly reports has_prism_layers=False, volume tet count, first-cell height, and surface Y+ percentiles.

Audits C_BASE_000 + >= 2 Stage 3 champions (P3_ID_M202_ConcordeNom & P3_OOD_M238_HighMach) at their exact
cruise (M_cr, H_cr, alpha_cr), verifying Euler+Cf vs SA-RANS ranking consistency and exporting compact
symmetry-plane Mach & surface Cp CSV slices for Stage 4 fig09.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, str(HERE))
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import su2_dual_regime_verify as su2v
from concorde_airframe_22d import (
    ConcordeDesign22D,
    build_concorde_watertight_half_stl,
    compute_concorde_planform,
    mesh_concorde_half_domain_gmsh,
)
from su2_concorde_runner import (
    _DEFAULT_GMSH_CANDIDATES,
    _DEFAULT_MPI_CANDIDATES,
    _DEFAULT_SU2_CANDIDATES,
    build_concorde_cfg,
    iso_q_altitude_concorde_m,
    now_iso,
    resolve_tool,
)


def build_concorde_sa_rans_cfg(
    mach: float,
    aoa_deg: float,
    pressure_pa: float,
    temp_k: float,
    ref_area_half_m2: float,
    ref_len_m: float,
    ref_mom_x_m: float,
    max_iter: int = 500,
    cfl_max: float = 12.0,
) -> str:
    return f"""
SOLVER= RANS
KIND_TURB_MODEL= SA
MATH_PROBLEM= DIRECT
SYSTEM_MEASUREMENTS= SI
INIT_OPTION= TD_CONDITIONS
FREESTREAM_OPTION= TEMPERATURE_FS
MACH_NUMBER= {mach:.4f}
AOA= {aoa_deg:.4f}
SIDESLIP_ANGLE= 0.0
FREESTREAM_PRESSURE= {pressure_pa:.4f}
FREESTREAM_TEMPERATURE= {temp_k:.4f}
REYNOLDS_LENGTH= {ref_len_m:.4f}
REF_DIMENSIONALIZATION= FREESTREAM_VEL_EQ_ONE
REF_ORIGIN_MOMENT_X= {ref_mom_x_m:.4f}
REF_ORIGIN_MOMENT_Y= 0.0
REF_ORIGIN_MOMENT_Z= 0.0
REF_LENGTH= {ref_len_m:.4f}
REF_AREA= {ref_area_half_m2:.4f}
MARKER_HEATFLUX= ( airframe, 0.0 )
MARKER_SYM= ( symmetry )
MARKER_FAR= ( farfield )
MARKER_MONITORING= ( airframe )
MARKER_PLOTTING= ( airframe )
VISCOSITY_MODEL= SUTHERLAND
MU_REF= 1.716E-5
MU_T_REF= 273.15
SUTHERLAND_CONSTANT= 110.4
NUM_METHOD_GRAD= WEIGHTED_LEAST_SQUARES
CFL_NUMBER= 0.6
CFL_ADAPT= YES
CFL_ADAPT_PARAM= ( 0.3, 1.15, 0.1, {cfl_max:.1f} )
ITER= {max_iter}
CONV_NUM_METHOD_FLOW= HLLC
MUSCL_FLOW= YES
SLOPE_LIMITER_FLOW= VENKATAKRISHNAN
VENKAT_LIMITER_COEFF= 0.05
CONV_NUM_METHOD_TURB= SCALAR_UPWIND
MUSCL_TURB= NO
TIME_DISCRE_FLOW= EULER_IMPLICIT
TIME_DISCRE_TURB= EULER_IMPLICIT
LINEAR_SOLVER= FGMRES
LINEAR_SOLVER_PREC= ILU
LINEAR_SOLVER_ITER= 15
LINEAR_SOLVER_ERROR= 1E-5
CONV_FIELD= ( LIFT, DRAG )
CONV_CAUCHY_ELEMS= 40
CONV_CAUCHY_EPS= 1E-5
CONV_STARTITER= 120
CONV_RESIDUAL_MINVAL= -9
MESH_FILENAME= fluid.su2
MESH_FORMAT= SU2
CONV_FILENAME= history
TABULAR_FORMAT= CSV
OUTPUT_FILES= ( RESTART, SURFACE_CSV, CSV )
VOLUME_OUTPUT= ( COORDINATES, PRIMITIVE )
HISTORY_OUTPUT= ( ITER, RMS_RES, AERO_COEFF )
SCREEN_OUTPUT= ( INNER_ITER, RMS_DENSITY, RMS_NU_TILDE, LIFT, DRAG, MOMENT_Y, CFL_NUMBER )
SCREEN_WRT_FREQ_INNER= 25
""".strip() + "\n"


def build_concorde_rans_mesh(
    out_dir: Path,
    design: ConcordeDesign22D,
    gmsh_exe: Path,
    lc_airframe: float = 0.28,
    threads: int = 8,
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    pf = compute_concorde_planform(design)
    out_dir.mkdir(parents=True, exist_ok=True)
    ladder = (
        (45, 33, 1.00, 35.0, 6, 10, 0.001, None),
        (41, 29, 1.00, 35.0, 6,  1, 0.001, 0.001),
        (37, 25, 1.08, 40.0, 1,  1, 0.001, 0.001),
        (37, 25, 1.16, 40.0, 1,  1, 0.001, 0.001),
    )
    last_exc = None
    for tier, (nc, ns, scale, ang, a2, a3, te_g, atol) in enumerate(ladder):
        stl_d = out_dir / f"_stl_{tier}"
        try:
            half_stl, b_info = build_concorde_watertight_half_stl(
                stl_d, design=design, n_chord=nc, n_span_half=ns, te_gap=te_g, export_full_stl=False
            )
            tgt_stl = out_dir / "concorde_rans_half.stl"
            shutil.copy2(half_stl, tgt_stl)
            su2_p, m_info = mesh_concorde_half_domain_gmsh(
                tgt_stl, out_dir, pf=pf, gmsh_exe=gmsh_exe,
                lc_airframe=lc_airframe * scale, lc_far=40.0, threads=threads,
                classify_angle_deg=ang, alg_2d=a2, alg_3d=a3,
                angle_tol_facet_overlap=atol, timeout_s=180,
            )
            shutil.rmtree(stl_d, ignore_errors=True)
            m_info["mesh_tier"] = tier
            m_info["lc_effective_m"] = round(lc_airframe * scale, 4)
            m_info["te_gap_m"] = te_g
            m_info["mesh_type"] = "unstructured_nearwall_refined_tet"
            m_info["has_prism_layers"] = False
            m_info["est_first_cell_height_m"] = round(0.8165 * lc_airframe * scale, 4)
            return su2_p, b_info, m_info
        except Exception as exc:
            last_exc = exc
            continue
    raise RuntimeError(f"Concorde SA-RANS meshing failed: {last_exc}")


def _extract_slices(
    case_dir: Path,
    slice_dir: Path,
    case_id: str,
    mach: float,
    rho_inf: float,
    temp_k: float,
    cf_flatplate: float,
    first_cell_h_m: float,
) -> dict[str, Any]:
    slice_dir.mkdir(parents=True, exist_ok=True)
    info: dict[str, Any] = {}
    gam = 1.4
    p_inf_nd = 1.0 / (gam * float(mach) * float(mach))
    q_inf_nd = 0.5

    # Honest flat-plate near-wall y+ estimate on unstructured isotropic tet mesh (has_prism_layers=False)
    a_inf = math.sqrt(gam * 287.058 * float(temp_k))
    v_inf = float(mach) * a_inf
    mu_inf = 1.716e-5 * ((float(temp_k) / 273.15) ** 1.5) * (273.15 + 110.4) / (float(temp_k) + 110.4)
    u_tau = v_inf * math.sqrt(max(float(cf_flatplate), 1e-6) / 2.0)
    info["y_plus_flatplate_est"] = round(float(rho_inf) * u_tau * float(first_cell_h_m) / max(mu_inf, 1e-12), 1)

    surf_csv = next((p for p in (case_dir / "surface_flow.csv", case_dir / "surface.csv") if p.is_file()), None)
    if surf_csv is not None:
        df_s = pd.read_csv(surf_csv)
        df_s.columns = [c.strip().strip('"') for c in df_s.columns]
        yp_col = next((c for c in df_s.columns if "y_plus" in c.lower() or "yplus" in c.lower()), None)
        cp_col = next((c for c in df_s.columns if "pressure_coefficient" in c.lower()), None)
        if yp_col is not None:
            yp = pd.to_numeric(df_s[yp_col], errors="coerce").dropna().to_numpy()
            yp = yp[(yp > 0) & np.isfinite(yp)]
            if len(yp):
                info["y_plus_stats"] = dict(
                    min=round(float(np.min(yp)), 1),
                    p05=round(float(np.percentile(yp, 5)), 1),
                    median=round(float(np.median(yp)), 1),
                    p95=round(float(np.percentile(yp, 95)), 1),
                    max=round(float(np.max(yp)), 1),
                    n_pts=int(len(yp)),
                )
        if cp_col is None and {"Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy"}.issubset(df_s.columns):
            rho_s = df_s["Density"].to_numpy(dtype=np.float64)
            u_s = df_s["Momentum_x"].to_numpy(dtype=np.float64) / np.maximum(rho_s, 1e-12)
            v_s = df_s["Momentum_y"].to_numpy(dtype=np.float64) / np.maximum(rho_s, 1e-12)
            w_s = df_s["Momentum_z"].to_numpy(dtype=np.float64) / np.maximum(rho_s, 1e-12)
            p_s = (gam - 1.0) * (df_s["Energy"].to_numpy(dtype=np.float64) - 0.5 * rho_s * (u_s * u_s + v_s * v_s + w_s * w_s))
            df_s["Pressure_Coefficient"] = (p_s - p_inf_nd) / q_inf_nd
            cp_col = "Pressure_Coefficient"
        if cp_col is not None and {"x", "y", "z"}.issubset(df_s.columns):
            cols = ["x", "y", "z", cp_col] + ([yp_col] if yp_col else [])
            sub_s = df_s[cols].copy()
            cp_vals = sub_s[cp_col].dropna().to_numpy()
            if len(cp_vals):
                info["surface_cp_percentiles"] = dict(
                    p05=round(float(np.percentile(cp_vals, 5)), 4),
                    p50=round(float(np.percentile(cp_vals, 50)), 4),
                    p95=round(float(np.percentile(cp_vals, 95)), 4),
                )
            if len(sub_s) > 6000:
                sub_s = sub_s.sample(6000, random_state=42)
            out_sc = slice_dir / f"{case_id}_surface_cp.csv"
            sub_s.to_csv(out_sc, index=False)
            info["surface_cp_csv"] = str(out_sc.relative_to(HERE)).replace("\\", "/")

    vol_csv = next((p for p in (case_dir / "flow.csv", case_dir / "restart.csv") if p.is_file()), None)
    if vol_csv is not None:
        df_v = pd.read_csv(vol_csv)
        df_v.columns = [c.strip().strip('"') for c in df_v.columns]
        m_col = next((c for c in df_v.columns if c.lower() == "mach"), None)
        if m_col is None and {"Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy"}.issubset(df_v.columns):
            rho_v = df_v["Density"].to_numpy(dtype=np.float64)
            u_v = df_v["Momentum_x"].to_numpy(dtype=np.float64) / np.maximum(rho_v, 1e-12)
            v_v = df_v["Momentum_y"].to_numpy(dtype=np.float64) / np.maximum(rho_v, 1e-12)
            w_v = df_v["Momentum_z"].to_numpy(dtype=np.float64) / np.maximum(rho_v, 1e-12)
            q2_v = u_v * u_v + v_v * v_v + w_v * w_v
            p_v = (gam - 1.0) * (df_v["Energy"].to_numpy(dtype=np.float64) - 0.5 * rho_v * q2_v)
            a_v = np.sqrt(np.maximum(gam * p_v / np.maximum(rho_v, 1e-12), 1e-12))
            df_v["Mach"] = np.sqrt(q2_v) / a_v
            df_v["Pressure_ND"] = p_v
            m_col = "Mach"
        if m_col is not None and {"x", "y", "z"}.issubset(df_v.columns):
            keep_c = ["x", "y", "z", m_col] + (["Pressure_ND"] if "Pressure_ND" in df_v.columns else [])
            sym = df_v[(df_v["y"].abs() <= 1.2) & (df_v["x"] >= -8.0) & (df_v["x"] <= 85.0) & (df_v["z"] >= -16.0) & (df_v["z"] <= 18.0)][keep_c].copy()
            if len(sym) > 12000:
                sym = sym.sample(12000, random_state=42)
            out_mc = slice_dir / f"{case_id}_sym_mach.csv"
            sym.to_csv(out_mc, index=False)
            info["sym_mach_csv"] = str(out_mc.relative_to(HERE)).replace("\\", "/")
            info["sym_slice_pts"] = int(len(sym))
    return info


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 3.3: Concorde 22D L3 SA-RANS viscous audit")
    ap.add_argument("--ranks", type=int, default=12)
    ap.add_argument("--gmsh-threads", type=int, default=8)
    ap.add_argument("--lc-airframe", type=float, default=0.28)
    ap.add_argument("--max-iter", type=int, default=500)
    args = ap.parse_args()

    t_all = time.perf_counter()
    gmsh_exe = resolve_tool(None, "GMSH_EXE", ("gmsh", "gmsh.exe"), _DEFAULT_GMSH_CANDIDATES)
    su2_exe = resolve_tool(None, "SU2_CFD_EXE", ("SU2_CFD", "SU2_CFD.exe"), _DEFAULT_SU2_CANDIDATES)
    mpi_exe = resolve_tool(None, "MPIEXEC_EXE", ("mpiexec", "mpirun", "mpiexec.exe"), _DEFAULT_MPI_CANDIDATES)

    val_dir = HERE / "validation"
    slice_dir = val_dir / "l3_rans_slices"
    work_root = HERE / "runs" / "stage3_l3_rans"
    work_root.mkdir(parents=True, exist_ok=True)

    champs_doc = json.loads((val_dir / "stage3_champions_rcaide.json").read_text(encoding="utf-8"))
    champs = champs_doc.get("champions", {})

    # Audit C_BASE_000 @ M=2.02 & M=2.38 + Champions @ M=2.02 & M=2.38 (plus P3_ADAPT_M202 if feasible!)
    specs = [
        ("C_BASE_M202", "C_BASE_000", "C_BASE_000", "P3_ID_M202_ConcordeNom", ConcordeDesign22D(), 2.02, 4.5),
        ("C_BASE_M238", "C_BASE_000", "C_BASE_000", "P3_OOD_M238_HighMach",   ConcordeDesign22D(), 2.38, 4.2),
    ]
    for tid, cid, m_val in (
        ("P3_ID_M202_ConcordeNom",    "CHAMP_M202_Nom",   2.02),
        ("P3_ADAPT_M202_HiddenShift", "CHAMP_M202_Adapt", 2.02),
        ("P3_OOD_M238_HighMach",      "CHAMP_M238_OOD",   2.38),
    ):
        cd = champs.get(tid)
        if cd and cd.get("design_22d"):
            d22 = ConcordeDesign22D(**cd["design_22d"])
            a_cr = float(np.clip(cd.get("full_11case_mission", {}).get("alpha_cr_deg") or 4.2, 1.5, 6.5))
            specs.append((cid, f"champion_{cd['winning_arm']}", cid, tid, d22, m_val, a_cr))

    mesh_cache: dict[str, tuple[Path, dict[str, Any], dict[str, Any]]] = {}
    audit_cases = []
    tot_core_s = 0.0
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}

    for cid, role, mkey, tid, des, mach, aoa in specs:
        print(f"\n=== [STAGE 3.3 L3 SA-RANS] {cid} | {role} | Ma={mach:.2f}, AoA={aoa:.2f} deg ===", flush=True)
        pf = compute_concorde_planform(des)
        sref_full = float(pf["S_ref_full_m2"])
        sref_half = float(pf["S_ref_half_m2"])
        mac_m = float(pf["mac_m"])
        x_ref = float(pf["x_ref_mom_m"])
        alt_m = iso_q_altitude_concorde_m(mach)
        t_k, p_pa, rho = su2v.isa_atmosphere(alt_m)

        if mkey not in mesh_cache:
            su2_m, b_info, m_info = build_concorde_rans_mesh(work_root / f"mesh_{mkey}", des, gmsh_exe, lc_airframe=args.lc_airframe, threads=args.gmsh_threads)
            tot_core_s += float(m_info["elapsed_s"]) * args.gmsh_threads
            mesh_cache[mkey] = (su2_m, b_info, m_info)
        su2_m, b_info, m_info = mesh_cache[mkey]
        wet_full = float(b_info["full_surface_area_m2"])

        # 1. Exact Euler + flat-plate Cf on identical finite-TE mesh
        e_dir = work_root / f"{cid}_euler"
        e_dir.mkdir(parents=True, exist_ok=True)
        lm = e_dir / "fluid.su2"
        if lm.exists():
            lm.unlink()
        try:
            lm.hardlink_to(su2_m)
        except OSError:
            shutil.copy2(su2_m, lm)
        cfg_e, _ = build_concorde_cfg(mach, aoa, alt_m, "supersonic", sref_half, mac_m, x_ref, restart_sol=False, fallback=False)
        cfg_e = cfg_e.replace("OUTPUT_FILES= ( RESTART )", "OUTPUT_FILES= ( NONE )")
        (e_dir / "case.cfg").write_text(cfg_e, encoding="ascii")
        t0 = time.perf_counter()
        with (e_dir / "solver.log").open("w", encoding="utf-8") as out, (e_dir / "solver.err").open("w", encoding="utf-8") as err:
            pe = subprocess.run([str(mpi_exe), "-n", str(args.ranks), str(su2_exe), "-t", "1", "case.cfg"], cwd=e_dir, stdout=out, stderr=err, timeout=600, **kwargs)
        el_e = round(time.perf_counter() - t0, 2)
        tot_core_s += el_e * args.ranks
        es = su2v.parse_su2_history(e_dir / "history.csv") if (e_dir / "history.csv").is_file() else {}
        cdf, re_n, cf_v = su2v.skin_friction_cd(mach, t_k, rho, wet_full, sref_full, mac_m, form_factor=1.05)
        cl_e = es.get("CL")
        cdp_e = es.get("CD_pressure")
        cdt_e = (float(cdp_e) + cdf) if cdp_e is not None else None
        ldt_e = (float(cl_e) / cdt_e) if (cl_e is not None and cdt_e and cdt_e > 0) else None
        eu_res = dict(
            returncode=int(pe.returncode), elapsed_s=el_e, core_s=round(el_e * args.ranks, 2),
            iterations=int(es.get("iterations", 0)), rms_last=es.get("rms_last"),
            CL=cl_e, CD_pressure=cdp_e, CD_friction=round(cdf, 6),
            CD_total=round(cdt_e, 6) if cdt_e is not None else None,
            LD_total=round(ldt_e, 4) if ldt_e is not None else None,
            CMy=es.get("CMy"), Re=re_n, Cf=cf_v, passed_window_1e4=bool(es.get("passed_window_1e4", False)),
        )

        # 2. Steady compressible SA-RANS (adiabatic no-slip)
        r_dir = work_root / f"{cid}_rans"
        r_dir.mkdir(parents=True, exist_ok=True)
        lmr = r_dir / "fluid.su2"
        if lmr.exists():
            lmr.unlink()
        try:
            lmr.hardlink_to(su2_m)
        except OSError:
            shutil.copy2(su2_m, lmr)
        (r_dir / "case.cfg").write_text(build_concorde_sa_rans_cfg(mach, aoa, p_pa, t_k, sref_half, mac_m, x_ref, max_iter=args.max_iter), encoding="ascii")
        t0 = time.perf_counter()
        with (r_dir / "solver.log").open("w", encoding="utf-8") as out, (r_dir / "solver.err").open("w", encoding="utf-8") as err:
            pr = subprocess.run([str(mpi_exe), "-n", str(args.ranks), str(su2_exe), "-t", "1", "case.cfg"], cwd=r_dir, stdout=out, stderr=err, timeout=1800, **kwargs)
        el_r = round(time.perf_counter() - t0, 2)
        tot_core_s += el_r * args.ranks
        rs = su2v.parse_su2_history(r_dir / "history.csv") if (r_dir / "history.csv").is_file() else {}
        cl_r = rs.get("CL")
        cd_r = rs.get("CD_pressure")  # In SU2 RANS, DRAG = total drag
        cmy_r = rs.get("CMy")
        ld_r = (float(cl_r) / float(cd_r)) if (cl_r is not None and cd_r and float(cd_r) > 0) else None
        sl_info = _extract_slices(
            r_dir, slice_dir, cid, mach=mach, rho_inf=rho, temp_k=t_k,
            cf_flatplate=cf_v, first_cell_h_m=float(m_info["est_first_cell_height_m"]),
        )

        def _pct(a, b):
            if a is None or b is None or abs(float(b)) < 1e-8:
                return None
            return round(100.0 * (float(a) - float(b)) / abs(float(b)), 2)

        rans_res = dict(
            returncode=int(pr.returncode), elapsed_s=el_r, core_s=round(el_r * args.ranks, 2),
            iterations=int(rs.get("iterations", 0)), rms_first=rs.get("rms_first"), rms_last=rs.get("rms_last"),
            CL=cl_r, CD_total=cd_r, LD_total=round(ld_r, 4) if ld_r is not None else None,
            CMy=cmy_r, CL_span_30=rs.get("CL_span_30"), CD_span_30=rs.get("CD_span_30"),
            passed_window_1e4=bool(rs.get("passed_window_1e4", False)), **sl_info,
        )
        print(f"  Euler+Cf: L/D={eu_res['LD_total']} CD={eu_res['CD_total']} | SA-RANS: L/D={rans_res['LD_total']} CD={rans_res['CD_total']} y+={sl_info.get('y_plus_stats')}", flush=True)
        audit_cases.append(dict(
            case_id=cid, role=role, task_id=tid, mach=mach, altitude_m=round(alt_m, 1), aoa_deg=round(aoa, 3),
            mesh=m_info, euler_plus_cf=eu_res, sa_rans=rans_res,
            diff_rans_vs_euler_pct=dict(
                CL=_pct(cl_r, eu_res["CL"]), CD_total=_pct(cd_r, eu_res["CD_total"]),
                LD_total=_pct(ld_r, eu_res["LD_total"]), CMy=_pct(cmy_r, eu_res["CMy"]),
            ),
        ))

    # Ranking consistency check
    ranking = {}
    for mk, bid, cid_c in (
        ("Ma2.02_Nom",   "C_BASE_M202", "CHAMP_M202_Nom"),
        ("Ma2.02_Adapt", "C_BASE_M202", "CHAMP_M202_Adapt"),
        ("Ma2.38_OOD",   "C_BASE_M238", "CHAMP_M238_OOD"),
    ):
        bc = next((x for x in audit_cases if x["case_id"] == bid), None)
        cc = next((x for x in audit_cases if x["case_id"] == cid_c), None)
        if bc and cc and bc["sa_rans"]["LD_total"] and cc["sa_rans"]["LD_total"]:
            d_eu = cc["euler_plus_cf"]["LD_total"] - bc["euler_plus_cf"]["LD_total"]
            d_rn = cc["sa_rans"]["LD_total"] - bc["sa_rans"]["LD_total"]
            ranking[mk] = dict(
                delta_LD_euler=round(d_eu, 4), delta_LD_rans=round(d_rn, 4),
                ld_direction_consistent=bool((d_eu >= 0) == (d_rn >= 0)),
            )

    out_doc = dict(
        schema="concorde_stage33_l3_rans_audit_v1",
        generated_at=now_iso(),
        elapsed_min=round((time.perf_counter() - t_all) / 60.0, 2),
        total_core_hours=round(tot_core_s / 3600.0, 3),
        solver_recipe="SU2 8.5.0 SOLVER=RANS, KIND_TURB_MODEL=SA, MARKER_HEATFLUX=(airframe,0.0) adiabatic no-slip, HLLC+MUSCL+VENKAT(0.05)+CFL_ADAPT",
        cases=audit_cases,
        ranking_consistency=ranking,
    )
    out_p = val_dir / "stage3_l3_rans_audit.json"
    out_p.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    print(f"[STAGE 3.3 SAVED] {out_p} ({out_doc['total_core_hours']} core-h)", flush=True)


if __name__ == "__main__":
    main()
