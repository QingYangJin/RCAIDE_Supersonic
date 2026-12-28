# -*- coding: utf-8 -*-
"""Stage 2A: 19D Strict Equal-Area Concorde-MDO-v2 Cache-Reusing Live Half-Model SU2 Closed-Loop (Issue #39).

Strictly reuses #38 archived live SU2 baselines (`LogCEI, SCBO, WarmStart_CEI, MSCA_v2_Frozen, MSCA_v2_Adapted`)
and READ-ONLY mounts #38's 5,279-file SU2 cache (`concorde-mdo-v2/runs/stage3_live/su2_cache` + `source240/su2_cache`)
so shared n_0=6 initial prefixes & matching WarmStart points hit cache at 100% with ZERO duplicate CFD!

Runs ONLY the 2 new Unified MSCA arms across ALL 5 locked Stage 3 targets (exact same seeds, B=40, lc=0.36 m):
  - MSCA_Unified   (Cold-start Unified MSCA using frozen `runs/frozen/msca_unified_concorde19d.pt`)
  - WarmStart_MSCA (Shift-Guarded Warm-Start + Unified MSCA, strictly inside B=40)

Automatically verifies ANY target whose best feasible fuel (or HiddenShift minV) improves over #38's champion
with full 11-13 case SU2 polar (M=0.85 PG audit), RCAIDE 1.5.0 9-segment verification, watertight full STL export,
and L3 adiabatic no-slip SA-RANS ranking consistency + surface Cp slice extraction!
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import ctypes
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
CONCORDE_V2_DIR = REPO_ROOT / "supersonic_mdo_cfd" / "concorde_mdo_v2"
CONCORDE_V2_RO_RUNS = Path(r"D:\RCAIDE\.worktrees\concorde-mdo-v2\supersonic_mdo_cfd\concorde_mdo_v2\runs")
for _p in (str(HERE), str(CONCORDE_V2_DIR), str(CONCORDE_V2_DIR.parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from broad_speed_v52 import su2_dual_regime_verify as su2v
from concorde_airframe_v2 import ConcordeDesign19D, build_concorde_v2_watertight_half_stl, compute_concorde_v2_planform
from concorde_mdo_22d.stage3_l3_rans_concorde import build_concorde_sa_rans_cfg
from concorde_v2_policies import L0FilteredCandidateMenu19D, is_l0_valid_unit_19d, sample_l0_valid_sobol_19d
from mission_concorde_5d import ConcordeV2TLARTask, compute_whitham_carlson_sonic_boom, evaluate_concorde_v2_mission
from rcaide_concorde_v2 import verify_concorde_v2_mission_rcaide
from stage2_surrogate_and_tasks_v2 import encode_concorde_task_5d
import stage3_l3_rans_concorde_v2 as _s3_rans_ro
_s3_rans_ro.HERE = HERE
from stage3_l3_rans_concorde_v2 import _extract_slices_v2, build_concorde_v2_rans_mesh
from stage3_live_su2_concorde_v2 import get_free_ram_gib, load_locked_stage3_5_targets
from su2_concorde_v2_runner import (
    SOURCE_240_MACH_GRID,
    SU2ConcordeV2Runner,
    _DEFAULT_GMSH_CANDIDATES,
    _DEFAULT_MPI_CANDIDATES,
    _DEFAULT_SU2_CANDIDATES,
    build_concorde_cfg,
    iso_q_altitude_concorde_m,
    live_5case_mach_grid,
    now_iso,
    resolve_tool,
)
from msca_core import load_unified_checkpoint, sha256_file
from policies_unified import MSCAUnifiedPolicy, WarmStartMSCAPolicy

N_INIT = 6
BUDGET = 40
UNIFIED_ARMS_2A = ["MSCA_Unified", "WarmStart_MSCA"]
_RO_SEED_LOCK = threading.Lock()


def wait_ram_guard(min_free_gib: float = 6.5) -> float:
    while True:
        fr = get_free_ram_gib()
        if fr < 0 or fr >= min_free_gib:
            return fr
        time.sleep(3.0)


class DualCacheSU2ConcordeV2Runner(SU2ConcordeV2Runner):
    """Subclass adding strict READ-ONLY cache hydration from #38's SU2 caches (ZERO writes to #38!)."""

    def __init__(self, ro_cache_dirs: list[Path], **kwargs):
        super().__init__(**kwargs)
        self.ro_cache_dirs = [Path(p) for p in ro_cache_dirs if Path(p).is_dir()]
        self.ro_hydrated_cases = 0

    def _hydrate_from_ro(self, gkey: str) -> int:
        dst_dir = self.cache_dir / gkey
        copied = 0
        with _RO_SEED_LOCK:
            for ro_root in self.ro_cache_dirs:
                src_dir = ro_root / gkey
                if not src_dir.is_dir():
                    continue
                dst_dir.mkdir(parents=True, exist_ok=True)
                for f in src_dir.glob("*.json"):
                    tgt = dst_dir / f.name
                    if not tgt.exists():
                        shutil.copy2(f, tgt)
                        if f.name.startswith("lc"):
                            copied += 1
        self.ro_hydrated_cases += copied
        return copied

    def evaluate_design(self, design: ConcordeDesign19D, *args, **kwargs) -> dict[str, Any]:
        ro_n = self._hydrate_from_ro(design.geom_key())
        wait_ram_guard(6.5)
        res = super().evaluate_design(design, *args, **kwargs)
        res["timing"]["ro_hydrated_cases"] = ro_n
        return res


def run_unified_live_episode(
    task: ConcordeV2TLARTask,
    arm: str,
    runner: DualCacheSU2ConcordeV2Runner,
    model_u,
    cfg_u: dict[str, Any],
    source_bank: list[dict[str, Any]],
    ep_path: Path,
    seed: int,
    lc_prod: float,
) -> dict[str, Any]:
    torch.set_num_threads(1)
    mach_grid = live_5case_mach_grid(task.M_cr)
    tau_feat = encode_concorde_task_5d(task.to_vector())
    k_steps = int(cfg_u.get("k_steps", 4))
    sigma_x = float(cfg_u.get("sigma_x", 0.20))

    steps_log: list[dict[str, Any]] = []
    if ep_path.is_file():
        steps_log = list(json.loads(ep_path.read_text(encoding="utf-8")).get("steps", []))

    init_U = sample_l0_valid_sobol_19d(N_INIT, seed, dim=19)
    menu_gen = L0FilteredCandidateMenu19D(dim=19, n_global=128, n_local=128, seed=seed)

    if arm == "MSCA_Unified":
        pol = MSCAUnifiedPolicy(
            model_u, source_bank=source_bank, k_steps=k_steps, use_rollback=True,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=sigma_x,
            seed=seed, log_weights=True,
        )
    elif arm == "WarmStart_MSCA":
        pol = WarmStartMSCAPolicy(
            model_u, source_bank=source_bank, top_k=3, n_init=N_INIT, use_shift_abort=True,
            l0_valid_fn=is_l0_valid_unit_19d, k_steps=k_steps, use_rollback=True,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=sigma_x,
            seed=seed, log_weights=True,
        )
    else:
        raise ValueError(f"Unknown Stage 2A arm: {arm}")

    U_l = [np.asarray(s["u19"], dtype=np.float64) for s in steps_log]
    Y_l = [float(s["y_obj"]) if s["y_obj"] is not None else float("nan") for s in steps_log]
    G_l = [np.asarray(s["g"], dtype=np.float64) for s in steps_log]
    V_l = [float(s["max_violation"]) for s in steps_log]
    if len(steps_log) > N_INIT:
        for st_prev in range(N_INIT, len(steps_log)):
            _ = menu_gen.generate(np.asarray(U_l[:st_prev]), np.asarray(Y_l[:st_prev]), np.asarray(V_l[:st_prev]), step=st_prev, budget=BUDGET)

    def _save_progress():
        ep_path.parent.mkdir(parents=True, exist_ok=True)
        feas_steps = [s for s in steps_log if s["is_feasible"] and s["fuel_burn_kg"] is not None]
        best_s = min(feas_steps, key=lambda x: x["fuel_burn_kg"]) if feas_steps else None
        payload = dict(
            schema="msca_unified_stage2a_live_episode_v1",
            updated_at=now_iso(),
            task=task.to_dict(), arm=arm, seed=seed, budget=BUDGET, n_init=N_INIT,
            n_completed=len(steps_log), is_complete=(len(steps_log) >= BUDGET),
            is_feasible_found=(best_s is not None),
            first_feas_step=(next((s["step"] for s in steps_log if s["is_feasible"]), None)),
            n_feasible=len(feas_steps),
            best_fuel_kg=(best_s["fuel_burn_kg"] if best_s else None),
            best_mtow_kg=(best_s["MTOW_kg"] if best_s else None),
            best_ld_cr=(best_s["LD_cr"] if best_s else None),
            best_tofl_m=(best_s["TOFL_m"] if best_s else None),
            best_sm_low=(best_s["SM_low"] if best_s else None),
            best_sm_cr=(best_s["SM_cr"] if best_s else None),
            best_cnb=(best_s["Cn_beta_cr_per_deg"] if best_s else None),
            best_boom_pa=(best_s["boom_dp_max_pa"] if best_s else None),
            best_ar=(best_s["AR"] if best_s else None),
            best_alpha_cr_deg=(best_s["alpha_cr_deg"] if best_s else None),
            best_design_19d=(best_s["design_19d"] if best_s else None),
            best_u19=(best_s["u19"] if best_s else None),
            min_violation=min((s["max_violation"] for s in steps_log), default=1.0),
            steps=steps_log,
            weight_trace=pol.weight_trace,
        )
        tmp = ep_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        tmp.replace(ep_path)
        return payload

    for st in range(len(steps_log), BUDGET):
        if st < N_INIT:
            u_next = init_U[st].copy()
            pol_info = dict(phase="shared_init_sobol")
            select_ms = 0.0
        else:
            U_a, Y_a, G_a, V_a = np.asarray(U_l), np.asarray(Y_l), np.asarray(G_l), np.asarray(V_l)
            ts0 = time.perf_counter()
            menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
            u_next, pol_info = pol.select(U_a, Y_a, G_a, V_a, menu, tau_feat, step=st, budget=BUDGET)
            select_ms = round((time.perf_counter() - ts0) * 1000.0, 2)

        d19 = ConcordeDesign19D.from_unit(u_next)
        did = f"UNI_{task.task_id}__{arm}__s{st+1:02d}"
        ev = runner.evaluate_design(d19, design_id=did, mach_grid=mach_grid, lc_override=lc_prod, cleanup_work=True)
        mres = evaluate_concorde_v2_mission(ev, task, design_override=d19).to_dict()

        g_vec = mres["g"]
        v_max = float(mres["max_violation"])
        is_f = bool(mres["is_feasible"])
        y_obj = float(mres["fuel_burn_kg"]) if (is_f and mres["fuel_burn_kg"] is not None) else None

        U_l.append(u_next.copy())
        Y_l.append(y_obj if y_obj is not None else float("nan"))
        G_l.append(np.asarray(g_vec, dtype=np.float64))
        V_l.append(v_max)

        gm = ev.get("l0", {}).get("geometry_metrics") or {}
        step_rec = dict(
            step=st + 1, design_id=did, geom_key=d19.geom_key(), full_key=d19.full_key(),
            u19=[round(float(x), 6) for x in u_next], design_19d=d19.to_dict(),
            S_ref_full_m2=gm.get("S_ref_full_m2"), half_span_m=gm.get("half_span_m"), AR=gm.get("AR"),
            cfd_status=ev["status"], n_cases_ok=ev["n_cases_ok"], n_cases_total=ev["n_cases_total"],
            n_cases_diverged=sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_DIVERGED"),
            n_cases_unconverged=sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_UNCONVERGED"),
            n_cases_fallback=sum(1 for c in ev.get("cases", []) if c.get("fallback_triggered")),
            cache_hits=ev["timing"]["cache_hits"], ro_hydrated_cases=ev["timing"].get("ro_hydrated_cases", 0),
            new_su2_runs=ev["timing"]["new_su2_runs"], su2_wall_s=ev["timing"]["su2_wall_s"],
            su2_core_s=ev["timing"]["su2_core_s"], gmsh_core_s=ev["timing"]["gmsh_core_s"],
            select_ms=select_ms, is_feasible=is_f, y_obj=y_obj,
            fuel_burn_kg=mres["fuel_burn_kg"], fuel_total_kg=mres["fuel_total_kg"],
            MTOW_kg=mres["MTOW_kg"], OEW_kg=mres["OEW_kg"], LD_cr=mres["LD_cr"],
            dCD_trim_cr=mres["dCD_trim_cr"], alpha_cr_deg=mres["alpha_cr_deg"],
            TOFL_m=mres["TOFL_m"], V_app_ms=mres["V_app_ms"],
            SM_cr=mres["SM_cr"], SM_low=mres["SM_low"],
            delta_e_cr_deg=mres["delta_e_cr_deg"], delta_e_rot_deg=mres["delta_e_rot_deg"],
            Cn_beta_cr_per_deg=mres["Cn_beta_cr_per_deg"], V_vtail=mres["V_vtail"],
            boom_dp_max_pa=mres["boom_dp_max_pa"], boom_pldb=mres["boom_pldb"],
            g=g_vec, max_violation=v_max, dominant_constraint=mres["dominant_constraint"],
            pol_info=pol_info,
        )
        steps_log.append(step_rec)
        cur_p = _save_progress()
        if (st + 1) in (6, 15, 25, 40) or (is_f and cur_p["best_fuel_kg"] == y_obj):
            print(
                f"  [2A {task.task_id:25s} | {arm:15s} | {st+1:2d}/{BUDGET}] "
                f"hits={ev['timing']['cache_hits']}/5 feas={str(is_f):5s} best={cur_p['best_fuel_kg']}kg "
                f"boom={cur_p['best_boom_pa']}Pa minV={cur_p['min_violation']:.4f} "
                f"lam={pol_info.get('lambda_ann')} eta={pol_info.get('eta_prior')} freeRAM={get_free_ram_gib():.1f}GiB",
                flush=True,
            )

    return _save_progress()


def audit_new_champions_and_rans(
    all_tasks: list[ConcordeV2TLARTask],
    merged_tasks: dict[str, Any],
    archived_champs: dict[str, Any],
    runner: DualCacheSU2ConcordeV2Runner,
    lc_prod: float,
    val_dir: Path,
    champ_dir: Path,
    rans_ranks: int = 16,
) -> dict[str, Any]:
    """Audit any target where a new Unified arm beat #38's champion: 11-13 case polar, RCAIDE, STL, and L3 SA-RANS."""
    champ_dir.mkdir(parents=True, exist_ok=True)
    slice_dir = val_dir / "l3_rans_slices_unified"
    slice_dir.mkdir(parents=True, exist_ok=True)
    rans_work = HERE / "runs" / "stage2a_l3_rans"
    rans_work.mkdir(parents=True, exist_ok=True)

    gmsh_exe = resolve_tool(None, "GMSH_EXE", ("gmsh", "gmsh.exe"), _DEFAULT_GMSH_CANDIDATES)
    su2_exe = resolve_tool(None, "SU2_CFD_EXE", ("SU2_CFD", "SU2_CFD.exe"), _DEFAULT_SU2_CANDIDATES)
    mpi_exe = resolve_tool(None, "MPIEXEC_EXE", ("mpiexec", "mpirun", "mpiexec.exe"), _DEFAULT_MPI_CANDIDATES)
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}

    updated_champs: dict[str, Any] = {}
    new_rans_cases: list[dict[str, Any]] = []

    for tk in all_tasks:
        tid = tk.task_id
        arms_d = merged_tasks[tid]["arms"]
        arch_c = archived_champs.get(tid, {})

        # Find overall best across ALL 7 arms (5 archived + 2 unified)
        best_arm, best_fuel, is_strict = None, math.inf, True
        best_step_ov = None
        for an, ad in arms_d.items():
            if ad.get("is_feasible_found") and ad.get("best_fuel_kg") is not None:
                if float(ad["best_fuel_kg"]) < best_fuel:
                    best_fuel = float(ad["best_fuel_kg"])
                    best_arm = an
        if best_arm is None:
            is_strict = False
            best_v = math.inf
            for an, ad in arms_d.items():
                for st in ad.get("steps", []):
                    if st.get("cfd_status") == "OK" and st.get("design_19d") and float(st.get("max_violation", 1e9)) < best_v:
                        best_v = float(st["max_violation"])
                        best_arm = an
                        best_step_ov = st

        if best_arm not in UNIFIED_ARMS_2A:
            # #38 champion still stands -> keep archived verified record intact!
            updated_champs[tid] = dict(arch_c, champion_origin="archived_#38")
            continue

        # NEW UNIFIED CHAMPION BEAT #38! Run full 11-13 case polar + RCAIDE + STL + L3 SA-RANS!
        arm_d = arms_d[best_arm]
        d19 = ConcordeDesign19D.from_dict_compat(arm_d["best_design_19d"] if is_strict else best_step_ov["design_19d"])
        pf = compute_concorde_v2_planform(d19)
        full_grid = list(SOURCE_240_MACH_GRID)
        if not any(abs(g["mach"] - tk.M_cr) < 0.02 for g in full_grid):
            full_grid.append(dict(mach=round(float(tk.M_cr), 3), altitude_m=round(iso_q_altitude_concorde_m(tk.M_cr), 1), aoas_deg=(2.0, 5.0), regime="supersonic"))

        print(f"\n[STAGE 2A NEW CHAMPION] {tid} won by {best_arm} (strict={is_strict})! Running 11-13 case SU2 + RCAIDE + STL + L3 SA-RANS...", flush=True)
        ev_full = runner.evaluate_design(d19, design_id=f"UNI_CHAMP_{tid}_{best_arm}", mach_grid=tuple(full_grid), lc_override=lc_prod, cleanup_work=True)
        m_full = evaluate_concorde_v2_mission(ev_full, tk, design_override=d19).to_dict()
        f_on = float(arm_d["best_fuel_kg"]) if is_strict else (float(best_step_ov["fuel_burn_kg"]) if best_step_ov.get("fuel_burn_kg") else None)
        f_11 = float(m_full["fuel_burn_kg"]) if m_full["fuel_burn_kg"] is not None else None
        m085_err = round((f_11 - f_on) / max(f_on, 1.0) * 100.0, 3) if (f_11 is not None and f_on is not None) else None

        boom_curve = compute_whitham_carlson_sonic_boom(
            d19, pf, ev_full.get("mach_plane_av"), mach_cr=tk.M_cr, h_cr_m=m_full["H_cr_m"],
            q_cr_pa=d19.q_cr_kpa * 1000.0, w_mid_N=(0.77 * (m_full["MTOW_kg"] or 160000.0) * 9.80665), return_curves=True,
        )
        rcaide_rep = verify_concorde_v2_mission_rcaide(ev_full, tk, design_override=d19, close_mtow=True)

        stl_tmp = HERE / "runs" / "stage2a_concorde19d" / f"_stl_{tid}"
        _, stl_info = build_concorde_v2_watertight_half_stl(stl_tmp, design=d19, export_full_stl=True)
        stl_dest = champ_dir / f"{tid}_{best_arm}_eq19d_watertight.stl"
        shutil.copy2(stl_tmp / "concorde_v2_full_unioned.stl", stl_dest)
        shutil.rmtree(stl_tmp, ignore_errors=True)

        # L3 SA-RANS viscous verification & surface Cp slice (reuse existing RANS work if already converged!)
        a_cr = float(np.clip(m_full.get("alpha_cr_deg") or 3.8, 1.5, 6.5))
        alt_m = iso_q_altitude_concorde_m(tk.M_cr, d19.q_cr_kpa * 1000.0)
        t_k, p_pa, rho = su2v.isa_atmosphere(alt_m)
        cid = f"UNI_CHAMP_{tid}"
        m_dir = rans_work / f"mesh_{cid}"
        e_dir = rans_work / f"{cid}_euler"
        r_dir = rans_work / f"{cid}_rans"
        su2_m = b_info = m_info = None
        last_m_exc = None
        for lc_try in (0.28, 0.30, 0.32, 0.36):
            try:
                if (m_dir / "fluid.su2").is_file() and (m_dir / "fluid.su2").stat().st_size == 0:
                    shutil.rmtree(m_dir, ignore_errors=True)
                su2_m, b_info, m_info = build_concorde_v2_rans_mesh(m_dir, d19, gmsh_exe, lc_airframe=lc_try, threads=1)
                m_info["lc_airframe_used"] = lc_try
                break
            except Exception as exc:
                last_m_exc = exc
                shutil.rmtree(m_dir, ignore_errors=True)
        if su2_m is None:
            raise RuntimeError(f"All L3 RANS lc fallbacks failed for {cid}: {last_m_exc}")
        sref_full, sref_half, mac_m, x_ref = float(pf["S_ref_full_m2"]), float(pf["S_ref_half_m2"]), float(pf["mac_m"]), float(pf["x_ref_mom_m"])
        wet_full = float(b_info["full_surface_area_m2"])

        # Euler+Cf on same mesh
        e_dir.mkdir(parents=True, exist_ok=True)
        el_e = 0.0
        if not (e_dir / "history.csv").is_file():
            shutil.copy2(su2_m, e_dir / "fluid.su2")
            cfg_e, _ = build_concorde_cfg(tk.M_cr, a_cr, alt_m, "supersonic", sref_half, mac_m, x_ref, restart_sol=False, fallback=False)
            cfg_e = cfg_e.replace("OUTPUT_FILES= ( RESTART )", "OUTPUT_FILES= ( NONE )")
            (e_dir / "case.cfg").write_text(cfg_e, encoding="ascii")
            t0e = time.perf_counter()
            with (e_dir / "solver.log").open("w") as out, (e_dir / "solver.err").open("w") as err:
                subprocess.run([str(mpi_exe), "-n", str(rans_ranks), str(su2_exe), "-t", "1", "case.cfg"], cwd=e_dir, stdout=out, stderr=err, timeout=600, **kwargs)
            el_e = round(time.perf_counter() - t0e, 2)
        es = su2v.parse_su2_history(e_dir / "history.csv") if (e_dir / "history.csv").is_file() else {}
        cdf, _, cf_v = su2v.skin_friction_cd(tk.M_cr, t_k, rho, wet_full, sref_full, mac_m, form_factor=1.05)
        cdt_e = (float(es["CD_pressure"]) + cdf) if es.get("CD_pressure") is not None else None
        ldt_e = (float(es["CL"]) / cdt_e) if (es.get("CL") is not None and cdt_e and cdt_e > 0) else None

        # SA-RANS on same mesh
        r_dir.mkdir(parents=True, exist_ok=True)
        el_r = 0.0
        if not (r_dir / "history.csv").is_file():
            shutil.copy2(su2_m, r_dir / "fluid.su2")
            (r_dir / "case.cfg").write_text(build_concorde_sa_rans_cfg(tk.M_cr, a_cr, p_pa, t_k, sref_half, mac_m, x_ref, max_iter=500), encoding="ascii")
            t0r = time.perf_counter()
            with (r_dir / "solver.log").open("w") as out, (r_dir / "solver.err").open("w") as err:
                subprocess.run([str(mpi_exe), "-n", str(rans_ranks), str(su2_exe), "-t", "1", "case.cfg"], cwd=r_dir, stdout=out, stderr=err, timeout=1800, **kwargs)
            el_r = round(time.perf_counter() - t0r, 2)
        rs = su2v.parse_su2_history(r_dir / "history.csv") if (r_dir / "history.csv").is_file() else {}
        ld_r = (float(rs["CL"]) / float(rs["CD_pressure"])) if (rs.get("CL") is not None and rs.get("CD_pressure") and float(rs["CD_pressure"]) > 0) else None
        sl_info = _extract_slices_v2(r_dir, slice_dir, cid, mach=tk.M_cr, rho_inf=rho, temp_k=t_k, cf_flatplate=cf_v, first_cell_h_m=float(m_info["est_first_cell_height_m"]))
        # Normalize relative slice paths to msca_unified/
        for sk in ("surface_cp_csv", "sym_mach_csv"):
            if sk in sl_info:
                p_abs = Path(CONCORDE_V2_DIR / sl_info[sk]) if not Path(sl_info[sk]).is_absolute() else Path(sl_info[sk])
                if not p_abs.is_file():
                    p_abs = slice_dir / Path(sl_info[sk]).name
                sl_info[sk] = str(p_abs.relative_to(HERE)).replace("\\", "/")

        rans_rec = dict(
            case_id=cid, task_id=tid, winning_arm=best_arm, mach=tk.M_cr, aoa_deg=round(a_cr, 3),
            mesh=m_info, euler_plus_cf=dict(LD_total=round(ldt_e, 4) if ldt_e else None, CD_total=round(cdt_e, 6) if cdt_e else None, elapsed_s=el_e),
            sa_rans=dict(LD_total=round(ld_r, 4) if ld_r else None, CD_total=rs.get("CD_pressure"), iterations=int(rs.get("iterations", 0)), rms_last=rs.get("rms_last"), elapsed_s=el_r, **sl_info),
        )
        new_rans_cases.append(rans_rec)

        updated_champs[tid] = dict(
            champion_origin="new_unified",
            status=("STRICT_FEASIBLE_CHAMPION" if is_strict else "NEAR_FEASIBLE_MIN_VIOLATION_AUDITED"),
            is_strictly_feasible_champion=is_strict,
            online_min_violation=(0.0 if is_strict else float(best_step_ov["max_violation"])),
            winning_arm=best_arm, design_19d=d19.to_dict(),
            planform_scalars={k: v for k, v in pf.items() if not isinstance(v, np.ndarray)},
            stl_path=str(stl_dest.relative_to(HERE)).replace("\\", "/"),
            stl_sha256=sha256_file(stl_dest), stl_info=stl_info,
            online_5case_fuel_kg=f_on, full_11case_real_m085_fuel_kg=f_11, m085_pg_closure_error_pct=m085_err,
            full_11case_feasible=m_full["is_feasible"], full_11case_mission=m_full,
            boom_curve=boom_curve,
            rcaide_verification={k: v for k, v in rcaide_rep.items() if k != "trajectory"},
            rcaide_trajectory=rcaide_rep.get("trajectory"),
            l3_rans=rans_rec,
        )
        print(f"  [NEW CHAMP {tid}] arm={best_arm} | full11={f_11}kg (M0.85 err={m085_err}%) | boom={m_full['boom_dp_max_pa']}Pa | RCAIDE={rcaide_rep.get('comparison',{}).get('mtow_diff_pct')}% | L3 RANS L/D={ld_r}", flush=True)

    return dict(champions=updated_champs, new_l3_rans_cases=new_rans_cases)


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 2A: 19D Equal-Area Concorde Cache-Reusing Live SU2 Closed-Loop")
    ap.add_argument("--concurrent-arms", type=int, default=5)
    ap.add_argument("--ranks", type=int, default=4)
    ap.add_argument("--gmsh-threads", type=int, default=1)
    ap.add_argument("--lc-airframe", type=float, default=0.36)
    ap.add_argument("--seed", type=int, default=20261226)
    args = ap.parse_args()

    t0 = time.perf_counter()
    val_dir = HERE / "validation"
    frozen_dir = HERE / "runs" / "frozen"
    run_dir = HERE / "runs" / "stage2a_concorde19d"
    ep_dir = run_dir / "episodes"
    ep_dir.mkdir(parents=True, exist_ok=True)

    ckpt_p = frozen_dir / "msca_unified_concorde19d.pt"
    model_u, cfg_u, ckpt_sha = load_unified_checkpoint(ckpt_p)
    source_bank = json.loads((frozen_dir / "source_bank_concorde19d.json").read_text(encoding="utf-8"))

    c_val = CONCORDE_V2_DIR / "validation"
    all_tasks = load_locked_stage3_5_targets(c_val)
    archived_p3 = json.loads((c_val / "stage3_live_su2_results_v2.json").read_text(encoding="utf-8"))
    archived_ch = json.loads((c_val / "stage3_champions_rcaide_v2.json").read_text(encoding="utf-8"))["champions"]

    runner = DualCacheSU2ConcordeV2Runner(
        ro_cache_dirs=[CONCORDE_V2_RO_RUNS / "stage3_live" / "su2_cache", CONCORDE_V2_RO_RUNS / "source240" / "su2_cache"],
        cache_dir=run_dir / "su2_cache",
        work_dir=run_dir / "su2_work",
        ledger_path=run_dir / "stage2a_su2_ledger.jsonl",
        ranks=args.ranks, gmsh_threads=args.gmsh_threads, lc_airframe=args.lc_airframe, use_warm_start=True,
    )

    seed_offset = {
        all_tasks[0].task_id: 0,      # P3_ID_M202_Nom
        all_tasks[4].task_id: 0,      # P3_ADAPT_M202_HiddenShift (identical 5D tau & n_0=6 prefix!)
        all_tasks[1].task_id: 1000,   # P3_ID_M202_LowBoom
        all_tasks[2].task_id: 2000,   # P3_ID_M150_ShortField
        all_tasks[3].task_id: 3000,   # P3_OOD_M238_HighMach
    }

    print(f"[STAGE 2A] Frozen 19D Unified MSCA SHA256={ckpt_sha[:16]}... | 5 targets x 2 unified arms = 10 live episodes (reusing #38 5,279-file cache)!", flush=True)
    jobs = [(tk, arm, args.seed + seed_offset[tk.task_id]) for tk in all_tasks for arm in UNIFIED_ARMS_2A]
    min_free_ram = get_free_ram_gib()
    with ThreadPoolExecutor(max_workers=args.concurrent_arms) as ex:
        futs = {
            ex.submit(
                run_unified_live_episode, tk, arm, runner, copy.deepcopy(model_u), cfg_u, source_bank,
                ep_dir / f"{tk.task_id}__{arm}.json", t_sd, args.lc_airframe,
            ): (tk.task_id, arm)
            for tk, arm, t_sd in jobs
        }
        for f in as_completed(futs):
            tid_d, arm_d = futs[f]
            ep = f.result()
            fr = get_free_ram_gib()
            if fr > 0:
                min_free_ram = min(min_free_ram, fr)
            print(f"=== [2A DONE] {tid_d:25s} | {arm_d:15s} | feas={ep['is_feasible_found']} ({ep['n_feasible']}/40) | best={ep['best_fuel_kg']}kg | minV={ep['min_violation']:.4f} | minRAM={min_free_ram:.1f}GiB ===", flush=True)

    # Merge read-only with #38's 5 archived arms + compute exact new Stage 2A ledger
    merged_tasks = {}
    tot_designs = tot_mesh_fail = tot_l0 = tot_ok = tot_tot = tot_div = tot_unc = tot_fb = tot_new = tot_hits = tot_ro = 0
    tot_su2_cs = tot_gmsh_cs = 0.0
    for tk in all_tasks:
        tid = tk.task_id
        arms_merged = dict(archived_p3["tasks"][tid]["arms"])
        for arm in UNIFIED_ARMS_2A:
            ep = json.loads((ep_dir / f"{tid}__{arm}.json").read_text(encoding="utf-8"))
            for s in ep["steps"]:
                tot_designs += 1
                if s.get("cfd_status") == "MESH_FAIL": tot_mesh_fail += 1
                elif s.get("cfd_status") in ("L0_FAIL", "L0_REJECT"): tot_l0 += 1
                tot_ok += int(s.get("n_cases_ok", 0)); tot_tot += int(s.get("n_cases_total", 0))
                tot_div += int(s.get("n_cases_diverged", 0)); tot_unc += int(s.get("n_cases_unconverged", 0))
                tot_fb += int(s.get("n_cases_fallback", 0))
                tot_new += int(s.get("new_su2_runs", 0)); tot_hits += int(s.get("cache_hits", 0))
                tot_ro += int(s.get("ro_hydrated_cases", 0))
                tot_su2_cs += float(s.get("su2_core_s", 0.0)); tot_gmsh_cs += float(s.get("gmsh_core_s", 0.0))
            arms_merged[arm] = ep
        merged_tasks[tid] = dict(task=tk.to_dict(), arms=arms_merged)

    champ_audit = audit_new_champions_and_rans(
        all_tasks, merged_tasks, archived_ch, runner, args.lc_airframe, val_dir, HERE / "champions", rans_ranks=16
    )

    out_doc = dict(
        schema="msca_unified_stage2a_concorde19d_live_v1",
        generated_at=now_iso(),
        frozen_ckpt_path=str(ckpt_p.relative_to(HERE)).replace("\\", "/"),
        frozen_ckpt_sha256=ckpt_sha,
        min_free_ram_gib=round(min_free_ram, 3),
        wall_elapsed_s=round(time.perf_counter() - t0, 2),
        stage2a_new_compute_ledger=dict(
            designs_billed=tot_designs, l0_reject_designs=tot_l0, mesh_fail_designs=tot_mesh_fail,
            su2_cases_total_billed=tot_tot, su2_cases_ok=tot_ok,
            cfd_diverged_cases=tot_div, cfd_unconverged_cases=tot_unc, fallback_triggered_cases=tot_fb,
            strict_convergence_rate=round(tot_ok / max(tot_tot, 1), 4),
            new_su2_runs=tot_new, total_cache_hits=tot_hits, ro_hydrated_from_38=tot_ro,
            cache_hit_rate=round(tot_hits / max(tot_tot, 1), 4),
            su2_core_hours=round(tot_su2_cs / 3600.0, 3), gmsh_core_hours=round(tot_gmsh_cs / 3600.0, 3),
            total_core_hours=round((tot_su2_cs + tot_gmsh_cs) / 3600.0, 3),
        ),
        tasks_summary={
            tid: {
                arm: dict(
                    is_feasible_found=ad["is_feasible_found"], first_feas_step=ad["first_feas_step"],
                    n_feasible=ad["n_feasible"], best_fuel_kg=ad["best_fuel_kg"],
                    best_boom_pa=ad.get("best_boom_pa"), best_ar=ad.get("best_ar"),
                    min_violation=ad["min_violation"],
                )
                for arm, ad in td["arms"].items()
            }
            for tid, td in merged_tasks.items()
        },
        new_episodes={tid: {arm: merged_tasks[tid]["arms"][arm] for arm in UNIFIED_ARMS_2A} for tid in merged_tasks},
        champions_updated=champ_audit["champions"],
        new_l3_rans_cases=champ_audit["new_l3_rans_cases"],
    )
    out_p = val_dir / "stage2a_concorde19d_live_su2.json"
    out_p.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    print(f"\n[STAGE 2A COMPLETE] Saved {out_p} | new_core_h={out_doc['stage2a_new_compute_ledger']['total_core_hours']} | wall={out_doc['wall_elapsed_s']}s", flush=True)


if __name__ == "__main__":
    main()
