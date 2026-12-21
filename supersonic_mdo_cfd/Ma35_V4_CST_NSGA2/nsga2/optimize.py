"""Run constrained NSGA-II after independently checking aerodynamic inputs."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from functools import partial
from hashlib import sha256
from importlib.metadata import version
import json
import msvcrt
import os
from pathlib import Path
import pickle
import random
from time import perf_counter

import numpy as np
from scipy.stats import qmc
from pymoo.algorithms.moo.nsga2 import NSGA2
from pymoo.core.problem import Problem
from pymoo.operators.crossover.sbx import SBX
from pymoo.operators.mutation.pm import PM
from pymoo.util.nds.non_dominated_sorting import NonDominatedSorting

from .evaluate import append_json, evaluate_safe, evaluate_worker, gate, prior_point, replay, write_json
from .high_speed import VORLAX
from .model import BOUNDS, CONTROL, GRIDS, NAMES, ROOT


SEEDS = (35124, 35125, 35126)
POPULATION = 64
GENERATIONS = 40


def _hash_inputs():
    paths = sorted([*ROOT.glob("baseline/*"), *ROOT.glob("ma25_mvp/*.py"),
                    *ROOT.glob("nsga2/*.py"), *ROOT.glob("benchmarks/*.json"),
                    *ROOT.glob("benchmarks/*.pdf"), VORLAX])
    packages = {package: version(package) for package in ("RCAIDE-LEADS", "pymoo", "numpy", "scipy")}
    return {"files": {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest()
                      for path in paths if path.is_file()},
            "packages": packages, "grids": GRIDS}


def _fitness(row):
    values = row["objectives"] if row["status"] == "FEASIBLE" else [0., 0.]
    return -np.asarray(values), np.asarray(row["constraints"])


def _algorithm(seed, population, generations):
    if population < 4:
        raise ValueError("NSGA-II needs at least four individuals for this initialization")
    samples = qmc.LatinHypercube(len(NAMES), seed=seed).random(population - 2)
    initial = np.vstack((CONTROL, prior_point(), qmc.scale(samples, BOUNDS[:, 0], BOUNDS[:, 1])))
    problem = Problem(n_var=len(NAMES), n_obj=2, n_ieq_constr=6, xl=BOUNDS[:, 0], xu=BOUNDS[:, 1])
    algorithm = NSGA2(pop_size=population, sampling=initial, crossover=SBX(prob=.9, eta=15),
                      mutation=PM(prob=1., prob_var=1 / len(NAMES), eta=20),
                      eliminate_duplicates=True)
    return algorithm.setup(problem, seed=seed, termination=("n_gen", generations), verbose=False)


def _checkpoint(path, algorithm, namespace, seed, population, generations):
    state = {"namespace": namespace, "seed": seed, "population": population, "generations": generations,
             "algorithm": algorithm, "numpy_state": np.random.get_state(), "random_state": random.getstate()}
    temporary = path.with_suffix(".tmp")
    with temporary.open("wb") as stream:
        pickle.dump(state, stream, protocol=pickle.HIGHEST_PROTOCOL)
    temporary.replace(path)


def _load_seed(path, namespace, seed, population, generations):
    if not path.is_file():
        return _algorithm(seed, population, generations)
    with path.open("rb") as stream:
        saved = pickle.load(stream)
    for name, value in (("namespace", namespace), ("seed", seed), ("population", population),
                        ("generations", generations)):
        if saved[name] != value:
            raise ValueError(f"Checkpoint {name} differs from this run's configuration")
    np.random.set_state(saved["numpy_state"])
    random.setstate(saved["random_state"])
    return saved["algorithm"]


def _cache_key(point, namespace):
    return sha256(namespace.encode("ascii") + np.asarray(point, dtype="<f8").tobytes()).hexdigest()


def _search_seed(seed, directory, cache, namespace, pool, population, generations):
    path = directory / f"seed-{seed}.pkl"
    algorithm = _load_seed(path, namespace, seed, population, generations)
    while algorithm.has_next():
        generation = algorithm.n_iter or 1
        started = perf_counter()
        new_population = algorithm.ask()
        points = new_population.get("X")
        keys = [_cache_key(point, namespace) for point in points]
        missing = {key: point.tolist() for key, point in zip(keys, points) if key not in cache}
        jobs = ((key, point, directory / "scratch", directory / "failures")
                for key, point in missing.items())
        for row in pool.map(evaluate_worker, jobs):
            cache[row["key"]] = row
            append_json(directory / "evaluations.jsonl", row)
        fitness, constraints = zip(*(_fitness(cache[key]) for key in keys))
        new_population.set("F", np.stack(fitness), "G", np.stack(constraints))
        for record in new_population:
            record.evaluated.update(("F", "G"))
        algorithm.evaluator.n_eval += len(keys)
        algorithm.tell(infills=new_population)
        front = _front([cache[_cache_key(point, namespace)] for point in algorithm.pop.get("X")])
        _checkpoint(path, algorithm, namespace, seed, population, generations)
        append_json(directory / "generations.jsonl", {
            "seed": seed, "generation": generation, "proposals": len(keys), "new_solves": len(missing),
            "proposal_total": algorithm.evaluator.n_eval, "nondominated_keys": [row["key"] for row in front],
            "seconds": perf_counter() - started,
        })
        print(f"seed={seed} generation={generation} solved={len(missing)} front={len(front)}", flush=True)
    return algorithm.evaluator.n_eval


def _front(records, status="FEASIBLE"):
    feasible = [row for row in records if row["status"] == status]
    if not feasible:
        return []
    objectives = np.array([row["objectives"] for row in feasible])
    indices = NonDominatedSorting().do(-objectives, only_non_dominated_front=True)
    return sorted((feasible[index] for index in indices), key=lambda row: (row["objectives"], row["key"]))


def _refine_task(directory, row):
    refined = directory / "refined" / row["key"]
    refined.mkdir(parents=True, exist_ok=True)
    saved = refined / "result.json"
    if saved.is_file():
        return json.loads(saved.read_text(encoding="utf-8"))
    result = {"key": row["key"], **evaluate_safe(row["point"], refined, refine=True)}
    write_json(saved, result)
    return result


def _write_pareto(directory, cache, control, proposals, wind_tunnel_pending):
    front = _front(list(cache.values()))
    if len(front) > 40:
        indices = np.linspace(0, len(front) - 1, 40).round().astype(int)
        shortlist = [front[index] for index in indices]
    else:
        shortlist = front
    with ProcessPoolExecutor(max_workers=2) as pool:
        refined = list(pool.map(partial(_refine_task, directory), shortlist))
    write_json(directory / "refinements.json", refined)
    final = _front(refined, "REFINED")
    for row in final:
        accepted = directory / "replay" / row["key"]
        replay(row["point"], accepted, row["geometry"]["hash"])
        row["delta_control"] = (np.asarray(row["objectives"]) - control["objectives"]).tolist()
        row["indistinguishable_from"] = [
            other["key"] for other in final if other is not row and
            np.all(np.abs(np.asarray(row["objectives"]) - other["objectives"]) <=
                   np.asarray(row["objective_grid_deltas"]) + other["objective_grid_deltas"])
        ]
    pareto_name = "pareto_provisional" if wind_tunnel_pending else "pareto"
    write_json(directory / f"{pareto_name}.json", final)
    with (directory / f"{pareto_name}.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["key", *NAMES, "ld_ma35", "cl_ma02", "delta_ld", "delta_cl"])
        for row in final:
            writer.writerow([row["key"], *row["point"], *row["objectives"], *row["delta_control"]])
    write_json(directory / "summary.json", {
        "status": "COMPLETED" if final else "NO_REFINED_PARETO", "formal_evaluations": proposals,
        "wind_tunnel_qualified": not wind_tunnel_pending,
        "unique_candidates": len(cache), "search_pareto": len(front),
        "fine_candidates": len(refined), "fine_pareto": len(final),
    })


def run(directory, workers, verify_only, allow_pending_wind_tunnel=False):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "run.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError(f"Run already active: {directory}") from error
        return _run_locked(directory, workers, verify_only, allow_pending_wind_tunnel)


def _run_locked(directory, workers, verify_only, allow_pending_wind_tunnel):
    receipt = {**_hash_inputs(), "allow_pending_wind_tunnel": allow_pending_wind_tunnel}
    normalized = json.dumps(receipt, sort_keys=True)
    namespace = sha256(normalized.encode("utf-8")).hexdigest()
    manifest = directory / "manifest.json"
    if manifest.exists():
        if json.loads(manifest.read_text(encoding="utf-8"))["namespace"] != namespace:
            raise ValueError("Run inputs changed; select a fresh run name")
    else:
        write_json(manifest, {**receipt, "namespace": namespace, "variables": NAMES,
                              "bounds": BOUNDS.tolist(), "seeds": SEEDS, "population": POPULATION,
                              "generations": GENERATIONS})
    completed_gate = directory / "qualification/gate.json"
    if completed_gate.is_file():
        qualification = json.loads(completed_gate.read_text(encoding="utf-8"))
    else:
        qualification = gate(completed_gate.parent, CONTROL)
    print(qualification["status"], qualification["checks"], flush=True)
    wind_tunnel_pending = (
        allow_pending_wind_tunnel and not verify_only
        and qualification["checks"] == {
            "diamond": True, "nasa_tunnel": False, "baseline_control": True, "baseline_283": True,
        }
        and qualification["wind_tunnel"]["status"] == "REFERENCE_DATA_MISSING"
    )
    if qualification["status"] != "GATE_PASSED" and not wind_tunnel_pending:
        write_json(directory / "summary.json", {"status": qualification["status"], "formal_evaluations": 0,
                                              "checks": qualification["checks"]})
        return 2
    if verify_only:
        return 0
    if wind_tunnel_pending:
        print("SEARCH STARTING: independent wind-tunnel reference data pending", flush=True)
    write_json(directory / "summary.json", {
        "status": "SEARCH_RUNNING", "wind_tunnel_qualified": not wind_tunnel_pending,
        "checks": qualification["checks"],
    })
    for name in ("scratch", "failures"):
        (directory / name).mkdir(exist_ok=True)
    log = directory / "evaluations.jsonl"
    cache = {}
    if log.is_file():
        for line in log.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            cache[row["key"]] = row
    with ProcessPoolExecutor(max_workers=workers) as pool:
        proposals = sum(_search_seed(seed, directory, cache, namespace, pool, POPULATION, GENERATIONS)
                        for seed in SEEDS)
    _write_pareto(directory, cache, qualification["baselines"]["control"], proposals, wind_tunnel_pending)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--allow-pending-wind-tunnel", action="store_true",
                        help="Allow provisional search if only the wind-tunnel reference is missing")
    args = parser.parse_args()
    if not args.run or any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for
                          character in args.run):
        parser.error("--run requires an alphanumeric name with optional '-' or '_'")
    if args.workers < 1:
        parser.error("--workers must be positive")
    for thread_setting in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
        os.environ[thread_setting] = "1"
    if args.verify_only and args.allow_pending_wind_tunnel:
        parser.error("--allow-pending-wind-tunnel requires a search")
    return run(ROOT / "runs" / args.run, args.workers, args.verify_only, args.allow_pending_wind_tunnel)


if __name__ == "__main__":
    raise SystemExit(main())
