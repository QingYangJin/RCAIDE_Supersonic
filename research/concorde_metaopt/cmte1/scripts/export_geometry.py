"""CLI: export editable .vsp3 geometry for the reported best configurations.

Delivers what issue section 11 asks for: every arm best configuration as an
editable geometry, rebuilt through the same geometry model the evaluator used.
Files are written under results/cmte1/geometry/<task>/ and indexed by
geometry_index.json, which also records the OpenVSP area/span readback check.

Usage (from the worktree root, with the RCAIDE conda python):
    python research/concorde_metaopt/cmte1/scripts/export_geometry.py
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

from research.concorde_metaopt.cmte1 import geometry_export as gx
from research.concorde_metaopt.cmte1 import p7 as p7_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod

RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")


def _write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def main(argv):
    started = time.perf_counter()
    split = task_mod.build_split()
    p4_root = os.path.join(RESULTS, "p4")
    best = p7_mod.load_arm_bests(p4_root, split)
    out_root = os.path.join(RESULTS, "geometry")
    root = gx.openvsp_root()
    entries = []
    failures = []
    for task in split["test"]:
        for entry in best[task.task_id]:
            label = str(entry["arm"]).lower()
            basename = "%s__%s" % (task.task_id, label)
            directory = os.path.join(out_root, task.task_id)
            try:
                record = gx.export_design(
                    dict(entry["design"]),
                    float(task.fixed_spanwise_twist_deg),
                    directory=directory,
                    basename=basename,
                    root=root,
                )
            except Exception as exc:
                failures.append({"task_id": task.task_id, "arm": str(entry["arm"]), "error": "%s: %s" % (type(exc).__name__, exc)})
                print("[geom] FAILED %s %s: %s" % (task.task_id, entry["arm"], exc), flush=True)
                continue
            record["task_id"] = task.task_id
            record["arm"] = str(entry["arm"])
            record["p4_best_cl"] = entry.get("cl")
            record["p4_seed"] = entry.get("seed")
            record["task_stratum"] = task.stratum
            entries.append(record)
            print("[geom] %s %s area_rel=%.2e span_rel=%.2e"
                  % (task.task_id, entry["arm"],
                     record["checks"]["sref_rel_diff"], record["checks"]["bref_rel_diff"]), flush=True)
    payload = {
        "schema": gx.SCHEMA,
        "geometry_export_version": gx.GEOMETRY_EXPORT_VERSION,
        "stage": "GEOMETRY",
        "solver_scope": list(gx.COMPONENTS),
        "components_exported": list(gx.FULL_COMPONENTS),
        "openvsp_root_kind": "python-package",
        "n_entries": len(entries),
        "n_failures": len(failures),
        "failures": failures,
        "all_checks_passed": all(
            entry["checks"]["sref_within_tolerance"] and entry["checks"]["bref_within_tolerance"]
            for entry in entries
        ) if entries else False,
        "entries": entries,
    }
    path = os.path.join(out_root, "geometry_index.json")
    _write_json(path, payload)
    print("[geom] wrote %s (%d entries, %d failures, %.1f s)"
          % (path, len(entries), len(failures), time.perf_counter() - started), flush=True)


if __name__ == "__main__":
    main(sys.argv)
