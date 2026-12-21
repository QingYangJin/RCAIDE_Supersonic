"""Task 1.3 Step 2 Orchestrator: Run 160-Config x 12-Case (= 1,920 steady half-model SU2 runs)
Shared Broad-Speed Aerodynamic Dataset Generation with Concurrent Multi-Design Scheduling,
Full Crash-Resume, Parquet + CSV Export, and Dataset Convergence/Compute Audit.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import pandas as pd

PKG_PARENT = Path(__file__).resolve().parent.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52.evaluator.su2_broad_speed import (
    BROAD_SPEED_MACH_GRID,
    SU2BroadSpeedRunner,
    now_iso,
)
from broad_speed_v52.audit_task_differentiation import run_differentiation_audit


def export_source160_tables(eval_records: list[dict[str, Any]], out_dir: Path) -> dict[str, Any]:
    """Flatten 160-design x 12-case CFD results into Parquet + CSV + dataset_audit.json."""
    rows = []
    status_counts: dict[str, int] = {}
    by_mach_stats: dict[str, dict[str, Any]] = {}
    total_l0_s = total_bool_s = total_gmsh_s = total_gmsh_core_s = 0.0
    total_su2_wall_s = total_su2_core_s = 0.0
    total_cache_hits = total_new_runs = 0
    fallbacks = 0

    for ev in eval_records:
        st_d = ev["status"]
        tinfo = ev.get("timing", {})
        total_l0_s += float(tinfo.get("l0_s", 0.0))
        total_bool_s += float(tinfo.get("boolean_s", 0.0))
        total_gmsh_s += float(tinfo.get("gmsh_s", 0.0))
        total_gmsh_core_s += float(tinfo.get("gmsh_core_s", 0.0))
        total_su2_wall_s += float(tinfo.get("su2_wall_s", 0.0))
        total_su2_core_s += float(tinfo.get("su2_core_s", 0.0))
        total_cache_hits += int(tinfo.get("cache_hits", 0))
        total_new_runs += int(tinfo.get("new_su2_runs", 0))

        d18 = ev["l0"]["design_18d"]
        gm = ev["l0"].get("geometry_metrics") or {}
        m_tets = ev["mesh"]["mesh"]["volume_tets"] if (ev.get("mesh") and ev["mesh"].get("mesh")) else None

        for c in ev.get("cases", []):
            cs = c["status"]
            status_counts[cs] = status_counts.get(cs, 0) + 1
            if c.get("fallback_triggered"):
                fallbacks += 1
            mk = f"{c['mach']:.2f}"
            bm = by_mach_stats.setdefault(mk, dict(total=0, ok=0, diverged=0, unconverged=0, fallbacks=0, elapsed_s=[]))
            bm["total"] += 1
            if cs == "OK":
                bm["ok"] += 1
            elif cs == "CFD_DIVERGED":
                bm["diverged"] += 1
            else:
                bm["unconverged"] += 1
            if c.get("fallback_triggered"):
                bm["fallbacks"] += 1
            bm["elapsed_s"].append(float(c.get("elapsed_s", 0.0)))

            row = {
                "design_id": ev["design_id"],
                "design_key": ev["design_key"],
                "design_status": st_d,
                "lc_airframe": ev["lc_airframe"],
                "volume_tets": m_tets,
                "mach": c["mach"],
                "altitude_m": c["altitude_m"],
                "aoa_deg": c["aoa_deg"],
                "regime": c["regime"],
                "recipe": c["recipe"],
                "warm_started": c["warm_started"],
                "fallback_triggered": c["fallback_triggered"],
                "case_status": cs,
                "iterations": c["iterations"],
                "elapsed_s": c["elapsed_s"],
                "core_s": c["core_s"],
                "cache_hit": c["cache_hit"],
                "CL": c["CL"],
                "CD_pressure": c["CD_pressure"],
                "CD_friction": c["CD_friction"],
                "CD_total": c["CD_total"],
                "LD_pressure": c["LD_pressure"],
                "LD_total": c["LD_total"],
                "CMy": c["CMy"],
                "rms_last": c["rms_last"],
                "CL_span_30": c["CL_span_30"],
                "CD_span_30": c["CD_span_30"],
                "CMy_span_30": c["CMy_span_30"],
                "g4_violation": ev["l0"]["g4_violation"],
                "usable_fuel_mass_kg": gm.get("usable_fuel_mass_kg"),
                "x_cg_m": gm.get("x_cg_m"),
                "mac_m": gm.get("mac_m"),
                "est_full_wetted_area_m2": gm.get("est_full_wetted_area_m2"),
            }
            row.update(d18)
            rows.append(row)

    df = pd.DataFrame(rows)
    out_dir.mkdir(parents=True, exist_ok=True)
    pq_path = out_dir / "source_160_broad_speed.parquet"
    csv_path = out_dir / "source_160_broad_speed.csv"
    df.to_parquet(pq_path, index=False)
    df.to_csv(csv_path, index=False)

    n_cases = len(rows)
    n_ok = status_counts.get("OK", 0)
    for mk, bm in by_mach_stats.items():
        es = bm.pop("elapsed_s")
        bm["pass_rate"] = round(bm["ok"] / max(bm["total"], 1), 4)
        bm["mean_elapsed_s"] = round(float(np.mean(es)), 2) if es else 0.0

    audit = dict(
        schema="broad_speed_v52_dataset_audit_v1",
        generated_at=now_iso(),
        n_designs=len(eval_records),
        n_designs_all_ok=sum(1 for e in eval_records if e["status"] == "OK"),
        n_designs_mesh_fail=sum(1 for e in eval_records if e["status"] == "MESH_FAIL"),
        n_cases_total=n_cases,
        n_cases_ok=n_ok,
        strict_convergence_rate=round(n_ok / max(n_cases, 1), 4),
        fallback_count=fallbacks,
        case_status_counts=status_counts,
        by_mach=by_mach_stats,
        compute_cost=dict(
            l0_s=round(total_l0_s, 2),
            boolean_s=round(total_bool_s, 2),
            gmsh_s=round(total_gmsh_s, 2),
            gmsh_core_s=round(total_gmsh_core_s, 2),
            su2_wall_s=round(total_su2_wall_s, 2),
            su2_core_s=round(total_su2_core_s, 2),
            total_core_hours=round((total_l0_s + total_bool_s + total_gmsh_core_s + total_su2_core_s) / 3600.0, 3),
            cache_hits=total_cache_hits,
            new_su2_runs=total_new_runs,
        ),
        files=dict(parquet=str(pq_path), csv=str(csv_path)),
    )
    (out_dir / "dataset_audit.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
    return audit


def main() -> None:
    ap = argparse.ArgumentParser(description="Execute Task 1.3 160-config x 12-case SU2 sweep")
    ap.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).resolve().parent / "datasets" / "source_160_manifest.json",
    )
    ap.add_argument("--lc-airframe", type=float, default=0.45)
    ap.add_argument("--concurrent-designs", type=int, default=4, help="Concurrent designs (concurrent * ranks <= 16)")
    ap.add_argument("--ranks", type=int, default=4, help="MPI ranks per SU2 case")
    ap.add_argument("--gmsh-threads", type=int, default=4)
    ap.add_argument("--gmsh", type=str, default=None)
    ap.add_argument("--su2", type=str, default=None)
    ap.add_argument("--mpiexec", type=str, default=None)
    ap.add_argument("--limit", type=int, default=0, help="Optional limit for smoke testing (0 = all 160)")
    ap.add_argument("--run-dir", type=Path, default=Path(__file__).resolve().parent / "runs" / "task13_source160")
    ap.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parent / "datasets")
    args = ap.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    designs = manifest["designs"]
    if args.limit > 0:
        designs = designs[:args.limit]

    eval_out_dir = args.out_dir / "source_160_evals"
    eval_out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    runner = SU2BroadSpeedRunner(
        cache_dir=args.run_dir / "cache",
        work_dir=args.run_dir / "work",
        ledger_path=args.run_dir / "source160_ledger.jsonl",
        gmsh_exe=args.gmsh,
        su2_exe=args.su2,
        mpi_exe=args.mpiexec,
        ranks=args.ranks,
        gmsh_threads=args.gmsh_threads,
        lc_airframe=args.lc_airframe,
        use_warm_start=True,
    )

    def _run_one(item: dict[str, Any]) -> dict[str, Any]:
        did = item["design_id"]
        ep_file = eval_out_dir / f"{did}.json"
        if ep_file.is_file():
            existing = json.loads(ep_file.read_text(encoding="utf-8"))
            if existing.get("lc_airframe") == args.lc_airframe and existing.get("n_cases_total") == 12:
                return existing
        d = af.Design18D(**item["design_18d"])
        res = runner.evaluate_design(d, design_id=did, mach_grid=BROAD_SPEED_MACH_GRID)
        tmp = ep_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(res, indent=2), encoding="utf-8")
        tmp.replace(ep_file)
        return res

    print(
        f"[TASK 1.3] Launching {len(designs)} designs x 12 SU2 cases "
        f"(lc={args.lc_airframe:.2f} m, concurrent={args.concurrent_designs}, ranks={args.ranks})",
        flush=True,
    )
    records: list[dict[str, Any]] = []
    done = 0
    with ThreadPoolExecutor(max_workers=args.concurrent_designs) as ex:
        futs = {ex.submit(_run_one, item): item["design_id"] for item in designs}
        for f in as_completed(futs):
            res = f.result()
            records.append(res)
            done += 1
            if done % 5 == 0 or done == len(designs):
                ok_c = sum(r.get("n_cases_ok", 0) for r in records)
                tot_c = sum(r.get("n_cases_total", 0) for r in records)
                print(
                    f"[TASK 1.3] {done:3d}/{len(designs)} designs done | cases_ok={ok_c}/{tot_c} "
                    f"({ok_c / max(tot_c, 1) * 100:.1f}%) | elapsed={(time.perf_counter()-t0)/60:.1f} min",
                    flush=True,
                )

    records.sort(key=lambda r: r["design_id"])
    audit = export_source160_tables(records, args.out_dir)
    diff_audit = run_differentiation_audit(records)
    (args.out_dir / "task_differentiation_audit.json").write_text(
        json.dumps(diff_audit, indent=2), encoding="utf-8"
    )
    print(f"[TASK 1.3 COMPLETE] audit={json.dumps(audit, indent=2)}", flush=True)


if __name__ == "__main__":
    main()
