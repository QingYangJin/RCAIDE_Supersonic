"""S4 reading: route-A analysis plus the pre-registered conclusion cascade.

The primary A stage is the first place in CMTE#2 where the frozen cascade of
preregistration section 4.4 is applied to real test-task endpoint numbers.  The
module keeps the two halves apart on purpose:

* ``analysis.analyse_route_a`` produces the task-level table, the two
  pre-registered contrasts and the provenance of every best design;
* ``decision.classify`` turns that table into one of the five frozen verdicts.

Between them sits a very thin adapter that renames the contrast payload into
the shape the cascade reads, plus the integrity gate: a stage that did not
charge its frozen cap, that lost a trajectory, that leaked a non-test task or
that recorded a failed paid evaluation cannot be classified as POSITIVE, it is
IMPLEMENTATION_INCOMPLETE first.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import analysis, contract, decision

SCHEMA = "cmte2.s4_analysis.v1"
S4_ANALYSIS_VERSION = "1.0.0"
STAGE = "S4"
TASK_SPLIT = "test"
PRIMARY_LABELS = (
    "%s - %s" % (contract.ARM_CMTE, contract.ARM_COND_JT),
    "%s - %s" % (contract.ARM_CMTE, contract.ARM_COND_MAML),
)
MAX_FAILED_FRACTION = 0.01


class S4AnalysisError(RuntimeError):
    """Raised when the S4 artefacts cannot be classified."""


def decision_contrasts(payload: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Re-key ``analysis.primary_contrasts`` the way the cascade reads it."""
    out: Dict[str, Dict[str, Any]] = {}
    for endpoint, block in payload["primary_contrasts"].items():
        reference = block["reference"]
        for arm, comparison in block["comparisons"].items():
            if comparison.get("missing"):
                continue
            label = "%s - %s" % (reference, arm)
            out.setdefault(label, {})[endpoint] = comparison
    missing = [label for label in PRIMARY_LABELS if label not in out]
    if missing:
        raise S4AnalysisError("primary contrast(s) %s are missing from the analysis" % (missing,))
    return out


def integrity_problems(
    payload: Mapping[str, Any],
    summary: Mapping[str, Any],
    *,
    expected_tasks: int = contract.PRIMARY_TASKS_A,
    expected_arms: int = len(contract.ROUTE_A_ARMS),
    expected_repeats: int = len(contract.MODEL_SEEDS),
    budget: int = contract.ROUTE_A_BUDGET,
    expected_charge: int = contract.STAGE_BUDGETS["S4"],
) -> List[str]:
    """Every reason the stage can not be trusted, in the frozen wording."""
    problems: List[str] = []
    consistency = summary.get("ledger_consistency") or {}
    for item in consistency.get("problems") or []:
        problems.append("ledger: %s" % (item,))
    if int(summary.get("charged", -1)) != int(expected_charge):
        problems.append(
            "S4 charged %r, the frozen cap is %d" % (summary.get("charged"), int(expected_charge))
        )
    expected_cells = int(expected_tasks) * int(expected_arms) * int(expected_repeats)
    if int(payload.get("n_trajectories", 0)) != expected_cells:
        problems.append(
            "S4 recorded %r trajectories, expected %d"
            % (payload.get("n_trajectories"), expected_cells)
        )
    if int(payload.get("n_tasks", 0)) != int(expected_tasks):
        problems.append("S4 covered %r tasks, expected %d" % (payload.get("n_tasks"), int(expected_tasks)))
    if int(payload.get("budget", -1)) != int(budget):
        problems.append("S4 trajectories spent %r evaluations, expected %d" % (payload.get("budget"), int(budget)))
    arms = set(payload.get("arms") or [])
    if arms != set(contract.ROUTE_A_ARMS):
        problems.append("S4 arm set %s is not the frozen four" % (sorted(arms),))
    table = payload.get("task_table") or []
    seeded = {}
    for row in table:
        seeded.setdefault(str(row["task_id"]), set()).add(int(row.get("n_repeats") or 0))
    bad_repeats = {
        task_id: sorted(counts)
        for task_id, counts in seeded.items()
        if counts != {int(expected_repeats)}
    }
    if bad_repeats:
        problems.append("S4 repeats are not complete for %d task(s)" % (len(bad_repeats),))
    # The task table carries the per-cell failure count; the honest denominator
    # is every evaluation the stage paid for, not just the failures.
    n_failed = sum(int(row.get("n_failed") or 0) for row in table)
    total = int(payload.get("n_trajectories", 0)) * int(payload.get("budget", 0))
    if total and (float(n_failed) / float(total)) > float(MAX_FAILED_FRACTION):
        problems.append(
            "S4 failed %d of %d paid evaluations, above the %.0f%% stop rule"
            % (n_failed, total, 100.0 * MAX_FAILED_FRACTION),
        )
    return problems



def analyse_s4(
    root_dir: str,
    summary: Optional[Mapping[str, Any]] = None,
    *,
    control: str = analysis.DEFAULT_CONTROL,
    resamples: int = contract.BOOTSTRAP_RESAMPLES,
    seed: int = contract.CMTE1_SPLIT_SEED,
    expected_tasks: int = contract.PRIMARY_TASKS_A,
    expected_arms: int = len(contract.ROUTE_A_ARMS),
    expected_repeats: int = len(contract.MODEL_SEEDS),
    budget: int = contract.ROUTE_A_BUDGET,
    expected_charge: int = contract.STAGE_BUDGETS["S4"],
) -> Dict[str, Any]:
    """Full S4 payload: route-A analysis, integrity gate and the verdict.

    The expected sizes default to the frozen S4 matrix.  They stay overridable
    so that a reduced matrix can be exercised without pretending it is the real
    stage; the shipped script always calls this with the defaults.
    """
    payload = analysis.analyse_route_a(
        root_dir,
        stage=STAGE,
        split_name=TASK_SPLIT,
        control=control,
        resamples=int(resamples),
        seed=int(seed),
    )
    if summary is None:
        path = os.path.join(root_dir, "s4_summary.json")
        if not os.path.exists(path):
            raise S4AnalysisError("no S4 summary at %s" % (path,))
        with open(path, "r", encoding="utf-8") as handle:
            summary = json.load(handle)
    problems = integrity_problems(
        payload,
        summary,
        expected_tasks=int(expected_tasks),
        expected_arms=int(expected_arms),
        expected_repeats=int(expected_repeats),
        budget=int(budget),
        expected_charge=int(expected_charge),
    )
    verdict = decision.classify(
        decision_contrasts(payload), primary=PRIMARY_LABELS, integrity_problems=problems
    )
    out = dict(payload)
    out["schema"] = SCHEMA
    out["s4_analysis_version"] = S4_ANALYSIS_VERSION
    out["decision"] = verdict
    out["integrity_problems"] = problems
    out["charge"] = {
        "charged": summary.get("charged"),
        "cap": int(contract.STAGE_BUDGETS["S4"]),
        "optimisation_seed": summary.get("optimisation_seed"),
        "model_seeds": summary.get("seeds"),
    }
    return out


def write_payload(payload: Mapping[str, Any], path: str) -> str:
    import hashlib

    text = json.dumps(dict(payload), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

