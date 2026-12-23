"""Task 3.1: Online Real-Time SU2 Closed-Loop Optimization Runner (BroadSpeed-P3, Issue #34).

Executes 4 unseen broad-speed tasks x 4 algorithms x B=40 live half-model SU2 (lc_prod = 0.35 m):
  - DE_Constrained
  - TuRBO_Constrained
  - Standard_cEI
  - MSCA_v2_FrozenWinner (strictly SHA-256 verified Phase 2 winner, ZERO retraining/tuning)

All 4 arms share the EXACT same n_0 = 6 L0-legal real SU2 initial prefix per task.
Supports full step-by-step crash-resuming, cross-arm single-flight caching, L0 pre-gate
(L0_FAIL costs 0 SU2!), and strict separation of numerical failures from physical infeasibility.

Zero hardcoded filesystem paths.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
from pathlib import Path
import sys
import threading
import time
from typing import Any

import numpy as np
from scipy.spatial.distance import cdist
import torch

HERE = Path(__file__).resolve().parent
V52_DIR = HERE.parent
PKG_PARENT = V52_DIR.parent
P2_DIR = V52_DIR / "msca_p2"
for _p in (str(HERE), str(PKG_PARENT), str(P2_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52.evaluator.l0_gate import evaluate_l0_gate
from broad_speed_v52.evaluator.mission_tlar import TLARTask, evaluate_mission_tlar
from broad_speed_v52.evaluator.su2_broad_speed import SU2BroadSpeedRunner, now_iso
from broad_speed_env import (
    DIM_18D,
    VAR_NAMES_18D,
    encode_task_phys10d,
    project_legal_18d_u,
    u_to_design,
    u_to_x,
)
from gp_utils_p2 import CandidateMenu18D, safe_sobol_random
from baselines_p2 import (
    DEConstrainedRunner,
    MSCAv2Policy,
    StandardCEIPolicy,
    TuRBOConstrainedPolicy,
)
from p3_common import (
    BUDGET,
    LC_PROD_M,
    N_INIT,
    PRIMARY_SEED,
    SingleFlightSU2Evaluator,
    official_p3_tasks,
    verify_frozen_checkpoint,
)

RUNS_DIR = HERE / "runs"
VAL_DIR = HERE / "validation"
STATE_DIR = RUNS_DIR / "state"
ARMS = ("DE_Constrained", "TuRBO_Constrained", "Standard_cEI", "MSCA_v2_FrozenWinner")
_PRINT_LOCK = threading.Lock()


def _log(msg: str) -> None:
    with _PRINT_LOCK:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _get_baseline_ref_for_task(task: TLARTask) -> dict[str, Any] | None:
    base_json = V52_DIR / "datasets" / "source_160_evals" / "BS160_000.json"
    if not base_json.is_file():
        return None
    ev = json.loads(base_json.read_text(encoding="utf-8"))
    res = evaluate_mission_tlar(ev, task)
    return dict(
        design_id="v5.2_baseline_BS160_000",
        is_feasible=bool(res.is_feasible),
        MTOW_kg=round(float(res.MTOW_kg), 2) if res.MTOW_kg is not None else None,
        m_fuel_kg=round(float(res.m_fuel_kg), 2) if res.m_fuel_kg is not None else None,
        LD_cr=round(float(res.LD_cr), 4) if res.LD_cr is not None else None,
        SM=round(float(res.SM), 5) if res.SM is not None else None,
        TOFL_m=round(float(res.TOFL_m), 2) if res.TOFL_m is not None else None,
        dominant_constraint=res.dominant_constraint,
    )


def prepare_shared_init_prefix(
    evaluator: SingleFlightSU2Evaluator,
    task: TLARTask,
    task_idx: int,
    seed: int,
    concurrent: int = 4,
) -> dict[str, Any]:
    """Generate & evaluate n_0 = 6 L0-legal + real-SU2-OK shared initial designs."""
    init_file = STATE_DIR / f"init__{task.task_id}__s{seed}.json"
    if init_file.is_file():
        pack = json.loads(init_file.read_text(encoding="utf-8"))
        if len(pack["U"]) == N_INIT:
            _log(f"[INIT CACHED] {task.task_id} s={seed} loaded {N_INIT} real SU2 initial designs.")
            return pack

    _log(f"[INIT] Generating {N_INIT} L0-legal Sobol starting designs for {task.task_id} (s={seed})...")
    raw_cands = project_legal_18d_u(safe_sobol_random(DIM_18D, 256, seed=seed * 101 + task_idx * 17))
    l0_ok_cands: list[np.ndarray] = []
    for u in raw_cands:
        rep = evaluate_l0_gate(u_to_design(u), verify_manifold3d=True)
        if rep.passed:
            l0_ok_cands.append(u)
            if len(l0_ok_cands) >= 12:  # small reserve in case any extreme Sobol hits MESH_FAIL
                break

    if len(l0_ok_cands) < N_INIT:
        raise RuntimeError(f"Only found {len(l0_ok_cands)} L0+manifold3d valid init designs for {task.task_id}")

    U_ok, Y_ok, G4_ok, V_ok, infos_ok = [], [], [], [], []
    # Evaluate in parallel batches until we collect exactly N_INIT status=="OK" SU2 designs
    cursor = 0
    while len(U_ok) < N_INIT and cursor < len(l0_ok_cands):
        need = N_INIT - len(U_ok)
        batch = l0_ok_cands[cursor:cursor + min(need, concurrent)]
        with ThreadPoolExecutor(max_workers=min(concurrent, len(batch))) as ex:
            futs = [
                (cursor + bi, u, ex.submit(
                    evaluator.evaluate_design_on_task,
                    u_to_design(u), task, "shared_init", cursor + bi,
                ))
                for bi, u in enumerate(batch)
            ]
            for idx_b, u_b, fut in futs:
                y, g4, v, info, _ = fut.result()
                if info["status"] == "OK":
                    U_ok.append(u_b.tolist())
                    Y_ok.append(None if not math.isfinite(y) else float(y))
                    G4_ok.append([None if not math.isfinite(x) else float(x) for x in g4])
                    V_ok.append(float(v))
                    infos_ok.append(info)
                    _log(
                        f"  [INIT {len(U_ok)}/{N_INIT}] {task.task_id} idx={idx_b} | "
                        f"feas={info['is_feasible']} | MTOW={info['MTOW_kg']} kg | dom={info['dominant_constraint']}"
                    )
                else:
                    _log(f"  [INIT SKIP] {task.task_id} idx={idx_b} status={info['status']}")
        cursor += len(batch)

    if len(U_ok) < N_INIT:
        raise RuntimeError(f"Only {len(U_ok)}/{N_INIT} real SU2 init designs succeeded for {task.task_id}")

    pack = dict(
        task_id=task.task_id,
        seed=seed,
        U=U_ok[:N_INIT],
        Y=Y_ok[:N_INIT],
        G4=G4_ok[:N_INIT],
        V=V_ok[:N_INIT],
        infos=infos_ok[:N_INIT],
    )
    _atomic_write_json(init_file, pack)
    return pack


def _to_np_history(state: dict[str, Any]):
    U = np.asarray(state["U"], dtype=np.float64)
    Y = np.array([math.nan if v is None else float(v) for v in state["Y"]], dtype=np.float64)
    G4 = np.array([[math.nan if x is None else float(x) for x in row] for row in state["G4"]], dtype=np.float64)
    V = np.asarray(state["V"], dtype=np.float64)
    return U, Y, G4, V


def _better(y_a: float, v_a: float, y_b: float, v_b: float) -> bool:
    fa, fb = math.isfinite(y_a), math.isfinite(y_b)
    if fa and not fb:
        return True
    if fb and not fa:
        return False
    if fa and fb:
        return y_a < y_b
    return v_a < v_b


def run_one_arm_live(
    arm_name: str,
    task: TLARTask,
    task_idx: int,
    seed: int,
    init_pack: dict[str, Any],
    evaluator: SingleFlightSU2Evaluator,
    frozen_model,
    frozen_meta: dict[str, Any],
) -> dict[str, Any]:
    """Run one algorithm arm sequentially from t=N_INIT..BUDGET-1 with full step-level crash resume."""
    torch.set_num_threads(1)
    state_file = STATE_DIR / f"{task.task_id}__{arm_name}__s{seed}.json"

    if state_file.is_file():
        state = json.loads(state_file.read_text(encoding="utf-8"))
        if len(state["U"]) >= BUDGET:
            _log(f"[ARM CACHED] {task.task_id} | {arm_name} | s={seed} already at {len(state['U'])}/{BUDGET}")
            return state
        _log(f"[ARM RESUME] {task.task_id} | {arm_name} | s={seed} resuming at step {len(state['U'])}/{BUDGET}")
    else:
        state = dict(
            task_id=task.task_id,
            arm_name=arm_name,
            seed=seed,
            U=list(init_pack["U"]),
            Y=list(init_pack["Y"]),
            G4=list(init_pack["G4"]),
            V=list(init_pack["V"]),
            infos=list(init_pack["infos"]),
            step_meta=[],
            started_at=now_iso(),
            de_pop_state=None,
        )
        _atomic_write_json(state_file, state)

    tau_phys = encode_task_phys10d(task)
    menu_gen = CandidateMenu18D(dim=DIM_18D, n_global=128, n_local=128, seed=seed * 31 + task_idx * 7)

    # Instantiate policy matching Phase 2 verbatim
    if arm_name == "Standard_cEI":
        policy = StandardCEIPolicy(fit_hypers=True)
    elif arm_name == "TuRBO_Constrained":
        policy = TuRBOConstrainedPolicy(dim=DIM_18D, seed=seed + 13 * task_idx, fit_hypers=True)
        # Reconstruct TR state cleanly on resume
        for k in range(N_INIT, len(state["U"])):
            _, Y_p, _, V_p = _to_np_history(dict(U=state["U"][:k], Y=state["Y"][:k], G4=state["G4"][:k], V=state["V"][:k]))
            policy._update_tr(Y_p, V_p)
    elif arm_name == "MSCA_v2_FrozenWinner":
        policy = MSCAv2Policy(
            model=frozen_model,
            adapt_steps=int(frozen_meta["adapt_steps"]),
            inner_lr=float(frozen_meta["inner_lr"]),
            use_rollback=True,
            min_obs_adapt=6,
            fit_hypers=True,
            seed=seed + 13 * task_idx,
            hybrid_switch_step=frozen_meta.get("hybrid_switch_step"),
            hybrid_switch_nfeas=int(frozen_meta.get("hybrid_switch_nfeas", 4)),
            log_trace=True,
        )
    elif arm_name == "DE_Constrained":
        de_rng = np.random.default_rng(int(seed + 13 * task_idx) + 907)
        if state.get("de_pop_state") is not None:
            dps = state["de_pop_state"]
            pop_U = np.asarray(dps["pop_U"], dtype=np.float64)
            pop_Y = np.array([math.nan if v is None else float(v) for v in dps["pop_Y"]], dtype=np.float64)
            pop_V = np.asarray(dps["pop_V"], dtype=np.float64)
            de_ptr = int(dps["ptr"])
            # Advance RNG deterministically to resume point
            for _ in range(de_ptr):
                _ = de_rng.choice([j for j in range(N_INIT) if j != 0], size=2, replace=False)
                _ = de_rng.integers(0, DIM_18D)
                _ = de_rng.random(DIM_18D)
        else:
            pop_U = np.asarray(state["U"][:N_INIT], dtype=np.float64).copy()
            pop_Y = np.array([math.nan if v is None else float(v) for v in state["Y"][:N_INIT]], dtype=np.float64)
            pop_V = np.asarray(state["V"][:N_INIT], dtype=np.float64).copy()
            de_ptr = 0
    else:
        raise ValueError(f"Unknown arm: {arm_name}")

    while len(state["U"]) < BUDGET:
        step = len(state["U"])
        U_arr, Y_arr, G4_arr, V_arr = _to_np_history(state)

        t_dec = time.perf_counter()
        if arm_name == "DE_Constrained":
            i = de_ptr % N_INIT
            de_ptr += 1
            best_i = 0
            for j in range(1, N_INIT):
                if _better(pop_Y[j], pop_V[j], pop_Y[best_i], pop_V[best_i]):
                    best_i = j
            others = [j for j in range(N_INIT) if j != i]
            r1, r2 = de_rng.choice(others, size=2, replace=False)
            mutant = pop_U[i] + 0.6 * (pop_U[best_i] - pop_U[i]) + 0.6 * (pop_U[r1] - pop_U[r2])
            j_rand = int(de_rng.integers(0, DIM_18D))
            cross = de_rng.random(DIM_18D) < 0.8
            cross[j_rand] = True
            trial = np.where(cross, mutant, pop_U[i])
            trial = np.where(trial < 0.0, -trial, trial)
            trial = np.where(trial > 1.0, 2.0 - trial, trial)
            u_next = project_legal_18d_u(trial)
            if float(np.min(cdist(u_next[None, :], U_arr))) < 1e-6:
                u_next = project_legal_18d_u(u_next + de_rng.normal(0.0, 0.025, size=DIM_18D))
            meta = dict(decision_cpu_s=round(time.perf_counter() - t_dec, 4))
        else:
            menu = menu_gen.generate(U_arr, Y_arr, V_arr, step=step, budget=BUDGET)
            u_next, meta = policy.select(U_arr, Y_arr, G4_arr, V_arr, menu, tau_phys, step=step, budget=BUDGET)
            # Keep meta JSON-light
            meta = {
                k: v for k, v in meta.items()
                if k in ("selected_idx", "decision_cpu_s", "lambda_gate", "weights_active", "explore_ratio", "tr_length", "n_samp_feas")
            }

        design = u_to_design(u_next)
        y_n, g4_n, v_n, info_n, _ = evaluator.evaluate_design_on_task(design, task, arm_name, step)

        state["U"].append(u_next.tolist())
        state["Y"].append(None if not math.isfinite(y_n) else float(y_n))
        state["G4"].append([None if not math.isfinite(x) else float(x) for x in g4_n])
        state["V"].append(float(v_n))
        state["infos"].append(info_n)
        state["step_meta"].append(meta)

        if arm_name == "DE_Constrained":
            if _better(y_n, v_n, pop_Y[i], pop_V[i]):
                pop_U[i] = u_next.copy()
                pop_Y[i] = y_n
                pop_V[i] = v_n
            state["de_pop_state"] = dict(
                pop_U=pop_U.tolist(),
                pop_Y=[None if not math.isfinite(x) else float(x) for x in pop_Y],
                pop_V=pop_V.tolist(),
                ptr=de_ptr,
            )

        _atomic_write_json(state_file, state)

        # Crisp status line
        feas_vals = [v for v in state["Y"] if v is not None]
        best_mtow_t = (min(feas_vals) / 1000.0) if feas_vals else None
        prop_infos = state["infos"][N_INIT:]
        l0_rate = 100.0 * sum(1 for x in prop_infos if x.get("l0_passed")) / max(len(prop_infos), 1)
        feas_rate = 100.0 * sum(1 for x in prop_infos if x.get("is_feasible")) / max(len(prop_infos), 1)
        _log(
            f"[{task.task_id} | {arm_name:20s}] {step + 1:2d}/{BUDGET} | "
            f"status={info_n['status']:7s} | feas={str(info_n['is_feasible']):5s} | "
            f"best={f'{best_mtow_t:.1f}t' if best_mtow_t else 'NONE':>7s} | "
            f"feasRate={feas_rate:4.1f}% | L0={l0_rate:4.1f}% | "
            f"su2={info_n['timing'].get('su2_wall_s', 0):.0f}s hit={info_n['cache_hits']}"
        )

    state["finished_at"] = now_iso()
    _atomic_write_json(state_file, state)
    return state


def summarize_arm_state(state: dict[str, Any], baseline_ref: dict[str, Any] | None) -> dict[str, Any]:
    Y_raw = state["Y"]
    V_raw = state["V"]
    infos = state["infos"]

    best_mtow_curve = []
    min_viol_curve = []
    cur_best = math.inf
    cur_min_v = math.inf
    ttff = None
    best_idx = None

    for t in range(len(Y_raw)):
        yv = Y_raw[t]
        vv = float(V_raw[t])
        if vv < cur_min_v:
            cur_min_v = vv
        if yv is not None:
            if ttff is None:
                ttff = t + 1
            if float(yv) < cur_best:
                cur_best = float(yv)
                best_idx = t
        best_mtow_curve.append(round(cur_best / 1000.0, 3) if math.isfinite(cur_best) else None)
        min_viol_curve.append(round(cur_min_v, 5))

    if best_idx is None:
        best_idx = int(np.argmin(np.asarray(V_raw, dtype=float)))

    prop = infos[N_INIT:]
    status_counts: dict[str, int] = {}
    for x in prop:
        s = str(x.get("status", "UNKNOWN"))
        status_counts[s] = status_counts.get(s, 0) + 1

    l0_legal_prop = sum(1 for x in prop if x.get("l0_passed"))
    feas_prop = sum(1 for x in prop if x.get("is_feasible"))
    num_fail_prop = sum(1 for x in prop if x.get("numerical_failure"))
    cases_tot = sum(int(x.get("n_cases_total", 0)) for x in infos)
    cases_ok = sum(int(x.get("n_cases_ok", 0)) for x in infos)

    best_info = infos[best_idx]
    best_x18 = {nm: round(float(v), 5) for nm, v in zip(VAR_NAMES_18D, u_to_x(np.asarray(state["U"][best_idx])))}
    best_mtow_t = (float(Y_raw[best_idx]) / 1000.0) if Y_raw[best_idx] is not None else None
    delta_vs_base_t = None
    if best_mtow_t is not None and baseline_ref and baseline_ref.get("MTOW_kg") is not None:
        delta_vs_base_t = round(best_mtow_t - float(baseline_ref["MTOW_kg"]) / 1000.0, 2)

    return dict(
        arm_name=state["arm_name"],
        task_id=state["task_id"],
        seed=state["seed"],
        n_total=len(Y_raw),
        n_proposed=len(prop),
        ttff=ttff,
        ttff_pen=int(ttff) if ttff is not None else (BUDGET + 1),
        is_feasible_found=bool(best_mtow_t is not None),
        best_step_1idx=best_idx + 1,
        best_mtow_t=round(best_mtow_t, 2) if best_mtow_t is not None else None,
        best_fuel_t=round(float(best_info["m_fuel_kg"]) / 1000.0, 2) if best_info.get("m_fuel_kg") is not None else None,
        best_LD_cr=best_info.get("LD_cr"),
        best_SM=best_info.get("SM"),
        best_TOFL_m=best_info.get("TOFL_m"),
        delta_vs_v52_base_t=delta_vs_base_t,
        min_viol_b40=round(min_viol_curve[-1], 5),
        feas_count_proposed=feas_prop,
        feas_rate_proposed_pct=round(100.0 * feas_prop / max(len(prop), 1), 2),
        l0_legal_count_proposed=l0_legal_prop,
        l0_legal_rate_proposed_pct=round(100.0 * l0_legal_prop / max(len(prop), 1), 2),
        numerical_failure_count_proposed=num_fail_prop,
        proposed_status_counts=status_counts,
        total_su2_cases=cases_tot,
        ok_su2_cases=cases_ok,
        best_mtow_curve_t=best_mtow_curve,
        min_viol_curve=min_viol_curve,
        best_design_18d=best_x18,
        step_meta=state["step_meta"],
    )


def aggregate_ledger(ledger_path: Path) -> dict[str, Any]:
    if not ledger_path.is_file():
        return {}
    rows = [json.loads(ln) for ln in ledger_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    st_counts: dict[str, int] = {}
    l0_s = bool_s = gmsh_s = gmsh_core_s = su2_wall_s = su2_core_s = 0.0
    cache_hits = new_su2 = reused_recs = 0
    for r in rows:
        s = str(r.get("status"))
        st_counts[s] = st_counts.get(s, 0) + 1
        l0_s += float(r.get("l0_s", 0.0))
        bool_s += float(r.get("boolean_s", 0.0))
        gmsh_s += float(r.get("gmsh_s", 0.0))
        gmsh_core_s += float(r.get("gmsh_core_s", 0.0))
        su2_wall_s += float(r.get("su2_wall_s", 0.0))
        su2_core_s += float(r.get("su2_core_s", 0.0))
        cache_hits += int(r.get("cache_hits", 0))
        new_su2 += int(r.get("new_su2_runs", 0))
        if r.get("reused_record"):
            reused_recs += 1
    total_core_h = (l0_s + bool_s + gmsh_core_s + su2_core_s) / 3600.0
    tot_case_slots = cache_hits + new_su2
    return dict(
        total_requests=len(rows),
        reused_full_records=reused_recs,
        status_counts=st_counts,
        l0_s=round(l0_s, 2),
        boolean_s=round(bool_s, 2),
        gmsh_s=round(gmsh_s, 2),
        gmsh_core_s=round(gmsh_core_s, 2),
        su2_wall_s=round(su2_wall_s, 2),
        su2_core_s=round(su2_core_s, 2),
        total_core_hours=round(total_core_h, 3),
        cache_hits_cases=cache_hits,
        new_su2_cases=new_su2,
        cache_hit_rate_cases=round(cache_hits / max(tot_case_slots, 1), 4),
    )


def main():
    ap = argparse.ArgumentParser(description="BroadSpeed-P3 online real-time SU2 closed-loop runner.")
    ap.add_argument("--tasks", type=str, default="P3_M220_MidSup_HeavyLong")
    ap.add_argument("--seed", type=int, default=PRIMARY_SEED)
    ap.add_argument("--concurrent-arms", type=int, default=4)
    ap.add_argument("--ranks", type=int, default=4)
    ap.add_argument("--gmsh-threads", type=int, default=4)
    ap.add_argument("--lc-airframe", type=float, default=LC_PROD_M)
    ap.add_argument("--out-summary", type=Path, default=None)
    args = ap.parse_args()

    # 1. STRICT FROZEN CHECKPOINT VERIFICATION (fail fast before any CFD!)
    frozen_model, frozen_meta = verify_frozen_checkpoint()
    _log(
        f"[FROZEN VERIFIED] {frozen_meta['winner_arm_name']} | params={frozen_meta['n_params']} | "
        f"adapt_steps={frozen_meta['adapt_steps']} | sha256={frozen_meta['sha256']}"
    )

    all_tasks = official_p3_tasks()
    task_map = {t.task_id: (i, t) for i, t in enumerate(all_tasks)}
    req_ids = [s.strip() for s in args.tasks.split(",") if s.strip()]
    for tid in req_ids:
        if tid not in task_map:
            raise ValueError(f"Unknown task_id: {tid}. Valid: {list(task_map.keys())}")

    VAL_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    cache_dir = RUNS_DIR / "cache"
    work_dir = RUNS_DIR / "work"
    eval_recs_dir = RUNS_DIR / "eval_records"
    su2_ledger = RUNS_DIR / "p3_su2_cases_ledger.jsonl"
    eval_ledger = RUNS_DIR / "p3_eval_ledger.jsonl"

    runner = SU2BroadSpeedRunner(
        cache_dir=cache_dir,
        work_dir=work_dir,
        ledger_path=su2_ledger,
        ranks=args.ranks,
        gmsh_threads=args.gmsh_threads,
        lc_airframe=args.lc_airframe,
        use_warm_start=True,
    )
    evaluator = SingleFlightSU2Evaluator(
        runner=runner,
        eval_ledger_path=eval_ledger,
        eval_records_dir=eval_recs_dir,
    )

    t_all = time.perf_counter()
    results_by_task: dict[str, Any] = {}
    master_path = VAL_DIR / "p3_online_su2_results.json"
    if master_path.is_file():
        existing = json.loads(master_path.read_text(encoding="utf-8"))
        results_by_task = dict(existing.get("tasks", {}))

    for tid in req_ids:
        t_idx, task = task_map[tid]
        t_tk = time.perf_counter()
        _log(f"=== TASK START: {tid} (M={task.M_cr:.2f}, R={task.R_cr_km:.0f}km, pay={task.m_pay_kg/1000:.0f}t, TOFL<={task.TOFL_max_m:.0f}m, seed={args.seed}) ===")
        base_ref = _get_baseline_ref_for_task(task)
        if base_ref:
            _log(f"  [BASELINE v5.2] feas={base_ref['is_feasible']} | MTOW={base_ref['MTOW_kg']} kg | dom={base_ref['dominant_constraint']}")

        init_pack = prepare_shared_init_prefix(evaluator, task, t_idx, args.seed, concurrent=args.concurrent_arms)

        arm_states: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=min(args.concurrent_arms, len(ARMS))) as ex:
            futs = {
                ex.submit(
                    run_one_arm_live,
                    arm, task, t_idx, args.seed, init_pack, evaluator, frozen_model, frozen_meta,
                ): arm
                for arm in ARMS
            }
            for fut in as_completed(futs):
                anm = futs[fut]
                arm_states[anm] = fut.result()

        arm_summaries = {anm: summarize_arm_state(arm_states[anm], base_ref) for anm in ARMS}
        key = tid if args.seed == PRIMARY_SEED else f"{tid}__s{args.seed}"
        task_report = dict(
            task=task.to_dict(),
            seed=args.seed,
            baseline_v52=base_ref,
            elapsed_min=round((time.perf_counter() - t_tk) / 60.0, 2),
            arms=arm_summaries,
        )
        results_by_task[key] = task_report

        _log(f"=== TASK COMPLETE: {tid} ({task_report['elapsed_min']:.1f} min) ===")
        for anm in ARMS:
            sm = arm_summaries[anm]
            _log(
                f"  {anm:22s} | MTOW={str(sm['best_mtow_t']):>6s} t | Δv5.2={str(sm['delta_vs_v52_base_t']):>6s} t | "
                f"FeasRate={sm['feas_rate_proposed_pct']:5.1f}% | TTFF={str(sm['ttff']):>4s} | "
                f"L0={sm['l0_legal_rate_proposed_pct']:5.1f}% | NumFail={sm['numerical_failure_count_proposed']}"
            )

        # Persist incrementally after every task
        ledger_sum = aggregate_ledger(eval_ledger)
        master_doc = dict(
            schema="broad_speed_p3_online_su2_v1",
            updated_at=now_iso(),
            frozen_checkpoint=frozen_meta,
            lc_airframe=args.lc_airframe,
            n_init=N_INIT,
            budget=BUDGET,
            arms=list(ARMS),
            tasks=results_by_task,
            ledger_summary=ledger_sum,
        )
        _atomic_write_json(master_path, master_doc)
        _atomic_write_json(VAL_DIR / "p3_online_ledger_summary.json", ledger_sum)

        if args.out_summary is not None:
            _atomic_write_json(args.out_summary, dict(task=task_report, ledger_summary=ledger_sum))

    _log(f"ALL REQUESTED TASKS DONE in {(time.perf_counter()-t_all)/60.0:.2f} min.")


if __name__ == "__main__":
    main()
