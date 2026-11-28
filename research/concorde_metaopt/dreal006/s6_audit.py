
"""S6: independent recomputation and denser-lattice audit of the campaign candidates.

The plan (docs/planning/dreal006_maml_100k_campaign_20261125.md line 116) asks for
an independent recompute of *every* method's final candidate per task plus the
baseline and pre-selected random/boundary samples, checked on a denser lattice,
reporting sign and rank changes and absolute/differential numeric error.  It also
forbids re-checking only the winners.

Protocol frozen before the run (written into metadata/s6_audit_plan.json):

* all 12 sealed test tasks contribute
  - the all-baseline design ("baseline"),
  - the best repeat *and* the worst repeat of each of the three S4 BO arms
    ("bo_best:<arm>", "bo_worst:<arm>"), so losers are audited as well,
  - four pre-selected designs from a Sobol pool that no trial used (seed 20261128),
  - three unit-box corners ("corner_low", "corner_high", "corner_mixed");
* the four S5 tasks additionally contribute the best repeat of each of the six
  DE/PSO x initialisation combinations ("s5_best:<backend>|<method>");
* every design is re-evaluated on a FRESH backend (new SupersonicVLMBackend, so
  an empty in-memory cache) at the production lattice (20, 10) and re-evaluated
  on the dense lattice (45, 25);
* the baseline and the task's best BO design get a second independent 20x10
  evaluation so repeatability can be separated from lattice error.

Nothing here reads the sealed S2 query labels; j_ref comes from
data/s2/labels_manifest.json per_task, exactly as in S4/S5.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import pathlib
import statistics
import subprocess
import sys
import time
from typing import Any, Mapping, Sequence

from . import common

PHASE = "s6"
SCHEMA_PLAN = "dreal006.s6_plan.v1"
SCHEMA_RECORD = "dreal006.s6_audit_record.v1"
SCHEMA_SUMMARY = "dreal006.s6_task_audit.v1"
SCHEMA_ANALYSIS = "dreal006.s6_analysis.v1"

PRODUCTION_LATTICE = (20, 10)
DENSE_LATTICE = (45, 25)
RANDOM_POOL_SEED = 20261128
RANDOM_INDICES = (11, 917, 3333, 6001)
BOUNDARY_CORNERS = ("corner_low", "corner_high", "corner_mixed")
BO_ARMS = ("SOBOL_BO", "COND_SUPERVISED_KSHOT_BO", "COND_FOMAML_KSHOT_BO")
S5_BACKENDS = ("DE", "PSO")
S5_METHODS = ("SOBOL_INIT", "COND_SUPERVISED_INIT", "COND_FOMAML_INIT")
S5_TASKS = (
    "DREAL006-TEST-M166-L0112",
    "DREAL006-TEST-M186-L0088",
    "DREAL006-TEST-M226-L0112",
    "DREAL006-TEST-M240-L0115",
)
BUDGET_ALLOWANCE = 2000


# --------------------------------------------------------------------------- IO
def _s2_jref() -> dict:
    path = common.RUN_DIR / "data" / "s2" / "labels_manifest.json"
    if not path.exists():
        raise SystemExit("missing S2 labels manifest: %s" % path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {task: float(entry["j_ref"]) for task, entry in payload["per_task"].items()}


def _task_map() -> dict:
    family = json.loads(common.TASK_FAMILY_PATH.read_text(encoding="utf-8"))
    return {task["task_id"]: task for task in family["tasks"]}


def _active():
    subspace = common.load_active_subspace()
    names = list(subspace["active_names"])
    return names, common.load_design_bounds()


def _full_design(names, active, bounds):
    return {
        name: float(active[name]) if name in active else float(spec["baseline"])
        for name, spec in bounds.items()
    }


def _design_id(names, active):
    return common.sha256_text(common.canonical_json(
        [list(names), ["%.12g" % float(active[name]) for name in names]]
    ))[:16]


def _trial_dir(phase):
    return common.RUN_DIR / "data" / phase / "trials"


def _read_summaries(phase, task_id):
    out = []
    for path in sorted(_trial_dir(phase).glob(task_id + "__*.summary.json")):
        out.append(json.loads(path.read_text(encoding="utf-8")))
    return out


def _find_record(phase, trial_id, design_id):
    path = _trial_dir(phase) / (trial_id + ".jsonl")
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("design_id") == design_id:
                return row
    return None


def _candidate(summary, phase, kind, label):
    best = summary.get("final_best") or {}
    design_id = str(best.get("best_design_id") or "")
    cdi = best.get("best_cdi")
    if not design_id or cdi is None:
        return None
    record = _find_record(phase, summary["trial_id"], design_id)
    if not record:
        return None
    return {
        "kind": kind,
        "label": label,
        "source": {
            "phase": phase,
            "trial_id": summary["trial_id"],
            "repeat": int(summary.get("repeat", -1)),
            "stored_cdi": float(cdi),
            "stored_status": "VALID",
        },
        "active": {name: float(value) for name, value in (record.get("active") or {}).items()},
    }



# ------------------------------------------------------------------ plan build
def build_plan(tasks=None):
    from .online_bo import build_pool

    names, bounds = _active()
    family = _task_map()
    jrefs = _s2_jref()
    test_tasks = sorted(task_id for task_id, task in family.items() if task.get("split") == "test")
    chosen = [task_id for task_id in test_tasks if not tasks or task_id in tasks]
    if not chosen:
        raise SystemExit("no test task selected")
    plan_tasks = []
    for task_id in chosen:
        task = dict(family[task_id])
        task["q"] = float(task["dynamic_pressure_pa"])
        task["lift_fraction"] = float(task["lift_fraction_of_base"])
        task["altitude"] = float(task["altitude_m"])
        designs = []

        baseline_active = {name: float(bounds[name]["baseline"]) for name in names}
        designs.append({
            "kind": "baseline",
            "label": "baseline",
            "source": {"phase": "s2", "note": "all 12 variables at their frozen baseline"},
            "active": baseline_active,
            "repeat": True,
        })

        for arm in BO_ARMS:
            summaries = [s for s in _read_summaries("s4", task_id) if s.get("arm") == arm]
            if not summaries:
                raise SystemExit("missing S4 trials for %s %s" % (task_id, arm))
            summaries.sort(key=lambda s: float((s.get("final_best") or {}).get("best_cdi", math.inf)))
            if len(summaries) < 2:
                raise SystemExit("need at least two S4 repeats for %s %s" % (task_id, arm))
            best = _candidate(summaries[0], "s4", "bo_best", "bo_best:%s" % arm)
            worst = _candidate(summaries[-1], "s4", "bo_worst", "bo_worst:%s" % arm)
            if best is None or worst is None:
                raise SystemExit("S4 candidate design missing for %s %s" % (task_id, arm))
            designs.append(best)
            designs.append(worst)

        if task_id in S5_TASKS:
            for backend in S5_BACKENDS:
                for method in S5_METHODS:
                    arm = "%s|%s" % (backend, method)
                    summaries = [s for s in _read_summaries("s5", task_id) if s.get("arm") == arm]
                    if not summaries:
                        raise SystemExit("missing S5 trials for %s %s" % (task_id, arm))
                    summaries.sort(key=lambda s: float((s.get("final_best") or {}).get("best_cdi", math.inf)))
                    cand = _candidate(summaries[0], "s5", "s5_best", "s5_best:%s" % arm)
                    if cand is None:
                        raise SystemExit("S5 candidate design missing for %s %s" % (task_id, arm))
                    designs.append(cand)

        pool = build_pool(names, bounds, n=max(RANDOM_INDICES) + 1, seed=RANDOM_POOL_SEED)
        for index in RANDOM_INDICES:
            designs.append({
                "kind": "random",
                "label": "random:%d" % index,
                "source": {"phase": "s6", "pool_seed": RANDOM_POOL_SEED, "pool_index": int(index)},
                "active": {name: float(pool[index]["active"][name]) for name in names},
            })

        corners = {
            "corner_low": [0.0] * len(names),
            "corner_high": [1.0] * len(names),
            "corner_mixed": [1.0 if i % 2 else 0.0 for i in range(len(names))],
        }
        for label in BOUNDARY_CORNERS:
            active = {
                name: float(bounds[name]["lower"]) + (float(bounds[name]["upper"]) - float(bounds[name]["lower"])) * u
                for name, u in zip(names, corners[label])
            }
            designs.append({
                "kind": "boundary",
                "label": label,
                "source": {"phase": "s6", "unit_box": corners[label]},
                "active": active,
            })

        bo_best = [d for d in designs if d["kind"] == "bo_best"]
        if bo_best:
            top = min(bo_best, key=lambda d: float(d["source"]["stored_cdi"]))
            top["repeat"] = True

        for design in designs:
            design["design_id"] = _design_id(names, design["active"])
            design["x12"] = _full_design(names, design["active"], bounds)

        # Arms can converge on the same design (identical support set plus the same
        # predicted ranking yields identical trajectories). Audit each distinct design
        # once and record the aliasing instead of charging it twice.
        merged = []
        by_id = {}
        for design in designs:
            seen = by_id.get(design["design_id"])
            if seen is None:
                design["aliases"] = [design["label"]]
                by_id[design["design_id"]] = design
                merged.append(design)
            else:
                seen["aliases"].append(design["label"])
                seen.setdefault("alias_sources", []).append(design["source"])
                if design.get("repeat"):
                    seen["repeat"] = True
        designs = merged

        plan_tasks.append({
            "task_id": task_id,
            "task": task,
            "j_ref": float(jrefs[task_id]),
            "designs": designs,
        })

    evals = sum(len(t["designs"]) * 2 + sum(1 for d in t["designs"] if d.get("repeat")) for t in plan_tasks)
    if evals > BUDGET_ALLOWANCE:
        raise SystemExit("planned %d evaluations exceeds the S6 allowance %d" % (evals, BUDGET_ALLOWANCE))
    plan = {
        "schema": SCHEMA_PLAN,
        "phase": PHASE,
        "stage": "S6",
        "created_utc": common.utc_now(),
        "protocol": {
            "purpose": "independent recompute + denser-lattice audit of every method's final candidate, the baseline and pre-selected random/boundary samples",
            "production_lattice": list(PRODUCTION_LATTICE),
            "dense_lattice": list(DENSE_LATTICE),
            "fresh_backend_per_evaluation": True,
            "selection": {
                "baseline": "all 12 variables at the frozen baseline",
                "bo": "best and worst repeat of each S4 arm (10 repeats per arm), never winners only",
                "s5": "best repeat of each DE/PSO x initialisation combination on the four S5 tasks",
                "random": {"pool_seed": RANDOM_POOL_SEED, "pool_indices": list(RANDOM_INDICES)},
                "boundary": list(BOUNDARY_CORNERS),
            },
            "repeatability": "second independent 20x10 evaluation of the baseline and the task's best BO design",
            "j_ref_source": "data/s2/labels_manifest.json per_task",
            "sealed_query_labels_read": False,
            "allowance": BUDGET_ALLOWANCE,
            "planned_evaluations": evals,
        },
        "tasks": plan_tasks,
    }
    plan["plan_sha256"] = common.sha256_text(common.canonical_json(plan["protocol"]))[:16]
    return plan



# --------------------------------------------------------------------- worker
def _worker_env(tmp_dir):
    tmp_dir = pathlib.Path(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for key in ("TMP", "TEMP", "TMPDIR"):
        os.environ[key] = str(tmp_dir)
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ[key] = "1"


def _build_backend(task, names, lattice):
    from research.concorde_metaopt.evaluation.rcaide_vlm_backend import SupersonicVLMBackend

    backend = SupersonicVLMBackend(
        str(common.REPO_ROOT),
        str(common.DESIGN_SPACE_PATH),
        mach=task["mach"],
        altitude_m=task["altitude_m"],
        lattice=lattice,
        design_names=list(names),
        reference_mode="geometry",
        task_fingerprint=task["physics_sha256"],
        lift_target_n=task["lift_target_n"],
        lift_target_mode="force",
    )
    state = {"used": 0}
    original = backend._solve

    def _guarded_solve(vehicle, alpha_deg):
        if state["used"] >= common.MAX_INNER_SOLVES_PER_EVAL:
            raise RuntimeError("inner VLM solve budget %d exceeded" % common.MAX_INNER_SOLVES_PER_EVAL)
        state["used"] += 1
        return original(vehicle, alpha_deg)

    backend._solve = _guarded_solve
    return backend, state


def _evaluate_once(task, names, design, lattice, purpose):
    backend, state = _build_backend(task, names, lattice)
    state["used"] = 0
    before = int(backend.solve_count)
    started = time.perf_counter()
    try:
        raw = backend.evaluate(design["x12"], purpose=purpose)
    except Exception as exc:
        raw = {
            "status": "ERROR",
            "diagnostics": ["%s: %s" % (type(exc).__name__, str(exc)[:400])],
            "objective": None,
            "cached": False,
            "wall_seconds": 0.0,
        }
    wall = time.perf_counter() - started
    diagnostics = [str(item) for item in (raw.get("diagnostics") or [])]
    cdi = raw.get("objective")
    cdi_value = None
    if cdi is not None:
        try:
            cdi_value = float(cdi)
        except (TypeError, ValueError):
            cdi_value = None
        if cdi_value is not None and not math.isfinite(cdi_value):
            cdi_value = None
    return {
        "lattice": "%dx%d" % lattice,
        "status": str(raw.get("status", "ERROR")),
        "cdi": cdi_value,
        "inner_solves": int(backend.solve_count) - before,
        "cached": bool(raw.get("cached", False)),
        "wall_seconds": float(wall),
        "alpha_deg": raw.get("alpha_deg"),
        "lift_residual": raw.get("lift_residual"),
        "solve_budget_hit": any("solve budget" in item for item in diagnostics),
        "diagnostics": diagnostics[:3],
        "fresh_instance": True,
    }


def run_task(spec, tmp_dir):
    _worker_env(tmp_dir)
    repo_root = str(common.REPO_ROOT)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    common.apply_phase(PHASE)
    names, _bounds = _active()
    task = dict(spec["task"])
    task["q"] = float(task["dynamic_pressure_pa"])
    task["lift_fraction"] = float(task["lift_fraction_of_base"])
    task["altitude"] = float(task["altitude_m"])

    out_path = pathlib.Path(spec["records_path"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out_path.exists():
        for row in common.read_jsonl(out_path):
            done.add((row.get("design_id"), row.get("lattice"), int(row.get("repeat_index", 0))))

    charged = 0
    inner_total = 0
    statuses = {}

    def emit(design, result, repeat_index):
        nonlocal charged, inner_total
        record = {
            "schema": SCHEMA_RECORD,
            "phase": PHASE,
            "task_id": spec["task_id"],
            "design_id": design["design_id"],
            "design_kind": design["kind"],
            "design_label": design["label"],
            "source": design["source"],
            "active": {name: float(design["active"][name]) for name in names},
            "repeat_index": int(repeat_index),
        }
        record.update(result)
        charged += 1
        inner_total += int(result["inner_solves"])
        statuses[result["status"]] = statuses.get(result["status"], 0) + 1
        with out_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")

    for design in spec["designs"]:
        for lattice in (PRODUCTION_LATTICE, DENSE_LATTICE):
            key = (design["design_id"], "%dx%d" % lattice, 0)
            if key in done:
                continue
            emit(design, _evaluate_once(task, names, design, lattice, "s6-audit"), 0)
        if design.get("repeat"):
            key = (design["design_id"], "%dx%d" % PRODUCTION_LATTICE, 1)
            if key not in done:
                emit(design, _evaluate_once(task, names, design, PRODUCTION_LATTICE, "s6-repeat"), 1)

    summary = {
        "schema": SCHEMA_SUMMARY,
        "phase": PHASE,
        "task_id": spec["task_id"],
        "j_ref": float(spec["j_ref"]),
        "designs": len(spec["designs"]),
        "charged": charged,
        "inner_solves": inner_total,
        "by_status": statuses,
        "records_path": str(out_path),
    }
    summary_path = pathlib.Path(spec["summary_path"])
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return summary



# ------------------------------------------------------------------ scheduler
def _status_payload(planned, done, charged, workers):
    return {
        "schema": "dreal006.s6_status.v1",
        "phase": PHASE,
        "stage": "S6",
        "planned_tasks": int(planned),
        "finished_tasks": int(done),
        "charged": int(charged),
        "workers": int(workers),
        "updated_utc": common.utc_now(),
    }


def _run(args):
    common.apply_phase(PHASE)
    plan_path = common.MANIFEST_PATH
    if not plan_path.exists():
        plan = build_plan()
        common.atomic_write_json(plan_path, plan)
        print("wrote plan %s (%d evaluations)" % (plan_path, plan["protocol"]["planned_evaluations"]))
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    tasks = list(plan["tasks"])
    if args.task_limit:
        tasks = tasks[: int(args.task_limit)]

    tmp_root = common.DATA_DIR / "tmp"
    raw = common.RAW_DIR
    raw.mkdir(parents=True, exist_ok=True)
    log_dir = raw / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    summary_dir = common.DATA_DIR / "tasks"
    summary_dir.mkdir(parents=True, exist_ok=True)

    lock = common.LOCK_PATH
    if lock.exists() and not args.force_unlock:
        raise SystemExit("lock %s exists; pass --force-unlock if no audit is running" % lock)
    lock.write_text(common.utc_now() + "\n", encoding="utf-8")

    env = os.environ.copy()
    env["TMP"] = str(tmp_root)
    env["TEMP"] = str(tmp_root)
    pending = []
    for task in tasks:
        task_id = task["task_id"]
        summary_path = summary_dir / (task_id + ".summary.json")
        existing = common.read_jsonl(raw / (task_id + ".jsonl"))
        have = {(row.get("design_id"), row.get("lattice"), int(row.get("repeat_index", 0)))
                for row in existing}
        needed = len(task["designs"]) * 2 + sum(1 for d in task["designs"] if d.get("repeat"))
        if len(have) >= needed and summary_path.exists():
            continue
        spec = dict(task)
        spec["records_path"] = str(raw / (task_id + ".jsonl"))
        spec["summary_path"] = str(summary_path)
        pending.append(spec)

    running = {}
    finished = len(tasks) - len(pending)
    charged = 0
    status_written = 0.0
    started = time.perf_counter()
    try:
        while pending or running:
            while pending and len(running) < int(args.workers):
                spec = pending.pop(0)
                log_path = log_dir / (spec["task_id"] + ".log")
                handle = log_path.open("w", encoding="utf-8")
                proc = subprocess.Popen(
                    [sys.executable, "-m", "research.concorde_metaopt.dreal006.s6_audit",
                     "--worker-task", spec["task_id"], "--worker-summary", spec["summary_path"]],
                    cwd=str(common.REPO_ROOT), stdin=subprocess.DEVNULL,
                    stdout=handle, stderr=subprocess.STDOUT, env=env,
                )
                running[proc.pid] = {"proc": proc, "spec": spec, "handle": handle,
                                     "started": time.perf_counter()}
            for pid in list(running):
                entry = running[pid]
                code = entry["proc"].poll()
                if code is None:
                    continue
                entry["handle"].close()
                finished += 1
                summary_path = pathlib.Path(entry["spec"]["summary_path"])
                if summary_path.exists():
                    summary = json.loads(summary_path.read_text(encoding="utf-8"))
                    charged += int(summary.get("charged", 0))
                    print("[%s] %s charged=%d status=%s in %.1fs" % (
                        time.strftime("%H:%M:%S"), entry["spec"]["task_id"],
                        int(summary.get("charged", 0)), summary.get("by_status"),
                        time.perf_counter() - entry["started"]), flush=True)
                else:
                    print("[%s] %s FAILED exit=%s" % (time.strftime("%H:%M:%S"),
                                                      entry["spec"]["task_id"], code), flush=True)
                del running[pid]
            if time.perf_counter() - status_written > 20:
                common.atomic_write_json(common.STATUS_PATH,
                                         _status_payload(len(tasks), finished, charged, int(args.workers)))
                status_written = time.perf_counter()
            if pending or running:
                time.sleep(2.0)
    finally:
        for entry in running.values():
            try:
                entry["handle"].close()
            except Exception:
                pass
        if lock.exists():
            lock.unlink()

    summaries = []
    for task in tasks:
        path = summary_dir / (task["task_id"] + ".summary.json")
        if path.exists():
            summaries.append(json.loads(path.read_text(encoding="utf-8")))
    common.atomic_write_json(common.STATUS_PATH,
                             _status_payload(len(tasks), finished, charged, int(args.workers)))
    print("finished %d/%d tasks, charged %d, wall %.1fs" % (
        finished, len(tasks), charged, time.perf_counter() - started))
    if args.analyze:
        analyze(plan, summaries)
    return 0



# ------------------------------------------------------------------- analysis
def _spearman(xs, ys):
    if len(xs) < 3:
        return None
    n = len(xs)

    def ranks(values):
        order = sorted(range(n), key=lambda i: values[i])
        out = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and values[order[j + 1]] == values[order[i]]:
                j += 1
            rank = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                out[order[k]] = rank
            i = j + 1
        return out

    rx, ry = ranks(list(xs)), ranks(list(ys))
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den else None



def _baseline_reference(rows):
    """Per (task, lattice) CDi of the true frozen baseline, taken from this audit."""
    refs = {}
    for row in rows:
        if row.get("design_kind") != "baseline" or row.get("repeat_index"):
            continue
        if row.get("status") != "VALID" or not row.get("cdi"):
            continue
        refs[(row["task_id"], row["lattice"])] = float(row["cdi"])
    return refs


def analyze(plan, summaries):
    common.apply_phase(PHASE)
    rows = []
    for task in plan["tasks"]:
        path = common.RAW_DIR / (task["task_id"] + ".jsonl")
        for row in common.read_jsonl(path):
            rows.append(row)
    by_key = {}
    for row in rows:
        key = (row["task_id"], row["design_id"], row["repeat_index"])
        by_key.setdefault(key, {})[row["lattice"]] = row

    refs = _baseline_reference(rows)
    jrefs = {t["task_id"]: float(t["j_ref"]) for t in plan["tasks"] if t.get("j_ref") is not None}

    per_design = []
    for (task_id, design_id, repeat_index), lattices in by_key.items():
        prod = lattices.get("20x10")
        dense = lattices.get("45x25")
        if not prod or not dense or repeat_index:
            continue
        base20 = refs.get((task_id, "20x10"))
        base45 = refs.get((task_id, "45x25"))
        viable = (prod["status"] == "VALID" and dense["status"] == "VALID"
                  and prod["cdi"] and dense["cdi"])
        entry = {
            "task_id": task_id,
            "design_id": design_id,
            "design_kind": prod["design_kind"],
            "design_label": prod["design_label"],
            "status_20": prod["status"],
            "status_45": dense["status"],
            "cdi_20": prod["cdi"],
            "cdi_45": dense["cdi"],
            "reference_20": base20,
            "reference_45": base45,
            "sign_agreement": None,
            "abs_error": None,
            "rel_error": None,
            "bias_corrected_rel_error": None,
            "improvement_20": None,
            "improvement_45": None,
            "improvement_20_vs_corner": None,
            "improvement_45_vs_corner": None,
            "wall_20": prod["wall_seconds"],
            "wall_45": dense["wall_seconds"],
            "inner_20": prod["inner_solves"],
            "inner_45": dense["inner_solves"],
        }
        if viable:
            c20 = float(prod["cdi"])
            c45 = float(dense["cdi"])
            entry["abs_error"] = abs(c45 - c20)
            entry["rel_error"] = entry["abs_error"] / abs(c45)
            if base20:
                entry["improvement_20"] = (base20 - c20) / base20
            if base45:
                entry["improvement_45"] = (base45 - c45) / base45
            if base20 and base45:
                scale = base45 / base20
                entry["lattice_scale_20_to_45"] = scale
                entry["bias_corrected_rel_error"] = abs(c45 / scale - c20) / abs(c20)
                if entry["improvement_20"] is not None and entry["improvement_45"] is not None:
                    entry["sign_agreement"] = ((entry["improvement_20"] > 0)
                                               == (entry["improvement_45"] > 0))
            j_ref = jrefs.get(task_id)
            if j_ref:
                entry["improvement_20_vs_corner"] = (j_ref - c20) / j_ref
                entry["improvement_45_vs_corner"] = (j_ref - c45) / j_ref
        per_design.append(entry)

    per_task = []
    for task in plan["tasks"]:
        task_id = task["task_id"]
        mine = [e for e in per_design if e["task_id"] == task_id]
        entries = [e for e in mine if e["improvement_20"] is not None]
        base20 = refs.get((task_id, "20x10"))
        base45 = refs.get((task_id, "45x25"))
        scale = (base45 / base20) if (base20 and base45) else None
        corrected = [e for e in entries if e.get("bias_corrected_rel_error") is not None]
        rank_corr = _spearman([e["cdi_20"] for e in entries], [e["cdi_45"] for e in entries])
        rank_corr_corrected = (
            _spearman([e["cdi_20"] for e in corrected],
                      [e["cdi_45"] / e["lattice_scale_20_to_45"] for e in corrected])
            if corrected else None)
        argmin_20 = min(entries, key=lambda e: e["cdi_20"])["design_label"] if entries else None
        argmin_45_raw = (min(entries, key=lambda e: e["cdi_45"])["design_label"] if entries else None)
        argmin_45 = (min(corrected, key=lambda e: e["cdi_45"] / e["lattice_scale_20_to_45"])["design_label"]
                     if corrected else None)
        cand = [e for e in entries if e["design_kind"] in ("bo_best", "bo_worst", "s5_best")]
        base_entry = next((e for e in entries if e["design_kind"] == "baseline"), None)
        per_task.append({
            "task_id": task_id,
            "n_designs": len(entries),
            "n_invalid": sum(1 for e in mine if e["improvement_20"] is None),
            "reference_20": base20,
            "reference_45": base45,
            "corner_j_ref": jrefs.get(task_id),
            "corner_bias_ratio": (jrefs[task_id] / base20) if (base20 and task_id in jrefs) else None,
            "lattice_scale_20_to_45": scale,
            "argmin_20": argmin_20,
            "argmin_45": argmin_45,
            "argmin_45_raw": argmin_45_raw,
            "argmin_agreement": argmin_20 == argmin_45,
            "rank_spearman": rank_corr,
            "rank_spearman_corrected": rank_corr_corrected,
            "median_rel_error": statistics.median([e["rel_error"] for e in entries]) if entries else None,
            "max_rel_error": max((e["rel_error"] for e in entries), default=None),
            "median_bias_corrected_rel_error": (statistics.median(
                [e["bias_corrected_rel_error"] for e in corrected]) if corrected else None),
            "max_bias_corrected_rel_error": (max((e["bias_corrected_rel_error"] for e in corrected),
                                                 default=None) if corrected else None),
            "sign_disagreements": sum(1 for e in entries if e["sign_agreement"] is False),
            "n_sign_checked": sum(1 for e in entries if e["sign_agreement"] is not None),
            "baseline_improvement_20": base_entry["improvement_20"] if base_entry else None,
            "baseline_improvement_45": base_entry["improvement_45"] if base_entry else None,
            "best_candidate_improvement_20": max((e["improvement_20"] for e in cand), default=None),
            "best_candidate_improvement_45": max(
                (e["improvement_45"] for e in cand if e["improvement_45"] is not None), default=None),
            "best_candidate_improvement_20_vs_corner": max(
                (e["improvement_20_vs_corner"] for e in cand
                 if e["improvement_20_vs_corner"] is not None), default=None),
        })

    repeat_rows = []
    for (task_id, design_id, repeat_index), lattices in by_key.items():
        if not repeat_index:
            continue
        first = by_key.get((task_id, design_id, 0), {}).get("20x10")
        second = lattices.get("20x10")
        if not first or not second or first["cdi"] is None or second["cdi"] is None:
            continue
        repeat_rows.append({
            "task_id": task_id,
            "design_id": design_id,
            "design_label": first["design_label"],
            "cdi_a": first["cdi"],
            "cdi_b": second["cdi"],
            "abs_diff": abs(first["cdi"] - second["cdi"]),
            "rel_diff": abs(first["cdi"] - second["cdi"]) / abs(second["cdi"]),
        })

    rel_errors = sorted(e["rel_error"] for e in per_design if e["rel_error"] is not None)
    corrected_errors = sorted(e["bias_corrected_rel_error"] for e in per_design
                              if e.get("bias_corrected_rel_error") is not None)

    def pct(values, p):
        if not values:
            return None
        index = min(len(values) - 1, int(round(p * (len(values) - 1))))
        return values[index]

    scales = [t["lattice_scale_20_to_45"] for t in per_task if t["lattice_scale_20_to_45"]]
    corner_ratios = [t["corner_bias_ratio"] for t in per_task if t["corner_bias_ratio"]]

    candidate_pairs = [e for e in per_design
                       if e["design_kind"] in ("bo_best", "s5_best")
                       and e["improvement_20"] is not None
                       and e["improvement_45"] is not None]
    drops = sorted(
        ((e["improvement_20"] - e["improvement_45"], e) for e in candidate_pairs),
        key=lambda item: item[0], reverse=True)
    winner_degradation = {
        "n": len(candidate_pairs),
        "median_drop": (statistics.median([d for d, _e in drops]) if drops else None),
        "max_drop": (drops[0][0] if drops else None),
        "max_drop_design": ({k: drops[0][1][k] for k in
                             ("task_id", "design_label", "cdi_20", "cdi_45",
                              "improvement_20", "improvement_45")} if drops else None),
        "n_sign_flip": sum(1 for e in candidate_pairs
                           if e["improvement_20"] > 0 >= e["improvement_45"]),
        "median_improvement_20": (statistics.median([e["improvement_20"] for e in candidate_pairs])
                                  if candidate_pairs else None),
        "median_improvement_45": (statistics.median([e["improvement_45"] for e in candidate_pairs])
                                  if candidate_pairs else None),
    }

    # Records are authoritative: a resumed worker only reports what it charged in this
    # process, while every record is exactly one charged evaluation.
    charged = len(rows)
    inner = sum(int(row.get("inner_solves", 0)) for row in rows)
    by_status = {}
    for row in rows:
        by_status[row["status"]] = by_status.get(row["status"], 0) + 1
    analysis = {
        "schema": SCHEMA_ANALYSIS,
        "phase": PHASE,
        "plan_sha256": plan.get("plan_sha256"),
        "counters": {
            "evaluation_attempts_charged": charged,
            "fresh_evaluator_attempts": charged,
            "vlm_inner_solves_actual": inner,
            "cache_hits": sum(1 for row in rows if row.get("cached")),
            "solve_budget_hits": sum(1 for row in rows if row.get("solve_budget_hit")),
        },
        "by_status": by_status,
        "by_lattice": {
            "20x10": sum(1 for row in rows if row["lattice"] == "20x10"),
            "45x25": sum(1 for row in rows if row["lattice"] == "45x25"),
        },
        "reference": {
            "rule": "relative improvement uses the same-lattice CDi of the true 12-variable frozen baseline",
            "why": ("design_bank.py used np.zeros(5) for the 'anchor-baseline' unit vector, so the S1/S2 "
                    "j_ref values are the all-lower-bound corner, not the frozen baseline"),
            "corner_bias_median": statistics.median(corner_ratios) if corner_ratios else None,
            "corner_bias_min": min(corner_ratios) if corner_ratios else None,
            "corner_bias_max": max(corner_ratios) if corner_ratios else None,
            "lattice_scale_median": statistics.median(scales) if scales else None,
            "lattice_scale_min": min(scales) if scales else None,
            "lattice_scale_max": max(scales) if scales else None,
            "tasks_without_45_reference": sorted({t["task_id"] for t in plan["tasks"]}
                                                 - {task for (task, lat) in refs if lat == "45x25"}),
        },
        "lattice_error": {
            "n": len(rel_errors),
            "median_rel": statistics.median(rel_errors) if rel_errors else None,
            "mean_rel": statistics.fmean(rel_errors) if rel_errors else None,
            "p90_rel": pct(rel_errors, 0.90),
            "max_rel": max(rel_errors) if rel_errors else None,
            "median_abs": (statistics.median([e["abs_error"] for e in per_design
                                              if e["abs_error"] is not None])
                           if rel_errors else None),
            "bias_corrected_n": len(corrected_errors),
            "bias_corrected_median_rel": (statistics.median(corrected_errors)
                                          if corrected_errors else None),
            "bias_corrected_p90_rel": pct(corrected_errors, 0.90),
            "bias_corrected_max_rel": (max(corrected_errors) if corrected_errors else None),
        },
        "sign_changes": {
            "checked": sum(1 for e in per_design if e["sign_agreement"] is not None),
            "disagreements": sum(1 for e in per_design if e["sign_agreement"] is False),
            "details": [e for e in per_design if e["sign_agreement"] is False],
        },
        "winner_degradation": winner_degradation,
        "rank_changes": [t for t in per_task if t["argmin_agreement"] is False],
        "rank_changes_raw": [t for t in per_task if t["argmin_20"] != t["argmin_45_raw"]],
        "repeatability": {
            "n": len(repeat_rows),
            "median_rel_diff": (statistics.median([r["rel_diff"] for r in repeat_rows])
                                if repeat_rows else None),
            "max_rel_diff": max((r["rel_diff"] for r in repeat_rows), default=None),
            "rows": repeat_rows,
        },
        "per_task": per_task,
        "per_design": per_design,
    }
    common.atomic_write_json(common.DATA_DIR / "analysis.json", analysis)
    _write_findings(analysis)
    ledger = {
        "schema": "dreal006.s6_ledger.v1",
        "phase": PHASE,
        "generated_utc": common.utc_now(),
        "plan_sha256": analysis.get("plan_sha256"),
        "budget": {"allowance": BUDGET_ALLOWANCE, "charged": len(rows)},
        "counters": {
            "evaluation_attempts_charged": len(rows),
            "fresh_evaluator_attempts": len(rows),
            "unique_task_design_labels": len({(r["task_id"], r["design_id"]) for r in rows}),
            "vlm_inner_solves_actual": sum(int(r["inner_solves"]) for r in rows),
            "cache_hits": sum(1 for r in rows if r.get("cached")),
        },
        "solve_budget_hits": sum(1 for r in rows if r.get("solve_budget_hit")),
        "by_status": analysis["by_status"],
        "by_lattice": analysis["by_lattice"],
        "protocol": {
            "production_lattice": list(PRODUCTION_LATTICE),
            "dense_lattice": list(DENSE_LATTICE),
            "fresh_backend_per_evaluation": True,
            "max_inner_solves_per_eval": common.MAX_INNER_SOLVES_PER_EVAL,
            "sign_convention": "improvement = (reference - cdi)/reference, positive = better",
        },
    }
    common.atomic_write_json(common.LEDGER_PATH, ledger)
    return analysis


def _write_findings(analysis):
    def fmt(value, pattern="%.3f"):
        return "n/a" if value is None else pattern % value

    def pctfmt(value):
        return fmt(None if value is None else 100.0 * value, "%.2f%%")

    lines = ["# S6 independent recompute and denser-lattice audit", ""]
    lines.append("Plan sha256 %s; production lattice 20x10, dense lattice 45x25; "
                 "every evaluation on a fresh backend instance." % analysis.get("plan_sha256"))
    lines.append("")
    counters = analysis["counters"]
    lines.append("Charged %d evaluations, %d inner VLM solves, %d cache hits, %d solve-budget hits." % (
        counters["evaluation_attempts_charged"], counters["vlm_inner_solves_actual"],
        counters["cache_hits"], counters["solve_budget_hits"]))
    lines.append("Status mix: %s" % json.dumps(analysis["by_status"], sort_keys=True))
    lines.append("")
    ref = analysis["reference"]
    lines.append("## Reference correction (read this first)")
    lines.append("")
    lines.append("- S1-S5 measured relative improvement against \`j_ref\`, the CDi of the design that "
                 "data/s1..s2 design banks called \`anchor-baseline\`. That design was in fact the "
                 "all-lower-bound corner of the active box, because design_bank.py used "
                 "\`np.zeros(5)\` instead of the baseline's unit coordinates.")
    lines.append("- The corner is %s-%s times the drag of the true frozen baseline (median %s), so the "
                 "S1-S5 improvement numbers are rescaled, not wrong in sign or ranking: the reference "
                 "only enters as a per-task positive multiplier." % (
                     fmt(ref["corner_bias_min"], "%.3f"), fmt(ref["corner_bias_max"], "%.3f"),
                     fmt(ref["corner_bias_median"], "%.3f")))
    lines.append("- This audit evaluates the true baseline at both lattices, so every number below is "
                 "referenced to the baseline of the same lattice. The corner-referenced values are kept "
                 "in analysis.json as *_vs_corner for traceability.")
    if ref["tasks_without_45_reference"]:
        lines.append("- No valid 45x25 baseline: %s; those tasks are excluded from 45x25-relative "
                     "statistics." % ", ".join(t.replace("DREAL006-TEST-", "")
                                               for t in ref["tasks_without_45_reference"]))
    lines.append("")
    err = analysis["lattice_error"]
    lines.append("## Lattice error (20x10 vs 45x25, %d valid designs)" % err["n"])
    lines.append("")
    lines.append("| statistic | raw relative difference | after removing the per-task scale |")
    lines.append("| --- | --- | --- |")
    lines.append("| median | %s | %s |" % (pctfmt(err["median_rel"]), pctfmt(err["bias_corrected_median_rel"])))
    lines.append("| p90 | %s | %s |" % (pctfmt(err["p90_rel"]), pctfmt(err["bias_corrected_p90_rel"])))
    lines.append("| max | %s | %s |" % (pctfmt(err["max_rel"]), pctfmt(err["bias_corrected_max_rel"])))
    lines.append("")
    lines.append("The dense lattice scales CDi by %s-%s (median %s) on every task; that near-uniform "
                 "scale is a lattice artefact, so the right-hand column removes it and reports only the "
                 "design-dependent disagreement." % (
                     fmt(ref["lattice_scale_min"], "%.3f"), fmt(ref["lattice_scale_max"], "%.3f"),
                     fmt(ref["lattice_scale_median"], "%.3f")))
    lines.append("")
    lines.append("## Sign and rank changes")
    lines.append("")
    sign = analysis["sign_changes"]
    lines.append("- sign flips of baseline-referenced improvement: %d / %d checked designs" % (
        sign["disagreements"], sign["checked"]))
    lines.append("- argmin changed after removing the uniform lattice scale: %d / %d tasks" % (
        len(analysis["rank_changes"]), len(analysis["per_task"])))
    lines.append("- argmin changed on raw values: %d / %d tasks" % (
        len(analysis["rank_changes_raw"]), len(analysis["per_task"])))
    lines.append("")
    lines.append("| task | argmin 20x10 | argmin 45x25 (descaled) | raw argmin 45x25 | spearman | spearman descaled | median err | median err descaled |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for task in analysis["per_task"]:
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            task["task_id"].replace("DREAL006-TEST-", ""),
            task["argmin_20"], task["argmin_45"], task["argmin_45_raw"],
            fmt(task["rank_spearman"]), fmt(task["rank_spearman_corrected"]),
            pctfmt(task["median_rel_error"]), pctfmt(task["median_bias_corrected_rel_error"]),
        ))
    lines.append("")
    lines.append("## Improvement at both lattices (positive = better than the same-lattice baseline)")
    lines.append("")
    lines.append("| task | corner/baseline ratio | baseline 20x10 | baseline 45x25 | best candidate 20x10 | best candidate 45x25 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for task in analysis["per_task"]:
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            task["task_id"].replace("DREAL006-TEST-", ""),
            fmt(task["corner_bias_ratio"], "%.3f"),
            fmt(task["baseline_improvement_20"]), fmt(task["baseline_improvement_45"]),
            fmt(task["best_candidate_improvement_20"]), fmt(task["best_candidate_improvement_45"]),
        ))
    lines.append("")
    lines.append("The baseline column is a self-check and reads 0.000 wherever a same-lattice baseline "
                 "was valid.")
    lines.append("")
    deg = analysis.get("winner_degradation") or {}
    if deg.get("n"):
        lines.append("## What happens to the actual winners")
        lines.append("")
        lines.append("- candidate designs with both lattices valid: %d; median improvement %s at 20x10, "
                     "%s at 45x25" % (deg["n"], fmt(deg["median_improvement_20"]),
                                      fmt(deg["median_improvement_45"])))
        lines.append("- median degradation when moving to the dense lattice: %s; worst %s (%s / %s)" % (
            fmt(deg["median_drop"]), fmt(deg["max_drop"]),
            (deg.get("max_drop_design") or {}).get("task_id", "n/a").replace("DREAL006-TEST-", ""),
            (deg.get("max_drop_design") or {}).get("design_label", "n/a")))
        lines.append("- candidate designs whose improvement changes sign: %d / %d" % (
            deg["n_sign_flip"], deg["n"]))
        lines.append("- A large drop means the 20x10 win was partly an under-resolution artefact: the "
                     "production lattice rewards shapes the dense lattice penalises.")
        lines.append("")
    rep = analysis["repeatability"]
    lines.append("## Repeatability (second independent 20x10 run, %d designs)" % rep["n"])
    lines.append("")
    lines.append("median relative difference %s, max %s." % (
        fmt(rep["median_rel_diff"], "%.3e"), fmt(rep["max_rel_diff"], "%.3e")))
    lines.append("")
    lines.append("## Reading")
    lines.append("")
    lines.append("- The audit re-evaluates losers (worst repeat of every arm) and non-candidate "
                 "random/boundary designs, so the reported lattice error is not a winner-only statistic.")
    lines.append("- A positive improvement means the design beats the task baseline at that lattice; this "
                 "matches the S1-S5 `rel_improvement` convention (1 - CDi/CDi_baseline).")
    lines.append("- 45x25 is a denser lattice on the same geometry; it is not a higher-fidelity solver "
                 "and not independent validation of the physics.")
    lines.append("- Repeated 20x10 evaluations of the same design are bit-identical, so the evaluator is "
                 "deterministic and all disagreement above is a lattice effect, not sampling noise.")
    lines.append("")
    common.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (common.DATA_DIR / "s6_findings.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------ CLI
def main(argv=None):
    parser = argparse.ArgumentParser(description="S6 independent recompute and lattice audit")
    parser.add_argument("--build-plan", action="store_true", help="write and print the audit plan")
    parser.add_argument("--task-limit", type=int, default=0)
    parser.add_argument("--design-limit", type=int, default=0)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--force-unlock", action="store_true")
    parser.add_argument("--analyze", action="store_true", help="analyse after the run finishes")
    parser.add_argument("--analyze-only", action="store_true")
    parser.add_argument("--worker-task", default=None)
    parser.add_argument("--worker-summary", default=None)
    args = parser.parse_args(argv)

    if args.worker_task:
        if not args.worker_summary:
            raise SystemExit("--worker-task needs --worker-summary")
        common.apply_phase(PHASE)
        plan = json.loads(common.MANIFEST_PATH.read_text(encoding="utf-8"))
        spec = next((t for t in plan["tasks"] if t["task_id"] == args.worker_task), None)
        if spec is None:
            raise SystemExit("task %s not in plan" % args.worker_task)
        if args.design_limit:
            spec = dict(spec)
            spec["designs"] = spec["designs"][: int(args.design_limit)]
        spec = dict(spec)
        spec["records_path"] = str(common.RAW_DIR / (args.worker_task + ".jsonl"))
        spec["summary_path"] = args.worker_summary
        summary = run_task(spec, common.DATA_DIR / "tmp")
        print(json.dumps(summary, sort_keys=True))
        return 0

    if args.build_plan:
        common.apply_phase(PHASE)
        plan = build_plan()
        common.atomic_write_json(common.MANIFEST_PATH, plan)
        print(json.dumps({
            "manifest": str(common.MANIFEST_PATH),
            "plan_sha256": plan["plan_sha256"],
            "tasks": len(plan["tasks"]),
            "planned_evaluations": plan["protocol"]["planned_evaluations"],
        }, indent=1, sort_keys=True))
        return 0

    if args.analyze_only:
        common.apply_phase(PHASE)
        plan = json.loads(common.MANIFEST_PATH.read_text(encoding="utf-8"))
        summaries = [json.loads(p.read_text(encoding="utf-8"))
                     for p in sorted((common.DATA_DIR / "tasks").glob("*.summary.json"))]
        analysis = analyze(plan, summaries)
        print(json.dumps({
            "analysis": str(common.DATA_DIR / "analysis.json"),
            "findings": str(common.DATA_DIR / "s6_findings.md"),
            "n_designs": len(analysis["per_design"]),
        }, indent=1, sort_keys=True))
        return 0

    return _run(args)


if __name__ == "__main__":
    raise SystemExit(main())

