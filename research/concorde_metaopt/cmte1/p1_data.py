"""CMTE1 P1: the pre-registered 256-design lattice over the 32 source and 8 val tasks.

P1 buys 10,240 charged evaluations: 256 designs per task across all 40 tasks.  Two
properties matter more than the individual numbers.

Pre-registration.  The lattice is generated from a campaign seed and the task
fingerprint before any label exists, then written to disk and hashed.  A lattice
re-drawn after seeing which designs scored well would silently turn the
confirmatory split into an exploratory one, so the manifest is built and sealed as
the first action of the stage.

Immutability.  Rows land in one JSONL file per task and are sealed into slices every
SLICE_EVALUATIONS charged attempts.  Each slice records the row count and SHA-256 of
every task file at the moment of sealing, so a rewritten or truncated file stays
detectable afterwards.

Resumption is conservative.  Rows are appended in design-index order and flushed one
at a time.  If the ledger has charged more P1 attempts than the data files account
for, the stage refuses to continue rather than quietly re-buying the missing rows and
blowing the stage cap; the operator can instead opt into writing an explicit
unaccounted-deficit record.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from research.concorde_metaopt.cmte1 import contract, tasks as task_mod

SCHEMA = 'cmte1.p1_data.v1'
P1_VERSION = '1.0.0'
DESIGNS_PER_TASK = contract.DESIGNS_PER_TASK_P1
SLICE_EVALUATIONS = 500
MANIFEST_SCHEMA = 'cmte1.p1_design_manifest.v1'
SLICE_SCHEMA = 'cmte1.p1_data_slice.v1'
TASK_FILE_SCHEMA = 'cmte1.p1_task_rows.v1'
SUMMARY_SCHEMA = 'cmte1.p1_summary.v1'
STAGE = 'P1'
NEWLINE = chr(10)


class P1Error(RuntimeError):
    """Raised when the P1 lattice or its recorded data cannot be trusted."""


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: str, payload: Mapping[str, Any]) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    return _file_sha256(path)


def task_design_seed(task: task_mod.CMTETask, base_seed: int = 20261129) -> int:
    """Per-task design seed, fixed before any label exists."""
    return int(base_seed) + int(task_mod.task_fingerprint(task)[:6], 16) % 100000


def pre_registered_designs(
    task: task_mod.CMTETask,
    *,
    count: int = DESIGNS_PER_TASK,
    base_seed: int = 20261129,
) -> List[Dict[str, float]]:
    """Latin-hypercube designs over the four active variables, one lattice per task.

    Each task gets its own lattice rather than sharing one across tasks.  A shared
    lattice would make every task a re-labelling of the same 256 geometries and turn
    task identity into a pure condition swap, which is exactly the undeclared common
    anchor the protocol asks to avoid.
    """
    return task_mod.sample_designs(int(count), task_design_seed(task, base_seed), method="lhs")


def design_row(task: task_mod.CMTETask, index: int, design: Mapping[str, float]) -> Dict[str, Any]:
    """One lattice row: the design, its unit-box feature and its identity hash."""
    feature = task_mod.design_feature(design)
    payload = "|".join("%.12g" % float(v) for v in feature)
    return {
        "task_id": task.task_id,
        "design_index": int(index),
        "design": {name: float(design[name]) for name in contract.ACTIVE_DESIGN_VARIABLES},
        "feature": [float(v) for v in feature],
        "design_hash": _sha256_bytes(payload.encode("utf-8"))[:16],
    }


def task_segment_manifest(
    task: task_mod.CMTETask,
    *,
    count: int = DESIGNS_PER_TASK,
    base_seed: int = 20261129,
) -> Dict[str, Any]:
    designs = pre_registered_designs(task, count=count, base_seed=base_seed)
    rows = [design_row(task, index, design) for index, design in enumerate(designs)]
    joined = "".join(row["design_hash"] for row in rows)
    return {
        "task": task.to_dict(),
        "design_seed": int(task_design_seed(task, base_seed)),
        "count": int(count),
        "segment_digest": _sha256_bytes(joined.encode("utf-8"))[:16],
        "rows": rows,
    }


def build_manifest(
    split: Mapping[str, Sequence[task_mod.CMTETask]],
    *,
    count: int = DESIGNS_PER_TASK,
    base_seed: int = 20261129,
    strict: bool = True,
) -> Dict[str, Any]:
    """The frozen P1 lattice covering every source and val task.

    strict=True enforces that the lattice covers exactly the 40 protocol tasks and
    exactly the P1 stage cap; tests and dry runs pass strict=False for subsets.
    """
    segments: List[Dict[str, Any]] = []
    for name in ("source", "val"):
        for task in split[name]:
            segments.append(task_segment_manifest(task, count=count, base_seed=base_seed))
    total = sum(int(segment["count"]) for segment in segments)
    expected = contract.N_SOURCE_TASKS + contract.N_VAL_TASKS
    if strict and len(segments) != expected:
        raise P1Error("P1 expects %d tasks, got %d" % (expected, len(segments)))
    if strict and total != contract.STAGE_BUDGETS[STAGE]:
        raise P1Error(
            "P1 lattice covers %d evaluations but the stage cap is %d"
            % (total, contract.STAGE_BUDGETS[STAGE])
        )
    combined = "".join(segment["segment_digest"] for segment in segments)
    return {
        "schema": MANIFEST_SCHEMA,
        "p1_version": P1_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "issue_number": contract.ISSUE_NUMBER,
        "base_commit": contract.BASE_SHA,
        "base_seed": int(base_seed),
        "designs_per_task": int(count),
        "n_source": len(split["source"]),
        "n_val": len(split["val"]),
        "total_evaluations": int(total),
        "manifest_digest": _sha256_bytes(combined.encode("utf-8"))[:32],
        "segments": segments,
    }


def write_manifest(path: str, manifest: Mapping[str, Any]) -> str:
    """Seal the lattice to disk; returns the file SHA-256."""
    return _write_json(path, manifest)


def load_manifest(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _task_from_dict(payload: Mapping[str, Any]) -> task_mod.CMTETask:
    return task_mod.CMTETask(
        task_id=str(payload["task_id"]),
        alpha_deg=float(payload["alpha_deg"]),
        fixed_spanwise_twist_deg=float(payload["fixed_spanwise_twist_deg"]),
        split=str(payload["split"]),
        stratum=str(payload["stratum"]),
    )


def build_plan(manifest: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Flatten the manifest into the exact evaluation order the stage follows."""
    plan: List[Dict[str, Any]] = []
    for segment in manifest["segments"]:
        task = segment["task"]
        fingerprint = task_mod.task_fingerprint(_task_from_dict(task))
        for row in segment["rows"]:
            plan.append(
                {
                    "task_id": task["task_id"],
                    "task_fingerprint": fingerprint,
                    "split": task["split"],
                    "stratum": task["stratum"],
                    "alpha_deg": float(task["alpha_deg"]),
                    "fixed_spanwise_twist_deg": float(task["fixed_spanwise_twist_deg"]),
                    "design_index": int(row["design_index"]),
                    "design": dict(row["design"]),
                    "feature": list(row["feature"]),
                    "design_hash": row["design_hash"],
                }
            )
    expected = int(manifest["total_evaluations"])
    if len(plan) != expected:
        raise P1Error("plan holds %d rows but manifest totals %d" % (len(plan), expected))
    return plan


def task_rows_path(root_dir: str, task_id: str) -> str:
    return os.path.join(os.path.abspath(root_dir), "tasks", "%s.jsonl" % task_id)


def read_task_rows(path: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not os.path.exists(path):
        return rows
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def _append_row(path: str, row: Mapping[str, Any]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    text = json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(text)
        handle.write(NEWLINE)
        handle.flush()
        os.fsync(handle.fileno())


def recorded_indices(root_dir: str, task_id: str) -> List[int]:
    return [int(row["design_index"]) for row in read_task_rows(task_rows_path(root_dir, task_id))]


def _check_prefix(task_id: str, indices: Sequence[int], count: int) -> None:
    ordered = sorted(int(value) for value in indices)
    if len(set(ordered)) != len(ordered):
        raise P1Error("task %s has duplicate design indices on disk" % task_id)
    if ordered != list(range(len(ordered))):
        raise P1Error("task %s row file is not a contiguous prefix: %r" % (task_id, ordered[:8]))
    if len(ordered) > count:
        raise P1Error("task %s holds %d rows but the lattice is %d" % (task_id, len(ordered), count))


def seal_slice(
    root_dir: str,
    *,
    index: int,
    charged_total: int,
    elapsed_seconds: float,
    task_ids: Sequence[str],
) -> Dict[str, Any]:
    """Write one immutable slice record describing the current task files."""
    files: Dict[str, Any] = {}
    rows_total = 0
    for task_id in task_ids:
        path = task_rows_path(root_dir, task_id)
        if not os.path.exists(path):
            files[task_id] = {"rows": 0, "sha256": None, "bytes": 0}
            continue
        count = len(read_task_rows(path))
        rows_total += count
        files[task_id] = {
            "rows": count,
            "sha256": _file_sha256(path),
            "bytes": os.path.getsize(path),
        }
    payload: Dict[str, Any] = {
        "schema": SLICE_SCHEMA,
        "index": int(index),
        "stage": STAGE,
        "charged_total": int(charged_total),
        "rows_total": int(rows_total),
        "elapsed_seconds": round(float(elapsed_seconds), 6),
        "sealed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "tasks": files,
    }
    path = os.path.join(os.path.abspath(root_dir), "slices", "slice_%04d.json" % int(index))
    payload["slice_sha256"] = _write_json(path, payload)
    return payload


def _row_from_record(
    entry: Mapping[str, Any], record: Mapping[str, Any], *, ledger_rows: int
) -> Dict[str, Any]:
    return {
        "schema": TASK_FILE_SCHEMA,
        "stage": STAGE,
        "task_id": entry["task_id"],
        "task_fingerprint": entry["task_fingerprint"],
        "split": entry["split"],
        "stratum": entry["stratum"],
        "alpha_deg": float(entry["alpha_deg"]),
        "fixed_spanwise_twist_deg": float(entry["fixed_spanwise_twist_deg"]),
        "design_index": int(entry["design_index"]),
        "design": dict(entry["design"]),
        "feature": list(entry["feature"]),
        "design_hash": entry["design_hash"],
        "design_key": record.get("design_key"),
        "cl": record.get("cl"),
        "objective": record.get("objective"),
        "cdi_trefftz": record.get("cdi_trefftz"),
        "sref_m2": record.get("sref_m2"),
        "status": record.get("status", "UNKNOWN"),
        "diagnostics": record.get("diagnostics", ""),
        "cached": bool(record.get("cached")),
        "lattice": record.get("lattice"),
        "wall_seconds": float(record.get("wall_seconds") or 0.0),
        "ledger_rows": int(ledger_rows),
    }


def settle_record(ledger: Any, record: Mapping[str, Any], *, wall_seconds: float) -> None:
    """Book one already-computed evaluation into the shared ledger."""
    outcome = str(record.get("status", "UNKNOWN"))
    if record.get("cached"):
        counters = {"cache_hits": 1}
    elif outcome == "VALID":
        counters = {"fresh_solver_evaluations": 1}
    else:
        counters = {"failed_attempts": 1}
    ledger.settle(
        stage=STAGE,
        record=record,
        counters=counters,
        wall_seconds={"solver": wall_seconds, "total": wall_seconds},
        outcome=outcome,
    )


def evaluator_call(evaluator: Any) -> Callable[[Mapping[str, Any]], Dict[str, Any]]:
    """Adapt a FixedAlphaEvaluator to the bare callable run_p1 expects.

    The evaluator is driven without its own ledger so that run_p1 alone owns the
    reserve-before-solve ordering; every attempt is reserved before the solver runs.
    """

    def _call(entry: Mapping[str, Any]) -> Dict[str, Any]:
        return evaluator.evaluate(
            entry["design"],
            alpha_deg=float(entry["alpha_deg"]),
            fixed_spanwise_twist_deg=float(entry["fixed_spanwise_twist_deg"]),
            task_id=str(entry["task_id"]),
            purpose="p1_lattice",
            ledger=None,
            use_cache=True,
        )

    return _call


def run_p1(
    plan: Sequence[Mapping[str, Any]],
    ledger: Any,
    root_dir: str,
    evaluate_fn: Callable[[Mapping[str, Any]], Dict[str, Any]],
    *,
    resume: bool = True,
    allow_unaccounted_deficit: bool = False,
    slice_evaluations: int = SLICE_EVALUATIONS,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Execute the frozen lattice, one charged attempt at a time.

    Evaluation order is manifest order, so a resumed run continues exactly where the
    previous one stopped.  A ledger that has charged more attempts than the files can
    account for is a hard error unless the operator opts into recording the deficit.
    """
    root_dir = os.path.abspath(root_dir)
    os.makedirs(os.path.join(root_dir, "tasks"), exist_ok=True)
    os.makedirs(os.path.join(root_dir, "slices"), exist_ok=True)

    task_count: Dict[str, int] = {}
    order: List[str] = []
    for entry in plan:
        task_id = str(entry["task_id"])
        if task_id not in task_count:
            task_count[task_id] = 0
            order.append(task_id)
        task_count[task_id] += 1

    done: Dict[str, set] = {}
    recorded = 0
    for task_id in order:
        indices = recorded_indices(root_dir, task_id)
        if resume:
            _check_prefix(task_id, indices, task_count[task_id])
        elif indices:
            raise P1Error(
                "task %s already holds %d rows but resume=False" % (task_id, len(indices))
            )
        done[task_id] = set(int(value) for value in indices)
        recorded += len(done[task_id])

    charged_before = int(ledger.per_stage_charged.get(STAGE, 0))
    if recorded > charged_before:
        raise P1Error(
            "data files hold %d rows but the ledger charged only %d" % (recorded, charged_before)
        )
    deficit_rows = 0
    if charged_before > recorded:
        deficit = charged_before - recorded
        if not allow_unaccounted_deficit:
            raise P1Error(
                "ledger charged %d P1 attempts but the files account for %d (deficit %d); "
                "pass allow_unaccounted_deficit=True to record the deficit explicitly"
                % (charged_before, recorded, deficit)
            )
        # A charged attempt whose row never reached disk is still spent.  The cheapest
        # honest reconstruction is to treat the earliest unrecorded lattice entries as
        # already bought, which keeps total charged equal to the plan length instead of
        # re-buying rows the campaign has already paid for.
        path = os.path.join(root_dir, "unaccounted.jsonl")
        absorbed = 0
        for entry in plan:
            if absorbed >= deficit:
                break
            task_id = str(entry["task_id"])
            index = int(entry["design_index"])
            if index in done[task_id]:
                continue
            done[task_id].add(index)
            absorbed += 1
            _append_row(
                path,
                {
                    "schema": TASK_FILE_SCHEMA,
                    "stage": STAGE,
                    "task_id": task_id,
                    "design_index": index,
                    "status": "UNACCOUNTED_AFTER_CRASH",
                    "reason": "ledger charged a P1 attempt whose row is missing from disk",
                },
            )
        if absorbed != deficit:
            raise P1Error(
                "could not map %d unaccounted attempts onto the lattice" % deficit
            )
        deficit_rows = deficit
        recorded += deficit

    slices: List[Dict[str, Any]] = []
    written = 0
    started = time.perf_counter()
    slice_dir = os.path.join(root_dir, "slices")
    slice_index = len([name for name in os.listdir(slice_dir) if name.startswith("slice_")])
    if slice_index == 0:
        slices.append(
            seal_slice(
                root_dir,
                index=0,
                charged_total=charged_before,
                elapsed_seconds=0.0,
                task_ids=order,
            )
        )
        slice_index = 1
    for entry in plan:
        task_id = str(entry["task_id"])
        if int(entry["design_index"]) in done[task_id]:
            continue
        note = "%s|%.4f|%.4f|%d" % (
            task_id,
            float(entry["alpha_deg"]),
            float(entry["fixed_spanwise_twist_deg"]),
            int(entry["design_index"]),
        )
        charged = ledger.reserve(STAGE, note=note)
        record = evaluate_fn(entry)
        wall = float(record.get("wall_seconds") or 0.0)
        settle_record(ledger, record, wall_seconds=wall)
        _append_row(
            task_rows_path(root_dir, task_id),
            _row_from_record(entry, record, ledger_rows=int(ledger.rows)),
        )
        done[task_id].add(int(entry["design_index"]))
        written += 1
        recorded += 1
        if progress is not None:
            progress(
                {
                    "written": written,
                    "recorded": recorded,
                    "charged": charged,
                    "task_id": task_id,
                    "status": record.get("status"),
                    "cl": record.get("cl"),
                    "elapsed_seconds": time.perf_counter() - started,
                }
            )
        if slice_evaluations > 0 and written % int(slice_evaluations) == 0:
            slices.append(
                seal_slice(
                    root_dir,
                    index=slice_index,
                    charged_total=charged,
                    elapsed_seconds=time.perf_counter() - started,
                    task_ids=order,
                )
            )
            slice_index += 1
    elapsed = time.perf_counter() - started
    if written and slice_evaluations > 0 and written % int(slice_evaluations) != 0:
        slices.append(
            seal_slice(
                root_dir,
                index=slice_index,
                charged_total=int(ledger.per_stage_charged.get(STAGE, 0)),
                elapsed_seconds=elapsed,
                task_ids=order,
            )
        )
    charged_after = int(ledger.per_stage_charged.get(STAGE, 0))
    if recorded != charged_after:
        raise P1Error(
            "after the run the files hold %d rows but the ledger charged %d"
            % (recorded, charged_after)
        )
    return {
        "schema": SCHEMA,
        "p1_version": P1_VERSION,
        "stage": STAGE,
        "root_dir": root_dir,
        "n_tasks": len(order),
        "plan_rows": len(plan),
        "rows_written": written,
        "rows_skipped": len(plan) - written,
        "unaccounted_rows": deficit_rows,
        "charged_before": charged_before,
        "charged_after": charged_after,
        "elapsed_seconds": round(float(elapsed), 6),
        "slices": slices,
    }


def verify_against_plan(plan: Sequence[Mapping[str, Any]], root_dir: str) -> Dict[str, Any]:
    """Re-read every recorded row and confirm it matches the frozen lattice."""
    problems: List[str] = []
    checked = 0
    for entry in plan:
        task_id = str(entry["task_id"])
        index = int(entry["design_index"])
        rows = read_task_rows(task_rows_path(root_dir, task_id))
        if index >= len(rows):
            continue
        row = rows[index]
        checked += 1
        if row.get("design_hash") != entry["design_hash"]:
            problems.append("%s[%d] design hash mismatch" % (task_id, index))
        for name, value in entry["design"].items():
            stored = float(row["design"][name])
            if abs(stored - float(value)) > 1e-12:
                problems.append("%s[%d] design %s drifted" % (task_id, index, name))
        if int(row.get("design_index", -1)) != index:
            problems.append("%s[%d] row sits at the wrong index" % (task_id, index))
    return {
        "schema": SCHEMA,
        "n_expected": len(plan),
        "n_checked": checked,
        "problems": problems,
        "ok": not problems and checked == len(plan),
    }


def summarise_p1(
    plan: Sequence[Mapping[str, Any]],
    root_dir: str,
    *,
    ledger: Optional[Any] = None,
    elapsed_seconds: Optional[float] = None,
) -> Dict[str, Any]:
    """Per-task and campaign-level description of the P1 data actually on disk."""
    tasks: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for entry in plan:
        task_id = str(entry["task_id"])
        if task_id not in tasks:
            tasks[task_id] = {
                "task_id": task_id,
                "split": entry["split"],
                "stratum": entry["stratum"],
                "alpha_deg": float(entry["alpha_deg"]),
                "fixed_spanwise_twist_deg": float(entry["fixed_spanwise_twist_deg"]),
            }
            order.append(task_id)
    for task_id in order:
        rows = read_task_rows(task_rows_path(root_dir, task_id))
        valid = [
            row for row in rows if row.get("status") == "VALID" and row.get("cl") is not None
        ]
        values = [float(row["cl"]) for row in valid]
        best = max(valid, key=lambda row: float(row["cl"])) if valid else None
        tasks[task_id].update(
            {
                "rows": len(rows),
                "valid": len(valid),
                "failed": len(rows) - len(valid),
                "cl_min": min(values) if values else None,
                "cl_max": max(values) if values else None,
                "cl_mean": (sum(values) / len(values)) if values else None,
                "best_design_index": int(best["design_index"]) if best else None,
                "best_design": dict(best["design"]) if best else None,
            }
        )
    payload: Dict[str, Any] = {
        "schema": SUMMARY_SCHEMA,
        "p1_version": P1_VERSION,
        "stage": STAGE,
        "campaign_id": contract.CAMPAIGN_ID,
        "issue_number": contract.ISSUE_NUMBER,
        "base_commit": contract.BASE_SHA,
        "n_tasks": len(order),
        "rows_total": sum(task["rows"] for task in tasks.values()),
        "valid_total": sum(task["valid"] for task in tasks.values()),
        "failed_total": sum(task["failed"] for task in tasks.values()),
        "elapsed_seconds": None if elapsed_seconds is None else round(float(elapsed_seconds), 6),
        "tasks": [tasks[task_id] for task_id in order],
    }
    if ledger is not None:
        payload["ledger"] = ledger.summary()
        payload["ledger_problems"] = ledger.assert_consistent()
    return payload


def write_summary(path: str, summary: Mapping[str, Any]) -> str:
    return _write_json(path, summary)