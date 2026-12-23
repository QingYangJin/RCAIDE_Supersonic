# -*- coding: utf-8 -*-
"""MSCA-2 Stage 4.3: Exact Real-RCAIDE Cruise Aero (CL, CD, L/D, alpha) & Mass Breakdown Extractor.

Runs in an isolated v0.3 RCAIDE process (read-only on transport/ and transport_p6/) to extract
exact cruise aerodynamic state (CL, CD, L/D, alpha_deg) and full mass/geometry summary for:
  1. The baseline reference aircraft (`variables.csv` reference vector) on each Stage 3 blind task,
  2. The winning feasible design of each core BO arm (`LogCEI`, `SCBO`, `WarmStart_CEI`,
     `MSCA_v2_Frozen`, `MSCA_v2_Adapted`) on each feasible blind task.

Deduplicates identical (task_id, cache_key) designs so total evaluations are minimal (~20-28 evals)
and writes results to `validation/optimal_aircraft_aero_cache.json` for `stage4_paper_plots.py`.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'
os.environ['MPLBACKEND'] = 'Agg'
os.environ['PYTHONIOENCODING'] = 'utf-8'

import argparse
import csv
import gc
import json
import math
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
P6_DIR = HERE.parent / 'transport_p6'
TMP_ROOT = HERE / '_tmp'
TMP_ROOT.mkdir(parents=True, exist_ok=True)
os.environ['TEMP'] = str(TMP_ROOT)
os.environ['TMP'] = str(TMP_ROOT)

sys.path.insert(0, str(HERE))
sys.path.insert(0, str(P6_DIR))

from gp_atoms_v2 import RUNS_DIR, VAL_DIR, X_BOUNDS, now_iso

S3_EP_DIR = RUNS_DIR / 'stage3' / 'episodes'
OUT_JSON = VAL_DIR / 'optimal_aircraft_aero_cache.json'
X_COLS = [f'x{i}' for i in range(1, 18)]


def _extract_cruise_aero(res) -> dict:
    """Extract midpoint/mean cruise CL, CD, L/D, and angle of attack (deg) directly from RCAIDE Mission result."""
    cruise_seg = None
    for s in res.segments:
        if 'cruise' in str(getattr(s, 'tag', '')).lower():
            cruise_seg = s
            break
    if cruise_seg is None:
        return {}
    c = cruise_seg.state.conditions
    cl = np.asarray(c.aerodynamics.coefficients.lift.total, dtype=float).ravel()
    cd = np.asarray(c.aerodynamics.coefficients.drag.total, dtype=float).ravel()
    aoa_rad = None
    for getter in (
        lambda: c.aerodynamics.angles.angle_of_attack,
        lambda: c.aerodynamics.angle_of_attack,
        lambda: c.frames.body.inertial_rotations[:, 1],
    ):
        try:
            v = getter()
            if v is not None:
                arr = np.asarray(v, dtype=float).ravel()
                if arr.size > 0 and np.all(np.isfinite(arr)):
                    aoa_rad = arr
                    break
        except Exception:
            pass
    cl_m = float(np.mean(cl)) if cl.size and np.all(np.isfinite(cl)) else None
    cd_m = float(np.mean(cd)) if cd.size and np.all(np.isfinite(cd)) else None
    lod = (cl_m / cd_m) if (cl_m is not None and cd_m is not None and cd_m > 1e-9) else None
    aoa_deg = (float(np.degrees(np.mean(aoa_rad))) if aoa_rad is not None else None)
    return dict(
        cruise_CL=(round(cl_m, 5) if cl_m is not None else None),
        cruise_CD=(round(cd_m, 5) if cd_m is not None else None),
        cruise_L_over_D=(round(lod, 3) if lod is not None else None),
        cruise_alpha_deg=(round(aoa_deg, 4) if aoa_deg is not None else None),
    )


def _worker_eval_batch(worker_id: int, jobs: list) -> list:
    """Isolated v0.3 RCAIDE worker process evaluating a batch of (entry_key, task_id, x_dict, cache_key)."""
    from design import T, read, values
    from backend import setup
    from evaluate import evaluate

    work_dir = TMP_ROOT / f'aero_w{worker_id}_{os.getpid()}'
    work_dir.mkdir(parents=True, exist_ok=True)
    g = setup(work_dir)
    orig_extract = g.extract
    last_aero = {}

    def wrapped_extract(res):
        last_aero.clear()
        last_aero.update(_extract_cruise_aero(res))
        return orig_extract(res)

    g.extract = wrapped_extract
    tasks_by_id = {r['task_id']: r for r in read('tasks')}
    results = []

    for job in jobs:
        entry_key = job['entry_key']
        tid = job['task_id']
        x_dict = job['x']
        ckey = job['cache_key']
        row = tasks_by_id[tid]
        t_dict = values(row, T)
        last_aero.clear()
        t0 = time.perf_counter()
        rec = evaluate(g, t_dict, x_dict)
        wall_s = time.perf_counter() - t0

        outcome = rec.get('outcome', 'ERROR')
        feasible = bool(rec.get('feasible', False))
        fuel_kg = rec.get('objective_fuel_kg', None)
        g4 = None
        ds = None
        if outcome == 'SOLVED' and rec.get('history'):
            h = rec['history'][-1]
            try:
                m7 = [
                    float(h['throttle_margin']),
                    float(h['throttle_min']),
                    float(h['stall_margin']) / 1.3,
                    float(h['tank_margin_kg']) / float(h['design']['fuel_kg']),
                    float(h['mtow_margin_kg']) / float(h['mtow_limit_kg']),
                    float(h['mzfw_margin_kg']) / float(h['mzfw_limit_kg']),
                    float(h['min_thrust_N']) / float(h['design']['static_N']),
                ]
                g4 = [max(-m7[0], -m7[1]), max(-m7[4], -m7[5]), -m7[3], max(-m7[2], -m7[6])]
                d_obj = h.get('design') or {}
                ag = h.get('actual_geometry') or {}
                ds = dict(
                    mtow_kg=float(d_obj.get('mass_kg', 0.0)),
                    oew_kg=float(d_obj.get('oew_kg', 0.0)),
                    payload_kg=float(t_dict.get('payload_kg', 0.0)),
                    burn_kg=float(h.get('burn_kg', 0.0)),
                    reserve_kg=float(h.get('reserve_kg', 0.0)),
                    fuel_total_kg=float(d_obj.get('fuel_kg', 0.0)),
                    tank_capacity_kg=float(h.get('capacity_kg', 0.0)),
                    area_m2=float(ag.get('area_m2', d_obj.get('area_m2', 0.0))),
                    span_m=float(ag.get('span_m', d_obj.get('span_m', 0.0))),
                    AR=float(ag.get('AR', x_dict['x2'])),
                    fuselage_len_m=float(ag.get('fuselage_len', d_obj.get('fuselage_m', 0.0))),
                    engine_N=float(d_obj.get('engine_N', 0.0)),
                    throttle_max=float(h.get('throttle_max', 0.0)),
                    stall_ratio=float(h.get('stall_ratio', 0.0)),
                )
            except Exception:
                pass
        entry = dict(
            entry_key=entry_key, task_id=tid, cache_key=ckey, x=x_dict,
            outcome=outcome, feasible=feasible,
            fuel_kg=(float(fuel_kg) if (feasible and fuel_kg is not None) else None),
            g4=g4, design_summary=ds,
            cruise_CL=last_aero.get('cruise_CL'),
            cruise_CD=last_aero.get('cruise_CD'),
            cruise_L_over_D=last_aero.get('cruise_L_over_D'),
            cruise_alpha_deg=last_aero.get('cruise_alpha_deg'),
            n_mission_calls=int(rec.get('n_mission_calls', 0)),
            vlm_calls=int(rec.get('vlm_calls', 0)),
            wall_s=round(float(wall_s), 2),
        )
        results.append(entry)
        print(
            f"[AERO] {entry_key:26s} feas={feasible} fuel={entry['fuel_kg']} "
            f"CL={entry['cruise_CL']} CD={entry['cruise_CD']} L/D={entry['cruise_L_over_D']} "
            f"alpha={entry['cruise_alpha_deg']}deg ({wall_s:.1f}s)",
            flush=True,
        )
        gc.collect()

    shutil.rmtree(work_dir, ignore_errors=True)
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--tasks', default='', help='Optional comma-separated tasks; default all completed Stage 3 tasks')
    args = ap.parse_args()

    existing = {}
    if OUT_JSON.exists():
        existing = json.loads(OUT_JSON.read_text(encoding='utf-8')).get('entries', {})

    # Read reference baseline vector x0 from transport_p6/tables/variables.csv
    x_ref = {}
    with (P6_DIR / 'tables' / 'variables.csv').open('r', encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            x_ref[row['id']] = float(row['reference'])

    eps = []
    for p in sorted(S3_EP_DIR.glob('*.json')):
        d = json.loads(p.read_text(encoding='utf-8'))
        if d.get('completed'):
            eps.append(d)

    tids = sorted({e['task_id'] for e in eps})
    if args.tasks.strip():
        wanted = {t.strip() for t in args.tasks.split(',') if t.strip()}
        tids = [t for t in tids if t in wanted]

    jobs = []
    seen_keys = set(existing.keys())
    for tid in tids:
        # 1. Baseline reference aircraft
        bk = f'{tid}::Baseline_Ref'
        if bk not in seen_keys:
            seen_keys.add(bk)
            jobs.append(dict(entry_key=bk, task_id=tid, cache_key='baseline_ref', x=x_ref))
        # 2. Winning feasible designs for core arms (dedup by cache_key)
        for arm in ('LogCEI', 'SCBO', 'WarmStart_CEI', 'MSCA_v2_Frozen', 'MSCA_v2_Adapted'):
            best_s = None
            best_y = math.inf
            for e in eps:
                if e['task_id'] != tid or e['arm'] != arm:
                    continue
                for s in e['steps'][:48]:
                    if s['feasible'] and s['fuel_kg'] is not None and float(s['fuel_kg']) < best_y:
                        best_y = float(s['fuel_kg'])
                        best_s = s
            if best_s is None:
                continue
            ek = f"{tid}::{best_s['cache_key']}"
            if ek in seen_keys:
                continue
            seen_keys.add(ek)
            x_d = {f'x{j+1}': float(X_BOUNDS[j, 0] + best_s['u'][j] * (X_BOUNDS[j, 1] - X_BOUNDS[j, 0])) for j in range(17)}
            jobs.append(dict(entry_key=ek, task_id=tid, cache_key=best_s['cache_key'], x=x_d))

    print(f'[STAGE4.3 AERO] {len(jobs)} new RCAIDE aero extractions ({len(existing)} cached) across {args.workers} workers...', flush=True)
    if jobs:
        nw = min(max(1, args.workers), len(jobs))
        shards = [jobs[i::nw] for i in range(nw)]
        t0 = time.perf_counter()
        with ProcessPoolExecutor(max_workers=nw) as ex:
            futs = [ex.submit(_worker_eval_batch, wi, sh) for wi, sh in enumerate(shards)]
            for fut in as_completed(futs):
                for entry in fut.result():
                    existing[entry['entry_key']] = entry
        print(f'[STAGE4.3 AERO] Done in {time.perf_counter() - t0:.1f}s (total entries={len(existing)})', flush=True)

    payload = dict(
        schema='msca2_optimal_aero_cache_v1',
        generated_at=now_iso(),
        n_entries=len(existing),
        entries=existing,
    )
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'[STAGE4.3 AERO] Saved {OUT_JSON}', flush=True)


if __name__ == '__main__':
    main()
