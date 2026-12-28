# -*- coding: utf-8 -*-
"""Stage 2B.2: Extract exact real-RCAIDE cruise aero (CL, CD, L/D, alpha) for newly discovered 17D Unified champions.

Strictly READ-ONLY reuses `#35`'s `msca_2/validation/optimal_aircraft_aero_cache.json`, and runs v0.3 RCAIDE
ONLY on deduplicated new `(task_id, cache_key)` champions discovered by `MSCA_Unified` / `WarmStart_MSCA`!
Writes `msca_unified/validation/optimal_aircraft_17d_unified.json`.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"
os.environ["PYTHONIOENCODING"] = "utf-8"

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import math
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
MSCA2_RO = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2")
P6_RO = MSCA2_RO.parent / "transport_p6"
for _p in (str(MSCA2_RO), str(P6_RO), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import stage4_extract_optimal_aero as _s4_ro
from gp_atoms_v2 import X_BOUNDS, now_iso


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    val_dir = HERE / "validation"
    val_dir.mkdir(parents=True, exist_ok=True)
    out_p = val_dir / "optimal_aircraft_17d_unified.json"

    existing = {}
    ro_aero = MSCA2_RO / "validation" / "optimal_aircraft_aero_cache.json"
    if ro_aero.is_file():
        existing.update(json.loads(ro_aero.read_text(encoding="utf-8")).get("entries", {}))
    if out_p.is_file():
        existing.update(json.loads(out_p.read_text(encoding="utf-8")).get("entries", {}))

    ep_dir = HERE / "runs" / "stage2b_subsonic17d" / "episodes"
    eps = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(ep_dir.glob("*.json"))]
    eps = [e for e in eps if e.get("completed")]

    tids = sorted({e["task_id"] for e in eps})
    jobs = []
    seen = set(existing.keys())
    best_by_task_arm = {}
    for tid in tids:
        best_by_task_arm[tid] = {}
        for arm in ("MSCA_Unified", "WarmStart_MSCA", "MSCA_Uni_NoAnneal", "MSCA_PolicyAnneal"):
            best_s, best_y = None, math.inf
            for e in eps:
                if e["task_id"] != tid or e["arm"] != arm:
                    continue
                for s in e["steps"][:48]:
                    if s["feasible"] and s["fuel_kg"] is not None and float(s["fuel_kg"]) < best_y:
                        best_y = float(s["fuel_kg"])
                        best_s = s
            if best_s is None:
                continue
            ek = f"{tid}::{best_s['cache_key']}"
            best_by_task_arm[tid][arm] = dict(entry_key=ek, fuel_kg=round(best_y, 2), cache_key=best_s["cache_key"])
            if ek not in seen:
                seen.add(ek)
                x_d = {f"x{j+1}": float(X_BOUNDS[j, 0] + best_s["u"][j] * (X_BOUNDS[j, 1] - X_BOUNDS[j, 0])) for j in range(17)}
                jobs.append(dict(entry_key=ek, task_id=tid, cache_key=best_s["cache_key"], x=x_d))

    print(f"[STAGE 2B.2 AERO] {len(jobs)} new unified designs to extract ({len(existing)} reused from #35)...", flush=True)
    if jobs:
        nw = min(max(1, args.workers), len(jobs))
        shards = [jobs[i::nw] for i in range(nw)]
        t0 = time.perf_counter()
        with ProcessPoolExecutor(max_workers=nw) as ex:
            futs = [ex.submit(_s4_ro._worker_eval_batch, wi, sh) for wi, sh in enumerate(shards)]
            for fut in as_completed(futs):
                for entry in fut.result():
                    existing[entry["entry_key"]] = entry
        print(f"[STAGE 2B.2 AERO] Done in {time.perf_counter() - t0:.1f}s (total entries={len(existing)})", flush=True)

    payload = dict(
        schema="msca_unified_optimal_aero_17d_v1",
        generated_at=now_iso(),
        n_entries=len(existing),
        best_by_task_arm=best_by_task_arm,
        entries=existing,
    )
    out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[STAGE 2B.2 AERO] Saved {out_p}", flush=True)


if __name__ == "__main__":
    main()
