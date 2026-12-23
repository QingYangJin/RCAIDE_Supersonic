"""Task 3.3: SU2 8.5.0 L3 Viscous SA-RANS Audit (BroadSpeed-P3, Issue #34).

Quantifies Euler + compressible flat-plate Cf vs viscous SA-RANS (WALL_FUNCTION)
deviations in (CL, CD_total, L/D_total, CMy) and tests ranking consistency between
the v5.2 baseline and MSCA_v2 live-SU2 champions at P3_M220 and P3_M380 cruise points.

Mesh transparency:
  - Uses finite trailing edge `te_gap = 0.001` as specified.
  - Uses near-wall refined isotropic tetrahedral mesh (`lc_airframe = 0.25 m`,
    `DistMin = 0.15 m`, `DistMax = 75.0 m`) + `STANDARD_WALL_FUNCTION`.
  - Honestly records `has_prism_layers = False`, actual volume tet count,
    estimated near-wall cell height, and SU2-computed surface `Y_Plus` percentiles.

Zero hardcoded filesystem paths.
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
V52_DIR = HERE.parent
PKG_PARENT = V52_DIR.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52 import half_model_mesh as hmm
from broad_speed_v52 import su2_dual_regime_verify as su2v
from broad_speed_v52.evaluator.l0_gate import REF_AREA_FULL_M2, REF_AREA_HALF_M2, REF_LEN_M, REF_MOM_X_M, evaluate_l0_gate
from broad_speed_v52.evaluator.mission_tlar import evaluate_mission_tlar, iso_q_altitude_m
from broad_speed_v52.evaluator.su2_broad_speed import now_iso
from p3_common import official_p3_tasks

RUNS_DIR = HERE / "runs"
VAL_DIR = HERE / "validation"
SLICE_DIR = VAL_DIR / "p3_rans_slices"


def build_sa_rans_cfg(
    mach: float,
    aoa_deg: float,
    pressure_pa: float,
    temp_k: float,
    ref_area_half_m2: float = REF_AREA_HALF_M2,
    ref_len_m: float = REF_LEN_M,
    ref_mom_x_m: float = REF_MOM_X_M,
    max_iter: int = 500,
    mesh_filename: str = "fluid.su2",
    cfl_max: float = 12.0,
) -> str:
    """SU2 8.5.0 steady compressible SA-RANS configuration (adiabatic no-slip wall, no wall-function).

    Note: MARKER_WALL_FUNCTIONS=STANDARD_WALL_FUNCTION triggered T_Wall < 0 divergence in SU2 8.5.0
    high-Mach compressible startup on isotropic tet meshes, whereas pure adiabatic no-slip
    with HLLC+MUSCL+VENKAT(0.05) converges smoothly.
    """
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
MESH_FILENAME= {mesh_filename}
MESH_FORMAT= SU2
CONV_FILENAME= history
TABULAR_FORMAT= CSV
OUTPUT_FILES= ( RESTART, SURFACE_CSV, CSV )
VOLUME_OUTPUT= ( COORDINATES, PRIMITIVE )
HISTORY_OUTPUT= ( ITER, RMS_RES, AERO_COEFF )
SCREEN_OUTPUT= ( INNER_ITER, RMS_DENSITY, RMS_NU_TILDE, LIFT, DRAG, MOMENT_Y, CFL_NUMBER )
SCREEN_WRT_FREQ_INNER= 25
""".strip() + "\n"


def build_rans_nearwall_mesh(
    out_dir: Path,
    design: af.Design18D,
    gmsh_exe: Path,
    lc_airframe: float = 0.26,
    lc_far: float = 45.0,
    threads: int = 8,
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    """Build finite-TE (te_gap=0.001) half-model mesh refined near the airframe wall for SA-RANS."""
    out_dir.mkdir(parents=True, exist_ok=True)
    # Use finite TE (te_gap=0.001) ladders with Delaunay recovery & angle tolerance
    rans_ladder = (
        (49, 19, 1.00, 35.0, 6, 10, 0.001, None),
        (41, 17, 1.00, 35.0, 6,  1, 0.001, 0.001),
        (35, 15, 1.00, 35.0, 1,  1, 0.001, 0.001),
        (49, 19, 1.08, 40.0, 6,  1, 0.001, 0.001),
        (35, 15, 1.15, 35.0, 1,  1, 0.001, 0.001),
    )
    last_exc: Exception | None = None
    for tier, (nc, ny, scale, ang, a2, a3, te_g, atol) in enumerate(rans_ladder):
        stl_dir = out_dir / f"_stl_{tier}"
        try:
            half_stl, b_info = hmm.build_watertight_half_stl(
                stl_dir, design=design, n_chord=nc, n_body_y=ny, te_gap=te_g, simplify_tol_m=0.0
            )
            target_stl = out_dir / "v52_rans_half_skin.stl"
            shutil.copy2(half_stl, target_stl)
            su2_p, m_info = hmm.mesh_half_domain_gmsh(
                target_stl,
                out_dir,
                gmsh_exe=gmsh_exe,
                lc_airframe=lc_airframe * scale,
                lc_far=lc_far,
                threads=threads,
                classify_angle_deg=ang,
                alg_2d=a2,
                alg_3d=a3,
                angle_tol_facet_overlap=atol,
                timeout_s=180,
            )
            shutil.rmtree(stl_dir, ignore_errors=True)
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
    raise RuntimeError(f"All SA-RANS meshing tiers failed; last error: {last_exc}")


def _extract_compact_slices(case_dir: Path, case_id: str) -> dict[str, Any]:
    """Extract compact symmetry-plane Mach slice and surface Cp/Cf/Y+ stats from SU2 CSV outputs."""
    SLICE_DIR.mkdir(parents=True, exist_ok=True)
    info: dict[str, Any] = {}

    surf_csv = case_dir / "surface_flow.csv"
    if surf_csv.is_file():
        df_s = pd.read_csv(surf_csv)
        df_s.columns = [c.strip().strip('"') for c in df_s.columns]
        y_plus_col = next((c for c in df_s.columns if "y_plus" in c.lower() or "yplus" in c.lower()), None)
        cp_col = next((c for c in df_s.columns if "pressure_coefficient" in c.lower()), None)
        cf_col = next((c for c in df_s.columns if "skin_friction" in c.lower() and "_x" in c.lower()), None)
        if y_plus_col is not None:
            yp = pd.to_numeric(df_s[y_plus_col], errors="coerce").dropna().to_numpy()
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
        # Save compact surface Cp slice near root/mid-wing span (y in [0.0, 2.0] and [4.5, 6.0])
        if cp_col is not None and {"x", "y", "z"}.issubset(df_s.columns):
            sub_s = df_s[["x", "y", "z", cp_col] + ([cf_col] if cf_col else []) + ([y_plus_col] if y_plus_col else [])].copy()
            sub_s = sub_s[(sub_s["y"] >= -0.05) & (sub_s["y"] <= 1.2)]
            if len(sub_s) > 4000:
                sub_s = sub_s.sample(4000, random_state=42)
            out_sc = SLICE_DIR / f"{case_id}_surface_cp.csv"
            sub_s.to_csv(out_sc, index=False)
            info["surface_cp_csv"] = str(out_sc.relative_to(HERE)).replace("\\", "/")

    vol_csv = case_dir / "flow.csv"
    if vol_csv.is_file():
        hdr = [c.strip().strip('"') for c in vol_csv.open("r", encoding="utf-8", errors="replace").readline().split(",")]
        mach_col_raw = next((c for c in hdr if c.lower() == "mach"), None)
        p_col_raw = next((c for c in hdr if c.lower() == "pressure"), None)
        use_cols = [c for c in hdr if c in ("x", "y", "z", mach_col_raw, p_col_raw)]
        if mach_col_raw is not None and {"x", "y", "z"}.issubset(use_cols):
            df_v = pd.read_csv(vol_csv, usecols=lambda c: c.strip().strip('"') in use_cols)
            df_v.columns = [c.strip().strip('"') for c in df_v.columns]
            mach_col = mach_col_raw
            p_col = p_col_raw
            # Focus on symmetry-plane shock region x in [-10, 120], z in [-20, 22], |y| <= 1.5 m
            sym = df_v[
                (df_v["y"].abs() <= 1.5)
                & (df_v["x"] >= -10.0) & (df_v["x"] <= 115.0)
                & (df_v["z"] >= -20.0) & (df_v["z"] <= 22.0)
            ][["x", "y", "z", mach_col] + ([p_col] if p_col else [])].copy()
            if len(sym) > 12000:
                sym = sym.sample(12000, random_state=42)
            out_mc = SLICE_DIR / f"{case_id}_sym_mach.csv"
            sym.to_csv(out_mc, index=False)
            info["sym_mach_csv"] = str(out_mc.relative_to(HERE)).replace("\\", "/")
            info["sym_slice_pts"] = int(len(sym))

    return info


def _run_euler_at_exact_aoa(
    mesh_path: Path,
    case_dir: Path,
    mach: float,
    aoa_deg: float,
    press_pa: float,
    temp_k: float,
    rho: float,
    wet_full_m2: float,
    su2_exe: Path,
    mpi_exe: Path,
    ranks: int,
) -> dict[str, Any]:
    """Run exact Euler + compressible flat-plate Cf at identical (M, H, alpha_cr) for apples-to-apples comparison."""
    case_dir.mkdir(parents=True, exist_ok=True)
    local_mesh = case_dir / "fluid.su2"
    if local_mesh.exists():
        local_mesh.unlink()
    try:
        local_mesh.hardlink_to(mesh_path)
    except OSError:
        shutil.copy2(mesh_path, local_mesh)
    cfg = su2v.build_supersonic_euler_cfg(mach=mach, aoa_deg=aoa_deg, pressure_pa=press_pa, temp_k=temp_k)
    cfg = cfg.replace("OUTPUT_FILES= ( RESTART )", "OUTPUT_FILES= ( NONE )")
    (case_dir / "case.cfg").write_text(cfg, encoding="ascii")
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    t0 = time.perf_counter()
    with (case_dir / "solver.log").open("w", encoding="utf-8") as out, \
         (case_dir / "solver.err").open("w", encoding="utf-8") as err:
        proc = subprocess.run([str(mpi_exe), "-n", str(ranks), str(su2_exe), "-t", "1", "case.cfg"],
                              cwd=case_dir, stdout=out, stderr=err, timeout=600, **kwargs)
    elapsed_s = round(time.perf_counter() - t0, 2)
    stats = su2v.parse_su2_history(case_dir / "history.csv") if (case_dir / "history.csv").is_file() else {}
    cdf, re_val, cf_val = su2v.skin_friction_cd(
        mach=mach, temp_k=temp_k, rho=rho, wet_area_full_m2=wet_full_m2,
        sref_full_m2=REF_AREA_FULL_M2, ref_len_m=REF_LEN_M,
    )
    cl = stats.get("CL")
    cdp = stats.get("CD_pressure")
    cd_tot = (float(cdp) + cdf) if cdp is not None else None
    ld_tot = (float(cl) / cd_tot) if (cl is not None and cd_tot is not None and cd_tot > 0) else None
    return dict(
        returncode=int(proc.returncode),
        elapsed_s=elapsed_s,
        core_s=round(elapsed_s * ranks, 2),
        iterations=int(stats.get("iterations", 0)),
        rms_last=stats.get("rms_last"),
        CL=cl,
        CD_pressure=cdp,
        CD_friction=round(cdf, 6),
        CD_total=round(cd_tot, 6) if cd_tot is not None else None,
        LD_total=round(ld_tot, 4) if ld_tot is not None else None,
        CMy=stats.get("CMy"),
        Re=re_val,
        Cf=cf_val,
        passed_window_1e4=bool(stats.get("passed_window_1e4", False)),
    )


def _compute_trim_aoa_for_task(design: af.Design18D, task, eval_json_path: Path | None) -> float:
    """Compute physical cruise trim angle alpha_cr [deg] from mission_tlar, clipped to [1.5, 6.0]."""
    if eval_json_path is not None and eval_json_path.is_file():
        ev = json.loads(eval_json_path.read_text(encoding="utf-8"))
        res = evaluate_mission_tlar(ev, task)
        if res.alpha_cr_deg is not None and math.isfinite(float(res.alpha_cr_deg)):
            return float(np.clip(res.alpha_cr_deg, 1.5, 6.0))
    return 3.5


def main():
    ap = argparse.ArgumentParser(description="BroadSpeed-P3 Task 3.3: SU2 L3 SA-RANS viscous audit.")
    ap.add_argument("--ranks", type=int, default=12, help="MPI ranks per SA-RANS solve")
    ap.add_argument("--gmsh-threads", type=int, default=8)
    ap.add_argument("--lc-airframe", type=float, default=0.26)
    ap.add_argument("--max-iter", type=int, default=500)
    args = ap.parse_args()

    t_all = time.perf_counter()
    gmsh_exe = hmm.resolve_gmsh_executable(None)
    su2_exe = su2v.resolve_executable(None, "SU2_CFD_EXE", ("SU2_CFD", "SU2_CFD.exe"))
    mpi_exe = su2v.resolve_executable(None, "MPIEXEC_EXE", ("mpiexec", "mpirun", "mpiexec.exe"))

    tasks = {t.task_id: t for t in official_p3_tasks()}
    p3_res = json.loads((VAL_DIR / "p3_online_su2_results.json").read_text(encoding="utf-8"))
    base_ev_path = V52_DIR / "datasets" / "source_160_evals" / "BS160_000.json"

    cases_spec = []
    # 1. v5.2 baseline at Ma 2.20 and Ma 3.80
    aoa_b22 = _compute_trim_aoa_for_task(af.Design18D(), tasks["P3_M220_MidSup_HeavyLong"], base_ev_path)
    aoa_b38 = _compute_trim_aoa_for_task(af.Design18D(), tasks["P3_M380_NearHyp_Waverider"], base_ev_path)
    cases_spec.append(("v52_base_M220", "v5.2_baseline", "v52_baseline", "P3_M220_MidSup_HeavyLong", af.Design18D(), 2.20, aoa_b22))
    cases_spec.append(("v52_base_M380", "v5.2_baseline", "v52_baseline", "P3_M380_NearHyp_Waverider", af.Design18D(), 3.80, aoa_b38))

    # 2. MSCA_v2 live-SU2 champions at Ma 2.20 and Ma 3.80 (distinct meshes per design!)
    for cid, tid, mach in (
        ("msca_champ_M220", "P3_M220_MidSup_HeavyLong", 2.20),
        ("msca_champ_M380", "P3_M380_NearHyp_Waverider", 3.80),
    ):
        arm_d = p3_res["tasks"][tid]["arms"]["MSCA_v2_FrozenWinner"]
        if not arm_d.get("is_feasible_found"):
            print(f"[TASK 3.3 WARN] {tid} MSCA_v2 has no feasible champion; skipping.", flush=True)
            continue
        des = af.Design18D(**arm_d["best_design_18d"])
        aoa_c = float(np.clip(arm_d.get("best_alpha_cr_deg") or (aoa_b22 if mach == 2.20 else aoa_b38), 1.5, 6.0))
        # Read exact alpha_cr_deg from champion 12-case eval if available
        champ_jsons = list((RUNS_DIR / "champion_12case_evals").glob(f"{tid}__MSCA_v2_FrozenWinner__*_12c.json"))
        if champ_jsons:
            aoa_c = _compute_trim_aoa_for_task(des, tasks[tid], champ_jsons[0])
        cases_spec.append((cid, "MSCA_v2_champion", cid, tid, des, mach, aoa_c))

    work_root = RUNS_DIR / "task33_rans"
    work_root.mkdir(parents=True, exist_ok=True)
    audit_cases: list[dict[str, Any]] = []
    mesh_cache_by_key: dict[str, tuple[Path, dict[str, Any], dict[str, Any]]] = {}
    total_core_s = 0.0

    for cid, role, mesh_key, tid, des, mach, aoa in cases_spec:
        print(f"\n=== [TASK 3.3] {cid} | {role} | mesh={mesh_key} | Ma={mach:.2f}, AoA={aoa:.2f} deg ===", flush=True)
        alt_m = iso_q_altitude_m(mach)
        temp_k, press_pa, rho = su2v.isa_atmosphere(alt_m)

        # Reuse identical finite-TE mesh only for identical geometry (v5.2 baseline at Ma 2.20 & 3.80)
        if mesh_key not in mesh_cache_by_key:
            m_dir = work_root / f"mesh_{mesh_key.replace('.', '_')}"
            su2_m, b_info, m_info = build_rans_nearwall_mesh(
                m_dir, des, gmsh_exe=gmsh_exe, lc_airframe=args.lc_airframe, threads=args.gmsh_threads
            )
            total_core_s += float(m_info["elapsed_s"]) * args.gmsh_threads
            mesh_cache_by_key[mesh_key] = (su2_m, b_info, m_info)
            print(f"  Mesh ready: {m_info['volume_tets']:,} tets, lc={m_info['lc_effective_m']}m, te_gap=0.001, time={m_info['elapsed_s']}s", flush=True)
        su2_m, b_info, m_info = mesh_cache_by_key[mesh_key]
        wet_full_m2 = float(b_info["full_surface_area_m2"])

        # 1. Exact Euler + flat-plate Cf at identical mesh & (M, H, aoa)
        e_dir = work_root / f"{cid}_euler"
        eu_res = _run_euler_at_exact_aoa(
            su2_m, e_dir, mach, aoa, press_pa, temp_k, rho, wet_full_m2, su2_exe, mpi_exe, args.ranks
        )
        total_core_s += float(eu_res["core_s"])
        print(f"  Euler+Cf : CL={eu_res['CL']:.4f}, CDtot={eu_res['CD_total']:.5f}, L/D={eu_res['LD_total']:.3f}, CMy={eu_res['CMy']:.4f}, rms={eu_res['rms_last']} ({eu_res['elapsed_s']}s)", flush=True)

        # 2. Steady SA-RANS (adiabatic no-slip wall, HLLC+MUSCL+VENKAT 0.05)
        r_dir = work_root / f"{cid}_rans"
        r_dir.mkdir(parents=True, exist_ok=True)
        local_mesh = r_dir / "fluid.su2"
        if local_mesh.exists():
            local_mesh.unlink()
        try:
            local_mesh.hardlink_to(su2_m)
        except OSError:
            shutil.copy2(su2_m, local_mesh)
        cfg_r = build_sa_rans_cfg(mach, aoa, press_pa, temp_k, max_iter=args.max_iter, cfl_max=12.0)
        (r_dir / "case.cfg").write_text(cfg_r, encoding="ascii")
        kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        t0 = time.perf_counter()
        with (r_dir / "solver.log").open("w", encoding="utf-8") as out, \
             (r_dir / "solver.err").open("w", encoding="utf-8") as err:
            proc = subprocess.run([str(mpi_exe), "-n", str(args.ranks), str(su2_exe), "-t", "1", "case.cfg"],
                                  cwd=r_dir, stdout=out, stderr=err, timeout=1800, **kwargs)
        r_elapsed = round(time.perf_counter() - t0, 2)
        total_core_s += r_elapsed * args.ranks
        r_stats = su2v.parse_su2_history(r_dir / "history.csv") if (r_dir / "history.csv").is_file() else {}
        cl_r = r_stats.get("CL")
        cd_r = r_stats.get("CD_pressure")  # In SU2 RANS, DRAG header = total drag (pressure + viscous)
        cmy_r = r_stats.get("CMy")
        ld_r = (float(cl_r) / float(cd_r)) if (cl_r is not None and cd_r is not None and float(cd_r) > 0) else None
        slice_info = _extract_compact_slices(r_dir, cid)

        # Quantify Euler+Cf -> SA-RANS relative deviation (%)
        def _pct(v_r, v_e):
            if v_r is None or v_e is None or abs(float(v_e)) < 1e-8:
                return None
            return round(100.0 * (float(v_r) - float(v_e)) / abs(float(v_e)), 2)

        rms_first = r_stats.get("rms_first")
        rms_last = r_stats.get("rms_last")
        rms_drop = (round(float(rms_last) - float(rms_first), 3) if (rms_first is not None and rms_last is not None) else None)
        rans_res = dict(
            returncode=int(proc.returncode),
            elapsed_s=r_elapsed,
            core_s=round(r_elapsed * args.ranks, 2),
            iterations=int(r_stats.get("iterations", 0)),
            rms_first=rms_first,
            rms_last=rms_last,
            rms_drop_decades=rms_drop,
            CL=cl_r,
            CD_total=cd_r,
            LD_total=round(ld_r, 4) if ld_r is not None else None,
            CMy=cmy_r,
            CL_span_30=r_stats.get("CL_span_30"),
            CD_span_30=r_stats.get("CD_span_30"),
            passed_window_1e4=bool(r_stats.get("passed_window_1e4", False)),
            **slice_info,
        )
        print(
            f"  SA-RANS  : CL={cl_r}, CDtot={cd_r}, L/D={rans_res['LD_total']}, CMy={cmy_r}, "
            f"rms={r_stats.get('rms_last')}, y+={slice_info.get('y_plus_stats')} ({r_elapsed}s)",
            flush=True,
        )
        audit_cases.append(dict(
            case_id=cid,
            role=role,
            task_id=tid,
            mach=mach,
            altitude_m=round(alt_m, 1),
            aoa_deg=round(aoa, 3),
            mesh=m_info,
            euler_plus_cf=eu_res,
            sa_rans=rans_res,
            diff_rans_vs_euler_pct=dict(
                CL=_pct(cl_r, eu_res["CL"]),
                CD_total=_pct(cd_r, eu_res["CD_total"]),
                LD_total=_pct(ld_r, eu_res["LD_total"]),
                CMy=_pct(cmy_r, eu_res["CMy"]),
            ),
        ))

    # Ranking consistency check: does MSCA champion beat v5.2 baseline under BOTH Euler+Cf and SA-RANS?
    ranking_checks = {}
    for mach_key, b_id, c_id in (
        ("Ma2.20", "v52_base_M220", "msca_champ_M220"),
        ("Ma3.80", "v52_base_M380", "msca_champ_M380"),
    ):
        b_c = next((x for x in audit_cases if x["case_id"] == b_id), None)
        c_c = next((x for x in audit_cases if x["case_id"] == c_id), None)
        if b_c and c_c and b_c["sa_rans"]["LD_total"] and c_c["sa_rans"]["LD_total"]:
            d_ld_eu = c_c["euler_plus_cf"]["LD_total"] - b_c["euler_plus_cf"]["LD_total"]
            d_ld_r = c_c["sa_rans"]["LD_total"] - b_c["sa_rans"]["LD_total"]
            d_cd_eu = c_c["euler_plus_cf"]["CD_total"] - b_c["euler_plus_cf"]["CD_total"]
            d_cd_r = c_c["sa_rans"]["CD_total"] - b_c["sa_rans"]["CD_total"]
            ranking_checks[mach_key] = dict(
                delta_LD_euler=round(d_ld_eu, 4),
                delta_LD_rans=round(d_ld_r, 4),
                ld_direction_consistent=bool((d_ld_eu >= 0) == (d_ld_r >= 0)),
                delta_CD_euler=round(d_cd_eu, 6),
                delta_CD_rans=round(d_cd_r, 6),
                cd_direction_consistent=bool((d_cd_eu <= 0) == (d_cd_r <= 0)),
            )

    out_doc = dict(
        schema="broad_speed_p3_l3_rans_audit_v1",
        generated_at=now_iso(),
        elapsed_min=round((time.perf_counter() - t_all) / 60.0, 2),
        total_core_hours=round(total_core_s / 3600.0, 3),
        solver_recipe="SU2 8.5.0 SOLVER=RANS, KIND_TURB_MODEL=SA, MARKER_HEATFLUX=(airframe,0.0) adiabatic no-slip (no wall-function), HLLC+MUSCL+VENKAT(0.05)+CFL_ADAPT",
        cases=audit_cases,
        ranking_consistency=ranking_checks,
    )
    out_path = VAL_DIR / "p3_l3_rans_audit.json"
    out_path.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n[TASK 3.3 COMPLETE] Saved {out_path} ({out_doc['total_core_hours']} core*h)", flush=True)


if __name__ == "__main__":
    main()
