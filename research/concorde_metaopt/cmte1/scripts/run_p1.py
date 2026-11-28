"""Run the CMTE1 P1 stage: the 256-design lattice over 32 source + 8 val tasks.

The lattice is sealed first and only then evaluated, so the manifest on disk is a
pre-registration record rather than a description of what happened to be run.
Progress is printed every PROGRESS_EVERY rows and the process is safe to interrupt:
a restart re-enters run_p1, which skips every row already on disk.

Env knobs:
  CMTE1_P1_LIMIT   evaluate only the first N lattice rows (dry run / partial stage)
  CMTE1_P1_SLICE   rows per immutable slice (default 500)
"""

from __future__ import annotations

import json
import os
import sys
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))

for _name in ("TEMP", "TMP", "TMPDIR"):
    _value = os.environ.get(_name)
    if _value and len(_value) > 2 and _value[0] == "/" and _value[2] == "/" and _value[1].isalpha():
        os.environ[_name] = _value[1].upper() + ":" + _value[2:]
_temp_root = os.path.join(REPO_ROOT, "_pytmp")
os.makedirs(_temp_root, exist_ok=True)
os.environ["TEMP"] = _temp_root
os.environ["TMP"] = _temp_root

sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import (
    contract,
    evaluator as evaluator_mod,
    ledger as ledger_mod,
    p1_data,
    tasks as task_mod,
)

PROGRESS_EVERY = 250


def _log(message: str) -> None:
    stamp = time.strftime("%H:%M:%S", time.localtime())
    print("[%s] %s" % (stamp, message), flush=True)


def main() -> int:
    results_dir = os.path.join(REPO_ROOT, "results", "cmte1", "p1")
    ledger_dir = os.path.join(REPO_ROOT, "results", "cmte1", "ledger")
    os.makedirs(results_dir, exist_ok=True)
    os.makedirs(ledger_dir, exist_ok=True)

    config_path = os.path.join(
        REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml"
    )

    # 1. Seal the lattice before a single label exists.
    split = task_mod.build_split()
    manifest = p1_data.build_manifest(split)
    manifest_path = os.path.join(results_dir, "manifest.json")
    if os.path.exists(manifest_path):
        existing = p1_data.load_manifest(manifest_path)
        if existing["manifest_digest"] != manifest["manifest_digest"]:
            raise SystemExit(
                "refusing to run: the lattice on disk has digest %s but rebuilt is %s"
                % (existing["manifest_digest"], manifest["manifest_digest"]),
            )
        _log("manifest already sealed: %s" % manifest["manifest_digest"])
    else:
        digest = p1_data.write_manifest(manifest_path, manifest)
        _log("manifest sealed: %s (file sha256 %s)" % (manifest["manifest_digest"], digest))

    plan = p1_data.build_plan(manifest)
    limit = int(os.environ.get("CMTE1_P1_LIMIT", "0") or 0)
    if limit > 0:
        plan = plan[:limit]
        _log("limited run: first %d lattice rows" % len(plan))

    # 2. Open the shared campaign ledger and the physics evaluator.
    ledger = ledger_mod.CMTE1Ledger(ledger_dir)
    before = dict(ledger.per_stage_charged)
    _log("ledger charged before: P0=%d P1=%d total=%d" % (
        before.get("P0", 0), before.get("P1", 0), ledger.counters["evaluation_attempts_charged"]))

    evaluator = evaluator_mod.FixedAlphaEvaluator(REPO_ROOT, config_path, lattice=(20, 10))

    def _progress(payload):
        if payload["written"] % PROGRESS_EVERY == 0:
            elapsed = payload["elapsed_seconds"]
            rate = payload["written"] / elapsed if elapsed > 0 else 0.0
            _log("rows=%d charged=%d task=%s status=%s cl=%s %.2f rows/s" % (
                payload["written"], payload["charged"], payload["task_id"],
                payload["status"], payload["cl"], rate))

    started = time.time()
    payload = p1_data.run_p1(
        plan,
        ledger,
        results_dir,
        p1_data.evaluator_call(evaluator),
        slice_evaluations=int(os.environ.get("CMTE1_P1_SLICE", p1_data.SLICE_EVALUATIONS)),
        progress=_progress,
    )
    elapsed = time.time() - started
    _log("run finished: written=%d skipped=%d charged=%d in %.1fs" % (
        payload["rows_written"], payload["rows_skipped"], payload["charged_after"], elapsed))

    # 3. Verify the files back against the frozen lattice, then summarise.
    verification = p1_data.verify_against_plan(plan, results_dir)
    if not verification["ok"]:
        _log("VERIFY FAILED: %r" % (verification["problems"][:5],))
    summary = p1_data.summarise_p1(plan, results_dir, ledger=ledger, elapsed_seconds=elapsed)
    summary["verification"] = verification
    summary["evaluator_provenance"] = evaluator.provenance()
    summary["manifest_digest"] = manifest["manifest_digest"]
    summary["manifest_path"] = manifest_path
    summary["run_seconds"] = elapsed
    out = os.path.join(results_dir, "p1_summary.json")
    p1_data.write_summary(out, summary)

    tasks_summary = summary["tasks"]
    valid_tasks = [task for task in tasks_summary if task["cl_max"] is not None]
    print(json.dumps({
        "rows_total": summary["rows_total"],
        "valid_total": summary["valid_total"],
        "failed_total": summary["failed_total"],
        "n_tasks": summary["n_tasks"],
        "n_tasks_with_labels": len(valid_tasks),
        "manifest_digest": manifest["manifest_digest"],
        "verification_ok": verification["ok"],
        "rows_written": payload["rows_written"],
        "rows_skipped": payload["rows_skipped"],
        "charged_after": payload["charged_after"],
        "elapsed_seconds": round(elapsed, 3),
        "slices": len(payload["slices"]),
        "ledger": summary.get("ledger"),
        "ledger_problems": summary.get("ledger_problems"),
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if (verification["ok"] and summary["failed_total"] == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())