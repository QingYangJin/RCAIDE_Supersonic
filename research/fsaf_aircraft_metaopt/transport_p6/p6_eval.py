"""P6 v0.3 paired evaluation: 8 tasks x 3 fixed replay seeds (113-115).

Frozen / Adapted share candidate order and first 48 picks. Metrics: hit rate,
first feasible, min violation, sampled feasible rate, best feasible fuel,
paired diffs, 48->64 gain, last-16 action differences, task-condition swaps.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[_k] = "1"
import argparse, copy, hashlib, json, statistics
from pathlib import Path
import numpy as np
import torch
from policy import Ensemble
from p6_data import load_pool, TASKS, DESIGN_IDS, EXPECTED_INDEX_SHA
from p6_train import rollout80, VARIANTS, pool_audit, sha_file, HERE

EVAL_SEEDS = [113, 114, 115]


def load_model(variant, ckpt_path):
    ck = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    v = VARIANTS[variant]
    model = Ensemble(v["latent"], features=v["features"])
    target = copy.deepcopy(model).requires_grad_(False)
    model.load_state_dict(ck["model"])
    target.load_state_dict(ck["target"])
    model.eval()
    return model, target, ck


def spearman(a, b):
    ra = np.argsort(np.argsort(a)).astype(float)
    rb = np.argsort(np.argsort(b)).astype(float)
    ra -= ra.mean(); rb -= rb.mean()
    den = np.sqrt((ra * ra).sum() * (rb * rb).sum())
    return float((ra * rb).sum() / den) if den > 0 else 0.0


def evaluate_policy(variant, ckpt_path, verbose=False):
    """Run 24 Frozen + 24 Adapted rollouts; return a full report dict."""
    torch.set_num_threads(1)
    model, target, ck = load_model(variant, ckpt_path)
    data = load_pool()
    step = int(ck.get("step", 0))
    reports = {}
    for adapted in (False, True):
        mode = "adapted" if adapted else "frozen"
        details = []
        for task in TASKS:
            item = data[task]
            t, raw, y, v = item
            for seed in EVAL_SEEDS:
                support, query, fast, seq = rollout80(model, target, item, seed, 5, adapted=adapted)
                good_idx = [i for i, j in enumerate(seq) if np.isfinite(y[j])]
                # first 48 vs 64
                feas48 = [i for i, j in enumerate(seq[:48]) if np.isfinite(y[j])]
                feas64 = good_idx
                best48 = float(np.nanmin(y[seq[:48]])) if np.isfinite(y[seq[:48]]).any() else None
                best64 = float(np.nanmin(y[seq])) if np.isfinite(y[seq]).any() else None
                last16 = seq[48:64]
                # task-swap check at state after 48 picks: rebuild state there
                x = (raw - __import__("design").XB[:,0]) / np.ptp(__import__("design").XB, axis=1)
                order = np.random.default_rng(seed).permutation(80).tolist()
                seen = order[:48]; pool = order[48:]
                st48 = __import__("p5_train").state(x, y, v, seen, pool, 64)
                if model.features == 4:
                    st48 = st48[:, :4].copy()
                theta_fast = fast if adapted else model.theta.detach()
                base_scores = model.scores(st48, t, theta_fast)
                base_arg = int(base_scores.argmax())
                swapped = []
                for other in TASKS:
                    if other == task:
                        continue
                    sc = model.scores(st48, data[other][0], theta_fast)
                    swapped.append(dict(task=other, argmax=int(sc.argmax()),
                                        argmax_changed=bool(int(sc.argmax()) != base_arg),
                                        top5_changed=bool(set(np.argsort(-sc)[:5].tolist()) != set(np.argsort(-base_scores)[:5].tolist())),
                                        spearman=spearman(sc, base_scores)))
                details.append(dict(task=task, seed=seed, order=seq,
                                    first_feasible=(feas64[0] + 1) if feas64 else None,
                                    feasible=len(feas64), feasible_rate=len(feas64) / 64.0,
                                    min_violation=float(v[seq].min()),
                                    best_kg=best64, best_kg_at_48=best48,
                                    feasible_at_48=len(feas48), feasible_gain_49_64=len(feas64) - len(feas48),
                                    first_feasible_after_48=(feas64[0] + 1) if feas64 and feas64[0] >= 48 else None,
                                    last16_actions=list(seq[48:64]),
                                    base_first_action=base_arg, task_swaps=swapped,
                                    last16_rewards=[float(r[2]) for r in query]))
        # aggregate
        found = [d for d in details if d["first_feasible"] is not None]
        firsts = [d["first_feasible"] for d in found]
        bests = [d["best_kg"] for d in details if d["best_kg"] is not None]
        per_task = {}
        for task in TASKS:
            tt = [d for d in details if d["task"] == task]
            f_t = [d["first_feasible"] for d in tt if d["first_feasible"] is not None]
            b_t = [d["best_kg"] for d in tt if d["best_kg"] is not None]
            per_task[task] = dict(
                episodes=len(tt), hit_rate=len(f_t) / len(tt),
                first_feasible_mean=(float(np.mean(f_t)) if f_t else None),
                first_feasible_median=(float(np.median(f_t)) if f_t else None),
                feasible_rate=float(np.mean([d["feasible_rate"] for d in tt])),
                min_violation_mean=float(np.mean([d["min_violation"] for d in tt])),
                best_kg_mean=(float(np.mean(b_t)) if b_t else None),
                feasible_gain_49_64_mean=float(np.mean([d["feasible_gain_49_64"] for d in tt])),
                feasible_at_48_mean=float(np.mean([d["feasible_at_48"] for d in tt])),
                last16_action_changed_vs_other_mode=None)
        swaps = [s for d in details for s in d["task_swaps"]]
        rep = dict(variant=variant, step=step, mode=mode,
                   episodes=len(details), found_feasible=len(found),
                   feasible_rate=float(np.mean([d["feasible_rate"] for d in details])),
                   mean_first_feasible_if_found=float(np.mean(firsts)) if firsts else None,
                   median_first_feasible_if_found=float(np.median(firsts)) if firsts else None,
                   mean_min_violation=float(np.mean([d["min_violation"] for d in details])),
                   mean_best_kg_if_found=float(np.mean(bests)) if bests else None,
                   feasible_at_48_mean=float(np.mean([d["feasible_at_48"] for d in details])),
                   feasible_at_64_mean=float(np.mean([d["feasible"] for d in details])),
                   feasible_gain_49_64_mean=float(np.mean([d["feasible_gain_49_64"] for d in details])),
                   first_feasible_after_48_count=sum(1 for d in details if d["first_feasible_after_48"] is not None),
                   task_swap_argmax_changed=int(sum(s["argmax_changed"] for s in swaps)),
                   task_swap_total=len(swaps),
                   task_swap_top5_changed=int(sum(s["top5_changed"] for s in swaps)),
                   task_swap_spearman_mean=float(np.mean([s["spearman"] for s in swaps])),
                   per_task=per_task, details=details)
        reports[mode] = rep
        if verbose:
            print(variant, step, mode, "found", rep["found_feasible"], "rate", round(rep["feasible_rate"],4),
                  "minviol", round(rep["mean_min_violation"],6),
                  "gain49-64", round(rep["feasible_gain_49_64_mean"],3),
                  "swap_changed", rep["task_swap_argmax_changed"], "/", rep["task_swap_total"], flush=True)
    return dict(variant=variant, checkpoint=str(ckpt_path), checkpoint_sha256=sha_file(ckpt_path),
                step=step, features=VARIANTS[variant]["features"], latent=VARIANTS[variant]["latent"],
                frozen=reports["frozen"], adapted=reports["adapted"])


def action_diff(report_a, report_b):
    """Compare last-16 actions and found-feasible outcomes between two policy reports."""
    da = {(d["task"], d["seed"]): d for d in report_a["details"]}
    db = {(d["task"], d["seed"]): d for d in report_b["details"]}
    same_last16 = 0; diff_total = 0; fuel_diff = []; win = tie = loss = 0
    for k in da:
        a, b = da[k], db[k]
        same = sum(1 for x, y in zip(a["last16_actions"], b["last16_actions"]) if x == y)
        same_last16 += same; diff_total += 16 - same
        if a["best_kg"] is not None and b["best_kg"] is not None:
            dd = a["best_kg"] - b["best_kg"]; fuel_diff.append(dd)
            if dd < 0: win += 1
            elif dd > 0: loss += 1
            else: tie += 1
        elif a["best_kg"] is not None and b["best_kg"] is None: win += 1
        elif a["best_kg"] is None and b["best_kg"] is not None: loss += 1
    return dict(same_last16_actions=same_last16, changed_last16_actions=diff_total,
                fuel_diff_mean=float(np.mean(fuel_diff)) if fuel_diff else None,
                win=win, tie=tie, loss=loss)


def paired_report(reps):
    """Input: {(variant, mode): report}; return pairwise comparisons."""
    out = {}
    for mode in ("frozen", "adapted"):
        for va, vb in (("tc", "fsaf4"), ("tc", "fsaf5"), ("fsaf5", "fsaf4")):
            if (va, mode) in reps and (vb, mode) in reps:
                out[f"{va}_vs_{vb}_{mode}"] = action_diff(reps[(va, mode)], reps[(vb, mode)])
        if ("tc", "frozen") in reps and ("tc", "adapted") in reps:
            out[f"tc_frozen_vs_adapted_{mode}"] = None
    for v in ("tc", "fsaf4", "fsaf5"):
        if (v, "frozen") in reps and (v, "adapted") in reps:
            out[f"{v}_frozen_vs_adapted"] = action_diff(reps[(v, "frozen")], reps[(v, "adapted")])
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tc-ckpt", type=Path)
    p.add_argument("--fsaf4-ckpt", type=Path)
    p.add_argument("--fsaf5-ckpt", type=Path)
    p.add_argument("--step", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    pool_audit()
    reps = {}
    for name, path in (("tc", a.tc_ckpt), ("fsaf4", a.fsaf4_ckpt), ("fsaf5", a.fsaf5_ckpt)):
        if path is None:
            continue
        r = evaluate_policy(name, path, verbose=True)
        reps[(name, "frozen")] = r["frozen"]
        reps[(name, "adapted")] = r["adapted"]
        r["paired"] = paired_report(reps)
        # keep reports compact: drop giant nested swap lists in the saved copy? keep details
        outname = a.out.parent / (a.out.stem + "_" + name + ".json")
        outname.write_text(json.dumps(r, ensure_ascii=False, allow_nan=False, indent=1) + "\n", encoding="utf-8")
        # also accumulate summary
    print("written")
