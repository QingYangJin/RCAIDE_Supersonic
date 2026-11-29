"""Route-A trajectory runner with the model seed and the optimisation seed split.

Issue #18 section 5 asks the primary A experiment to pair five repeats that
differ only in the *model* trained on them, sharing one common optimisation
seed.  The inherited CMTE#1 runner uses a single seed for four different
jobs: the initial-set pool, the five support points, the three exploration
points and the GP-EI random stream.  Passing a model seed into it therefore
changes the optimiser as well, which is what S3A did on the development tasks
and what the pre-registration section 2.1 promises S4 will not do.

The cleanest way to honour that promise without forking the audited BO
plumbing is to call the inherited runner with the *optimisation* seed - so
every random decision inside the trajectory is drawn from the frozen common
stream - and then relabel the trajectory with the model seed that produced
its predictor.  The trajectory records both numbers: ``seed`` stays the model
seed (so the downstream analysis pairs repeats exactly as it always has) and
``optimisation_seed`` records the actual random stream.

Nothing in S3A changes: that stage still calls the single-seed adapter in
``cmte2.route_a``.  Only S4 (and any later stage that needs the decoupling)
uses this module.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Mapping, Optional

from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte1 import route_a as route_a1

from . import contract, route_a as route_a_mod

SCHEMA = "cmte2.route_a2.v1"
ROUTE_A2_VERSION = "1.0.0"

#: The optimisation seed frozen by the pre-registration for the primary A
#: experiment.  It is the CMTE#1/#2 split seed, i.e. the seed the whole
#: campaign already treats as its canonical random stream.
DEFAULT_OPTIMISATION_SEED = int(contract.CMTE1_SPLIT_SEED)


class RouteA2Error(RuntimeError):
    """Raised when a trajectory cannot be run with split seeds."""


def run_trajectory(
    arm: str,
    task: Any,
    evaluate_fn: Callable[[Mapping[str, float]], Mapping[str, Any]],
    *,
    predictor: Any = None,
    model_seed: int = 20261129,
    optimisation_seed: int = DEFAULT_OPTIMISATION_SEED,
    budget: int = contract.ROUTE_A_BUDGET,
    on_initial_set: Optional[Callable[[Any], None]] = None,
):
    """Run one arm on one task with the model seed decoupled from the stream.

    The inherited runner is called with ``optimisation_seed``; its trajectory
    is then relabelled with ``model_seed`` (which is what identifies the
    frozen bundle the predictor came from).  The two numbers are kept apart in
    the payload so a reader can always tell which one drove what.
    """
    mapped = route_a_mod.cmte1_arm(arm)
    stream_seed = int(optimisation_seed)
    if stream_seed < 0:
        raise RouteA2Error("optimisation seed must be non-negative, got %d" % stream_seed)
    started = time.perf_counter()
    trajectory = route_a1.run_trajectory(
        mapped,
        task,
        evaluate_fn,
        predictor=predictor,
        seed=stream_seed,
        budget=int(budget),
        on_initial_set=on_initial_set,
    )
    elapsed = time.perf_counter() - started
    trajectory.arm = arm
    if trajectory.initial is not None:
        trajectory.initial = dict(trajectory.initial)
        trajectory.initial["arm"] = arm
    # The inherited runner already timed the work; keep its number, it is the
    # paid part of the trajectory and must not be rewritten.
    trajectory.seed = int(model_seed)
    trajectory.optimisation_seed = stream_seed
    trajectory.route_a2_seconds = float(elapsed)
    return trajectory


def trajectory_payload(trajectory: Any, *, schema: str = SCHEMA) -> Dict[str, Any]:
    """``to_dict`` plus the optimisation seed that actually drove the run."""
    payload = trajectory.to_dict()
    payload["schema"] = schema
    payload["seed"] = int(trajectory.seed)
    payload["model_seed"] = int(trajectory.seed)
    payload["optimisation_seed"] = int(getattr(trajectory, "optimisation_seed", trajectory.seed))
    return payload


def summarise_trajectory(trajectory: Any) -> Dict[str, Any]:
    payload = route_a1.summarise_trajectory(trajectory)
    payload["arm"] = trajectory.arm
    payload["model_seed"] = int(trajectory.seed)
    payload["optimisation_seed"] = int(getattr(trajectory, "optimisation_seed", trajectory.seed))
    return payload


def initial_set_size() -> int:
    return int(route_a1.INIT_TOTAL)

