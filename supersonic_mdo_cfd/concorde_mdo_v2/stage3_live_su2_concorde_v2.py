# -*- coding: utf-8 -*-
"""Stage 3.1 & 3.2: Equal-Area 19D Concorde Live Half-Model SU2 Closed-Loop Optimization (5 Targets x 5 Arms x B=40)
+ Champion 11-13 Case Polar & M=0.85 Audit + RCAIDE 1.5.0 9-Segment Verification + Watertight STL Export (Issue #38).

Supports:
  --stage 3a : Smoke batch (`P3_ID_M202_Nom` + `P3_ADAPT_M202_HiddenShift`, identical 5D tau & n_0=6 prefix!)
  --stage 3b : Remaining 3 targets (`P3_ID_M202_LowBoom`, `P3_ID_M150_ShortField`, `P3_OOD_M238_HighMach`)
  --stage all: All 5 targets
  --post-champions : Run Stage 3.2 full 11-13 case SU2 polar, RCAIDE 9-segment verification & watertight STL export.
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
import sys
import time
from typing import Any

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
FROZEN_DIR = HERE / "msca_v2_frozen"
for _p in (str(HERE), str(FROZEN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import msca_v2 as mv2
from concorde_airframe_v2 import ConcordeDesign19D, build_concorde_v2_watertight_half_stl, compute_concorde_v2_planform
from concorde_v2_policies import (
    L0FilteredCandidateMenu19D,
    LogCEIConcordeV2Policy,
    MSCAv2ConcordeV2Policy,
    SCBOConcordeV2Policy,
    WarmStartCEIConcordeV2Policy,
    sample_l0_valid_sobol_19d,
)
from mission_concorde_5d import (
    ConcordeV2TLARTask,
    SHIFT_NOMINAL,
    SHIFT_P3_COMBINED,
    compute_whitham_carlson_sonic_boom,
    evaluate_concorde_v2_mission,
)
from rcaide_concorde_v2 import verify_concorde_v2_mission_rcaide
from stage1_source240_concorde_v2 import official_stage3_5_targets
from stage2_surrogate_and_tasks_v2 import SHIFT_MAP_V2, encode_concorde_task_5d
from su2_concorde_v2_runner import (
    SOURCE_240_MACH_GRID,
    SU2ConcordeV2Runner,
    iso_q_altitude_concorde_m,
    live_5case_mach_grid,
    now_iso,
)

N_INIT = 6
BUDGET = 40
ARMS_P3 = ["LogCEI", "SCBO", "WarmStart_CEI", "MSCA_v2_Frozen", "MSCA_v2_Adapted"]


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


def load_locked_stage3_5_targets(val_dir: Path) -> list[ConcordeV2TLARTask]:
    """Load the 5 Stage 3 targets honoring Stage 1 Gate 1 written feasibility lock (`task_diff_audit_v2.json`)."""
    preset = official_stage3_5_targets()
    diff_p = val_dir / "task_diff_audit_v2.json"
    if not diff_p.is_file():
        return preset
    diff_d = json.loads(diff_p.read_text(encoding="utf-8"))
    locked_map = diff_d.get("stage3_targets_locked") or {}
    out = []
    for tk in preset:
        rec = locked_map.get(tk.task_id)
        if rec and rec.get("locked_task"):
            lt = rec["locked_task"]
            sname = str(lt.get("shift_name", "nominal"))
            if sname not in SHIFT_MAP_V2:
                raise KeyError(f"Unknown shift_name={sname!r} for {tk.task_id}; known={sorted(SHIFT_MAP_V2)}")
            out.append(ConcordeV2TLARTask(
                task_id=str(lt["task_id"]),
                M_cr=float(lt["M_cr"]),
                R_cr_km=float(lt["R_cr_km"]),
                m_pay_kg=float(lt["m_pay_kg"]),
                TOFL_max_m=float(lt["TOFL_max_m"]),
                boom_max_pa=float(lt["boom_max_pa"]),
                split=str(lt.get("split", "stage3")),
                shift=SHIFT_MAP_V2[sname],
            ))
        else:
            out.append(tk)
    return out


def load_frozen_msca_v2(ckpt_path: Path) -> tuple[mv2.MSCAv2Module, dict[str, Any], str]:
    sha = hashlib.sha256(ckpt_path.read_bytes()).hexdigest()
    ck = torch.load(ckpt_path, map_location="cpu", weights_only=False)
    cfg = ck["config"]
    model = mv2.MSCAv2Module(
        tau_dim=int(cfg["tau_dim"]),
        n_constraints=int(cfg["n_constraints"]),
        phi_dim=int(cfg["phi_dim"]),
        z_dim=int(cfg["z_dim"]),
        hidden_dim=int(cfg["hidden_dim"]),
        max_k=int(cfg["max_k"]),
        prox_lambda=float(cfg["prox_lambda"]),
        use_film=bool(cfg["use_film"]),
        task_mode=str(cfg["task_mode"]),
        constraint_mode=str(cfg["constraint_mode"]),
        tau_dropout=0.0,
        tau_noise_std=0.0,
    )
    model.load_state_dict(ck["model"])
    model.eval()
    return model, cfg, sha


def run_live_arm_episode_v2(
    task: ConcordeV2TLARTask,
    arm: str,
    runner: SU2ConcordeV2Runner,
    model_v2: mv2.MSCAv2Module,
    k_steps: int,
    warm_bank: list[dict[str, Any]],
    ep_path: Path,
    seed: int,
    lc_prod: float,
) -> dict[str, Any]:
    """Run one crash-resumable B=40 live SU2 episode for equal-area 19D Concorde v2."""
    torch.set_num_threads(1)
    mach_grid = live_5case_mach_grid(task.M_cr)
    tau_feat = encode_concorde_task_5d(task.to_vector())

    steps_log: list[dict[str, Any]] = []
    if ep_path.is_file():
        saved = json.loads(ep_path.read_text(encoding="utf-8"))
        steps_log = list(saved.get("steps", []))

    init_U = sample_l0_valid_sobol_19d(N_INIT, seed, dim=19)
    menu_gen = L0FilteredCandidateMenu19D(dim=19, n_global=128, n_local=128, seed=seed)

    if arm == "LogCEI":
        pol = LogCEIConcordeV2Policy(fit_hypers=True)
    elif arm == "SCBO":
        pol = SCBOConcordeV2Policy(dim=19, seed=seed, fit_hypers=True)
    elif arm == "WarmStart_CEI":
        pol = WarmStartCEIConcordeV2Policy(source_bank=warm_bank, top_k=3, fit_hypers=True)
    elif arm == "MSCA_v2_Frozen":
        pol = MSCAv2ConcordeV2Policy(model_v2, k_steps=0, use_rollback=False, fit_hypers=True, seed=seed, log_weights=True)
    elif arm == "MSCA_v2_Adapted":
        pol = MSCAv2ConcordeV2Policy(model_v2, k_steps=k_steps, use_rollback=True, fit_hypers=True, seed=seed, log_weights=True)
    else:
        raise ValueError(f"Unknown Stage 3 arm: {arm}")

    U_l = [np.asarray(s["u19"], dtype=np.float64) for s in steps_log]
    Y_l = [float(s["y_obj"]) if s["y_obj"] is not None else float("nan") for s in steps_log]
    G_l = [np.asarray(s["g"], dtype=np.float64) for s in steps_log]
    V_l = [float(s["max_violation"]) for s in steps_log]

    if len(steps_log) > N_INIT:
        if isinstance(pol, SCBOConcordeV2Policy):
            pol.fast_forward_from_history(np.asarray(Y_l), np.asarray(V_l), N_INIT)
        for st_prev in range(N_INIT, len(steps_log)):
            _ = menu_gen.generate(np.asarray(U_l[:st_prev]), np.asarray(Y_l[:st_prev]), np.asarray(V_l[:st_prev]), step=st_prev, budget=BUDGET)

    def _save_progress():
        ep_path.parent.mkdir(parents=True, exist_ok=True)
        feas_steps = [s for s in steps_log if s["is_feasible"] and s["fuel_burn_kg"] is not None]
        best_s = min(feas_steps, key=lambda x: x["fuel_burn_kg"]) if feas_steps else None
        payload = dict(
            schema="concorde_v2_stage3_live_episode_v1",
            updated_at=now_iso(),
            task=task.to_dict(),
            arm=arm,
            seed=seed,
            budget=BUDGET,
            n_init=N_INIT,
            n_completed=len(steps_log),
            is_complete=(len(steps_log) >= BUDGET),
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
        did = f"{task.task_id}__{arm}__s{st+1:02d}"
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
        n_div = sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_DIVERGED")
        n_unc = sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_UNCONVERGED")
        n_fb = sum(1 for c in ev.get("cases", []) if c.get("fallback_triggered"))
        step_rec = dict(
            step=st + 1,
            design_id=did,
            geom_key=d19.geom_key(),
            full_key=d19.full_key(),
            u19=[round(float(x), 6) for x in u_next],
            design_19d=d19.to_dict(),
            S_ref_full_m2=gm.get("S_ref_full_m2"),
            half_span_m=gm.get("half_span_m"),
            AR=gm.get("AR"),
            cfd_status=ev["status"],
            n_cases_ok=ev["n_cases_ok"],
            n_cases_total=ev["n_cases_total"],
            n_cases_diverged=n_div,
            n_cases_unconverged=n_unc,
            n_cases_fallback=n_fb,
            cache_hits=ev["timing"]["cache_hits"],
            new_su2_runs=ev["timing"]["new_su2_runs"],
            su2_wall_s=ev["timing"]["su2_wall_s"],
            su2_core_s=ev["timing"]["su2_core_s"],
            gmsh_core_s=ev["timing"]["gmsh_core_s"],
            select_ms=select_ms,
            is_feasible=is_f,
            y_obj=y_obj,
            fuel_burn_kg=mres["fuel_burn_kg"],
            fuel_total_kg=mres["fuel_total_kg"],
            MTOW_kg=mres["MTOW_kg"],
            OEW_kg=mres["OEW_kg"],
            LD_cr=mres["LD_cr"],
            dCD_trim_cr=mres["dCD_trim_cr"],
            alpha_cr_deg=mres["alpha_cr_deg"],
            TOFL_m=mres["TOFL_m"],
            V_app_ms=mres["V_app_ms"],
            SM_cr=mres["SM_cr"],
            SM_low=mres["SM_low"],
            delta_e_cr_deg=mres["delta_e_cr_deg"],
            delta_e_rot_deg=mres["delta_e_rot_deg"],
            Cn_beta_cr_per_deg=mres["Cn_beta_cr_per_deg"],
            V_vtail=mres["V_vtail"],
            boom_dp_max_pa=mres["boom_dp_max_pa"],
            boom_pldb=mres["boom_pldb"],
            g=g_vec,
            max_violation=v_max,
            dominant_constraint=mres["dominant_constraint"],
            pol_info={k: v for k, v in pol_info.items() if k != "adapt_info"} | (
                {"adapt_info": pol_info["adapt_info"]} if "adapt_info" in pol_info else {}
            ),
        )
        steps_log.append(step_rec)
        cur_p = _save_progress()

        if (st + 1) in (6, 15, 25, 40) or (is_f and cur_p["best_fuel_kg"] == y_obj):
            print(
                f"  [LIVE {task.task_id:25s} | {arm:15s} | {st+1:2d}/{BUDGET}] "
                f"cfd={ev['status']:4s} hits={ev['timing']['cache_hits']}/5 feas={str(is_f):5s} "
                f"best={cur_p['best_fuel_kg']}kg boom={cur_p['best_boom_pa']}Pa AR={cur_p['best_ar']} "
                f"minV={cur_p['min_violation']:.4f} freeRAM={get_free_ram_gib():.1f}GiB",
                flush=True,
            )

    return _save_progress()


def run_stage32_champion_verification_v2(
    tasks: list[ConcordeV2TLARTask],
    p3_summary: dict[str, Any],
    runner: SU2ConcordeV2Runner,
    lc_prod: float,
    val_dir: Path,
    champ_dir: Path,
) -> dict[str, Any]:
    """Stage 3.2: Full 11-13 case SU2 polar (with real M=0.85 audit), Whitham Ae(x) curve, RCAIDE 9-seg & STL."""
    champ_dir.mkdir(parents=True, exist_ok=True)
    eval11_dir = HERE / "runs" / "stage3_live" / "champion_full_evals"
    eval11_dir.mkdir(parents=True, exist_ok=True)

    reports = {}
    for tk in tasks:
        t_data = p3_summary["tasks"].get(tk.task_id)
        if not t_data:
            continue
        best_arm = None
        best_fuel = math.inf
        is_strict_feas = True
        best_step_override = None
        for an, ad in t_data["arms"].items():
            if ad.get("is_feasible_found") and ad.get("best_fuel_kg") is not None:
                if ad["best_fuel_kg"] < best_fuel:
                    best_fuel = ad["best_fuel_kg"]
                    best_arm = an
        if best_arm is None:
            # Honest fallback: audit minimum-violation near-feasible design clearly flagged as infeasible!
            is_strict_feas = False
            best_v = math.inf
            for an, ad in t_data["arms"].items():
                for st in ad.get("steps", []):
                    if st.get("cfd_status") == "OK" and st.get("design_19d") and float(st.get("max_violation", 1e9)) < best_v:
                        best_v = float(st["max_violation"])
                        best_arm = an
                        best_step_override = st
            if best_arm is None or best_step_override is None:
                reports[tk.task_id] = {"status": "NO_FEASIBLE_CHAMPION"}
                continue

        arm_d = t_data["arms"][best_arm]
        d19_dict = arm_d["best_design_19d"] if is_strict_feas else best_step_override["design_19d"]
        d19 = ConcordeDesign19D.from_dict_compat(d19_dict)
        pf = compute_concorde_v2_planform(d19)

        full_grid = list(SOURCE_240_MACH_GRID)
        if not any(abs(g["mach"] - tk.M_cr) < 0.02 for g in full_grid):
            full_grid.append(dict(
                mach=round(float(tk.M_cr), 3),
                altitude_m=round(iso_q_altitude_concorde_m(tk.M_cr), 1),
                aoas_deg=(2.0, 5.0),
                regime="supersonic",
            ))

        tag_s = "STRICT-FEAS" if is_strict_feas else f"NEAR-FEAS(minV={best_step_override['max_violation']:.4f})"
        print(f"[STAGE 3.2] Full {sum(len(g['aoas_deg']) for g in full_grid)}-case SU2 + RCAIDE + STL for {tk.task_id} ({best_arm}, {tag_s})...", flush=True)
        ev_full = runner.evaluate_design(
            d19, design_id=f"CHAMP_{tk.task_id}_{best_arm}",
            mach_grid=tuple(full_grid), lc_override=lc_prod, cleanup_work=True,
        )
        (eval11_dir / f"{tk.task_id}__{best_arm}_full.json").write_text(json.dumps(ev_full, indent=1), encoding="utf-8")

        m_full = evaluate_concorde_v2_mission(ev_full, tk, design_override=d19).to_dict()
        f_online_raw = arm_d["best_fuel_kg"] if is_strict_feas else best_step_override.get("fuel_burn_kg")
        f_online = float(f_online_raw) if f_online_raw is not None else None
        f_full = float(m_full["fuel_burn_kg"]) if m_full["fuel_burn_kg"] is not None else None
        m085_err_pct = (
            round((f_full - f_online) / max(f_online, 1.0) * 100.0, 3)
            if (f_full is not None and f_online is not None) else None
        )

        # Exact Whitham A_e(x) curve for Stage 4 fig09!
        boom_curve = compute_whitham_carlson_sonic_boom(
            d19, pf, ev_full.get("mach_plane_av"),
            mach_cr=tk.M_cr, h_cr_m=m_full["H_cr_m"],
            q_cr_pa=d19.q_cr_kpa * 1000.0, w_mid_N=(0.77 * (m_full["MTOW_kg"] or 160000.0) * 9.80665),
            return_curves=True,
        )

        rcaide_rep = verify_concorde_v2_mission_rcaide(ev_full, tk, design_override=d19, close_mtow=True)

        stl_tmp = HERE / "runs" / "stage3_live" / f"_stl_{tk.task_id}"
        _, stl_info = build_concorde_v2_watertight_half_stl(stl_tmp, design=d19, export_full_stl=True)
        stl_dest = champ_dir / f"{tk.task_id}_{best_arm}_eq19d_watertight.stl"
        shutil.copy2(stl_tmp / "concorde_v2_full_unioned.stl", stl_dest)
        shutil.rmtree(stl_tmp, ignore_errors=True)

        reports[tk.task_id] = dict(
            status=("STRICT_FEASIBLE_CHAMPION" if is_strict_feas else "NEAR_FEASIBLE_MIN_VIOLATION_AUDITED"),
            is_strictly_feasible_champion=is_strict_feas,
            online_min_violation=(0.0 if is_strict_feas else float(best_step_override["max_violation"])),
            winning_arm=best_arm,
            design_19d=d19.to_dict(),
            planform_scalars={k: v for k, v in pf.items() if not isinstance(v, np.ndarray)},
            stl_path=str(stl_dest.relative_to(HERE)).replace("\\", "/"),
            stl_sha256=hashlib.sha256(stl_dest.read_bytes()).hexdigest(),
            stl_info=stl_info,
            online_5case_fuel_kg=f_online,
            full_11case_real_m085_fuel_kg=f_full,
            m085_pg_closure_error_pct=m085_err_pct,
            full_11case_feasible=m_full["is_feasible"],
            full_11case_mission=m_full,
            boom_curve=boom_curve,
            rcaide_verification={k: v for k, v in rcaide_rep.items() if k != "trajectory"},
            rcaide_trajectory=rcaide_rep.get("trajectory"),
        )
        print(
            f"  [CHAMP {tk.task_id}] arm={best_arm} ({tag_s}) | S={pf['S_ref_full_m2']:.2f}m2 AR={pf['AR']:.2f} | "
            f"online5={f_online} vs full11={f_full}kg (M0.85 err={m085_err_pct}%) | "
            f"boom={m_full['boom_dp_max_pa']}Pa | RCAIDE MTOW diff={rcaide_rep.get('comparison',{}).get('mtow_diff_pct')}%",
            flush=True,
        )

    out_doc = dict(
        schema="concorde_v2_stage32_champions_rcaide_v1",
        generated_at=now_iso(),
        champions=reports,
    )
    (val_dir / "stage3_champions_rcaide_v2.json").write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    return out_doc


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 3.1 & 3.2: Equal-Area 19D Concorde Live SU2 Optimization")
    ap.add_argument("--stage", choices=("3a", "3b", "all"), default="3a")
    ap.add_argument("--lc-airframe", type=float, default=0.36)
    ap.add_argument("--concurrent-arms", type=int, default=6)
    ap.add_argument("--ranks", type=int, default=4)
    ap.add_argument("--gmsh-threads", type=int, default=1)
    ap.add_argument("--post-champions", action="store_true")
    ap.add_argument("--seed", type=int, default=20261226)
    args = ap.parse_args()

    t0 = time.perf_counter()
    val_dir = HERE / "validation"
    frozen_dir = HERE / "runs" / "frozen_p3"
    run_dir = HERE / "runs" / "stage3_live"
    ep_dir = run_dir / "episodes"
    ep_dir.mkdir(parents=True, exist_ok=True)

    ckpt_path = frozen_dir / "msca_v2_concorde_v2_winner.pt"
    model_v2, ckpt_cfg, ckpt_sha = load_frozen_msca_v2(ckpt_path)
    warm_bank = json.loads((frozen_dir / "source_bank_train96_v2.json").read_text(encoding="utf-8"))
    k_steps = int(ckpt_cfg.get("k_steps", 4))

    all_tasks = load_locked_stage3_5_targets(val_dir)
    # 3a = P3_ID_M202_Nom + P3_ADAPT_M202_HiddenShift (indices 0 and 4!)
    # 3b = P3_ID_M202_LowBoom + P3_ID_M150_ShortField + P3_OOD_M238_HighMach (indices 1, 2, 3!)
    if args.stage == "3a":
        sel_tasks = [all_tasks[0], all_tasks[4]]
    elif args.stage == "3b":
        sel_tasks = [all_tasks[1], all_tasks[2], all_tasks[3]]
    else:
        sel_tasks = all_tasks

    runner = SU2ConcordeV2Runner(
        cache_dir=run_dir / "su2_cache",
        work_dir=run_dir / "su2_work",
        ledger_path=run_dir / "stage3_su2_ledger.jsonl",
        ranks=args.ranks,
        gmsh_threads=args.gmsh_threads,
        lc_airframe=args.lc_airframe,
        use_warm_start=True,
    )

    print(
        f"[STAGE 3 ({args.stage})] Frozen MSCA-v2 SHA256={ckpt_sha[:16]}... | "
        f"Tasks={[t.task_id for t in sel_tasks]} | Arms={ARMS_P3} | B={BUDGET}, n_0={N_INIT}",
        flush=True,
    )

    min_free_ram = get_free_ram_gib()
    canonical_seed_offset = {
        all_tasks[0].task_id: 0,      # P3_ID_M202_Nom
        all_tasks[4].task_id: 0,      # P3_ADAPT_M202_HiddenShift (IDENTICAL 5D tau & n_0=6 prefix!)
        all_tasks[1].task_id: 1000,   # P3_ID_M202_LowBoom
        all_tasks[2].task_id: 2000,   # P3_ID_M150_ShortField
        all_tasks[3].task_id: 3000,   # P3_OOD_M238_HighMach
    }

    # 1. Pre-warm unique shared n_0=6 initial prefixes once per (seed, M_cr)
    prewarmed: set[tuple[int, float]] = set()
    for tk in sel_tasks:
        task_seed = args.seed + canonical_seed_offset[tk.task_id]
        pkey = (task_seed, round(float(tk.M_cr), 3))
        if pkey in prewarmed:
            continue
        prewarmed.add(pkey)
        print(f"\n=== [PRE-WARM SHARED n_0={N_INIT}] {tk.task_id} (M_cr={tk.M_cr:.2f}, seed={task_seed}) ===", flush=True)
        init_U = sample_l0_valid_sobol_19d(N_INIT, task_seed, dim=19)
        mgrid = live_5case_mach_grid(tk.M_cr)
        with ThreadPoolExecutor(max_workers=min(args.concurrent_arms, N_INIT)) as ex:
            futs = [
                ex.submit(runner.evaluate_design, ConcordeDesign19D.from_unit(init_U[j]), f"{tk.task_id}__INIT_{j+1}", mgrid, args.lc_airframe, True)
                for j in range(N_INIT)
            ]
            for f in as_completed(futs):
                _ = f.result()
                fr = get_free_ram_gib()
                if fr > 0:
                    min_free_ram = min(min_free_ram, fr)

    # 2. Dispatch all selected (task, arm) episodes into one worker pool
    jobs = [(tk, arm, args.seed + canonical_seed_offset[tk.task_id]) for tk in sel_tasks for arm in ARMS_P3]
    print(f"\n=== [DISPATCH {len(jobs)} LIVE SU2 EPISODES | workers={args.concurrent_arms} x ranks={args.ranks}] ===", flush=True)
    with ThreadPoolExecutor(max_workers=args.concurrent_arms) as ex:
        futs = {
            ex.submit(
                run_live_arm_episode_v2,
                tk, arm, runner, copy.deepcopy(model_v2), k_steps, warm_bank,
                ep_dir / f"{tk.task_id}__{arm}.json", t_seed, args.lc_airframe,
            ): (tk.task_id, arm)
            for (tk, arm, t_seed) in jobs
        }
        for f in as_completed(futs):
            tid_done, arm_done = futs[f]
            ep_done = f.result()
            fr = get_free_ram_gib()
            if fr > 0:
                min_free_ram = min(min_free_ram, fr)
            print(
                f"=== [DONE EPISODE] {tid_done:25s} | {arm_done:15s} | feas={ep_done['is_feasible_found']} "
                f"| best={ep_done['best_fuel_kg']}kg | boom={ep_done['best_boom_pa']}Pa | AR={ep_done['best_ar']} | minRAM={min_free_ram:.1f}GiB ===",
                flush=True,
            )

    # Aggregate ALL completed episodes across all 5 tasks
    tasks_summary = {}
    tot_su2_new = tot_su2_hits = tot_su2_ok = tot_su2_total = 0
    tot_mesh_fail = tot_l0_rej = tot_div = tot_unc = tot_fb = tot_designs = 0
    tot_su2_core_s = tot_gmsh_core_s = 0.0
    for tk in all_tasks:
        arms_out = {}
        for arm in ARMS_P3:
            ep_p = ep_dir / f"{tk.task_id}__{arm}.json"
            if not ep_p.is_file():
                continue
            ep = json.loads(ep_p.read_text(encoding="utf-8"))
            for s in ep["steps"]:
                tot_designs += 1
                if s.get("cfd_status") == "MESH_FAIL":
                    tot_mesh_fail += 1
                elif s.get("cfd_status") in ("L0_FAIL", "L0_REJECT"):
                    tot_l0_rej += 1
                tot_su2_new += int(s.get("new_su2_runs", 0))
                tot_su2_hits += int(s.get("cache_hits", 0))
                tot_su2_ok += int(s.get("n_cases_ok", 0))
                tot_su2_total += int(s.get("n_cases_total", 0))
                tot_div += int(s.get("n_cases_diverged", 0))
                tot_unc += int(s.get("n_cases_unconverged", 0))
                tot_fb += int(s.get("n_cases_fallback", 0))
                tot_su2_core_s += float(s.get("su2_core_s", 0.0))
                tot_gmsh_core_s += float(s.get("gmsh_core_s", 0.0))
            arms_out[arm] = ep
        if arms_out:
            tasks_summary[tk.task_id] = dict(task=tk.to_dict(), arms=arms_out)

    p3_doc = dict(
        schema="concorde_v2_stage3_live_su2_results_v1",
        generated_at=now_iso(),
        stage_run=args.stage,
        frozen_ckpt_path=str(ckpt_path.relative_to(HERE)).replace("\\", "/"),
        frozen_ckpt_sha256=ckpt_sha,
        lc_airframe_m=args.lc_airframe,
        min_free_ram_gib=round(min_free_ram, 3),
        wall_elapsed_s=round(time.perf_counter() - t0, 2),
        compute_ledger=dict(
            designs_billed=tot_designs,
            l0_reject_designs=tot_l0_rej,
            mesh_fail_designs=tot_mesh_fail,
            su2_cases_total_billed=tot_su2_total,
            su2_cases_ok=tot_su2_ok,
            cfd_diverged_cases=tot_div,
            cfd_unconverged_cases=tot_unc,
            fallback_triggered_cases=tot_fb,
            strict_convergence_rate=round(tot_su2_ok / max(tot_su2_total, 1), 4),
            new_su2_runs=tot_su2_new,
            cache_hits=tot_su2_hits,
            cache_hit_rate=round(tot_su2_hits / max(tot_su2_total, 1), 4),
            su2_core_hours=round(tot_su2_core_s / 3600.0, 3),
            gmsh_core_hours=round(tot_gmsh_core_s / 3600.0, 3),
            total_core_hours=round((tot_su2_core_s + tot_gmsh_core_s) / 3600.0, 3),
        ),
        tasks=tasks_summary,
    )
    (val_dir / "stage3_live_su2_results_v2.json").write_text(json.dumps(p3_doc, indent=2), encoding="utf-8")

    print("\n=== STAGE 3 LIVE SU2 SUMMARY ===", flush=True)
    for tid, td in tasks_summary.items():
        print(f"  -- {tid} --", flush=True)
        for arm in ARMS_P3:
            if arm in td["arms"]:
                a = td["arms"][arm]
                print(
                    f"    {arm:16s}: feas={str(a['is_feasible_found']):5s} | ff={str(a['first_feas_step']):>4s} | "
                    f"n_feas={a['n_feasible']:2d}/40 | best={str(a['best_fuel_kg']):>8s}kg | "
                    f"boom={str(a['best_boom_pa']):>6s}Pa | AR={str(a['best_ar']):>5s} | minV={a['min_violation']:.4f}",
                    flush=True,
                )

    if args.post_champions:
        run_stage32_champion_verification_v2(all_tasks, p3_doc, runner, args.lc_airframe, val_dir, HERE / "champions")


if __name__ == "__main__":
    main()
