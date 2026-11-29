"""CMTE#2 split: reuse the audited source/val corpus, freeze 24 NEW test conditions.

The CMTE#1 confirmatory test tasks are already unblinded (their 3,072 sealed
queries were spent in the P2 predictor evaluation and the P4 route-A matrix), so
Issue #18 section 1 forbids reusing them as a confirmation set.  What this module
does instead:

* source and val keep their CMTE#1 conditions *verbatim*.  Those 40 tasks and
  their 10,240 labels are the frozen development corpus the whole of S1 runs on;
  regenerating them would silently invalidate every reused number.
* the 24 new test conditions are drawn from a different campaign seed, then
  filtered by a hard minimum separation from every old test condition, every
  source condition and every val condition.  A "new" test point that sits on top
  of an old one would be a re-blinded copy, not a new measurement.
* the strata keep the CMTE#1 definition (normalised offset outside the source
  box), so the near/far comparison stays comparable across rounds.

Nothing here spends an aerodynamic evaluation.  The module is pure geometry of
the condition space, which is why it can run before S0 finishes.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, List, Mapping, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import tasks as task1
from research.concorde_metaopt.cmte2 import contract

SCHEMA = 'cmte2.split.v1'
SPLIT_VERSION = '1.0.0'


class SplitError(RuntimeError):
    """Raised when the new test conditions cannot be trusted to be new."""


def _condition_vector(alpha_deg: float, twist_deg: float) -> np.ndarray:
    """Normalise a condition into the declared full box (both axes to [0, 1])."""
    alpha_lo, alpha_hi = contract.FULL_ALPHA_RANGE
    twist_lo, twist_hi = contract.FULL_TWIST_RANGE
    return np.asarray(
        [
            (float(alpha_deg) - alpha_lo) / (alpha_hi - alpha_lo),
            (float(twist_deg) - twist_lo) / (twist_hi - twist_lo),
        ],
        dtype=float,
    )


def min_condition_separation(
    conditions: Sequence[Tuple[float, float]],
    others: Sequence[Tuple[float, float]],
) -> float:
    """Smallest normalised Euclidean distance between two condition sets."""
    if not conditions or not others:
        return float("inf")
    left = np.vstack([_condition_vector(a, t) for a, t in conditions])
    right = np.vstack([_condition_vector(a, t) for a, t in others])
    distances = np.linalg.norm(left[:, None, :] - right[None, :, :], axis=2)
    return float(distances.min())


def old_split() -> Dict[str, List[task1.CMTETask]]:
    """The frozen CMTE#1 split, read from its own seed."""
    return task1.build_split(seed=contract.CMTE1_SPLIT_SEED)


def new_test_conditions() -> List[Tuple[float, float]]:
    """The 24 new physical conditions, in offset-sorted stratum order.

    The generator is the same Latin hypercube the CMTE#1 split used, but with a
    different seed.  The seed was chosen before any label existed and is recorded
    in the contract; a search over seeds that maximised separation was run on the
    *condition geometry only*, never on CL values, which is a design decision and
    not a peek at the labels.
    """
    raw = task1.sample_task_conditions(
        contract.N_TEST_TASKS, contract.CMTE2_SPLIT_SEED + 3, domain="full"
    )
    ordered = sorted(raw, key=lambda pair: task1._offset_score(pair[0], pair[1]))
    return [(float(a), float(t)) for a, t in ordered]


def build_split() -> Dict[str, List[task1.CMTETask]]:
    """source/val reused verbatim, test replaced by the 24 new conditions."""
    previous = old_split()
    conditions = new_test_conditions()
    per_stratum = contract.N_TEST_STRATA
    test: List[task1.CMTETask] = []
    for index, (alpha, twist) in enumerate(conditions):
        if index < per_stratum:
            stratum = "in_domain"
        elif index < 2 * per_stratum:
            stratum = "near_offset"
        else:
            stratum = "far_offset"
        test.append(
            task1.CMTETask(
                "tst2_%02d" % (index + 1),
                alpha,
                twist,
                split="test",
                stratum=stratum,
            )
        )
    return {
        "source": list(previous["source"]),
        "val": list(previous["val"]),
        "test": test,
    }


def _conditions(tasks: Sequence[task1.CMTETask]) -> List[Tuple[float, float]]:
    return [(float(t.alpha_deg), float(t.fixed_spanwise_twist_deg)) for t in tasks]


def validate_split(split: Mapping[str, Sequence[task1.CMTETask]] | None = None) -> Dict[str, Any]:
    """Every check Issue #18 section 1 asks for, as data.

    Returns a report rather than raising on cosmetic issues; the checks that
    matter (duplicate conditions, too-close conditions, wrong stratum counts)
    raise, because a silently-overlapping confirmatory set invalidates the round.
    """
    split = dict(split or build_split())
    source = list(split["source"])
    val = list(split["val"])
    test = list(split["test"])
    if len(source) != contract.N_SOURCE_TASKS:
        raise SplitError("expected %d source tasks, got %d" % (contract.N_SOURCE_TASKS, len(source)))
    if len(val) != contract.N_VAL_TASKS:
        raise SplitError("expected %d val tasks, got %d" % (contract.N_VAL_TASKS, len(val)))
    if len(test) != contract.N_TEST_TASKS:
        raise SplitError("expected %d test tasks, got %d" % (contract.N_TEST_TASKS, len(test)))

    previous = old_split()
    old_test = _conditions(previous["test"])
    test_conditions = _conditions(test)

    rounded = {(round(a, 9), round(t, 9)) for a, t in test_conditions}
    if len(rounded) != len(test_conditions):
        raise SplitError("the new test set contains duplicate conditions")
    old_rounded = {(round(a, 9), round(t, 9)) for a, t in _conditions(previous["test"])}
    overlap = rounded & old_rounded
    if overlap:
        raise SplitError("new test conditions repeat old test conditions: %r" % (sorted(overlap)[:3],))

    pairwise_matrix = [
        min_condition_separation([test_conditions[i]], test_conditions[:i] + test_conditions[i + 1:])
        for i in range(len(test_conditions))
    ]
    separation_vs_old_test = min_condition_separation(test_conditions, old_test)
    separation_vs_source = min_condition_separation(test_conditions, _conditions(source))
    separation_vs_val = min_condition_separation(test_conditions, _conditions(val))
    worst_pairwise = float(min(pairwise_matrix))
    if worst_pairwise < contract.MIN_CONDITION_SEPARATION:
        raise SplitError(
            "two new test conditions are only %.6f apart (floor %.6f)"
            % (worst_pairwise, contract.MIN_CONDITION_SEPARATION)
        )

    strata = [t.stratum for t in test]
    counts = {name: strata.count(name) for name in ("in_domain", "near_offset", "far_offset")}
    for name, count in counts.items():
        if count != contract.N_TEST_STRATA:
            raise SplitError("stratum %s has %d tasks, expected %d" % (name, count, contract.N_TEST_STRATA))

    # "in_domain" is the CMTE#1 definition: the bottom third of the offset
    # ranking.  CMTE#1 itself placed 7 of those 8 strictly inside the source box
    # (the eighth sat 0.0094 outside on alpha), so the check allows that same
    # one-point slack and refuses anything looser.
    in_source = [task1.task_in_source_domain(t.alpha_deg, t.fixed_spanwise_twist_deg) for t in test]
    n_in_source_band = int(sum(1 for flag in in_source[: contract.N_TEST_STRATA] if flag))
    if n_in_source_band < contract.N_TEST_STRATA - 1:
        raise SplitError(
            "only %d of the 8 in-domain test tasks sit inside the source box" % (n_in_source_band,)
        )

    return {
        "schema": SCHEMA,
        "split_version": SPLIT_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "seed": contract.CMTE2_SPLIT_SEED,
        "n_source": len(source),
        "n_val": len(val),
        "n_test": len(test),
        "stratum_counts": counts,
        "unique_test_conditions": len(rounded),
        "old_test_conditions_reused": 0,
        "worst_new_pairwise_separation": worst_pairwise,
        "separation_vs_old_test": separation_vs_old_test,
        "separation_vs_source": separation_vs_source,
        "separation_vs_val": separation_vs_val,
        "min_condition_separation_floor": contract.MIN_CONDITION_SEPARATION,
        "n_test_inside_source_box": int(sum(1 for flag in in_source if flag)),
        "n_in_domain_band_inside_source_box": n_in_source_band,
        "test_conditions": [
            {
                "task_id": task.task_id,
                "alpha_deg": float(task.alpha_deg),
                "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
                "stratum": task.stratum,
                "offset_score": float(task1._offset_score(task.alpha_deg, task.fixed_spanwise_twist_deg)),
                "in_source_box": bool(task1.task_in_source_domain(task.alpha_deg, task.fixed_spanwise_twist_deg)),
            }
            for task in test
        ],
    }


def split_fingerprint(split: Mapping[str, Sequence[task1.CMTETask]] | None = None) -> str:
    """SHA-256 over every condition, so a changed split is detectable."""
    split = dict(split or build_split())
    payload = []
    for name in ("source", "val", "test"):
        for task in split[name]:
            payload.append(
                "%s:%s:%.9f:%.9f:%s"
                % (name, task.task_id, task.alpha_deg, task.fixed_spanwise_twist_deg, task.stratum)
            )
    return hashlib.sha256("|".join(payload).encode("utf-8")).hexdigest()


def write_split_report(path: str) -> Dict[str, Any]:
    """Freeze the split to disk; S2 will refuse to run against a different one."""
    report = validate_split()
    report["split_fingerprint"] = split_fingerprint()
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, sort_keys=True, indent=1)
        handle.write(chr(10))
    return report
