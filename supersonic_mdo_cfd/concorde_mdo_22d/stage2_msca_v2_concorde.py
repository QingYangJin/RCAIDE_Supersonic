# -*- coding: utf-8 -*-
"""Stage 2.3: Frozen #35 MSCA-v2 Offline Meta-Training, 8-Arm 52-Task Benchmark & 5-Ablation Suite (Issue #36 v1.1).

Strictly reuses #35 finalized MSCA-v2 core (`msca_v2_frozen/msca_v2.py` & `gp_atoms_v2.py` — ZERO architecture edits,
NO geometric prior head Phi_theta, NO annealing gate lambda_theta).

Protocol (0 new SU2 runs; uses Stage 2.1 20D ARD GP aero surrogate + exact mission_concorde_4d.py):
  1. Build offline closed-loop regret-aligned prefix-replay bank + RGPE/WarmStart source bank strictly on Train_96.
  2. Meta-train MSCA-v2 (tau_dim=6, n_constraints=4, phi_dim=8, z_dim=16, hidden_dim=48, prox_lambda=0.05)
     with exact 2nd-order CAVIA/iMAML/MAML++ outer loop; early-stop & freeze strictly on Val_24 ->
     `runs/frozen_p3/msca_v2_concorde_winner.pt` (+ SHA-256).
  3. Main 8-arm benchmark across ALL 52 unseen test tasks (Test_ID_24 + Test_OOD_16 + Test_FastAdapt_12) x 3 seeds:
     Random_Sobol, DE_Constrained, SCBO, RGPE_Transfer_cEI, LogCEI, WarmStart_CEI (strictly inside B=40),
     MSCA_v2_Frozen (K=0), MSCA_v2_Adapted (K=4).
  4. 5 #35-aligned ablations on 32 representative tasks (12 ID + 8 OOD + 12 FastAdapt) x 2 seeds:
     w/o CAVIA Inner (K=0), w/o FiLM (Concat), w/o 4-Group (ScalarFeas), w/o iMAML (lambda=0),
     and N_train in {12, 24, 48, 96} + CPU per-step latency + break-even task count K*.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import copy
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
from scipy.stats import wilcoxon
import torch

HERE = Path(__file__).resolve().parent
FROZEN_DIR = HERE / "msca_v2_frozen"
for _p in (str(HERE), str(FROZEN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import gp_atoms_v2 as gpa
import msca_v2 as mv2
from concorde_airframe_22d import ConcordeDesign22D
from concorde_policies import (
    DEConstrainedConcorde,
    L0FilteredCandidateMenu,
    LogCEIConcordePolicy,
    MSCAv2ConcordePolicy,
    RGPETransferCEIPolicy,
    RandomSobolConcordePolicy,
    SCBOConcordePolicy,
    WarmStartCEIConcordePolicy,
    sample_l0_valid_sobol,
)
from mission_concorde_4d import ConcordeTLARTask, evaluate_concorde_mission
from stage2_surrogate_and_tasks import (
    ConcordeAeroSurrogate20D,
    augment_concorde_task_6d,
    task_dict_to_obj,
)
from su2_concorde_runner import now_iso

N_INIT = 6
BUDGET = 40
SEEDS_MAIN = [401, 402, 403]
SEEDS_ABL = [401, 402]
ARMS_MAIN = [
    "Random_Sobol",
    "DE_Constrained",
    "SCBO",
    "RGPE_Transfer_cEI",
    "LogCEI",
    "WarmStart_CEI",
    "MSCA_v2_Frozen",
    "MSCA_v2_Adapted",
]


def _bootstrap_ci(vals: list[float], n_boot: int = 2000, seed: int = 20261225) -> list[float] | None:
    arr = np.asarray([v for v in vals if v is not None and math.isfinite(v)], dtype=np.float64)
    if len(arr) < 2:
        return None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = np.mean(arr[idx], axis=1)
    return [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)]


def _wilcoxon_paired(a_vals: list[float], b_vals: list[float]) -> dict[str, Any]:
    diffs = np.asarray(
        [a - b for a, b in zip(a_vals, b_vals) if a is not None and b is not None and math.isfinite(a) and math.isfinite(b)],
        dtype=np.float64,
    )
    nz = diffs[np.abs(diffs) > 1e-12]
    if len(nz) < 4:
        return dict(n_pairs=int(len(diffs)), n_nz=int(len(nz)), mean_diff=(round(float(np.mean(diffs)), 4) if len(diffs) else None), p_two=None, p_less=None)
    try:
        _, p_two = wilcoxon(nz, alternative="two-sided", zero_method="wilcox")
        _, p_less = wilcoxon(nz, alternative="less", zero_method="wilcox")
        return dict(
            n_pairs=int(len(diffs)), n_nz=int(len(nz)),
            mean_diff=round(float(np.mean(diffs)), 4),
            p_two=float(p_two), p_less=float(p_less),
        )
    except Exception:
        return dict(n_pairs=int(len(diffs)), n_nz=int(len(nz)), mean_diff=round(float(np.mean(diffs)), 4), p_two=None, p_less=None)


def _holm_bonferroni(pvals: dict[str, float | None]) -> dict[str, float | None]:
    valid = [(k, v) for k, v in pvals.items() if v is not None and math.isfinite(v)]
    valid.sort(key=lambda x: x[1])
    m = len(valid)
    out: dict[str, float | None] = {k: None for k in pvals}
    running = 0.0
    for i, (k, p) in enumerate(valid):
        adj = min(1.0, p * (m - i))
        running = max(running, adj)
        out[k] = round(running, 6)
    return out


# ---------------------------------------------------------------------------
# Fast Surrogate Task Wrapper (pre-caches reference fuel & evaluates 22D unit points)
# ---------------------------------------------------------------------------
class SurrogateTaskEnv:
    def __init__(self, td: dict[str, Any], surr: ConcordeAeroSurrogate20D, ref_fuel_kg: float):
        self.td = td
        self.task = task_dict_to_obj(td)
        self.task_id = self.task.task_id
        self.split = str(td["split"])
        self.stratum = str(td.get("stratum", ""))
        self.shift_name = str(td.get("shift_name", "nominal"))
        self.d_w_to_train = float(td.get("d_w_to_train_min", 0.0))
        self.tau_4d = self.task.to_vector()
        self.tau_feat = augment_concorde_task_6d(self.tau_4d)
        self.surr = surr
        self.ref_fuel_kg = float(ref_fuel_kg)
        # Regime bucket from source feasibility rate (for Train_96 delta-library profiling only)
        fr = float(td.get("source_stats", {}).get("feas_rate", 0.25))
        self.regime = "tight" if fr < 0.14 else ("loose" if fr > 0.38 else "medium")

    def eval_one(self, u22: np.ndarray) -> tuple[float, np.ndarray, float, dict[str, Any]]:
        return self.surr.evaluate_22d_unit(u22, self.task)

    def eval_batch(self, U: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        n = len(U)
        Y = np.empty(n, dtype=np.float64)
        G = np.empty((n, 4), dtype=np.float64)
        V = np.empty(n, dtype=np.float64)
        for i in range(n):
            y, g, v, _ = self.eval_one(U[i])
            Y[i], G[i], V[i] = y, g, v
        return Y, G, V


# ---------------------------------------------------------------------------
# Offline Train_96 Replay Bank + RGPE / WarmStart Source Banks (strictly Train_96 only!)
# ---------------------------------------------------------------------------
def _concorde_delta_library(dom_frac: np.ndarray, regime: str) -> list[np.ndarray]:
    """Identical 5-profile zero-mean active-constraint reallocation library as #35 stage2_gp_ablations_v2.py."""
    df = np.asarray(dom_frac, dtype=np.float64)
    act_c = np.clip((df - 0.25) / 0.25, -0.75, 1.0)
    if regime == "tight":
        return [
            np.zeros(7, dtype=np.float64),
            np.concatenate([[-0.25, -0.4, 0.35], 0.65 * act_c]),
            np.concatenate([[-0.05, -0.4, 0.30], 0.50 * act_c]),
            np.concatenate([[-0.40, -0.4, 0.45], 0.80 * act_c + 0.08]),
            np.concatenate([[+0.15, +1.0, 0.25], 0.55 * act_c]),
        ]
    elif regime == "loose":
        return [
            np.zeros(7, dtype=np.float64),
            np.concatenate([[+0.55, -0.4, 0.10], 0.45 * act_c - 0.20]),
            np.concatenate([[+0.85, -0.4, 0.05], 0.35 * act_c - 0.30]),
            np.concatenate([[+0.30, -0.4, 0.15], 0.55 * act_c - 0.10]),
            np.concatenate([[+0.45, +1.0, 0.10], 0.40 * act_c - 0.15]),
        ]
    else:
        return [
            np.zeros(7, dtype=np.float64),
            np.concatenate([[+0.05, -0.4, 0.25], 0.55 * act_c]),
            np.concatenate([[+0.30, -0.4, 0.20], 0.50 * act_c - 0.08]),
            np.concatenate([[-0.20, -0.4, 0.30], 0.65 * act_c + 0.05]),
            np.concatenate([[+0.20, +1.0, 0.15], 0.45 * act_c]),
        ]


def _delta_to_weights_np(delta: np.ndarray) -> np.ndarray:
    c_max = math.log(4.0)
    w_ei = math.exp(c_max * math.tanh(float(delta[0])))
    w_exp = 1.5 / (1.0 + math.exp(-(float(delta[1]) - 4.0)))
    w_evr = math.exp(c_max * math.tanh(float(delta[2])))
    gam = np.exp(c_max * np.tanh(delta[3:]))
    return np.concatenate([[w_ei, w_exp, w_evr], gam])


def _closed_loop_eval_concorde(env: SurrogateTaskEnv, delta: np.ndarray, seed: int, budget: int = 30):
    w = _delta_to_weights_np(delta)
    init_U = sample_l0_valid_sobol(N_INIT, seed, dim=22)
    init_Y, init_G, init_V = env.eval_batch(init_U)
    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    mg = L0FilteredCandidateMenu(dim=22, n_global=64, n_local=64, seed=seed)
    for st in range(N_INIT, budget):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        menu = mg.generate(U_a, Y_a, V_a, step=st, budget=budget)
        atoms = gpa.compute_shared_scale_atoms(U_a, Y_a, G_a, V_a, menu, budget=budget, fit_hypers=False)
        if atoms["i_feas"] > 0.5:
            sc = w[0] * atoms["log_ei_std"] + w[1] * atoms["sig_f_std"] + atoms["log_pof_std"] @ w[3:]
        else:
            sc = w[2] * atoms["log_evr_std"] + atoms["log_pof_std"] @ w[3:]
        u_next = menu[int(np.argmax(sc))]
        y, g, v, _ = env.eval_one(u_next)
        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)

    U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
    feas = np.isfinite(Y_a)
    ref = env.ref_fuel_kg
    g_fin = (float(np.nanmin(Y_a[feas])) - ref) / ref * 100.0 if np.any(feas) else 65.0
    f20 = Y_a[:20][np.isfinite(Y_a[:20])]
    g_mid = (float(np.min(f20)) - ref) / ref * 100.0 if len(f20) > 0 else 65.0
    return 0.65 * g_fin + 0.35 * g_mid, U_a, Y_a, G_a, V_a


# ---------------------------------------------------------------------------
# ProcessPool Worker Context (Zero-GIL true 16-core parallelism on Windows!)
# ---------------------------------------------------------------------------
_W_SURR: ConcordeAeroSurrogate20D | None = None
_W_MODELS: dict[str, Any] = {}
_W_WARM: list[dict[str, Any]] = []
_W_RGPE: list[dict[str, Any]] = []


def _init_surr_worker(surr_path_str: str) -> None:
    global _W_SURR
    torch.set_num_threads(1)
    _W_SURR = ConcordeAeroSurrogate20D.load(Path(surr_path_str))


def _worker_refine_ref(args_t):
    td, ref0, probe_U = args_t
    env = SurrogateTaskEnv(td, _W_SURR, ref_fuel_kg=ref0)
    pY, _, _ = env.eval_batch(probe_U)
    f = pY[np.isfinite(pY)]
    ref_out = min(ref0, float(np.min(f))) if len(f) > 0 else ref0
    return td["task_id"], ref_out


def _worker_train96_one(args_t):
    ti, td, ref_f, probe_U, seed = args_t
    env = SurrogateTaskEnv(td, _W_SURR, ref_fuel_kg=ref_f)
    pY, pG, pV = env.eval_batch(probe_U)
    inf = ~np.isfinite(pY)
    dom = np.ones(4, dtype=np.float64) * 0.25
    if np.any(inf):
        worst = np.argmax(pG[inf], axis=1)
        dom = np.array([float(np.sum(worst == k)) for k in range(4)], dtype=np.float64)
        dom /= max(float(dom.sum()), 1.0)

    lib = _concorde_delta_library(dom, env.regime)
    scores = []
    best_traj = None
    best_sc = math.inf
    hist_best_u = None
    for mi, d_cand in enumerate(lib):
        sc1, U1, Y1, G1, V1 = _closed_loop_eval_concorde(env, d_cand, seed + 503 * ti, budget=30)
        sc2, _, _, _, _ = _closed_loop_eval_concorde(env, d_cand, seed + 503 * ti + 7777, budget=30)
        sc_avg = 0.5 * (sc1 + sc2)
        scores.append(sc_avg)
        if mi == 0:
            f0 = np.isfinite(Y1)
            hist_best_u = U1[int(np.where(f0)[0][np.argmin(Y1[f0])])] if np.any(f0) else U1[int(np.argmin(V1))]
        if sc_avg < best_sc:
            best_sc = sc_avg
            best_traj = (U1, Y1, G1, V1)

    U_a, Y_a, G_a, V_a = best_traj
    all_U = np.vstack([U_a, probe_U[:32]])
    all_Y = np.concatenate([Y_a, pY[:32]])
    f_all = np.isfinite(all_Y)
    best_u_ws = all_U[int(np.where(f_all)[0][np.argmin(all_Y[f_all])])] if np.any(f_all) else hist_best_u

    gp_f = gpa.FastGP(fit_hypers=False).fit(U_a[np.isfinite(Y_a)], gpa.rank_normal_transform(Y_a[np.isfinite(Y_a)])) if np.sum(np.isfinite(Y_a)) >= 3 else None
    gp_v = gpa.FastGP(fit_hypers=False).fit(U_a[np.isfinite(V_a)], V_a[np.isfinite(V_a)]) if np.sum(np.isfinite(V_a)) >= 3 else None
    gp_g = [
        (gpa.FastGP(fit_hypers=False).fit(U_a[np.isfinite(G_a[:, k])], G_a[np.isfinite(G_a[:, k]), k]) if np.sum(np.isfinite(G_a[:, k])) >= 3 else None)
        for k in range(4)
    ]

    scores_np = np.asarray(scores, dtype=np.float64)
    s_min = float(np.min(scores_np))
    s_scale = max(float(np.std(scores_np)), 0.5)
    w_boltz = np.exp(-np.clip((scores_np - s_min) / (0.30 * s_scale), 0.0, 20.0))
    w_boltz /= np.sum(w_boltz)
    target_delta = np.sum(w_boltz[:, None] * np.asarray(lib), axis=0)

    stages = []
    for t_cut, q_end in [(6, 14), (10, 18), (16, 24), (22, 30)]:
        sup = mv2.build_prefix_replay_splits(
            U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut],
            budget=BUDGET, seed=seed + 37 * ti + t_cut, n_train_splits=3, fit_hypers=False,
        )
        q_mg = L0FilteredCandidateMenu(dim=22, n_global=48, n_local=48, seed=seed + 131 * ti + t_cut)
        U_qm = q_mg.generate(U_a[:t_cut], Y_a[:t_cut], V_a[:t_cut], step=t_cut, budget=BUDGET)
        U_q = np.vstack([U_qm, U_a[t_cut:q_end]])
        Y_q, G_q, V_q = env.eval_batch(U_q)
        atoms_q = gpa.compute_shared_scale_atoms(
            U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut],
            U_q, budget=BUDGET, fit_hypers=False,
        )
        u_q = mv2.compute_heldout_utility(Y_a[:t_cut], V_a[:t_cut], Y_q, V_q)
        if sup:
            stages.append(dict(support=sup, query=[dict(atoms=atoms_q, u_star=u_q)]))

    return ti, dict(
        replay=dict(task_id=env.task_id, tau_feat=env.tau_feat, regime=env.regime, target_delta=target_delta, stages=stages),
        warm=dict(task_id=env.task_id, tau_feat=env.tau_feat.tolist(), best_u=best_u_ws.tolist()),
        rgpe=dict(task_id=env.task_id, tau_feat=env.tau_feat, gp_f=gp_f, gp_v=gp_v, gp_g=gp_g),
    )


def _init_bench_worker(surr_path_str: str, model_specs: list, warm_bank: list, rgpe_bank: list, k_steps: int) -> None:
    global _W_SURR, _W_MODELS, _W_WARM, _W_RGPE
    torch.set_num_threads(1)
    _W_SURR = ConcordeAeroSurrogate20D.load(Path(surr_path_str))
    _W_WARM = warm_bank
    _W_RGPE = rgpe_bank
    _W_MODELS = {"k_steps": int(k_steps)}
    for mkey, cfg, sd in model_specs:
        m = mv2.MSCAv2Module(
            tau_dim=6, n_constraints=4, phi_dim=8, z_dim=16, hidden_dim=48,
            max_k=5, init_alpha=0.25, prox_lambda=float(cfg["prox_lambda"]),
            use_film=bool(cfg["use_film"]), task_mode="normal",
            constraint_mode=str(cfg["constraint_mode"]),
            tau_dropout=0.0, tau_noise_std=0.0,
        )
        m.load_state_dict(sd)
        m.eval()
        _W_MODELS[mkey] = m


def _worker_run_episode(args_t):
    td, ref_f, arm, sd, log_w = args_t
    env = SurrogateTaskEnv(td, _W_SURR, ref_fuel_kg=ref_f)
    return run_concorde_episode(env, arm, sd, _W_MODELS, _W_WARM, _W_RGPE, fit_hypers=False, log_weights=log_w)


def build_train96_banks(train_envs: list[SurrogateTaskEnv], surr_path: Path, seed: int = 20261225, workers: int = 16):
    """Build (replay_bank, warmstart_bank, rgpe_source_gps) strictly on Train_96 via zero-GIL ProcessPool."""
    t0 = time.perf_counter()
    probe_U = sample_l0_valid_sobol(160, seed + 4242, dim=22)
    replay_bank = [None] * len(train_envs)
    warm_bank = [None] * len(train_envs)
    rgpe_bank = [None] * len(train_envs)
    done = 0
    work_items = [(ti, env.td, env.ref_fuel_kg, probe_U, seed) for ti, env in enumerate(train_envs)]
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_surr_worker, initargs=(str(surr_path),)) as ex:
        futs = [ex.submit(_worker_train96_one, item) for item in work_items]
        for f in as_completed(futs):
            ti, res = f.result()
            replay_bank[ti] = res["replay"]
            warm_bank[ti] = res["warm"]
            rgpe_bank[ti] = res["rgpe"]
            done += 1
            if done % 16 == 0 or done == len(train_envs):
                print(f"  [BANK Train_96] {done}/{len(train_envs)} done ({time.perf_counter()-t0:.1f}s)", flush=True)
    return replay_bank, warm_bank, rgpe_bank


# ---------------------------------------------------------------------------
# Episode Runner (Shared n_0=6 L0-valid Sobol prefix, B=40)
# ---------------------------------------------------------------------------
def run_concorde_episode(
    env: SurrogateTaskEnv,
    arm: str,
    seed: int,
    models: dict[str, Any],
    warm_bank: list[dict[str, Any]],
    rgpe_bank: list[dict[str, Any]],
    fit_hypers: bool = False,
    log_weights: bool = False,
) -> dict[str, Any]:
    torch.set_num_threads(1)
    init_U = sample_l0_valid_sobol(N_INIT, seed, dim=22)
    init_Y, init_G, init_V = env.eval_batch(init_U)
    step_latencies_ms: list[float] = []
    weight_trace: list[dict[str, Any]] = []
    flips = pos_flips = adapt_acc = 0

    if arm == "DE_Constrained":
        de = DEConstrainedConcorde(dim=22, pop_size=6, seed=seed)
        U_all, Y_all, G_all, V_all = de.run_episode(env.eval_one, init_U, init_Y, init_G, init_V, budget=BUDGET)
    else:
        menu_gen = L0FilteredCandidateMenu(dim=22, n_global=128, n_local=128, seed=seed)
        if arm == "Random_Sobol":
            pol = RandomSobolConcordePolicy(seed=seed)
        elif arm == "LogCEI":
            pol = LogCEIConcordePolicy(fit_hypers=fit_hypers)
        elif arm == "SCBO":
            pol = SCBOConcordePolicy(dim=22, seed=seed, fit_hypers=fit_hypers)
        elif arm == "RGPE_Transfer_cEI":
            pol = RGPETransferCEIPolicy(source_gps=rgpe_bank, top_m_sources=12, fit_hypers=fit_hypers, seed=seed)
        elif arm == "WarmStart_CEI":
            pol = WarmStartCEIConcordePolicy(source_bank=warm_bank, top_k=3, fit_hypers=fit_hypers)
        elif arm == "MSCA_v2_Frozen":
            pol = MSCAv2ConcordePolicy(models["v2_full"], k_steps=0, use_rollback=False, fit_hypers=fit_hypers, seed=seed, log_weights=log_weights)
        elif arm == "MSCA_v2_Adapted":
            pol = MSCAv2ConcordePolicy(models["v2_full"], k_steps=models.get("k_steps", 4), use_rollback=True, fit_hypers=fit_hypers, seed=seed, log_weights=log_weights)
        elif arm in models:
            # Ablation variant model
            pol = MSCAv2ConcordePolicy(models[arm], k_steps=models.get("k_steps", 4), use_rollback=True, fit_hypers=fit_hypers, seed=seed, log_weights=log_weights)
        else:
            raise ValueError(f"Unknown arm: {arm}")

        U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
        for st in range(N_INIT, BUDGET):
            U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
            ts0 = time.perf_counter()
            menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
            u_next, info = pol.select(U_a, Y_a, G_a, V_a, menu, env.tau_feat, step=st, budget=BUDGET)
            step_latencies_ms.append((time.perf_counter() - ts0) * 1000.0)
            y, g, v, _ = env.eval_one(u_next)
            if info.get("flipped") and "frozen_idx" in info:
                flips += 1
                yf, _, vf, _ = env.eval_one(menu[int(info["frozen_idx"])])
                f_ok, ff = math.isfinite(y), math.isfinite(yf)
                if (f_ok and not ff) or (f_ok and ff and y < yf) or ((not f_ok) and (not ff) and v < vf):
                    pos_flips += 1
            ai = info.get("adapt_info")
            if isinstance(ai, dict) and ai.get("adapted"):
                adapt_acc += 1
            U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)

        U_all, Y_all, G_all, V_all = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        if log_weights and hasattr(pol, "weight_trace"):
            weight_trace = pol.weight_trace

    feas = np.isfinite(Y_all)
    good = np.where(feas)[0]
    hit = len(good) > 0
    ff_pen = int(good[0] + 1) if hit else (BUDGET + 1)
    ref = env.ref_fuel_kg

    # Per-step best-so-far fuel & violation curves (length BUDGET = 40)
    best_fuel_curve = []
    best_gap_curve = []
    min_viol_curve = []
    cur_bf = math.inf
    cur_mv = math.inf
    for i in range(BUDGET):
        if feas[i] and Y_all[i] < cur_bf:
            cur_bf = float(Y_all[i])
        if math.isfinite(V_all[i]) and V_all[i] < cur_mv:
            cur_mv = float(V_all[i])
        best_fuel_curve.append(round(cur_bf, 1) if math.isfinite(cur_bf) else None)
        best_gap_curve.append(round((cur_bf - ref) / ref * 100.0, 3) if math.isfinite(cur_bf) else None)
        min_viol_curve.append(round(cur_mv, 5) if math.isfinite(cur_mv) else 1.0)

    nodes = {}
    for B in (12, 20, 30, 40):
        bf = best_fuel_curve[B - 1]
        nodes[f"B{B}"] = dict(
            hit=(bf is not None),
            best_fuel_kg=bf,
            rel_gap_pct=best_gap_curve[B - 1],
            min_viol=min_viol_curve[B - 1],
        )

    out = dict(
        task_id=env.task_id, split=env.split, stratum=env.stratum, shift_name=env.shift_name,
        d_w_to_train=env.d_w_to_train, seed=seed, arm=arm,
        hit=hit, first_feas_pen=ff_pen, feas_rate=round(float(np.mean(feas)), 4),
        min_viol=min_viol_curve[-1], best_fuel_kg=best_fuel_curve[-1],
        rel_gap_pct=best_gap_curve[-1],
        penalized_gap_pct=(best_gap_curve[-1] if best_gap_curve[-1] is not None else 65.0),
        flips=flips, pos_flips=pos_flips, adapt_acc=adapt_acc,
        mean_step_ms=(round(float(np.mean(step_latencies_ms)), 2) if step_latencies_ms else 0.0),
        nodes=nodes,
        best_gap_curve=best_gap_curve,
        min_viol_curve=min_viol_curve,
    )
    if log_weights:
        out["weight_trace"] = weight_trace
    return out


# ---------------------------------------------------------------------------
# Meta-Training Frozen #35 MSCA-v2 (Exact 2nd-Order + Val_24 Early Stopping)
# ---------------------------------------------------------------------------
def train_msca_v2_concorde(
    replay_bank: list[dict[str, Any]],
    val_envs: list[SurrogateTaskEnv],
    surr_path: Path,
    name: str,
    use_film: bool = True,
    prox_lambda: float = 0.05,
    constraint_mode: str = "four_class",
    k_steps: int = 4,
    epochs: int = 50,
    lr: float = 3e-3,
    seed: int = 20261225,
    workers: int = 16,
) -> tuple[mv2.MSCAv2Module, dict[str, Any]]:
    t0 = time.perf_counter()
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)

    model = mv2.MSCAv2Module(
        tau_dim=6, n_constraints=4, phi_dim=8, z_dim=16, hidden_dim=48,
        max_k=5, init_alpha=0.25, prox_lambda=prox_lambda,
        use_film=use_film, task_mode="normal", constraint_mode=constraint_mode,
        tau_dropout=0.20, tau_noise_std=0.05,
    )
    film_params, bias_params, other_params = [], [], []
    for pname, p in model.named_parameters():
        if pname == "w_head.bias":
            bias_params.append(p)
        elif pname.startswith(("task_enc", "film")):
            film_params.append(p)
        else:
            other_params.append(p)
    opt = torch.optim.Adam([
        {"params": film_params, "lr": lr * 2.5, "weight_decay": 2e-4},
        {"params": other_params, "lr": lr, "weight_decay": 5e-4},
        {"params": bias_params, "lr": lr * 0.20, "weight_decay": 0.0},
    ])
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs, eta_min=3e-4)

    best_val = math.inf
    best_state = copy.deepcopy(model.state_dict())
    best_ep = 0
    val_history = []

    for ep in range(1, epochs + 1):
        model.train()
        order = rng.permutation(len(replay_bank))
        bs = min(8, len(order))
        for b0 in range(0, len(order), bs):
            opt.zero_grad()
            losses = []
            for idx in order[b0:b0 + bs]:
                tb = replay_bank[int(idx)]
                st = tb["stages"][int(rng.integers(0, len(tb["stages"])))]
                td = tb.get("target_delta")
                if constraint_mode == "scalar_feas" and td is not None:
                    td = td.copy()
                    td[3:] = float(np.mean(td[3:]))
                l_t = mv2.outer_meta_loss_task(
                    model, st["support"], st["query"], tb["tau_feat"],
                    k_steps=k_steps, use_msl=True, second_order=True,
                    target_delta=td, cl_weight=2.0,
                )
                losses.append(l_t)
            loss = torch.stack(losses).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
        sched.step()

        if ep in (25, epochs):
            model.eval()
            val_scores = []
            mspec = [("v2_full", dict(use_film=use_film, prox_lambda=prox_lambda, constraint_mode=constraint_mode),
                      {k: v.detach().cpu() for k, v in model.state_dict().items()})]
            with ProcessPoolExecutor(max_workers=min(workers, len(val_envs)), initializer=_init_bench_worker,
                                     initargs=(str(surr_path), mspec, [], [], k_steps)) as ex:
                futs = [
                    ex.submit(_worker_run_episode, (ve.td, ve.ref_fuel_kg, "MSCA_v2_Adapted", seed + 900 + vi, False))
                    for vi, ve in enumerate(val_envs)
                ]
                for f in as_completed(futs):
                    r = f.result()
                    g40 = r["nodes"]["B40"]["rel_gap_pct"]
                    g20 = r["nodes"]["B20"]["rel_gap_pct"]
                    val_scores.append((g40 if g40 is not None else 65.0) + 0.35 * (g20 if g20 is not None else 65.0))
            v_sc = float(np.mean(val_scores))
            val_history.append(dict(epoch=ep, val_score=round(v_sc, 4)))
            if v_sc < best_val:
                best_val = v_sc
                best_state = copy.deepcopy(model.state_dict())
                best_ep = ep

    model.load_state_dict(best_state)
    model.eval()
    return model, dict(
        name=name, n_train_tasks=len(replay_bank), use_film=use_film, prox_lambda=prox_lambda,
        constraint_mode=constraint_mode, k_steps=k_steps, epochs=epochs, best_epoch=best_ep,
        val_score=round(best_val, 4), val_history=val_history,
        learned_alphas=[round(float(x), 4) for x in model.get_alphas(k_steps).detach().numpy()],
        elapsed_s=round(time.perf_counter() - t0, 2),
        n_params=model.n_params(),
    )


def summarize_split_results(episodes: list[dict[str, Any]], arms: list[str], split_filter: str | None = None) -> dict[str, Any]:
    sub = [e for e in episodes if (split_filter is None or e["split"] == split_filter)]
    by_arm: dict[str, list[dict[str, Any]]] = {a: [] for a in arms}
    for e in sub:
        if e["arm"] in by_arm:
            by_arm[e["arm"]].append(e)

    arm_stats: dict[str, dict[str, Any]] = {}
    task_means_pen: dict[str, dict[str, float]] = {a: {} for a in arms}
    task_means_fuel: dict[str, dict[str, float]] = {a: {} for a in arms}

    for a in arms:
        lst = by_arm[a]
        if not lst:
            continue
        tids = sorted({e["task_id"] for e in lst})
        for tid in tids:
            te = [e for e in lst if e["task_id"] == tid]
            task_means_pen[a][tid] = float(np.mean([e["penalized_gap_pct"] for e in te]))
            fs = [e["best_fuel_kg"] for e in te if e["best_fuel_kg"] is not None]
            task_means_fuel[a][tid] = float(np.mean(fs)) if fs else float("nan")

        pen_vals = [e["penalized_gap_pct"] for e in lst]
        feas_gaps = [e["rel_gap_pct"] for e in lst if e["rel_gap_pct"] is not None]
        hit_rate = float(np.mean([1.0 if e["hit"] else 0.0 for e in lst]))
        ff_mean = float(np.mean([e["first_feas_pen"] for e in lst]))
        b20_pen = [e["nodes"]["B20"]["rel_gap_pct"] if e["nodes"]["B20"]["rel_gap_pct"] is not None else 65.0 for e in lst]

        # Convergence curve (mean penalized gap at each step 1..40)
        pen_curve = []
        hit_curve = []
        for s_idx in range(BUDGET):
            vals_s = [e["best_gap_curve"][s_idx] if e["best_gap_curve"][s_idx] is not None else 65.0 for e in lst]
            pen_curve.append(round(float(np.mean(vals_s)), 3))
            hit_curve.append(round(float(np.mean([1.0 if e["best_gap_curve"][s_idx] is not None else 0.0 for e in lst])), 4))

        arm_stats[a] = dict(
            n_episodes=len(lst),
            n_tasks=len(tids),
            hit_rate=round(hit_rate, 4),
            first_feas_pen_mean=round(ff_mean, 2),
            b20_pen_gap_mean=round(float(np.mean(b20_pen)), 3),
            b40_pen_gap_mean=round(float(np.mean(pen_vals)), 3),
            b40_pen_gap_median=round(float(np.median(pen_vals)), 3),
            b40_pen_gap_ci95=_bootstrap_ci(pen_vals),
            b40_feas_gap_mean=(round(float(np.mean(feas_gaps)), 3) if feas_gaps else None),
            b40_min_viol_mean=round(float(np.mean([e["min_viol"] for e in lst])), 5),
            mean_step_ms=round(float(np.mean([e["mean_step_ms"] for e in lst])), 2),
            flips_total=int(sum(e["flips"] for e in lst)),
            pos_flips_total=int(sum(e["pos_flips"] for e in lst)),
            adapt_acc_total=int(sum(e["adapt_acc"] for e in lst)),
            pen_gap_curve=pen_curve,
            hit_rate_curve=hit_curve,
        )

    # Paired task-level Wilcoxon tests: MSCA_v2_Adapted vs every other arm
    wilcoxon_vs_adapted = {}
    if "MSCA_v2_Adapted" in arm_stats:
        tids_common = sorted(task_means_pen["MSCA_v2_Adapted"].keys())
        a_vec = [task_means_pen["MSCA_v2_Adapted"][t] for t in tids_common]
        raw_p_two = {}
        for other in arms:
            if other == "MSCA_v2_Adapted" or other not in arm_stats:
                continue
            b_vec = [task_means_pen[other][t] for t in tids_common]
            w = _wilcoxon_paired(a_vec, b_vec)
            wilcoxon_vs_adapted[other] = w
            raw_p_two[other] = w["p_two"]
        holm = _holm_bonferroni(raw_p_two)
        for other in wilcoxon_vs_adapted:
            wilcoxon_vs_adapted[other]["p_holm"] = holm[other]

    return dict(arms=arm_stats, wilcoxon_task_level_vs_adapted=wilcoxon_vs_adapted)


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 2.3: Frozen MSCA-v2 Concorde Meta-Training, 8-Arm & 5-Ablation")
    ap.add_argument("--val-dir", type=Path, default=HERE / "validation")
    ap.add_argument("--frozen-dir", type=Path, default=HERE / "runs" / "frozen_p3")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--epochs", type=int, default=50)
    ap.add_argument("--k-steps", type=int, default=4)
    ap.add_argument("--seed", type=int, default=20261225)
    args = ap.parse_args()

    t_all = time.perf_counter()
    surr_path = args.val_dir / "stage2_aero_gp_20d.json"
    surr = ConcordeAeroSurrogate20D.load(surr_path)
    suite = json.loads((args.val_dir / "tasks_172_concorde.json").read_text(encoding="utf-8"))

    # Compute fast high-coverage reference fuel_burn_kg per task (from 240 source configs + 256 Sobol probes)
    print(f"[STAGE 2.3] Computing consistent reference fuel anchors across all 172 tasks (ProcessPool workers={args.workers})...", flush=True)
    probe_ref_U = sample_l0_valid_sobol(256, args.seed + 1111, dim=22)

    def _make_envs(td_list: list[dict[str, Any]]) -> list[SurrogateTaskEnv]:
        envs = []
        for td in td_list:
            src_best = td.get("source_stats", {}).get("best_source_fuel_kg")
            ref_f = float(src_best) if (src_best is not None and src_best > 1000.0) else 85000.0
            envs.append(SurrogateTaskEnv(td, surr, ref_fuel_kg=ref_f))
        return envs

    train_envs = _make_envs(suite["splits"]["Train_96"])
    val_envs = _make_envs(suite["splits"]["Val_24"])
    id_envs = _make_envs(suite["splits"]["Test_ID_24"])
    ood_envs = _make_envs(suite["splits"]["Test_OOD_16"])
    fa_envs = _make_envs(suite["splits"]["Test_FastAdapt_12"])
    test_52 = id_envs + ood_envs + fa_envs

    # Refine reference fuel on val_24 & test_52 via zero-GIL ProcessPool
    env_by_id = {e.task_id: e for e in (val_envs + test_52)}
    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_surr_worker, initargs=(str(surr_path),)) as ex:
        for tid, rf in ex.map(_worker_refine_ref, [(e.td, e.ref_fuel_kg, probe_ref_U) for e in (val_envs + test_52)]):
            env_by_id[tid].ref_fuel_kg = rf

    # 1. Build Train_96 replay bank, WarmStart bank, and RGPE source bank
    print(f"[STAGE 2.3] Building Train_96 replay/WarmStart/RGPE banks (workers={args.workers})...", flush=True)
    replay_bank, warm_bank, rgpe_bank = build_train96_banks(train_envs, surr_path, seed=args.seed, workers=args.workers)
    args.frozen_dir.mkdir(parents=True, exist_ok=True)
    (args.frozen_dir / "source_bank_train96.json").write_text(json.dumps(warm_bank, indent=1), encoding="utf-8")

    # 2. Train winning frozen #35 MSCA-v2 on Train_96, early-stopped strictly on Val_24
    print(f"[STAGE 2.3] Meta-training frozen #35 MSCA-v2 on Train_96 (epochs={args.epochs}, K={args.k_steps})...", flush=True)
    m_full, full_train_info = train_msca_v2_concorde(
        replay_bank, val_envs, surr_path, name="MSCA_v2_Full",
        use_film=True, prox_lambda=0.05, constraint_mode="four_class",
        k_steps=args.k_steps, epochs=args.epochs, seed=args.seed, workers=args.workers,
    )
    ckpt_cfg = dict(
        tau_dim=6, n_constraints=4, phi_dim=8, z_dim=16, hidden_dim=48,
        max_k=5, prox_lambda=0.05, use_film=True, task_mode="normal",
        constraint_mode="four_class", k_steps=args.k_steps,
    )
    ckpt_path = args.frozen_dir / "msca_v2_concorde_winner.pt"
    ckpt_sha = mv2.save_v2_checkpoint(ckpt_path, step=full_train_info["best_epoch"], model=m_full, optimizer=None, config=ckpt_cfg, extra=full_train_info)
    full_train_info["checkpoint_path"] = str(ckpt_path)
    full_train_info["checkpoint_sha256"] = ckpt_sha
    print(f"  [FROZEN WINNER] {ckpt_path} | SHA256={ckpt_sha} | info={full_train_info}", flush=True)

    # 3. Full 8-arm benchmark across ALL 52 unseen test tasks x 3 seeds = 156 trajectories/arm (zero-GIL ProcessPool!)
    print(f"[STAGE 2.3] Running 8-arm benchmark on 52 test tasks x {len(SEEDS_MAIN)} seeds = {52*len(SEEDS_MAIN)*len(ARMS_MAIN)} episodes...", flush=True)
    t_bench = time.perf_counter()
    mspec_main = [("v2_full", dict(use_film=True, prox_lambda=0.05, constraint_mode="four_class"),
                   {k: v.detach().cpu() for k, v in m_full.state_dict().items()})]
    jobs = []
    for env in test_52:
        for sd in SEEDS_MAIN:
            for arm in ARMS_MAIN:
                log_w = bool(env.split == "Test_FastAdapt_12" and sd == SEEDS_MAIN[0] and arm in ("MSCA_v2_Adapted", "MSCA_v2_Frozen"))
                jobs.append((env.td, env.ref_fuel_kg, arm, sd, log_w))

    main_episodes: list[dict[str, Any]] = []
    done = 0
    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_bench_worker,
                             initargs=(str(surr_path), mspec_main, warm_bank, rgpe_bank, args.k_steps)) as ex:
        futs = [ex.submit(_worker_run_episode, j) for j in jobs]
        for f in as_completed(futs):
            main_episodes.append(f.result())
            done += 1
            if done % 150 == 0 or done == len(jobs):
                print(f"  [MAIN 8-ARM] {done}/{len(jobs)} episodes done ({time.perf_counter()-t_bench:.1f}s)", flush=True)

    # Extract weight traces on Test_FastAdapt_12 separately (keep main JSON compact)
    fa_weight_traces = [
        dict(task_id=e["task_id"], stratum=e["stratum"], arm=e["arm"], weight_trace=e.pop("weight_trace"))
        for e in main_episodes if "weight_trace" in e
    ]

    # Summarize by split + OOD ring + transfer radius d_OOD
    bench_summary = dict(
        schema="concorde_stage2_msca_v2_benchmark_v1",
        generated_at=now_iso(),
        budget=BUDGET,
        n_init=N_INIT,
        seeds=SEEDS_MAIN,
        arms=ARMS_MAIN,
        train_info=full_train_info,
        elapsed_bench_s=round(time.perf_counter() - t_bench, 2),
        by_split={
            "All_52": summarize_split_results(main_episodes, ARMS_MAIN, None),
            "Test_ID_24": summarize_split_results(main_episodes, ARMS_MAIN, "Test_ID_24"),
            "Test_OOD_16": summarize_split_results(main_episodes, ARMS_MAIN, "Test_OOD_16"),
            "Test_FastAdapt_12": summarize_split_results(main_episodes, ARMS_MAIN, "Test_FastAdapt_12"),
        },
        ood_by_ring={
            ring: summarize_split_results([e for e in main_episodes if e["stratum"] == ring], ARMS_MAIN, None)
            for ring in ("OOD_A_LowMach", "OOD_B_HighMach", "OOD_C_NonMach", "OOD_D_Corner")
        },
        fast_adapt_by_shift={
            sh: summarize_split_results([e for e in main_episodes if e["split"] == "Test_FastAdapt_12" and e["stratum"] == sh], ARMS_MAIN, None)
            for sh in ("hot_high", "tsfc_plus8", "cg_half_trim")
        },
        fast_adapt_weight_traces=fa_weight_traces,
        per_episode_compact=[{k: v for k, v in e.items() if k not in ("best_gap_curve", "min_viol_curve")} for e in main_episodes],
    )
    (args.val_dir / "stage2_msca_v2_benchmark.json").write_text(json.dumps(bench_summary, indent=2), encoding="utf-8")

    # 4. 5 #35-Aligned Component Ablations + N_train scaling curve on 32 representative tasks x 2 seeds
    rep_id = id_envs[0::2][:12]  # 1 per (4 constraints x 3 feas tiers) stratum = 12 ID
    rep_ood = [e for ring in ("OOD_A_LowMach", "OOD_B_HighMach", "OOD_C_NonMach", "OOD_D_Corner")
               for e in [x for x in ood_envs if x.stratum == ring][:2]]  # 2 per ring = 8 OOD
    rep_32 = rep_id + rep_ood + fa_envs  # 12 + 8 + 12 = 32 tasks
    print(f"[STAGE 2.3] Training component ablations & N_train scaling on {len(rep_32)} rep tasks x {len(SEEDS_ABL)} seeds...", flush=True)

    abl_models: dict[str, mv2.MSCAv2Module] = {"MSCA_v2_Full": m_full}
    abl_train_meta: dict[str, Any] = {"MSCA_v2_Full": full_train_info}

    abl_specs = [
        ("wo_FiLM_Concat",     dict(use_film=False, prox_lambda=0.05, constraint_mode="four_class", n_sub=96)),
        ("wo_4Group_Scalar",   dict(use_film=True,  prox_lambda=0.05, constraint_mode="scalar_feas", n_sub=96)),
        ("wo_iMAML_NoProx",    dict(use_film=True,  prox_lambda=0.00, constraint_mode="four_class", n_sub=96)),
        ("Ntrain_12",          dict(use_film=True,  prox_lambda=0.05, constraint_mode="four_class", n_sub=12)),
        ("Ntrain_24",          dict(use_film=True,  prox_lambda=0.05, constraint_mode="four_class", n_sub=24)),
        ("Ntrain_48",          dict(use_film=True,  prox_lambda=0.05, constraint_mode="four_class", n_sub=48)),
    ]
    for aname, cfg in abl_specs:
        m_ab, inf_ab = train_msca_v2_concorde(
            replay_bank[:cfg["n_sub"]], val_envs, surr_path, name=aname,
            use_film=cfg["use_film"], prox_lambda=cfg["prox_lambda"],
            constraint_mode=cfg["constraint_mode"], k_steps=args.k_steps,
            epochs=args.epochs, seed=args.seed + 17, workers=args.workers,
        )
        abl_models[aname] = m_ab
        abl_train_meta[aname] = inf_ab
        print(f"  [ABL TRAIN] {aname:18s} | val_score={inf_ab['val_score']} | {inf_ab['elapsed_s']}s", flush=True)

    # Evaluate all ablation arms via zero-GIL ProcessPool
    rep_ids_set = {e.task_id for e in rep_32}
    abl_episodes = [
        e for e in main_episodes
        if e["task_id"] in rep_ids_set and e["seed"] in SEEDS_ABL and e["arm"] in ("LogCEI", "MSCA_v2_Frozen", "MSCA_v2_Adapted")
    ]
    mspec_abl = [("v2_full", dict(use_film=True, prox_lambda=0.05, constraint_mode="four_class"),
                  {k: v.detach().cpu() for k, v in m_full.state_dict().items()})]
    for aname, cfg in abl_specs:
        mspec_abl.append((aname, cfg, {k: v.detach().cpu() for k, v in abl_models[aname].state_dict().items()}))
    abl_arm_names = [k for k, _ in abl_specs]
    abl_jobs = [(env.td, env.ref_fuel_kg, an, sd, False) for env in rep_32 for sd in SEEDS_ABL for an in abl_arm_names]

    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_bench_worker,
                             initargs=(str(surr_path), mspec_abl, warm_bank, rgpe_bank, args.k_steps)) as ex:
        futs = [ex.submit(_worker_run_episode, j) for j in abl_jobs]
        for f in as_completed(futs):
            abl_episodes.append(f.result())

    all_abl_arms = ["LogCEI", "MSCA_v2_Adapted", "MSCA_v2_Frozen", "wo_FiLM_Concat", "wo_4Group_Scalar", "wo_iMAML_NoProx", "Ntrain_12", "Ntrain_24", "Ntrain_48"]
    abl_summary = dict(
        schema="concorde_stage2_ablations_v1",
        generated_at=now_iso(),
        rep_task_ids=sorted(rep_ids_set),
        seeds=SEEDS_ABL,
        train_meta=abl_train_meta,
        total_stage2_wall_s=round(time.perf_counter() - t_all, 2),
        by_split={
            "Rep_32": summarize_split_results(abl_episodes, all_abl_arms, None),
            "Rep_ID_12": summarize_split_results(abl_episodes, all_abl_arms, "Test_ID_24"),
            "Rep_OOD_8": summarize_split_results(abl_episodes, all_abl_arms, "Test_OOD_16"),
            "Rep_FastAdapt_12": summarize_split_results(abl_episodes, all_abl_arms, "Test_FastAdapt_12"),
        },
        ntrain_scaling={
            str(n_tr): summarize_split_results(
                [e for e in abl_episodes if e["arm"] == ("MSCA_v2_Adapted" if n_tr == 96 else f"Ntrain_{n_tr}")],
                ["MSCA_v2_Adapted" if n_tr == 96 else f"Ntrain_{n_tr}"],
                None,
            )["arms"]["MSCA_v2_Adapted" if n_tr == 96 else f"Ntrain_{n_tr}"]
            for n_tr in (12, 24, 48, 96)
        },
    )
    (args.val_dir / "stage2_ablations_concorde.json").write_text(json.dumps(abl_summary, indent=2), encoding="utf-8")

    print("\n=== STAGE 2.3 MAIN 8-ARM SUMMARY (B=40, Mean Penalized Gap % & Hit Rate) ===", flush=True)
    for sp in ("Test_ID_24", "Test_OOD_16", "Test_FastAdapt_12", "All_52"):
        print(f"  -- {sp} --", flush=True)
        for a in ARMS_MAIN:
            st = bench_summary["by_split"][sp]["arms"][a]
            print(
                f"    {a:20s}: hit={st['hit_rate']*100:5.1f}% | ff={st['first_feas_pen_mean']:5.2f} | "
                f"B20={st['b20_pen_gap_mean']:6.2f}% | B40_pen={st['b40_pen_gap_mean']:6.2f}% | "
                f"B40_feas={str(st['b40_feas_gap_mean']):>7s}% | ms/step={st['mean_step_ms']:5.1f}",
                flush=True,
            )


if __name__ == "__main__":
    main()
