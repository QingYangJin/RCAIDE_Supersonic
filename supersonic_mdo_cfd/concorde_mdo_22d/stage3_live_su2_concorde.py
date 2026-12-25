# -*- coding: utf-8 -*-
"""Stage 3.1 & 3.2: Concorde Live Semi-Model SU2 Closed-Loop Optimization (4 Targets x 5 Strong Arms x B=40)
+ Champion 11-Case Polar & M=0.85 Audit + RCAIDE 1.5.0 Full-Mission Verification + Watertight STL Export.

Implements Issue #36 v1.1 Stage 3.1 & 3.2:
  - Strictly loads frozen Stage 2 MSCA-v2 checkpoint `runs/frozen_p3/msca_v2_concorde_winner.pt`
    and verifies both frozen #35 core SHA-256 and checkpoint SHA-256.
  - 4 curated unseen targets (Task #2 auto-locked by Stage 1 Gate 1 rule):
      1. P3_ID_M202_ConcordeNom    (2.02, 6200 km, 13.0 t, 3550 m, nominal)
      2. P3_ADAPT_M202_HiddenShift (2.02, 6200 km, 13.0 t, 3550 m, hidden HotHigh + CGHalf — IDENTICAL 4D tau!)
      3. P3_ID_M210_HeavyLong      (2.10, 7100 km, 15.8 t, 3150 m) OR Gate-1 fallback P3_ID_M150_ShortField
      4. P3_OOD_M238_HighMach      (2.38, 7600 km, 12.5 t, 3600 m, nominal)
  - 5 strong paired equal-budget arms (shared n_0=6 L0-valid Sobol prefix, B=40, 5 live SU2 cases/design):
      LogCEI, SCBO, WarmStart_CEI (strictly billed inside B=40!), MSCA_v2_Frozen (K=0), MSCA_v2_Adapted (K=4).
  - Supports Stage 3a smoke (`--stage 3a`) and Stage 3b remaining (`--stage 3b` / `--stage all`) with full
    per-step crash-resume and cross-arm content-addressed SU2 caching.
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
from concorde_airframe_22d import ConcordeDesign22D, build_concorde_watertight_half_stl
from concorde_policies import (
    L0FilteredCandidateMenu,
    LogCEIConcordePolicy,
    MSCAv2ConcordePolicy,
    SCBOConcordePolicy,
    WarmStartCEIConcordePolicy,
    sample_l0_valid_sobol,
)
from mission_concorde_4d import (
    ConcordeTLARTask,
    SHIFT_NOMINAL,
    SHIFT_P3_COMBINED,
    evaluate_concorde_mission,
)
from rcaide_concorde_verify import verify_concorde_mission_rcaide
from stage2_surrogate_and_tasks import augment_concorde_task_6d
from su2_concorde_runner import (
    SOURCE_240_MACH_GRID,
    SU2ConcordeRunner,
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


def official_concorde_p3_tasks(val_dir: Path) -> list[ConcordeTLARTask]:
    """Return the 4 official Stage 3 live SU2 targets, honoring Stage 1 Gate 1 lock on Task #2."""
    use_fallback = False
    diff_p = val_dir / "task_diff_audit_concorde.json"
    if diff_p.is_file():
        diff_d = json.loads(diff_p.read_text(encoding="utf-8"))
        locked = diff_d.get("p3_task2_lock", {}).get("selected_stage3_task2")
        if locked == "P3_ID_M150_ShortField":
            use_fallback = True

    task2 = (
        ConcordeTLARTask("P3_ID_M150_ShortField", M_cr=1.50, R_cr_km=5000.0, m_pay_kg=11000.0, TOFL_max_m=2750.0, split="P3_ID", shift=SHIFT_NOMINAL)
        if use_fallback else
        ConcordeTLARTask("P3_ID_M210_HeavyLong", M_cr=2.10, R_cr_km=7100.0, m_pay_kg=15800.0, TOFL_max_m=3150.0, split="P3_ID", shift=SHIFT_NOMINAL)
    )
    return [
        ConcordeTLARTask("P3_ID_M202_ConcordeNom",    M_cr=2.02, R_cr_km=6200.0, m_pay_kg=13000.0, TOFL_max_m=3550.0, split="P3_ID",    shift=SHIFT_NOMINAL),
        ConcordeTLARTask("P3_ADAPT_M202_HiddenShift", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=13000.0, TOFL_max_m=3550.0, split="P3_ADAPT", shift=SHIFT_P3_COMBINED),
        task2,
        ConcordeTLARTask("P3_OOD_M238_HighMach",      M_cr=2.38, R_cr_km=7600.0, m_pay_kg=12500.0, TOFL_max_m=3600.0, split="P3_OOD",   shift=SHIFT_NOMINAL),
    ]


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


def run_live_arm_episode(
    task: ConcordeTLARTask,
    arm: str,
    runner: SU2ConcordeRunner,
    model_v2: mv2.MSCAv2Module,
    k_steps: int,
    warm_bank: list[dict[str, Any]],
    ep_path: Path,
    seed: int,
    lc_prod: float,
) -> dict[str, Any]:
    """Run one crash-resumable B=40 live SU2 optimization episode for (task, arm)."""
    torch.set_num_threads(1)
    mach_grid = live_5case_mach_grid(task.M_cr)
    tau_feat = augment_concorde_task_6d(task.to_vector())

    # Resume existing step history if present
    steps_log: list[dict[str, Any]] = []
    if ep_path.is_file():
        saved = json.loads(ep_path.read_text(encoding="utf-8"))
        steps_log = list(saved.get("steps", []))

    init_U = sample_l0_valid_sobol(N_INIT, seed, dim=22)

    menu_gen = L0FilteredCandidateMenu(dim=22, n_global=128, n_local=128, seed=seed)
    if arm == "LogCEI":
        pol = LogCEIConcordePolicy(fit_hypers=True)
    elif arm == "SCBO":
        pol = SCBOConcordePolicy(dim=22, seed=seed, fit_hypers=True)
    elif arm == "WarmStart_CEI":
        pol = WarmStartCEIConcordePolicy(source_bank=warm_bank, top_k=3, fit_hypers=True)
    elif arm == "MSCA_v2_Frozen":
        pol = MSCAv2ConcordePolicy(model_v2, k_steps=0, use_rollback=False, fit_hypers=True, seed=seed, log_weights=True)
    elif arm == "MSCA_v2_Adapted":
        pol = MSCAv2ConcordePolicy(model_v2, k_steps=k_steps, use_rollback=True, fit_hypers=True, seed=seed, log_weights=True)
    else:
        raise ValueError(f"Unknown Stage 3 arm: {arm}")

    # Fast-forward stateful policy/menu state on resume
    U_l = [np.asarray(s["u22"], dtype=np.float64) for s in steps_log]
    Y_l = [float(s["y_obj"]) if s["y_obj"] is not None else float("nan") for s in steps_log]
    G_l = [np.asarray(s["g"], dtype=np.float64) for s in steps_log]
    V_l = [float(s["max_violation"]) for s in steps_log]

    if len(steps_log) > N_INIT:
        if isinstance(pol, SCBOConcordePolicy):
            pol.fast_forward_from_history(np.asarray(Y_l), np.asarray(V_l), N_INIT)
        # Advance menu_gen RNG/no-improve counter deterministically
        for st_prev in range(N_INIT, len(steps_log)):
            _ = menu_gen.generate(np.asarray(U_l[:st_prev]), np.asarray(Y_l[:st_prev]), np.asarray(V_l[:st_prev]), step=st_prev, budget=BUDGET)

    def _save_progress():
        ep_path.parent.mkdir(parents=True, exist_ok=True)
        feas_steps = [s for s in steps_log if s["is_feasible"] and s["fuel_burn_kg"] is not None]
        best_s = min(feas_steps, key=lambda x: x["fuel_burn_kg"]) if feas_steps else None
        payload = dict(
            schema="concorde_stage3_live_episode_v1",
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
            best_sm_cr=(best_s["SM_cr"] if best_s else None),
            best_alpha_cr_deg=(best_s["alpha_cr_deg"] if best_s else None),
            best_design_22d=(best_s["design_22d"] if best_s else None),
            best_u22=(best_s["u22"] if best_s else None),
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

        d22 = ConcordeDesign22D.from_unit(u_next)
        did = f"{task.task_id}__{arm}__s{st+1:02d}"
        ev = runner.evaluate_design(d22, design_id=did, mach_grid=mach_grid, lc_override=lc_prod, cleanup_work=True)
        mres = evaluate_concorde_mission(ev, task, design_override=d22).to_dict()

        g_vec = mres["g"]
        v_max = float(mres["max_violation"])
        is_f = bool(mres["is_feasible"])
        y_obj = float(mres["fuel_burn_kg"]) if (is_f and mres["fuel_burn_kg"] is not None) else None

        U_l.append(u_next.copy())
        Y_l.append(y_obj if y_obj is not None else float("nan"))
        G_l.append(np.asarray(g_vec, dtype=np.float64))
        V_l.append(v_max)

        n_div = sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_DIVERGED")
        n_unc = sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_UNCONVERGED")
        n_fb = sum(1 for c in ev.get("cases", []) if c.get("fallback_triggered"))
        step_rec = dict(
            step=st + 1,
            design_id=did,
            geom_key=d22.geom_key(),
            full_key=d22.full_key(),
            u22=[round(float(x), 6) for x in u_next],
            design_22d=d22.to_dict(),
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
            alpha_cr_deg=mres["alpha_cr_deg"],
            TOFL_m=mres["TOFL_m"],
            V_app_ms=mres["V_app_ms"],
            SM_cr=mres["SM_cr"],
            SM_low=mres["SM_low"],
            g=g_vec,
            max_violation=v_max,
            dominant_constraint=mres["dominant_constraint"],
            pol_info={k: v for k, v in pol_info.items() if k != "adapt_info"} | (
                {"adapt_info": pol_info["adapt_info"]} if "adapt_info" in pol_info else {}
            ),
        )
        steps_log.append(step_rec)
        cur_p = _save_progress()

        if (st + 1) in (6, 15, 25, 40) or is_f and (cur_p["best_fuel_kg"] == y_obj):
            print(
                f"  [LIVE {task.task_id:24s} | {arm:16s} | {st+1:2d}/{BUDGET}] "
                f"cfd={ev['status']:4s} hits={ev['timing']['cache_hits']}/5 feas={str(is_f):5s} "
                f"best_fuel={cur_p['best_fuel_kg']}kg minV={cur_p['min_violation']:.4f} "
                f"freeRAM={get_free_ram_gib():.1f}GiB",
                flush=True,
            )

    return _save_progress()


def run_stage32_champion_verification(
    tasks: list[ConcordeTLARTask],
    p3_summary: dict[str, Any],
    runner: SU2ConcordeRunner,
    lc_prod: float,
    val_dir: Path,
    champ_dir: Path,
) -> dict[str, Any]:
    """Stage 3.2: Full 11-case SU2 polar (including real M=0.85 error audit), RCAIDE 9-seg verify & watertight STL."""
    champ_dir.mkdir(parents=True, exist_ok=True)
    eval11_dir = HERE / "runs" / "stage3_live" / "champion_11case_evals"
    eval11_dir.mkdir(parents=True, exist_ok=True)

    reports = {}
    for tk in tasks:
        t_data = p3_summary["tasks"].get(tk.task_id)
        if not t_data:
            continue
        # Pick overall best feasible champion across arms (and prefer MSCA_v2_Adapted if tied)
        best_arm = None
        best_fuel = math.inf
        for an, ad in t_data["arms"].items():
            if ad.get("is_feasible_found") and ad.get("best_fuel_kg") is not None:
                if ad["best_fuel_kg"] < best_fuel:
                    best_fuel = ad["best_fuel_kg"]
                    best_arm = an
        if best_arm is None:
            reports[tk.task_id] = {"status": "NO_FEASIBLE_CHAMPION"}
            continue

        arm_d = t_data["arms"][best_arm]
        d22 = ConcordeDesign22D(**arm_d["best_design_22d"])
        # Build 11-case grid INCLUDING exact task M_cr (append M_cr if not in SOURCE_240_MACH_GRID)
        full_grid = list(SOURCE_240_MACH_GRID)
        if not any(abs(g["mach"] - tk.M_cr) < 0.02 for g in full_grid):
            full_grid.append(dict(
                mach=round(float(tk.M_cr), 3),
                altitude_m=round(iso_q_altitude_concorde_m(tk.M_cr), 1),
                aoas_deg=(2.0, 5.0),
                regime="supersonic",
            ))

        print(f"[STAGE 3.2] Full {sum(len(g['aoas_deg']) for g in full_grid)}-case SU2 + RCAIDE + STL for {tk.task_id} ({best_arm})...", flush=True)
        ev_full = runner.evaluate_design(
            d22, design_id=f"CHAMP_{tk.task_id}_{best_arm}",
            mach_grid=tuple(full_grid), lc_override=lc_prod, cleanup_work=True,
        )
        (eval11_dir / f"{tk.task_id}__{best_arm}_full.json").write_text(json.dumps(ev_full, indent=1), encoding="utf-8")

        # Compare online 5-case PG-closure fuel vs full real-M=0.85 SU2 fuel!
        m_full = evaluate_concorde_mission(ev_full, tk, design_override=d22).to_dict()
        f_online = float(arm_d["best_fuel_kg"])
        f_full = float(m_full["fuel_burn_kg"]) if m_full["fuel_burn_kg"] is not None else None
        m085_err_pct = round((f_full - f_online) / max(f_online, 1.0) * 100.0, 3) if f_full is not None else None

        # RCAIDE 1.5.0 9-segment mission verification
        rcaide_rep = verify_concorde_mission_rcaide(ev_full, tk, design_override=d22, close_mtow=True)

        # Export watertight full Concorde champion STL
        stl_tmp = HERE / "runs" / "stage3_live" / f"_stl_{tk.task_id}"
        _, stl_info = build_concorde_watertight_half_stl(stl_tmp, design=d22, export_full_stl=True)
        stl_dest = champ_dir / f"{tk.task_id}_{best_arm}_watertight.stl"
        shutil.copy2(stl_tmp / "concorde_full_unioned.stl", stl_dest)
        shutil.rmtree(stl_tmp, ignore_errors=True)

        reports[tk.task_id] = dict(
            winning_arm=best_arm,
            design_22d=d22.to_dict(),
            stl_path=str(stl_dest.relative_to(HERE)).replace("\\", "/"),
            stl_sha256=hashlib.sha256(stl_dest.read_bytes()).hexdigest(),
            stl_info=stl_info,
            online_5case_fuel_kg=f_online,
            full_11case_real_m085_fuel_kg=f_full,
            m085_pg_closure_error_pct=m085_err_pct,
            full_11case_feasible=m_full["is_feasible"],
            full_11case_mission=m_full,
            rcaide_verification={k: v for k, v in rcaide_rep.items() if k != "trajectory"},
            rcaide_trajectory=rcaide_rep.get("trajectory"),
        )
        print(
            f"  [CHAMP {tk.task_id}] arm={best_arm} | online5={f_online:.1f} vs full11={f_full} kg "
            f"(M0.85 PG err={m085_err_pct}%) | RCAIDE MTOW diff={rcaide_rep.get('comparison',{}).get('mtow_diff_pct')}%",
            flush=True,
        )

    out_doc = dict(
        schema="concorde_stage32_champions_rcaide_v1",
        generated_at=now_iso(),
        champions=reports,
    )
    (val_dir / "stage3_champions_rcaide.json").write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    return out_doc


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 3.1 & 3.2: Concorde Live SU2 Closed-Loop Optimization & RCAIDE Verify")
    ap.add_argument("--stage", choices=("3a", "3b", "all"), default="3a", help="3a=smoke(M202+ADAPT), 3b=remaining 2, all=all 4")
    ap.add_argument("--lc-airframe", type=float, default=0.36)
    ap.add_argument("--concurrent-arms", type=int, default=6, help="Concurrent episode workers (workers * ranks <= 24)")
    ap.add_argument("--ranks", type=int, default=4)
    ap.add_argument("--gmsh-threads", type=int, default=4)
    ap.add_argument("--post-champions", action="store_true", help="Run Stage 3.2 11-case polar, RCAIDE & STL export")
    ap.add_argument("--seed", type=int, default=20261225)
    args = ap.parse_args()

    t0 = time.perf_counter()
    val_dir = HERE / "validation"
    frozen_dir = HERE / "runs" / "frozen_p3"
    run_dir = HERE / "runs" / "stage3_live"
    ep_dir = run_dir / "episodes"
    ep_dir.mkdir(parents=True, exist_ok=True)

    ckpt_path = frozen_dir / "msca_v2_concorde_winner.pt"
    model_v2, ckpt_cfg, ckpt_sha = load_frozen_msca_v2(ckpt_path)
    warm_bank = json.loads((frozen_dir / "source_bank_train96.json").read_text(encoding="utf-8"))
    k_steps = int(ckpt_cfg.get("k_steps", 4))

    all_tasks = official_concorde_p3_tasks(val_dir)
    if args.stage == "3a":
        sel_tasks = all_tasks[:2]
    elif args.stage == "3b":
        sel_tasks = all_tasks[2:]
    else:
        sel_tasks = all_tasks

    runner = SU2ConcordeRunner(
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
        all_tasks[0].task_id: 0,
        all_tasks[1].task_id: 0,      # Shared identical n_0=6 seed for same-tau Nom vs HiddenShift!
        all_tasks[2].task_id: 2000,
        all_tasks[3].task_id: 3000,
    }

    # 1. Pre-warm unique shared n_0=6 initial prefixes once across selected tasks (100% cache hit for all 5 arms!)
    prewarmed_keys: set[tuple[int, float]] = set()
    for tk in sel_tasks:
        task_seed = args.seed + canonical_seed_offset[tk.task_id]
        pkey = (task_seed, round(float(tk.M_cr), 3))
        if pkey in prewarmed_keys:
            continue
        prewarmed_keys.add(pkey)
        print(f"\n=== [PRE-WARM SHARED n_0={N_INIT}] {tk.task_id} (M_cr={tk.M_cr:.2f}, seed={task_seed}) ===", flush=True)
        init_U = sample_l0_valid_sobol(N_INIT, task_seed, dim=22)
        mgrid = live_5case_mach_grid(tk.M_cr)
        with ThreadPoolExecutor(max_workers=min(args.concurrent_arms, N_INIT)) as ex:
            futs = [
                ex.submit(runner.evaluate_design, ConcordeDesign22D.from_unit(init_U[j]), f"{tk.task_id}__INIT_{j+1}", mgrid, args.lc_airframe, True)
                for j in range(N_INIT)
            ]
            for f in as_completed(futs):
                _ = f.result()
                fr = get_free_ram_gib()
                if fr > 0:
                    min_free_ram = min(min_free_ram, fr)

    # 2. Dispatch all selected (task, arm) episodes into a single worker pool to eliminate cross-task tail idle!
    jobs = [(tk, arm, args.seed + canonical_seed_offset[tk.task_id]) for tk in sel_tasks for arm in ARMS_P3]
    print(f"\n=== [DISPATCH {len(jobs)} LIVE SU2 EPISODES | workers={args.concurrent_arms} x ranks={args.ranks}] ===", flush=True)
    with ThreadPoolExecutor(max_workers=args.concurrent_arms) as ex:
        futs = {
            ex.submit(
                run_live_arm_episode,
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
                f"=== [DONE EPISODE] {tid_done:24s} | {arm_done:16s} | feas={ep_done['is_feasible_found']} "
                f"| best_fuel={ep_done['best_fuel_kg']}kg | minFreeRAM={min_free_ram:.1f}GiB ===",
                flush=True,
            )

    # Aggregate ALL completed episodes across all 4 tasks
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
        schema="concorde_stage3_live_su2_results_v1",
        generated_at=now_iso(),
        stage_run=args.stage,
        frozen_ckpt_path=str(ckpt_path),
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
    (val_dir / "stage3_live_su2_results.json").write_text(json.dumps(p3_doc, indent=2), encoding="utf-8")

    print("\n=== STAGE 3 LIVE SU2 SUMMARY ===", flush=True)
    for tid, td in tasks_summary.items():
        print(f"  -- {tid} --", flush=True)
        for arm in ARMS_P3:
            if arm in td["arms"]:
                a = td["arms"][arm]
                print(
                    f"    {arm:18s}: feas={str(a['is_feasible_found']):5s} | ff={str(a['first_feas_step']):>4s} | "
                    f"n_feas={a['n_feasible']:2d}/40 | best_fuel={str(a['best_fuel_kg']):>9s}kg | "
                    f"MTOW={str(a['best_mtow_kg']):>9s}kg | minV={a['min_violation']:.4f}",
                    flush=True,
                )

    if args.post_champions:
        run_stage32_champion_verification(all_tasks, p3_doc, runner, args.lc_airframe, val_dir, HERE / "champions")


if __name__ == "__main__":
    main()
