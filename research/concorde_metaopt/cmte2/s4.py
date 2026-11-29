"""S4: the primary route-A experiment on the 24 sealed test tasks.

Ice #18 section 5 fixes the shape of the primary A matrix: 24 test tasks x 4
arms x 5 paired repeats x 64 paid evaluations == 30,720, exactly the frozen S4
cap.  Unlike the S3A development matrix, the five repeats are not five
independent random restarts: the pre-registration section 2.1 freezes one
common optimisation seed (``S4_OPT_SEED``) so that every repeat of a given
(task, arm) walks the identical initial set, the identical candidate pool and
the identical GP-EI stream.  The only thing that changes between the five
repeats of a learning arm is the frozen model bundle the predictor was built
from, which is exactly what a paired repeat is supposed to isolate.

The stage refuses to run on anything but sealed ``tst2_`` tasks, asserts that
the matrix it is about to charge is exactly the frozen cap, and records the
optimisation seed next to the model seed in every trajectory payload.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence

from research.concorde_metaopt.cmte1 import contract as contract1

from . import arms_v2, contract, route_a2

SCHEMA = "cmte2.s4.v1"
S4_VERSION = "1.0.0"
STAGE = "S4"
TASK_SPLIT = "test"
BUDGET = int(contract.ROUTE_A_BUDGET)
REPEAT_SEEDS: tuple = tuple(int(value) for value in contract.MODEL_SEEDS)
S4_OPT_SEED = int(contract.CMTE1_SPLIT_SEED)


class S4Error(RuntimeError):
    """Raised when the S4 matrix does not match the frozen budget."""


def _write_json(path: str, payload: Mapping[str, Any]) -> str:
    import hashlib

    text = json.dumps(dict(payload), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def task_evaluate_fn(evaluator: Any, ledger: Any, task: Any, *, stage: str = STAGE, use_cache: bool = True):
    """Paid evaluator closure for one sealed test task at its frozen condition."""

    def _evaluate(design: Mapping[str, float]) -> Dict[str, Any]:
        return evaluator.evaluate(
            design,
            alpha_deg=task.alpha_deg,
            fixed_spanwise_twist_deg=task.fixed_spanwise_twist_deg,
            task_id=task.task_id,
            purpose="search",
            ledger=ledger,
            stage=stage,
            use_cache=use_cache,
        )

    return _evaluate


def _trajectory_row(result: Mapping[str, Any]) -> Dict[str, Any]:
    history = result.get("history") or []
    n_valid = sum(1 for row in history if row.get("status") == contract1.STATUS_VALID)
    return {
        "task_id": result["task_id"],
        "arm": result["arm"],
        "seed": int(result["seed"]),
        "model_seed": int(result.get("model_seed", result["seed"])),
        "optimisation_seed": int(result.get("optimisation_seed", result["seed"])),
        "budget": int(result["budget"]),
        "best_cl": result["best_cl"],
        "anytime_best_cl": result["anytime_best_cl"],
        "n_valid": int(n_valid),
        "n_failed": int(len(history) - n_valid),
        "wall_seconds": result["wall_seconds"],
        "initial_guided_kind": ((result.get("initial") or {}).get("guided_kind")),
        "termination_reason": result.get("termination_reason"),
    }


def requested_budget(split: Mapping[str, Sequence[Any]], *, arms: Sequence[str], seeds: Sequence[int], budget: int = BUDGET) -> int:
    return len(split[TASK_SPLIT]) * len(arms) * len(seeds) * int(budget)


def run_s4(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    bundles: Mapping[int, "arms_v2.ArmsBundleV2"],
    *,
    seeds: Sequence[int] = REPEAT_SEEDS,
    budget: int = BUDGET,
    arms: Sequence[str] = contract.ROUTE_A_ARMS,
    optimisation_seed: int = S4_OPT_SEED,
    require_full_cap: bool = True,
    resume: bool = True,
    progress=None,
) -> Dict[str, Any]:
    """Run the full (task x arm x model seed) matrix of the primary A stage."""
    arms_v2.validate_arms(arms)
    cap = int(contract.STAGE_BUDGETS[STAGE])
    expected = requested_budget(split, arms=arms, seeds=seeds, budget=budget)
    if expected > cap:
        raise S4Error("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    if require_full_cap and expected != cap:
        raise S4Error("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    missing = [int(seed) for seed in seeds if int(seed) not in bundles]
    if missing:
        raise S4Error("no frozen route-A bundle for model seed(s) %s" % (missing,))
    tasks = list(split[TASK_SPLIT])
    leaked = [task.task_id for task in tasks if not str(task.task_id).startswith("tst2_")]
    if leaked:
        raise S4Error(
            "S4 runs on the sealed test split only; non-test task(s) leaked in: %s" % (leaked,)
        )
    os.makedirs(root_dir, exist_ok=True)
    trajectory_dir = os.path.join(root_dir, "trajectories")
    os.makedirs(trajectory_dir, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    done = 0
    total = len(tasks) * len(arms) * len(seeds)
    for task in tasks:
        evaluate = task_evaluate_fn(evaluator, ledger, task)
        for arm in arms:
            for seed in seeds:
                path = os.path.join(
                    trajectory_dir, "%s__%s__%d.json" % (task.task_id, arm, int(seed))
                )
                if resume and os.path.exists(path):
                    with open(path, "r", encoding="utf-8") as handle:
                        cached = json.load(handle)
                    rows.append(_trajectory_row(cached))
                    done += 1
                    if progress is not None:
                        progress(
                            {
                                "stage": STAGE,
                                "done": done,
                                "total": total,
                                "task_id": task.task_id,
                                "arm": arm,
                                "seed": int(seed),
                                "best_cl": cached.get("best_cl"),
                                "resumed": True,
                                "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                            }
                        )
                    continue
                bundle = bundles[int(seed)]
                predictor = arms_v2.build_predictor(arm, bundle)
                trajectory = route_a2.run_trajectory(
                    arm,
                    task,
                    evaluate,
                    predictor=predictor,
                    model_seed=int(seed),
                    optimisation_seed=int(optimisation_seed),
                    budget=int(budget),
                )
                payload = route_a2.trajectory_payload(trajectory, schema=SCHEMA)
                payload["stage"] = STAGE
                payload["split"] = TASK_SPLIT
                payload["model_seed"] = int(seed)
                payload["optimisation_seed"] = int(optimisation_seed)
                payload["predictor"] = None if predictor is None else predictor.info()
                _write_json(path, payload)
                rows.append(_trajectory_row(payload))
                done += 1
                if progress is not None:
                    progress(
                        {
                            "stage": STAGE,
                            "done": done,
                            "total": total,
                            "task_id": task.task_id,
                            "arm": arm,
                            "seed": int(seed),
                            "best_cl": trajectory.best_cl(),
                            "resumed": False,
                            "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                        }
                    )
    summary = {
        "schema": SCHEMA,
        "s4_version": S4_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "stage": STAGE,
        "split": TASK_SPLIT,
        "budget": int(budget),
        "seeds": [int(value) for value in seeds],
        "optimisation_seed": int(optimisation_seed),
        "arms": list(arms),
        "n_tasks": len(tasks),
        "rows": rows,
        "n_trajectories": len(rows),
        "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
        "ledger_consistency": ledger.assert_consistent(),
    }
    summary["summary_sha256"] = _write_json(os.path.join(root_dir, "s4_summary.json"), summary)
    charged = int(ledger.per_stage_charged.get(STAGE, 0))
    if require_full_cap and charged != cap:
        raise S4Error("%s charged %d, frozen cap is %d" % (STAGE, charged, cap))
    return summary


def make_progress():
    def _report(payload: Mapping[str, Any]) -> None:
        print("[%s] %s" % (STAGE, json.dumps(dict(payload), sort_keys=True)), flush=True)

    return _report

