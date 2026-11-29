"""S3A: route-A development validation on the eight validation tasks.

Eight validation tasks x four arms x two independent model seeds x 64 paid
evaluations == 4,096, exactly the frozen S3A cap.  The two repeats are two
independently trained models (seeds 7 and 19), not two restarts of the same
model: issue #18 section 5 asks for paired repeats driven by independent
training seeds, so a bundle is built once per model seed and every arm of
that seed is conditioned on the very same frozen expert pair.

This stage only touches validation tasks.  The 24 new test tasks stay sealed
until S4, which needs the pre-registration and the independent review GO.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence

from research.concorde_metaopt.cmte1 import contract as contract1

from . import arms_v2, contract, models, route_a as route_a_mod

SCHEMA = "cmte2.s3a.v1"
S3A_VERSION = "1.0.0"
STAGE = "S3A"
TASK_SPLIT = "val"
BUDGET = int(contract.ROUTE_A_BUDGET)
REPEAT_SEEDS: tuple = tuple(int(value) for value in contract.MODEL_SEEDS[:2])


class S3AError(RuntimeError):
    """Raised when the S3A matrix does not match the frozen budget."""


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
    """Paid evaluator closure for one task at its frozen condition."""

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


def run_s3a(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    bundles: Mapping[int, "arms_v2.ArmsBundleV2"],
    *,
    seeds: Sequence[int] = REPEAT_SEEDS,
    budget: int = BUDGET,
    arms: Sequence[str] = contract.ROUTE_A_ARMS,
    require_full_cap: bool = True,
    progress=None,
) -> Dict[str, Any]:
    """Run the full (task x arm x repeat) matrix of the S3A development stage."""
    arms_v2.validate_arms(arms)
    cap = int(contract.STAGE_BUDGETS[STAGE])
    expected = requested_budget(split, arms=arms, seeds=seeds, budget=budget)
    if expected > cap:
        raise S3AError("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    if require_full_cap and expected != cap:
        raise S3AError("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    missing = [int(seed) for seed in seeds if int(seed) not in bundles]
    if missing:
        raise S3AError("no frozen route-A bundle for model seed(s) %s" % (missing,))
    tasks = list(split[TASK_SPLIT])
    if any(str(task.task_id).startswith("tst2_") for task in tasks):
        raise S3AError("S3A runs on validation tasks only; a sealed test task leaked in")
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
                bundle = bundles[int(seed)]
                predictor = arms_v2.build_predictor(arm, bundle)
                trajectory = route_a_mod.run_trajectory(
                    arm,
                    task,
                    evaluate,
                    predictor=predictor,
                    seed=int(seed),
                    budget=int(budget),
                )
                payload = trajectory.to_dict()
                payload["schema"] = SCHEMA
                payload["stage"] = STAGE
                payload["split"] = TASK_SPLIT
                payload["model_seed"] = int(seed)
                payload["predictor"] = None if predictor is None else predictor.info()
                path = os.path.join(trajectory_dir, "%s__%s__%d.json" % (task.task_id, arm, int(seed)))
                _write_json(path, payload)
                rows.append(_trajectory_row(trajectory.to_dict()))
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
                            "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                        }
                    )
    summary = {
        "schema": SCHEMA,
        "s3a_version": S3A_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "stage": STAGE,
        "split": TASK_SPLIT,
        "budget": int(budget),
        "seeds": [int(value) for value in seeds],
        "arms": list(arms),
        "n_tasks": len(tasks),
        "rows": rows,
        "n_trajectories": len(rows),
        "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
        "ledger_consistency": ledger.assert_consistent(),
    }
    summary["summary_sha256"] = _write_json(
        os.path.join(root_dir, "%s_summary.json" % STAGE.lower()), summary
    )
    charged = int(ledger.per_stage_charged.get(STAGE, 0))
    if require_full_cap and charged != cap:
        raise S3AError("%s charged %d, frozen cap is %d" % (STAGE, charged, cap))
    return summary


def make_progress():
    def _report(payload: Mapping[str, Any]) -> None:
        print("[%s] %s" % (STAGE, json.dumps(dict(payload), sort_keys=True)), flush=True)

    return _report