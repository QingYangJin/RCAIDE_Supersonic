"""Broad-speed half-model SU2 8.5.0 automated evaluator with mesh reuse, warm-start,
transonic automatic fallback, compressible skin-friction closure, disk cache, and full compute ledger.

Strictly separates status codes:
  - OK
  - L0_FAIL
  - MESH_FAIL
  - CFD_DIVERGED
  - CFD_UNCONVERGED

Zero hardcoded filesystem paths: resolves executables via explicit arguments, environment variables
(GMSH_EXE, SU2_CFD_EXE, MPIEXEC_EXE), or system PATH.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

import numpy as np

PKG_PARENT = Path(__file__).resolve().parent.parent.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52 import half_model_mesh as hmm
from broad_speed_v52 import su2_dual_regime_verify as su2v
from broad_speed_v52.evaluator.l0_gate import (
    L0Report,
    REF_AREA_FULL_M2,
    REF_AREA_HALF_M2,
    REF_LEN_M,
    REF_MOM_X_M,
    evaluate_l0_gate,
)

# Iso-dynamic-pressure (q_cr ~ 25 kPa) Mach/Altitude/AoA schedules from Issue #32
# Task 1.1: 5 Machs x 2 AoAs = 10 cases
GRID_INDEP_MACH_GRID: tuple[dict[str, Any], ...] = (
    {"mach": 0.25, "altitude_m": 0.0,     "aoas_deg": (6.0, 10.0), "regime": "lowspeed"},
    {"mach": 1.25, "altitude_m": 10500.0, "aoas_deg": (2.0, 5.0),  "regime": "supersonic"},
    {"mach": 2.00, "altitude_m": 16500.0, "aoas_deg": (2.0, 5.0),  "regime": "supersonic"},
    {"mach": 3.00, "altitude_m": 22000.0, "aoas_deg": (2.0, 5.0),  "regime": "supersonic"},
    {"mach": 4.00, "altitude_m": 26200.0, "aoas_deg": (2.0, 5.0),  "regime": "supersonic"},
)

# Task 1.3: 6 Machs x 2 AoAs = 12 cases (160 designs x 12 = 1,920 steady half-model SU2 runs)
BROAD_SPEED_MACH_GRID: tuple[dict[str, Any], ...] = (
    {"mach": 0.25, "altitude_m": 0.0,     "aoas_deg": (6.0, 10.0), "regime": "lowspeed"},
    {"mach": 1.25, "altitude_m": 10980.0, "aoas_deg": (2.0, 5.0),  "regime": "supersonic"},
    {"mach": 1.60, "altitude_m": 14120.0, "aoas_deg": (2.0, 5.0),  "regime": "supersonic"},
    {"mach": 2.20, "altitude_m": 18140.0, "aoas_deg": (2.0, 5.0),  "regime": "supersonic"},
    {"mach": 3.00, "altitude_m": 22100.0, "aoas_deg": (2.0, 5.0),  "regime": "supersonic"},
    {"mach": 3.80, "altitude_m": 25200.0, "aoas_deg": (2.0, 5.0),  "regime": "supersonic"},
)

_LEDGER_LOCK = threading.Lock()


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def canonical_design_key(design: af.Design18D) -> str:
    vec = design.to_vector()
    sig = "broad_speed_v52|" + ",".join(f"{v:.8f}" for v in vec)
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:20]


def build_transonic_fallback_cfg(
    mach: float,
    aoa_deg: float,
    pressure_pa: float,
    temp_k: float,
    ref_area_half_m2: float = REF_AREA_HALF_M2,
    ref_len_m: float = REF_LEN_M,
    ref_mom_x_m: float = REF_MOM_X_M,
    max_iter: int = 900,
    mesh_filename: str = "fluid.su2",
    restart_sol: bool = False,
) -> str:
    """Issue #32 Task 1.1 transonic fallback: ROE + VENKATAKRISHNAN(0.10) + CFL_MAX=15."""
    restart_block = "RESTART_SOL= YES\nSOLUTION_FILENAME= solution_flow.dat\n" if restart_sol else "RESTART_SOL= NO\n"
    return f"""
SOLVER= EULER
MATH_PROBLEM= DIRECT
SYSTEM_MEASUREMENTS= SI
{restart_block.strip()}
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
CFL_NUMBER= 1.0
CFL_ADAPT= YES
CFL_ADAPT_PARAM= ( 0.25, 1.2, 0.3, 15.0 )
ITER= {max_iter}
CONV_NUM_METHOD_FLOW= ROE
MUSCL_FLOW= YES
SLOPE_LIMITER_FLOW= VENKATAKRISHNAN
VENKAT_LIMITER_COEFF= 0.10
TIME_DISCRE_FLOW= EULER_IMPLICIT
LINEAR_SOLVER= FGMRES
LINEAR_SOLVER_PREC= ILU
LINEAR_SOLVER_ITER= 15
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


def _inject_restart(cfg_text: str, restart_sol: bool, regime: str = "supersonic") -> str:
    """Ensure explicit RESTART_FILENAME, optional strict Cauchy force convergence, and RESTART_SOL warm-start."""
    out = cfg_text
    if "RESTART_FILENAME=" not in out:
        out = out.replace("OUTPUT_FILES= ( RESTART )", "OUTPUT_FILES= ( RESTART )\nRESTART_FILENAME= restart_flow.dat")
    if regime == "supersonic" and "CONV_FIELD=" not in out:
        start_it = 45 if restart_sol else 90
        cauchy_block = (
            "CONV_FIELD= ( LIFT, DRAG )\n"
            "CONV_CAUCHY_ELEMS= 40\n"
            "CONV_CAUCHY_EPS= 5E-6\n"
            f"CONV_STARTITER= {start_it}\n"
            "CONV_RESIDUAL_MINVAL= -9"
        )
        out = out.replace("CONV_RESIDUAL_MINVAL= -9", cauchy_block)
    if not restart_sol:
        return out
    # Warm-started run starts at higher initial CFL (5.0 vs 1.5) since flowfield is already close to steady state
    out = out.replace("CFL_NUMBER= 1.5", "CFL_NUMBER= 5.0")
    out = out.replace("CFL_NUMBER= 1.0", "CFL_NUMBER= 3.0")
    if "RESTART_SOL=" in out:
        return out
    return "RESTART_SOL= YES\nSOLUTION_FILENAME= solution_flow.dat\n" + out


def classify_su2_outcome(stats: dict[str, Any], returncode: int, timed_out: bool = False) -> str:
    """Strictly separate CFD_DIVERGED / CFD_UNCONVERGED / OK (never mix with physical infeasibility)."""
    if timed_out or returncode != 0 or not stats:
        return "CFD_DIVERGED"
    cl = stats.get("CL")
    cd = stats.get("CD_pressure")
    cmy = stats.get("CMy")
    if any(v is None or not math.isfinite(float(v)) for v in (cl, cd, cmy)):
        return "CFD_DIVERGED"
    if float(cd) <= 0.0 or abs(float(cl)) > 10.0 or float(cd) > 5.0:
        return "CFD_DIVERGED"
    rms_last = stats.get("rms_last")
    if rms_last is not None and (not math.isfinite(float(rms_last)) or float(rms_last) > 2.0):
        return "CFD_DIVERGED"
    if bool(stats.get("passed_window_1e4", False)):
        return "OK"
    return "CFD_UNCONVERGED"


def compute_mach_derivatives(
    case_lo: dict[str, Any],
    case_hi: dict[str, Any],
    ref_len_m: float = REF_LEN_M,
    ref_mom_x_m: float = REF_MOM_X_M,
) -> dict[str, Any]:
    """Compute aerodynamic derivatives & drag polar parameters from two converged AoA points at fixed Mach."""
    if case_lo.get("status") != "OK" or case_hi.get("status") != "OK":
        return {"valid": False}
    a1, a2 = float(case_lo["aoa_deg"]), float(case_hi["aoa_deg"])
    da = a2 - a1
    if abs(da) < 1e-6:
        return {"valid": False}

    cl1, cl2 = float(case_lo["CL"]), float(case_hi["CL"])
    cd1, cd2 = float(case_lo["CD_total"]), float(case_hi["CD_total"])
    cdp1, cdp2 = float(case_lo["CD_pressure"]), float(case_hi["CD_pressure"])
    cm1, cm2 = float(case_lo["CMy"]), float(case_hi["CMy"])

    cl_alpha = (cl2 - cl1) / da
    cmy_alpha = (cm2 - cm1) / da
    dcl = cl2 - cl1
    dcmy_dcl = (cm2 - cm1) / dcl if abs(dcl) > 1e-6 else math.nan
    x_ac_m = ref_mom_x_m - ref_len_m * dcmy_dcl if math.isfinite(dcmy_dcl) else math.nan

    # Parabolic polar fit CD_tot(CL) = CD0 + k * CL^2 through the two AoA points
    dcl2 = cl2 * cl2 - cl1 * cl1
    if abs(dcl2) > 1e-6:
        k_ind = (cd2 - cd1) / dcl2
        if k_ind < 0.0:
            k_ind = 0.0
            cd0 = 0.5 * (cd1 + cd2)
        else:
            cd0 = max(1e-4, cd1 - k_ind * cl1 * cl1)
        k_p = max(0.0, (cdp2 - cdp1) / dcl2)
        cd0_p = max(1e-4, cdp1 - k_p * cl1 * cl1)
    else:
        k_ind = 0.0
        cd0 = min(cd1, cd2)
        k_p = 0.0
        cd0_p = min(cdp1, cdp2)

    cl0 = cl1 - cl_alpha * a1
    cmy0 = cm1 - cmy_alpha * a1
    ld_max_est = float(0.5 / math.sqrt(max(cd0 * k_ind, 1e-9))) if k_ind > 1e-6 else max(
        float(case_lo.get("LD_total", 0.0)), float(case_hi.get("LD_total", 0.0))
    )

    return dict(
        valid=True,
        CL0=float(cl0),
        CL_alpha_per_deg=float(cl_alpha),
        CMy0=float(cmy0),
        CMy_alpha_per_deg=float(cmy_alpha),
        dCMy_dCL=float(dcmy_dcl) if math.isfinite(dcmy_dcl) else None,
        x_ac_m=float(x_ac_m) if math.isfinite(x_ac_m) else None,
        CD0_total=float(cd0),
        k_induced_total=float(k_ind),
        CD0_pressure=float(cd0_p),
        k_induced_pressure=float(k_p),
        LD_max_polar_est=float(ld_max_est),
    )


class SU2BroadSpeedRunner:
    """Reusable, crash-resumable, cached half-model Gmsh + SU2 8.5.0 scheduler."""

    def __init__(
        self,
        cache_dir: Path,
        work_dir: Path,
        ledger_path: Path | None = None,
        gmsh_exe: str | Path | None = None,
        su2_exe: str | Path | None = None,
        mpi_exe: str | Path | None = None,
        ranks: int = 4,
        gmsh_threads: int = 4,
        lc_airframe: float = 0.45,
        lc_far: float = 45.0,
        use_warm_start: bool = True,
        timeout_s: int = 600,
        keep_mesh_artifacts: bool = False,
    ):
        self.cache_dir = Path(cache_dir)
        self.work_dir = Path(work_dir)
        self.ledger_path = Path(ledger_path) if ledger_path is not None else (self.cache_dir / "su2_ledger.jsonl")
        self.gmsh_exe = Path(gmsh_exe) if gmsh_exe is not None else None
        self.su2_exe = Path(su2_exe) if su2_exe is not None else None
        self.mpi_exe = Path(mpi_exe) if mpi_exe is not None else None
        self.ranks = int(ranks)
        self.gmsh_threads = int(gmsh_threads)
        self.lc_airframe = float(lc_airframe)
        self.lc_far = float(lc_far)
        self.use_warm_start = bool(use_warm_start)
        self.timeout_s = int(timeout_s)
        self.keep_mesh_artifacts = bool(keep_mesh_artifacts)

    def _resolve_bins(self) -> tuple[Path, Path, Path | None]:
        gmsh_p = hmm.resolve_gmsh_executable(str(self.gmsh_exe) if self.gmsh_exe else None)
        su2_p = su2v.resolve_executable(
            str(self.su2_exe) if self.su2_exe else None, "SU2_CFD_EXE", ("SU2_CFD", "SU2_CFD.exe")
        )
        mpi_p = None
        if self.ranks > 1:
            mpi_p = su2v.resolve_executable(
                str(self.mpi_exe) if self.mpi_exe else None, "MPIEXEC_EXE", ("mpiexec", "mpirun", "mpiexec.exe")
            )
        return gmsh_p, su2_p, mpi_p

    def _append_ledger(self, record: dict[str, Any]) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with _LEDGER_LOCK:
            with self.ledger_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _case_cache_path(self, design_key: str, mach: float, aoa_deg: float) -> Path:
        lc_tag = f"lc{int(round(self.lc_airframe * 100)):03d}"
        m_tag = f"m{int(round(mach * 100)):03d}_a{int(round(aoa_deg * 10)):03d}"
        return self.cache_dir / lc_tag / design_key / f"{m_tag}.json"

    def _run_one_su2(
        self,
        case_dir: Path,
        cfg_text: str,
        mesh_path: Path,
        su2_exe: Path,
        mpi_exe: Path | None,
        restart_from: Path | None = None,
    ) -> dict[str, Any]:
        case_dir.mkdir(parents=True, exist_ok=True)
        local_mesh = case_dir / "fluid.su2"
        if local_mesh.exists():
            local_mesh.unlink()
        try:
            local_mesh.hardlink_to(mesh_path)
        except OSError:
            shutil.copy2(mesh_path, local_mesh)

        if restart_from is not None and restart_from.is_file():
            sol_path = case_dir / "solution_flow.dat"
            if sol_path.exists():
                sol_path.unlink()
            try:
                sol_path.hardlink_to(restart_from)
            except OSError:
                shutil.copy2(restart_from, sol_path)

        (case_dir / "case.cfg").write_text(cfg_text, encoding="ascii")
        if mpi_exe is not None and self.ranks > 1:
            cmd = [str(mpi_exe), "-n", str(self.ranks), str(su2_exe), "-t", "1", "case.cfg"]
        else:
            cmd = [str(su2_exe), "-t", "1", "case.cfg"]

        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        t0 = time.perf_counter()
        timed_out = False
        rc = -9
        try:
            with (case_dir / "solver.log").open("w", encoding="utf-8") as out, \
                 (case_dir / "solver.err").open("w", encoding="utf-8") as err:
                proc = subprocess.run(cmd, cwd=case_dir, stdout=out, stderr=err, timeout=self.timeout_s, **kwargs)
                rc = int(proc.returncode)
        except subprocess.TimeoutExpired:
            timed_out = True
            rc = -9
        elapsed = round(time.perf_counter() - t0, 3)

        hist = case_dir / "history.csv"
        stats = su2v.parse_su2_history(hist) if hist.exists() else {}
        status = classify_su2_outcome(stats, rc, timed_out=timed_out)
        # Keep summary lightweight (full histories stored separately if requested)
        hist_tail = {
            "rms_first": stats.get("rms_first"),
            "rms_last": stats.get("rms_last"),
            "CL_span_30": stats.get("CL_span_30"),
            "CD_span_30": stats.get("CD_span_30"),
            "CMy_span_30": stats.get("CMy_span_30"),
        }
        rs_found = None
        for rname in ("restart_flow.dat", "restart.dat"):
            if (case_dir / rname).is_file():
                rs_found = str(case_dir / rname)
                break
        return dict(
            status=status,
            returncode=rc,
            timed_out=timed_out,
            elapsed_s=elapsed,
            core_s=round(elapsed * self.ranks, 3),
            iterations=int(stats.get("iterations", 0)),
            CL=stats.get("CL"),
            CD_pressure=stats.get("CD_pressure"),
            CMy=stats.get("CMy"),
            CSF=stats.get("CSF"),
            passed_window_1e4=bool(stats.get("passed_window_1e4", False)),
            restart_file=rs_found,
            **hist_tail,
        )

    def evaluate_design(
        self,
        design: af.Design18D,
        design_id: str = "design",
        mach_grid: tuple[dict[str, Any], ...] = BROAD_SPEED_MACH_GRID,
        skip_l0_if_passed: L0Report | None = None,
        save_histories: bool = False,
    ) -> dict[str, Any]:
        """Run L0 -> single half-model mesh -> multi-Mach/AoA SU2 sweep for one Design18D."""
        t_start = time.perf_counter()
        dkey = canonical_design_key(design)

        l0 = skip_l0_if_passed if skip_l0_if_passed is not None else evaluate_l0_gate(design)
        if not l0.passed:
            out = dict(
                schema="broad_speed_v52_eval_v1",
                generated_at=now_iso(),
                design_id=design_id,
                design_key=dkey,
                lc_airframe=self.lc_airframe,
                status="L0_FAIL",
                n_cases_total=0,
                n_cases_ok=0,
                l0=l0.to_dict(),
                mesh=None,
                cases=[],
                mach_derivatives={},
                timing=dict(
                    l0_s=l0.elapsed_s, boolean_s=0.0, gmsh_s=0.0, gmsh_core_s=0.0,
                    su2_wall_s=0.0, su2_core_s=0.0, total_wall_s=round(time.perf_counter() - t_start, 3),
                    cache_hits=0, new_su2_runs=0,
                ),
            )
            self._append_ledger({"ts": now_iso(), "design_id": design_id, "design_key": dkey, "status": "L0_FAIL", "l0_s": l0.elapsed_s})
            return out

        # Check if ALL requested (mach, aoa) cases are already cached
        needed_cases: list[tuple[dict[str, Any], float, Path]] = []
        cached_results: dict[tuple[float, float], dict[str, Any]] = {}
        for mspec in mach_grid:
            for aoa in mspec["aoas_deg"]:
                cpath = self._case_cache_path(dkey, mspec["mach"], aoa)
                if cpath.is_file():
                    cached_results[(float(mspec["mach"]), float(aoa))] = json.loads(cpath.read_text(encoding="utf-8"))
                else:
                    needed_cases.append((mspec, float(aoa), cpath))

        mesh_info = None
        bool_info = None
        boolean_s = 0.0
        gmsh_s = 0.0
        design_work = self.work_dir / f"{design_id}_{dkey}_lc{int(round(self.lc_airframe * 100)):03d}"
        mesh_meta_cache = self.cache_dir / f"lc{int(round(self.lc_airframe * 100)):03d}" / dkey / "mesh_meta.json"
        su2_mesh_path = design_work / "fluid.su2"

        if not needed_cases and mesh_meta_cache.is_file():
            mmeta = json.loads(mesh_meta_cache.read_text(encoding="utf-8"))
            bool_info = mmeta.get("boolean")
            mesh_info = mmeta.get("mesh")
        elif needed_cases:
            gmsh_exe, su2_exe, mpi_exe = self._resolve_bins()
            try:
                su2_mesh_path, bool_info, mesh_info = hmm.build_and_mesh_half_model_robust(
                    design_work,
                    design=design,
                    gmsh_exe=gmsh_exe,
                    lc_airframe=self.lc_airframe,
                    lc_far=self.lc_far,
                    threads=self.gmsh_threads,
                )
                boolean_s = float(bool_info["elapsed_s"])
                gmsh_s = float(mesh_info["elapsed_s"])
                mesh_meta_cache.parent.mkdir(parents=True, exist_ok=True)
                mesh_meta_cache.write_text(
                    json.dumps({"boolean": bool_info, "mesh": mesh_info}, indent=2), encoding="utf-8"
                )
            except Exception as exc:
                err_out = dict(
                    schema="broad_speed_v52_eval_v1",
                    generated_at=now_iso(),
                    design_id=design_id,
                    design_key=dkey,
                    lc_airframe=self.lc_airframe,
                    status="MESH_FAIL",
                    n_cases_total=0,
                    n_cases_ok=0,
                    mesh_error=f"{type(exc).__name__}: {exc}",
                    l0=l0.to_dict(),
                    mesh=None,
                    cases=[],
                    mach_derivatives={},
                    timing=dict(
                        l0_s=l0.elapsed_s, boolean_s=boolean_s, gmsh_s=gmsh_s,
                        gmsh_core_s=round(gmsh_s * self.gmsh_threads, 3),
                        su2_wall_s=0.0, su2_core_s=0.0, total_wall_s=round(time.perf_counter() - t_start, 3),
                        cache_hits=len(cached_results), new_su2_runs=0,
                    ),
                )
                self._append_ledger({
                    "ts": now_iso(), "design_id": design_id, "design_key": dkey,
                    "status": "MESH_FAIL", "error": err_out["mesh_error"],
                    "boolean_s": boolean_s, "gmsh_s": gmsh_s,
                })
                if not self.keep_mesh_artifacts:
                    shutil.rmtree(design_work, ignore_errors=True)
                return err_out

        wet_full_m2 = float(
            bool_info["full_surface_area_m2"]
            if bool_info and "full_surface_area_m2" in bool_info
            else l0.geometry_metrics["est_full_wetted_area_m2"]
        )

        # Execute remaining (mach, aoa) cases grouped by Mach for same-Mach warm-start reuse
        all_cases: list[dict[str, Any]] = []
        su2_wall_s = 0.0
        su2_core_s = 0.0
        cache_hits = 0
        new_su2_runs = 0

        if needed_cases:
            _, su2_exe, mpi_exe = self._resolve_bins()

        for mspec in mach_grid:
            mach = float(mspec["mach"])
            alt_m = float(mspec["altitude_m"])
            regime = str(mspec["regime"])
            temp_k, press_pa, rho = su2v.isa_atmosphere(alt_m)
            cdf, re_val, cf_val = su2v.skin_friction_cd(
                mach=mach, temp_k=temp_k, rho=rho, wet_area_full_m2=wet_full_m2,
                sref_full_m2=REF_AREA_FULL_M2, ref_len_m=REF_LEN_M,
            )

            prev_restart: Path | None = None
            for aoa in mspec["aoas_deg"]:
                aoa_f = float(aoa)
                key = (mach, aoa_f)
                if key in cached_results:
                    rec = dict(cached_results[key])
                    rec["cache_hit"] = True
                    cache_hits += 1
                    all_cases.append(rec)
                    continue

                use_rs = bool(self.use_warm_start and prev_restart is not None and prev_restart.is_file())
                cdir = design_work / f"m{int(round(mach * 100)):03d}_a{int(round(aoa_f * 10)):03d}"
                if regime == "lowspeed":
                    cfg = _inject_restart(
                        su2v.build_lowspeed_inc_euler_cfg(mach=mach, aoa_deg=aoa_f, rho=rho, temp_k=temp_k),
                        use_rs,
                        regime="lowspeed",
                    )
                    recipe = "INC_EULER_FDS"
                else:
                    cfg = _inject_restart(
                        su2v.build_supersonic_euler_cfg(mach=mach, aoa_deg=aoa_f, pressure_pa=press_pa, temp_k=temp_k),
                        use_rs,
                        regime="supersonic",
                    )
                    recipe = "EULER_HLLC"

                res = self._run_one_su2(cdir, cfg, su2_mesh_path, su2_exe, mpi_exe, restart_from=(prev_restart if use_rs else None))
                su2_wall_s += float(res["elapsed_s"])
                su2_core_s += float(res["core_s"])
                new_su2_runs += 1
                fallback_triggered = False

                # If a warm-started run fails/unconverges, retry cold with full 600-iter HLLC before transonic fallback
                if use_rs and res["status"] != "OK":
                    cdir_cold = design_work / f"m{int(round(mach * 100)):03d}_a{int(round(aoa_f * 10)):03d}_cold"
                    cfg_cold = (
                        _inject_restart(
                            su2v.build_lowspeed_inc_euler_cfg(mach=mach, aoa_deg=aoa_f, rho=rho, temp_k=temp_k),
                            False,
                            regime="lowspeed",
                        )
                        if regime == "lowspeed"
                        else _inject_restart(
                            su2v.build_supersonic_euler_cfg(mach=mach, aoa_deg=aoa_f, pressure_pa=press_pa, temp_k=temp_k),
                            False,
                            regime="supersonic",
                        )
                    )
                    res_c = self._run_one_su2(cdir_cold, cfg_cold, su2_mesh_path, su2_exe, mpi_exe, restart_from=None)
                    su2_wall_s += float(res_c["elapsed_s"])
                    su2_core_s += float(res_c["core_s"])
                    new_su2_runs += 1
                    use_rs = False
                    res = res_c
                    cdir = cdir_cold

                # Automatic transonic/supersonic fallback if primary HLLC failed or did not converge
                if regime == "supersonic" and res["status"] != "OK":
                    fallback_triggered = True
                    recipe = "EULER_ROE_VENKAT010_CFL15"
                    cdir_fb = design_work / f"m{int(round(mach * 100)):03d}_a{int(round(aoa_f * 10)):03d}_fb"
                    cfg_fb = build_transonic_fallback_cfg(
                        mach=mach, aoa_deg=aoa_f, pressure_pa=press_pa, temp_k=temp_k, restart_sol=False
                    )
                    res_fb = self._run_one_su2(cdir_fb, cfg_fb, su2_mesh_path, su2_exe, mpi_exe, restart_from=None)
                    su2_wall_s += float(res_fb["elapsed_s"])
                    su2_core_s += float(res_fb["core_s"])
                    new_su2_runs += 1
                    res = res_fb
                    cdir = cdir_fb

                if res["status"] == "OK" and res.get("restart_file"):
                    prev_restart = Path(res["restart_file"])

                cd_p = res.get("CD_pressure")
                cl = res.get("CL")
                if res["status"] == "OK" and cd_p is not None and cl is not None:
                    cd_tot = float(cd_p) + cdf
                    ld_p = float(cl) / float(cd_p)
                    ld_tot = float(cl) / cd_tot
                else:
                    cd_tot = None
                    ld_p = None
                    ld_tot = None

                rec = dict(
                    mach=mach,
                    altitude_m=alt_m,
                    aoa_deg=aoa_f,
                    regime=regime,
                    recipe=recipe,
                    warm_started=use_rs,
                    fallback_triggered=fallback_triggered,
                    status=res["status"],
                    returncode=res["returncode"],
                    timed_out=res["timed_out"],
                    iterations=res["iterations"],
                    elapsed_s=res["elapsed_s"],
                    core_s=res["core_s"],
                    CL=cl,
                    CD_pressure=cd_p,
                    CD_friction=round(cdf, 6),
                    CD_total=cd_tot,
                    LD_pressure=ld_p,
                    LD_total=ld_tot,
                    CMy=res.get("CMy"),
                    CSF=res.get("CSF"),
                    Re=re_val,
                    Cf=cf_val,
                    rms_first=res.get("rms_first"),
                    rms_last=res.get("rms_last"),
                    CL_span_30=res.get("CL_span_30"),
                    CD_span_30=res.get("CD_span_30"),
                    CMy_span_30=res.get("CMy_span_30"),
                    passed_window_1e4=res["passed_window_1e4"],
                    cache_hit=False,
                )
                if save_histories and (cdir / "history.csv").is_file():
                    full_h = su2v.parse_su2_history(cdir / "history.csv")
                    rec["history_rms"] = full_h.get("history_rms", [])
                    rec["history_cl"] = full_h.get("history_cl", [])
                    rec["history_cd"] = full_h.get("history_cd", [])

                cpath = self._case_cache_path(dkey, mach, aoa_f)
                cpath.parent.mkdir(parents=True, exist_ok=True)
                tmp = cpath.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(rec, indent=2), encoding="utf-8")
                tmp.replace(cpath)

                self._append_ledger(dict(
                    ts=now_iso(), design_id=design_id, design_key=dkey, lc_airframe=self.lc_airframe,
                    mach=mach, aoa_deg=aoa_f, recipe=recipe, warm_started=use_rs,
                    fallback=fallback_triggered, status=rec["status"], iterations=rec["iterations"],
                    elapsed_s=rec["elapsed_s"], core_s=rec["core_s"], cache_hit=False,
                ))
                all_cases.append(rec)

        # Clean ephemeral volume mesh & restart files unless requested
        if needed_cases and not self.keep_mesh_artifacts:
            shutil.rmtree(design_work, ignore_errors=True)

        # Compute per-Mach aerodynamic derivatives & stability slope
        by_mach: dict[float, list[dict[str, Any]]] = {}
        for c in all_cases:
            by_mach.setdefault(float(c["mach"]), []).append(c)
        mach_derivs: dict[str, Any] = {}
        for m_val, clist in sorted(by_mach.items()):
            clist_sorted = sorted(clist, key=lambda r: float(r["aoa_deg"]))
            if len(clist_sorted) >= 2:
                mach_derivs[f"{m_val:.2f}"] = compute_mach_derivatives(clist_sorted[0], clist_sorted[-1])

        statuses = [c["status"] for c in all_cases]
        if all(s == "OK" for s in statuses):
            overall_status = "OK"
        elif any(s == "CFD_DIVERGED" for s in statuses):
            overall_status = "CFD_DIVERGED"
        else:
            overall_status = "CFD_UNCONVERGED"

        return dict(
            schema="broad_speed_v52_eval_v1",
            generated_at=now_iso(),
            design_id=design_id,
            design_key=dkey,
            lc_airframe=self.lc_airframe,
            status=overall_status,
            n_cases_total=len(all_cases),
            n_cases_ok=sum(1 for s in statuses if s == "OK"),
            l0=l0.to_dict(),
            mesh=dict(boolean=bool_info, mesh=mesh_info),
            cases=all_cases,
            mach_derivatives=mach_derivs,
            timing=dict(
                l0_s=l0.elapsed_s,
                boolean_s=round(boolean_s, 3),
                gmsh_s=round(gmsh_s, 3),
                gmsh_core_s=round(gmsh_s * self.gmsh_threads, 3),
                su2_wall_s=round(su2_wall_s, 3),
                su2_core_s=round(su2_core_s, 3),
                total_wall_s=round(time.perf_counter() - t_start, 3),
                cache_hits=cache_hits,
                new_su2_runs=new_su2_runs,
            ),
        )


def evaluate_design_su2(
    design: af.Design18D,
    cache_dir: Path,
    work_dir: Path,
    **kwargs: Any,
) -> dict[str, Any]:
    runner = SU2BroadSpeedRunner(cache_dir=cache_dir, work_dir=work_dir, **kwargs)
    return runner.evaluate_design(design)
