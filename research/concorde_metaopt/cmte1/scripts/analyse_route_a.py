"""CLI: structured route-A diagnostics that the report layer does not cover.

The report layer answers "which arm wins the pre-registered endpoint".  This
script answers the three questions a reader will ask next, and writes them to a
JSON artefact so the issue receipt can quote exact numbers instead of prose:

1. where in the budget the best design was actually found (shared 16-point
   initialisation vs. the BO search segment);
2. whether the arms even found *different* designs (identical best design keys);
3. the per-stratum paired difference against the control.

Nothing here spends aerodynamic budget: every number is recomputed from the
already recorded trajectories.

Usage:
    python research/concorde_metaopt/cmte1/scripts/analyse_route_a.py P4
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import report as report_mod
from research.concorde_metaopt.cmte1 import stats as stats_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod

RESULTS = os.path.join(REPO_ROOT, "results", "cmte1")
INIT_POINTS = contract.INIT_BUDGET_POINTS
SCHEMA = "cmte1.route_a_analysis.v1"


def _best_index(path):
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    history = payload.get("history") or []
    if not history:
        return None, None
    best = max(range(len(history)), key=lambda i: history[i].get("cl") or float("-inf"))
    return best, history[best].get("design_key")


def analyse(stage, split_name):
    root = os.path.join(RESULTS, stage.lower())
    rows = report_mod.add_anytime_area(
        report_mod.load_trajectories(root, split_name=split_name)
    )
    split = task_mod.build_split(seed=20261129)
    stratum = {task.task_id: task.stratum for task in split["test"]}
    arms = sorted({row["arm"] for row in rows})

    table = report_mod.task_level_table(rows)
    per_arm = {}
    for arm in arms:
        bucket = [row for row in table if row["arm"] == arm]
        per_arm[arm] = {
            "n_tasks": len(bucket),
            "best_cl_mean": sum(row["best_cl_mean"] for row in bucket) / len(bucket),
            "anytime_area_mean": sum(row["anytime_area_mean"] for row in bucket) / len(bucket),
        }

    paired = {}
    for metric in ("best_cl", "anytime_area"):
        comparison = stats_mod.compare_arms(
            rows, value_key=metric, control="SOBOL", resamples=4000
        )
        paired[metric] = {
            arm: {
                "mean_difference": payload["mean_difference"],
                "ci_lower": payload["bootstrap"]["lower"],
                "ci_upper": payload["bootstrap"]["upper"],
                "n_positive": payload["n_positive"],
                "n_negative": payload["n_negative"],
                "p_value_holm": payload["p_value_holm"],
            }
            for arm, payload in comparison["comparisons"].items()
        }

    strata = {}
    for metric in ("best_cl", "anytime_area"):
        strata[metric] = {}
        for name in ("in_domain", "near_offset", "far_offset"):
            subset = [row for row in rows if stratum.get(row["task_id"]) == name]
            if not subset:
                continue
            comparison = stats_mod.compare_arms(
                subset, value_key=metric, control="SOBOL", resamples=2000
            )
            strata[metric][name] = {
                arm: {
                    "mean_difference": payload["mean_difference"],
                    "p_value_holm": payload["p_value_holm"],
                }
                for arm, payload in comparison["comparisons"].items()
            }

    provenance = {}
    index_hist = Counter()
    best_keys = defaultdict(dict)
    for row in rows:
        index, key = _best_index(row["path"])
        if index is None:
            continue
        provenance.setdefault(row["arm"], Counter())[
            "initial" if index < INIT_POINTS else "search"
        ] += 1
        index_hist[index] += 1
        best_keys[row["task_id"]][row["arm"]] = key
    provenance = {arm: dict(counter) for arm, counter in provenance.items()}

    # how often does an arm land on exactly the control's best design?
    agreement = {}
    for arm in arms:
        if arm == "SOBOL":
            continue
        same = total = 0
        for task_id, by_arm in best_keys.items():
            if arm not in by_arm or "SOBOL" not in by_arm:
                continue
            total += 1
            if by_arm[arm] == by_arm["SOBOL"]:
                same += 1
        agreement[arm] = {"same_as_control": same, "n_paired_tasks": total}

    payload = {
        "schema": SCHEMA,
        "stage": stage,
        "split": split_name,
        "n_trajectories": len(rows),
        "n_tasks": len({row["task_id"] for row in rows}),
        "budget": sorted({row["budget"] for row in rows}),
        "arms": arms,
        "per_arm": per_arm,
        "paired_vs_sobol": paired,
        "by_stratum": strata,
        "best_index_provenance": provenance,
        "best_index_histogram": {str(key): value for key, value in sorted(index_hist.items())},
        "best_design_agreement_with_sobol": agreement,
    }
    return payload


def main(argv):
    stage = (argv[1] if len(argv) > 1 else "P4").upper()
    split_name = argv[2] if len(argv) > 2 else ("test" if stage == "P4" else "val")
    payload = analyse(stage, split_name)
    out_dir = os.path.join(RESULTS, "report")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "%s_route_a_analysis.json" % stage.lower())
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=1, sort_keys=True)
        handle.write("\n")
    print("[analyse] wrote %s" % path)
    for arm in payload["arms"]:
        entry = payload["per_arm"][arm]
        print(
            "[analyse] %-24s best_cl %.6f area %.6f n=%d"
            % (arm, entry["best_cl_mean"], entry["anytime_area_mean"], entry["n_tasks"])
        )
    shared = sum(
        counter.get("initial", 0) for counter in payload["best_index_provenance"].values()
    )
    total = sum(sum(counter.values()) for counter in payload["best_index_provenance"].values())
    if total:
        print(
            "[analyse] best design found in shared init: %d/%d = %.1f%%"
            % (shared, total, 100.0 * shared / total)
        )
    return path


if __name__ == "__main__":
    main(sys.argv)
