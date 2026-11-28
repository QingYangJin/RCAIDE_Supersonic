"""Train the M1 models from the sealed P1 lattice and write the bundle.

Run order: P1 must be complete for the source split (32 tasks x 256 designs).
The script refuses to start if any source task lacks its full 256 VALID rows,
so an interrupted P1 cannot silently become a smaller training set.
"""

from __future__ import annotations

import json
import os
import sys
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))


def _normalise_temp():
    import re

    pattern = re.compile(r"^/([a-zA-Z])/(.*)$")
    for name in ("TEMP", "TMP", "TMPDIR"):
        value = os.environ.get(name)
        if not value:
            continue
        match = pattern.match(value)
        if match:
            os.environ[name] = "%s:/%s" % (match.group(1).upper(), match.group(2))
    root = os.path.join(REPO_ROOT, "_pytmp")
    os.makedirs(root, exist_ok=True)
    os.environ["TEMP"] = root
    os.environ["TMP"] = root


_normalise_temp()
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract, m1, p1_data, tasks as task_mod
from research.concorde_metaopt.cmte1 import experts as expert_mod

P1_ROOT = os.path.join(REPO_ROOT, "results", "cmte1", "p1")
M1_DIR = os.path.join(REPO_ROOT, "results", "cmte1", "m1")
DESIGNS_PER_TASK = contract.DESIGNS_PER_TASK_P1


def _require_complete_source(split):
    missing = []
    short = []
    for task in split["source"]:
        path = p1_data.task_rows_path(P1_ROOT, task.task_id)
        if not os.path.exists(path):
            missing.append(task.task_id)
            continue
        rows = p1_data.read_task_rows(path)
        valid = [row for row in rows if str(row.get("status")) == "VALID"]
        if len(valid) < DESIGNS_PER_TASK:
            short.append({"task_id": task.task_id, "valid": len(valid)})
    if missing or short:
        raise SystemExit(
            "P1 is not complete for the source split: %d missing, %d short (first: %s)"
            % (len(missing), len(short), (missing or short)[:3])
        )


def main():
    started = time.perf_counter()
    split = task_mod.build_split()
    _require_complete_source(split)
    manifest_path = os.path.join(P1_ROOT, "manifest.json")
    manifest_digest = None
    if os.path.exists(manifest_path):
        manifest_digest = p1_data.load_manifest(manifest_path).get("manifest_digest")
    config = expert_mod.ExpertConfig(
        seed=int(contract.MODEL_SEEDS[0]),
        jt_steps=int(os.environ.get("CMTE1_JT_STEPS", "600")),
        maml_steps=int(os.environ.get("CMTE1_MAML_STEPS", "400")),
        maml_tasks_per_batch=int(os.environ.get("CMTE1_MAML_BATCH", "8")),
    )

    def progress(payload):
        print("[m1] " + json.dumps(payload, sort_keys=True), flush=True)

    bundle, report = m1.build_m1(
        split,
        P1_ROOT,
        config=config,
        progress=progress,
    )
    elapsed = time.perf_counter() - started
    report["manifest_digest"] = manifest_digest
    report["elapsed_seconds"] = round(elapsed, 3)
    report["expert_config"] = config.to_dict()
    paths = m1.write_bundle(bundle, report, M1_DIR)
    print("[m1] wrote " + json.dumps(paths, sort_keys=True), flush=True)
    oof = report["oof"]["by_support_k"]
    for key, payload in oof.items():
        print(
            "[m1] K=%s jt=%.6f maml=%.6f fused=%.6f maml_wins=%d/%d"
            % (
                key,
                payload["mean_task_mse_jt"],
                payload["mean_task_mse_maml"],
                payload["mean_task_mse_fused"],
                payload["maml_wins"],
                payload["n_tasks"],
            ),
            flush=True,
        )
    print("[m1] gate " + json.dumps(report["gate"], sort_keys=True), flush=True)
    print("[m1] stacker " + json.dumps(report["stacker"]["mae"], sort_keys=True), flush=True)
    print("[m1] elapsed %.1f s" % (elapsed,), flush=True)


if __name__ == "__main__":
    main()