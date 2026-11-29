"""S3B: route-B development validation on the eight validation tasks.

Eight validation tasks x six acquisition groups x two independent model seeds x
96 paid evaluations == 9,216, exactly the frozen S3B cap.  The stage answers one
narrow question: with the CMTE#1 route-B defects repaired (candidate pool 4096
instead of a pool equal to the budget, a real meta outer loop driven by
post-adaptation suffix return, a genuine categorical behaviour policy, and a
model score conditioned on the arm own paid support), do the three score sources
-- plain JT, plain Full MAML and CMTE-v2 -- produce different acquisition quality?

Protocol, frozen before the first paid call and mirrored from issue #18 section 4:

* every group buys the same 16-point Sobol warm start and then 80 further designs
  from the same 4096-design candidate pool, so a group never sees a candidate pool
  the size of its own budget;
* B0 is a genuine GP-EI reference: no learned policy, no expert score, an isotropic
  RBF Gaussian process refitted on the arm own paid history and maximising expected
  improvement of CL over every still-unused pool row;
* B1/B2/B3/B4/B5 share one frozen 609-parameter policy body.  Only the score added
  to its logits changes (JT, Full MAML, CMTE-v2), plus which training variant built
  the body (B4 uses supervised imitation) and the B5 ablation that switches target
  adaptation off.  Training one body and swapping the score is the only way not to
  confound expert differences with policy differences; this is disclosed in the
  stage summary as a design decision, not hidden;
* the model score is standardised exactly as route_b.model_bonus does and is
  recomputed at every step from the arm own paid support only;
* the 16 warm-start labels double as the paid support for the target adaptation of
  B1/B2/B3/B4, so adaptation costs no extra aerodynamic evaluation and every group
  is charged exactly 96 attempts.

Only the eight validation tasks are touched.  The 24 new test tasks stay sealed
until S4/S6, which need the pre-registration and the independent review GO.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte1 import stats as stats_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod
from research.concorde_metaopt.route_b import baselines as gp_mod

from . import arms_v2, contract, route_b

SCHEMA = "cmte2.s3b.v1"
S3B_VERSION = "1.0.0"
STAGE = "S3B"
TASK_SPLIT = "val"
BUDGET = int(contract.ROUTE_B_BUDGET)
WARMUP_POINTS = int(contract.INIT_POINTS)
REPEAT_SEEDS: tuple = tuple(int(value) for value in contract.MODEL_SEEDS[:2])
POLICY_SEED = int(contract.MODEL_SEEDS[0])
BANK_SEED = 20261129
META_STEPS = 40
SUPERVISED_STEPS = 200
TASKS_PER_BATCH = 4
ADAPTATION_STEPS = int(contract.ROUTE_B_PREFIX_LENGTH)
ADAPTATION_LR = 0.02
MIN_SUPPORT_FOR_SCORE = 3
GP_LENGTH_SCALE = float(gp_mod.DEFAULT_LENGTH_SCALE)
GP_XI = 0.01

GROUP_ARM: Dict[str, Optional[str]] = {
    "B0_GP_EI_REFERENCE": None,
    "B1_JT_SCORE_META": contract.ARM_COND_JT,
    "B2_MAML_SCORE_META": contract.ARM_COND_MAML,
    "B3_CMTE_SCORE_META": contract.ARM_CMTE,
    "B4_CMTE_SCORE_SUPERVISED": contract.ARM_CMTE,
    "B5_CMTE_SCORE_FROZEN_META": contract.ARM_CMTE,
}


class S3BError(RuntimeError):
    """Raised when the S3B matrix would drift from the frozen protocol."""


def group_arm(group: str) -> Optional[str]:
    """The route-A predictor an acquisition group scores with (None for B0)."""
    group = route_b.validate_group(group)
    if group not in GROUP_ARM:
        raise S3BError("group %s has no declared score source" % (group,))
    return GROUP_ARM[group]


def requested_budget(
    split: Mapping[str, Sequence[Any]],
    *,
    groups: Sequence[str],
    seeds: Sequence[int],
    budget: int = BUDGET,
) -> int:
    return len(split[TASK_SPLIT]) * len(groups) * len(seeds) * int(budget)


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


class PaidMemoLookup:
    """Charge-once lookup around route_b.paid_lookup.

    The 16 warm-start designs have to be bought before the policy can adapt on
    them, but the rollout that follows also starts from the very same warm start.
    Without a memo those sixteen designs would be charged twice and the stage would
    quietly spend 16 extra attempts per trajectory.  This wrapper buys a design at
    most once and serves every later request from memory, so the paid count of a
    trajectory is exactly its budget.
    """

    def __init__(self, evaluate_fn: Callable[[Mapping[str, float]], Mapping[str, Any]], task: Any):
        self._task = task
        self._inner = route_b.paid_lookup(evaluate_fn, task)
        self._bought: Dict[str, Dict[str, Any]] = {}
        self.n_calls = 0

    @property
    def n_bought(self) -> int:
        return len(self._bought)

    def buy(self, unit: np.ndarray) -> Dict[str, Any]:
        key = route_b.design_key(unit)
        if key in self._bought:
            raise S3BError(
                "design %s was already paid for in this trajectory" % (key,)
            )
        answer = dict(self._inner(np.asarray(unit, dtype=float)))
        self._bought[key] = answer
        return answer

    def __call__(self, unit: np.ndarray) -> Dict[str, Any]:
        self.n_calls += 1
        key = route_b.design_key(unit)
        answer = self._bought.get(key)
        if answer is None:
            return self.buy(unit)
        return dict(answer)


class ConditionedScoreBonus:
    """Standardised expert score, reconditioned on the arm own paid support.

    route_b.model_bonus would score every candidate with a frozen predictor.  Issue
    #18 requires the three learned groups to condition on their own already-paid
    support, so the predictor is refitted at every step from the history this
    rollout actually bought.  The standardisation is identical to model_bonus:
    0.05 * (score - mean) / spread, zeros when the spread is degenerate.
    """

    def __init__(
        self,
        predictor: Any,
        task: Any,
        *,
        scale: float = float(contract.ROUTE_B_MODEL_BONUS),
        min_support: int = MIN_SUPPORT_FOR_SCORE,
    ):
        if predictor is None:
            raise S3BError("a conditioned score needs a predictor")
        self.predictor = predictor
        self.task = task
        self.scale = float(scale)
        self.min_support = int(min_support)
        self.n_conditions = 0
        self.last_support_k = 0

    def support_rows(self, history: Sequence[Mapping[str, Any]]) -> Tuple[List[List[float]], List[float]]:
        designs: List[List[float]] = []
        labels: List[float] = []
        for row in history:
            if not row.get("valid") or row.get("cl") is None:
                continue
            designs.append([float(value) for value in row["design"]])
            labels.append(float(row["cl"]))
        return designs, labels

    def __call__(self, history: Sequence[Mapping[str, Any]], candidates: np.ndarray) -> np.ndarray:
        rows = np.asarray(candidates, dtype=float)
        designs, labels = self.support_rows(history)
        if len(designs) < self.min_support:
            return np.zeros(rows.shape[0], dtype=float)
        self.predictor.condition(self.task, designs, labels)
        self.n_conditions += 1
        self.last_support_k = int(len(designs))
        predictions = np.asarray(
            self.predictor.predict(self.task, [list(row) for row in rows]), dtype=float
        ).reshape(-1)
        if predictions.size != rows.shape[0]:
            raise S3BError(
                "predictor returned %d scores for %d candidates"
                % (predictions.size, rows.shape[0])
            )
        if not np.all(np.isfinite(predictions)):
            raise S3BError("predictor scores are not finite")
        spread = float(np.std(predictions))
        if spread <= route_b.SCALE_FLOOR:
            return np.zeros(rows.shape[0], dtype=float)
        return self.scale * (predictions - float(np.mean(predictions))) / spread
    
    def info(self) -> Dict[str, Any]:
        return {
            "kind": "CONDITIONED_STANDARDISED_SCORE",
            "scale": float(self.scale),
            "min_support": int(self.min_support),
            "n_conditions": int(self.n_conditions),
            "last_support_k": int(self.last_support_k),
        }
def adapt_on_paid_support(
    policy: np.ndarray,
    task: Any,
    support_designs: np.ndarray,
    support_labels: Mapping[str, float],
    *,
    source_scale: float,
    seed: int,
    steps: int = ADAPTATION_STEPS,
    learning_rate: float = ADAPTATION_LR,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Task adaptation of the acquisition policy on the paid warm-start labels.

    The sixteen warm-start designs are already paid for by this very trajectory, so
    ascending the policy on them costs nothing extra and is available to every group
    that is allowed a target adaptation.  The rollout re-uses the audited route-B
    machinery over the warm-start label bank: it samples categorically, records the
    log-probabilities, and returns the on-policy return gradient.  Because the bank
    holds exactly as many designs as the rollout has steps, no design can repeat and
    no extra label is revealed.
    """
    bank = route_b.LabelBank(task.task_id, support_labels, kind="PAID_WARM_START")
    pool = route_b.bank_designs(bank)
    if pool.shape[0] < 2:
        raise S3BError(
            "task %s has %d valid warm-start labels, too few to adapt the policy"
            % (task.task_id, pool.shape[0])
        )
    effective = int(min(int(steps), int(pool.shape[0])))
    result, gradient = route_b.run_rollout(
        np.asarray(policy, dtype=float).reshape(-1),
        task,
        bank.serve,
        pool,
        group="PAID_SUPPORT_ADAPTATION",
        budget=effective,
        source_scale=float(source_scale),
        warmup=None,
        predictor=None,
        behaviour="ON_POLICY_SAMPLING",
        seed=int(seed),
    )
    if gradient is None:
        raise S3BError("paid-support adaptation produced no gradient")
    adapted = np.asarray(policy, dtype=float).reshape(-1) + float(learning_rate) * gradient
    return adapted, {
        "steps": effective,
        "support_k": int(pool.shape[0]),
        "learning_rate": float(learning_rate),
        "prefix_return": float(result.total_return),
        "prefix_best_cl": result.best_cl,
        "gradient_norm": float(np.linalg.norm(gradient)),
    }


def _gp_ei_scores(
    designs: np.ndarray,
    values: np.ndarray,
    candidates: np.ndarray,
    *,
    length_scale: float,
    xi: float,
) -> np.ndarray:
    """Expected improvement of CL, computed through the documented minimisation GP.

    route_b.baselines.expected_improvement minimises, so the surrogate is fitted on
    -CL and its ``best`` is the running minimum of -CL, which is exactly the running
    maximum of CL.  Using the module unchanged keeps the reference comparable with
    the rest of the repo instead of hand-rolling a second EI.
    """
    model = gp_mod.GaussianProcess(length_scale=float(length_scale))
    objective = -np.asarray(values, dtype=float)
    model.fit(np.asarray(designs, dtype=float), objective)
    mean, std = model.predict(np.asarray(candidates, dtype=float))
    return gp_mod.expected_improvement(mean, std, float(np.min(objective)), float(xi))


def run_gp_ei_rollout(
    task: Any,
    lookup: Callable[[np.ndarray], Mapping[str, Any]],
    pool: np.ndarray,
    *,
    group: str,
    source_scale: float,
    budget: int = BUDGET,
    warmup: Optional[np.ndarray] = None,
    seed: int = 7,
    length_scale: float = GP_LENGTH_SCALE,
    xi: float = GP_XI,
) -> route_b.RolloutResult:
    """B0: a plain GP-EI reference with no learned policy and no expert score.

    The Gaussian process is refitted on this trajectory own paid history after every
    purchase and scores every still-unused row of the same candidate pool the learned
    groups draw from.  It is deliberately the *full* pool rather than the 64-candidate
    action mask the policy is restricted to: the mask is a property of the policy
    protocol (bounded per-step ranking cost), not of the GP, so giving the reference
    the wider choice biases the comparison against the learned groups, not for them.
    """
    rows = np.asarray(pool, dtype=float)
    total = int(budget)
    if rows.ndim != 2 or rows.shape[1] != route_b.CANDIDATE_DIM:
        raise S3BError("candidate pool must be (n, %d)" % (route_b.CANDIDATE_DIM,))
    result = route_b.RolloutResult(
        task_id=str(task.task_id),
        group=str(group),
        budget=total,
        behaviour="GREEDY_EVALUATION",
        policy_fingerprint="GP_EI_REFERENCE",
        metadata={
            "pool_size": int(rows.shape[0]),
            "action_set": int(rows.shape[0]),
            "temperature": None,
            "has_predictor": False,
            "has_bonus_fn": False,
            "acquisition": "GP_EI_MAXIMISE_CL",
            "length_scale": float(length_scale),
            "xi": float(xi),
        },
    )
    used_keys: Dict[str, int] = {}
    used_rows: List[int] = []
    pool_keys = [route_b.design_key(row) for row in rows]
    pool_key_index: Dict[str, int] = {}
    for index, key in enumerate(pool_keys):
        pool_key_index.setdefault(key, index)
    best: Optional[float] = None
    rewards: List[float] = []

    def _record(unit: np.ndarray, answer: Mapping[str, Any]) -> Dict[str, Any]:
        cl = answer.get("cl")
        valid = bool(answer.get("valid", False)) and cl is not None
        return {
            "index": len(result.history),
            "design": [float(value) for value in np.asarray(unit, dtype=float).reshape(-1)],
            "design_key": str(answer.get("design_key", route_b.design_key(unit))),
            "status": str(answer.get("status", "UNKNOWN")),
            "valid": bool(valid),
            "cl": float(cl) if valid else None,
            "selection_method": "GP_EI",
            "step_reward": 0.0,
        }

    def _advance(record: Mapping[str, Any], step_index: int) -> float:
        nonlocal best
        valid = bool(record["valid"])
        cl = record["cl"]
        previous = best
        if valid and cl is not None and (best is None or float(cl) > best):
            best = float(cl)
        return route_b.step_reward(
            previous, best, step_index, budget=total, source_scale=float(source_scale), valid=valid
        )

    if warmup is not None:
        for unit in np.asarray(warmup, dtype=float):
            key = route_b.design_key(unit)
            if key in used_keys:
                raise S3BError("warm start repeats design %s" % (key,))
            used_keys[key] = len(result.history)
            if key in pool_key_index:
                used_rows.append(int(pool_key_index[key]))
            answer = dict(lookup(np.asarray(unit, dtype=float)))
            record = _record(np.asarray(unit, dtype=float), answer)
            record["selection_method"] = "WARM_START"
            record["step_reward"] = _advance(record, len(result.history) + 1)
            result.history.append(record)
            if record["valid"]:
                result.n_valid += 1
            else:
                result.n_invalid += 1
            rewards.append(float(record["step_reward"]))

    while len(result.history) < total:
        taken = np.zeros(rows.shape[0], dtype=bool)
        if used_rows:
            taken[np.asarray(used_rows, dtype=int)] = True
        available = np.flatnonzero(~taken)
        if available.size == 0:
            raise S3BError(
                "candidate pool exhausted after %d of %d steps" % (len(result.history), total)
            )
        designs = [row["design"] for row in result.history if row.get("valid") and row.get("cl") is not None];
        values = [float(row["cl"]) for row in result.history if row.get("valid") and row.get("cl") is not None];
        if len(values) >= 2:
            scores = _gp_ei_scores(
                np.asarray(designs, dtype=float),
                np.asarray(values, dtype=float),
                rows[available],
                length_scale=float(length_scale),
                xi=float(xi),
            )
            chosen_available = int(np.argmax(scores))
            acquisition_value = float(scores[chosen_available])
        else:
            scores = np.zeros(available.size, dtype=float)
            chosen_available = 0
            acquisition_value = 0.0
        pool_index = int(available[chosen_available])
        unit = rows[pool_index]
        key = route_b.design_key(unit)
        if key in used_keys:
            raise S3BError("GP-EI reference selected an already-evaluated design")
        used_keys[key] = len(result.history)
        used_rows.append(pool_index)
        answer = dict(lookup(unit))
        record = _record(unit, answer)
        record["step_reward"] = _advance(record, len(result.history) + 1)
        result.history.append(record)
        if record["valid"]:
            result.n_valid += 1
        else:
            result.n_invalid += 1
        rewards.append(float(record["step_reward"]))
        result.step_log.append(
            {
                "step": int(len(result.history)),
                "pool_index": [int(pool_index)],
                "n_candidates_scored": int(available.size),
                "acquisition_value": acquisition_value,
                "chosen_pool_index": int(pool_index),
                "log_probability": None,
                "reward": float(record["step_reward"]),
            }
        )
    result.total_return = float(np.sum(rewards))
    result.metadata["n_steps_logged"] = len(result.step_log)
    return result
def counterfactual_probe(
    policy: np.ndarray,
    task: Any,
    others: Sequence[Any],
    candidates: np.ndarray,
    *,
    source_scale: float,
) -> Dict[str, Any]:
    """Deterministic check that the policy distribution really reads its inputs.

    Issue #18 section 4 asks for counterfactual evidence that changing the history,
    the task condition or the remaining budget changes the ranking.  A policy whose
    score is a per-step constant fails every one of these three comparisons.
    """
    rows = np.asarray(candidates, dtype=float)
    base_history = [
        {"design": [float(value) for value in rows[0]], "status": "VALID", "valid": True, "cl": 0.20},
        {"design": [float(value) for value in rows[1]], "status": "VALID", "valid": True, "cl": 0.24},
        {"design": [float(value) for value in rows[2]], "status": "VALID", "valid": True, "cl": 0.22},
    ]
    alternative = [
        {"design": [float(value) for value in rows[3]], "status": "VALID", "valid": True, "cl": 0.31},
        {"design": [float(value) for value in rows[4]], "status": "VALID", "valid": True, "cl": 0.18},
        {"design": [float(value) for value in rows[5]], "status": "VALID", "valid": True, "cl": 0.27},
    ]

    def _probabilities(history, current_task, budget):
        inputs = route_b.policy_inputs(
            rows, current_task, history, total_budget=budget, source_scale=float(source_scale)
        )
        logits = np.asarray(route_b.forward(policy, inputs)["logits"], dtype=float)
        return np.asarray(route_b.softmax(logits, temperature=contract.ROUTE_B_TEMPERATURE), dtype=float)

    base = _probabilities(base_history, task, BUDGET)
    changed_history = _probabilities(alternative, task, BUDGET)
    changed_task = _probabilities(base_history, others[0], BUDGET) if others else base
    changed_budget = _probabilities(base_history, task, 32)

    def _delta(left, right):
        return float(np.max(np.abs(np.asarray(left) - np.asarray(right))))

    return {
        "max_abs_change_history": _delta(base, changed_history),
        "max_abs_change_task": _delta(base, changed_task),
        "max_abs_change_budget": _delta(base, changed_budget),
        "history_sensitive": bool(_delta(base, changed_history) > 1e-9),
        "task_sensitive": bool(_delta(base, changed_task) > 1e-9),
        "budget_sensitive": bool(_delta(base, changed_budget) > 1e-9),
        "ranking_stable": bool(np.argmax(base) == np.argmax(changed_history) == np.argmax(changed_budget)),
    }


def build_source_banks(
    corpus: Any,
    task_ids: Sequence[str],
    *,
    seed: int = BANK_SEED,
) -> List["route_b.TaskBank"]:
    """Offline replay banks for the 32 source tasks, built only from paid P1 labels.

    A route-B bank must hold more designs than the 96-step budget, otherwise the pool
    would be the budget again; the P1 corpus gives 256 labels per task, so the whole
    meta-training corpus is a replay over labels the campaign already paid for and no
    new aerodynamic evaluation is charged here.
    """
    banks: List["route_b.TaskBank"] = []
    for task_id in task_ids:
        if task_id not in corpus.tasks:
            raise S3BError("source task %s has no P1 labels" % (task_id,))
        designs = list(corpus.task_designs[task_id])
        labels = np.asarray(corpus.task_labels[task_id], dtype=float).reshape(-1)
        if len(designs) != labels.size:
            raise S3BError("task %s has %d designs but %d labels" % (task_id, len(designs), labels.size))
        units = np.asarray([task_mod.design_feature(design) for design in designs], dtype=float)
        table: Dict[str, float] = {}
        for unit, value in zip(units, labels):
            table[route_b.design_key(np.clip(unit, 0.0, 1.0))] = float(value)
        banks.append(
            route_b.build_task_bank(
                corpus.tasks[task_id], table, seed=int(seed), pool_kind="PAID_P1_REPLAY"
            )
        )
    return banks
def _result_from_payload(payload: Mapping[str, Any]) -> "route_b.RolloutResult":
    """Rebuild a RolloutResult from its saved dict so a resumed stage answers identically."""
    return route_b.RolloutResult(
        task_id=str(payload["task_id"]),
        group=str(payload["group"]),
        budget=int(payload["budget"]),
        behaviour=str(payload["behaviour"]),
        policy_fingerprint=str(payload["policy_fingerprint"]),
        history=[dict(row) for row in payload["history"]],
        step_log=[dict(row) for row in payload.get("step_log") or []],
        total_return=float(payload["total_return"]),
        n_valid=int(payload["n_valid"]),
        n_invalid=int(payload["n_invalid"]),
        wall_seconds=float(payload.get("wall_seconds") or 0.0),
        metadata=dict(payload.get("metadata") or {}),
    )


def _contrast_family(
    results: Sequence["route_b.RolloutResult"],
    *,
    value_key: str,
    contrasts: Sequence[Tuple[str, str, str]],
    resamples: int = int(contract.BOOTSTRAP_RESAMPLES),
    seed: int = 20261129,
) -> Dict[str, Any]:
    """Paired task-level contrasts with bootstrap intervals and one Holm family."""
    table = route_b.task_values(results, value_key=value_key)
    blocks: Dict[str, Any] = {}
    p_values: List[float] = []
    labels: List[str] = []
    for label, left, right in contrasts:
        differences: Dict[str, float] = {}
        for task_id in sorted(table):
            per_group = table[task_id]
            if left in per_group and right in per_group:
                differences[task_id] = float(per_group[left]) - float(per_group[right])
        if not differences:
            blocks[label] = {
                "left": left,
                "right": right,
                "n_tasks": 0,
                "mean_difference": None,
            }
            p_values.append(1.0)
            labels.append(label)
            continue
        summary = stats_mod.paired_summary(differences)
        interval = stats_mod.bootstrap_interval(differences, resamples=int(resamples), seed=int(seed))
        p_value = stats_mod.paired_permutation_p_value(
            differences, resamples=int(resamples), seed=int(seed)
        )
        blocks[label] = {
            "left": left,
            "right": right,
            "value_key": value_key,
            "n_tasks": int(summary["n_tasks"]),
            "mean_difference": float(summary["mean_difference"]),
            "n_positive": int(summary["n_positive"]),
            "n_negative": int(summary["n_negative"]),
            "n_tied": int(sum(1 for value in differences.values() if value == 0.0)),
            "bootstrap": {
                "lower": float(interval["lower"]),
                "upper": float(interval["upper"]),
                "level": float(interval["level"]),
                "resamples": int(interval["resamples"]),
            },
            "p_value": float(p_value),
            "differences": {key: float(value) for key, value in differences.items()},
        }
        p_values.append(float(p_value))
        labels.append(label)
    adjusted = stats_mod.holm_adjust(p_values)
    for label, raw, corrected, rejected in zip(
        labels, adjusted["raw"], adjusted["adjusted"], adjusted["rejected_at_0.05"]
    ):
        if blocks.get(label, {}).get("mean_difference") is None:
            continue
        blocks[label]["p_value_holm"] = float(corrected)
        blocks[label]["rejected_at_0.05"] = bool(rejected)
    return {
        "value_key": value_key,
        "family_size": len(labels),
        "correction": "holm",
        "resamples": int(resamples),
        "blocks": blocks,
    }


LOCAL_CONTRASTS: Tuple[Tuple[str, str, str], ...] = (
    ("CMTE_MINUS_JT", "B3_CMTE_SCORE_META", "B1_JT_SCORE_META"),
    ("CMTE_MINUS_MAML", "B3_CMTE_SCORE_META", "B2_MAML_SCORE_META"),
)
def available_groups() -> Tuple[str, ...]:
    """The six route-B groups of issue #18 section 4, in their frozen order."""
    return tuple(contract.ROUTE_B_GROUPS)


def group_contrast_family(
    results: Sequence["route_b.RolloutResult"],
    *,
    resamples: int = int(contract.BOOTSTRAP_RESAMPLES),
) -> Dict[str, Any]:
    """The pre-registered B families: CMTE vs each single expert, plus the factor probes.

    The two direct comparisons the issue names (CMTE-JT and CMTE-MAML) are the
    primary family.  The four factor contrasts (meta vs reference, meta vs
    supervised, meta vs frozen, and each single expert vs CMTE as a score source)
    are reported in their own Holm family so a reader can tell a pre-registered
    endpoint from a mechanism probe.
    """
    primary = _contrast_family(
        results, value_key="best_cl", contrasts=LOCAL_CONTRASTS, resamples=int(resamples)
    )
    primary_area = _contrast_family(
        results, value_key="anytime_area", contrasts=LOCAL_CONTRASTS, resamples=int(resamples)
    )
    factor_best = _contrast_family(
        results, value_key="best_cl", contrasts=tuple(route_b.B_CONTRASTS), resamples=int(resamples)
    )
    factor_area = _contrast_family(
        results, value_key="anytime_area", contrasts=tuple(route_b.B_CONTRASTS), resamples=int(resamples)
    )
    return {
        "primary_best_cl": primary,
        "primary_anytime_area": primary_area,
        "factor_best_cl": factor_best,
        "factor_anytime_area": factor_area,
    }


def _trajectory_payload(
    result: "route_b.RolloutResult",
    *,
    stage: str,
    split_name: str,
    model_seed: int,
    extra: Mapping[str, Any],
) -> Dict[str, Any]:
    payload = result.to_dict()
    payload["schema"] = SCHEMA
    payload["stage"] = str(stage)
    payload["split"] = str(split_name)
    payload["model_seed"] = int(model_seed)
    payload["route_b_version"] = payload.get("route_b_version") or route_b.ROUTE_B_VERSION
    payload["protocol"] = dict(extra)
    return payload


def _trajectory_path(root_dir: str, task_id: str, group: str, seed: int) -> str:
    return os.path.join(root_dir, "trajectories", "%s__%s__%d.json" % (task_id, group, int(seed)))


def _row_summary(
    result: "route_b.RolloutResult",
    *,
    task_id: str,
    group: str,
    model_seed: int,
    policy_seed: int,
    adaptation: Mapping[str, Any],
    bonus_info: Optional[Mapping[str, Any]],
    wall_seconds: float,
) -> Dict[str, Any]:
    return {
        "task_id": str(task_id),
        "group": str(group),
        "model_seed": int(model_seed),
        "policy_seed": int(policy_seed),
        "budget": int(result.budget),
        "best_cl": result.best_cl,
        "anytime_best_cl": result.anytime(),
        "total_return": float(result.total_return),
        "n_valid": int(result.n_valid),
        "n_invalid": int(result.n_invalid),
        "wall_seconds": float(wall_seconds),
        "score_source": route_b.GROUP_SCORE_SOURCE.get(group),
        "training": route_b.GROUP_TRAINING.get(group),
        "target_adaptation": bool(route_b.GROUP_TARGET_ADAPTATION.get(group, False)),
        "adaptation": dict(adaptation),
        "score_diagnostics": (None if bonus_info is None else dict(bonus_info)),
        "policy_fingerprint": result.policy_fingerprint,
    }


def run_s3b(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    bundles: Mapping[int, "arms_v2.ArmsBundleV2"],
    trained: Mapping[str, Mapping[str, Any]],
    *,
    seeds: Sequence[int] = REPEAT_SEEDS,
    groups: Sequence[str] = available_groups(),
    budget: int = BUDGET,
    source_scale: float = 1.0,
    require_full_cap: bool = True,
    progress: Optional[Callable[[Mapping[str, Any]], None]] = None,
    evaluate_fn_factory: Optional[Callable[[Any], Callable[[Mapping[str, float]], Mapping[str, Any]]]] = None,
    resume: bool = True,
) -> Dict[str, Any]:
    """Run the full (task x group x repeat) S3B matrix on the validation tasks.

    ``trained`` must be the output of ``route_b.train_group_policies`` for the 32
    source banks; it is passed in rather than refitted so the same frozen bodies are
    reused if the matrix is chunked across processes.  ``evaluate_fn_factory`` exists
    only so the tests can substitute a synthetic evaluator; the production script
    always leaves it None, which builds the real fixed-alpha paid evaluator closure.
    """
    for group in groups:
        route_b.validate_group(group)
    cap = int(contract.STAGE_BUDGETS[STAGE])
    expected = requested_budget(split, groups=groups, seeds=seeds, budget=int(budget))
    if expected > cap:
        raise S3BError("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    if require_full_cap and expected != cap:
        raise S3BError("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    missing = [int(seed) for seed in seeds if int(seed) not in bundles]
    if missing:
        raise S3BError("no frozen route-A bundle for model seed(s) %s" % (missing,))
    if "META_OBJECTIVE" not in trained or "SUPERVISED_IMITATION" not in trained:
        raise S3BError("route-B needs both trained policy bodies (META_OBJECTIVE, SUPERVISED_IMITATION)")
    tasks = list(split[TASK_SPLIT])
    if any(str(task.task_id).startswith("tst2_") for task in tasks):
        raise S3BError("S3B runs on validation tasks only; a sealed test task leaked in")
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
                    result = _result_from_payload(payload)
                    rows.append(dict(payload.get("row") or {}))
                    results.append(result)
                    done += 1
                    continue
                start = time.time()
                result, adaptation, bonus_info = _run_one_group(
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
                row = _row_summary(
                    result,
                    task_id=task.task_id,
                    group=group,
                    model_seed=int(seed),
                    policy_seed=POLICY_SEED,
                    adaptation=adaptation,
                    bonus_info=bonus_info,
                    wall_seconds=wall,
                )
                payload = _trajectory_payload(
                    result,
                    stage=STAGE,
                    split_name=TASK_SPLIT,
                    model_seed=int(seed),
                    extra={
                        "warmup_points": WARMUP_POINTS,
                        "candidate_pool": int(contract.ROUTE_B_CANDIDATE_POOL),
                        "policy_seed": POLICY_SEED,
                        "adaptation_steps": ADAPTATION_STEPS,
                        "adaptation_lr": ADAPTATION_LR,
                        "score_scale": float(contract.ROUTE_B_MODEL_BONUS),
                        "action_set": int(contract.ROUTE_B_ACTION_SET),
                    },
                )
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
        "s3b_version": S3B_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "stage": STAGE,
        "split": TASK_SPLIT,
        "budget": int(budget),
        "seeds": [int(value) for value in seeds],
        "groups": list(groups),
        "n_tasks": len(tasks),
        "n_rollouts": len(rows),
        "rows": rows,
        "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
        "ledger_consistency": ledger.assert_consistent(),
        "source_scale": float(source_scale),
        "protocol": {
            "warmup_points": WARMUP_POINTS,
            "candidate_pool": int(contract.ROUTE_B_CANDIDATE_POOL),
            "action_set": int(contract.ROUTE_B_ACTION_SET),
            "policy_seed": POLICY_SEED,
            "adaptation_steps": ADAPTATION_STEPS,
            "adaptation_lr": ADAPTATION_LR,
            "score_scale": float(contract.ROUTE_B_MODEL_BONUS),
            "minimum_score_support": MIN_SUPPORT_FOR_SCORE,
            "gp_length_scale": GP_LENGTH_SCALE,
            "gp_xi": GP_XI,
            "group_arm": dict(GROUP_ARM),
        },
        "a5_disclosure": (
            "The six-group matrix is implemented by the same author as the rest of the "
            "campaign; no independent executor has signed this stage, so S3B is "
            "development evidence and not an independent review PASS."
        ),
    }
    if results:
        summary["group_summary"] = route_b.summarise_rollouts(results)["groups"]
        summary["contrasts"] = group_contrast_family(results)
        summary["provenance"] = provenance_summary(results)
    summary["summary_sha256"] = _write_json(
        os.path.join(root_dir, "%s_summary.json" % STAGE.lower()), summary
    )
    charged = int(ledger.per_stage_charged.get(STAGE, 0))
    if require_full_cap and charged != cap:
        raise S3BError("%s charged %d, frozen cap is %d" % (STAGE, charged, cap))
    return summary


def warmup_from_pool(
    pool: np.ndarray,
    *,
    count: int = WARMUP_POINTS,
    seed: int = BANK_SEED,
) -> np.ndarray:
    """The shared 16-point initialisation, drawn from the common candidate pool.

    Issue #18 section 4 asks for the initialisation to live inside the same
    candidate pool the groups then choose from, so the pool is built first and the
    warm start is a deterministic draw from it.  Every group of every seed sees the
    identical sixteen designs for a given task.
    """
    rows = np.asarray(pool, dtype=float)
    if rows.shape[0] <= int(count):
        raise S3BError(
            "candidate pool holds %d designs, fewer than the %d warm-start points"
            % (rows.shape[0], int(count))
        )
    order = np.random.default_rng(int(seed) + 104729).permutation(rows.shape[0])
    return rows[order[: int(count)]]


def _run_one_group(
    group: str,
    task: Any,
    evaluate_fn: Callable[[Mapping[str, float]], Mapping[str, Any]],
    bundle: Optional["arms_v2.ArmsBundleV2"],
    *,
    trained: Mapping[str, Mapping[str, Any]],
    seed: int,
    budget: int,
    source_scale: float,
) -> Tuple["route_b.RolloutResult", Dict[str, Any], Optional[Dict[str, Any]]]:
    """One (task, group, repeat) trajectory: 16 shared points, then 80 acquisitions."""
    lookup = PaidMemoLookup(evaluate_fn, task)
    pool = route_b.candidate_pool(task, BANK_SEED, size=int(contract.ROUTE_B_CANDIDATE_POOL))
    warmup = warmup_from_pool(pool)
    support_labels: Dict[str, float] = {}
    support_rows: List[np.ndarray] = []
    for unit in warmup:
        answer = lookup.buy(np.asarray(unit, dtype=float))
        if answer.get("valid") and answer.get("cl") is not None:
            support_rows.append(np.asarray(unit, dtype=float))
            support_labels[route_b.design_key(unit)] = float(answer["cl"])
    if group == "B0_GP_EI_REFERENCE":
        result = run_gp_ei_rollout(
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
        adaptation = {"kind": "NONE", "steps": 0, "support_k": int(len(support_rows))}
        _assert_charged(lookup, group, budget, task.task_id, int(seed))
        return result, adaptation, None
    policy = np.asarray(route_b.group_policy(trained, group), dtype=float).reshape(-1).copy()
    adaptation: Dict[str, Any] = {"kind": "NONE", "steps": 0, "support_k": int(len(support_rows))}
    if route_b.GROUP_TARGET_ADAPTATION[group]:
        policy, info = adapt_on_paid_support(
            policy,
            task,
            warmup,
            support_labels,
            source_scale=float(source_scale),
            seed=int(seed) + 17,
        )
        adaptation = {"kind": "PAID_SUPPORT_ASCENT"}
        adaptation.update({key: value for key, value in info.items()})
    arm = group_arm(group)
    predictor = None if arm is None else arms_v2.build_predictor(arm, bundle)
    bonus = None if predictor is None else ConditionedScoreBonus(predictor, task)
    result, _gradient = route_b.run_rollout(
        policy,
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
    result.metadata["score_source"] = route_b.GROUP_SCORE_SOURCE[group]
    result.metadata["training"] = route_b.GROUP_TRAINING[group]
    result.metadata["target_adaptation"] = bool(route_b.GROUP_TARGET_ADAPTATION[group])
    result.metadata["adaptation"] = dict(adaptation)
    _assert_charged(lookup, group, budget, task.task_id, int(seed))
    return result, adaptation, (None if bonus is None else bonus.info())


def make_progress():
    def _report(payload: Mapping[str, Any]) -> None:
        print("[%s] %s" % (STAGE, json.dumps(dict(payload), sort_keys=True)), flush=True)

    return _report


def _assert_charged(
    lookup: "PaidMemoLookup", group: str, budget: int, task_id: str, seed: int
) -> None:
    """Every trajectory must charge exactly its budget, never more and never less."""
    if int(lookup.n_bought) != int(budget):
        raise S3BError(
            "trajectory %s/%s/%d charged %d designs for a budget of %d"
            % (task_id, group, int(seed), int(lookup.n_bought), int(budget))
        )
def source_scale_reference(banks: Sequence["route_b.TaskBank"]) -> float:
    """One frozen reward scale for every evaluation rollout, from the source tasks.

    The step reward and the state features divide by a label scale.  Reading the
    scale of a validation task from its own labels would leak the magnitude of a
    quantity the arm has not finished paying for, so the scale is a single constant:
    the median standard deviation of the 32 source-task P1 label tables.  It is
    computed before the first validation design is bought and never updated.
    """
    if not banks:
        raise S3BError("a reward scale needs at least one source bank")
    values = np.asarray([float(bank.source_scale) for bank in banks], dtype=float)
    scale = float(np.median(values));
    if not np.isfinite(scale) or scale <= 0.0:
        raise S3BError("degenerate source reward scale %r" % (scale,))
    return scale


def provenance_summary(results: Sequence["route_b.RolloutResult"]) -> Dict[str, Any]:
    """Where the best design of each trajectory came from, and who found it first.

    CMTE#1 route B could not answer this: its candidate pool *was* its budget, so a
    "best design" was one of ninety-six points and nothing else.  With a 4096-design
    pool the question becomes meaningful -- was the winner one of the sixteen shared
    warm-start points, or did the acquisition rule actually find something new?
    """
    from_warmup = 0;
    from_acquisition = 0;
    ties_with_reference = 0;
    best_keys: Dict[str, Dict[str, str]] = {}
    for result in results:
        best = result.best_cl
        if best is None:
            continue
        winner = None
        for row in result.history:
            if row.get("valid") and row.get("cl") is not None and float(row["cl"]) >= float(best) - 1e-15:
                winner = row
                break
        if winner is None:
            continue
        if str(winner.get("selection_method")) == "WARM_START":
            from_warmup += 1
        else:
            from_acquisition += 1
        best_keys.setdefault(result.task_id, {})[result.group] = str(winner["design_key"])
    reference = "B0_GP_EI_REFERENCE"
    comparisons = 0;
    matches = 0;
    for task_id, per_group in best_keys.items():
        if reference not in per_group:
            continue
        for group, key in per_group.items():
            if group == reference:
                continue
            comparisons += 1;
            if key == per_group[reference]:
                matches += 1
    return {
        "n_trajectories": int(len(results)),
        "best_from_warm_start": int(from_warmup),
        "best_from_acquisition": int(from_acquisition),
        "warm_start_fraction": (
            float(from_warmup) / float(from_warmup + from_acquisition)
            if (from_warmup + from_acquisition)
            else None
        ),
        "same_best_design_as_reference": int(matches),
        "reference_comparisons": int(comparisons),
        "reference_agreement_fraction": (
            float(matches) / float(comparisons) if comparisons else None
        ),
    }