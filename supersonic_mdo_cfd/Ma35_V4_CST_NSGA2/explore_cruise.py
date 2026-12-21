"""Screen a small NSGA-II population while cruise qualification is pending."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from hashlib import sha256
import json
import os
from time import perf_counter

import numpy as np

from nsga2.evaluate import EVALUATION_ERRORS, grid_check, write_json
from nsga2.high_speed import high_speed
from nsga2.model import BOUNDS, CONTROL, GRIDS, NAMES, ROOT, design_at, forebody_grid, shock_margin
from nsga2.optimize import SEEDS, _cache_key, _front, _hash_inputs, _refine_task, _search_seed


POPULATION = 8
GENERATIONS = 3
ANGLES = tuple(range(0, 11))


def cruise_polar(directory, point):
    data = {}
    try:
        design = design_at(point)
        fine_mesh = forebody_grid(design, GRIDS["fine"]["forebody"])
        margins = {alpha: shock_margin(fine_mesh, alpha) for alpha in ANGLES}
        valid_angles = tuple(alpha for alpha in ANGLES if margins[alpha] >= 0.)
        data["shock_margins_deg"] = margins
        for label, grid in GRIDS.items():
            mesh = fine_mesh if label == "fine" else forebody_grid(design, grid["forebody"])
            data[label] = high_speed(design, mesh, grid["high"], valid_angles, directory / label)
        data["comparisons"] = [
            {"alpha": fine["alpha"], "ld_delta": abs(fine["ld"] - search["ld"]),
             "checks": {key: grid_check(search, fine, key) for key in
                        ("cl", "cd", "forebody_cd_pressure", "wing_cd_pressure")}}
            for search, fine in zip(data["search"], data["fine"], strict=True)
        ]
    except EVALUATION_ERRORS as error:
        data["error"] = f"{type(error).__name__}: {error}"
    write_json(directory / "polar.json", data)
    return data


def run(directory, workers, population, generations, fine_limit):
    started = perf_counter()
    directory.mkdir(parents=True)
    for name in ("scratch", "failures"):
        (directory / name).mkdir()
    receipt = {
        **_hash_inputs(), "mode": "EXPLORATORY_UNQUALIFIED",
        "seed": SEEDS[0], "population": population, "generations": generations,
        "variables": NAMES, "bounds": BOUNDS.tolist(), "workers": workers,
        "fine_limit": fine_limit,
        "polar_angles_deg": ANGLES,
        "exploration_sha256": sha256((ROOT / "explore_cruise.py").read_bytes()).hexdigest(),
    }
    namespace = sha256(json.dumps(receipt, sort_keys=True).encode("utf-8")).hexdigest()
    write_json(directory / "manifest.json", {**receipt, "namespace": namespace})
    cache = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        polar_dir = directory / "control-polar"
        polar_dir.mkdir()
        control_polar = pool.submit(cruise_polar, polar_dir, CONTROL)
        proposals = _search_seed(SEEDS[0], directory, cache, namespace, pool, population, generations)
        front = _front(list(cache.values()))
        control_key = _cache_key(CONTROL, namespace)
        shortlist = [row for row in front if row["key"] != control_key]
        if len(shortlist) > fine_limit:
            indices = np.linspace(0, len(shortlist) - 1, fine_limit).round().astype(int)
            shortlist = [shortlist[index] for index in indices]
        control, *refined = pool.map(partial(_refine_task, directory),
                                     [cache[control_key], *shortlist])
        polar = control_polar.result()
        verified = _front([control, *refined], "REFINED")
        best_cruise = next((row for row in reversed(verified) if row["key"] != control_key), None)
        if best_cruise is not None:
            polar_dir = directory / "candidate-polar"
            polar_dir.mkdir()
            candidate_polar = pool.submit(cruise_polar, polar_dir, best_cruise["point"]).result()
        else:
            candidate_polar = {}
    write_json(directory / "exploration.json", {
        "status": "EXPLORATION_COMPLETE", "formal_evaluations": 0,
        "proposals": proposals, "unique_candidates": len(cache),
        "feasible_candidates": sum(row["status"] == "FEASIBLE" for row in cache.values()),
        "coarse_front": front, "control": control, "refined_candidates": refined,
        "fine_front": verified, "candidate_polar_key": best_cruise["key"] if best_cruise else None,
        "polar_errors": [data["error"] for data in (polar, candidate_polar) if "error" in data],
        "seconds": perf_counter() - started,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--population", type=int, default=POPULATION)
    parser.add_argument("--generations", type=int, default=GENERATIONS)
    parser.add_argument("--fine-limit", type=int, default=2)
    args = parser.parse_args()
    if not args.run.isascii() or not args.run.replace("-", "").replace("_", "").isalnum():
        parser.error("--run requires an alphanumeric name with optional '-' or '_'")
    if not 2 <= args.workers <= 4:
        parser.error("--workers must be 2 to 4")
    if args.population < 4 or args.generations < 1 or args.fine_limit < 2:
        parser.error("--population must be at least 4, --generations 1, and --fine-limit 2")
    for variable in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
        os.environ[variable] = "1"
    run(ROOT / "runs" / f"explore-{args.run}", args.workers, args.population,
        args.generations, args.fine_limit)
