# -*- coding: utf-8 -*-
"""Issue #41 Task 2 Prep: Train 3 Clean Same-Prior 17D Subsonic Ablation Checkpoints (ZERO Test Leakage).

Strictly trains on Train_64 and selects strictly on Val_16 of `WideSpectrumHierGPEnv` (identical to
`stage1_l2_subsonic17d_unified.py`), with LOCKED base prior strength `w_prior* = 1.106456` from
`msca_unified_subsonic17d.pt` (`59250947...`) so there is ZERO prior-strength confounding:

  1. `runs/frozen/msca_unified_subsonic17d_supervised.pt` (`Supervised_FiLM_Frozen`):
     - Exact same FiLM architecture, same Train_64 data + LOO kernel prior + anneal + shift-guard + locked w_prior*;
     - Pooled supervised ListNet ranking loss (`phi == 0`, NO inner loop), deployed frozen (`k_steps = 0`).
  2. `runs/frozen/msca_unified_subsonic17d_nofilm.pt` (`MSCA_Uni_NoFiLM`):
     - Exact same Unified framework with LOO kernel prior + anneal + shift-guard + locked w_prior*;
     - Only `use_film = False` (concatenation MLP instead of FiLM), meta-trained (`k_steps = 4`).
  3. `runs/frozen/msca_unified_subsonic17d_equalgroup.pt` (`MSCA_Uni_EqualGroup`):
     - Exact same Unified framework with full state input `s_glob[4:]` + FiLM + kernel prior + anneal + shift-guard
       + locked w_prior*;
     - Only `constraint_mode = "equal_group"` (ties output gamma_1=...=gamma_4=gamma_bar via geometric mean),
       meta-trained (`k_steps = 4`).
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
import torch
from torch.nn import functional as F

HERE = Path(__file__).resolve().parent
MSCA2_RO = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2")
STAGE1_NPZ_EXACT = MSCA2_RO.parent / "msca_1" / "validation" / "stage1_unified_dataset.npz"
for _p in (str(MSCA2_RO), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from hier_gp_env_v2 import WideSpectrumHierGPEnv
from msca_core import (
    MSCAUnifiedModule,
    gpa,
    listwise_ranking_loss,
    load_unified_checkpoint,
    outer_meta_loss_task,
    save_unified_checkpoint,
)
from stage1_l2_subsonic17d_unified import (
    _attach_loo_prior_hgp,
    _init_hgp_worker,
    _worker_build_hgp_train,
    _worker_run_hgp_ep,
)


def _train_17d_clean_variant(
    bank: list[dict[str, Any]],
    val_ids: list[str],
    source_bank: list[dict[str, Any]],
    pool: ProcessPoolExecutor,
    name: str,
    mode: str,  # "supervised" or "meta"
    w_prior_locked: float,
    use_film: bool = True,
    constraint_mode: str = "four_class",
    cl_weight: float = 0.5,
    sigma_x: float = 0.20,
    k_steps: int = 4,
    epochs: int = 50,
    seed: int = 20261222,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)

    cfg = dict(
        name=name,
        tau_dim=6,
        n_constraints=4,
        phi_dim=8,
        z_dim=16,
        hidden_dim=48,
        max_k=5,
        prox_lambda=0.05,
        use_film=use_film,
        task_mode="normal",
        constraint_mode=constraint_mode,
        use_anneal=True,
        n_sat=4,
        init_p_ann=1.5,
        fixed_p_ann=1.5,
        use_kernel_prior=True,
        init_w_prior=float(w_prior_locked),
        w_prior_max=1.5,
        use_shift_guard=True,
        k_steps=(0 if mode == "supervised" else k_steps),
        cl_weight=cl_weight,
        sigma_x=sigma_x,
        train_mode=mode,
        w_prior_locked=round(float(w_prior_locked), 6),
    )
    model_kwargs = {
        k: v for k, v in cfg.items()
        if k in (
            "tau_dim", "n_constraints", "phi_dim", "z_dim", "hidden_dim", "max_k",
            "prox_lambda", "use_film", "task_mode", "constraint_mode",
            "use_anneal", "n_sat", "init_p_ann", "fixed_p_ann",
            "use_kernel_prior", "init_w_prior", "w_prior_max", "use_shift_guard",
        )
    }
    model = MSCAUnifiedModule(**model_kwargs)
    # Lock raw_w_prior & raw_p_ann identically so prior strength is 100% controlled!
    film_p, bias_p, other_p = [], [], []
    for pname, p in model.named_parameters():
        if pname in ("raw_p_ann", "raw_w_prior"):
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
                if constraint_mode == "equal_group":
                    td[3:] = float(np.mean(td[3:]))

                if mode == "supervised":
                    # Pooled supervised ListNet ranking on exact same query episodes with phi == 0!
                    l_t = listwise_ranking_loss(
                        model, st["query"], tb["tau_feat"], phi=model.zero_phi(),
                        apply_tau_reg=True,
                    )
                    if cl_weight > 0.0:
                        q0 = st["query"][0]
                        t_tau = torch.as_tensor(tb["tau_feat"], dtype=torch.float32)
                        t_sg = torch.as_tensor(q0["atoms"]["s_glob"], dtype=torch.float32)
                        _, _, d_raw, _ = model.compute_weights(t_tau, t_sg, phi=model.zero_phi(), s_tilde=0.0, apply_tau_reg=True)
                        t_td = torch.as_tensor(td, dtype=torch.float32)
                        l_t = l_t + float(cl_weight) * F.smooth_l1_loss(d_raw, t_td)
                else:
                    l_t = outer_meta_loss_task(
                        model, st["support"], st["query"], tb["tau_feat"],
                        k_steps=k_steps, use_msl=True, second_order=True,
                        target_delta=td, cl_weight=cl_weight,
                    )
                losses.append(l_t)
            loss = torch.stack(losses).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
        sched.step()

        if ep in (25, 40, epochs):
            model.eval()
            sd_cpu = {k: v.detach().cpu() for k, v in model.state_dict().items()}
            k_eval = 0 if mode == "supervised" else k_steps
            v_jobs = [(vid, name, seed + 900 + vi, cfg, sd_cpu, source_bank, sigma_x, k_eval) for vi, vid in enumerate(val_ids)]
            v_eps = list(pool.map(_worker_run_hgp_ep, v_jobs))
            v_sc = float(np.mean([0.65 * e["nodes"]["B48"]["pen_gap_pct"] + 0.35 * e["nodes"]["B24"]["pen_gap_pct"] for e in v_eps]))
            if v_sc < best_val:
                best_val = v_sc
                best_sd = copy.deepcopy(sd_cpu)
                best_ep = ep

    model.load_state_dict(best_sd)
    model.eval()
    return dict(
        model=model,
        cfg=cfg,
        best_epoch=best_ep,
        val_score=round(best_val, 4),
        w_prior_actual=round(float(model.get_w_prior().item()), 6),
        p_ann_actual=round(float(model.get_p_ann().item()), 4),
        elapsed_s=round(time.perf_counter() - t0, 2),
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Train 3 clean same-prior 17D ablation checkpoints (Issue #41 Task 2)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=20261222)
    args = ap.parse_args()

    t0 = time.perf_counter()
    frozen_dir = HERE / "runs" / "frozen"
    tmp_dir = HERE / "_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # Read locked w_prior* from frozen 17D full checkpoint (59250947...)
    m_full, cfg_full, sha_full = load_unified_checkpoint(frozen_dir / "msca_unified_subsonic17d.pt")
    w_prior_locked = float(m_full.get_w_prior().item())
    cw_ref = float(cfg_full.get("cl_weight", 0.5))
    print(f"[17D CLEAN TRAIN] Reference full ckpt SHA={sha_full[:12]} | locked w_prior*={w_prior_locked:.6f} | ref cl_weight={cw_ref}", flush=True)

    env = WideSpectrumHierGPEnv(seed=args.seed).build(npz_path=STAGE1_NPZ_EXACT)
    train_ids = [tk.task_id for tk in env.tasks["train"]]
    val_ids = [tk.task_id for tk in env.tasks["val"]]
    probe_u = gpa.make_initial_lhs(256, 17, args.seed + 4242)

    bank_cache = tmp_dir / "hgp_train64_bank.pt"
    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_hgp_worker, initargs=(args.seed,)) as pool:
        if bank_cache.is_file():
            cached = torch.load(bank_cache, map_location="cpu", weights_only=False)
            bank, source_bank = cached["bank"], cached["source_bank"]
            print(f"[17D CLEAN TRAIN] Loaded cached Train_64 bank ({len(bank)} tasks)", flush=True)
        else:
            print(f"[17D CLEAN TRAIN] Building Train_64 replay bank ({args.workers} workers)...", flush=True)
            tb0 = time.perf_counter()
            raw_res = list(pool.map(_worker_build_hgp_train, [(ti, tid, probe_u, args.seed) for ti, tid in enumerate(train_ids)]))
            raw_res.sort(key=lambda z: z[0])
            raw_bank = [r for _, r in raw_res]
            source_bank = [dict(task_id=b["task_id"], tau_feat=b["tau_feat"], best_u=b["hist_best_u"]) for b in raw_bank]
            bank = _attach_loo_prior_hgp(raw_bank, sigma_x=0.20)
            torch.save(dict(bank=bank, source_bank=source_bank), bank_cache)
            print(f"[17D CLEAN TRAIN] Built & cached Train_64 bank in {time.perf_counter()-tb0:.1f}s", flush=True)

        targets = [
            ("Supervised_FiLM_Frozen", "msca_unified_subsonic17d_supervised.pt", "supervised", True,  "four_class",  args.seed + 41),
            ("MSCA_Uni_NoFiLM",        "msca_unified_subsonic17d_nofilm.pt",     "meta",       False, "four_class",  args.seed + 42),
            ("MSCA_Uni_EqualGroup",    "msca_unified_subsonic17d_equalgroup.pt", "meta",       True,  "equal_group", args.seed + 43),
        ]
        summary = {}
        for name, fname, mode, use_film, cmode, sd in targets:
            out_p = frozen_dir / fname
            best_r = None
            val_grid = []
            for cw in (0.0, 0.5):
                r = _train_17d_clean_variant(
                    bank, val_ids, source_bank, pool,
                    name=f"{name}_cw{cw}", mode=mode, w_prior_locked=w_prior_locked,
                    use_film=use_film, constraint_mode=cmode, cl_weight=cw,
                    sigma_x=0.20, k_steps=4, epochs=50, seed=sd,
                )
                val_grid.append(dict(cl_weight=cw, val_score=r["val_score"], best_ep=r["best_epoch"], elapsed_s=r["elapsed_s"]))
                if best_r is None or r["val_score"] < best_r["val_score"]:
                    best_r = r
            sha = save_unified_checkpoint(out_p, best_r["best_epoch"], best_r["model"], best_r["cfg"], extra=dict(val_grid=val_grid))
            summary[name] = dict(
                path=str(out_p.relative_to(HERE)),
                sha256=sha,
                val_score=best_r["val_score"],
                cl_weight=best_r["cfg"]["cl_weight"],
                w_prior=best_r["w_prior_actual"],
                p_ann=best_r["p_ann_actual"],
                val_grid=val_grid,
            )
            print(
                f"  [SAVED] {name:24s} -> {fname} | SHA={sha[:12]} | val={best_r['val_score']} | "
                f"cw={best_r['cfg']['cl_weight']} | w_prior={best_r['w_prior_actual']}",
                flush=True,
            )

    out_meta = HERE / "validation" / "train_17d_clean_ablations_meta.json"
    out_meta.write_text(json.dumps(dict(
        generated_at=gpa.now_iso(),
        ref_full_sha256=sha_full,
        w_prior_locked=round(w_prior_locked, 6),
        wall_s=round(time.perf_counter() - t0, 1),
        checkpoints=summary,
    ), indent=2), encoding="utf-8")
    print(f"[17D CLEAN TRAIN DONE] All 3 checkpoints saved in {time.perf_counter()-t0:.1f}s -> {out_meta}", flush=True)


if __name__ == "__main__":
    main()
