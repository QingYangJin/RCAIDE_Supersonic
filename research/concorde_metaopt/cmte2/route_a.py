"""Route-A trajectory machinery for CMTE#2, inherited bit for bit from CMTE#1.

Issue #18 section 3 keeps the route-A protocol unchanged: 64 paid evaluations
per trajectory, five shared support points, eight model-guided design points,
three common exploration points, and the same GP-EI backend after the
sixteenth paid sample.  Only the four arm *labels* differ from CMTE#1 (this
round has no equal-weight, stacking or two-JT arm).  Duplicating three hundred
lines of BO plumbing would create two implementations that could drift apart,
so this module is an explicit adapter: it maps the four CMTE#2 arm labels onto
their exact CMTE#1 structural counterparts, runs the audited CMTE#1 code, and
renames the trajectory back to the CMTE#2 label.

The mapping is purely structural, never behavioural:

    SOBOL_BO     -> SOBOL      (the non-learning reference)
    COND_JT_BO   -> COND_JT    (conditional JT only)
    COND_MAML_BO -> COND_MAML  (conditional Full MAML only)
    CMTE_V2_BO   -> CMTE       (the gated two-expert fusion)

The protocol constants are asserted equal at import time, so an anytime curve
from this round means exactly what it meant in CMTE#1.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Mapping, Optional

from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte1 import route_a as route_a1

from . import contract

SCHEMA = "cmte2.route_a.v1"
ROUTE_A_VERSION = "1.0.0"

ARM_NAME_MAP: Dict[str, str] = {
    contract.ARM_SOBOL: contract1.ARM_SOBOL,
    contract.ARM_COND_JT: contract1.ARM_COND_JT,
    contract.ARM_COND_MAML: contract1.ARM_COND_MAML,
    contract.ARM_CMTE: contract1.ARM_CMTE,
}


class RouteA2Error(RuntimeError):
    """Raised when the inherited route-A protocol cannot be applied as-is."""


def _assert_protocol_parity() -> None:
    """Refuse to run if the two campaigns stopped agreeing on the protocol."""
    pairs = (
        ("ROUTE_A_CHECKPOINTS", tuple(contract.ROUTE_A_CHECKPOINTS), tuple(contract1.ROUTE_A_CHECKPOINTS)),
        ("ROUTE_A_BUDGET", int(contract.ROUTE_A_BUDGET), int(contract1.ROUTE_A_BUDGET)),
        ("INIT_POINTS", int(contract.INIT_POINTS), int(route_a1.INIT_TOTAL)),
        ("INIT_GUIDED_POINTS", int(contract.INIT_GUIDED_POINTS), int(route_a1.INIT_GUIDED)),
        ("INIT_EXPLORE_POINTS", int(contract.INIT_EXPLORE_POINTS), int(route_a1.INIT_EXPLORE)),
        ("INIT_BASELINE_POINTS", int(contract.INIT_BASELINE_POINTS), int(route_a1.INIT_SUPPORT)),
        ("CANDIDATE_POOL_SIZE", int(contract.CANDIDATE_POOL_SIZE), int(route_a1.POOL_SIZE)),
    )
    for name, mine, inherited in pairs:
        if mine != inherited:
            raise RouteA2Error(
                "route-A protocol drifted for %s: CMTE#2 declares %r, CMTE#1 machinery uses %r"
                % (name, mine, inherited)
            )


_assert_protocol_parity()


def cmte1_arm(arm: str) -> str:
    """The CMTE#1 structural counterpart of a CMTE#2 route-A arm label."""
    if arm not in contract.ROUTE_A_ARMS:
        raise RouteA2Error("unknown route-A arm %r for this campaign" % (arm,))
    return ARM_NAME_MAP[arm]


def run_trajectory(
    arm: str,
    task: Any,
    evaluate_fn: Callable[[Mapping[str, float]], Mapping[str, Any]],
    *,
    predictor: Any = None,
    seed: int = 20261129,
    budget: int = contract.ROUTE_A_BUDGET,
    on_initial_set: Optional[Callable[[Any], None]] = None,
):
    """Run one arm on one task and relabel the trajectory for this campaign."""
    mapped = cmte1_arm(arm)
    trajectory = route_a1.run_trajectory(
        mapped,
        task,
        evaluate_fn,
        predictor=predictor,
        seed=int(seed),
        budget=int(budget),
        on_initial_set=on_initial_set,
    )
    trajectory.arm = arm
    if trajectory.initial is not None:
        trajectory.initial = dict(trajectory.initial)
        trajectory.initial["arm"] = arm
    return trajectory


def summarise_trajectory(trajectory: Any) -> Dict[str, Any]:
    payload = route_a1.summarise_trajectory(trajectory)
    payload["arm"] = trajectory.arm
    return payload


def initial_set_size() -> int:
    return int(route_a1.INIT_TOTAL)
