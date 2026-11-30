"""S6: the B main experiment on the twelve frozen sealed test tasks.

S6 is the confirmatory route-B stage.  It reuses the frozen route-B machinery of
the S3B development matrix unchanged - the paid memo lookup, the conditioned
expert score, the paid-support adaptation, the GP-EI reference and the two
trained policy bodies - and changes only what pre-registration section 1.4 froze:

* the tasks are the twelve sealed test conditions (tst2_01 .. tst2_08 plus
  tst2_12, tst2_13, tst2_16, tst2_10), not the eight validation tasks;
* the repeats are the three model seeds (7, 19, 43); each seed also drives the
  rollout random stream, so this is a joint repeat and must be disclosed as one;
* the frozen charge is 12 x 6 x 3 x 96 = 20,736 evaluations.

The contrast adapter renames the four frozen families into the shape the
decision cascade reads, and the integrity gate refuses to classify a matrix that
lost a rollout, charged anything but the frozen cap or leaked a non-test task.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import contract, decision, route_b, s3b

SCHEMA = "cmte2.s6.v1"
S6_VERSION = "1.0.0"
STAGE = "S6"
TASK_SPLIT = "test"
TASK_IDS: Tuple[str, ...] = (
    "tst2_01",
    "tst2_02",
    "tst2_03",
    "tst2_04",
    "tst2_05",
    "tst2_06",
    "tst2_07",
    "tst2_08",
    "tst2_12",
    "tst2_13",
    "tst2_16",
    "tst2_10",
)
GROUPS: Tuple[str, ...] = tuple(contract.ROUTE_B_GROUPS)
REPEAT_SEEDS: Tuple[int, ...] = tuple(int(value) for value in contract.MODEL_SEEDS[:3])
BUDGET = int(contract.ROUTE_B_BUDGET)
POLICY_SEED = int(s3b.POLICY_SEED)
BANK_SEED = int(s3b.BANK_SEED)


class S6Error(RuntimeError):
    """Raised when the S6 matrix would drift from the frozen protocol."""


def requested_budget(
    *,
    tasks: Sequence[str] = TASK_IDS,
    groups: Sequence[str] = GROUPS,
    seeds: Sequence[int] = REPEAT_SEEDS,
    budget: int = BUDGET,
) -> int:
    return len(tasks) * len(groups) * len(seeds) * int(budget)


def frozen_tasks(split: Mapping[str, Sequence[Any]], *, task_ids: Sequence[str] = TASK_IDS) -> List[Any]:
    """The twelve frozen test tasks, in the order pre-registration fixed."""
    by_id = {str(task.task_id): task for task in split[TASK_SPLIT]}
    missing = [task_id for task_id in task_ids if task_id not in by_id]
    if missing:
        raise S6Error("S6 task(s) %s are not in the test split" % (missing,))
    selected = [by_id[str(task_id)] for task_id in task_ids]
    leaked = [str(task.task_id) for task in selected if not str(task.task_id).startswith("tst2_")]
    if leaked:
        raise S6Error("S6 runs on the sealed test split only; non-test task(s) %s" % (leaked,))
    return selected


def _write_json(path: str, payload: Mapping[str, Any]) -> str:
    text = json.dumps(
        dict(payload), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False
    ) + "\n"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_progress():
    def _report(payload: Mapping[str, Any]) -> None:
        print("[%s] %s" % (STAGE, json.dumps(dict(payload), sort_keys=True)), flush=True)

    return _report


def _trajectory_path(root_dir: str, task_id: str, group: str, seed: int) -> str:
    return os.path.join(root_dir, "trajectories", "%s__%s__%d.json" % (task_id, group, int(seed)))


def run_s6(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    bundles: Mapping[int, "s3b.arms_v2.ArmsBundleV2"],
    trained: Mapping[str, Mapping[str, Any]],
    *,
    seeds: Sequence[int] = REPEAT_SEEDS,
    groups: Sequence[str] = GROUPS,
    task_ids: Sequence[str] = TASK_IDS,
    budget: int = BUDGET,
    source_scale: float = 1.0,
    require_full_cap: bool = True,
    progress: Optional[Callable[[Mapping[str, Any]], None]] = None,
    evaluate_fn_factory: Optional[Callable[[Any], Callable[[Mapping[str, float]], Mapping[str, Any]]]] = None,
    resume: bool = True,
) -> Dict[str, Any]:
    """Run the full (task x group x repeat) S6 matrix on the sealed test tasks."""
    for group in groups:
        route_b.validate_group(group)
    cap = int(contract.STAGE_BUDGETS[STAGE])
    expected = requested_budget(tasks=task_ids, groups=groups, seeds=seeds, budget=int(budget))
    if expected > cap or (require_full_cap and expected != cap):
        raise S6Error("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    missing = [int(seed) for seed in seeds if int(seed) not in bundles]
    if missing:
        raise S6Error("no frozen route-A bundle for model seed(s) %s" % (missing,))
    if "META_OBJECTIVE" not in trained or "SUPERVISED_IMITATION" not in trained:
        raise S6Error("route-B needs both trained policy bodies (META_OBJECTIVE, SUPERVISED_IMITATION)")
    tasks = frozen_tasks(split, task_ids=task_ids)
    os.makedirs(os.path.join(root_dir, "trajectories"), exist_ok=True)
    rows: List[Dict[str, Any]] = []
    results: List["route_b.RolloutResult"] = []
    total = len(tasks) * len(groups) * len(seeds)
    done = 0
    for task in tasks:
        if evaluate_fn_factory is None:
            from .s3a import task_evaluate_fn

            evaluate_fn = task_evaluate_fn(evaluator, ledger, task, stage=STAGE)
        else:
            evaluate_fn = evaluate_fn_factory(task)
        for group in groups:
            for seed in seeds:
                path = _trajectory_path(root_dir, task.task_id, group, int(seed))
                if resume and os.path.exists(path):
                    with open(path, "r", encoding="utf-8") as handle:
                        payload = json.load(handle)
                    results.append(s3b._result_from_payload(payload))
                    rows.append(dict(payload.get("row") or {}))
                    done += 1
                    continue
                start = time.time()
                result, adaptation, bonus_info = s3b._run_one_group(
                    group,
                    task,
                    evaluate_fn,
                    bundles[int(seed)],
                    trained=trained,
                    seed=int(seed),
                    budget=int(budget),
                    source_scale=float(source_scale),
                )
                wall = time.time() - start
                row = s3b._row_summary(
                    result,
                    task_id=task.task_id,
                    group=group,
                    model_seed=int(seed),
                    policy_seed=POLICY_SEED,
                    adaptation=adaptation,
                    bonus_info=bonus_info,
                    wall_seconds=wall,
                )
                payload = s3b._trajectory_payload(
                    result,
                    stage=STAGE,
                    split_name=TASK_SPLIT,
                    model_seed=int(seed),
                    extra={
                        "warmup_points": int(s3b.WARMUP_POINTS),
                        "candidate_pool": int(contract.ROUTE_B_CANDIDATE_POOL),
                        "policy_seed": POLICY_SEED,
                        "adaptation_steps": int(s3b.ADAPTATION_STEPS),
                        "adaptation_lr": float(s3b.ADAPTATION_LR),
                        "score_scale": float(contract.ROUTE_B_MODEL_BONUS),
                        "action_set": int(contract.ROUTE_B_ACTION_SET),
                        "repeat_kind": "JOINT_MODEL_AND_ROLLOUT_SEED",
                    },
                )
                payload["schema"] = SCHEMA
                payload["row"] = row
                payload["score_diagnostics"] = None if bonus_info is None else dict(bonus_info)
                _write_json(path, payload)
                rows.append(row)
                results.append(result)
                done += 1
                if progress is not None:
                    progress(
                        {
                            "stage": STAGE,
                            "done": done,
                            "total": total,
                            "task_id": task.task_id,
                            "group": group,
                            "seed": int(seed),
                            "best_cl": result.best_cl,
                            "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                        }
                    )
    summary = {
        "schema": SCHEMA,
        "s6_version": S6_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "stage": STAGE,
        "split": TASK_SPLIT,
        "task_ids": [str(task.task_id) for task in tasks],
        "budget": int(budget),
        "seeds": [int(value) for value in seeds],
        "groups": list(groups),
        "n_tasks": len(tasks),
        "n_rollouts": len(rows),
        "rows": rows,
        "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
        "ledger_consistency": ledger.assert_consistent(),
        "source_scale": float(source_scale),
        "repeat_kind": "JOINT_MODEL_AND_ROLLOUT_SEED",
        "policy_seed": POLICY_SEED,
        "bank_seed": BANK_SEED,
        "protocol": {
            "warmup_points": int(s3b.WARMUP_POINTS),
            "candidate_pool": int(contract.ROUTE_B_CANDIDATE_POOL),
            "action_set": int(contract.ROUTE_B_ACTION_SET),
            "policy_seed": POLICY_SEED,
            "adaptation_steps": int(s3b.ADAPTATION_STEPS),
            "adaptation_lr": float(s3b.ADAPTATION_LR),
            "score_scale": float(contract.ROUTE_B_MODEL_BONUS),
            "minimum_score_support": int(s3b.MIN_SUPPORT_FOR_SCORE),
            "gp_length_scale": float(s3b.GP_LENGTH_SCALE),
            "gp_xi": float(s3b.GP_XI),
            "group_arm": dict(s3b.GROUP_ARM),
        },
        "a5_disclosure": (
            "The six-group B main experiment is implemented by the same author as the "
            "rest of the campaign; no independent executor has signed this stage, so S6 "
            "is evidence produced under the single-executor limitation disclosed in the "
            "pre-registration, not an independent review PASS."
        ),
    }
    if results:
        summary["group_summary"] = route_b.summarise_rollouts(results)["groups"]
        summary["contrasts"] = s3b.group_contrast_family(results)
        summary["provenance"] = s3b.provenance_summary(results)
    summary["summary_sha256"] = _write_json(
        os.path.join(root_dir, "%s_summary.json" % STAGE.lower()), summary
    )
    charged = int(ledger.per_stage_charged.get(STAGE, 0))
    if require_full_cap and charged != cap:
        raise S6Error("%s charged %d, frozen cap is %d" % (STAGE, charged, cap))
    return summary


PRIMARY_LABELS: Tuple[str, ...] = (
    "%s - %s" % (contract.ROUTE_B_GROUPS[3], contract.ROUTE_B_GROUPS[1]),
    "%s - %s" % (contract.ROUTE_B_GROUPS[3], contract.ROUTE_B_GROUPS[2]),
)
DESCRIPTIVE_LABELS: Tuple[str, ...] = (
    "%s - %s" % (contract.ROUTE_B_GROUPS[3], contract.ROUTE_B_GROUPS[0]),
    "%s - %s" % (contract.ROUTE_B_GROUPS[3], contract.ROUTE_B_GROUPS[4]),
    "%s - %s" % (contract.ROUTE_B_GROUPS[3], contract.ROUTE_B_GROUPS[5]),
)


def _label(block: Mapping[str, Any]) -> str:
    return "%s - %s" % (block.get("left"), block.get("right"))


def decision_contrasts(contrasts: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Re-key the frozen contrast families the way the cascade reads them."""
    out: Dict[str, Dict[str, Any]] = {}
    for family, endpoint in (
        ("primary_anytime_area", "anytime_area"),
        ("primary_best_cl", "best_cl"),
    ):
        blocks = contrasts.get(family, {}).get("blocks") or {}
        for block in blocks.values():
            if block.get("mean_difference") is None:
                continue
            out.setdefault(_label(block), {})[endpoint] = dict(block)
    missing = [label for label in PRIMARY_LABELS if label not in out]
    if missing:
        raise S6Error("primary contrast(s) %s are missing from the S6 matrix" % (missing,))
    return out


def integrity_problems(
    summary: Mapping[str, Any],
    *,
    expected_tasks: int = len(TASK_IDS),
    expected_groups: int = len(GROUPS),
    expected_repeats: int = len(REPEAT_SEEDS),
    budget: int = BUDGET,
    expected_charge: int = int(contract.STAGE_BUDGETS["S6"]),
    frozen_ids: Sequence[str] = TASK_IDS,
    expected_seeds: Optional[Sequence[int]] = None,
) -> List[str]:
    problems: List[str] = []
    consistency = summary.get("ledger_consistency") or {}
    for item in consistency.get("problems") or []:
        problems.append("ledger: %s" % (item,))
    if int(summary.get("charged", -1)) != int(expected_charge):
        problems.append(
            "S6 charged %r, the frozen cap is %d" % (summary.get("charged"), int(expected_charge))
        )
    expected_rollouts = int(expected_tasks) * int(expected_groups) * int(expected_repeats)
    if int(summary.get("n_rollouts", 0)) != expected_rollouts:
        problems.append(
            "S6 recorded %r rollouts, expected %d"
            % (summary.get("n_rollouts"), expected_rollouts)
        )
    if int(summary.get("n_tasks", 0)) != int(expected_tasks):
        problems.append("S6 covered %r tasks, expected %d" % (summary.get("n_tasks"), int(expected_tasks)))
    if sorted(summary.get("task_ids") or []) != sorted(frozen_ids):
        problems.append("S6 task set is not the twelve frozen test conditions")
    if set(summary.get("groups") or []) != set(GROUPS):
        problems.append("S6 group set is not the frozen six")
    wanted_seeds = list(REPEAT_SEEDS if expected_seeds is None else expected_seeds)
    if [int(value) for value in summary.get("seeds") or []] != [int(value) for value in wanted_seeds]:
        problems.append("S6 repeats are not the frozen three model seeds")
    if int(summary.get("budget", -1)) != int(budget):
        problems.append("S6 rollouts spent %r evaluations, expected %d" % (summary.get("budget"), int(budget)))
    rows = summary.get("rows") or []
    n_failed = sum(int(row.get("n_invalid") or 0) for row in rows)
    total = int(summary.get("n_rollouts", 0)) * int(summary.get("budget", 0))
    if total and (float(n_failed) / float(total)) > 0.01:
        problems.append(
            "S6 failed %d of %d paid evaluations, above the 1%% stop rule" % (n_failed, total)
        )
    return problems


def analyse_s6(
    root_dir: str,
    summary: Optional[Mapping[str, Any]] = None,
    *,
    resamples: int = int(contract.BOOTSTRAP_RESAMPLES),
    seed: int = int(contract.CMTE1_SPLIT_SEED),
    expected_tasks: int = len(TASK_IDS),
    expected_repeats: int = len(REPEAT_SEEDS),
    budget: int = BUDGET,
    expected_charge: int = int(contract.STAGE_BUDGETS["S6"]),
    frozen_ids: Sequence[str] = TASK_IDS,
    expected_seeds: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Full S6 payload: group summary, frozen families, integrity gate and verdict."""
    if summary is None:
        path = os.path.join(root_dir, "s6_summary.json")
        if not os.path.exists(path):
            raise S6Error("no S6 summary at %s" % (path,))
        with open(path, "r", encoding="utf-8") as handle:
            summary = json.load(handle)
    trajectory_dir = os.path.join(root_dir, "trajectories")
    results: List["route_b.RolloutResult"] = []
    payloads: List[Dict[str, Any]] = []
    for name in sorted(os.listdir(trajectory_dir)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(trajectory_dir, name), "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if str(payload.get("stage")) != STAGE:
            raise S6Error("trajectory %s belongs to stage %r, expected %r" % (name, payload.get("stage"), STAGE))
        payloads.append(payload)
        results.append(s3b._result_from_payload(payload))
    contrasts = s3b.group_contrast_family(results, resamples=int(resamples))
    problems = integrity_problems(
        summary,
        expected_tasks=int(expected_tasks),
        expected_repeats=int(expected_repeats),
        budget=int(budget),
        expected_charge=int(expected_charge),
        frozen_ids=frozen_ids,
        expected_seeds=expected_seeds,
    )
    if len(results) != int(summary.get("n_rollouts", -1)):
        problems.append(
            "S6 trajectory files (%d) disagree with the summary (%r)"
            % (len(results), summary.get("n_rollouts"))
        )
    verdict = decision.classify(
        decision_contrasts(contrasts), primary=PRIMARY_LABELS, integrity_problems=problems
    )
    out: Dict[str, Any] = {
        "schema": "cmte2.s6_analysis.v1",
        "s6_analysis_version": "1.0.0",
        "campaign_id": contract.CAMPAIGN_ID,
        "stage": STAGE,
        "split": TASK_SPLIT,
        "root_dir": root_dir,
        "n_trajectories": len(results),
        "n_tasks": len({result.task_id for result in results}),
        "budget": int(budget),
        "seeds": [int(value) for value in REPEAT_SEEDS],
        "groups": list(GROUPS),
        "group_summary": route_b.summarise_rollouts(results)["groups"],
        "contrasts": contrasts,
        "provenance": s3b.provenance_summary(results),
        "matched_pairs": {
            str(payload.get("task_id")): sorted(
                {str(other.get("group")) for other in payloads if other.get("task_id") == payload.get("task_id")}
            )
            for payload in payloads
        },
        "integrity_problems": problems,
        "decision": verdict,
        "charge": {
            "charged": summary.get("charged"),
            "cap": int(contract.STAGE_BUDGETS["S6"]),
            "model_seeds": summary.get("seeds"),
        },
        "summary_sha256": summary.get("summary_sha256"),
    }
    out["analysis_sha256"] = _write_json(
        os.path.join(root_dir, "s6_analysis.json"), out
    )
    return out