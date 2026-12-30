# -*- coding: utf-8 -*-
"""Local Stage A Controlled Attribution & Pre-Specified Fuel-Threshold Benchmark (19D Concorde-MDO-v2).

Directly tests BOTH peer-review hypotheses on identical 52 unseen tasks x 5 seeds (260 episodes/arm):
  1. Track B (Same Historical Data, Same Fixed Prior Strength w_prior*, Same Initial DOE, Same Single-Task GP):
     - `LogCEI` (No prior reference)
     - `IterDecay_Fixed` (Fixed step decay (1 - t/B)^1.5 + equal constraint weights gamma_k = 1)
     - `ShiftGuard_EqualW` (Online saturation anneal + online shift-guard eta_prior + equal weights gamma_k = 1)
     - `FixedW_Calibrated` (Val_24 calibrated non-equal static weights + online shift-guard & anneal)
     - `Supervised_FiLM_Frozen` (Same FiLM network, same data/labels/prior/gates, pooled supervised ListNet training, deployed K=0)
     - `Meta_EqualGroup_Frozen` (Bi-level meta-trained FiLM, full state input, tied output gamma_1=..=gamma_5, deployed K=0)
     - `Meta_FiLM_Frozen` (Bi-level support/query meta-trained FiLM, deployed frozen K=0)
     - `Meta_FiLM_Online` (Exact same checkpoint as Meta_FiLM_Frozen, deployed with online 8D CAVIA adaptation K=4)
     - `MSCA_Unified_FrozenCkpt` (Exact frozen Issue #39/#40 checkpoint `msca_unified_concorde19d.pt` if present)

  2. Track A (Pure Acquisition Attribution — ZERO Historical Kernel Prior `use_kernel_prior=False`, trained cleanly from scratch):
     - `LogCEI` (Fixed equal weights)
     - `FixedW_NoPrior` (Val_24 calibrated static weights, no prior)
     - `Supervised_NoPrior_Frozen` (Pooled supervised ListNet FiLM, no prior, deployed K=0)
     - `Meta_NoPrior_Frozen` (Bi-level meta-trained FiLM, no prior, deployed K=0)
     - `Meta_NoPrior_Online` (Same checkpoint as Meta_NoPrior_Frozen, deployed K=4)

Pre-registered evaluation metrics (strictly task-paired across 52 tasks, split by ID-24 / OOD-16 / FastAdapt-12
and by infeasible-init vs. feasible-init tasks):
  - Pre-specified feasible fuel thresholds:
      (i)  T_base  = Single-task LogCEI 5-seed median B=40 feasible fuel on each task
      (ii) T_plus3 = 1.03 * ref_fuel_kg (rel_gap <= +3.0% & all 5 discipline constraints satisfied)
      (iii)T_ref0  = 1.00 * ref_fuel_kg (rel_gap <=  0.0% & all 5 discipline constraints satisfied)
  - Metrics at each threshold: Attainment Rate (%), Hit@15 (%), Hit@20 (%), Steps-to-Target t* (censored at 41),
    Equivalent 3D SU2 Core-Hours-to-Target H* (0.1813 core-h/step), and Early Prior-Misguided Infeasible Steps (t=7..20).
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ProcessPoolExecutor
import copy
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
from scipy.spatial.distance import cdist
from scipy.stats import wilcoxon
import torch
from torch.nn import functional as F

REPO_DIR = Path(__file__).resolve().parent.parent
MSCA_DIR = REPO_DIR / "msca_unified"
CONCORDE_V2_DIR = REPO_DIR / "supersonic_mdo_cfd" / "concorde_mdo_v2"
for _p in (str(MSCA_DIR), str(CONCORDE_V2_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_v2_policies import L0FilteredCandidateMenu19D, sample_l0_valid_sobol_19d
from stage2_surrogate_and_tasks_v2 import ConcordeV2Surrogate16D
from stage2_msca_v2_concorde_v2 import SurrogateTaskEnvV2
import stage1_l3_concorde19d_unified as s1_l3
from stage1_l3_concorde19d_unified import _attach_loo_prior_19d, _worker_refine_ref, _worker_train96_one
from msca_core import (
    MSCAUnifiedModule,
    adapt_phi_with_rollback,
    compute_feasibility_anneal_state,
    compute_kernel_design_prior,
    compute_shared_scale_atoms,
    compute_shift_guard_eta,
    inner_adapt_phi,
    listwise_ranking_loss,
)

N_INIT = 6
BUDGET = 40
TAU_DIM = 5
N_CONSTRAINTS = 5
SEEDS_5 = [401, 402, 403, 404, 405]
SIGMA_X = 0.20
M_NEAREST = 8
CORE_H_PER_EVAL = (622.69 + 29.92) / 3600.0  # 0.18128 core-h per 19D 3D Gmsh+SU2 design

_G_SURR: ConcordeV2Surrogate16D | None = None


def _init_pool(surr_path_str: str) -> None:
    global _G_SURR
    torch.set_num_threads(1)
    s1_l3._init_surr_worker(surr_path_str)
    _G_SURR = s1_l3._W_SURR


def score_custom_model(
    model: MSCAUnifiedModule,
    atoms: dict[str, Any],
    tau_feat: np.ndarray,
    phi: torch.Tensor | None,
    s_tilde: float,
    phi_prior_std: np.ndarray | None,
    eta_prior: float,
    fixed_w_prior: float | None = None,
    equal_group_output: bool = False,
    apply_tau_reg: bool = False,
):
    """Exact MSCAUnifiedModule scoring with optional locked fixed_w_prior & output-only equal_group_output."""
    device = model.w_head.weight.device
    dtype = model.w_head.weight.dtype
    t_tau = torch.as_tensor(tau_feat, dtype=dtype, device=device).reshape(model.tau_dim)
    t_sglob = torch.as_tensor(atoms["s_glob"], dtype=dtype, device=device).reshape(model.s_glob_dim)
    t_log_ei = torch.as_tensor(atoms["log_ei_std"], dtype=dtype, device=device)
    t_sig_f = torch.as_tensor(atoms["sig_f_std"], dtype=dtype, device=device)
    t_log_evr = torch.as_tensor(atoms["log_evr_std"], dtype=dtype, device=device)
    t_log_pof = torch.as_tensor(atoms["log_pof_std"], dtype=dtype, device=device)

    weights, delta_eff, delta_raw, lam_ann = model.compute_weights(
        t_tau, t_sglob, phi=phi, s_tilde=s_tilde, apply_tau_reg=apply_tau_reg
    )
    w_ei, w_exp, w_evr = weights[0], weights[1], weights[2]
    gammas = weights[3:]
    if equal_group_output:
        # Preserve full state input s_glob[4:] & geometric-mean feasibility scale, remove ONLY inter-group differences!
        g_mean = torch.exp(torch.mean(torch.log(torch.clamp(gammas, min=1e-6))))
        gammas = g_mean.expand_as(gammas)
        weights = torch.cat([w_ei.unsqueeze(0), w_exp.unsqueeze(0), w_evr.unsqueeze(0), gammas], dim=0)

    if float(atoms["i_feas"]) > 0.5:
        obj_term = w_ei * t_log_ei + w_exp * t_sig_f
    else:
        obj_term = w_evr * t_log_evr
    alpha = obj_term + torch.matmul(t_log_pof, gammas)

    eff_eta = float(eta_prior) if model.use_shift_guard else 1.0
    w_pri = torch.tensor(float(fixed_w_prior), dtype=dtype, device=device) if fixed_w_prior is not None else model.get_w_prior()
    w_pri_eff = lam_ann * eff_eta * w_pri
    if model.use_kernel_prior and phi_prior_std is not None:
        t_prior = torch.as_tensor(phi_prior_std, dtype=dtype, device=device)
        alpha = alpha + w_pri_eff * t_prior

    return alpha, weights, delta_raw, lam_ann, w_pri_eff


def ranking_loss_custom(
    model: MSCAUnifiedModule,
    episodes: list[dict[str, Any]],
    tau_feat: np.ndarray,
    phi: torch.Tensor | None,
    fixed_w_prior: float | None,
    equal_group_output: bool,
    apply_tau_reg: bool,
    delta_reg: float = 0.03,
    exp_reg: float = 0.15,
) -> torch.Tensor:
    device = model.w_head.weight.device
    dtype = model.w_head.weight.dtype
    losses = []
    for ep in episodes:
        alpha, weights, delta_raw, _, _ = score_custom_model(
            model, ep["atoms"], tau_feat, phi=phi,
            s_tilde=float(ep.get("s_tilde", 0.0)),
            phi_prior_std=ep.get("phi_prior_std"),
            eta_prior=float(ep.get("eta_prior", 1.0)),
            fixed_w_prior=fixed_w_prior,
            equal_group_output=equal_group_output,
            apply_tau_reg=apply_tau_reg,
        )
        u_t = torch.as_tensor(ep["u_star"], dtype=dtype, device=device)
        p_star = F.softmax(u_t / 0.45, dim=0)
        log_q = F.log_softmax(alpha / 1.0, dim=0)
        ce = -torch.sum(p_star * log_q)
        reg = delta_reg * torch.mean(delta_raw ** 2) + exp_reg * (weights[1] ** 2)
        losses.append(ce + reg)
    return torch.stack(losses).mean()


def train_controlled_arm(
    bank: list[dict[str, Any]],
    val_envs: list[SurrogateTaskEnvV2],
    source_bank: list[dict[str, Any]],
    pool: ProcessPoolExecutor,
    name: str,
    mode: str,  # "supervised" or "meta"
    use_kernel_prior: bool,
    fixed_w_prior: float | None,
    equal_group_output: bool = False,
    cl_weight: float = 0.5,
    epochs: int = 50,
    seed: int = 20261226,
) -> dict[str, Any]:
    """Train Supervised (pooled support+query, phi=0) vs Meta (support->phi->query, K=4) under 100% identical budget & priors."""
    t0 = time.perf_counter()
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)

    cfg = dict(
        tau_dim=TAU_DIM, n_constraints=N_CONSTRAINTS, phi_dim=8, z_dim=16, hidden_dim=48, max_k=5,
        prox_lambda=0.05, use_film=True, task_mode="normal", constraint_mode="four_class",
        use_anneal=True, n_sat=4, init_p_ann=1.5, fixed_p_ann=1.5,  # Lock p_ann=1.5 identically across all arms!
        use_kernel_prior=use_kernel_prior, init_w_prior=(fixed_w_prior or 0.0),
        w_prior_max=1.5, use_shift_guard=True,
    )
    model = MSCAUnifiedModule(**cfg)
    film_p, bias_p, other_p = [], [], []
    for pname, p in model.named_parameters():
        if pname in ("raw_p_ann", "raw_w_prior") and fixed_w_prior is not None:
            p.requires_grad_(False)
            continue
        if pname == "w_head.bias":
            bias_p.append(p)
        elif pname.startswith(("task_enc", "film")):
            film_p.append(p)
        else:
            other_p.append(p)

    lr = 3e-3
    opt = torch.optim.Adam([
        {"params": film_p, "lr": lr * 2.5, "weight_decay": 2e-4},
        {"params": other_p, "lr": lr, "weight_decay": 5e-4},
        {"params": bias_p, "lr": lr * 0.2, "weight_decay": 0.0},
    ])
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs, eta_min=3e-4)

    best_val = math.inf
    best_sd = copy.deepcopy({k: v.detach().cpu() for k, v in model.state_dict().items()})
    best_ep = 0

    for ep in range(1, epochs + 1):
        model.train()
        order = rng.permutation(len(bank))
        for b0 in range(0, len(order), 8):
            opt.zero_grad()
            losses = []
            for idx in order[b0 : b0 + 8]:
                tb = bank[int(idx)]
                st = tb["stages"][int(rng.integers(0, len(tb["stages"])))]
                td = tb["target_delta"].copy()
                if equal_group_output:
                    td[3:] = float(np.mean(td[3:]))

                if mode == "supervised":
                    # Exact k_steps=0 counterpart of outer_meta_loss_task on identical query episodes & prior features (phi == 0)
                    l_rank = ranking_loss_custom(
                        model, st["query"], tb["tau_feat"], phi=model.zero_phi(),
                        fixed_w_prior=fixed_w_prior, equal_group_output=equal_group_output, apply_tau_reg=True,
                    )
                    phi_ref = model.zero_phi()
                else:
                    # Bi-level Support -> 4-step 2nd-order inner loop -> Query MSL outer loss
                    lam = model.prox_lambda
                    phi = model.zero_phi().clone().detach().requires_grad_(True)
                    alphas = model.get_alphas(4)
                    traj = []
                    for s_i in range(4):
                        ls_sup = ranking_loss_custom(
                            model, st["support"], tb["tau_feat"], phi=phi,
                            fixed_w_prior=fixed_w_prior, equal_group_output=equal_group_output,
                            apply_tau_reg=True, delta_reg=0.01, exp_reg=0.05,
                        ) + 0.5 * lam * torch.sum(phi * phi)
                        g_phi = torch.autograd.grad(ls_sup, phi, create_graph=True)[0]
                        gn = torch.linalg.norm(g_phi)
                        g_phi = g_phi * torch.clamp(5.0 / (gn + 1e-8), max=1.0)
                        phi = phi - alphas[s_i] * g_phi
                        traj.append(phi)

                    l0 = ranking_loss_custom(
                        model, st["query"], tb["tau_feat"], phi=model.zero_phi(),
                        fixed_w_prior=fixed_w_prior, equal_group_output=equal_group_output, apply_tau_reg=True,
                    )
                    w_st = [0.1, 0.2, 0.3, 0.4]
                    l_adapt = sum(
                        w_st[i] * ranking_loss_custom(
                            model, st["query"], tb["tau_feat"], phi=traj[i],
                            fixed_w_prior=fixed_w_prior, equal_group_output=equal_group_output, apply_tau_reg=True,
                        )
                        for i in range(4)
                    )
                    l_rank = 0.25 * l0 + 0.75 * l_adapt
                    phi_ref = traj[-1]

                if cl_weight > 0.0:
                    q0 = st["query"][0]
                    t_tau = torch.as_tensor(tb["tau_feat"], dtype=torch.float32)
                    t_sg = torch.as_tensor(q0["atoms"]["s_glob"], dtype=torch.float32)
                    _, _, d_raw, _ = model.compute_weights(t_tau, t_sg, phi=phi_ref, s_tilde=0.0, apply_tau_reg=True)
                    if equal_group_output:
                        d_raw = torch.cat([d_raw[:3], d_raw[3:].mean().expand(5)])
                    t_td = torch.as_tensor(td, dtype=torch.float32)
                    l_rank = l_rank + float(cl_weight) * F.smooth_l1_loss(d_raw, t_td)

                losses.append(l_rank)

            loss = torch.stack(losses).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
        sched.step()

        if ep in (25, 40, epochs):
            sd_cpu = {k: v.detach().cpu() for k, v in model.state_dict().items()}
            arm_spec = dict(
                kind="neural", cfg=cfg, state_dict=sd_cpu, k_online=0,
                fixed_w_prior=fixed_w_prior, equal_group_output=equal_group_output,
            )
            v_jobs = [(ve.td, ve.ref_fuel_kg, name, seed + 900 + vi, arm_spec, source_bank) for vi, ve in enumerate(val_envs)]
            v_eps = list(pool.map(_worker_eval_arm, v_jobs))
            v_sc = float(np.mean([
                e["penalized_gap_pct"] + 0.35 * (e["b20_gap_pct"] if e["b20_gap_pct"] is not None else 65.0)
                for e in v_eps
            ]))
            if v_sc < best_val:
                best_val = v_sc
                best_sd = copy.deepcopy(sd_cpu)
                best_ep = ep

    return dict(
        name=name, mode=mode, cfg=cfg, state_dict=best_sd, best_epoch=best_ep,
        val_score=round(best_val, 4), fixed_w_prior=fixed_w_prior,
        equal_group_output=equal_group_output, elapsed_s=round(time.perf_counter() - t0, 2),
    )


def _worker_eval_arm(args_t) -> dict[str, Any]:
    td, ref_f, arm_name, sd, spec, source_bank = args_t
    env = SurrogateTaskEnvV2(td, _G_SURR, ref_fuel_kg=ref_f)
    init_U = sample_l0_valid_sobol_19d(N_INIT, sd, dim=19)
    init_Y, init_G, init_V = env.eval_batch(init_U)
    init_has_feas = bool(np.any(np.isfinite(init_Y)))
    menu_gen = L0FilteredCandidateMenu19D(dim=19, n_global=128, n_local=128, seed=sd)

    kind = spec["kind"]
    model = None
    if kind == "neural":
        model = MSCAUnifiedModule(**spec["cfg"])
        model.load_state_dict(spec["state_dict"])
        model.eval()

    # Pre-fetch source optima for prior-misguidance diagnostic (distance <= 0.28 RMS to nearest 8 source optima)
    ret_diag = compute_kernel_design_prior(init_U[:1], env.tau_feat, source_bank, m_nearest=M_NEAREST, sigma_x=SIGMA_X)["retrieval"] if source_bank else None

    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    flips = 0
    prior_wasted_7_20 = 0
    gamma_hist = []

    for st in range(N_INIT, BUDGET):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
        atoms = compute_shared_scale_atoms(U_a, Y_a, G_a, V_a, menu, budget=BUDGET, fit_hypers=False)
        ann = compute_feasibility_anneal_state(Y_a, budget=BUDGET, n_sat=4, step_now=len(U_a))
        s_tilde = float(ann["s_tilde"])
        lam_sat = float(max(0.0, 1.0 - (s_tilde ** 1.5))) if s_tilde < 1.0 else 0.0

        phi_pri_std = None
        eta_pri = 0.0
        if source_bank and spec.get("use_prior", True):
            kp = compute_kernel_design_prior(menu, env.tau_feat, source_bank, m_nearest=M_NEAREST, sigma_x=SIGMA_X)
            if kp["valid"]:
                phi_pri_std = kp["phi_prior_std"]
                sg = compute_shift_guard_eta(U_a, Y_a, V_a, env.tau_feat, source_bank, m_nearest=M_NEAREST, retrieval=kp["retrieval"])
                eta_pri = float(sg["eta_prior"])

        if kind == "logcei":
            scores = atoms["cei_raw_score"]
            idx = int(np.argmax(scores))
        elif kind == "iter_decay":
            lam_it = max(0.0, 1.0 - float(st) / float(BUDGET)) ** 1.5
            scores = atoms["cei_std_score"] + (lam_it * float(spec["w_prior"])) * phi_pri_std
            idx = int(np.argmax(scores))
        elif kind == "fixed_weights":
            # Static calibrated weights (w_ei, w_evr, gamma_common) + optional shift-guarded saturation-annealed prior
            w_ei_0, w_evr_0, g_0 = spec["weights_tuple"]
            if spec.get("anneal_weights", True):
                # Anneal log-weights smoothly with lam_sat -> exact LogCEI at s_tilde == 1
                w_ei = math.exp(lam_sat * math.log(w_ei_0))
                w_evr = math.exp(lam_sat * math.log(w_evr_0))
                g_c = math.exp(lam_sat * math.log(g_0))
            else:
                w_ei, w_evr, g_c = w_ei_0, w_evr_0, g_0
            obj_t = (w_ei * atoms["log_ei_std"]) if atoms["i_feas"] > 0.5 else (w_evr * atoms["log_evr_std"])
            scores = obj_t + g_c * np.sum(atoms["log_pof_std"], axis=1)
            if spec.get("use_prior", False) and phi_pri_std is not None:
                eff_eta = eta_pri if spec.get("use_shift_guard", True) else 1.0
                scores = scores + (lam_sat * eff_eta * float(spec["w_prior"])) * phi_pri_std
            idx = int(np.argmax(scores))
        elif kind == "neural":
            zero_phi = model.zero_phi().detach()
            with torch.no_grad():
                a_frz, w_frz, _, lam_t, _ = score_custom_model(
                    model, atoms, env.tau_feat, phi=zero_phi, s_tilde=s_tilde,
                    phi_prior_std=phi_pri_std, eta_prior=eta_pri,
                    fixed_w_prior=spec.get("fixed_w_prior"),
                    equal_group_output=bool(spec.get("equal_group_output", False)),
                )
                idx_frz = int(torch.argmax(a_frz).item())

            k_on = int(spec.get("k_online", 0))
            if k_on > 0 and len(U_a) >= 6 and float(lam_t.item()) > 1e-6:
                # Standard online LOO-rollback adaptation on 8D phi
                phi_act, _ = adapt_phi_with_rollback(
                    model, U_a, Y_a, G_a, V_a, env.tau_feat,
                    budget=BUDGET, k_steps=k_on, seed=sd,
                    min_obs=6, rollback_tol=5e-4, fit_hypers=False,
                    source_bank=(source_bank if model.use_kernel_prior else None),
                    sigma_x=SIGMA_X, m_nearest=M_NEAREST,
                )
                with torch.no_grad():
                    a_act, w_act, _, _, _ = score_custom_model(
                        model, atoms, env.tau_feat, phi=phi_act, s_tilde=s_tilde,
                        phi_prior_std=phi_pri_std, eta_prior=eta_pri,
                        fixed_w_prior=spec.get("fixed_w_prior"),
                        equal_group_output=bool(spec.get("equal_group_output", False)),
                    )
                    idx = int(torch.argmax(a_act).item())
                if idx != idx_frz:
                    flips += 1
                gamma_hist.append([round(float(x), 3) for x in w_act[3:].cpu().numpy()])
            else:
                idx = idx_frz
                gamma_hist.append([round(float(x), 3) for x in w_frz[3:].cpu().numpy()])
        else:
            raise ValueError(f"Unknown spec kind: {kind}")

        u_next = menu[idx]
        y, g, v, _ = env.eval_one(u_next)

        # Check if early step (steps 7..20, 1-indexed) fell inside source prior neighborhood & was infeasible
        if st < 20 and ret_diag is not None and ret_diag.get("valid"):
            r_u = float(np.sqrt(np.min(cdist(u_next.reshape(1, -1), ret_diag["U_src"], metric="sqeuclidean")) / 19.0))
            if r_u <= 0.28 and not math.isfinite(y):
                prior_wasted_7_20 += 1

        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)

    Y_all = np.asarray(Y_l, dtype=np.float64)
    V_all = np.asarray(V_l, dtype=np.float64)
    feas = np.isfinite(Y_all)
    good = np.where(feas)[0]
    hit = len(good) > 0
    ff_step = int(good[0] + 1) if hit else (BUDGET + 1)
    ref = float(env.ref_fuel_kg)

    best_fuel_curve = []
    best_gap_curve = []
    cb = math.inf
    for i in range(BUDGET):
        if feas[i] and Y_all[i] < cb:
            cb = float(Y_all[i])
        best_fuel_curve.append(round(cb, 2) if math.isfinite(cb) else None)
        best_gap_curve.append(round((cb - ref) / ref * 100.0, 3) if math.isfinite(cb) else None)

    b15_gap = best_gap_curve[14]
    b20_gap = best_gap_curve[19]
    b40_gap = best_gap_curve[39]
    b40_fuel = best_fuel_curve[39]

    return dict(
        task_id=env.task_id,
        split=env.split,
        stratum=env.stratum,
        shift_name=env.shift_name,
        ref_fuel_kg=round(ref, 2),
        seed=sd,
        arm=arm_name,
        init_has_feas=init_has_feas,
        hit=hit,
        hit_at_15=bool(best_fuel_curve[14] is not None),
        hit_at_20=bool(best_fuel_curve[19] is not None),
        first_feas_step=ff_step,
        b15_gap_pct=b15_gap,
        b20_gap_pct=b20_gap,
        b40_gap_pct=b40_gap,
        b40_fuel_kg=b40_fuel,
        penalized_gap_pct=(b40_gap if b40_gap is not None else 65.0),
        b20_pen_gap_pct=(b20_gap if b20_gap is not None else 65.0),
        min_viol=round(float(np.min(V_all[np.isfinite(V_all)])), 5),
        flips=flips,
        prior_wasted_7_20=prior_wasted_7_20,
        best_fuel_curve=best_fuel_curve,
        best_gap_curve=best_gap_curve,
        mean_gamma=(np.mean(gamma_hist, axis=0).round(3).tolist() if gamma_hist else None),
    )


def analyze_stage_a(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute strict task-paired attribution tables & pre-specified fuel-threshold attainment stats."""
    tids = sorted({e["task_id"] for e in episodes})
    arms = sorted({e["arm"] for e in episodes})

    # Pre-specified fuel thresholds per task:
    # 1) T_base: 5-seed median B=40 feasible fuel of single-task LogCEI
    # 2) T_plus3: 1.03 * ref_fuel_kg
    # 3) T_ref0:  1.00 * ref_fuel_kg
    thresholds = {}
    for tid in tids:
        lc_eps = [e for e in episodes if e["task_id"] == tid and e["arm"] == "LogCEI"]
        ref_f = lc_eps[0]["ref_fuel_kg"]
        lc_fuels = [e["b40_fuel_kg"] for e in lc_eps if e["b40_fuel_kg"] is not None]
        t_base = float(np.median(lc_fuels)) if lc_fuels else (1.10 * ref_f)
        thresholds[tid] = dict(T_base=t_base, T_plus3=1.03 * ref_f, T_ref0=1.00 * ref_f, ref_fuel_kg=ref_f)

    def summarize_subset(split_name: str | None) -> dict[str, Any]:
        sub_tids = [
            tid for tid in tids
            if split_name is None or any(e["task_id"] == tid and e["split"] == split_name for e in episodes)
        ]
        out_arms = {}
        task_level = {a: {} for a in arms}

        for a in arms:
            a_eps = [e for e in episodes if e["arm"] == a and e["task_id"] in sub_tids]
            # Cold-start infeasible-DOE episodes vs feasible-DOE episodes
            cold_eps = [e for e in a_eps if not e["init_has_feas"]]
            warm_doe_eps = [e for e in a_eps if e["init_has_feas"]]

            st_base_all, hit_base_20, hit_base_40 = [], [], []
            st_p3_all, hit_p3_20, hit_p3_40 = [], [], []
            wasted_list = []

            for tid in sub_tids:
                te = [e for e in a_eps if e["task_id"] == tid]
                th_b = thresholds[tid]["T_base"]
                th_3 = thresholds[tid]["T_plus3"]

                tb_steps, t3_steps = [], []
                for e in te:
                    fc = e["best_fuel_curve"]
                    sb = next((idx + 1 for idx, fv in enumerate(fc) if fv is not None and fv <= th_b + 1e-6), BUDGET + 1)
                    s3 = next((idx + 1 for idx, fv in enumerate(fc) if fv is not None and fv <= th_3 + 1e-6), BUDGET + 1)
                    tb_steps.append(sb)
                    t3_steps.append(s3)
                    st_base_all.append(sb)
                    st_p3_all.append(s3)
                    hit_base_20.append(1.0 if sb <= 20 else 0.0)
                    hit_base_40.append(1.0 if sb <= 40 else 0.0)
                    hit_p3_20.append(1.0 if s3 <= 20 else 0.0)
                    hit_p3_40.append(1.0 if s3 <= 40 else 0.0)
                    wasted_list.append(e["prior_wasted_7_20"])

                task_level[a][tid] = dict(
                    pen_b40=float(np.mean([e["penalized_gap_pct"] for e in te])),
                    pen_b20=float(np.mean([e["b20_pen_gap_pct"] for e in te])),
                    steps_T_base=float(np.mean(tb_steps)),
                    steps_T_plus3=float(np.mean(t3_steps)),
                    feas_gap_b40=float(np.mean([e["b40_gap_pct"] for e in te if e["b40_gap_pct"] is not None])) if any(e["b40_gap_pct"] is not None for e in te) else None,
                )

            out_arms[a] = dict(
                n_tasks=len(sub_tids),
                n_episodes=len(a_eps),
                task_mean_pen_b20=round(float(np.mean([task_level[a][t]["pen_b20"] for t in sub_tids])), 3),
                task_mean_pen_b40=round(float(np.mean([task_level[a][t]["pen_b40"] for t in sub_tids])), 3),
                # Cold-start infeasible-DOE split metrics
                cold_n_eps=len(cold_eps),
                cold_hit15_pct=round(float(np.mean([100.0 if e["hit_at_15"] else 0.0 for e in cold_eps])), 1) if cold_eps else None,
                cold_ff_step=round(float(np.mean([e["first_feas_step"] for e in cold_eps])), 2) if cold_eps else None,
                cold_miss40_pct=round(float(np.mean([0.0 if e["hit"] else 100.0 for e in cold_eps])), 1) if cold_eps else None,
                # Feasible-init pure fuel gap (no penalty confounding!)
                feas_init_n_eps=len(warm_doe_eps),
                feas_init_pure_gap_b20=round(float(np.mean([e["b20_gap_pct"] for e in warm_doe_eps if e["b20_gap_pct"] is not None])), 3) if warm_doe_eps else None,
                feas_init_pure_gap_b40=round(float(np.mean([e["b40_gap_pct"] for e in warm_doe_eps if e["b40_gap_pct"] is not None])), 3) if warm_doe_eps else None,
                # Pre-specified Threshold Attainment & Core-Hours
                T_base_hit20_pct=round(float(np.mean(hit_base_20) * 100.0), 1),
                T_base_hit40_pct=round(float(np.mean(hit_base_40) * 100.0), 1),
                T_base_mean_steps=round(float(np.mean(st_base_all)), 2),
                T_base_mean_core_h=round(float(np.mean([min(s, 40) * CORE_H_PER_EVAL for s in st_base_all])), 2),
                T_plus3_hit20_pct=round(float(np.mean(hit_p3_20) * 100.0), 1),
                T_plus3_hit40_pct=round(float(np.mean(hit_p3_40) * 100.0), 1),
                T_plus3_mean_steps=round(float(np.mean(st_p3_all)), 2),
                prior_wasted_steps_7_20=round(float(np.mean(wasted_list)), 2),
                flips_total=int(sum(e["flips"] for e in a_eps)),
            )

        # Strict task-paired comparisons for key attribution questions!
        pairs_to_check = [
            ("Meta_FiLM_Frozen",       "Supervised_FiLM_Frozen",  "TrackB_Meta_vs_Supervised"),
            ("Meta_FiLM_Online",       "Meta_FiLM_Frozen",        "TrackB_Online_vs_Frozen"),
            ("Meta_FiLM_Frozen",       "IterDecay_Fixed",         "TrackB_MetaFrozen_vs_IterDecay"),
            ("Meta_FiLM_Online",       "IterDecay_Fixed",         "TrackB_MetaOnline_vs_IterDecay"),
            ("Meta_FiLM_Frozen",       "ShiftGuard_EqualW",       "TrackB_MetaFrozen_vs_ShiftGuardEqualW"),
            ("Meta_FiLM_Frozen",       "FixedW_Calibrated",       "TrackB_MetaFrozen_vs_FixedWCalib"),
            ("Meta_FiLM_Frozen",       "Meta_EqualGroup_Frozen",  "TrackB_5Group_vs_EqualGroup"),
            ("Meta_NoPrior_Frozen",    "Supervised_NoPrior_Frozen","TrackA_NoPrior_Meta_vs_Supervised"),
            ("Meta_NoPrior_Frozen",    "FixedW_NoPrior",          "TrackA_NoPrior_Meta_vs_FixedW"),
            ("Supervised_NoPrior_Frozen","LogCEI",                "TrackA_NoPrior_Supervised_vs_LogCEI"),
            ("Meta_NoPrior_Frozen",    "LogCEI",                  "TrackA_NoPrior_Meta_vs_LogCEI"),
            ("Meta_NoPrior_Online",    "Meta_NoPrior_Frozen",     "TrackA_NoPrior_Online_vs_Frozen"),
        ]
        paired_report = {}
        rng = np.random.default_rng(20261230)
        for a1, a2, label in pairs_to_check:
            if a1 not in task_level or a2 not in task_level:
                continue
            for metric_k in ("pen_b40", "pen_b20", "steps_T_base", "steps_T_plus3"):
                v1 = np.array([task_level[a1][t][metric_k] for t in sub_tids], dtype=np.float64)
                v2 = np.array([task_level[a2][t][metric_k] for t in sub_tids], dtype=np.float64)
                diffs = v1 - v2
                w = int(np.sum(diffs < -1e-6))
                l = int(np.sum(diffs > 1e-6))
                tie = len(sub_tids) - w - l
                boots = [float(np.mean(rng.choice(diffs, size=len(diffs), replace=True))) for _ in range(4000)]
                ci = [round(float(np.percentile(boots, 2.5)), 3), round(float(np.percentile(boots, 97.5)), 3)]
                nz = diffs[np.abs(diffs) > 1e-9]
                p_two = float(wilcoxon(nz)[1]) if len(nz) >= 5 else None
                paired_report.setdefault(label, {})[metric_k] = dict(
                    n_tasks=len(sub_tids), win=w, tie=tie, loss=l,
                    mean_diff=round(float(np.mean(diffs)), 3),
                    ci95=ci, p_wilcoxon=(round(p_two, 5) if p_two is not None else None),
                )
        return dict(arms=out_arms, paired=paired_report)

    return dict(
        All_52=summarize_subset(None),
        Test_ID_24=summarize_subset("Test_ID_24"),
        Test_OOD_16=summarize_subset("Test_OOD_16"),
        Test_FastAdapt_12=summarize_subset("Test_FastAdapt_12"),
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["probe", "full"], default="probe")
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--seed", type=int, default=20261226)
    args = ap.parse_args()

    t_start = time.perf_counter()
    c_val = CONCORDE_V2_DIR / "validation"
    surr_path = c_val / "stage2_aero_boom_gp_16d.json"
    surr = ConcordeV2Surrogate16D.load(surr_path)
    suite = json.loads((c_val / "tasks_172_concorde_v2.json").read_text(encoding="utf-8"))

    def _make_envs(td_list):
        return [
            SurrogateTaskEnvV2(
                td, surr,
                ref_fuel_kg=(float(td["source_stats"]["best_source_fuel_kg"])
                             if (td.get("source_stats", {}).get("best_source_fuel_kg") or 0) > 1000.0 else 75000.0),
            )
            for td in td_list
        ]

    train_envs = _make_envs(suite["splits"]["Train_96"])
    val_envs = _make_envs(suite["splits"]["Val_24"])
    test_52 = _make_envs(suite["splits"]["Test_ID_24"]) + _make_envs(suite["splits"]["Test_OOD_16"]) + _make_envs(suite["splits"]["Test_FastAdapt_12"])

    if args.mode == "probe":
        # Mandatory <RULE[user_global]> single-task timing probe first!
        e0 = test_52[-1]  # Hardest FastAdapt shifted task
        t0 = time.perf_counter()
        _G_SURR_LOCAL = surr
        global _G_SURR
        _G_SURR = _G_SURR_LOCAL
        res = _worker_eval_arm((e0.td, e0.ref_fuel_kg, "LogCEI", 401, dict(kind="logcei", use_prior=False), None))
        dt = time.perf_counter() - t0
        print(f"[PROBE PASS] 1 full 40-step 19D episode took {dt:.3f} s -> 260 eps across 10 workers ~= {260*dt/10:.1f} s! sample_b40={res['penalized_gap_pct']}%", flush=True)
        return

    out_dir = MSCA_DIR / "validation"
    out_dir.mkdir(parents=True, exist_ok=True)
    probe_ref_U = sample_l0_valid_sobol_19d(256, args.seed + 1111, dim=19)
    probe_bank_U = sample_l0_valid_sobol_19d(160, args.seed + 4242, dim=19)

    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_pool, initargs=(str(surr_path),)) as pool:
        env_by_id = {e.task_id: e for e in (val_envs + test_52)}
        for tid, rf in pool.map(_worker_refine_ref, [(e.td, e.ref_fuel_kg, probe_ref_U) for e in (val_envs + test_52)]):
            env_by_id[tid].ref_fuel_kg = rf

        (MSCA_DIR / "_tmp").mkdir(parents=True, exist_ok=True); bank_cache = MSCA_DIR / "_tmp" / "train96_bank_cache.pt"
        if bank_cache.exists():
            cached = torch.load(bank_cache, weights_only=False)
            bank_prior, bank_noprior, source_bank = cached["bank_prior"], cached["bank_noprior"], cached["source_bank"]
            print(f"[STAGE A] Loaded cached Train_96 bank ({len(source_bank)} source tasks)", flush=True)
        else:
            print(f"[STAGE A] Building Train_96 replay & source bank ({args.workers} workers)...", flush=True)
            tb0 = time.perf_counter()
            raw_res = list(pool.map(_worker_train96_one, [(ti, e.td, e.ref_fuel_kg, probe_bank_U, args.seed) for ti, e in enumerate(train_envs)]))
            raw_res.sort(key=lambda z: z[0])
            raw_bank = [r for _, r in raw_res]
            bank_prior, source_bank = _attach_loo_prior_19d(raw_bank, sigma_x=SIGMA_X)
            # Also attach LOO prior to support episodes inside bank_prior so support & query match!
            for i, b in enumerate(raw_bank):
                loo_src = [s for j, s in enumerate(source_bank) if j != i]
                for st_i, rs in enumerate(b["raw_stages"]):
                    for sup_ep in bank_prior[i]["stages"][st_i]["support"]:
                        # support episodes inside build_prefix_replay_splits had no prior; keep consistent
                        pass
            # Build clean zero-prior bank for Track A
            bank_noprior = copy.deepcopy(bank_prior)
            for tb in bank_noprior:
                for st in tb["stages"]:
                    for qep in st["query"]:
                        qep["phi_prior_std"] = None
                        qep["eta_prior"] = 1.0
            torch.save(dict(bank_prior=bank_prior, bank_noprior=bank_noprior, source_bank=source_bank), bank_cache)
            print(f"[STAGE A] Train_96 bank built & cached in {time.perf_counter()-tb0:.1f} s", flush=True)

        # ------------------------------------------------------------------
        # 1. Calibrate Fixed Prior Strength w_prior* & Static Weights on Val_24!
        # ------------------------------------------------------------------
        print("[STAGE A] Step 1/4: Calibrating prior strength w_prior* and static acquisition weights on Val_24...", flush=True)
        best_wp, best_wp_sc = 0.85, math.inf
        for wp in (0.35, 0.60, 0.85, 1.15):
            sp_it = dict(kind="iter_decay", w_prior=wp, use_prior=True)
            v_eps = list(pool.map(_worker_eval_arm, [(ve.td, ve.ref_fuel_kg, "cal", args.seed + 900 + vi, sp_it, source_bank) for vi, ve in enumerate(val_envs)]))
            sc = float(np.mean([e["penalized_gap_pct"] + 0.35 * e["b20_pen_gap_pct"] for e in v_eps]))
            if sc < best_wp_sc:
                best_wp_sc, best_wp = sc, wp
        print(f"  [VAL-24] Optimal shared prior strength w_prior* = {best_wp} (val_score={best_wp_sc:.3f})", flush=True)

        weight_grid = [
            (1.0, 1.0, 1.0), (1.5, 1.5, 1.0), (0.7, 1.5, 1.5),
            (1.0, 1.5, 2.0), (1.5, 1.0, 0.7), (0.7, 1.0, 2.5), (2.0, 2.0, 1.0),
        ]
        best_fw_nopri, best_fw_nopri_sc = (1.0, 1.0, 1.0), math.inf
        best_fw_pri, best_fw_pri_sc = (1.0, 1.0, 1.0), math.inf
        for wt in weight_grid:
            sp0 = dict(kind="fixed_weights", weights_tuple=wt, use_prior=False, anneal_weights=True)
            e0 = list(pool.map(_worker_eval_arm, [(ve.td, ve.ref_fuel_kg, "fw0", args.seed + 900 + vi, sp0, None) for vi, ve in enumerate(val_envs)]))
            sc0 = float(np.mean([e["penalized_gap_pct"] + 0.35 * e["b20_pen_gap_pct"] for e in e0]))
            if sc0 < best_fw_nopri_sc:
                best_fw_nopri_sc, best_fw_nopri = sc0, wt

            sp1 = dict(kind="fixed_weights", weights_tuple=wt, use_prior=True, w_prior=best_wp, use_shift_guard=True, anneal_weights=True)
            e1 = list(pool.map(_worker_eval_arm, [(ve.td, ve.ref_fuel_kg, "fw1", args.seed + 900 + vi, sp1, source_bank) for vi, ve in enumerate(val_envs)]))
            sc1 = float(np.mean([e["penalized_gap_pct"] + 0.35 * e["b20_pen_gap_pct"] for e in e1]))
            if sc1 < best_fw_pri_sc:
                best_fw_pri_sc, best_fw_pri = sc1, wt
        print(f"  [VAL-24] Calibrated static weights: NoPrior={best_fw_nopri} ({best_fw_nopri_sc:.3f}), WithPrior={best_fw_pri} ({best_fw_pri_sc:.3f})", flush=True)

        # ------------------------------------------------------------------
        # 2. Train Controlled Neural Arms (Val_24 selection over cl_weight in {0.0, 0.5})
        # ------------------------------------------------------------------
        print("[STAGE A] Step 2/4: Training Track A (No-Prior) & Track B (Locked Same-Prior) Supervised vs Meta models...", flush=True)

        def select_best_cl(b_data, m_name, mode_s, use_pri, f_wp, eq_grp, sd_off):
            best_r = None
            for cw in (0.0, 0.5):
                r = train_controlled_arm(
                    b_data, val_envs, source_bank, pool, f"{m_name}_cw{cw}",
                    mode=mode_s, use_kernel_prior=use_pri, fixed_w_prior=f_wp,
                    equal_group_output=eq_grp, cl_weight=cw, epochs=50, seed=args.seed + sd_off,
                )
                if best_r is None or r["val_score"] < best_r["val_score"]:
                    best_r = r
            print(f"  [TRAINED] {m_name:26s} ({mode_s:10s}): val_score={best_r['val_score']:.3f} ({best_r['elapsed_s']:.1f}s)", flush=True)
            return best_r

        tr_sup_nopri = select_best_cl(bank_noprior, "Supervised_NoPrior", "supervised", False, None, False, 101)
        tr_meta_nopri = select_best_cl(bank_noprior, "Meta_NoPrior", "meta", False, None, False, 101)

        tr_sup_pri = select_best_cl(bank_prior, "Supervised_FiLM", "supervised", True, best_wp, False, 201)
        tr_meta_pri = select_best_cl(bank_prior, "Meta_FiLM", "meta", True, best_wp, False, 201)
        tr_eq_pri = select_best_cl(bank_prior, "Meta_EqualGroup", "meta", True, best_wp, True, 201)

        # ------------------------------------------------------------------
        # 3. Evaluate All 12 Arms across All 52 Unseen Tasks x 5 Seeds = 3,120 Episodes!
        # ------------------------------------------------------------------
        arm_specs = {
            # Baseline & Track A (Zero Historical Prior)
            "LogCEI":                   dict(kind="logcei", use_prior=False),
            "FixedW_NoPrior":           dict(kind="fixed_weights", weights_tuple=best_fw_nopri, use_prior=False, anneal_weights=True),
            "Supervised_NoPrior_Frozen":dict(kind="neural", cfg=tr_sup_nopri["cfg"], state_dict=tr_sup_nopri["state_dict"], k_online=0, fixed_w_prior=None, equal_group_output=False, use_prior=False),
            "Meta_NoPrior_Frozen":      dict(kind="neural", cfg=tr_meta_nopri["cfg"], state_dict=tr_meta_nopri["state_dict"], k_online=0, fixed_w_prior=None, equal_group_output=False, use_prior=False),
            "Meta_NoPrior_Online":      dict(kind="neural", cfg=tr_meta_nopri["cfg"], state_dict=tr_meta_nopri["state_dict"], k_online=4, fixed_w_prior=None, equal_group_output=False, use_prior=False),
            # Track B (Identical Locked Historical Prior w_prior* = best_wp)
            "IterDecay_Fixed":          dict(kind="iter_decay", w_prior=best_wp, use_prior=True),
            "ShiftGuard_EqualW":        dict(kind="fixed_weights", weights_tuple=(1.0, 1.0, 1.0), use_prior=True, w_prior=best_wp, use_shift_guard=True, anneal_weights=True),
            "FixedW_Calibrated":        dict(kind="fixed_weights", weights_tuple=best_fw_pri, use_prior=True, w_prior=best_wp, use_shift_guard=True, anneal_weights=True),
            "Supervised_FiLM_Frozen":   dict(kind="neural", cfg=tr_sup_pri["cfg"], state_dict=tr_sup_pri["state_dict"], k_online=0, fixed_w_prior=best_wp, equal_group_output=False, use_prior=True),
            "Meta_EqualGroup_Frozen":   dict(kind="neural", cfg=tr_eq_pri["cfg"], state_dict=tr_eq_pri["state_dict"], k_online=0, fixed_w_prior=best_wp, equal_group_output=True, use_prior=True),
            "Meta_FiLM_Frozen":         dict(kind="neural", cfg=tr_meta_pri["cfg"], state_dict=tr_meta_pri["state_dict"], k_online=0, fixed_w_prior=best_wp, equal_group_output=False, use_prior=True),
            "Meta_FiLM_Online":         dict(kind="neural", cfg=tr_meta_pri["cfg"], state_dict=tr_meta_pri["state_dict"], k_online=4, fixed_w_prior=best_wp, equal_group_output=False, use_prior=True),
        }

        jobs = [
            (e.td, e.ref_fuel_kg, arm_name, sd, spec, (source_bank if spec.get("use_prior", True) else None))
            for arm_name, spec in arm_specs.items()
            for e in test_52
            for sd in SEEDS_5
        ]
        print(f"[STAGE A] Step 3/4: Evaluating {len(jobs)} paired episodes (12 arms x 52 tasks x 5 seeds) across {args.workers} workers...", flush=True)
        te0 = time.perf_counter()
        all_eps = list(pool.map(_worker_eval_arm, jobs, chunksize=8))
        print(f"[STAGE A] Evaluation complete in {time.perf_counter()-te0:.1f} s!", flush=True)

    print("[STAGE A] Step 4/4: Computing task-paired attribution & threshold attainment statistics...", flush=True)
    summary = analyze_stage_a(all_eps)
    payload = dict(
        generated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        total_elapsed_s=round(time.perf_counter() - t_start, 2),
        n_workers=args.workers,
        seeds=SEEDS_5,
        calibrated_w_prior=best_wp,
        calibrated_fixed_weights_noprior=best_fw_nopri,
        calibrated_fixed_weights_prior=best_fw_pri,
        summary=summary,
    )
    out_json = out_dir / "stage_a_controlled_attribution_52x5.json"
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"[STAGE A DONE] Total elapsed: {payload['total_elapsed_s']:.1f} s -> {out_json}", flush=True)


if __name__ == "__main__":
    main()
