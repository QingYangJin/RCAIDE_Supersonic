"""BroadSpeed-P2 (Issue #33): End-to-end meta-training, val_12 model freeze,
7-arm ID/OOD benchmark (10 blind tasks x 5 seeds x B=40), 5 controlled ablations,
CPU scaling & break-even analysis, and paired Bootstrap 95% CI statistical audit.

Zero new SU2 simulations; 100% read-only reuse of Phase 1 datasets/ and evaluator/.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor, as_completed
import copy
import json
import math
from pathlib import Path
import pickle
import sys
import time
from typing import Any

import numpy as np
from scipy.spatial.distance import cdist
import torch

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from broad_speed_env import (
    BroadSpeedHybridEnv,
    DIM_18D,
    TLARTask,
    VAR_NAMES_18D,
    build_broad_speed_task_splits,
    encode_task_phys10d,
    get_or_build_l0_global_pool,
    get_or_build_surrogate,
    now_iso,
    project_legal_18d_u,
    run_5fold_cv_audit,
    sha256_file,
    u_to_x,
    verify_task_splits_isolation,
)
from gp_utils_p2 import CandidateMenu18D, compute_analytical_atoms, make_initial_l0_sobol
from msca_v2_model import (
    MSCAModuleV2,
    build_prefix_replay_splits,
    compute_heldout_utility,
    inner_adapt,
    load_checkpoint,
    ranking_loss_on_episodes,
    save_checkpoint,
)
from baselines_p2 import (
    DEConstrainedRunner,
    MSCAv2Policy,
    RGPEBaseBank,
    RGPETransferCEIPolicy,
    RandomSobolPolicy,
    StandardCEIPolicy,
    TuRBOConstrainedPolicy,
)

RUNS_DIR = HERE / "runs"
VAL_DIR = HERE / "validation"
FROZEN_DIR = RUNS_DIR / "frozen_p3"

N_INIT = 6
BUDGET = 40
BUDGET_NODES = (5, 10, 15, 20, 30, 40)
VAL_SEEDS = (401, 402, 403)
TEST_SEEDS = (501, 502, 503, 504, 505)

# Phase 1 measured compute constants (Issue #32 Final Receipt & Issue #33 Section 1)
PHASE1_OFFLINE_CORE_H = 107.40
ONLINE_4CASE_CORE_H_NOM = 0.275
ONLINE_4CASE_CORE_H_BAND = (0.25, 0.30)

# Process-local globals for fast worker reuse
_W_ENV: BroadSpeedHybridEnv | None = None
_W_POOL_U: np.ndarray | None = None
_W_RGPE_BANK: RGPEBaseBank | None = None


def _init_worker(surr_path: str, pool_path: str, rgpe_path: str | None = None):
    global _W_ENV, _W_POOL_U, _W_RGPE_BANK
    torch.set_num_threads(1)
    surr = get_or_build_surrogate(cache_path=Path(surr_path), n_workers=1)
    with Path(pool_path).open("rb") as fh:
        U_pool, l0_map = pickle.load(fh)
    _W_ENV = BroadSpeedHybridEnv(surrogate=surr, l0_cache=l0_map)
    _W_POOL_U = U_pool
    if rgpe_path and Path(rgpe_path).is_file():
        with Path(rgpe_path).open("rb") as fh:
            _W_RGPE_BANK = pickle.load(fh)


# ---------------------------------------------------------------------------
# Stage A: Reference Optima & Shared Initial Prefixes
# ---------------------------------------------------------------------------
def compute_reference_optima(
    env: BroadSpeedHybridEnv,
    U_pool: np.ndarray,
    tasks: list[TLARTask],
) -> dict[str, dict[str, Any]]:
    """Evaluate all 2,205 exact-L0 pool points on every task to anchor continuous reference optima."""
    ref = {}
    for tk in tasks:
        Y, G4, V, infos = env.evaluate_batch(U_pool, tk)
        feas = np.isfinite(Y)
        n_feas = int(feas.sum())
        l0_pass = sum(1 for inf in infos if inf["l0_passed"])
        if n_feas > 0:
            best_idx = int(np.nanargmin(Y))
            best_mtow = float(Y[best_idx])
            med_mtow = float(np.nanmedian(Y[feas]))
        else:
            best_idx = int(np.argmin(V))
            best_mtow = None
            med_mtow = None
        dom_counts: dict[str, int] = {}
        for inf in infos:
            if not inf["is_feasible"]:
                dc = str(inf["dominant_constraint"])
                dom_counts[dc] = dom_counts.get(dc, 0) + 1
        ref[tk.task_id] = dict(
            task=tk.to_dict(),
            n_pool=len(U_pool),
            n_l0_pass=l0_pass,
            n_feasible=n_feas,
            feasible_rate_of_l0=round(n_feas / max(l0_pass, 1), 4),
            y_ref_opt_kg=round(best_mtow, 2) if best_mtow is not None else None,
            y_ref_median_kg=round(med_mtow, 2) if med_mtow is not None else None,
            min_viol=round(float(np.min(V)), 5),
            dominant_infeas=dom_counts,
        )
    return ref


def _precompute_init_worker(args):
    ti, tk, sd, n_init = args
    env = _W_ENV
    assert env is not None
    u0 = make_initial_l0_sobol(env, n_init=n_init, seed=sd * 101 + ti * 17)
    y0, g0, v0, inf0 = env.evaluate_batch(u0, tk)
    return (tk.task_id, int(sd)), dict(U=u0, Y=y0, G4=g0, V=v0, infos=inf0)


def precompute_shared_inits(
    surr_path: Path,
    pool_path: Path,
    tasks: list[TLARTask],
    seeds: tuple[int, ...],
    n_init: int = N_INIT,
    n_workers: int = 18,
) -> dict[tuple[str, int], dict[str, Any]]:
    """Build exact shared n_0=6 L0-legal Sobol initial prefixes per (task, seed) in parallel."""
    jobs = [(ti, tk, int(sd), n_init) for ti, tk in enumerate(tasks) for sd in seeds]
    inits = {}
    with ProcessPoolExecutor(
        max_workers=min(n_workers, len(jobs)),
        initializer=_init_worker,
        initargs=(str(surr_path), str(pool_path), None),
    ) as ex:
        for k, pack in ex.map(_precompute_init_worker, jobs):
            inits[k] = pack
    return inits


# ---------------------------------------------------------------------------
# Stage B: Zero-Leakage Training / Val Trajectory Bank (train_48 + val_12)
# ---------------------------------------------------------------------------
def _collect_task_bank_worker(args):
    task, seed_base = args
    env = _W_ENV
    U_pool = _W_POOL_U
    assert env is not None and U_pool is not None
    rng = np.random.default_rng(seed_base)
    tau_phys = encode_task_phys10d(task)

    # Pre-evaluate entire 2,205 exact-L0 pool on this task ONCE (~0.35 s!)
    Y_pool, G4_pool, V_pool, _ = env.evaluate_batch(U_pool, task)

    cold_queries = []
    mid_adapt = []
    late_adapt = []

    for traj_i in range(2):
        s = seed_base + 1009 * traj_i
        n0 = 4 if traj_i == 0 else 6
        U_obs = make_initial_l0_sobol(env, n_init=n0, seed=s)
        Y_obs, G4_obs, V_obs, _ = env.evaluate_batch(U_obs, task)
        menu_gen = CandidateMenu18D(dim=DIM_18D, n_global=128, n_local=128, seed=s)

        # Span cold-start (<=12), mid (13..24), and late-stage (25..38) out of B=40!
        snap_steps = {4, 6, 9, 13, 18, 24, 30, 36} if traj_i == 0 else {6, 8, 12, 16, 22, 28, 33, 38}

        for step in range(n0, 39):
            menu = menu_gen.generate(U_obs, Y_obs, V_obs, step=step, budget=BUDGET)
            atoms_step = compute_analytical_atoms(
                U_obs, Y_obs, G4_obs, V_obs, menu, budget=BUDGET, fit_hypers=False
            )

            if step in snap_steps:
                # Construct 128-point exact-physics query menu:
                #   92 random from 2,205 exact-L0 pool + 24 nearest pool points to incumbent + 12 fresh local exact-L0
                feas = np.isfinite(Y_obs)
                ctr = U_obs[int(np.where(feas)[0][np.argmin(Y_obs[feas])])] if np.any(feas) else U_obs[int(np.argmin(V_obs))]
                dists_pool = np.linalg.norm(U_pool - ctr[None, :], axis=1)
                near_idx = np.argsort(dists_pool)[:24]
                rem_idx = np.setdiff1d(np.arange(len(U_pool)), near_idx)
                rand_idx = rng.choice(rem_idx, size=92, replace=False)
                pool_sel = np.concatenate([near_idx, rand_idx])

                rad = 0.22 * (1.0 - 0.65 * (step / float(BUDGET)))
                u_loc = project_legal_18d_u(ctr[None, :] + rng.normal(0.0, rad, size=(12, DIM_18D)))
                y_loc, g_loc, v_loc, _ = env.evaluate_batch(u_loc, task)

                u_q = np.vstack([U_pool[pool_sel], u_loc])
                y_q = np.concatenate([Y_pool[pool_sel], y_loc])
                v_q = np.concatenate([V_pool[pool_sel], v_loc])

                atoms_q = compute_analytical_atoms(
                    U_obs, Y_obs, G4_obs, V_obs, u_q, budget=BUDGET, fit_hypers=False
                )
                u_star = compute_heldout_utility(Y_obs, V_obs, y_q, v_q)
                light_atoms = _pack_atoms_f32(atoms_q)
                q_ep = dict(atoms=light_atoms, u_star=u_star.astype(np.float32))

                if step <= 8:
                    cold_queries.append(q_ep)
                if step >= 6:
                    sup_raw = build_prefix_replay_splits(
                        U_obs, Y_obs, G4_obs, V_obs, budget=BUDGET,
                        seed=s + 17 * step, n_train_splits=4, for_validation_split=False, fit_hypers=False,
                    )
                    sup_eps = [dict(atoms=_pack_atoms_f32(se["atoms"]), u_star=se["u_star"].astype(np.float32)) for se in sup_raw]
                    if step <= 22:
                        mid_adapt.append((sup_eps, q_ep))
                    else:
                        late_adapt.append((sup_eps, q_ep))

            # Advance trajectory with diverse CEI-guided exploration
            if rng.random() < 0.15:
                act = int(rng.integers(0, len(menu)))
            elif traj_i == 1 and rng.random() < 0.35:
                w_rand = rng.uniform(0.3, 2.5, size=4)
                sc = (atoms_step["log_ei_std"] if atoms_step["i_feas"] > 0.5 else atoms_step["log_evr_std"]) + atoms_step["log_pof_std"] @ w_rand
                act = int(np.argmax(sc))
            else:
                act = int(np.argmax(atoms_step["cei_raw_score"]))

            u_next = menu[act]
            yn, g4n, vn, _ = env.evaluate_one(u_next, task)
            U_obs = np.vstack([U_obs, u_next[None, :]])
            Y_obs = np.append(Y_obs, yn)
            G4_obs = np.vstack([G4_obs, g4n[None, :]])
            V_obs = np.append(V_obs, vn)

    return dict(
        task_id=task.task_id,
        M_cr=float(task.M_cr),
        tau_phys=tau_phys.astype(np.float32),
        cold=cold_queries,
        mid=mid_adapt,
        late=late_adapt,
    )


def _pack_atoms_f32(atoms: dict[str, Any]) -> dict[str, Any]:
    return dict(
        i_feas=float(atoms["i_feas"]),
        n_feas=int(atoms["n_feas"]),
        step_progress=float(atoms["step_progress"]),
        rho_sat=float(atoms["rho_sat"]),
        log_ei_std=atoms["log_ei_std"].astype(np.float32),
        sig_f_std=atoms["sig_f_std"].astype(np.float32),
        log_evr_std=atoms["log_evr_std"].astype(np.float32),
        log_pof=atoms["log_pof"].astype(np.float32),
        log_pof_std=atoms["log_pof_std"].astype(np.float32),
        cei_std_score=atoms["cei_std_score"].astype(np.float32),
        s_glob=atoms["s_glob"].astype(np.float32),
        psi=atoms["psi"].astype(np.float32),
        u_cand=atoms["u_cand"].astype(np.float32),
    )


def get_or_build_training_bank(
    splits: dict[str, list[TLARTask]],
    surr_path: Path,
    pool_path: Path,
    n_workers: int = 16,
) -> dict[str, Any]:
    bank_path = RUNS_DIR / "train_val_bank_p2.pkl"
    if bank_path.is_file():
        with bank_path.open("rb") as fh:
            return pickle.load(fh)

    t0 = time.perf_counter()
    jobs_tr = [(tk, 10000 + 37 * i) for i, tk in enumerate(splits["train"])]
    jobs_va = [(tk, 50000 + 37 * i) for i, tk in enumerate(splits["val"])]
    train_bank, val_bank = [], []
    with ProcessPoolExecutor(
        max_workers=n_workers,
        initializer=_init_worker,
        initargs=(str(surr_path), str(pool_path), None),
    ) as ex:
        for res in ex.map(_collect_task_bank_worker, jobs_tr):
            train_bank.append(res)
        for res in ex.map(_collect_task_bank_worker, jobs_va):
            val_bank.append(res)

    bank = dict(train=train_bank, val=val_bank, elapsed_s=round(time.perf_counter() - t0, 2))
    bank_path.parent.mkdir(parents=True, exist_ok=True)
    with bank_path.open("wb") as fh:
        pickle.dump(bank, fh)
    print(f"[Stage B] Built train_48 + val_12 exact-physics trajectory bank in {bank['elapsed_s']:.1f}s", flush=True)
    return bank


# ---------------------------------------------------------------------------
# Stage C: Parallel Meta-Training of All 8 Neural Variants
# ---------------------------------------------------------------------------
def _eval_val_bank(model: MSCAModuleV2, val_bank: list, adapt_steps: int, inner_lr: float, tau_perm=None):
    losses = []
    top1_regrets = []
    for idx, tb in enumerate(val_bank):
        tau = val_bank[tau_perm[idx]]["tau_phys"] if tau_perm is not None else tb["tau_phys"]
        base_p = OrderedDict((k, p.detach().clone().requires_grad_(True)) for k, p in model.named_parameters())
        with torch.no_grad():
            if tb["cold"]:
                losses.append(float(ranking_loss_on_episodes(model, base_p, tb["cold"], tau).item()))
                for q in tb["cold"]:
                    al, _, _, _, _ = model.score_from_atoms(q["atoms"], tau, params=base_p)
                    pick = int(torch.argmax(al).item())
                    top1_regrets.append(float(q["u_star"].max() - q["u_star"][pick]))
        for pair_list in (tb["mid"][:3], tb["late"][:3]):
            for sup, q in pair_list:
                if adapt_steps > 0:
                    fast = inner_adapt(model, base_p, sup, tau, steps=adapt_steps, inner_lr=inner_lr, second_order=False)
                else:
                    fast = base_p
                with torch.no_grad():
                    losses.append(float(ranking_loss_on_episodes(model, fast, [q], tau).item()))
                    al, _, _, _, _ = model.score_from_atoms(q["atoms"], tau, params=fast)
                    pick = int(torch.argmax(al).item())
                    top1_regrets.append(float(q["u_star"].max() - q["u_star"][pick]))
    return float(np.mean(losses)), float(np.mean(top1_regrets))


def _train_variant_worker(args):
    spec, bank_path, out_dir = args
    torch.set_num_threads(1)
    name = spec["name"]
    ck_path = Path(out_dir) / f"{name}.pt"
    meta_path = Path(out_dir) / f"{name}_train_log.json"
    if ck_path.is_file() and meta_path.is_file():
        return name, json.loads(meta_path.read_text(encoding="utf-8"))

    with Path(bank_path).open("rb") as fh:
        bank = pickle.load(fh)
    train_bank = bank["train"]
    val_bank = bank["val"]

    seed = int(spec.get("seed", 20261222))
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)

    model = MSCAModuleV2(
        tau_mode=spec["tau_mode"],
        constraint_mode=spec["constraint_mode"],
        use_anneal=spec["use_anneal"],
        use_residual=spec.get("use_residual", True),
        use_geom_prior=spec.get("use_geom_prior", True),
    )
    steps = int(spec.get("steps", 300))
    meta_batch = int(spec.get("meta_batch", 8))
    inner_steps = int(spec.get("inner_steps", 3))
    inner_lr = float(spec.get("inner_lr", 0.05))
    outer_lr = float(spec.get("outer_lr", 3.5e-3))
    is_pretrain = (spec.get("maml_mode", "fomaml") == "pretrain")
    eff_inner = 0 if is_pretrain else inner_steps

    opt = torch.optim.AdamW(model.parameters(), lr=outer_lr, weight_decay=2e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=steps, eta_min=outer_lr * 0.1)

    shuf_tr = rng.permutation(len(train_bank)).tolist() if spec["tau_mode"] == "shuffled" else None
    shuf_va = rng.permutation(len(val_bank)).tolist() if spec["tau_mode"] == "shuffled" else None

    t0 = time.perf_counter()
    v0_loss, v0_reg = _eval_val_bank(model, val_bank, eff_inner, inner_lr, shuf_va)
    best_val_score = v0_loss + 0.5 * v0_reg
    best_state = copy.deepcopy(model.state_dict())
    best_step = 0
    history = [dict(step=0, val_loss=round(v0_loss, 5), val_regret=round(v0_reg, 5), val_score=round(best_val_score, 5))]

    for st in range(1, steps + 1):
        opt.zero_grad(set_to_none=True)
        chosen = rng.choice(len(train_bank), size=meta_batch, replace=False)
        accum_grads = [torch.zeros_like(p) for p in model.parameters()]
        batch_loss_val = 0.0

        for idx in chosen:
            tb = train_bank[int(idx)]
            tau = train_bank[shuf_tr[int(idx)]]["tau_phys"] if shuf_tr is not None else tb["tau_phys"]
            base_params = model.named_param_dict()

            # Balanced sampling across cold-start, mid-stage, AND late-stage!
            cold_q = [tb["cold"][int(rng.integers(0, len(tb["cold"])))]] if tb["cold"] else []
            pairs = []
            if tb["mid"]:
                pairs.append(tb["mid"][int(rng.integers(0, len(tb["mid"])))])
            if tb["late"]:
                pairs.append(tb["late"][int(rng.integers(0, len(tb["late"])))])

            task_loss_total = 0.0
            if cold_q:
                c_loss = 0.35 * ranking_loss_on_episodes(model, base_params, cold_q, tau) / float(meta_batch)
                g_cold = torch.autograd.grad(c_loss, list(base_params.values()), allow_unused=True)
                for ag, gc in zip(accum_grads, g_cold):
                    if gc is not None:
                        ag.add_(gc.detach())
                task_loss_total += float(c_loss.detach().item()) * float(meta_batch)

            for sup, q_ep in pairs:
                if eff_inner > 0:
                    fast = inner_adapt(model, base_params, sup, tau, steps=eff_inner, inner_lr=inner_lr, second_order=False)
                    fast_det = OrderedDict((k, v.detach().requires_grad_(True)) for k, v in fast.items())
                    q_loss = (0.65 / len(pairs)) * ranking_loss_on_episodes(model, fast_det, [q_ep], tau) / float(meta_batch)
                    g_q = torch.autograd.grad(q_loss, list(fast_det.values()), allow_unused=True)
                else:
                    q_loss = (0.65 / len(pairs)) * ranking_loss_on_episodes(model, base_params, [q_ep], tau) / float(meta_batch)
                    g_q = torch.autograd.grad(q_loss, list(base_params.values()), allow_unused=True)
                for ag, gq in zip(accum_grads, g_q):
                    if gq is not None:
                        ag.add_(gq.detach())
                task_loss_total += float(q_loss.detach().item()) * float(meta_batch)

            batch_loss_val += task_loss_total / float(meta_batch)

        for p, ag in zip(model.parameters(), accum_grads):
            if not torch.isfinite(ag).all():
                raise FloatingPointError(f"Non-finite outer grad in {name} at step {st}")
            p.grad = ag
        torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
        opt.step()
        sched.step()

        if st % 30 == 0 or st == steps:
            vl, vr = _eval_val_bank(model, val_bank, eff_inner, inner_lr, shuf_va)
            v_score = vl + 0.5 * vr
            history.append(dict(
                step=st,
                train_loss=round(batch_loss_val, 5),
                val_loss=round(vl, 5),
                val_regret=round(vr, 5),
                val_score=round(v_score, 5),
            ))
            if v_score < best_val_score:
                best_val_score = v_score
                best_state = copy.deepcopy(model.state_dict())
                best_step = st

    model.load_state_dict(best_state)
    elapsed_s = round(time.perf_counter() - t0, 2)
    sha = save_checkpoint(
        ck_path,
        step=best_step,
        model=model,
        extra=dict(
            name=name,
            spec=spec,
            n_params=model.n_params(),
            best_step=best_step,
            best_val_score=round(best_val_score, 5),
            step0_val_score=history[0]["val_score"],
            elapsed_s=elapsed_s,
        ),
    )
    log = dict(
        name=name,
        n_params=model.n_params(),
        best_step=best_step,
        step0_val_score=history[0]["val_score"],
        best_val_score=round(best_val_score, 5),
        val_gain=round(history[0]["val_score"] - best_val_score, 5),
        elapsed_s=elapsed_s,
        checkpoint_sha256=sha,
        history=history,
    )
    meta_path.write_text(json.dumps(log, indent=2) + "\n", encoding="utf-8")
    return name, log


def train_all_variants(bank_path: Path, n_workers: int = 8) -> dict[str, Any]:
    ck_dir = RUNS_DIR / "models"
    ck_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        dict(name="MSCA_v2_Anneal",     tau_mode="phys10d",  constraint_mode="four_class",  use_anneal=True,  use_geom_prior=True,  maml_mode="fomaml",   seed=20261),
        dict(name="MSCA_NoAnneal",      tau_mode="phys10d",  constraint_mode="four_class",  use_anneal=False, use_geom_prior=True,  maml_mode="fomaml",   seed=20262),
        dict(name="MSCA_RawTau4D",      tau_mode="raw4d",    constraint_mode="four_class",  use_anneal=True,  use_geom_prior=True,  maml_mode="fomaml",   seed=20263),
        dict(name="MSCA_ConstTask",     tau_mode="constant", constraint_mode="four_class",  use_anneal=True,  use_geom_prior=True,  maml_mode="fomaml",   seed=20264),
        dict(name="MSCA_ShufTask",      tau_mode="shuffled", constraint_mode="four_class",  use_anneal=True,  use_geom_prior=True,  maml_mode="fomaml",   seed=20265),
        dict(name="MSCA_ScalarFeas",    tau_mode="phys10d",  constraint_mode="scalar_feas", use_anneal=True,  use_geom_prior=True,  maml_mode="fomaml",   seed=20266),
        dict(name="Pretrain_FT",        tau_mode="phys10d",  constraint_mode="four_class",  use_anneal=True,  use_geom_prior=True,  maml_mode="pretrain", seed=20267),
        dict(name="Unconditioned_FSAF", tau_mode="constant", constraint_mode="scalar_feas", use_anneal=False, use_geom_prior=False, maml_mode="fomaml",   seed=20268),
    ]
    t0 = time.perf_counter()
    results = {}
    with ProcessPoolExecutor(max_workers=min(n_workers, len(specs))) as ex:
        futs = [ex.submit(_train_variant_worker, (sp, str(bank_path), str(ck_dir))) for sp in specs]
        for fut in as_completed(futs):
            nm, log = fut.result()
            results[nm] = log
            print(
                f"  [Train] {nm:20s} | params={log['n_params']} | best_step={log['best_step']:3d} | "
                f"val0={log['step0_val_score']:.4f} -> best={log['best_val_score']:.4f} (gain={log['val_gain']:+.4f}) | {log['elapsed_s']:.1f}s",
                flush=True,
            )
    summary = dict(generated_at=now_iso(), total_wall_s=round(time.perf_counter() - t0, 2), variants=results)
    (VAL_DIR / "p2_meta_training_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return results


# ---------------------------------------------------------------------------
# Rollout Engine (Exact Paired Evaluation for val_12 and Test_ID / Test_OOD)
# ---------------------------------------------------------------------------
def _make_policy_from_arm(arm_spec: dict[str, Any], seed: int, task_idx: int, all_tasks: list[TLARTask]):
    kind = arm_spec["kind"]
    if kind == "random":
        return RandomSobolPolicy(seed=seed)
    if kind == "cei":
        return StandardCEIPolicy(fit_hypers=True)
    if kind == "turbo":
        return TuRBOConstrainedPolicy(dim=DIM_18D, seed=seed, fit_hypers=True)
    if kind == "rgpe":
        assert _W_RGPE_BANK is not None
        return RGPETransferCEIPolicy(bank=_W_RGPE_BANK, fit_hypers=True, seed=seed)
    if kind == "msca":
        model, _, _ = load_checkpoint(Path(arm_spec["ckpt"]))
        tau_ov = None
        if arm_spec.get("shuffle_tau", False):
            # Deterministic derangement so shuffled task always receives a WRONG Mach task!
            wrong_idx = (task_idx + len(all_tasks) // 2) % len(all_tasks)
            if wrong_idx == task_idx:
                wrong_idx = (task_idx + 1) % len(all_tasks)
            tau_ov = encode_task_phys10d(all_tasks[wrong_idx])
        return MSCAv2Policy(
            model=model,
            adapt_steps=int(arm_spec.get("adapt_steps", 3)),
            inner_lr=float(arm_spec.get("inner_lr", 0.05)),
            use_rollback=bool(arm_spec.get("use_rollback", True)),
            min_obs_adapt=6,
            fit_hypers=True,
            seed=seed,
            hybrid_switch_step=arm_spec.get("hybrid_switch_step", None),
            hybrid_switch_nfeas=int(arm_spec.get("hybrid_switch_nfeas", 4)),
            tau_override=tau_ov,
            log_trace=bool(arm_spec.get("log_trace", False)),
        )
    raise ValueError(f"Unknown arm kind: {kind}")


def _run_one_episode_worker(args):
    arm_spec, task, task_idx, all_tasks, seed, init_pack, y_ref_opt, record_first10, eval_flips = args
    env = _W_ENV
    assert env is not None
    t_ep0 = time.perf_counter()

    U_init = init_pack["U"]
    Y_init = init_pack["Y"]
    G4_init = init_pack["G4"]
    V_init = init_pack["V"]
    infos_init = init_pack["infos"]

    tau_phys = encode_task_phys10d(task)
    arm_name = arm_spec["arm_name"]
    kind = arm_spec["kind"]

    if kind == "de":
        runner = DEConstrainedRunner(dim=DIM_18D, pop_size=6, F=0.6, CR=0.8, seed=seed + 13 * task_idx)
        U_all, Y_all, G4_all, V_all, infos_all, step_meta = runner.run_episode(
            lambda u: env.evaluate_one(u, task),
            U_init, Y_init, G4_init, V_init, infos_init, budget=BUDGET,
        )
        policy_trace = []
        flip_stats = dict(n_adapt_steps=0, n_accepted=0, n_flipped_adapt=0, n_pos_flip_adapt=0, n_flipped_cei=0, n_pos_flip_cei=0)
    else:
        policy = _make_policy_from_arm(arm_spec, seed=seed + 13 * task_idx, task_idx=task_idx, all_tasks=all_tasks)
        menu_gen = CandidateMenu18D(dim=DIM_18D, n_global=128, n_local=128, seed=seed * 31 + task_idx * 7)
        U_list = [u.copy() for u in U_init]
        Y_list = [float(y) for y in Y_init]
        G4_list = [g.copy() for g in G4_init]
        V_list = [float(v) for v in V_init]
        infos_all = list(infos_init)
        step_meta = []

        n_adapt_steps = 0
        n_accepted = 0
        n_flipped_adapt = 0
        n_pos_flip_adapt = 0
        n_flipped_cei = 0
        n_pos_flip_cei = 0

        for step in range(len(U_init), BUDGET):
            U_arr = np.asarray(U_list, dtype=np.float64)
            Y_arr = np.asarray(Y_list, dtype=np.float64)
            G4_arr = np.asarray(G4_list, dtype=np.float64)
            V_arr = np.asarray(V_list, dtype=np.float64)
            menu = menu_gen.generate(U_arr, Y_arr, V_arr, step=step, budget=BUDGET)
            u_next, meta = policy.select(U_arr, Y_arr, G4_arr, V_arr, menu, tau_phys, step=step, budget=BUDGET)
            y_n, g4_n, v_n, info_n = env.evaluate_one(u_next, task)
            U_list.append(u_next)
            Y_list.append(y_n)
            G4_list.append(g4_n)
            V_list.append(v_n)
            infos_all.append(info_n)
            step_meta.append(meta)

            if kind == "msca":
                ai = meta.get("adapt_info") or {}
                if ai.get("reason") in ("accepted", "rollback"):
                    n_adapt_steps += 1
                    if ai.get("adapted"):
                        n_accepted += 1
                if eval_flips and meta.get("flipped_adapt"):
                    n_flipped_adapt += 1
                    u_f = menu[int(meta["frozen_idx"])]
                    yf, _, vf, _ = env.evaluate_one(u_f, task)
                    # Better if feasible over infeasible, lower MTOW, or lower violation
                    if _strictly_better(y_n, v_n, yf, vf):
                        n_pos_flip_adapt += 1
                if eval_flips and meta.get("flipped_vs_cei"):
                    n_flipped_cei += 1
                    u_c = menu[int(meta["cei_idx"])]
                    yc, _, vc, _ = env.evaluate_one(u_c, task)
                    if _strictly_better(y_n, v_n, yc, vc):
                        n_pos_flip_cei += 1

        U_all = np.asarray(U_list, dtype=np.float64)
        Y_all = np.asarray(Y_list, dtype=np.float64)
        G4_all = np.asarray(G4_list, dtype=np.float64)
        V_all = np.asarray(V_list, dtype=np.float64)
        policy_trace = getattr(policy, "trace", [])
        flip_stats = dict(
            n_adapt_steps=n_adapt_steps,
            n_accepted=n_accepted,
            n_flipped_adapt=n_flipped_adapt,
            n_pos_flip_adapt=n_pos_flip_adapt,
            n_flipped_cei=n_flipped_cei,
            n_pos_flip_cei=n_pos_flip_cei,
        )

    # Extract full-trajectory curves (length BUDGET = 40)
    best_mtow_curve = []
    min_viol_curve = []
    cur_best = math.inf
    cur_min_v = math.inf
    ttff = None
    for idx_t in range(BUDGET):
        yt = float(Y_all[idx_t])
        vt = float(V_all[idx_t])
        if vt < cur_min_v:
            cur_min_v = vt
        if math.isfinite(yt):
            if ttff is None:
                ttff = idx_t + 1  # 1-indexed evaluation count
            if yt < cur_best:
                cur_best = yt
        best_mtow_curve.append(cur_best if math.isfinite(cur_best) else None)
        min_viol_curve.append(cur_min_v)

    # Proposed points only (indices N_INIT..BUDGET-1) for L0 legality & feasibility rate
    prop_infos = infos_all[N_INIT:]
    l0_legal_rate_prop = float(np.mean([1.0 if inf["l0_passed"] else 0.0 for inf in prop_infos]))
    feas_rate_prop = float(np.mean([1.0 if inf["is_feasible"] else 0.0 for inf in prop_infos]))
    feas_rate_all = float(np.mean([1.0 if inf["is_feasible"] else 0.0 for inf in infos_all]))

    # Compute normalized anytime simple regret curve & AUC (using y_ref_opt; infeasible capped at penalty 0.40)
    regret_curve = []
    for bm in best_mtow_curve:
        if bm is not None and y_ref_opt is not None and y_ref_opt > 0:
            reg = max(0.0, (bm - y_ref_opt) / y_ref_opt)
            regret_curve.append(min(reg, 0.40))
        else:
            regret_curve.append(0.40)
    auc_full = float(np.mean(regret_curve[N_INIT:]))  # mean regret over t = 7..40 (lower is better!)
    auc_cold = float(np.mean(regret_curve[N_INIT:15]))  # cold-start t = 7..15

    # Node values at B = 5, 10, 15, 20, 30, 40
    nodes = {}
    for b in BUDGET_NODES:
        bm = best_mtow_curve[b - 1]
        nodes[str(b)] = dict(
            best_mtow_kg=round(bm, 2) if bm is not None else None,
            rel_gap_pct=round(100.0 * (bm - y_ref_opt) / y_ref_opt, 4) if (bm is not None and y_ref_opt) else None,
            min_viol=round(min_viol_curve[b - 1], 5),
            hit=bool(bm is not None),
        )

    # Pairwise diversity of proposed 18D points
    U_prop = U_all[N_INIT:]
    d_pair = cdist(U_prop, U_prop)
    tri_u = d_pair[np.triu_indices(len(U_prop), k=1)]
    mean_pair_dist = float(np.mean(tri_u)) if len(tri_u) else 0.0

    # First 10 proposed points physical 18D variables (for fig10 physics sampling shift!)
    first10_x = None
    if record_first10:
        X_10 = u_to_x(U_all[N_INIT:N_INIT + 10])
        key_cols = ("sweep_in_deg", "half_span_m", "d_shock_deg", "wing_tc", "i_tail_deg", "x_root_m", "M_des_fb")
        first10_x = {c: [round(float(v), 4) for v in X_10[:, VAR_NAMES_18D.index(c)]] for c in key_cols}

    # Best design 18D vector at B=40
    feas_idxs = np.where(np.isfinite(Y_all))[0]
    if len(feas_idxs) > 0:
        best_i = int(feas_idxs[np.argmin(Y_all[feas_idxs])])
    else:
        best_i = int(np.argmin(V_all))
    best_x18 = {nm: round(float(v), 5) for nm, v in zip(VAR_NAMES_18D, u_to_x(U_all[best_i]))}

    dec_times = [float(m.get("decision_cpu_s", 0.0)) for m in step_meta]
    exp_ratios = [float(m["explore_ratio"]) for m in step_meta if "explore_ratio" in m]

    return dict(
        arm_name=arm_name,
        task_id=task.task_id,
        split=task.split,
        M_cr=float(task.M_cr),
        seed=int(seed),
        y_ref_opt_kg=y_ref_opt,
        ttff=ttff,
        ttff_pen=int(ttff) if ttff is not None else (BUDGET + 1),
        hit_b40=bool(best_mtow_curve[-1] is not None),
        best_mtow_b40_kg=round(best_mtow_curve[-1], 2) if best_mtow_curve[-1] is not None else None,
        rel_gap_b40_pct=nodes["40"]["rel_gap_pct"],
        min_viol_b40=round(min_viol_curve[-1], 5),
        auc_full=round(auc_full, 5),
        auc_cold=round(auc_cold, 5),
        l0_legal_rate=round(l0_legal_rate_prop, 4),
        feas_rate_prop=round(feas_rate_prop, 4),
        feas_rate_all=round(feas_rate_all, 4),
        mean_pair_dist_18d=round(mean_pair_dist, 4),
        mean_explore_ratio=round(float(np.mean(exp_ratios)), 4) if exp_ratios else None,
        mean_decision_ms=round(1000.0 * float(np.mean(dec_times)), 3) if dec_times else 0.0,
        nodes=nodes,
        best_mtow_curve=[round(v, 2) if v is not None else None for v in best_mtow_curve],
        min_viol_curve=[round(v, 5) for v in min_viol_curve],
        regret_curve=[round(v, 5) for v in regret_curve],
        flip_stats=flip_stats,
        best_x18=best_x18,
        first10_x=first10_x,
        trace=policy_trace,
        wall_s=round(time.perf_counter() - t_ep0, 2),
    )


def _strictly_better(y_a, v_a, y_b, v_b) -> bool:
    fa, fb = math.isfinite(y_a), math.isfinite(y_b)
    if fa and not fb:
        return True
    if fb and not fa:
        return False
    if fa and fb:
        return y_a < y_b - 1e-3
    return v_a < v_b - 1e-6


# ---------------------------------------------------------------------------
# Statistical Aggregation & Paired Bootstrap 95% CI
# ---------------------------------------------------------------------------
def bootstrap_mean_ci(diffs: np.ndarray, n_boot: int = 2000, seed: int = 2026) -> tuple[float, float, float]:
    arr = np.asarray(diffs, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    if len(arr) == 0:
        return math.nan, math.nan, math.nan
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = np.mean(arr[idx], axis=1)
    return float(np.mean(arr)), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def summarize_arm_episodes(eps: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(eps)
    hits = [e for e in eps if e["hit_b40"]]
    gaps = np.array([e["rel_gap_b40_pct"] for e in hits], dtype=np.float64) if hits else np.array([])
    mtows = np.array([e["best_mtow_b40_kg"] / 1000.0 for e in hits], dtype=np.float64) if hits else np.array([])
    aucs = np.array([e["auc_full"] for e in eps], dtype=np.float64)
    aucs_cold = np.array([e["auc_cold"] for e in eps], dtype=np.float64)
    ttffs = np.array([e["ttff_pen"] for e in eps], dtype=np.float64)
    l0s = np.array([e["l0_legal_rate"] for e in eps], dtype=np.float64)
    feas_p = np.array([e["feas_rate_prop"] for e in eps], dtype=np.float64)
    min_vs = np.array([e["min_viol_b40"] for e in eps], dtype=np.float64)
    decs = np.array([e["mean_decision_ms"] for e in eps], dtype=np.float64)

    # Budget node stats
    node_stats = {}
    for b in BUDGET_NODES:
        bk = str(b)
        b_hits = [e["nodes"][bk]["rel_gap_pct"] for e in eps if e["nodes"][bk]["hit"] and e["nodes"][bk]["rel_gap_pct"] is not None]
        b_reg = np.array([e["regret_curve"][b - 1] * 100.0 for e in eps], dtype=np.float64)
        node_stats[bk] = dict(
            hit_rate=round(len(b_hits) / max(n, 1), 4),
            hits=len(b_hits),
            median_regret_pct=round(float(np.median(b_reg)), 3),
            iqr_regret_pct=round(float(np.subtract(*np.percentile(b_reg, [75, 25]))), 3),
            mean_regret_pct=round(float(np.mean(b_reg)), 3),
            mean_gap_hits_pct=round(float(np.mean(b_hits)), 3) if b_hits else None,
        )

    # Curves (median, q25, q75, mean across episodes at each t=1..40)
    reg_mat = np.array([e["regret_curve"] for e in eps], dtype=np.float64) * 100.0
    viol_mat = np.array([e["min_viol_curve"] for e in eps], dtype=np.float64)

    # Flip & adapt aggregates
    n_ad = sum(e["flip_stats"]["n_adapt_steps"] for e in eps)
    n_acc = sum(e["flip_stats"]["n_accepted"] for e in eps)
    n_fa = sum(e["flip_stats"]["n_flipped_adapt"] for e in eps)
    n_pfa = sum(e["flip_stats"]["n_pos_flip_adapt"] for e in eps)
    n_fc = sum(e["flip_stats"]["n_flipped_cei"] for e in eps)
    n_pfc = sum(e["flip_stats"]["n_pos_flip_cei"] for e in eps)

    return dict(
        n_episodes=n,
        hits_b40=len(hits),
        hit_rate_b40=round(len(hits) / max(n, 1), 4),
        zero_feas_rate=round(1.0 - len(hits) / max(n, 1), 4),
        ttff_mean_pen=round(float(np.mean(ttffs)), 3),
        ttff_median_pen=round(float(np.median(ttffs)), 3),
        ttff_iqr_pen=round(float(np.subtract(*np.percentile(ttffs, [75, 25]))), 3),
        auc_mean=round(float(np.mean(aucs)), 5),
        auc_median=round(float(np.median(aucs)), 5),
        auc_iqr=round(float(np.subtract(*np.percentile(aucs, [75, 25]))), 5),
        auc_cold_mean=round(float(np.mean(aucs_cold)), 5),
        b40_rel_gap_mean_pct=round(float(np.mean(gaps)), 3) if len(gaps) else None,
        b40_rel_gap_median_pct=round(float(np.median(gaps)), 3) if len(gaps) else None,
        b40_rel_gap_iqr_pct=round(float(np.subtract(*np.percentile(gaps, [75, 25]))), 3) if len(gaps) else None,
        b40_rel_gap_std_pct=round(float(np.std(gaps)), 3) if len(gaps) else None,
        b40_rel_gap_worst_pct=round(float(np.max(gaps)), 3) if len(gaps) else None,
        b40_mtow_mean_t=round(float(np.mean(mtows)), 2) if len(mtows) else None,
        b40_min_viol_mean=round(float(np.mean(min_vs)), 5),
        l0_legal_rate_mean=round(float(np.mean(l0s)), 4),
        feas_rate_prop_mean=round(float(np.mean(feas_p)), 4),
        decision_ms_mean=round(float(np.mean(decs)), 3),
        adapt_accept_rate=round(n_acc / max(n_ad, 1), 4) if n_ad else None,
        flip_adapt_count=n_fa,
        pos_flip_adapt_rate=round(n_pfa / max(n_fa, 1), 4) if n_fa else None,
        flip_cei_count=n_fc,
        pos_flip_cei_rate=round(n_pfc / max(n_fc, 1), 4) if n_fc else None,
        nodes=node_stats,
        regret_curve_median_pct=[round(float(v), 3) for v in np.median(reg_mat, axis=0)],
        regret_curve_q25_pct=[round(float(v), 3) for v in np.percentile(reg_mat, 25, axis=0)],
        regret_curve_q75_pct=[round(float(v), 3) for v in np.percentile(reg_mat, 75, axis=0)],
        regret_curve_mean_pct=[round(float(v), 3) for v in np.mean(reg_mat, axis=0)],
        viol_curve_median=[round(float(v), 5) for v in np.median(viol_mat, axis=0)],
        viol_curve_mean=[round(float(v), 5) for v in np.mean(viol_mat, axis=0)],
    )


def paired_comparison(eps_a: list[dict[str, Any]], eps_b: list[dict[str, Any]]) -> dict[str, Any]:
    """Strict paired comparison (A - B, negative = A is better on MTOW / AUC / TTFF)."""
    map_a = {(e["task_id"], e["seed"]): e for e in eps_a}
    map_b = {(e["task_id"], e["seed"]): e for e in eps_b}
    keys = sorted(set(map_a.keys()) & set(map_b.keys()))

    w, t, l = 0, 0, 0
    mtow_rel_diffs = []
    auc_diffs = []
    ttff_diffs = []
    evals_saved_list = []

    for k in keys:
        ea, eb = map_a[k], map_b[k]
        # Paired W/T/L on B=40 feasibility-first MTOW
        ya = ea["best_mtow_b40_kg"]
        yb = eb["best_mtow_b40_kg"]
        va = ea["min_viol_b40"]
        vb = eb["min_viol_b40"]
        if (ya is not None) and (yb is None):
            w += 1
        elif (ya is None) and (yb is not None):
            l += 1
        elif (ya is not None) and (yb is not None):
            rel = 100.0 * (ya - yb) / yb
            mtow_rel_diffs.append(rel)
            if abs(ya - yb) / max(yb, 1.0) < 1e-4:
                t += 1
            elif ya < yb:
                w += 1
            else:
                l += 1
        else:
            if abs(va - vb) < 1e-5:
                t += 1
            elif va < vb:
                w += 1
            else:
                l += 1

        auc_diffs.append(100.0 * (ea["auc_full"] - eb["auc_full"]))
        ttff_diffs.append(float(ea["ttff_pen"] - eb["ttff_pen"]))

        # Evaluations saved: step at which A first reaches B's final B=40 MTOW (capped at 40)
        if yb is not None:
            reach_a = BUDGET
            for step_i, bm in enumerate(ea["best_mtow_curve"]):
                if bm is not None and bm <= yb * 1.0005:
                    reach_a = step_i + 1
                    break
            evals_saved_list.append(float(BUDGET - reach_a))
        elif ya is not None:
            evals_saved_list.append(float(BUDGET - ea["ttff_pen"]))
        else:
            evals_saved_list.append(0.0)

    dm, dm_lo, dm_hi = bootstrap_mean_ci(np.array(mtow_rel_diffs))
    da, da_lo, da_hi = bootstrap_mean_ci(np.array(auc_diffs))
    dt, dt_lo, dt_hi = bootstrap_mean_ci(np.array(ttff_diffs))
    ds, ds_lo, ds_hi = bootstrap_mean_ci(np.array(evals_saved_list))

    # Mean evaluation speedup: B / mean(step_reach_B_final)
    mean_reach = max(BUDGET - (ds if math.isfinite(ds) else 0.0), 1.0)
    speedup = float(BUDGET / mean_reach)

    return dict(
        n_pairs=len(keys),
        W=w, T=t, L=l,
        mtow_rel_diff_pct=round(dm, 3) if math.isfinite(dm) else None,
        mtow_ci95_pct=[round(dm_lo, 3), round(dm_hi, 3)] if math.isfinite(dm_lo) else None,
        auc_diff_pct=round(da, 3),
        auc_ci95_pct=[round(da_lo, 3), round(da_hi, 3)],
        ttff_diff=round(dt, 3),
        ttff_ci95=[round(dt_lo, 3), round(dt_hi, 3)],
        evals_saved_mean=round(ds, 2),
        evals_saved_ci95=[round(ds_lo, 2), round(ds_hi, 2)],
        eval_speedup_x=round(speedup, 3),
    )


# ---------------------------------------------------------------------------
# Stage D: Strict val_12 Selection & Phase 3 Model Freeze
# ---------------------------------------------------------------------------
def run_val12_selection(
    splits: dict[str, list[TLARTask]],
    ref_opt: dict[str, Any],
    surr_path: Path,
    pool_path: Path,
    rgpe_path: Path,
    n_workers: int = 18,
) -> dict[str, Any]:
    sel_path = VAL_DIR / "p2_val12_selection.json"
    frozen_pt = FROZEN_DIR / "msca_p2_frozen_winner.pt"
    if sel_path.is_file() and frozen_pt.is_file():
        return json.loads(sel_path.read_text(encoding="utf-8"))

    t0 = time.perf_counter()
    val_tasks = splits["val"]
    inits = precompute_shared_inits(surr_path, pool_path, val_tasks, VAL_SEEDS, n_init=N_INIT, n_workers=n_workers)

    ck_dir = RUNS_DIR / "models"
    cand_arms = [
        dict(arm_name="Standard_cEI",         kind="cei"),
        dict(arm_name="MSCA_v2_Anneal_K0",    kind="msca", ckpt=str(ck_dir / "MSCA_v2_Anneal.pt"), adapt_steps=0),
        dict(arm_name="MSCA_v2_Anneal_K1",    kind="msca", ckpt=str(ck_dir / "MSCA_v2_Anneal.pt"), adapt_steps=1),
        dict(arm_name="MSCA_v2_Anneal_K3",    kind="msca", ckpt=str(ck_dir / "MSCA_v2_Anneal.pt"), adapt_steps=3),
        dict(arm_name="MSCA_v2_Anneal_K5",    kind="msca", ckpt=str(ck_dir / "MSCA_v2_Anneal.pt"), adapt_steps=5),
        dict(arm_name="MSCA_NoAnneal_K3",     kind="msca", ckpt=str(ck_dir / "MSCA_NoAnneal.pt"),  adapt_steps=3),
        dict(arm_name="MSCA_HybridSwitch_K3", kind="msca", ckpt=str(ck_dir / "MSCA_NoAnneal.pt"),  adapt_steps=3, hybrid_switch_step=20, hybrid_switch_nfeas=4),
    ]

    jobs = []
    for arm in cand_arms:
        for ti, tk in enumerate(val_tasks):
            for sd in VAL_SEEDS:
                jobs.append((arm, tk, ti, val_tasks, sd, inits[(tk.task_id, sd)], ref_opt[tk.task_id]["y_ref_opt_kg"], False, False))

    by_arm: dict[str, list[dict[str, Any]]] = {a["arm_name"]: [] for a in cand_arms}
    with ProcessPoolExecutor(
        max_workers=n_workers,
        initializer=_init_worker,
        initargs=(str(surr_path), str(pool_path), str(rgpe_path)),
    ) as ex:
        for res in ex.map(_run_one_episode_worker, jobs):
            by_arm[res["arm_name"]].append(res)

    summaries = {nm: summarize_arm_episodes(eps) for nm, eps in by_arm.items()}

    # Pre-registered composite score on val_12 (lower is better):
    #   composite = 0.45 * (auc_mean * 100) + 0.35 * (b40_rel_gap_mean_pct) + 0.20 * (ttff_mean_pen)
    msca_cands = [a for a in cand_arms if a["kind"] == "msca"]
    scored = []
    for arm in msca_cands:
        nm = arm["arm_name"]
        sm = summaries[nm]
        gap = sm["b40_rel_gap_mean_pct"] if sm["b40_rel_gap_mean_pct"] is not None else 40.0
        comp = 0.45 * (sm["auc_mean"] * 100.0) + 0.35 * gap + 0.20 * sm["ttff_mean_pen"]
        scored.append((comp, nm, arm, sm))
    scored.sort(key=lambda x: x[0])

    win_score, win_name, win_arm, win_sm = scored[0]
    # Freeze winning model to runs/frozen_p3/msca_p2_frozen_winner.pt
    win_model, win_step, win_ck = load_checkpoint(Path(win_arm["ckpt"]))
    FROZEN_DIR.mkdir(parents=True, exist_ok=True)
    frozen_sha = save_checkpoint(
        frozen_pt,
        step=win_step,
        model=win_model,
        extra=dict(
            selected_on="val_12 (zero test leakage)",
            winner_arm_name=win_name,
            adapt_steps=int(win_arm.get("adapt_steps", 3)),
            inner_lr=float(win_arm.get("inner_lr", 0.05)),
            hybrid_switch_step=win_arm.get("hybrid_switch_step", None),
            hybrid_switch_nfeas=int(win_arm.get("hybrid_switch_nfeas", 4)),
            val12_composite_score=round(win_score, 4),
            val12_summary=dict(
                auc_mean=win_sm["auc_mean"],
                ttff_mean_pen=win_sm["ttff_mean_pen"],
                b40_rel_gap_mean_pct=win_sm["b40_rel_gap_mean_pct"],
                hit_rate_b40=win_sm["hit_rate_b40"],
                l0_legal_rate_mean=win_sm["l0_legal_rate_mean"],
            ),
            source_checkpoint_extra=win_ck.get("extra", {}),
        ),
    )

    win_spec_clean = dict(win_arm)
    if "ckpt" in win_spec_clean:
        win_spec_clean["ckpt"] = str(Path(win_spec_clean["ckpt"]).relative_to(HERE)).replace("\\", "/")

    out = dict(
        schema="broad_speed_p2_val12_selection_v1",
        generated_at=now_iso(),
        elapsed_s=round(time.perf_counter() - t0, 2),
        selection_rule="min(0.45 * AUC_pct + 0.35 * B40_RelGap_pct + 0.20 * TTFF_pen) strictly on val_12 x 3 seeds",
        winner_arm_name=win_name,
        winner_spec=win_spec_clean,
        winner_composite_score=round(win_score, 4),
        frozen_checkpoint_rel="runs/frozen_p3/msca_p2_frozen_winner.pt",
        frozen_checkpoint_sha256=frozen_sha,
        ranking=[
            dict(
                arm_name=nm,
                composite_score=round(sc, 4),
                auc_mean_pct=round(sm["auc_mean"] * 100.0, 3),
                b40_rel_gap_mean_pct=sm["b40_rel_gap_mean_pct"],
                ttff_mean_pen=sm["ttff_mean_pen"],
                hit_rate_b40=sm["hit_rate_b40"],
                l0_legal_rate_mean=sm["l0_legal_rate_mean"],
            )
            for sc, nm, _, sm in scored
        ],
        cei_val12_reference=dict(
            auc_mean_pct=round(summaries["Standard_cEI"]["auc_mean"] * 100.0, 3),
            b40_rel_gap_mean_pct=summaries["Standard_cEI"]["b40_rel_gap_mean_pct"],
            ttff_mean_pen=summaries["Standard_cEI"]["ttff_mean_pen"],
            hit_rate_b40=summaries["Standard_cEI"]["hit_rate_b40"],
            l0_legal_rate_mean=summaries["Standard_cEI"]["l0_legal_rate_mean"],
        ),
    )
    sel_path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[Stage D] val_12 winner FROZEN: {win_name} (score={win_score:.3f}, sha256={frozen_sha[:16]}...) in {out['elapsed_s']:.1f}s", flush=True)
    for row in out["ranking"]:
        print(f"    {row['arm_name']:22s} | comp={row['composite_score']:6.3f} | AUC={row['auc_mean_pct']:5.2f}% | B40Gap={row['b40_rel_gap_mean_pct']}% | TTFF={row['ttff_mean_pen']:.2f} | L0={row['l0_legal_rate_mean']:.1%}", flush=True)
    print(f"    {'Standard_cEI (ref)':22s} | AUC={out['cei_val12_reference']['auc_mean_pct']:5.2f}% | B40Gap={out['cei_val12_reference']['b40_rel_gap_mean_pct']}% | TTFF={out['cei_val12_reference']['ttff_mean_pen']:.2f} | L0={out['cei_val12_reference']['l0_legal_rate_mean']:.1%}", flush=True)
    return out


# ---------------------------------------------------------------------------
# Stage E: Full 7-Arm Benchmark + 5 Controlled Ablations on 10 Unseen Blind Tasks
# ---------------------------------------------------------------------------
def run_blind_benchmark_and_ablations(
    splits: dict[str, list[TLARTask]],
    ref_opt: dict[str, Any],
    val_sel: dict[str, Any],
    surr_path: Path,
    pool_path: Path,
    rgpe_path: Path,
    n_workers: int = 18,
):
    bench_path = VAL_DIR / "p2_benchmark_results.json"
    ablat_path = VAL_DIR / "p2_ablations_results.json"
    phys_path = VAL_DIR / "p2_physics_traces.json"

    t0 = time.perf_counter()
    test_tasks = splits["test_id"] + splits["test_ood"]
    inits = precompute_shared_inits(surr_path, pool_path, test_tasks, TEST_SEEDS, n_init=N_INIT, n_workers=n_workers)

    ck_dir = RUNS_DIR / "models"
    frozen_pt = str(FROZEN_DIR / "msca_p2_frozen_winner.pt")
    win_spec = val_sel["winner_spec"]
    win_k = int(win_spec.get("adapt_steps", 3))
    win_hs = win_spec.get("hybrid_switch_step", None)
    win_hn = int(win_spec.get("hybrid_switch_nfeas", 4))

    # All 17 unique arms (7 official + 10 extra controlled ablation arms)
    arms = [
        # --- 7 Official Arms ---
        dict(arm_name="Random_Sobol",       kind="random", group="main"),
        dict(arm_name="DE_Constrained",     kind="de",     group="main"),
        dict(arm_name="TuRBO_Constrained",  kind="turbo",  group="main"),
        dict(arm_name="Standard_cEI",       kind="cei",    group="main"),
        dict(arm_name="RGPE_Transfer_cEI",  kind="rgpe",   group="main"),
        dict(arm_name="Unconditioned_FSAF", kind="msca",   group="main", ckpt=str(ck_dir / "Unconditioned_FSAF.pt"), adapt_steps=3),
        dict(
            arm_name="MSCA_v2_Adapted",     kind="msca",   group="main",
            ckpt=frozen_pt, adapt_steps=win_k,
            hybrid_switch_step=win_hs, hybrid_switch_nfeas=win_hn, log_trace=True,
        ),
        # --- Ablation 1: MAML net value & inner steps (K=0, 1, 3, 5 + Pretrain_FT_K3) ---
        dict(arm_name="MSCA_v2_Frozen",     kind="msca",   group="ab1",  ckpt=str(ck_dir / "MSCA_v2_Anneal.pt"), adapt_steps=0),
        dict(arm_name="MSCA_v2_K1",         kind="msca",   group="ab1",  ckpt=str(ck_dir / "MSCA_v2_Anneal.pt"), adapt_steps=1),
        dict(arm_name="MSCA_v2_K3",         kind="msca",   group="ab1",  ckpt=str(ck_dir / "MSCA_v2_Anneal.pt"), adapt_steps=3, log_trace=True),
        dict(arm_name="MSCA_v2_K5",         kind="msca",   group="ab1",  ckpt=str(ck_dir / "MSCA_v2_Anneal.pt"), adapt_steps=5),
        dict(arm_name="Pretrain_FT_K3",     kind="msca",   group="ab1",  ckpt=str(ck_dir / "Pretrain_FT.pt"),    adapt_steps=3),
        # --- Ablation 2: Annealing vs NoAnneal vs HybridSwitch ---
        dict(arm_name="MSCA_NoAnneal",      kind="msca",   group="ab2",  ckpt=str(ck_dir / "MSCA_NoAnneal.pt"),  adapt_steps=3, log_trace=True),
        dict(arm_name="MSCA_HybridSwitch",  kind="msca",   group="ab2",  ckpt=str(ck_dir / "MSCA_NoAnneal.pt"),  adapt_steps=3, hybrid_switch_step=20, hybrid_switch_nfeas=4),
        # --- Ablation 3: Physical task conditioning ---
        dict(arm_name="MSCA_RawTau4D",      kind="msca",   group="ab3",  ckpt=str(ck_dir / "MSCA_RawTau4D.pt"),  adapt_steps=3),
        dict(arm_name="MSCA_ConstTask",     kind="msca",   group="ab3",  ckpt=str(ck_dir / "MSCA_ConstTask.pt"), adapt_steps=3),
        dict(arm_name="MSCA_ShufTask",      kind="msca",   group="ab3",  ckpt=str(ck_dir / "MSCA_ShufTask.pt"),  adapt_steps=3, shuffle_tau=True),
        # --- Ablation 4: 4-class physical constraints vs scalar feasibility ---
        dict(arm_name="MSCA_ScalarFeas",    kind="msca",   group="ab4",  ckpt=str(ck_dir / "MSCA_ScalarFeas.pt"), adapt_steps=3),
    ]

    # Deduplicate if winner is exact MSCA_v2_Anneal K=3 (reuse episodes instead of recomputing!)
    reuse_map = {}
    if win_spec.get("arm_name") == "MSCA_v2_Anneal_K3":
        arms = [a for a in arms if a["arm_name"] != "MSCA_v2_K3"]
        reuse_map["MSCA_v2_K3"] = "MSCA_v2_Adapted"
    elif win_spec.get("arm_name") == "MSCA_v2_Anneal_K1":
        arms = [a for a in arms if a["arm_name"] != "MSCA_v2_K1"]
        reuse_map["MSCA_v2_K1"] = "MSCA_v2_Adapted"
    elif win_spec.get("arm_name") == "MSCA_v2_Anneal_K5":
        arms = [a for a in arms if a["arm_name"] != "MSCA_v2_K5"]
        reuse_map["MSCA_v2_K5"] = "MSCA_v2_Adapted"
    elif win_spec.get("arm_name") == "MSCA_v2_Anneal_K0":
        arms = [a for a in arms if a["arm_name"] != "MSCA_v2_Frozen"]
        reuse_map["MSCA_v2_Frozen"] = "MSCA_v2_Adapted"
    elif win_spec.get("arm_name") == "MSCA_HybridSwitch_K3":
        arms = [a for a in arms if a["arm_name"] != "MSCA_HybridSwitch"]
        reuse_map["MSCA_HybridSwitch"] = "MSCA_v2_Adapted"
    elif win_spec.get("arm_name") == "MSCA_NoAnneal_K3":
        arms = [a for a in arms if a["arm_name"] != "MSCA_NoAnneal"]
        reuse_map["MSCA_NoAnneal"] = "MSCA_v2_Adapted"

    raw_cache_dir = RUNS_DIR / "trajectories_raw"
    raw_cache_dir.mkdir(parents=True, exist_ok=True)

    jobs = []
    cached_eps: dict[str, list[dict[str, Any]]] = {a["arm_name"]: [] for a in arms}
    for arm in arms:
        anm = arm["arm_name"]
        rec10 = anm in ("MSCA_v2_Adapted", "Standard_cEI", "RGPE_Transfer_cEI", "MSCA_NoAnneal")
        ev_flips = anm in ("MSCA_v2_Adapted", "MSCA_v2_K1", "MSCA_v2_K3", "MSCA_v2_K5", "MSCA_NoAnneal")
        for ti, tk in enumerate(test_tasks):
            for sd in TEST_SEEDS:
                ep_file = raw_cache_dir / f"{anm}__{tk.task_id}__s{sd}.json"
                if ep_file.is_file():
                    cached_eps[anm].append(json.loads(ep_file.read_text(encoding="utf-8")))
                else:
                    jobs.append((arm, tk, ti, test_tasks, sd, inits[(tk.task_id, sd)], ref_opt[tk.task_id]["y_ref_opt_kg"], rec10, ev_flips))

    print(f"[Stage E] Running {len(jobs)} new blind episodes ({sum(len(v) for v in cached_eps.values())} cached) across {len(arms)} arms with {n_workers} workers...", flush=True)
    done_cnt = 0
    if jobs:
        with ProcessPoolExecutor(
            max_workers=n_workers,
            initializer=_init_worker,
            initargs=(str(surr_path), str(pool_path), str(rgpe_path)),
        ) as ex:
            futs = [ex.submit(_run_one_episode_worker, j) for j in jobs]
            for fut in as_completed(futs):
                res = fut.result()
                anm = res["arm_name"]
                cached_eps[anm].append(res)
                ep_file = raw_cache_dir / f"{anm}__{res['task_id']}__s{res['seed']}.json"
                ep_file.write_text(json.dumps(res, ensure_ascii=False) + "\n", encoding="utf-8")
                done_cnt += 1
                if done_cnt % 100 == 0 or done_cnt == len(jobs):
                    print(f"  [Stage E] Progress: {done_cnt}/{len(jobs)} episodes ({time.perf_counter()-t0:.1f}s)", flush=True)

    # Populate reused alias
    for alias, src_nm in reuse_map.items():
        cached_eps[alias] = cached_eps[src_nm]

    # Build strict ID vs OOD vs ALL summaries and paired comparisons
    main_arm_names = [
        "Random_Sobol", "DE_Constrained", "TuRBO_Constrained",
        "Standard_cEI", "RGPE_Transfer_cEI", "Unconditioned_FSAF", "MSCA_v2_Adapted",
    ]
    train_machs = [t.M_cr for t in splits["train"]]

    def _split_filter(eps, sp):
        if sp == "all":
            return eps
        return [e for e in eps if e["split"] == sp]

    main_summary = {}
    for sp in ("test_id", "test_ood", "all"):
        main_summary[sp] = {
            anm: summarize_arm_episodes(_split_filter(cached_eps[anm], sp))
            for anm in main_arm_names
        }

    # Paired comparisons: MSCA_v2_Adapted vs every other official arm (ID, OOD, ALL)
    paired_vs_baselines = {}
    for sp in ("test_id", "test_ood", "all"):
        paired_vs_baselines[sp] = {}
        ep_msca = _split_filter(cached_eps["MSCA_v2_Adapted"], sp)
        for other in main_arm_names:
            if other == "MSCA_v2_Adapted":
                continue
            paired_vs_baselines[sp][other] = paired_comparison(ep_msca, _split_filter(cached_eps[other], sp))

    # Per-task breakdown + physical distance |Delta M_cr| to nearest train_48 task (for fig09 transfer radius)
    per_task_table = []
    for tk in test_tasks:
        dm_min = float(min(abs(tk.M_cr - tm) for tm in train_machs))
        signed_dm = float(tk.M_cr - 1.45) if tk.M_cr < 1.45 else (float(tk.M_cr - 3.45) if tk.M_cr > 3.45 else 0.0)
        row = dict(
            task_id=tk.task_id,
            split=tk.split,
            M_cr=tk.M_cr,
            R_cr_km=tk.R_cr_km,
            m_pay_t=tk.m_pay_kg / 1000.0,
            TOFL_max_m=tk.TOFL_max_m,
            min_dMach_to_train=round(dm_min, 4),
            ood_signed_dMach=round(signed_dm, 4),
            y_ref_opt_t=round(ref_opt[tk.task_id]["y_ref_opt_kg"] / 1000.0, 2) if ref_opt[tk.task_id]["y_ref_opt_kg"] else None,
            arms={},
        )
        for anm in main_arm_names:
            teps = [e for e in cached_eps[anm] if e["task_id"] == tk.task_id]
            sm = summarize_arm_episodes(teps)
            row["arms"][anm] = dict(
                hits=sm["hits_b40"],
                ttff_mean=sm["ttff_mean_pen"],
                auc_mean_pct=round(sm["auc_mean"] * 100.0, 3),
                b40_rel_gap_mean_pct=sm["b40_rel_gap_mean_pct"],
                b40_mtow_mean_t=sm["b40_mtow_mean_t"],
                l0_legal_rate=sm["l0_legal_rate_mean"],
            )
        ep_m = [e for e in cached_eps["MSCA_v2_Adapted"] if e["task_id"] == tk.task_id]
        ep_c = [e for e in cached_eps["Standard_cEI"] if e["task_id"] == tk.task_id]
        row["msca_vs_cei"] = paired_comparison(ep_m, ep_c)
        per_task_table.append(row)

    bench_out = dict(
        schema="broad_speed_p2_benchmark_v1",
        generated_at=now_iso(),
        elapsed_s=round(time.perf_counter() - t0, 2),
        n_init=N_INIT,
        budget=BUDGET,
        seeds=list(TEST_SEEDS),
        winner_used=val_sel["winner_arm_name"],
        frozen_sha256=val_sel["frozen_checkpoint_sha256"],
        main_arm_names=main_arm_names,
        summary_by_split=main_summary,
        paired_msca_vs_baselines=paired_vs_baselines,
        per_task_breakdown=per_task_table,
    )
    bench_path.write_text(json.dumps(bench_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 5 Controlled Ablations JSON
    ab_groups = dict(
        ablation1_maml_inner_steps=["MSCA_v2_Frozen", "MSCA_v2_K1", "MSCA_v2_K3", "MSCA_v2_K5", "Pretrain_FT_K3", "Standard_cEI"],
        ablation2_annealing=["MSCA_NoAnneal", "MSCA_v2_K3", "MSCA_HybridSwitch", "Standard_cEI"],
        ablation3_task_encoding=["MSCA_v2_Adapted", "MSCA_RawTau4D", "MSCA_ConstTask", "MSCA_ShufTask", "Standard_cEI"],
        ablation4_constraints=["MSCA_v2_Adapted", "MSCA_ScalarFeas", "Unconditioned_FSAF", "Standard_cEI"],
    )
    ab_out = dict(
        schema="broad_speed_p2_ablations_v1",
        generated_at=now_iso(),
        groups={},
        paired_vs_msca_v2={},
    )
    for gname, g_arms in ab_groups.items():
        ab_out["groups"][gname] = {}
        for sp in ("test_id", "test_ood", "all"):
            ab_out["groups"][gname][sp] = {
                anm: summarize_arm_episodes(_split_filter(cached_eps[anm], sp))
                for anm in g_arms
            }
    all_ab_arms = sorted({a for ga in ab_groups.values() for a in ga if a != "MSCA_v2_Adapted"})
    for sp in ("test_id", "test_ood", "all"):
        ab_out["paired_vs_msca_v2"][sp] = {
            anm: paired_comparison(_split_filter(cached_eps["MSCA_v2_Adapted"], sp), _split_filter(cached_eps[anm], sp))
            for anm in all_ab_arms
        }
    ablat_path.write_text(json.dumps(ab_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Physics interpretability & weight/annealing traces JSON (for fig10)
    first10_records = {}
    for anm in ("MSCA_v2_Adapted", "Standard_cEI", "RGPE_Transfer_cEI", "MSCA_NoAnneal"):
        first10_records[anm] = {}
        for tk in test_tasks:
            teps = [e for e in cached_eps[anm] if e["task_id"] == tk.task_id and e.get("first10_x")]
            if teps:
                merged = {}
                for col in teps[0]["first10_x"].keys():
                    merged[col] = [v for e in teps for v in e["first10_x"][col]]
                first10_records[anm][tk.task_id] = merged

    # Aggregate MSCA_v2_Adapted & MSCA_NoAnneal step-by-step weights & lambda traces across tasks/seeds
    def _agg_traces(arm_nm: str):
        eps = cached_eps[arm_nm]
        by_split = {}
        for sp_key, filt in (("all", lambda e: True), ("test_id", lambda e: e["split"] == "test_id"), ("test_ood", lambda e: e["split"] == "test_ood")):
            sub = [e for e in eps if filt(e) and e.get("trace")]
            if not sub:
                continue
            steps_sorted = sorted({tr["step"] for e in sub for tr in e["trace"]})
            rows = []
            for st in steps_sorted:
                pts = [tr for e in sub for tr in e["trace"] if tr["step"] == st]
                w_arr = np.array([p["w_active"] for p in pts], dtype=np.float64)
                av_arr = np.array([p["a_viol"] for p in pts], dtype=np.float64)
                rows.append(dict(
                    step=st + 1,
                    lambda_mean=round(float(np.mean([p["lambda_gate"] for p in pts])), 4),
                    lambda_q25=round(float(np.percentile([p["lambda_gate"] for p in pts], 25)), 4),
                    lambda_q75=round(float(np.percentile([p["lambda_gate"] for p in pts], 75)), 4),
                    w_mean=[round(float(v), 4) for v in np.mean(w_arr, axis=0)],
                    a_viol_mean=[round(float(v), 4) for v in np.mean(av_arr, axis=0)],
                    n_feas_mean=round(float(np.mean([p["n_feas"] for p in pts])), 3),
                    accept_rate=round(float(np.mean([1.0 if p["adapted"] else 0.0 for p in pts])), 4),
                    explore_ratio=round(float(np.mean([p["explore_ratio"] for p in pts])), 4),
                ))
            by_split[sp_key] = rows
        return by_split

    # Also per-task trace summary for key contrasting tasks (continuous anneal trace + winner trace)
    def _build_pt_traces(arm_nm: str):
        pt_tr = {}
        for tk_id in ("OOD_M125_ShortField", "ID_M200_ShortField", "ID_M220_HeavyLong", "OOD_M380_HeavyFast", "ID_M200_Baseline"):
            sub = [e for e in cached_eps[arm_nm] if e["task_id"] == tk_id and e.get("trace")]
            if not sub:
                continue
            steps_sorted = sorted({tr["step"] for e in sub for tr in e["trace"]})
            rows = []
            for st in steps_sorted:
                pts = [tr for e in sub for tr in e["trace"] if tr["step"] == st]
                w_arr = np.array([p["w_active"] for p in pts], dtype=np.float64)
                rows.append(dict(
                    step=st + 1,
                    lambda_mean=round(float(np.mean([p["lambda_gate"] for p in pts])), 4),
                    w_mean=[round(float(v), 4) for v in np.mean(w_arr, axis=0)],
                    n_feas_mean=round(float(np.mean([p["n_feas"] for p in pts])), 3),
                ))
            pt_tr[tk_id] = rows
        return pt_tr

    phys_out = dict(
        schema="broad_speed_p2_physics_traces_v1",
        generated_at=now_iso(),
        first10_samples=first10_records,
        weight_traces_msca_v2=_agg_traces("MSCA_v2_Adapted"),
        weight_traces_anneal=_agg_traces("MSCA_v2_K3"),
        weight_traces_no_anneal=_agg_traces("MSCA_NoAnneal"),
        per_task_traces=_build_pt_traces("MSCA_v2_Adapted"),
        per_task_traces_anneal=_build_pt_traces("MSCA_v2_K3"),
    )
    phys_path.write_text(json.dumps(phys_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return bench_out, ab_out, phys_out


# ---------------------------------------------------------------------------
# Stage F: Ablation 5 — CPU Decision Latency Scaling & Break-Even K*
# ---------------------------------------------------------------------------
def run_compute_and_breakeven_benchmark(
    splits: dict[str, list[TLARTask]],
    bench_out: dict[str, Any],
    surr_path: Path,
    pool_path: Path,
    rgpe_path: Path,
) -> dict[str, Any]:
    torch.set_num_threads(1)
    surr = get_or_build_surrogate(cache_path=surr_path, n_workers=1)
    with pool_path.open("rb") as fh:
        _, l0_map = pickle.load(fh)
    with rgpe_path.open("rb") as fh:
        rgpe_full: RGPEBaseBank = pickle.load(fh)

    env = BroadSpeedHybridEnv(surr, l0_cache=l0_map)
    tk = splits["test_id"][1]  # ID_M200_Baseline
    tau_phys = encode_task_phys10d(tk)

    # Build a realistic 20-point observation prefix for fair single-thread CPU timing
    U_obs = make_initial_l0_sobol(env, n_init=20, seed=777)
    Y_obs, G4_obs, V_obs, _ = env.evaluate_batch(U_obs, tk)
    menu_gen = CandidateMenu18D(dim=DIM_18D, n_global=128, n_local=128, seed=888)
    menus = [menu_gen.generate(U_obs, Y_obs, V_obs, step=15 + i, budget=BUDGET) for i in range(12)]

    frozen_model, _, ck = load_checkpoint(FROZEN_DIR / "msca_p2_frozen_winner.pt")
    win_k = int(ck.get("extra", {}).get("adapt_steps", 3))
    cei_pol = StandardCEIPolicy(fit_hypers=True)
    msca_pol = MSCAv2Policy(frozen_model, adapt_steps=win_k, inner_lr=0.05, use_rollback=True, fit_hypers=True, seed=7)

    # Warm up
    cei_pol.select(U_obs, Y_obs, G4_obs, V_obs, menus[0], tau_phys, step=20, budget=BUDGET)
    msca_pol.select(U_obs, Y_obs, G4_obs, V_obs, menus[0], tau_phys, step=20, budget=BUDGET)

    # Measure Standard_cEI and MSCA_v2 across 10 steps (O(1) in N_src!)
    cei_ms = []
    msca_ms = []
    for i in range(10):
        t0 = time.perf_counter()
        cei_pol.select(U_obs, Y_obs, G4_obs, V_obs, menus[i + 1], tau_phys, step=18 + i, budget=BUDGET)
        cei_ms.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        msca_pol.select(U_obs, Y_obs, G4_obs, V_obs, menus[i + 1], tau_phys, step=18 + i, budget=BUDGET)
        msca_ms.append((time.perf_counter() - t0) * 1000.0)

    scaling = []
    for n_src in (8, 16, 32, 48):
        sub_bank = rgpe_full.subset(n_src)
        rgpe_pol = RGPETransferCEIPolicy(bank=sub_bank, fit_hypers=True, seed=7)
        rgpe_pol.select(U_obs, Y_obs, G4_obs, V_obs, menus[0], tau_phys, step=20, budget=BUDGET)
        r_ms = []
        for i in range(10):
            t0 = time.perf_counter()
            rgpe_pol.select(U_obs, Y_obs, G4_obs, V_obs, menus[i + 1], tau_phys, step=18 + i, budget=BUDGET)
            r_ms.append((time.perf_counter() - t0) * 1000.0)
        scaling.append(dict(
            N_src=n_src,
            Standard_cEI_ms=round(float(np.mean(cei_ms)), 2),
            Standard_cEI_std_ms=round(float(np.std(cei_ms)), 2),
            MSCA_v2_ms=round(float(np.mean(msca_ms)), 2),
            MSCA_v2_std_ms=round(float(np.std(msca_ms)), 2),
            RGPE_ms=round(float(np.mean(r_ms)), 2),
            RGPE_std_ms=round(float(np.std(r_ms)), 2),
        ))

    # Break-even analysis using Phase 1 real measured C_off = 107.40 core*h
    p_all = bench_out["paired_msca_vs_baselines"]["all"]["Standard_cEI"]
    p_id = bench_out["paired_msca_vs_baselines"]["test_id"]["Standard_cEI"]
    p_ood = bench_out["paired_msca_vs_baselines"]["test_ood"]["Standard_cEI"]

    # Also compute savings vs TuRBO and DE (and exact online cost per eval)
    p_turbo = bench_out["paired_msca_vs_baselines"]["all"]["TuRBO_Constrained"]

    def _breakeven_block(evals_saved: float, eval_core_h: float):
        c_save = max(evals_saved, 0.0) * eval_core_h
        k_star = (PHASE1_OFFLINE_CORE_H / c_save) if c_save > 1e-6 else None
        return dict(
            evals_saved_per_task=round(evals_saved, 2),
            online_core_h_per_eval=eval_core_h,
            c_save_core_h_per_task=round(c_save, 3),
            K_star_tasks=round(k_star, 1) if k_star is not None else None,
        )

    # Note: Offline training CPU cost of MSCA 2.0 itself (~0.05 core*h, negligible vs 107.40 core*h SU2 source bank!)
    train_sum = json.loads((VAL_DIR / "p2_meta_training_summary.json").read_text(encoding="utf-8"))
    msca_train_core_h = round(float(train_sum["variants"]["MSCA_v2_Anneal"]["elapsed_s"]) / 3600.0, 4)

    out = dict(
        schema="broad_speed_p2_compute_breakeven_v1",
        generated_at=now_iso(),
        C_off_su2_core_h=PHASE1_OFFLINE_CORE_H,
        C_off_msca_train_core_h=msca_train_core_h,
        C_off_total_core_h=round(PHASE1_OFFLINE_CORE_H + msca_train_core_h, 3),
        online_eval_core_h_nominal=ONLINE_4CASE_CORE_H_NOM,
        online_eval_core_h_band=list(ONLINE_4CASE_CORE_H_BAND),
        decision_latency_scaling=scaling,
        breakeven_vs_cEI_all_nominal=_breakeven_block(p_all["evals_saved_mean"], ONLINE_4CASE_CORE_H_NOM),
        breakeven_vs_cEI_all_low=_breakeven_block(p_all["evals_saved_mean"], ONLINE_4CASE_CORE_H_BAND[0]),
        breakeven_vs_cEI_all_high=_breakeven_block(p_all["evals_saved_mean"], ONLINE_4CASE_CORE_H_BAND[1]),
        breakeven_vs_cEI_id=_breakeven_block(p_id["evals_saved_mean"], ONLINE_4CASE_CORE_H_NOM),
        breakeven_vs_cEI_ood=_breakeven_block(p_ood["evals_saved_mean"], ONLINE_4CASE_CORE_H_NOM),
        breakeven_vs_TuRBO_all=_breakeven_block(p_turbo["evals_saved_mean"], ONLINE_4CASE_CORE_H_NOM),
        # Also include full-sweep (12-case = 0.67 core*h/eval) scenario for reference
        breakeven_vs_cEI_full12case=_breakeven_block(p_all["evals_saved_mean"], 0.671),
    )
    (VAL_DIR / "p2_compute_breakeven.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def main():
    parser = argparse.ArgumentParser(description="Run BroadSpeed-P2 end-to-end pipeline.")
    parser.add_argument("--workers", type=int, default=18)
    args = parser.parse_args()

    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    VAL_DIR.mkdir(parents=True, exist_ok=True)
    t_all = time.perf_counter()

    # 1. Task 2.1 Surrogate, CV Audit, Task Splits, Exact L0 Pool & RGPE Source Bank
    cv_path = VAL_DIR / "p2_surrogate_cv_audit.json"
    if not cv_path.is_file():
        run_5fold_cv_audit(out_dir=VAL_DIR, n_workers=5)
    surr_path = RUNS_DIR / "broad_speed_surrogate.pkl"
    surr = get_or_build_surrogate(cache_path=surr_path, n_workers=12)

    splits = build_broad_speed_task_splits(verify_nonempty_on_source=True)
    iso = verify_task_splits_isolation(splits)
    (VAL_DIR / "p2_task_splits.json").write_text(
        json.dumps(dict(
            isolation=iso,
            train=[t.to_dict() for t in splits["train"]],
            val=[t.to_dict() for t in splits["val"]],
            test_id=[t.to_dict() for t in splits["test_id"]],
            test_ood=[t.to_dict() for t in splits["test_ood"]],
        ), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    pool_path = RUNS_DIR / "l0_pool_2048.pkl"
    U_pool, l0_map = get_or_build_l0_global_pool(n_sobol=2048, n_workers=args.workers, cache_path=pool_path)
    env_main = BroadSpeedHybridEnv(surr, l0_cache=l0_map)

    ref_path = VAL_DIR / "p2_reference_optima.json"
    if ref_path.is_file():
        ref_opt = json.loads(ref_path.read_text(encoding="utf-8"))
    else:
        ref_opt = compute_reference_optima(env_main, U_pool, splits["val"] + splits["test_id"] + splits["test_ood"])
        ref_path.write_text(json.dumps(ref_opt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[Stage A] Computed reference optima across {len(ref_opt)} val/test tasks.", flush=True)

    rgpe_path = RUNS_DIR / "rgpe_base_bank.pkl"
    if not rgpe_path.is_file():
        t_r = time.perf_counter()
        rgpe_bank = RGPEBaseBank.build_from_train_tasks(splits["train"])
        with rgpe_path.open("wb") as fh:
            pickle.dump(rgpe_bank, fh)
        print(f"[Stage A] Built 48-task RGPE source bank in {time.perf_counter()-t_r:.1f}s", flush=True)

    # 2. Stage B: Trajectory Bank for train_48 + val_12
    bank_path = RUNS_DIR / "train_val_bank_p2.pkl"
    get_or_build_training_bank(splits, surr_path, pool_path, n_workers=args.workers)

    # 3. Stage C: Parallel Meta-Training of all 8 Neural Models
    print("=== Stage C: Parallel Meta-Training (8 Variants) ===", flush=True)
    train_all_variants(bank_path, n_workers=min(8, args.workers))

    # 4. Stage D: Strict val_12 Model Selection & Phase 3 Freeze
    print("=== Stage D: val_12 Model Selection & Phase 3 Winner Freeze ===", flush=True)
    val_sel = run_val12_selection(splits, ref_opt, surr_path, pool_path, rgpe_path, n_workers=args.workers)

    # 5. Stage E: 7-Arm Blind Benchmark + 5 Ablations (10 tasks x 5 seeds x B=40)
    print("=== Stage E: 7-Arm Benchmark + 5 Ablations on 10 Blind Tasks (6 ID + 4 OOD) ===", flush=True)
    bench_out, ab_out, _ = run_blind_benchmark_and_ablations(
        splits, ref_opt, val_sel, surr_path, pool_path, rgpe_path, n_workers=args.workers
    )

    # 6. Stage F: Compute Scaling & Break-Even Analysis
    print("=== Stage F: Ablation 5 CPU Latency Scaling & Break-Even Analysis ===", flush=True)
    comp_out = run_compute_and_breakeven_benchmark(splits, bench_out, surr_path, pool_path, rgpe_path)

    print(f"\n=== ALL STAGES COMPLETE in {(time.perf_counter()-t_all)/60.0:.2f} min ===", flush=True)
    print("--- 7-Arm Blind Summary (ID vs OOD) ---")
    for sp in ("test_id", "test_ood", "all"):
        print(f"  [{sp.upper()}]")
        for anm in bench_out["main_arm_names"]:
            sm = bench_out["summary_by_split"][sp][anm]
            print(
                f"    {anm:20s} | Hits={sm['hits_b40']:2d}/{sm['n_episodes']} | TTFF={sm['ttff_mean_pen']:5.2f} | "
                f"AUC={sm['auc_mean']*100:5.2f}% | B40Gap={str(sm['b40_rel_gap_mean_pct']):>6s}% (med {str(sm['b40_rel_gap_median_pct']):>6s}%) | "
                f"L0={sm['l0_legal_rate_mean']*100:5.1f}%"
            )
    print("--- Break-Even vs Standard_cEI (Nominal 0.275 core*h/eval) ---")
    print(json.dumps(comp_out["breakeven_vs_cEI_all_nominal"], indent=2))


if __name__ == "__main__":
    main()
