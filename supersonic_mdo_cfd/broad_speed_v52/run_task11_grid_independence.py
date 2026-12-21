"""Task 1.1 Orchestrator: Half-Model Grid Independence (lc = 0.60 / 0.45 / 0.35 m),
Broad-Speed Robustness (Ma = 0.25, 1.25, 2.00, 3.00, 4.00 x 2 AoAs = 10 cases per grid),
and Cold-Start vs Warm-Start (RESTART_SOL=YES) Speedup Benchmark.

Zero hardcoded executable paths: reads GMSH_EXE, SU2_CFD_EXE, MPIEXEC_EXE or CLI flags.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

PKG_PARENT = Path(__file__).resolve().parent.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52.evaluator.su2_broad_speed import (
    GRID_INDEP_MACH_GRID,
    SU2BroadSpeedRunner,
    now_iso,
)


def main() -> None:
    ap = argparse.ArgumentParser(description="Run Issue #32 Task 1.1 grid independence & warm-start benchmark")
    ap.add_argument("--lcs", default="0.60,0.45,0.35", help="Comma-separated wall mesh sizes in meters")
    ap.add_argument("--ranks", type=int, default=8, help="MPI ranks per SU2 run")
    ap.add_argument("--gmsh-threads", type=int, default=8)
    ap.add_argument("--gmsh", type=str, default=None)
    ap.add_argument("--su2", type=str, default=None)
    ap.add_argument("--mpiexec", type=str, default=None)
    ap.add_argument("--run-dir", type=Path, default=Path(__file__).resolve().parent / "runs" / "task11_grid_indep")
    ap.add_argument(
        "--out-json",
        type=Path,
        default=Path(__file__).resolve().parent / "datasets" / "task11_grid_independence.json",
    )
    args = ap.parse_args()

    lcs = [float(x.strip()) for x in args.lcs.split(",") if x.strip()]
    design = af.Design18D()
    t0 = time.perf_counter()

    grid_results: dict[str, dict] = {}
    for lc in lcs:
        tag = f"lc_{lc:.2f}"
        print(f"\n[TASK 1.1] Running {tag} (ranks={args.ranks}, warm_start=True)...", flush=True)
        runner = SU2BroadSpeedRunner(
            cache_dir=args.run_dir / "cache",
            work_dir=args.run_dir / "work",
            ledger_path=args.run_dir / "task11_ledger.jsonl",
            gmsh_exe=args.gmsh,
            su2_exe=args.su2,
            mpi_exe=args.mpiexec,
            ranks=args.ranks,
            gmsh_threads=args.gmsh_threads,
            lc_airframe=lc,
            use_warm_start=True,
        )
        res = runner.evaluate_design(
            design, design_id=f"v52_{tag}", mach_grid=GRID_INDEP_MACH_GRID, save_histories=True
        )
        grid_results[tag] = res
        print(
            f"[TASK 1.1] {tag} done: status={res['status']} ok={res.get('n_cases_ok', 0)}/{res.get('n_cases_total', 0)} "
            f"tets={res['mesh']['mesh']['volume_tets'] if res.get('mesh') and res['mesh'].get('mesh') else 'NA'} "
            f"tier={res['mesh']['mesh'].get('mesh_tier', 'NA') if res.get('mesh') and res['mesh'].get('mesh') else 'NA'} "
            f"su2_wall={res['timing']['su2_wall_s']:.1f}s",
            flush=True,
        )

    # Dedicated Cold-Start vs Warm-Start benchmark on medium grid (lc=0.45 m, or middle lc)
    bench_lc = 0.45 if 0.45 in lcs else lcs[len(lcs) // 2]
    print(f"\n[TASK 1.1] Running cold-start control benchmark on lc={bench_lc:.2f} m (warm_start=False)...", flush=True)
    cold_runner = SU2BroadSpeedRunner(
        cache_dir=args.run_dir / "cache_cold_bench",
        work_dir=args.run_dir / "work_cold_bench",
        ledger_path=args.run_dir / "task11_ledger.jsonl",
        gmsh_exe=args.gmsh,
        su2_exe=args.su2,
        mpi_exe=args.mpiexec,
        ranks=args.ranks,
        gmsh_threads=args.gmsh_threads,
        lc_airframe=bench_lc,
        use_warm_start=False,
    )
    cold_res = cold_runner.evaluate_design(
        design, design_id=f"v52_cold_lc{bench_lc:.2f}", mach_grid=GRID_INDEP_MACH_GRID, save_histories=False
    )

    # Compare coarse/medium against finest grid
    finest_tag = f"lc_{min(lcs):.2f}"
    fine_cases = {(c["mach"], c["aoa_deg"]): c for c in grid_results[finest_tag]["cases"]}
    rel_errors: dict[str, list[dict]] = {}
    max_ld_err_by_grid: dict[str, float] = {}

    for tag, res in grid_results.items():
        rows = []
        max_ld = 0.0
        for c in res["cases"]:
            fc = fine_cases.get((c["mach"], c["aoa_deg"]))
            if not fc or c["status"] != "OK" or fc["status"] != "OK":
                continue
            d_cl = abs(c["CL"] - fc["CL"]) / max(abs(fc["CL"]), 1e-6) * 100.0
            d_cdp = abs(c["CD_pressure"] - fc["CD_pressure"]) / max(abs(fc["CD_pressure"]), 1e-6) * 100.0
            d_ld = abs(c["LD_total"] - fc["LD_total"]) / max(abs(fc["LD_total"]), 1e-6) * 100.0
            d_cmy = abs(c["CMy"] - fc["CMy"]) / max(abs(fc["CMy"]), 1e-6) * 100.0
            max_ld = max(max_ld, d_ld)
            rows.append(dict(
                mach=c["mach"], aoa_deg=c["aoa_deg"],
                CL_err_pct=round(d_cl, 3), CDp_err_pct=round(d_cdp, 3),
                LD_tot_err_pct=round(d_ld, 3), CMy_err_pct=round(d_cmy, 3),
            ))
        rel_errors[tag] = rows
        max_ld_err_by_grid[tag] = round(max_ld, 3)

    # Select production lc_prod meeting |Delta(L/D)| < 2.0%
    recommended_lc = min(lcs)
    for lc in sorted(lcs, reverse=True):
        if max_ld_err_by_grid.get(f"lc_{lc:.2f}", 999.0) < 2.0 and grid_results[f"lc_{lc:.2f}"]["status"] == "OK":
            recommended_lc = lc
            break

    # Compare second-AoA wall time & iterations: cold vs warm
    warm_cases = {(c["mach"], c["aoa_deg"]): c for c in grid_results[f"lc_{bench_lc:.2f}"]["cases"]}
    cold_cases = {(c["mach"], c["aoa_deg"]): c for c in cold_res["cases"]}
    warm_vs_cold = []
    for mspec in GRID_INDEP_MACH_GRID:
        a2 = float(mspec["aoas_deg"][-1])
        m = float(mspec["mach"])
        wc, cc = warm_cases.get((m, a2)), cold_cases.get((m, a2))
        if wc and cc:
            warm_vs_cold.append(dict(
                mach=m, aoa_deg=a2,
                cold_elapsed_s=cc["elapsed_s"], warm_elapsed_s=wc["elapsed_s"],
                cold_iters=cc["iterations"], warm_iters=wc["iterations"],
                speedup=round(cc["elapsed_s"] / max(wc["elapsed_s"], 0.1), 3),
            ))

    summary = dict(
        schema="broad_speed_v52_task11_v1",
        generated_at=now_iso(),
        elapsed_total_s=round(time.perf_counter() - t0, 2),
        ranks=args.ranks,
        lcs_m=lcs,
        finest_reference=finest_tag,
        max_ld_tot_err_pct_vs_finest=max_ld_err_by_grid,
        recommended_lc_prod_m=recommended_lc,
        relative_errors_vs_finest=rel_errors,
        warm_vs_cold_benchmark=dict(lc_m=bench_lc, second_aoa_cases=warm_vs_cold),
        grids=grid_results,
    )
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(
        f"\n[TASK 1.1 COMPLETE] recommended_lc_prod={recommended_lc:.2f} m | "
        f"max_LD_err={max_ld_err_by_grid} -> {args.out_json}",
        flush=True,
    )


if __name__ == "__main__":
    main()
