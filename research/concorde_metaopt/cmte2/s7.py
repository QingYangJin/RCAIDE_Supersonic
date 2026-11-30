"""S7: the frozen A x B cross on the twelve sealed test tasks.

S7 is a mechanism probe, not a second primary experiment.  The pre-registration
(docs/planning/cmte_2_preregistration.md sections 1.4, 2.3 and 4.3) freezes twelve
test tasks, three joint model/rollout repeats, two new cells and a three-member Holm
family:

* A0B0 -- Sobol warm start, GP-EI acquisition       == the S6 B0 trajectory
* A0B1 -- Sobol warm start, CMTE-scored meta policy == the S6 B3 trajectory
* A1B0 -- CMTE warm start, GP-EI acquisition        (paid here)
* A1B1 -- CMTE warm start, CMTE-scored meta policy   (paid here)

The matched A0 cells are reused verbatim from S6 and are never re-charged, so the
stage costs exactly 12 * 2 * 3 * 96 == 6,912 attempts, the frozen S7 cap.  S7
therefore answers one question only: does a CMTE-guided first sixteen designs change
what either acquisition rule can reach with the same remaining eighty purchases?
Its read-out never overrides the S4 and S6 acceptance verdicts.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import route_a as route_a1
from research.concorde_metaopt.cmte1 import stats as stats_mod

from . import arms_v2, contract, route_a, route_b, s3b, s6

SCHEMA = "cmte2.s7.v1"
S7_VERSION = "1.0.0"
STAGE = "S7"
TASK_SPLIT = "test"
TASK_IDS: tuple = tuple(s6.TASK_IDS)
NEW_GROUPS: tuple = tuple(contract.AB_NEW_GROUPS)
CONTROL_GROUPS: tuple = ("A0_B0", "A0_B1")
ALL_GROUPS: tuple = ("A0_B0", "A1_B0", "A0_B1", "A1_B1")
REPEAT_SEEDS: tuple = tuple(s6.REPEAT_SEEDS)
BUDGET = int(s6.BUDGET)
POLICY_SEED = int(s6.POLICY_SEED)
BANK_SEED = int(s6.BANK_SEED)
SCORE_SCALE = float(contract.ROUTE_B_MODEL_BONUS)
ADAPTATION_STEPS = int(s3b.ADAPTATION_STEPS)
ADAPTATION_LR = float(s3b.ADAPTATION_LR)
WARMUP_POINTS = int(s3b.WARMUP_POINTS)
CANDIDATE_POOL = int(contract.ROUTE_B_CANDIDATE_POOL)
MEANINGFUL_ANYTIME_AREA = float(contract.MEANINGFUL_ANYTIME_AREA)
NONINFERIORITY_MARGIN = float(contract.NONINFERIORITY_MARGIN_BEST_CL)
ALPHA = float(contract.ALPHA_LEVEL)
MAX_FAILED_FRACTION = 0.01
BOOTSTRAP_RESAMPLES = int(contract.BOOTSTRAP_RESAMPLES)
SPLIT_SEED = int(contract.CMTE1_SPLIT_SEED)

# Which S6 group each reused A0 cell comes from: B0 is the GP-EI reference and B3
# the CMTE-scored meta policy, exactly as section 4.3 names them.
CONTROL_SOURCE_GROUP = {"A0_B0": s6.GROUPS[0], "A0_B1": s6.GROUPS[3]}


class S7Error(RuntimeError):
    """Raised when S7 would leave the frozen protocol."""


def requested_budget(
    *,
    tasks: Sequence[str] = TASK_IDS,
    groups: Sequence[str] = NEW_GROUPS,
    seeds: Sequence[int] = REPEAT_SEEDS,
    budget: int = BUDGET,
) -> int:
    """Attempts one full S7 grid costs: tasks x new groups x repeats x budget."""
    return int(len(tuple(tasks)) * len(tuple(groups)) * len(tuple(seeds)) * int(budget))


def frozen_tasks(split: Mapping[str, Any], *, task_ids: Sequence[str] = TASK_IDS) -> List[Any]:
    """The twelve pre-registered test tasks, in the frozen order of section 1.4."""
    return s6.frozen_tasks(split, task_ids=task_ids)


def _json_safe(value: Any) -> Any:
    """Replace non-finite floats with None so every payload is strict JSON."""
    if isinstance(value, float):
        return value if np.isfinite(value) else None
    if isinstance(value, Mapping):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.floating):
        number = float(value)
        return number if np.isfinite(number) else None
    if isinstance(value, np.integer):
        return int(value)
    return value


def _write_json(path: str, payload: Mapping[str, Any]) -> str:
    """Write a JSON artefact with the campaign byte discipline and return its sha256."""
    text = (
        json.dumps(
            _json_safe(dict(payload)), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False
        )
        + "\n"
    )
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _trajectory_path(root_dir: str, task_id: str, group: str, seed: int) -> str:
    return os.path.join(
        str(root_dir), "trajectories", "%s__%s__%d.json" % (task_id, group, int(seed))
    )


def make_progress() -> Callable[[Mapping[str, Any]], None]:
    """The one-line-per-cell progress printer used by the stage scripts."""

    def _progress(payload: Mapping[str, Any]) -> None:
        print("[S7] " + json.dumps(dict(payload), sort_keys=True), flush=True)

    return _progress


def cmte_warm_start(
    task: Any,
    bundle: Any,
    lookup: Callable[[np.ndarray], Mapping[str, Any]],
    *,
    optimisation_seed: int = BANK_SEED,
) -> Tuple[np.ndarray, List[np.ndarray], List[float], Dict[str, Any]]:
    """The sixteen A1 starting designs: five shared supports, then CMTE guidance.

    The five shared support points are bought first because the CMTE predictor can
    only rank the remaining pool once it has seen paid labels; the eight guided and
    three exploration designs are then the same construction route A uses for its own
    initial set, so A1 is a real CMTE initialisation and not a relabelled Sobol draw.
    Returns the sixteen unit designs, the five supports, the support labels in support
    order, and a provenance block.
    """
    support, _explore = route_a1.build_support_and_explore(task, seed=int(optimisation_seed))
    support_labels: List[float] = []
    for unit in support:
        answer = lookup(np.asarray(unit, dtype=float))
        cl = answer.get("cl")
        support_labels.append(
            float(cl) if answer.get("valid") and cl is not None else float("nan")
        )
    usable = [value for value in support_labels if np.isfinite(value)]
    if len(usable) < int(route_a1.INIT_SUPPORT):
        raise S7Error(
            "task %s exposed only %d of %d paid support labels; the CMTE warm start needs all of them"
            % (task.task_id, len(usable), int(route_a1.INIT_SUPPORT))
        )
    arm = contract.ARM_CMTE
    predictor = arms_v2.build_predictor(arm, bundle)
    initial = route_a1.build_initial_set(
        task,
        route_a.cmte1_arm(arm),
        predictor=predictor,
        support_labels=support_labels,
        seed=int(optimisation_seed),
    )
    designs = np.asarray(
        [np.asarray(unit, dtype=float) for unit in initial.designs], dtype=float
    )
    if designs.shape != (WARMUP_POINTS, route_b.CANDIDATE_DIM):
        raise S7Error(
            "CMTE warm start produced shape %s, expected (%d, %d)"
            % (designs.shape, WARMUP_POINTS, route_b.CANDIDATE_DIM)
        )
    if str(initial.guided_kind) != "MODEL_GUIDED_DIVERSE":
        raise S7Error(
            "CMTE warm start fell back to %r; an A1 cell must be model guided"
            % (initial.guided_kind,)
        )
    provenance = {
        "kind": "CMTE_GUIDED_WARM_START",
        "guided_kind": str(initial.guided_kind),
        "learning": bool(initial.learning),
        "support_labels": [
            float(value) if np.isfinite(value) else None for value in support_labels
        ],
        "arm": arm,
    }
    return designs, list(support), support_labels, provenance


def _buy_all(
    lookup: Callable[[np.ndarray], Mapping[str, Any]], designs: np.ndarray
) -> Dict[str, float]:
    """Pay for every design exactly once and return the labels keyed by design key."""
    labels: Dict[str, float] = {}
    for unit in np.asarray(designs, dtype=float):
        unit = np.asarray(unit, dtype=float)
        answer = lookup(unit)
        cl = answer.get("cl")
        if answer.get("valid") and cl is not None:
            labels[route_b.design_key(unit)] = float(cl)
    return labels


def run_a1_cell(
    group: str,
    task: Any,
    evaluate_fn: Callable[[Mapping[str, Any]], Mapping[str, Any]],
    bundle: Any,
    *,
    trained: Mapping[str, Any],
    seed: int,
    budget: int = BUDGET,
    source_scale: float = 1.0,
    optimisation_seed: int = BANK_SEED,
) -> Tuple[route_b.RolloutResult, Dict[str, Any], Optional[Dict[str, Any]]]:
    """One paid A1 cell: CMTE warm start, then GP-EI (B0) or the CMTE policy (B1)."""
    if group == "A1_B0":
        mode = "B0"
    elif group == "A1_B1":
        mode = "B1"
    else:
        raise S7Error(
            "group %r is not a paid S7 cell; only %s are charged here"
            % (group, list(NEW_GROUPS))
        )
    lookup = s3b.PaidMemoLookup(evaluate_fn, task)
    pool = route_b.candidate_pool(task, int(optimisation_seed), size=CANDIDATE_POOL)
    warmup, _support, _support_labels, provenance = cmte_warm_start(
        task, bundle, lookup, optimisation_seed=int(optimisation_seed)
    )
    table = _buy_all(lookup, warmup)
    if len(table) != WARMUP_POINTS:
        raise S7Error(
            "task %s bought %d of %d warm-start labels; S7 never tops a support up for free"
            % (task.task_id, len(table), WARMUP_POINTS)
        )
    if mode == "B0":
        result = s3b.run_gp_ei_rollout(
            task,
            lookup,
            pool,
            group=group,
            source_scale=float(source_scale),
            budget=int(budget),
            warmup=warmup,
            seed=int(seed),
        )
        result.metadata["score_source"] = "NONE"
        result.metadata["training"] = "NONE"
        result.metadata["target_adaptation"] = False
        adaptation: Dict[str, Any] = {
            "kind": "NONE",
            "steps": 0,
            "support_k": len(table),
            "warm_start_provenance": dict(provenance),
        }
        result.metadata["adaptation"] = dict(adaptation)
        s3b._assert_charged(lookup, group, int(budget), task.task_id, int(seed))
        return result, adaptation, None
    policy = np.asarray(
        route_b.group_policy(trained, s6.GROUPS[3]), dtype=float
    ).reshape(-1).copy()
    adapted, info = s3b.adapt_on_paid_support(
        policy,
        task,
        warmup,
        table,
        source_scale=float(source_scale),
        seed=int(seed) + 17,
    )
    adaptation = {"kind": "PAID_SUPPORT_ASCENT", **info}
    adaptation["warm_start_provenance"] = dict(provenance)
    predictor = arms_v2.build_predictor(contract.ARM_CMTE, bundle)
    bonus = s3b.ConditionedScoreBonus(predictor, task)
    result, _gradient = route_b.run_rollout(
        adapted,
        task,
        lookup,
        pool,
        group=group,
        budget=int(budget),
        source_scale=float(source_scale),
        warmup=warmup,
        predictor=None,
        bonus_fn=bonus,
        behaviour="GREEDY_EVALUATION",
        seed=int(seed),
    )
    result.metadata["score_source"] = "CMTE"
    result.metadata["training"] = "META_OBJECTIVE"
    result.metadata["target_adaptation"] = True
    result.metadata["adaptation"] = dict(adaptation)
    s3b._assert_charged(lookup, group, int(budget), task.task_id, int(seed))
    return result, adaptation, bonus.info()


def control_paths(
    s6_root_dir: str,
    *,
    task_ids: Sequence[str] = TASK_IDS,
    seeds: Sequence[int] = REPEAT_SEEDS,
) -> Dict[str, str]:
    """The S6 trajectories S7 reuses; they must exist and are never re-bought."""
    out: Dict[str, str] = {}
    missing: List[str] = []
    for group, source_group in sorted(CONTROL_SOURCE_GROUP.items()):
        for task_id in task_ids:
            for seed in seeds:
                path = _trajectory_path(str(s6_root_dir), str(task_id), source_group, int(seed))
                if not os.path.exists(path):
                    missing.append(path)
                else:
                    out["%s|%s|%d" % (task_id, group, int(seed))] = path
    if missing:
        raise S7Error(
            "S7 reuses the matched A0 cells from S6 but %d of them are missing, e.g. %s"
            % (len(missing), missing[0])
        )
    if len(out) != len(tuple(task_ids)) * len(CONTROL_GROUPS) * len(tuple(seeds)):
        raise S7Error(
            "expected %d reused A0 trajectories, found %d"
            % (len(tuple(task_ids)) * len(CONTROL_GROUPS) * len(tuple(seeds)), len(out))
        )
    return out


def run_s7(
    split: Mapping[str, Any],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    bundles: Mapping[int, Any],
    trained: Mapping[str, Any],
    *,
    s6_root_dir: str,
    seeds: Sequence[int] = REPEAT_SEEDS,
    groups: Sequence[str] = NEW_GROUPS,
    task_ids: Sequence[str] = TASK_IDS,
    budget: int = BUDGET,
    source_scale: float = 1.0,
    optimisation_seed: int = BANK_SEED,
    require_full_cap: bool = True,
    progress: Optional[Callable[[Mapping[str, Any]], None]] = None,
    evaluate_fn_factory: Optional[Callable[[Any], Callable]] = None,
    resume: bool = True,
) -> Dict[str, Any]:
    """Run the two paid S7 cells on the frozen twelve test tasks."""
    wanted = tuple(str(group) for group in groups)
    extra = [group for group in wanted if group not in NEW_GROUPS]
    if extra:
        raise S7Error(
            "S7 only pays for the new A1 cells %s; %s belong to S6 and are reused, not re-bought"
            % (list(NEW_GROUPS), extra)
        )
    cap = int(contract.STAGE_BUDGETS[STAGE])
    expected = requested_budget(tasks=task_ids, groups=wanted, seeds=seeds, budget=budget)
    if expected > cap or (require_full_cap and expected != cap):
        raise S7Error("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    missing = [int(seed) for seed in seeds if int(seed) not in bundles]
    if missing:
        raise S7Error("no frozen route-A bundle for model seed(s) %s" % (missing,))
    for key in ("META_OBJECTIVE", "SUPERVISED_IMITATION"):
        if key not in trained:
            raise S7Error(
                "route-B needs both trained policy bodies (META_OBJECTIVE, SUPERVISED_IMITATION)"
            )
    tasks = frozen_tasks(split, task_ids=task_ids)
    controls = control_paths(
        s6_root_dir, task_ids=[task.task_id for task in tasks], seeds=seeds
    )
    os.makedirs(os.path.join(str(root_dir), "trajectories"), exist_ok=True)
    rows: List[Dict[str, Any]] = []
    results: List[route_b.RolloutResult] = []
    adaptations: Dict[str, Any] = {}
    total = len(tasks) * len(wanted) * len(seeds)
    done = 0
    for task in tasks:
        if evaluate_fn_factory is None:
            from .s3a import task_evaluate_fn

            evaluate_fn = task_evaluate_fn(evaluator, ledger, task, stage=STAGE)
        else:
            evaluate_fn = evaluate_fn_factory(task)
        for group in wanted:
            for seed in seeds:
                path = _trajectory_path(root_dir, task.task_id, group, int(seed))
                done += 1
                if resume and os.path.exists(path):
                    with open(path, "r", encoding="utf-8") as handle:
                        payload = json.load(handle)
                    results.append(s3b._result_from_payload(payload))
                    rows.append(payload["row"])
                    adaptations["%s|%s|%d" % (task.task_id, group, int(seed))] = (
                        payload.get("adaptation")
                    )
                    continue
                start = time.time()
                result, adaptation, bonus_info = run_a1_cell(
                    group,
                    task,
                    evaluate_fn,
                    bundles[int(seed)],
                    trained=trained,
                    seed=int(seed),
                    budget=int(budget),
                    source_scale=float(source_scale),
                    optimisation_seed=int(optimisation_seed),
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
                        "warmup_points": WARMUP_POINTS,
                        "candidate_pool": CANDIDATE_POOL,
                        "policy_seed": POLICY_SEED,
                        "adaptation_steps": ADAPTATION_STEPS,
                        "adaptation_lr": ADAPTATION_LR,
                        "score_scale": SCORE_SCALE,
                        "action_set": int(contract.ROUTE_B_ACTION_SET),
                        "repeat_kind": "JOINT_MODEL_AND_ROLLOUT_SEED",
                        "warm_start": "CMTE_GUIDED",
                        "control_source": dict(CONTROL_SOURCE_GROUP),
                    },
                )
                payload["schema"] = SCHEMA
                payload["row"] = row
                payload["adaptation"] = dict(adaptation)
                payload["score_diagnostics"] = (
                    None if bonus_info is None else dict(bonus_info)
                )
                _write_json(path, payload)
                results.append(result)
                rows.append(row)
                adaptations["%s|%s|%d" % (task.task_id, group, int(seed))] = dict(adaptation)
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
    charged = int(ledger.per_stage_charged.get(STAGE, 0))
    summary: Dict[str, Any] = {
        "schema": SCHEMA,
        "s7_version": S7_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "issue_number": int(contract.ISSUE_NUMBER),
        "stage": STAGE,
        "split": TASK_SPLIT,
        "task_ids": [str(value) for value in task_ids],
        "budget": int(budget),
        "seeds": [int(seed) for seed in seeds],
        "groups": list(wanted),
        "control_groups": list(CONTROL_GROUPS),
        "control_source_group": dict(CONTROL_SOURCE_GROUP),
        "n_tasks": len(tasks),
        "n_rollouts": len(rows),
        "rows": rows,
        "charged": charged,
        "ledger_consistency": ledger.assert_consistent(),
        "source_scale": float(source_scale),
        "repeat_kind": "JOINT_MODEL_AND_ROLLOUT_SEED",
        "warm_start": "CMTE_GUIDED",
        "policy_seed": POLICY_SEED,
        "bank_seed": int(optimisation_seed),
        "protocol": {
            "warmup_points": WARMUP_POINTS,
            "candidate_pool": CANDIDATE_POOL,
            "action_set": int(contract.ROUTE_B_ACTION_SET),
            "policy_seed": POLICY_SEED,
            "adaptation_steps": ADAPTATION_STEPS,
            "adaptation_lr": ADAPTATION_LR,
            "score_scale": SCORE_SCALE,
            "control_source": dict(CONTROL_SOURCE_GROUP),
            "new_groups": list(NEW_GROUPS),
        },
        "a5_disclosure": (
            "The A x B cross is implemented by the same author as the rest of the "
            "campaign; no independent executor has signed this stage, so S7 is "
            "mechanism evidence and not an independent review PASS."
        ),
        "adaptations": adaptations,
        "reused_control_trajectories": len(controls),
    }
    if results:
        summary["group_summary"] = route_b.summarise_rollouts(results)["groups"]
        summary["provenance"] = s3b.provenance_summary(results)
    summary["summary_sha256"] = _write_json(
        os.path.join(str(root_dir), "s7_summary.json"), summary
    )
    if require_full_cap and charged != cap:
        raise S7Error("%s charged %d, frozen cap is %d" % (STAGE, charged, cap))
    return summary


# ---------------------------------------------------------------------------
# analysis
# ---------------------------------------------------------------------------

S7_LABELS: tuple = ("INIT_EFFECT_AT_B0", "INIT_EFFECT_AT_B1", "INTERACTION")
MAIN_EFFECT_LABELS: tuple = S7_LABELS[:2]


def _load_stage_trajectories(root_dir: str, *, stage: str) -> List[Dict[str, Any]]:
    """Every trajectory of one stage, with the stage tag re-checked on each file."""
    paths = sorted(glob.glob(os.path.join(str(root_dir), "trajectories", "*.json")))
    payloads: List[Dict[str, Any]] = []
    for path in paths:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        observed = payload.get("stage")
        if observed != stage:
            raise S7Error(
                "trajectory %s belongs to stage %r, expected %r" % (path, observed, stage)
            )
        payload["_path"] = path
        payloads.append(payload)
    return payloads


def build_results(
    s7_root_dir: str,
    s6_root_dir: str,
    *,
    task_ids: Sequence[str] = TASK_IDS,
    seeds: Sequence[int] = REPEAT_SEEDS,
) -> Tuple[List[route_b.RolloutResult], List[route_b.RolloutResult]]:
    """Reassemble the four A x B cells: S7 paid A1, S6 already paid A0."""
    wanted_tasks = set(str(task) for task in task_ids)
    wanted_seeds = set(int(seed) for seed in seeds)
    paid = _load_stage_trajectories(s7_root_dir, stage=STAGE)
    if not paid:
        raise S7Error("no S7 trajectory under %s" % (s7_root_dir,))
    new_results: List[route_b.RolloutResult] = []
    for payload in paid:
        task_id = str(payload.get("task_id"))
        group = str(payload.get("group"))
        seed = int(payload.get("model_seed", -1))
        if task_id not in wanted_tasks or seed not in wanted_seeds or group not in NEW_GROUPS:
            raise S7Error(
                "unexpected S7 trajectory %s/%s/%d outside the frozen twelve-task grid"
                % (task_id, group, seed)
            )
        new_results.append(s3b._result_from_payload(payload))
    control_results: List[route_b.RolloutResult] = []
    for key, path in sorted(control_paths(s6_root_dir, task_ids=task_ids, seeds=seeds).items()):
        task_id, target_group, _raw_seed = key.split("|")
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        result = s3b._result_from_payload(payload)
        result.group = target_group
        result.task_id = task_id
        control_results.append(result)
    return new_results, control_results


def _block(
    differences: Mapping[str, float], *, resamples: int, seed: int
) -> Dict[str, Any]:
    """One paired block in the same shape s3b._contrast_family produces."""
    if not differences:
        return {"n_tasks": 0, "mean_difference": None, "p_value": 1.0}
    summary = stats_mod.paired_summary(differences)
    block: Dict[str, Any] = dict(summary)
    if not np.isfinite(block.get("standard_error", 0.0)):
        # A single-task contrast has no standard error; nan is not JSON.
        block["standard_error"] = None
    block["n_tied"] = int(sum(1 for value in differences.values() if float(value) == 0.0))
    block["bootstrap"] = stats_mod.bootstrap_interval(
        differences, resamples=int(resamples), seed=int(seed)
    )
    block["p_value"] = stats_mod.paired_permutation_p_value(
        differences, resamples=int(resamples), seed=int(seed)
    )
    block["differences"] = {str(key): float(value) for key, value in differences.items()}
    return block


def family_contrasts(
    results: Sequence[route_b.RolloutResult],
    *,
    value_key: str,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = SPLIT_SEED,
) -> Dict[str, Any]:
    """The frozen three-member family, with the interaction built task by task.

    INTERACTION = (A1B1 - A0B1) - (A1B0 - A0B0).  It is computed on the same task
    before any averaging, so the paired bootstrap and the sign-flip test treat it
    exactly like the two main effects and Holm is applied to all three together.
    """
    table = route_b.task_values(results, value_key=value_key)
    blocks: Dict[str, Dict[str, Any]] = {}
    for label, left, right in (
        ("INIT_EFFECT_AT_B0", "A1_B0", "A0_B0"),
        ("INIT_EFFECT_AT_B1", "A1_B1", "A0_B1"),
    ):
        differences: Dict[str, float] = {}
        for task_id, per_group in table.items():
            if left in per_group and right in per_group:
                differences[str(task_id)] = float(per_group[left]) - float(per_group[right])
        block = _block(differences, resamples=int(resamples), seed=int(seed))
        block["left"] = left
        block["right"] = right
        blocks[label] = block
    interaction: Dict[str, float] = {}
    for task_id, per_group in table.items():
        cells = ("A0_B0", "A1_B0", "A0_B1", "A1_B1")
        if all(cell in per_group for cell in cells):
            interaction[str(task_id)] = float(
                (per_group["A1_B1"] - per_group["A0_B1"])
                - (per_group["A1_B0"] - per_group["A0_B0"])
            )
    block = _block(interaction, resamples=int(resamples), seed=int(seed))
    block["left"] = "A1_B1 - A0_B1"
    block["right"] = "A1_B0 - A0_B0"
    blocks["INTERACTION"] = block
    adjusted = stats_mod.holm_adjust(
        [float(blocks[label]["p_value"]) for label in S7_LABELS]
    )
    for position, label in enumerate(S7_LABELS):
        blocks[label]["p_value_holm"] = float(adjusted["adjusted"][position])
        blocks[label]["rejected_at_0.05"] = bool(adjusted["rejected_at_0.05"][position])
    return {
        "value_key": value_key,
        "family_size": len(S7_LABELS),
        "correction": "holm",
        "resamples": int(resamples),
        "blocks": blocks,
    }



def decision_contrasts(
    contrasts: Mapping[str, Any], *, labels: Sequence[str] = S7_LABELS
) -> Dict[str, Dict[str, Any]]:
    """Re-key the endpoint families into the {label: {endpoint: block}} shape."""
    out: Dict[str, Dict[str, Any]] = {}
    for family, endpoint in (
        ("anytime_area", "anytime_area"),
        ("best_cl", "best_cl"),
    ):
        blocks = (contrasts.get(family) or {}).get("blocks") or {}
        for label in labels:
            block = blocks.get(label)
            if block is None or block.get("mean_difference") is None:
                continue
            out.setdefault(label, {})[endpoint] = dict(block)
    missing = [label for label in labels if label not in out]
    if missing:
        raise S7Error("S7 contrast(s) %s are missing from the A x B matrix" % (missing,))
    return out


def integrity_problems(
    summary: Mapping[str, Any],
    *,
    expected_tasks: int = len(TASK_IDS),
    expected_groups: int = len(NEW_GROUPS),
    expected_repeats: int = len(REPEAT_SEEDS),
    budget: int = BUDGET,
    expected_charge: int = int(contract.STAGE_BUDGETS["S7"]),
    frozen_ids: Sequence[str] = TASK_IDS,
    expected_seeds: Optional[Sequence[int]] = None,
) -> List[str]:
    """Every automatic-pause rule of pre-registration section 5.1 that S7 can trip."""
    seeds = tuple(int(value) for value in (expected_seeds or REPEAT_SEEDS))
    problems: List[str] = []
    consistency = summary.get("ledger_consistency") or {}
    for problem in consistency.get("problems") or []:
        problems.append("ledger: %s" % (problem,))
    charged = summary.get("charged")
    if int(charged or 0) != int(expected_charge):
        problems.append("S7 charged %r, the frozen cap is %d" % (charged, expected_charge))
    rollouts = int(summary.get("n_rollouts") or 0)
    expected_rollouts = int(expected_tasks) * int(expected_groups) * int(expected_repeats)
    if rollouts != expected_rollouts:
        problems.append(
            "S7 recorded %d rollouts, expected %d" % (rollouts, expected_rollouts)
        )
    if int(summary.get("n_tasks") or 0) != int(expected_tasks):
        problems.append(
            "S7 covered %r tasks, expected %d"
            % (summary.get("n_tasks"), int(expected_tasks))
        )
    observed_ids = set(str(value) for value in summary.get("task_ids") or ())
    if observed_ids != set(str(value) for value in frozen_ids):
        problems.append(
            "S7 task ids drifted from the frozen twelve: %s"
            % (sorted(observed_ids ^ set(str(value) for value in frozen_ids)),)
        )
    if set(str(value) for value in summary.get("groups") or ()) != set(NEW_GROUPS):
        problems.append(
            "S7 paid groups %r, the frozen new cells are %r"
            % (summary.get("groups"), list(NEW_GROUPS))
        )
    if tuple(int(value) for value in summary.get("seeds") or ()) != seeds:
        problems.append(
            "S7 repeats %r drifted from the frozen %r" % (summary.get("seeds"), list(seeds))
        )
    if int(summary.get("budget") or 0) != int(budget):
        problems.append(
            "S7 budget %r drifted from the frozen %d" % (summary.get("budget"), int(budget))
        )
    reused = int(summary.get("reused_control_trajectories") or 0)
    expected_reused = int(expected_tasks) * len(CONTROL_GROUPS) * int(expected_repeats)
    if reused != expected_reused:
        problems.append(
            "S7 reused %d A0 control trajectories, expected %d"
            % (reused, expected_reused)
        )
    rows = summary.get("rows") or ()
    failed = int(sum(int(row.get("n_invalid") or 0) for row in rows))
    paid = rollouts * int(budget)
    if paid > 0 and float(failed) / float(paid) > MAX_FAILED_FRACTION:
        problems.append(
            "S7 failed %d of %d paid evaluations, above the %.0f%% stop rule"
            % (failed, paid, 100.0 * MAX_FAILED_FRACTION)
        )
    return problems


def analyse_s7(
    s7_root_dir: str,
    s6_root_dir: str,
    summary: Optional[Mapping[str, Any]] = None,
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = SPLIT_SEED,
    expected_tasks: int = len(TASK_IDS),
    expected_repeats: int = len(REPEAT_SEEDS),
    budget: int = BUDGET,
    expected_charge: int = int(contract.STAGE_BUDGETS["S7"]),
    frozen_ids: Sequence[str] = TASK_IDS,
    expected_seeds: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Recompute the A x B read-out from raw S7 and S6 trajectories.

    The cascade is applied to the two main effects only: their Holm values already
    belong to the frozen three-member family, and the interaction has no direction
    that a two-sided win/lose rule could accept.  The interaction is reported next to
    the verdict with its own block, and the pre-registration states that no S7 read-out
    may change the S4 or S6 conclusion.
    """
    from . import decision as decision_mod

    if summary is None:
        path = os.path.join(str(s7_root_dir), "s7_summary.json")
        if not os.path.exists(path):
            raise S7Error("no S7 summary at %s" % (path,))
        with open(path, "r", encoding="utf-8") as handle:
            summary = json.load(handle)
    new_results, control_results = build_results(
        s7_root_dir,
        s6_root_dir,
        task_ids=frozen_ids,
        seeds=tuple(int(value) for value in (expected_seeds or REPEAT_SEEDS)),
    )
    combined = list(new_results) + list(control_results)
    contrasts = {
        "anytime_area": family_contrasts(
            combined, value_key="anytime_area", resamples=int(resamples), seed=int(seed)
        ),
        "best_cl": family_contrasts(
            combined, value_key="best_cl", resamples=int(resamples), seed=int(seed)
        ),
    }
    problems = integrity_problems(
        summary,
        expected_tasks=int(expected_tasks),
        expected_repeats=int(expected_repeats),
        budget=int(budget),
        expected_charge=int(expected_charge),
        frozen_ids=frozen_ids,
        expected_seeds=expected_seeds,
    )
    verdict = decision_mod.classify(
        decision_contrasts(contrasts),
        primary=MAIN_EFFECT_LABELS,
        integrity_problems=problems,
    )
    payload: Dict[str, Any] = {
        "schema": "cmte2.s7_analysis.v1",
        "s7_analysis_version": S7_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "stage": STAGE,
        "split": TASK_SPLIT,
        "root_dir": str(s7_root_dir),
        "s6_root_dir": str(s6_root_dir),
        "n_trajectories": len(new_results),
        "n_control_trajectories": len(control_results),
        "n_tasks": int(summary.get("n_tasks") or 0),
        "budget": int(summary.get("budget") or 0),
        "seeds": list(summary.get("seeds") or ()),
        "groups": list(summary.get("groups") or ()),
        "control_groups": list(CONTROL_GROUPS),
        "control_source_group": dict(CONTROL_SOURCE_GROUP),
        "group_summary": route_b.summarise_rollouts(combined)["groups"],
        "contrasts": contrasts,
        "decision": verdict,
        "interaction": {
            endpoint: dict(contrasts[endpoint]["blocks"]["INTERACTION"])
            for endpoint in ("anytime_area", "best_cl")
        },
        "integrity_problems": problems,
        "charge": {
            "charged": int(summary.get("charged") or 0),
            "cap": int(expected_charge),
            "model_seeds": [int(value) for value in (expected_seeds or REPEAT_SEEDS)],
            "reused_control": len(control_results),
        },
        "provenance": s3b.provenance_summary(new_results),
        "summary_sha256": summary.get("summary_sha256"),
    }
    payload["analysis_sha256"] = _write_json(
        os.path.join(str(s7_root_dir), "s7_analysis.json"), payload
    )
    return payload

