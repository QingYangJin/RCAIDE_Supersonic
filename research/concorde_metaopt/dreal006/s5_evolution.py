"""S5: DE/PSO extension of the warm-start study (72 trials x 128 charged evals).

Protocol (frozen before the run, see docs/planning/dreal006_maml_100k_campaign_20261125.md section 7):

* 4 test physical conditions x 3 paired repeats x 3 initialisation methods x 2 backends x 128 evals
  = 9,216 charged evaluations.
* Every trajectory charges 5 K-support designs, then a 12-member initial population, then 111
  DE/PSO iterations (objective: CDi, minimised; invalid designs charge but carry no fitness).
* The three initialisation methods only change how the 12-member population is seeded:
  SOBOL_INIT = pool order (non-learning baseline); COND_SUPERVISED_INIT / COND_FOMAML_INIT =
  3 shared exploration points + 9 lowest model-predicted means (FOMAML adapts on the support set
  first).  The DE/PSO engine, seeds, budget and constraint handling are identical across methods.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import pathlib
import subprocess
import sys
import time
from typing import Any

from .online_bo import (
    POOL_SIZE,
    _adapt,
    _build_backend,
    _design_id,
    _full_design,
    _load_model,
    _predict,
    _task_map,
    _worker_env,
    build_pool,
    build_support,
)

PHASE = "s5"
BACKENDS = ("DE", "PSO")
METHODS = ("SOBOL_INIT", "COND_SUPERVISED_INIT", "COND_FOMAML_INIT")
LEARNING_METHODS = {
    "COND_SUPERVISED_INIT": ("COND_SUPERVISED_16D", False),
    "COND_FOMAML_INIT": ("COND_FOMAML_16D", True),
}
TASKS = (
    "DREAL006-TEST-M166-L0112",
    "DREAL006-TEST-M186-L0088",
    "DREAL006-TEST-M226-L0112",
    "DREAL006-TEST-M240-L0115",
)
REPEATS = (
    {"repeat": 0, "model_seed": 7, "env_seed": 20261125},
    {"repeat": 1, "model_seed": 19, "env_seed": 20261126},
    {"repeat": 2, "model_seed": 43, "env_seed": 20261127},
)
K_SUPPORT = 5
POPULATION = 12
EVALS = 128
MARKS = (17, 32, 64, 96, 128)
BUDGET = 9216
ENGINE_STEPS = EVALS - K_SUPPORT - POPULATION  # 111
INIT_EXPLORE = 3
DE_F = 0.7
DE_CR = 0.9
PSO_W = 0.7298
PSO_C1 = 1.49618
PSO_C2 = 1.49618
PSO_VMAX = 0.25
STATUSES = ("VALID", "LIFT_RESIDUAL_REJECTED", "NON_PHYSICAL_CDI", "ALPHA_SOLVE_FAILED", "ERROR")


def protocol() -> dict:
    return {
        "schema": "dreal006.s5_protocol.v1",
        "stage": "S5",
        "tasks": list(TASKS),
        "task_split": "test",
        "j_ref_source": "data/s2/labels_manifest.json (billed S2 baseline anchors)",
        "backends": list(BACKENDS),
        "methods": list(METHODS),
        "repeats": [dict(item) for item in REPEATS],
        "k_support": K_SUPPORT,
        "population": POPULATION,
        "evals": EVALS,
        "engine_steps": ENGINE_STEPS,
        "marks": list(MARKS),
        "init_rule": {
            "shared": INIT_EXPLORE,
            "SOBOL_INIT": "pool order",
            "COND_SUPERVISED_INIT": "9 lowest model-predicted means",
            "COND_FOMAML_INIT": "9 lowest predicted means after 10 SGD steps on the valid support set",
        },
        "de": {"variant": "DE/rand/1/bin", "F": DE_F, "CR": DE_CR, "population": POPULATION},
        "pso": {"w": PSO_W, "c1": PSO_C1, "c2": PSO_C2, "vmax": PSO_VMAX, "swarm": POPULATION},
        "pool_size": POOL_SIZE,
        "budget": BUDGET,
        "failure_rule": "charged, recorded as NULL, excluded from the fitness of the engine",
    }


def _unit(active: dict, names: list[str], bounds: dict) -> list[float]:
    out = []
    for name in names:
        lower = float(bounds[name]["lower"])
        upper = float(bounds[name]["upper"])
        out.append((float(active[name]) - lower) / (upper - lower))
    return out


def _from_unit(u, names: list[str], bounds: dict, design_index: int = -2) -> dict:
    import numpy as np

    active = {}
    for i, name in enumerate(names):
        lower = float(bounds[name]["lower"])
        upper = float(bounds[name]["upper"])
        value = lower + (upper - lower) * float(min(max(float(u[i]), 0.0), 1.0))
        active[name] = value
    return {
        "design_index": design_index,
        "active": active,
        "x5": [active[name] for name in names],
        "design_id": _design_id(names, active),
    }


def plan_trials(tasks: list[str] | None = None, methods: list[str] | None = None,
                backends: list[str] | None = None, repeats: int = 0) -> list[dict]:
    from . import common

    family = json.loads(common.TASK_FAMILY_PATH.read_text(encoding="utf-8"))
    by_id = {task["task_id"]: task for task in family["tasks"]}
    chosen = list(tasks or TASKS)
    for task_id in chosen:
        if task_id not in by_id:
            raise SystemExit("unknown task %r" % task_id)
        if by_id[task_id]["split"] != "test":
            raise SystemExit("S5 must run on test-split tasks, %r is %r" % (task_id, by_id[task_id]["split"]))
    manifest = json.loads((common.RUN_DIR / "data" / "s2" / "labels_manifest.json").read_text(encoding="utf-8"))
    per_task = manifest["per_task"]
    plan = []
    for task_id in chosen:
        j_ref = per_task[task_id]["j_ref"]
        for backend in (backends or BACKENDS):
            for method in (methods or METHODS):
                for item in (REPEATS[:repeats] if repeats else REPEATS):
                    trial_id = "%s__%s__%s__m%d__e%d" % (
                        task_id, backend, method, item["model_seed"], item["env_seed"])
                    plan.append({
                        "trial_id": trial_id,
                        "phase": PHASE,
                        "task_id": task_id,
                        "task": by_id[task_id],
                        "backend": backend,
                        "method": method,
                        "arm": "%s|%s" % (backend, method),
                        "repeat": item["repeat"],
                        "seed": item["model_seed"],
                        "env_seed": item["env_seed"],
                        "pool_seed": item["env_seed"],
                        "support_seed": item["env_seed"] + 1,
                        "k_support": K_SUPPORT,
                        "population": POPULATION,
                        "evals": EVALS,
                        "marks": list(MARKS),
                        "j_ref": float(j_ref),
                    })
    return plan


def run_trial(spec: dict, tmp_dir: pathlib.Path) -> dict:
    _worker_env(tmp_dir)
    from . import common

    common.apply_phase(PHASE)
    repo_root = str(common.REPO_ROOT)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    import numpy as np

    task = dict(spec["task"])
    task.setdefault("q", float(task["dynamic_pressure_pa"]))
    task.setdefault("lift_fraction", float(task["lift_fraction_of_base"]))
    task.setdefault("altitude", float(task["altitude_m"]))
    backend_name = str(spec.get("backend", "DE"))
    method = str(spec.get("method", "SOBOL_INIT"))
    if backend_name not in BACKENDS:
        raise SystemExit("unknown backend %r" % backend_name)
    if method not in METHODS:
        raise SystemExit("unknown method %r" % method)
    bounds = common.load_design_bounds()
    names = list(bounds)
    pool_seed = int(spec.get("pool_seed", 20261125))
    support_seed = int(spec.get("support_seed", 20261126))
    k_support = int(spec.get("k_support", K_SUPPORT))
    population = int(spec.get("population", POPULATION))
    evals = int(spec.get("evals", EVALS))
    marks = tuple(int(m) for m in spec.get("marks", MARKS))
    pool = build_pool(names, bounds, seed=pool_seed)
    support = build_support(names, bounds, k=k_support, seed=support_seed)
    backend, solve_state = _build_backend(task, names)
    j_ref = float(spec["j_ref"])

    out_path = pathlib.Path(spec["records_path"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sequence: list[dict] = []
    statuses = {status: 0 for status in STATUSES}
    inner_total = 0
    solve_hits = 0
    started = time.perf_counter()

    def evaluate_design(design: dict, label: str, extra: dict | None = None) -> dict:
        nonlocal inner_total, solve_hits
        x12 = _full_design(names, design["active"], bounds)
        before = backend.solve_count
        solve_state["used"] = 0
        try:
            raw = backend.evaluate(x12, purpose=PHASE)
        except Exception as exc:  # the backend normally reports a status instead
            raw = {
                "status": "ERROR",
                "diagnostics": ["%s: %s" % (type(exc).__name__, str(exc)[:400])],
                "objective": None,
                "cached": False,
                "wall_seconds": 0.0,
            }
        inner = int(backend.solve_count - before)
        inner_total += inner
        diagnostics = [str(item) for item in (raw.get("diagnostics") or [])]
        budget_hit = any("solve budget" in item for item in diagnostics)
        solve_hits += 1 if budget_hit else 0
        status = str(raw.get("status", "ERROR"))
        statuses[status] = statuses.get(status, 0) + 1
        cdi = raw.get("objective")
        record = {
            "step": len(sequence),
            "phase": label,
            "backend": backend_name,
            "method": method,
            "design_id": design["design_id"],
            "design_index": design["design_index"],
            "active": {n: float(design["active"][n]) for n in names},
            "status": status,
            "cdi": float(cdi) if cdi is not None else None,
            "inner_solves": inner,
            "cached": bool(raw.get("cached", False)),
            "wall_seconds": float(raw.get("wall_seconds", 0.0) or 0.0),
            "alpha_deg": raw.get("alpha_deg"),
            "lift_residual": raw.get("lift_residual"),
            "solve_budget_hit": budget_hit,
            "diagnostics": diagnostics[:3],
        }
        if extra:
            record.update(extra)
        sequence.append(record)
        with out_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
        return record

    def fitness(record: dict) -> float:
        cdi = record.get("cdi")
        if record.get("status") == "VALID" and cdi is not None and math.isfinite(float(cdi)) and float(cdi) > 0:
            return float(cdi)
        return float("inf")

    # ---- shared K-support + 12-member initial population -------------------
    for design in support:
        evaluate_design(design, "support")
    predicted = None
    if method in LEARNING_METHODS:
        model, conditional = _load_model(
            "COND_SUPERVISED_KSHOT_BO" if not LEARNING_METHODS[method][1] else "COND_FOMAML_KSHOT_BO",
            spec["seed"],
        )
        adapted = model
        if LEARNING_METHODS[method][1]:
            valid_support = [r for r in sequence if r["phase"] == "support" and r["status"] == "VALID"]
            if valid_support:
                by_id = {d["design_id"]: d for d in support}
                adapted = _adapt(
                    model, task, [by_id[r["design_id"]] for r in valid_support],
                    [float(r["cdi"]) for r in valid_support], j_ref, bounds, names, conditional,
                )
        predicted = _predict(adapted, task, pool, bounds, names, conditional)

    used: set[int] = set()
    checks = []
    for i in range(INIT_EXPLORE):
        used.add(i)
        checks.append(pool[i])
    if predicted is None:
        for i in range(INIT_EXPLORE, INIT_EXPLORE + (population - INIT_EXPLORE)):
            used.add(i)
            checks.append(pool[i])
    else:
        order = np.argsort(predicted)
        picked = 0
        for idx in order.tolist():
            if idx in used:
                continue
            used.add(idx)
            checks.append(pool[idx])
            picked += 1
            if picked >= population - INIT_EXPLORE:
                break
    X = np.asarray([_unit(d["active"], names, bounds) for d in checks], dtype="float64")
    fit = np.empty(population, dtype="float64")
    for i, design in enumerate(checks):
        record = evaluate_design(design, "init", {
            "population_index": i,
            "selector": "pool-order" if predicted is None else ("sobol-order" if i < INIT_EXPLORE else "model-predicted"),
        })
        fit[i] = fitness(record)

    rng = np.random.default_rng(pool_seed * 7 + 20261125)
    dimension = len(names)
    best_fit = float(np.min(fit))
    best_design = None
    for i, value in enumerate(fit):
        if value < math.inf:
            best_design = checks[i]["design_id"]
            break
    charged = len(sequence)
    iteration = 0
    if backend_name == "DE":
        while charged < evals:
            for i in range(population):
                if charged >= evals:
                    break
                others = [j for j in range(population) if j != i]
                r1, r2, r3 = rng.choice(others, 3, replace=False)
                mutant = np.clip(X[r1] + DE_F * (X[r2] - X[r3]), 0.0, 1.0)
                cross = rng.random(dimension) < DE_CR
                cross[int(rng.integers(dimension))] = True
                trial = np.where(cross, mutant, X[i])
                design = _from_unit(trial, names, bounds)
                record = evaluate_design(design, "de", {
                    "generation": iteration + 1, "target_index": i, "selector": "DE/rand/1/bin",
                })
                charged += 1
                value = fitness(record)
                if value < fit[i]:
                    X[i] = trial
                    fit[i] = value
                    if value < best_fit:
                        best_fit = value
                        best_design = design["design_id"]
            iteration += 1
    else:
        velocity = rng.uniform(-PSO_VMAX, PSO_VMAX, size=(population, dimension))
        pbest_x = X.copy()
        pbest_fit = fit.copy()
        gbest = int(np.argmin(pbest_fit))
        while charged < evals:
            for i in range(population):
                if charged >= evals:
                    break
                r1 = rng.random(dimension)
                r2 = rng.random(dimension)
                velocity[i] = (
                    PSO_W * velocity[i]
                    + PSO_C1 * r1 * (pbest_x[i] - X[i])
                    + PSO_C2 * r2 * (pbest_x[gbest] - X[i])
                )
                velocity[i] = np.clip(velocity[i], -PSO_VMAX, PSO_VMAX)
                X[i] = np.clip(X[i] + velocity[i], 0.0, 1.0)
                design = _from_unit(X[i], names, bounds)
                record = evaluate_design(design, "pso", {
                    "iteration": iteration + 1, "particle_index": i, "selector": "PSO",
                })
                charged += 1
                value = fitness(record)
                if value < pbest_fit[i]:
                    pbest_x[i] = X[i].copy()
                    pbest_fit[i] = value
                if pbest_fit[i] < pbest_fit[gbest]:
                    gbest = i
            iteration += 1

    wall = time.perf_counter() - started
    best_at = {}
    for mark in marks:
        if mark > len(sequence):
            continue
        valid = [r for r in sequence[:mark] if r["status"] == "VALID" and r["cdi"]]
        if valid:
            best = min(float(r["cdi"]) for r in valid)
            best_at[str(mark)] = {
                "best_cdi": best,
                "rel_improvement": (j_ref - best) / j_ref,
                "best_design_id": min(valid, key=lambda r: float(r["cdi"]))["design_id"],
            }
        else:
            best_at[str(mark)] = {"best_cdi": None, "rel_improvement": None, "best_design_id": None}
    summary = {
        "schema": "dreal006.s5_trial.v1",
        "phase": PHASE,
        "backend": backend_name,
        "method": method,
        "arm": "%s|%s" % (backend_name, method),
        "evals": evals,
        "population": population,
        "k_support": k_support,
        "pool_seed": pool_seed,
        "support_seed": support_seed,
        "trial_id": spec["trial_id"],
        "task_id": task["task_id"],
        "repeat": spec["repeat"],
        "seed": spec["seed"],
        "env_seed": int(spec.get("env_seed", pool_seed)),
        "j_ref": j_ref,
        "charged": len(sequence),
        "valid": sum(1 for r in sequence if r["status"] == "VALID"),
        "by_status": statuses,
        "inner_solves": inner_total,
        "max_inner_solves_per_eval": max((r["inner_solves"] for r in sequence), default=0),
        "solve_budget_hits": solve_hits,
        "cache_hits": sum(1 for r in sequence if r["cached"]),
        "wall_seconds": round(wall, 3),
        "iterations": iteration,
        "init_ids": [d["design_id"] for d in checks],
        "support_ids": [d["design_id"] for d in support],
        "order": [r["design_id"] for r in sequence],
        "best_at": best_at,
        "final_best": best_at.get(str(max(marks)), {}),
    }
    pathlib.Path(spec["summary_path"]).write_text(
        json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return summary


def _paths(trial: dict) -> tuple[pathlib.Path, pathlib.Path]:
    from . import common

    trials_dir = common.DATA_DIR / "trials"
    return (
        trials_dir / (trial["trial_id"] + ".jsonl"),
        trials_dir / (trial["trial_id"] + ".summary.json"),
    )


def aggregate(summaries: list[dict]) -> dict:
    from . import common

    counters = {
        "evaluation_attempts_charged": 0,
        "fresh_evaluator_attempts": 0,
        "vlm_inner_solves_actual": 0,
        "cache_hits": 0,
    }
    by_status: dict[str, int] = {}
    unique_labels: set[tuple[str, str]] = set()
    by_arm: dict[str, list[dict]] = {}
    per_trial = []
    for summary in summaries:
        counters["evaluation_attempts_charged"] += int(summary["charged"])
        counters["fresh_evaluator_attempts"] += int(summary["charged"])
        counters["vlm_inner_solves_actual"] += int(summary["inner_solves"])
        counters["cache_hits"] += int(summary["cache_hits"])
        for status, n in summary["by_status"].items():
            by_status[status] = by_status.get(status, 0) + int(n)
        for design_id in summary["order"]:
            unique_labels.add((summary["task_id"], design_id))
        by_arm.setdefault(summary["arm"], []).append(summary)
        per_trial.append({
            "trial_id": summary["trial_id"],
            "task_id": summary["task_id"],
            "backend": summary["backend"],
            "method": summary["method"],
            "seed": summary["seed"],
            "env_seed": summary["env_seed"],
            "charged": summary["charged"],
            "valid": summary["valid"],
            "inner_solves": summary["inner_solves"],
            "wall_seconds": summary["wall_seconds"],
            "best_at": summary["best_at"],
        })
    arm_stats = {}
    for arm, rows in sorted(by_arm.items()):
        arm_marks = {}
        for mark in MARKS:
            values = [r["best_at"].get(str(mark), {}).get("rel_improvement") for r in rows]
            values = [v for v in values if v is not None]
            arm_marks[str(mark)] = {
                "n": len(values),
                "mean_rel_improvement": float(sum(values) / len(values)) if values else None,
                "min_rel_improvement": float(min(values)) if values else None,
                "max_rel_improvement": float(max(values)) if values else None,
            }
        arm_stats[arm] = {"trials": len(rows), "marks": arm_marks}
    charged = counters["evaluation_attempts_charged"]
    smoke_path = common.META_DIR / "s5_smoke_spend.json"
    smoke = 0
    if smoke_path.exists():
        smoke = int(json.loads(smoke_path.read_text(encoding="utf-8")).get("charged", 0))
    return {
        "schema": "dreal006.s5_ledger.v1",
        "phase": PHASE,
        "protocol": protocol(),
        "budget": {"charged": charged, "s5_attempts_cap": BUDGET, "remaining": max(0, BUDGET - charged)},
        "counters": {
            "evaluation_attempts_charged": charged,
            "fresh_evaluator_attempts": counters["fresh_evaluator_attempts"],
            "unique_task_design_labels": len(unique_labels),
            "vlm_inner_solves_actual": counters["vlm_inner_solves_actual"],
            "cache_hits": counters["cache_hits"],
        },
        "by_status": by_status,
        "pre_protocol_smoke_charged": smoke,
        "max_inner_solves_observed": max(
            (int(s.get("max_inner_solves_per_eval", 0)) for s in summaries), default=0),
        "per_arm": arm_stats,
        "per_trial": per_trial,
    }


def _status_payload(planned: int, done: int, charged: int, workers: int) -> dict:
    from . import common

    return {
        "schema": "dreal006.s5_status.v1",
        "phase": PHASE,
        "planned_trials": planned,
        "completed_trials": done,
        "charged": charged,
        "workers": workers,
        "updated_utc": common.utc_now(),
    }


def run_worker(spec_path: str, tmp_dir: str) -> int:
    spec = json.loads(pathlib.Path(spec_path).read_text(encoding="utf-8"))
    summary = run_trial(spec, pathlib.Path(tmp_dir))
    print(json.dumps({
        "trial": summary["trial_id"],
        "charged": summary["charged"],
        "valid": summary["valid"],
        "best": summary["final_best"],
    }, sort_keys=True))
    return 0


def _scheduler(args) -> int:
    from . import common

    common.apply_phase(PHASE)
    common.LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    if common.LOCK_PATH.exists():
        if not args.force_unlock:
            raise SystemExit("run lock present: %s (use --force-unlock if the run is dead)" % common.LOCK_PATH)
        common.LOCK_PATH.unlink()
    lock_fd = os.open(str(common.LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.write(lock_fd, str(os.getpid()).encode())
    os.close(lock_fd)

    tasks = [t for t in (args.tasks.split(",") if args.tasks else TASKS) if t]
    methods = [m for m in (args.methods.split(",") if args.methods else METHODS) if m]
    backends = [b for b in (args.backends.split(",") if args.backends else BACKENDS) if b]
    trials = plan_trials(tasks, methods, backends, args.repeats)
    if args.trial_limit:
        trials = trials[: args.trial_limit]
    plan = {
        "schema": "dreal006.s5_trial_plan.v1",
        "phase": PHASE,
        "created_utc": common.utc_now(),
        "protocol": protocol(),
        "trials": [{k: v for k, v in t.items() if k != "task"} for t in trials],
    }
    plan["plan_sha256"] = common.sha256_text(common.canonical_json(plan))
    common.atomic_write_json(common.MANIFEST_PATH, plan)

    trials_dir = common.DATA_DIR / "trials"
    trials_dir.mkdir(parents=True, exist_ok=True)
    logs_dir = common.DATA_DIR / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = common.RUN_DIR / "tmp" / PHASE
    tmp_dir.mkdir(parents=True, exist_ok=True)

    pending = []
    for trial in trials:
        records_path, summary_path = _paths(trial)
        if summary_path.exists():
            continue
        if records_path.exists():
            records_path.unlink()
        pending.append(trial)
    summaries = []
    for trial in trials:
        _, summary_path = _paths(trial)
        if summary_path.exists():
            summaries.append(json.loads(summary_path.read_text(encoding="utf-8")))
    total_planned = len(trials)
    charged = sum(int(s["charged"]) for s in summaries)
    print("plan %s trials=%d pending=%d already=%d charged=%d"
          % (plan["plan_sha256"][:16], total_planned, len(pending), len(summaries), charged), flush=True)
    common.atomic_write_json(common.STATUS_PATH, _status_payload(total_planned, len(summaries), charged, args.workers))

    running: dict[str, tuple[subprocess.Popen, dict, float]] = {}
    failures = []
    try:
        while pending or running:
            while pending and len(running) < args.workers:
                trial = pending.pop(0)
                records_path, summary_path = _paths(trial)
                spec = dict(trial)
                spec["records_path"] = str(records_path)
                spec["summary_path"] = str(summary_path)
                spec_path = common.RUN_DIR / "tmp" / PHASE / (trial["trial_id"] + ".spec.json")
                spec_path.write_text(json.dumps(spec), encoding="utf-8")
                log_path = logs_dir / (trial["trial_id"] + ".log")
                with log_path.open("w", encoding="utf-8") as log:
                    proc = subprocess.Popen(
                        [sys.executable, "-m", "research.concorde_metaopt.dreal006.s5_evolution",
                         "--worker-spec", str(spec_path), "--worker-tmp", str(tmp_dir)],
                        cwd=str(common.REPO_ROOT), stdin=subprocess.DEVNULL, stdout=log,
                        stderr=subprocess.STDOUT, env=os.environ.copy(),
                    )
                running[trial["trial_id"]] = (proc, trial, time.time())
            time.sleep(2.0)
            for trial_id in list(running):
                proc, trial, _started = running[trial_id]
                if proc.poll() is None:
                    continue
                del running[trial_id]
                _, summary_path = _paths(trial)
                if summary_path.exists():
                    summary = json.loads(summary_path.read_text(encoding="utf-8"))
                    summaries.append(summary)
                    charged += int(summary["charged"])
                    best = summary["final_best"]
                    print("[%d/%d] %s valid=%d/%d inner=%d best_rel=%s wall=%.1fs"
                          % (len(summaries), total_planned, trial_id, summary["valid"], summary["charged"],
                             summary["inner_solves"],
                             ("%.4f" % best["rel_improvement"]) if best.get("rel_improvement") is not None else "NA",
                             summary["wall_seconds"]), flush=True)
                else:
                    failures.append({"trial_id": trial_id, "returncode": proc.returncode})
                    print("[fail] %s rc=%s" % (trial_id, proc.returncode), flush=True)
                common.atomic_write_json(common.STATUS_PATH,
                                         _status_payload(total_planned, len(summaries), charged, args.workers))
        ledger = aggregate(summaries)
        common.atomic_write_json(common.LEDGER_PATH, ledger)
        print(json.dumps(ledger["counters"], indent=1, sort_keys=True), flush=True)
        print("trials=%d failures=%d" % (len(summaries), len(failures)), flush=True)
        if failures:
            print(json.dumps(failures, indent=1), flush=True)
    finally:
        for proc, _, _ in running.values():
            proc.terminate()
        if common.LOCK_PATH.exists():
            common.LOCK_PATH.unlink()
    return 0


def analyze() -> int:
    from . import common

    common.apply_phase(PHASE)
    summaries = [json.loads(p.read_text(encoding="utf-8"))
                 for p in sorted((common.DATA_DIR / "trials").glob("*.summary.json"))]
    if not summaries:
        raise SystemExit("no S5 trial summaries")
    ledger = aggregate(summaries)
    common.atomic_write_json(common.DATA_DIR / "analysis.json", ledger)
    print("%-34s %-7s %s" % ("arm", "trials", " ".join("B=%d" % m for m in MARKS)))
    for arm, stats in ledger["per_arm"].items():
        row = []
        for mark in MARKS:
            value = stats["marks"][str(mark)]["mean_rel_improvement"]
            row.append("%6.3f" % value if value is not None else "    NA")
        print("%-34s %-7d %s" % (arm, stats["trials"], " ".join(row)))
    final_mark = str(max(MARKS))
    print("\npaired deltas vs the same-backend SOBOL_INIT baseline")
    by_key: dict[tuple, dict] = {}
    for summary in summaries:
        by_key[(summary["task_id"], summary["backend"], summary["method"],
                int(summary["seed"]), int(summary["env_seed"]))] = summary
    for backend in BACKENDS:
        if not any(k[1] == backend for k in by_key):
            continue
        for method in METHODS:
            if method == "SOBOL_INIT":
                continue
            deltas = []
            for key, summary in by_key.items():
                if key[1] != backend or key[2] != method:
                    continue
                base = by_key.get((key[0], backend, "SOBOL_INIT", key[3], key[4]))
                if base is None:
                    continue
                a = summary["best_at"].get(final_mark, {}).get("rel_improvement")
                b = base["best_at"].get(final_mark, {}).get("rel_improvement")
                if a is None or b is None:
                    continue
                deltas.append((a - b, key[0]))
            if not deltas:
                continue
            values = [d for d, _ in deltas]
            wins = sum(1 for d in values if d > 1e-12)
            mean = sum(values) / len(values)
            sd = (sum((v - mean) ** 2 for v in values) / max(1, len(values) - 1)) ** 0.5 if len(values) > 1 else 0.0
            print("  %-10s %-24s %+.4f sd %.4f wins %d/%d"
                  % (backend, method, mean, sd, wins, len(values)))
    print("\nper task (%s mean rel improvement)" % final_mark)
    by_task: dict[tuple, list] = {}
    for summary in summaries:
        value = summary["best_at"].get(final_mark, {}).get("rel_improvement")
        if value is None:
            continue
        by_task.setdefault((summary["task_id"], summary["backend"], summary["method"]), []).append(value)
    for (task_id, backend, method), values in sorted(by_task.items()):
        print("%-28s %-5s %-24s %.3f (n=%d)" % (task_id, backend, method, sum(values) / len(values), len(values)))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="S5 DE/PSO extension")
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--trial-limit", type=int, default=0)
    parser.add_argument("--repeats", type=int, default=0, help="0 = the full repeat plan")
    parser.add_argument("--tasks", default="")
    parser.add_argument("--methods", default="")
    parser.add_argument("--backends", default="")
    parser.add_argument("--force-unlock", action="store_true")
    parser.add_argument("--analyze", action="store_true")
    parser.add_argument("--worker-spec", default="")
    parser.add_argument("--worker-tmp", default="")
    args = parser.parse_args(argv)
    if args.worker_spec:
        from . import common
        return run_worker(args.worker_spec, args.worker_tmp or str(common.RUN_DIR / "tmp" / PHASE))
    if args.analyze:
        return analyze()
    return _scheduler(args)


if __name__ == "__main__":
    raise SystemExit(main())
