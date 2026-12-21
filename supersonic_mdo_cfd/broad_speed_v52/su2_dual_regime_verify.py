"""Dual-regime SU2 Euler verification & reusable config templates for the v5.2 half-model.

Verified SU2 8.5.0 recipes:
  1. Supersonic regime (Ma >= 1.2):
     SOLVER = EULER, HLLC + MUSCL + VENKATAKRISHNAN(0.25) + CFL_ADAPT
  2. Low-speed / subsonic takeoff-approach regime (Ma <= 0.35):
     SOLVER = INC_EULER, FDS + MUSCL + INC_NONDIM = INITIAL_VALUES + GREEN_GAUSS + VENKAT(0.50) + CFL_ADAPT
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import time

import numpy as np


def resolve_executable(explicit: str | None, env_var: str, candidates: tuple[str, ...]) -> Path:
    for cand in (explicit, os.environ.get(env_var), *(shutil.which(c) for c in candidates)):
        if cand and Path(cand).is_file():
            return Path(cand)
    raise FileNotFoundError(
        f"Executable not found for {candidates}. Pass CLI flag, set {env_var}, or add to PATH."
    )


def isa_atmosphere(altitude_m: float) -> tuple[float, float, float]:
    """Standard ISA (0-32 km) returning (temperature_K, pressure_Pa, density_kg_m3)."""
    g0, R = 9.80665, 287.058
    h = float(altitude_m)
    if h <= 11000.0:
        T = 288.15 - 0.0065 * h
        p = 101325.0 * (T / 288.15) ** (g0 / (0.0065 * R))
    elif h <= 20000.0:
        T = 216.65
        p = 22632.06 * math.exp(-g0 * (h - 11000.0) / (R * T))
    else:
        T = 216.65 + 0.001 * (h - 20000.0)
        p = 5474.889 * (T / 216.65) ** (-g0 / (0.001 * R))
    return T, p, p / (R * T)


def skin_friction_cd(
    mach: float,
    temp_k: float,
    rho: float,
    wet_area_full_m2: float,
    sref_full_m2: float = 1200.0,
    ref_len_m: float = 34.80,
    form_factor: float = 1.05,
) -> tuple[float, float, float]:
    """Compressible turbulent flat-plate skin friction (Prandtl-Schlichting + compressibility factor)."""
    mu = 1.458e-6 * temp_k**1.5 / (temp_k + 110.4)
    speed = mach * math.sqrt(1.4 * 287.058 * temp_k)
    re = max(rho * speed * ref_len_m / mu, 1e5)
    cf = 0.455 / (math.log10(re) ** 2.58 * (1.0 + 0.144 * mach**2) ** 0.65)
    return cf * form_factor * wet_area_full_m2 / sref_full_m2, re, cf


def build_supersonic_euler_cfg(
    mach: float,
    aoa_deg: float,
    pressure_pa: float,
    temp_k: float,
    ref_area_half_m2: float = 600.0,
    ref_len_m: float = 34.80,
    ref_mom_x_m: float = 44.816,
    max_iter: int = 600,
    mesh_filename: str = "fluid.su2",
) -> str:
    return f"""
SOLVER= EULER
MATH_PROBLEM= DIRECT
SYSTEM_MEASUREMENTS= SI
MACH_NUMBER= {mach:.4f}
AOA= {aoa_deg:.4f}
SIDESLIP_ANGLE= 0.0
FREESTREAM_PRESSURE= {pressure_pa:.4f}
FREESTREAM_TEMPERATURE= {temp_k:.4f}
REF_ORIGIN_MOMENT_X= {ref_mom_x_m:.4f}
REF_ORIGIN_MOMENT_Y= 0.0
REF_ORIGIN_MOMENT_Z= 0.0
REF_LENGTH= {ref_len_m:.4f}
REF_AREA= {ref_area_half_m2:.4f}
MARKER_EULER= ( airframe )
MARKER_SYM= ( symmetry )
MARKER_FAR= ( farfield )
MARKER_MONITORING= ( airframe )
MARKER_PLOTTING= ( airframe )
NUM_METHOD_GRAD= WEIGHTED_LEAST_SQUARES
CFL_NUMBER= 1.5
CFL_ADAPT= YES
CFL_ADAPT_PARAM= ( 0.3, 1.3, 0.5, 25.0 )
ITER= {max_iter}
CONV_NUM_METHOD_FLOW= HLLC
MUSCL_FLOW= YES
SLOPE_LIMITER_FLOW= VENKATAKRISHNAN
VENKAT_LIMITER_COEFF= 0.25
TIME_DISCRE_FLOW= EULER_IMPLICIT
LINEAR_SOLVER= FGMRES
LINEAR_SOLVER_PREC= ILU
LINEAR_SOLVER_ITER= 10
LINEAR_SOLVER_ERROR= 1E-5
CONV_RESIDUAL_MINVAL= -9
REF_DIMENSIONALIZATION= FREESTREAM_VEL_EQ_ONE
MESH_FILENAME= {mesh_filename}
MESH_FORMAT= SU2
CONV_FILENAME= history
TABULAR_FORMAT= CSV
OUTPUT_FILES= ( RESTART )
HISTORY_OUTPUT= ( ITER, RMS_RES, AERO_COEFF )
SCREEN_OUTPUT= ( INNER_ITER, RMS_DENSITY, LIFT, DRAG, MOMENT_Y, CFL_NUMBER )
SCREEN_WRT_FREQ_INNER= 25
""".strip() + "\n"


def build_lowspeed_inc_euler_cfg(
    mach: float,
    aoa_deg: float,
    rho: float = 1.225,
    temp_k: float = 288.15,
    ref_area_half_m2: float = 600.0,
    ref_len_m: float = 34.80,
    ref_mom_x_m: float = 44.816,
    max_iter: int = 800,
    mesh_filename: str = "fluid.su2",
) -> str:
    v_inf = mach * math.sqrt(1.4 * 287.058 * temp_k)
    vx = v_inf * math.cos(math.radians(aoa_deg))
    vz = v_inf * math.sin(math.radians(aoa_deg))
    return f"""
SOLVER= INC_EULER
MATH_PROBLEM= DIRECT
SYSTEM_MEASUREMENTS= SI
INC_DENSITY_MODEL= CONSTANT
INC_DENSITY_INIT= {rho:.6f}
INC_VELOCITY_INIT= ( {vx:.6f}, 0.0, {vz:.6f} )
INC_NONDIM= INITIAL_VALUES
AOA= {aoa_deg:.4f}
SIDESLIP_ANGLE= 0.0
REF_ORIGIN_MOMENT_X= {ref_mom_x_m:.4f}
REF_ORIGIN_MOMENT_Y= 0.0
REF_ORIGIN_MOMENT_Z= 0.0
REF_LENGTH= {ref_len_m:.4f}
REF_AREA= {ref_area_half_m2:.4f}
MARKER_EULER= ( airframe )
MARKER_SYM= ( symmetry )
MARKER_FAR= ( farfield )
MARKER_MONITORING= ( airframe )
MARKER_PLOTTING= ( airframe )
NUM_METHOD_GRAD= GREEN_GAUSS
CFL_NUMBER= 1.5
CFL_ADAPT= YES
CFL_ADAPT_PARAM= ( 0.3, 1.3, 0.5, 30.0 )
ITER= {max_iter}
CONV_NUM_METHOD_FLOW= FDS
MUSCL_FLOW= YES
SLOPE_LIMITER_FLOW= VENKATAKRISHNAN
VENKAT_LIMITER_COEFF= 0.50
TIME_DISCRE_FLOW= EULER_IMPLICIT
LINEAR_SOLVER= FGMRES
LINEAR_SOLVER_PREC= ILU
LINEAR_SOLVER_ITER= 15
LINEAR_SOLVER_ERROR= 1E-5
CONV_RESIDUAL_MINVAL= -9
MESH_FILENAME= {mesh_filename}
MESH_FORMAT= SU2
CONV_FILENAME= history
TABULAR_FORMAT= CSV
OUTPUT_FILES= ( RESTART )
HISTORY_OUTPUT= ( ITER, RMS_RES, AERO_COEFF )
SCREEN_OUTPUT= ( INNER_ITER, RMS_PRESSURE, LIFT, DRAG, MOMENT_Y, CFL_NUMBER )
SCREEN_WRT_FREQ_INNER= 25
""".strip() + "\n"


def parse_su2_history(hist_path: Path) -> dict:
    rows = []
    with hist_path.open("r", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            rows.append({k.strip().strip('"'): v.strip() for k, v in row.items() if k is not None})
    if not rows:
        return {}

    def col(candidates):
        for c in candidates:
            if c in rows[-1]:
                return np.array([float(r[c]) for r in rows], dtype=float)
        raise KeyError(f"None of {candidates} in {list(rows[-1].keys())}")

    cl = col(["CL", "Lift"])
    cd = col(["CD", "Drag"])
    cmy = col(["CMy", "CM_y", "Moment_y"])
    csf = col(["CSF", "Sideforce"]) if any(k in rows[-1] for k in ("CSF", "Sideforce")) else np.zeros_like(cl)
    rms = None
    for rk in ("rms[Rho]", "rms[P]", "RMS_DENSITY", "RMS_PRESSURE"):
        if rk in rows[-1]:
            rms = np.array([float(r[rk]) for r in rows], dtype=float)
            break

    w = min(30, len(cl))
    cl_avg, cd_avg, cmy_avg = float(np.mean(cl[-w:])), float(np.mean(cd[-w:])), float(np.mean(cmy[-w:]))
    cl_span, cd_span, cmy_span = float(np.ptp(cl[-w:])), float(np.ptp(cd[-w:])), float(np.ptp(cmy[-w:]))
    passed = (cl_span <= 1e-4) and (cd_span <= 1e-4) and (cmy_span <= 1e-4) and (cd_avg > 0)
    return dict(
        iterations=len(rows),
        CL=cl_avg, CD_pressure=cd_avg, CMy=cmy_avg, CSF=float(np.mean(csf[-w:])),
        CL_span_30=cl_span, CD_span_30=cd_span, CMy_span_30=cmy_span,
        rms_first=float(rms[0]) if rms is not None else None,
        rms_last=float(rms[-1]) if rms is not None else None,
        passed_window_1e4=passed,
        history_cl=cl.tolist(),
        history_cd=cd.tolist(),
        history_cmy=cmy.tolist(),
        history_rms=rms.tolist() if rms is not None else [],
    )


def run_su2_case(
    case_dir: Path,
    cfg_text: str,
    mesh_path: Path,
    su2_exe: Path,
    mpi_exe: Path | None = None,
    ranks: int = 8,
) -> dict:
    case_dir.mkdir(parents=True, exist_ok=True)
    local_mesh = case_dir / "fluid.su2"
    if local_mesh.exists():
        local_mesh.unlink()
    try:
        local_mesh.hardlink_to(mesh_path)
    except OSError:
        shutil.copy2(mesh_path, local_mesh)
    (case_dir / "case.cfg").write_text(cfg_text, encoding="ascii")

    if mpi_exe is not None and ranks > 1:
        cmd = [str(mpi_exe), "-n", str(ranks), str(su2_exe), "-t", "1", "case.cfg"]
    else:
        cmd = [str(su2_exe), "case.cfg"]

    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    t0 = time.time()
    with (case_dir / "solver.log").open("w", encoding="utf-8") as out, \
         (case_dir / "solver.err").open("w", encoding="utf-8") as err:
        proc = subprocess.run(cmd, cwd=case_dir, stdout=out, stderr=err, **kwargs)
    elapsed = round(time.time() - t0, 2)
    hist = case_dir / "history.csv"
    stats = parse_su2_history(hist) if hist.exists() else {}
    return dict(name=case_dir.name, returncode=proc.returncode, elapsed_s=elapsed, **stats)


def main():
    ap = argparse.ArgumentParser(description="Run verified Ma 3.5 & Ma 0.25 SU2 Euler tests on v5.2 half-model")
    ap.add_argument("--mesh", type=Path, required=True, help="Path to fluid.su2")
    ap.add_argument("--out-dir", type=Path, default=Path("v52_su2_verify"))
    ap.add_argument("--su2", type=str, default=None, help="Path to SU2_CFD executable (or SU2_CFD_EXE)")
    ap.add_argument("--mpiexec", type=str, default=None, help="Path to mpiexec/mpirun (or MPIEXEC_EXE)")
    ap.add_argument("--ranks", type=int, default=8)
    ap.add_argument("--no-mpi", action="store_true")
    ap.add_argument("--wet-area-full", type=float, default=4502.10, help="Full wetted area (m^2) for skin-friction est")
    args = ap.parse_args()

    su2_exe = resolve_executable(args.su2, "SU2_CFD_EXE", ("SU2_CFD", "SU2_CFD.exe"))
    mpi_exe = None
    if not args.no_mpi and args.ranks > 1:
        mpi_exe = resolve_executable(args.mpiexec, "MPIEXEC_EXE", ("mpiexec", "mpirun", "mpiexec.exe"))

    t1, p1, rho1 = isa_atmosphere(24300.0)
    cfg1 = build_supersonic_euler_cfg(mach=3.5, aoa_deg=4.0, pressure_pa=p1, temp_k=t1)
    res1 = run_su2_case(args.out_dir / "case1_ma35_a4p0_h24p3", cfg1, args.mesh, su2_exe, mpi_exe, args.ranks)
    if res1.get("CD_pressure"):
        cdf1, re1, _ = skin_friction_cd(3.5, t1, rho1, args.wet_area_full)
        res1.update(
            CD_friction_est=cdf1,
            CD_total_est=res1["CD_pressure"] + cdf1,
            LD_pressure=res1["CL"] / res1["CD_pressure"],
            LD_total_est=res1["CL"] / (res1["CD_pressure"] + cdf1),
            Re=re1,
        )

    cfg2 = build_lowspeed_inc_euler_cfg(mach=0.25, aoa_deg=6.0)
    res2 = run_su2_case(args.out_dir / "case2_ma025_a6p0_sl", cfg2, args.mesh, su2_exe, mpi_exe, args.ranks)
    if res2.get("CD_pressure"):
        cdf2, re2, _ = skin_friction_cd(0.25, 288.15, 1.225, args.wet_area_full)
        res2.update(
            CD_friction_est=cdf2,
            CD_total_est=res2["CD_pressure"] + cdf2,
            LD_pressure=res2["CL"] / res2["CD_pressure"],
            LD_total_est=res2["CL"] / (res2["CD_pressure"] + cdf2),
            Re=re2,
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "cfd_results.json").write_text(json.dumps({"cases": [res1, res2]}, indent=2), encoding="utf-8")
    for r in (res1, res2):
        print(json.dumps({k: v for k, v in r.items() if not k.startswith("history_")}, indent=2))


if __name__ == "__main__":
    main()
