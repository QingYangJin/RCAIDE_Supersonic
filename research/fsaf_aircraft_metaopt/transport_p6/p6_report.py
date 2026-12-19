"""P6 report: run evaluation for one step and produce JSON + Markdown receipt."""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[_k] = "1"
import argparse, json, copy, hashlib
from pathlib import Path
import numpy as np
import torch
from p6_data import load_pool, TASKS, DESIGN_IDS, EXPECTED_INDEX_SHA, HERE
from p6_train import VARIANTS, pool_audit, sha_file
from p6_eval import evaluate_policy, action_diff, paired_report, EVAL_SEEDS


def paired_by_task(ra, rb, names=("A", "B")):
    """Same task/seed pairing between two report modes/variants."""
    da = {(d["task"], d["seed"]): d for d in ra["details"]}
    db = {(d["task"], d["seed"]): d for d in rb["details"]}
    out = {}
    for task in TASKS:
        keys = [(task, s) for s in EVAL_SEEDS]
        fa = sum(1 for k in keys if da[k]["first_feasible"] is not None)
        fb = sum(1 for k in keys if db[k]["first_feasible"] is not None)
        bfa = [da[k]["best_kg"] for k in keys if da[k]["best_kg"] is not None]
        bfb = [db[k]["best_kg"] for k in keys if db[k]["best_kg"] is not None]
        both = [(da[k]["best_kg"], db[k]["best_kg"]) for k in keys
                if da[k]["best_kg"] is not None and db[k]["best_kg"] is not None]
        win = tie = loss = 0
        for k in keys:
            a, b = da[k]["best_kg"], db[k]["best_kg"]
            if a is not None and b is not None:
                if a < b - 1e-9: win += 1
                elif a > b + 1e-9: loss += 1
                else: tie += 1
            elif a is not None: win += 1
            elif b is not None: loss += 1
        out[task] = dict(hit_a=fa, hit_b=fb, hit_rate_a=fa / 3, hit_rate_b=fb / 3,
                         feasible_rate_a=ra["per_task"][task]["feasible_rate"],
                         feasible_rate_b=rb["per_task"][task]["feasible_rate"],
                         first_feasible_a_mean=ra["per_task"][task]["first_feasible_mean"],
                         first_feasible_b_mean=rb["per_task"][task]["first_feasible_mean"],
                         min_violation_a=ra["per_task"][task]["min_violation_mean"],
                         min_violation_b=rb["per_task"][task]["min_violation_mean"],
                         best_kg_a_mean=(float(np.mean(bfa)) if bfa else None),
                         best_kg_b_mean=(float(np.mean(bfb)) if bfb else None),
                         best_kg_pairs_mean_diff=(float(np.mean([a - b for a, b in both])) if both else None),
                         win_a=win, tie=tie, loss_a=loss,
                         feasible_gain_49_64_a=ra["per_task"][task]["feasible_gain_49_64_mean"],
                         feasible_gain_49_64_b=rb["per_task"][task]["feasible_gain_49_64_mean"],
                         last16_same=sum(1 for k in keys if da[k]["last16_actions"] == db[k]["last16_actions"]),
                         last16_changed_actions=sum(sum(x != y for x, y in zip(da[k]["last16_actions"], db[k]["last16_actions"])) for k in keys))
    return out


def make_report(step):
    pool_audit()
    evaldir = HERE / "validation" / f"p6_eval_step{step}"
    evaldir.mkdir(parents=True, exist_ok=True)
    reports = {}
    for v in ("tc", "fsaf4", "fsaf5"):
        ck = HERE / "runs" / ("p6_" + v) / (f"snapshot_{step:04d}.pt")
        if not ck.exists():
            ck = HERE / "runs" / ("p6_" + v) / "latest.pt"
        r = evaluate_policy(v, ck, verbose=True)
        reports[v] = r
        (evaldir / f"{v}.json").write_text(json.dumps(r, ensure_ascii=False, allow_nan=False, indent=1) + "\n", encoding="utf-8")
    summary = dict(step=step, scope="v0.3 8-task x 80-design source-task replay (development, not held-out or unseen-task transfer claim)",
                   index_sha=EXPECTED_INDEX_SHA, eval_seeds=EVAL_SEEDS,
                   variants={},)
    for v in ("tc", "fsaf4", "fsaf5"):
        r = reports[v]
        summary["variants"][v] = dict(
            checkpoint_sha256=r["checkpoint_sha256"],
            frozen={k: r["frozen"][k] for k in ("episodes", "found_feasible", "feasible_rate",
                "mean_first_feasible_if_found", "median_first_feasible_if_found",
                "mean_min_violation", "mean_best_kg_if_found", "feasible_at_48_mean",
                "feasible_at_64_mean", "feasible_gain_49_64_mean",
                "first_feasible_after_48_count", "task_swap_argmax_changed", "task_swap_total",
                "task_swap_top5_changed", "task_swap_spearman_mean", "per_task")},
            adapted={k: r["adapted"][k] for k in ("episodes", "found_feasible", "feasible_rate",
                "mean_first_feasible_if_found", "median_first_feasible_if_found",
                "mean_min_violation", "mean_best_kg_if_found", "feasible_at_48_mean",
                "feasible_at_64_mean", "feasible_gain_49_64_mean",
                "first_feasible_after_48_count", "task_swap_argmax_changed", "task_swap_total",
                "task_swap_top5_changed", "task_swap_spearman_mean", "per_task")})
    # pairwise comparisons
    summary["paired"] = {}
    for a, b in (("tc", "fsaf4"), ("tc", "fsaf5"), ("fsaf5", "fsaf4")):
        for mode in ("frozen", "adapted"):
            summary["paired"][f"{a}_vs_{b}_{mode}"] = paired_by_task(reports[a][mode], reports[b][mode])
    for v in ("tc", "fsaf4", "fsaf5"):
        summary["paired"][f"{v}_frozen_vs_adapted"] = paired_by_task(reports[v]["frozen"], reports[v]["adapted"])
    # training stats from receipts
    for v in ("tc", "fsaf4", "fsaf5"):
        rc = json.loads((HERE / "runs" / ("p6_" + v) / "receipt.json").read_text(encoding="utf-8"))
        h = rc["history"]
        summary["variants"][v]["train"] = dict(
            steps=len(h), seconds=float(sum(x["step_seconds"] for x in h)),
            max_grad=float(max(x["grad"] for x in h)), last_grad=float(h[-1]["grad"]),
            encoder_delta=float(h[-1]["encoder_delta"]),
            train_feasible=int(sum(t["feasible"] for x in h for t in x["tasks"].values())),
            train_episodes=int(sum(len(x["tasks"]) for x in h)))
    out = HERE / "validation" / f"p6_eval_step{step}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=1) + "\n", encoding="utf-8")
    return summary, reports


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--step", type=int, required=True)
    a = p.parse_args()
    s, reports = make_report(a.step)
    print("wrote", HERE / "validation" / f"p6_eval_step{a.step}.json")
    for v in ("tc", "fsaf4", "fsaf5"):
        for mode in ("frozen", "adapted"):
            x = s["variants"][v][mode]
            print(v, mode, "hit", x["found_feasible"], "/", x["episodes"],
                  "feasrate", round(x["feasible_rate"], 4), "firstmean", x["mean_first_feasible_if_found"],
                  "minviol", round(x["mean_min_violation"], 5), "bestkg", round(x["mean_best_kg_if_found"], 1) if x["mean_best_kg_if_found"] else None,
                  "gain49_64", round(x["feasible_gain_49_64_mean"], 2),
                  "swap_argmax", x["task_swap_argmax_changed"], "/", x["task_swap_total"],
                  "swap_rho", round(x["task_swap_spearman_mean"], 3))
