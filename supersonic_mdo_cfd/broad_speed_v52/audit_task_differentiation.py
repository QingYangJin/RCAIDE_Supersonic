"""Task 1.3 Step 3: Broad-speed cross-task differentiation, active constraint distribution,
and 18D optimal airframe physical drift audit (Issue #32 Task 1.3).

Reads source_160_broad_speed.parquet (or per-design JSONs) and evaluates the 12-task 4D TLAR matrix:
  1. Cross-task Top-1 / Top-3 transfer degradation matrix (infeasible transfer rate + MTOW % degradation).
  2. Per-task feasibility rate & dominant active constraint (g1..g4) breakdown.
  3. 18D design variable physical sensitivity & optimal-airframe drift across Ma 1.25 -> 4.00.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

PKG_PARENT = Path(__file__).resolve().parent.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52.evaluator.mission_tlar import (
    CONSTRAINT_NAMES,
    TLARTask,
    default_tlar_benchmark_matrix,
    evaluate_mission_tlar,
)
from broad_speed_v52.evaluator.su2_broad_speed import now_iso


def run_differentiation_audit(
    eval_records: list[dict[str, Any]],
    tasks: list[TLARTask] | None = None,
) -> dict[str, Any]:
    """Run complete cross-task transfer, constraint activation, and 18D sensitivity audit."""
    task_list = tasks if tasks is not None else default_tlar_benchmark_matrix()
    var_names = [s[0] for s in af.VAR_SPECS]

    # Evaluate every design on every TLAR task
    results_by_task: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    per_task_summary: dict[str, dict[str, Any]] = {}
    top_designs: dict[str, list[dict[str, Any]]] = {}

    for task in task_list:
        pairs = []
        dom_counts = {c: 0 for c in CONSTRAINT_NAMES}
        dom_counts["UPSTREAM_NUM_FAIL"] = 0
        feas_mtows = []
        all_mtows = []
        for ev in eval_records:
            res = evaluate_mission_tlar(ev, task).to_dict()
            pairs.append((ev, res))
            if res["status"] != "OK":
                dom_counts["UPSTREAM_NUM_FAIL"] += 1
            elif res["is_feasible"]:
                feas_mtows.append(res["MTOW_kg"])
                all_mtows.append(res["MTOW_kg"])
            else:
                if res["MTOW_kg"] is not None:
                    all_mtows.append(res["MTOW_kg"])
                dc = res["dominant_constraint"]
                if dc in dom_counts:
                    dom_counts[dc] += 1
        results_by_task[task.task_id] = pairs

        feas_pairs = sorted([p for p in pairs if p[1]["is_feasible"]], key=lambda p: p[1]["MTOW_kg"])
        top_designs[task.task_id] = [
            dict(
                design_id=ev["design_id"],
                MTOW_kg=res["MTOW_kg"],
                LD_cr=res["LD_cr"],
                SM=res["SM"],
                TOFL_m=res["TOFL_m"],
                design_18d=ev["l0"]["design_18d"],
            )
            for ev, res in feas_pairs[:3]
        ]

        n_ok = sum(1 for _, r in pairs if r["status"] == "OK")
        per_task_summary[task.task_id] = dict(
            task=task.to_dict(),
            n_total=len(pairs),
            n_status_ok=n_ok,
            n_feasible=len(feas_pairs),
            feasible_rate=round(len(feas_pairs) / max(n_ok, 1), 4),
            best_mtow_kg=round(float(feas_pairs[0][1]["MTOW_kg"]), 1) if feas_pairs else None,
            median_feas_mtow_kg=round(float(np.median(feas_mtows)), 1) if feas_mtows else None,
            best_design_id=feas_pairs[0][0]["design_id"] if feas_pairs else None,
            dominant_infeasible_counts=dom_counts,
        )

    # 1. Cross-task Top-1 and Top-3 transfer degradation matrices
    tids = [t.task_id for t in task_list]
    idx_lookup = {tid: {ev["design_id"]: res for ev, res in results_by_task[tid]} for tid in tids}

    top1_infeas_mat = np.full((len(tids), len(tids)), np.nan)
    top1_deg_mat = np.full((len(tids), len(tids)), np.nan)
    top3_infeas_mat = np.full((len(tids), len(tids)), np.nan)
    top3_deg_mat = np.full((len(tids), len(tids)), np.nan)

    off_diag_top1_infeas = 0
    off_diag_top1_pairs = 0
    off_diag_top1_degs = []

    for i, src_id in enumerate(tids):
        src_top = top_designs[src_id]
        if not src_top:
            continue
        for j, dst_id in enumerate(tids):
            dst_best = per_task_summary[dst_id]["best_mtow_kg"]
            if dst_best is None:
                continue
            # Top-1 transfer
            d1_id = src_top[0]["design_id"]
            r1 = idx_lookup[dst_id][d1_id]
            infeas1 = 0.0 if r1["is_feasible"] else 1.0
            top1_infeas_mat[i, j] = infeas1
            if r1["is_feasible"]:
                deg1 = (r1["MTOW_kg"] - dst_best) / dst_best * 100.0
                top1_deg_mat[i, j] = deg1
            if i != j:
                off_diag_top1_pairs += 1
                if infeas1 > 0.5:
                    off_diag_top1_infeas += 1
                elif r1["is_feasible"]:
                    off_diag_top1_degs.append((r1["MTOW_kg"] - dst_best) / dst_best * 100.0)

            # Top-3 transfer
            inf_cnt = 0
            degs3 = []
            for item in src_top:
                rk = idx_lookup[dst_id][item["design_id"]]
                if not rk["is_feasible"]:
                    inf_cnt += 1
                else:
                    degs3.append((rk["MTOW_kg"] - dst_best) / dst_best * 100.0)
            top3_infeas_mat[i, j] = inf_cnt / len(src_top)
            if degs3:
                top3_deg_mat[i, j] = float(np.mean(degs3))

    # 2. Optimal airframe 18D physical drift vs cruise Mach
    drift_rows = []
    for task in task_list:
        td = top_designs[task.task_id]
        if not td:
            continue
        top3_mean = {vn: float(np.mean([x["design_18d"][vn] for x in td])) for vn in var_names}
        drift_rows.append(dict(
            task_id=task.task_id,
            M_cr=task.M_cr,
            best_design_id=td[0]["design_id"],
            best_mtow_kg=td[0]["MTOW_kg"],
            top1_18d=td[0]["design_18d"],
            top3_mean_18d=top3_mean,
        ))

    drift_corr_vs_mach = {}
    if len(drift_rows) >= 4:
        m_arr = np.array([r["M_cr"] for r in drift_rows], dtype=float)
        for vn in var_names:
            v_arr = np.array([r["top3_mean_18d"][vn] for r in drift_rows], dtype=float)
            rho, pval = spearmanr(m_arr, v_arr)
            drift_corr_vs_mach[vn] = dict(
                spearman_r=round(float(rho), 4) if np.isfinite(rho) else 0.0,
                p_value=round(float(pval), 5) if np.isfinite(pval) else 1.0,
            )

    # 3. 18D variable Spearman sensitivity against aero & mission metrics across 3 speed regimes
    regime_sensitivity: dict[str, dict[str, dict[str, float]]] = {}
    ok_evals = [ev for ev in eval_records if ev.get("status") == "OK"]
    if len(ok_evals) >= 10:
        X = np.array([[ev["l0"]["design_18d"][vn] for vn in var_names] for ev in ok_evals], dtype=float)
        regime_defs = [
            ("low_sup_M125", "BS_M125_ShortField", "1.25"),
            ("mid_sup_M220", "BS_M220_HeavyLong",  "2.20"),
            ("hyp_sup_M380", "BS_M380_Waverider",  "3.80"),
        ]
        for rlabel, tid, m_key in regime_defs:
            if tid not in idx_lookup:
                continue
            ld_vec, mtow_vec, sm_vec, cl_ls_vec = [], [], [], []
            for ev in ok_evals:
                res = idx_lookup[tid][ev["design_id"]]
                ld_vec.append(res["LD_cr"] if res["LD_cr"] is not None else np.nan)
                mtow_vec.append(res["MTOW_kg"] if res["MTOW_kg"] is not None else np.nan)
                sm_vec.append(res["SM"] if res["SM"] is not None else np.nan)
                ls_d = ev.get("mach_derivatives", {}).get("0.25", {})
                cl_ls_vec.append(ls_d.get("CL0", np.nan) + 10.0 * ls_d.get("CL_alpha_per_deg", np.nan) if ls_d.get("valid") else np.nan)

            regime_sensitivity[rlabel] = {}
            for mname, yv in (("LD_cr", ld_vec), ("MTOW_kg", mtow_vec), ("SM", sm_vec), ("CL_lowspeed_a10", cl_ls_vec)):
                y = np.asarray(yv, dtype=float)
                mask = np.isfinite(y)
                corr_map = {}
                if np.sum(mask) >= 8:
                    for vi, vn in enumerate(var_names):
                        rho, _ = spearmanr(X[mask, vi], y[mask])
                        corr_map[vn] = round(float(rho), 4) if np.isfinite(rho) else 0.0
                regime_sensitivity[rlabel][mname] = corr_map

    return dict(
        schema="broad_speed_v52_task_diff_audit_v1",
        generated_at=now_iso(),
        n_designs_evaluated=len(eval_records),
        n_designs_cfd_ok=len(ok_evals),
        task_ids=tids,
        per_task_summary=per_task_summary,
        cross_task_transfer=dict(
            off_diag_pairs=off_diag_top1_pairs,
            top1_infeasible_count=off_diag_top1_infeas,
            top1_infeasible_rate=round(off_diag_top1_infeas / max(off_diag_top1_pairs, 1), 4),
            top1_mean_mtow_deg_pct_if_feas=round(float(np.mean(off_diag_top1_degs)), 3) if off_diag_top1_degs else None,
            top1_max_mtow_deg_pct_if_feas=round(float(np.max(off_diag_top1_degs)), 3) if off_diag_top1_degs else None,
            top1_infeas_matrix=[[None if np.isnan(v) else float(v) for v in row] for row in top1_infeas_mat],
            top1_deg_pct_matrix=[[None if np.isnan(v) else round(float(v), 3) for v in row] for row in top1_deg_mat],
            top3_infeas_matrix=[[None if np.isnan(v) else round(float(v), 4) for v in row] for row in top3_infeas_mat],
            top3_deg_pct_matrix=[[None if np.isnan(v) else round(float(v), 3) for v in row] for row in top3_deg_mat],
        ),
        optimal_airframe_drift=dict(
            by_task=drift_rows,
            spearman_vs_mach=drift_corr_vs_mach,
        ),
        regime_18d_sensitivity=regime_sensitivity,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Run Task 1.3 broad-speed task differentiation audit")
    ap.add_argument(
        "--eval-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "datasets" / "source_160_evals",
        help="Directory containing per-design evaluation JSONs (BS160_*.json)",
    )
    ap.add_argument(
        "--out-json",
        type=Path,
        default=Path(__file__).resolve().parent / "datasets" / "task_differentiation_audit.json",
    )
    args = ap.parse_args()

    eval_files = sorted(args.eval_dir.glob("BS160_*.json"))
    if not eval_files:
        raise FileNotFoundError(f"No BS160_*.json evaluation files found in {args.eval_dir}")
    eval_records = [json.loads(p.read_text(encoding="utf-8")) for p in eval_files]
    audit = run_differentiation_audit(eval_records)
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(audit, indent=2), encoding="utf-8")
    ct = audit["cross_task_transfer"]
    print(
        f"[AUDIT DONE] designs={audit['n_designs_evaluated']} (OK={audit['n_designs_cfd_ok']}) | "
        f"top1_infeas={ct['top1_infeasible_count']}/{ct['off_diag_pairs']} ({ct['top1_infeasible_rate']*100:.1f}%) | "
        f"mean_deg={ct['top1_mean_mtow_deg_pct_if_feas']}% -> {args.out_json}"
    )


if __name__ == "__main__":
    main()
