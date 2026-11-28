"""Run the CMTE1 P0 controlled smoke on the real low-speed VLM evaluator."""

from __future__ import annotations

import json
import os
import sys
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))

# TEMP/TMP must be native Windows paths before RCAIDE (OpenVSP C extension) loads.
for _name in ("TEMP", "TMP", "TMPDIR"):
    _value = os.environ.get(_name)
    if _value and len(_value) > 2 and _value[0] == "/" and _value[2] == "/" and _value[1].isalpha():
        os.environ[_name] = _value[1].upper() + ":" + _value[2:]
_temp_root = os.path.join(REPO_ROOT, "_pytmp")
os.makedirs(_temp_root, exist_ok=True)
os.environ["TEMP"] = _temp_root
os.environ["TMP"] = _temp_root

sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract, evaluator as evaluator_mod, ledger as ledger_mod, p0_smoke


def main() -> int:
    results_dir = os.path.join(REPO_ROOT, "results", "cmte1", "p0_smoke")
    ledger_dir = os.path.join(REPO_ROOT, "results", "cmte1", "ledger")
    os.makedirs(results_dir, exist_ok=True)
    os.makedirs(ledger_dir, exist_ok=True)

    config_path = os.path.join(
        REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml"
    )
    started = time.time()
    evaluator = evaluator_mod.FixedAlphaEvaluator(REPO_ROOT, config_path, lattice=(20, 10))
    ledger = ledger_mod.CMTE1Ledger(ledger_dir)

    payload = p0_smoke.run_p0_smoke(
        evaluator,
        ledger,
        evaluations=int(os.environ.get("CMTE1_P0_EVALUATIONS", "32")),
        lattice=(20, 10),
        results_dir=results_dir,
    )
    summary = dict(payload["summary"])
    summary["elapsed_wall_seconds"] = time.time() - started
    summary["evaluator_provenance"] = evaluator.provenance()
    summary["ledger_consistent"] = ledger.assert_consistent()

    out = os.path.join(results_dir, "p0_smoke_summary.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")

    print(json.dumps({
        "passed": summary["passed"],
        "checks": summary["checks"],
        "evaluations": summary["evaluations"],
        "n_valid": summary["n_valid"],
        "n_failed": summary["n_failed"],
        "cl_min": summary["cl_min"],
        "cl_max": summary["cl_max"],
        "wall_seconds": summary["wall_seconds"],
        "ledger": summary["ledger"],
    }, ensure_ascii=False, indent=2, sort_keys=True))
    print("conditions:", json.dumps(summary["conditions"], ensure_ascii=False, sort_keys=True))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
