"""Task 3.2: Stage-2 RCAIDE 1.5.0 9-Segment Full-Mission Champion Verification & STL Export.

Extracts up to 8 live-SU2 champion airframes from Task 3.1 (MSCA_v2_FrozenWinner & Standard_cEI
across all 4 unseen tasks) plus the v5.2 baseline (`BS160_000.json`), completes full 12-case
(6 Mach x 2 AoA) real half-model SU2 aerodynamic polars (reusing P3 cache with zero duplicate
CFD runs), executes `evaluator/rcaide_full_mission_verify.py` (9-segment closed mission),
and exports watertight full-union STLs of the 4 MSCA_v2 champions into `champions/*.stl`.

Zero hardcoded filesystem paths.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import sys
import time
from typing import Any

HERE = Path(__file__).resolve().parent
V52_DIR = HERE.parent
PKG_PARENT = V52_DIR.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52 import half_model_mesh as hmm
from broad_speed_v52.evaluator.mission_tlar import TLARTask
from broad_speed_v52.evaluator.rcaide_full_mission_verify import verify_full_mission_rcaide
from broad_speed_v52.evaluator.su2_broad_speed import (
    BROAD_SPEED_MACH_GRID,
    SU2BroadSpeedRunner,
    canonical_design_key,
    now_iso,
)
from p3_common import LC_PROD_M, official_p3_tasks

RUNS_DIR = HERE / "runs"
VAL_DIR = HERE / "validation"
CHAMP_DIR = HERE / "champions"


def _merge_eval_into_p3_cache(dkey: str, src_ev: dict[str, Any], cache_dir: Path) -> None:
    """Seed P3 per-case cache from an already-solved eval JSON so zero cases are re-run."""
    lc_tag = f"lc{int(round(LC_PROD_M * 100)):03d}"
    for c in src_ev.get("cases", []):
        if c.get("status") != "OK":
            continue
        m_tag = f"m{int(round(float(c['mach']) * 100)):03d}_a{int(round(float(c['aoa_deg']) * 10)):03d}"
        cpath = cache_dir / lc_tag / dkey / f"{m_tag}.json"
        if not cpath.is_file():
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cpath.write_text(json.dumps(c, indent=2), encoding="utf-8")


def _export_champion_stl(design: af.Design18D, out_stl: Path, tmp_dir: Path) -> dict[str, Any]:
    """Build watertight full-union CAD STL (te_gap=0.001) and copy to champions/*.stl."""
    _, info = hmm.build_watertight_half_stl(
        tmp_dir, design=design, n_chord=55, n_body_y=21, te_gap=0.001, simplify_tol_m=0.0
    )
    full_stl = tmp_dir / "v52_full_unioned.stl"
    out_stl.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(full_stl, out_stl)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    return dict(
        stl_path=str(out_stl.relative_to(HERE)).replace("\\", "/"),
        geometry_hash=info["geometry_hash"],
        full_volume_m3=round(info["full_volume_m3"], 2),
        full_surface_area_m2=round(info["full_surface_area_m2"], 2),
        elapsed_s=info["elapsed_s"],
    )


def main():
    ap = argparse.ArgumentParser(description="BroadSpeed-P3 Task 3.2: RCAIDE 9-segment champion verification & STL export.")
    ap.add_argument("--concurrent", type=int, default=4)
    ap.add_argument("--ranks", type=int, default=4)
    ap.add_argument("--gmsh-threads", type=int, default=4)
    ap.add_argument("--tasks", type=str, default="")
    args = ap.parse_args()

    t0 = time.perf_counter()
    p3_res = json.loads((VAL_DIR / "p3_online_su2_results.json").read_text(encoding="utf-8"))
    all_tasks = {t.task_id: t for t in official_p3_tasks()}
    req_ids = [s.strip() for s in args.tasks.split(",") if s.strip()] if args.tasks else list(p3_res["tasks"].keys())

    # Load v5.2 baseline verified 12-case eval from Phase 1 (read-only)
    base_json = V52_DIR / "datasets" / "source_160_evals" / "BS160_000.json"
    base_ev = json.loads(base_json.read_text(encoding="utf-8"))

    cache_dir = RUNS_DIR / "cache"
    work_dir = RUNS_DIR / "task32_work"
    champ_evals_dir = RUNS_DIR / "champion_12case_evals"
    champ_evals_dir.mkdir(parents=True, exist_ok=True)
    su2_ledger = RUNS_DIR / "p3_task32_su2_ledger.jsonl"

    runner = SU2BroadSpeedRunner(
        cache_dir=cache_dir,
        work_dir=work_dir,
        ledger_path=su2_ledger,
        ranks=args.ranks,
        gmsh_threads=args.gmsh_threads,
        lc_airframe=LC_PROD_M,
        use_warm_start=True,
    )

    # Collect unique champion (task_id, arm_name, design) jobs
    champ_specs: list[dict[str, Any]] = []
    for tid in req_ids:
        if tid not in p3_res["tasks"] or tid not in all_tasks:
            continue
        t_rep = p3_res["tasks"][tid]
        for arm_nm in ("MSCA_v2_FrozenWinner", "Standard_cEI"):
            arm_d = t_rep["arms"][arm_nm]
            if not arm_d.get("is_feasible_found"):
                print(f"[TASK 3.2 SKIP] {tid} | {arm_nm}: no feasible design found.", flush=True)
                continue
            d18 = arm_d["best_design_18d"]
            des = af.Design18D(**d18)
            dkey = canonical_design_key(des)
            # Pre-seed cache from P3 4-case eval record if present
            p3_rec = RUNS_DIR / "eval_records" / f"{dkey}_m{int(round(all_tasks[tid].M_cr * 100)):03d}.json"
            if p3_rec.is_file():
                _merge_eval_into_p3_cache(dkey, json.loads(p3_rec.read_text(encoding="utf-8")), cache_dir)
            champ_specs.append(dict(
                task_id=tid,
                arm_name=arm_nm,
                design=des,
                design_key=dkey,
                online_summary=arm_d,
            ))

    def _complete_12case(spec: dict[str, Any]) -> dict[str, Any]:
        tid, anm, des, dkey = spec["task_id"], spec["arm_name"], spec["design"], spec["design_key"]
        out_f = champ_evals_dir / f"{tid}__{anm}__{dkey[:8]}_12c.json"
        if out_f.is_file():
            ev = json.loads(out_f.read_text(encoding="utf-8"))
            if ev.get("status") == "OK" and int(ev.get("n_cases_total", 0)) >= 12:
                return ev
        # Construct complete 6-Mach x 2-AoA polar (reuses cached Ma 0.25 + M_cr cases!)
        # If target M_cr is not one of the 6 standard stations (e.g. 1.40, 3.20), include it too.
        std_machs = {float(m["mach"]) for m in BROAD_SPEED_MACH_GRID}
        tk = all_tasks[tid]
        extra_grid = list(BROAD_SPEED_MACH_GRID)
        if round(tk.M_cr, 2) not in std_machs:
            from p3_common import make_p3_mach_grid
            extra_grid.append(make_p3_mach_grid(tk.M_cr)[1])
            extra_grid.sort(key=lambda g: float(g["mach"]))
        ev = runner.evaluate_design(des, design_id=f"{tid}_{anm}_champ", mach_grid=tuple(extra_grid))
        out_f.write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
        return ev

    print(f"[TASK 3.2] Completing full multi-Mach SU2 polars for {len(champ_specs)} champions (concurrent={args.concurrent})...", flush=True)
    completed_evals: dict[tuple[str, str], dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=min(args.concurrent, max(len(champ_specs), 1))) as ex:
        futs = {(sp["task_id"], sp["arm_name"]): ex.submit(_complete_12case, sp) for sp in champ_specs}
        for key, fut in futs.items():
            completed_evals[key] = fut.result()
            ev = completed_evals[key]
            print(f"  [12-CASE] {key[0]} | {key[1]} -> status={ev['status']} ({ev['n_cases_ok']}/{ev['n_cases_total']}) new_su2={ev['timing'].get('new_su2_runs',0)} hit={ev['timing'].get('cache_hits',0)}", flush=True)

    # Export watertight STLs for the 4 MSCA_v2 champions
    stl_records: dict[str, Any] = {}
    CHAMP_DIR.mkdir(parents=True, exist_ok=True)
    for sp in champ_specs:
        if sp["arm_name"] == "MSCA_v2_FrozenWinner":
            tid = sp["task_id"]
            out_stl = CHAMP_DIR / f"{tid}_msca_champion.stl"
            stl_info = _export_champion_stl(sp["design"], out_stl, RUNS_DIR / f"_stl_tmp_{tid}")
            stl_info["design_18d"] = {nm: round(float(v), 5) for nm, v in zip([s[0] for s in af.VAR_SPECS], sp["design"].to_vector())}
            stl_records[tid] = stl_info
            print(f"  [STL EXPORTED] {out_stl.name} (vol={stl_info['full_volume_m3']} m^3, area={stl_info['full_surface_area_m2']} m^2)", flush=True)

    # Run Stage-2 RCAIDE 1.5.0 9-segment closed mission on every champion + v5.2 baseline per task
    rcaide_reports: dict[str, dict[str, Any]] = {}
    for tid in req_ids:
        if tid not in all_tasks:
            continue
        tk = all_tasks[tid]
        rcaide_reports[tid] = {}

        # v5.2 baseline
        print(f"  [RCAIDE 9-SEG] {tid} | v5.2_baseline...", flush=True)
        b_rep = verify_full_mission_rcaide(base_ev, tk)
        rcaide_reports[tid]["v5.2_baseline"] = b_rep

        # Champions
        for arm_nm in ("MSCA_v2_FrozenWinner", "Standard_cEI"):
            ev = completed_evals.get((tid, arm_nm))
            if ev is None or ev.get("status") != "OK":
                rcaide_reports[tid][arm_nm] = dict(status="SKIPPED_OR_CFD_FAIL")
                continue
            print(f"  [RCAIDE 9-SEG] {tid} | {arm_nm}...", flush=True)
            rep = verify_full_mission_rcaide(ev, tk)
            rcaide_reports[tid][arm_nm] = rep
            rm = rep.get("rcaide_mission") or {}
            print(
                f"    -> status={rep['status']} | MTOW_RCAIDE={rm.get('mtow_implied_kg', 0)/1000:.2f} t | "
                f"Fuel={rm.get('total_fuel_burned_kg', 0)/1000:.2f} t | TOFL={rm.get('tofl_balanced_est_m')} m | "
                f"Resid={rm.get('mtow_closure_residual_pct')}%",
                flush=True,
            )

    # Build clean compact summary (store full trajectory only for plotting JSON)
    compact_verify = dict(
        schema="broad_speed_p3_rcaide_champions_v1",
        generated_at=now_iso(),
        elapsed_min=round((time.perf_counter() - t0) / 60.0, 2),
        champion_stls=stl_records,
        tasks=rcaide_reports,
    )
    out_path = VAL_DIR / "p3_rcaide_champion_verify.json"
    out_path.write_text(json.dumps(compact_verify, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[TASK 3.2 COMPLETE] Saved {out_path} in {compact_verify['elapsed_min']:.2f} min.", flush=True)


if __name__ == "__main__":
    main()
