"""CMTE2 route B: a meta-learned acquisition policy that actually learns.

Issue #18 section 4 names what the CMTE1 route B got wrong, and each defect is
addressed structurally here rather than by tuning:

* candidate pool = budget. CMTE1 scored 96 candidates for a 96-evaluation budget.
  Here candidate_pool returns ROUTE_B_CANDIDATE_POOL = 4096 designs and a rollout
  buys ROUTE_B_BUDGET = 96 of them, so 97.7% of the pool is never evaluated and
  never visible to the policy.
* linear additive score. CMTE1 scored w . x with x linear in the candidate, so a
  global constant cancels inside one ranking step and history cannot reorder
  candidates. Here the score is a small MLP over
  [candidate(4) | task(2) | state(6) | candidate x state(24)], so every state
  number multiplies every candidate coordinate and the same candidate ranks
  differently when the history, the condition or the remaining budget change
  (checked by a counterfactual test).
* argmax rollouts then softmax REINFORCE. Training rollouts sample from the
  categorical policy and every step logs logits, behaviour probability and
  log-probability, so the estimator is on-policy. Evaluation is explicitly greedy
  and takes no policy-gradient step, recorded as behaviour=GREEDY_EVALUATION.
* no post-adaptation return in the meta objective. Every source task is split
  into an independent prefix trajectory (used only for the inner adaptation of the
  policy) and an independent suffix trajectory (whose return is the outer
  objective), with the policy reset to the meta parameters at the start of each
  task.

The outer gradient is the first-order approximation of the meta-policy gradient
(the derivative through the inner step is dropped). META_GRADIENT_APPROXIMATION
records that in every artefact, and exact_expected_return /
exhaustive_policy_gradient let a test compare the sampled estimator against
exhaustive enumeration on a tiny task, so the meta objective is shown reachable
rather than asserted.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import tasks as task_mod
from research.concorde_metaopt.cmte2 import contract

SCHEMA = "cmte2.route_b.v1"
ROUTE_B_VERSION = "1.0.0"

CANDIDATE_DIM = len(contract.ACTIVE_DESIGN_VARIABLES)
TASK_DIM = 2
STATE_DIM = 6
INTERACTION_DIM = CANDIDATE_DIM * STATE_DIM
INPUT_DIM = CANDIDATE_DIM + TASK_DIM + STATE_DIM + INTERACTION_DIM
HIDDEN_DIM = 16
PARAMETER_COUNT = INPUT_DIM * HIDDEN_DIM + HIDDEN_DIM + HIDDEN_DIM + 1

STATE_NAMES = (
    "best_scaled",
    "mean_scaled",
    "last_scaled",
    "budget_fraction_remaining",
    "coverage_fraction",
    "min_distance_to_history",
)

META_GRADIENT_APPROXIMATION = (
    "first-order meta-policy gradient: the suffix return is differentiated at the "
    "adapted policy parameters phi and the derivative through the inner update "
    "(d phi / d theta) is dropped, i.e. dJ/dtheta := dJ/dphi"
)

INVALID_PENALTY = 0.05
SCALE_FLOOR = 1e-6
UNIT_BOX_DIAGONAL = 2.0


class RouteBError(RuntimeError):
    """Raised on a broken pool, rollout, or policy-gradient invariant."""


# ---------------------------------------------------------------------------
# geometry: pools, warm start, normalised condition
# ---------------------------------------------------------------------------


def baseline_unit_design() -> np.ndarray:
    """The task real baseline in unit coordinates (never the lower corner)."""
    out = np.zeros(CANDIDATE_DIM, dtype=float)
    for index, name in enumerate(contract.ACTIVE_DESIGN_VARIABLES):
        lower, upper, baseline = contract.DESIGN_BOUNDS[name]
        out[index] = (float(baseline) - float(lower)) / (float(upper) - float(lower))
    return out


def task_unit_features(task: Any) -> np.ndarray:
    """(alpha, twist) normalised into the full condition box."""
    lo_a, hi_a = contract.FULL_ALPHA_RANGE
    lo_t, hi_t = contract.FULL_TWIST_RANGE
    alpha = (float(task.alpha_deg) - lo_a) / max(SCALE_FLOOR, hi_a - lo_a)
    twist = (float(task.fixed_spanwise_twist_deg) - lo_t) / max(SCALE_FLOOR, hi_t - lo_t)
    return np.asarray([alpha, twist], dtype=float)


def _task_pool_seed(task: Any, seed: int, *, offset: int = 0) -> int:
    digest = task_mod.task_fingerprint(task)
    return int(seed) + int(digest[:6], 16) % 100000 + int(offset)


def candidate_pool(
    task: Any,
    seed: int = 20261129,
    *,
    size: int = contract.ROUTE_B_CANDIDATE_POOL,
) -> np.ndarray:
    """The fixed unit-box candidate pool of one task.

    The pool is far larger than the budget, so the policy always chooses among
    candidates it cannot afford to evaluate. It is deterministic in
    (task, seed), which lets an offline replay and an online rollout share one
    coordinate set and stay comparable.
    """
    size = int(size)
    if size <= int(contract.ROUTE_B_BUDGET):
        raise RouteBError(
            "candidate pool (%d) must exceed the evaluation budget (%d); a pool the "
            "size of the budget is exactly the CMTE1 defect" % (size, contract.ROUTE_B_BUDGET)
        )
    designs = task_mod.sample_designs(size, seed=_task_pool_seed(task, seed), method="sobol")
    return np.asarray([task_mod.design_feature(row) for row in designs], dtype=float)


def warmup_designs(
    task: Any,
    seed: int = 20261129,
    *,
    count: int = contract.INIT_POINTS,
) -> np.ndarray:
    """The shared Sobol warm start: every group buys exactly these 16 first."""
    designs = task_mod.sample_designs(
        int(count), seed=_task_pool_seed(task, seed, offset=7919), method="sobol"
    )
    return np.asarray([task_mod.design_feature(row) for row in designs], dtype=float)


def design_key(unit: np.ndarray) -> str:
    rounded = [round(float(value), 12) for value in np.asarray(unit, dtype=float).reshape(-1)]
    return json.dumps(rounded, separators=(",", ":"))


# ---------------------------------------------------------------------------
# state block
# ---------------------------------------------------------------------------


def min_distance_to_history(candidate: np.ndarray, history: Sequence[Mapping[str, Any]]) -> float:
    """Smallest unit-box distance from a candidate to any already bought design."""
    point = np.asarray(candidate, dtype=float).reshape(-1)
    if not history:
        return 1.0
    rows = np.asarray([row["design"] for row in history], dtype=float)
    if rows.ndim != 2 or rows.shape[1] != point.size:
        raise RouteBError("history designs are not %d-dimensional unit rows" % (point.size,))
    return float(np.min(np.linalg.norm(rows - point.reshape(1, -1), axis=1))) / UNIT_BOX_DIAGONAL


def state_features(
    history: Sequence[Mapping[str, Any]],
    *,
    total_budget: int,
    source_scale: float,
    candidate: Optional[np.ndarray] = None,
) -> np.ndarray:
    """The six state numbers, all derived from this arm own paid history.

    Nothing here reads a label the arm did not buy and nothing reads a candidate
    true value. min_distance_to_history needs the candidate, so it is 1.0 when no
    candidate is supplied (the pool-level default).
    """
    scale = max(float(source_scale), SCALE_FLOOR)
    values = [
        float(row["cl"])
        for row in history
        if row.get("status") == "VALID" and row.get("cl") is not None
    ]
    if values:
        best = max(values) / scale
        mean = float(np.mean(values)) / scale
        last = float(values[-1]) / scale
    else:
        best = 0.0
        mean = 0.0
        last = 0.0
    budget = max(1, int(total_budget))
    remaining = max(0, budget - len(history)) / float(budget)
    coverage = float(len(values)) / float(budget)
    distance = 1.0 if candidate is None else min_distance_to_history(candidate, history)
    return np.asarray([best, mean, last, remaining, coverage, distance], dtype=float)


def policy_input(
    candidate: np.ndarray,
    task: Any,
    history: Sequence[Mapping[str, Any]],
    *,
    total_budget: int,
    source_scale: float,
) -> np.ndarray:
    """One policy input row: [candidate | condition | state | candidate x state].

    The interaction block is what makes the ranking depend on the state: without
    it a linear score over a candidate can only add a per-step constant, which
    cancels in the ranking (the CMTE1 defect).
    """
    point = np.asarray(candidate, dtype=float).reshape(-1)
    if point.size != CANDIDATE_DIM:
        raise RouteBError("candidate has %d coordinates, expected %d" % (point.size, CANDIDATE_DIM))
    task_row = task_unit_features(task)
    state = state_features(history, total_budget=total_budget, source_scale=source_scale, candidate=point)
    interaction = np.outer(point, state).reshape(-1)
    return np.concatenate([point, task_row, state, interaction]).astype(float)


def policy_inputs(
    candidates: np.ndarray,
    task: Any,
    history: Sequence[Mapping[str, Any]],
    *,
    total_budget: int,
    source_scale: float,
) -> np.ndarray:
    rows = [
        policy_input(
            candidate, task, history, total_budget=total_budget, source_scale=source_scale
        )
        for candidate in np.asarray(candidates, dtype=float)
    ]
    if not rows:
        return np.zeros((0, INPUT_DIM), dtype=float)
    return np.vstack(rows)


# ---------------------------------------------------------------------------
# policy parameters and forward pass
# ---------------------------------------------------------------------------


def _xavier(input_dim: int, hidden_dim: int, seed: int) -> np.ndarray:
    """Xavier-uniform weights plus zero biases, flattened into one vector."""
    rng = np.random.default_rng(int(seed))
    def _uniform(fan_in: int, fan_out: int) -> np.ndarray:
        limit = float(np.sqrt(6.0 / float(fan_in + fan_out)))
        return rng.uniform(-limit, limit, size=(fan_in, fan_out))
    w1 = _uniform(INPUT_DIM, hidden_dim)
    b1 = np.zeros(hidden_dim, dtype=float)
    w2 = _uniform(hidden_dim, 1).reshape(hidden_dim)
    b2 = np.zeros(1, dtype=float)
    return np.concatenate([w1.reshape(-1), b1, w2, b2]).astype(float)


def init_policy_parameters(seed: int = 7, *, hidden_dim: int = HIDDEN_DIM) -> np.ndarray:
    """Meta parameters theta of the acquisition policy."""
    if int(hidden_dim) < 2:
        raise RouteBError("hidden dimension must be at least two")
    return _xavier(INPUT_DIM, int(hidden_dim), seed)


def parameter_shapes(hidden_dim: int = HIDDEN_DIM) -> Dict[str, Tuple[int, ...]]:
    hidden_dim = int(hidden_dim)
    return {
        "w1": (INPUT_DIM, hidden_dim),
        "b1": (hidden_dim,),
        "w2": (hidden_dim,),
        "b2": (1,),
    }


def unpack_parameters(flat: np.ndarray, *, hidden_dim: int = HIDDEN_DIM) -> Dict[str, np.ndarray]:
    shapes = parameter_shapes(hidden_dim)
    values = np.asarray(flat, dtype=float).reshape(-1)
    expected = sum(int(np.prod(shape)) for shape in shapes.values())
    if values.size != expected:
        raise RouteBError("parameter vector has %d entries, expected %d" % (values.size, expected))
    out: Dict[str, np.ndarray] = {}
    cursor = 0
    for name, shape in shapes.items():
        size = int(np.prod(shape))
        out[name] = values[cursor : cursor + size].reshape(shape)
        cursor += size
    return out


def pack_parameters(arrays: Mapping[str, np.ndarray]) -> np.ndarray:
    return np.concatenate([np.asarray(arrays[name], dtype=float).reshape(-1) for name in ("w1", "b1", "w2", "b2")])


def forward(flat: np.ndarray, inputs: np.ndarray, *, hidden_dim: int = HIDDEN_DIM) -> Dict[str, np.ndarray]:
    """tanh hidden layer, linear scalar logit; returns the cache the gradient needs."""
    arrays = unpack_parameters(flat, hidden_dim=hidden_dim)
    x = np.asarray(inputs, dtype=float)
    if x.ndim != 2 or x.shape[1] != INPUT_DIM:
        raise RouteBError("policy input must be (n, %d), got %r" % (INPUT_DIM, x.shape))
    pre = x @ arrays["w1"] + arrays["b1"]
    hidden = np.tanh(pre)
    logits = hidden @ arrays["w2"] + float(arrays["b2"][0])
    return {"inputs": x, "hidden": hidden, "logits": logits, "arrays": arrays}


def softmax(logits: np.ndarray, *, temperature: float = contract.ROUTE_B_TEMPERATURE) -> np.ndarray:
    values = np.asarray(logits, dtype=float).reshape(-1)
    if not np.all(np.isfinite(values)):
        raise RouteBError("policy logits are not finite")
    temp = float(temperature)
    if temp <= 0.0:
        raise RouteBError("policy temperature must be positive")
    scaled = values / temp
    scaled = scaled - float(np.max(scaled))
    weights = np.exp(scaled)
    total = float(np.sum(weights))
    if not np.isfinite(total) or total <= 0.0:
        raise RouteBError("softmax normaliser is not positive")
    return weights / total


def log_softmax(logits: np.ndarray, *, temperature: float = contract.ROUTE_B_TEMPERATURE) -> np.ndarray:
    probabilities = softmax(logits, temperature=temperature)
    return np.log(np.maximum(probabilities, 1e-300))


def sample_action(
    flat: np.ndarray,
    inputs: np.ndarray,
    rng: np.random.Generator,
    *,
    temperature: float = contract.ROUTE_B_TEMPERATURE,
    hidden_dim: int = HIDDEN_DIM,
) -> Dict[str, Any]:
    """Sample one categorical action and log everything an on-policy step needs."""
    cache = forward(flat, inputs, hidden_dim=hidden_dim)
    probabilities = softmax(cache["logits"], temperature=temperature)
    index = int(rng.choice(probabilities.size, p=probabilities))
    return {
        "index": index,
        "probabilities": probabilities,
        "logits": np.asarray(cache["logits"], dtype=float),
        "behaviour_probability": float(probabilities[index]),
        "log_probability": float(np.log(max(probabilities[index], 1e-300))),
        "temperature": float(temperature),
        "cache": cache,
    }


def greedy_action(
    flat: np.ndarray,
    inputs: np.ndarray,
    *,
    hidden_dim: int = HIDDEN_DIM,
) -> Dict[str, Any]:
    """Deterministic evaluation step; no gradient is taken from it."""
    cache = forward(flat, inputs, hidden_dim=hidden_dim)
    logits = np.asarray(cache["logits"], dtype=float)
    index = int(np.argmax(logits))
    return {"index": index, "logits": logits, "cache": cache}


def log_probability_gradient(
    cache: Mapping[str, np.ndarray],
    chosen: int,
    *,
    advantage: float = 1.0,
    temperature: float = contract.ROUTE_B_TEMPERATURE,
    hidden_dim: int = HIDDEN_DIM,
) -> np.ndarray:
    """Gradient of -(advantage * log pi(a|s)) w.r.t. the flat parameter vector.

    Closed form through the tanh MLP: with g_logits = -(e_a - p) * adv / T the
    chain rule gives dL/dW2 = h^T g, dL/db2 = g, dL/dW1 = (g W2^T * (1-h^2))^T x.
    """
    arrays = {name: np.asarray(cache["arrays"][name], dtype=float) for name in ("w1", "b1", "w2", "b2")}
    hidden = np.asarray(cache["hidden"], dtype=float)
    x = np.asarray(cache["inputs"], dtype=float)
    logits = np.asarray(cache["logits"], dtype=float)
    probabilities = softmax(logits, temperature=temperature)
    # d[-log pi(a|s)]/d logits = p - e_a, times 1/T for the temperature scale.
    grad_logits = probabilities.copy()
    grad_logits[int(chosen)] -= 1.0
    grad_logits = grad_logits * (float(advantage) / float(temperature))
    grad_w2 = hidden.T @ grad_logits
    grad_b2 = np.asarray([float(np.sum(grad_logits))], dtype=float)
    grad_hidden = np.outer(grad_logits, arrays["w2"])
    grad_pre = grad_hidden * (1.0 - hidden * hidden)
    grad_w1 = x.T @ grad_pre
    grad_b1 = np.sum(grad_pre, axis=0)
    return pack_parameters({"w1": grad_w1, "b1": grad_b1, "w2": grad_w2, "b2": grad_b2})


# ---------------------------------------------------------------------------
# label banks: the only place a true CL enters a rollout
# ---------------------------------------------------------------------------


class LabelBank:
    """A finite set of already-known (design, CL) labels for one task.

    Route B never buys an aerodynamic evaluation: it selects designs inside a bank
    whose labels were paid for elsewhere (the CMTE1 P1 corpus for source tasks, the
    sealed query set for test tasks). Two guards matter:

    * a design outside the bank is refused, so a rollout cannot silently fall back
      to a label the arm was not entitled to;
    * every served label is counted, so the reported coverage is the number of
      designs actually revealed rather than the number of steps executed.
    """

    def __init__(
        self,
        task_id: str,
        labels: Mapping[str, float],
        *,
        kind: str = "BANK",
        unavailable: Optional[Mapping[str, str]] = None,
    ) -> None:
        if not labels and not unavailable:
            raise RouteBError("label bank for %s is empty" % (task_id,))
        self.task_id = str(task_id)
        self.kind = str(kind)
        self._labels = {str(key): float(value) for key, value in labels.items()}
        self._unavailable = {str(key): str(value) for key, value in (unavailable or {}).items()}
        self.n_calls = 0
        self._served: Dict[str, float] = {}

    def __len__(self) -> int:
        return len(self._labels)

    def __contains__(self, key: object) -> bool:
        return str(key) in self._labels

    def keys(self) -> Tuple[str, ...]:
        return tuple(self._labels.keys())

    def serve(self, unit: np.ndarray) -> Dict[str, Any]:
        key = design_key(unit)
        self.n_calls += 1
        if key in self._labels:
            value = self._labels[key]
            self._served[key] = value
            return {"status": "VALID", "valid": True, "cl": float(value), "design_key": key}
        if key in self._unavailable:
            return {
                "status": self._unavailable[key],
                "valid": False,
                "cl": None,
                "design_key": key,
            }
        raise RouteBError(
            "design %s is not in the %s label bank of %s; a rollout may only buy "
            "designs whose label the campaign already paid for" % (key, self.kind, self.task_id)
        )

    @property
    def n_revealed(self) -> int:
        return len(self._served)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "kind": self.kind,
            "n_labels": len(self._labels),
            "n_unavailable": len(self._unavailable),
            "n_calls": self.n_calls,
            "n_revealed": self.n_revealed,
        }


def _unique_bank(labels: Mapping[str, float]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for key, value in labels.items():
        if key in out:
            raise RouteBError("duplicate design key %r in a label bank" % (key,))
        out[str(key)] = float(value)
    return out


def split_label_bank(
    task_id: str,
    labels: Mapping[str, float],
    *,
    prefix_fraction: float = 0.5,
    seed: int = 20261129,
) -> Tuple[LabelBank, LabelBank]:
    """Split one task labels into a disjoint prefix bank and suffix bank.

    The split exists so the inner adaptation of the meta policy only sees prefix
    labels and the outer return only sees suffix labels. A design appearing in both
    would leak the outer objective into the adaptation, so the two key sets are
    asserted disjoint rather than merely sampled independently.
    """
    table = _unique_bank(labels)
    keys = sorted(table)
    if len(keys) < 4:
        raise RouteBError("task %s has only %d labelled designs" % (task_id, len(keys)))
    fraction = float(prefix_fraction)
    if not 0.0 < fraction < 1.0:
        raise RouteBError("prefix fraction must lie strictly between zero and one")
    order = np.random.default_rng(int(seed)).permutation(len(keys))
    cut = int(round(fraction * len(keys)))
    cut = max(1, min(len(keys) - 1, cut))
    prefix_keys = [keys[int(index)] for index in order[:cut]]
    suffix_keys = [keys[int(index)] for index in order[cut:]]
    if set(prefix_keys) & set(suffix_keys):
        raise RouteBError("prefix and suffix label banks overlap for %s" % (task_id,))
    return (
        LabelBank(task_id, {key: table[key] for key in prefix_keys}, kind="PREFIX"),
        LabelBank(task_id, {key: table[key] for key in suffix_keys}, kind="SUFFIX"),
    )


# ---------------------------------------------------------------------------
# action mask: which pool candidates are offered to the policy at one step
# ---------------------------------------------------------------------------


def draw_action_mask(
    pool: np.ndarray,
    *,
    used: Sequence[int],
    rng: np.random.Generator,
    size: int = contract.ROUTE_B_ACTION_SET,
) -> np.ndarray:
    """Uniformly sample the action set of one step from the unused pool entries.

    The mask is stochastic and recorded, so the action set is never the whole pool
    (which would make the pool size the budget again) and never a deterministic
    prefix of it (which would make some candidates unreachable in every rollout).
    """
    total = int(np.asarray(pool).shape[0])
    taken = np.zeros(total, dtype=bool)
    for index in used:
        taken[int(index)] = True
    available = np.flatnonzero(~taken)
    need = int(size)
    if need <= 0:
        raise RouteBError("action set size must be positive")
    if available.size <= need:
        return available
    picks = rng.choice(available.size, size=need, replace=False)
    return np.sort(available[picks])


def model_bonus(
    predictor: Optional[Any],
    task: Any,
    candidates: np.ndarray,
    *,
    scale: float = contract.ROUTE_B_MODEL_BONUS,
) -> np.ndarray:
    """Standardised surrogate prediction added to the policy logits.

    This is the factor that separates B1 (JT score), B2 (MAML score) and B3 (CMTE
    score): all three run the same meta-learned acquisition policy and differ only
    in which frozen expert scores the candidates. A predictor of None returns zeros,
    which is the B0 GP-EI reference case.
    """
    rows = np.asarray(candidates, dtype=float)
    if predictor is None or rows.size == 0:
        return np.zeros(rows.shape[0], dtype=float)
    designs = [task_mod.design_from_feature(row) for row in rows]
    predictions = np.asarray(predictor.predict(task, designs), dtype=float).reshape(-1)
    if predictions.size != rows.shape[0]:
        raise RouteBError(
            "predictor returned %d scores for %d candidates" % (predictions.size, rows.shape[0])
        )
    if not np.all(np.isfinite(predictions)):
        raise RouteBError("predictor scores are not finite")
    spread = float(np.std(predictions))
    if spread <= SCALE_FLOOR:
        return np.zeros(predictions.size, dtype=float)
    return float(scale) * (predictions - float(np.mean(predictions))) / spread


# ---------------------------------------------------------------------------
# lookups: offline bank replay or a paid online evaluation
# ---------------------------------------------------------------------------


def bank_designs(bank: LabelBank) -> np.ndarray:
    """Unit coordinates of every labelled design in a bank, in key order."""
    rows = [json.loads(key) for key in bank.keys()]
    if not rows:
        raise RouteBError("label bank %s exposes no designs" % (bank.task_id,))
    return np.asarray(rows, dtype=float)


def warmup_from_bank(
    bank: LabelBank,
    *,
    count: int = contract.INIT_POINTS,
    seed: int = 20261129,
) -> np.ndarray:
    """Pick the shared warm start inside a bank so every group can afford it."""
    pool = bank_designs(bank)
    if pool.shape[0] <= int(count):
        raise RouteBError(
            "bank %s holds %d designs, fewer than the %d warm-start points"
            % (bank.task_id, pool.shape[0], int(count))
        )
    order = np.random.default_rng(int(seed) + 104729).permutation(pool.shape[0])
    return pool[order[: int(count)]]


def paid_lookup(evaluate_fn: Callable[[Mapping[str, float]], Mapping[str, Any]], task: Any):
    """Wrap a real evaluator so a route-B step pays the campaign ledger.

    The evaluator is the same fixed-alpha entry point every other stage uses; this
    wrapper only converts a unit coordinate into the physical design that entry
    point expects and normalises the record shape.
    """

    def lookup(unit: np.ndarray) -> Dict[str, Any]:
        design = task_mod.design_from_feature(np.asarray(unit, dtype=float))
        record = dict(evaluate_fn(design))
        cl = record.get("cl")
        status = str(record.get("status", "UNKNOWN"))
        valid = status == "VALID" and cl is not None
        return {
            "status": status,
            "valid": bool(valid),
            "cl": float(cl) if valid else None,
            "design_key": design_key(unit),
            "record": record,
        }

    return lookup


# ---------------------------------------------------------------------------
# reward
# ---------------------------------------------------------------------------


def step_reward(
    previous_best: Optional[float],
    current_best: Optional[float],
    step_index: int,
    *,
    budget: int,
    source_scale: float,
    valid: bool,
    invalid_penalty: float = INVALID_PENALTY,
) -> float:
    """Budget-weighted improvement, the CMTE1 route-B reward kept for continuity.

    A late improvement is worth less than an early one ((B - t + 1) weight) and an
    invalid evaluation is charged a flat penalty, so the policy cannot win by
    proposing infeasible designs.
    """
    scale = max(float(source_scale), SCALE_FLOOR)
    gain = 0.0
    if valid and current_best is not None:
        before = 0.0 if previous_best is None else float(previous_best)
        gain = (float(current_best) - before) / scale
    weight = float(int(budget) - int(step_index) + 1)
    penalty = 0.0 if valid else float(invalid_penalty)
    return float(weight * gain - penalty)


@dataclass
class RolloutResult:
    """One full route-B trajectory over a pool, with the on-policy log intact."""

    task_id: str
    group: str
    budget: int
    behaviour: str
    policy_fingerprint: str
    history: List[Dict[str, Any]] = field(default_factory=list)
    step_log: List[Dict[str, Any]] = field(default_factory=list)
    total_return: float = 0.0
    n_valid: int = 0
    n_invalid: int = 0
    wall_seconds: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def best_cl(self) -> Optional[float]:
        values = [row["cl"] for row in self.history if row.get("valid") and row.get("cl") is not None]
        return float(max(values)) if values else None

    def anytime(self, checkpoints: Sequence[int] = contract.ROUTE_B_CHECKPOINTS) -> Dict[str, Optional[float]]:
        out: Dict[str, Optional[float]] = {}
        for point in checkpoints:
            upto = self.history[: int(point)]
            values = [row["cl"] for row in upto if row.get("valid") and row.get("cl") is not None]
            out[str(int(point))] = float(max(values)) if values else None
        return out

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": SCHEMA,
            "route_b_version": ROUTE_B_VERSION,
            "task_id": self.task_id,
            "group": self.group,
            "budget": int(self.budget),
            "behaviour": self.behaviour,
            "policy_fingerprint": self.policy_fingerprint,
            "history": [dict(row) for row in self.history],
            "step_log": [dict(row) for row in self.step_log],
            "total_return": float(self.total_return),
            "best_cl": self.best_cl,
            "anytime_best_cl": self.anytime(),
            "n_valid": int(self.n_valid),
            "n_invalid": int(self.n_invalid),
            "wall_seconds": float(self.wall_seconds),
            "metadata": dict(self.metadata),
            "meta_gradient_approximation": META_GRADIENT_APPROXIMATION,
        }



# ---------------------------------------------------------------------------
# policy fingerprint and exhaustive checks (used by tests)
# ---------------------------------------------------------------------------


def policy_fingerprint(flat: np.ndarray) -> str:
    import hashlib

    values = np.asarray(flat, dtype=float).reshape(-1)
    payload = ",".join("%.12g" % float(value) for value in values)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _action_grid(
    flat: np.ndarray,
    inputs: np.ndarray,
    rewards: Sequence[float],
    *,
    temperature: float,
    hidden_dim: int,
) -> Tuple[np.ndarray, np.ndarray]:
    """Softmax over the candidate rows and the matching reward vector.

    One forward pass over n candidate inputs yields n logits; the categorical
    action is which candidate to buy, so the softmax runs across rows, not across
    output units.
    """
    x = np.asarray(inputs, dtype=float)
    if x.ndim == 1:
        x = x.reshape(1, -1)
    cache = forward(flat, x, hidden_dim=hidden_dim)
    probabilities = softmax(np.asarray(cache["logits"], dtype=float).reshape(-1), temperature=temperature)
    values = np.asarray(rewards, dtype=float).reshape(-1)
    if values.size != probabilities.size:
        raise RouteBError("reward vector does not match the candidate set")
    return probabilities, values


def exact_expected_return(
    flat: np.ndarray,
    inputs: np.ndarray,
    rewards: Sequence[float],
    *,
    temperature: float = contract.ROUTE_B_TEMPERATURE,
    hidden_dim: int = HIDDEN_DIM,
) -> float:
    """Closed-form one-step expected reward, for exhaustive comparison in tests."""
    probabilities, values = _action_grid(
        flat, inputs, rewards, temperature=temperature, hidden_dim=hidden_dim
    )
    return float(np.sum(probabilities * values))


def exhaustive_policy_gradient(
    flat: np.ndarray,
    inputs: np.ndarray,
    rewards: Sequence[float],
    *,
    temperature: float = contract.ROUTE_B_TEMPERATURE,
    hidden_dim: int = HIDDEN_DIM,
) -> np.ndarray:
    """Exact gradient of exact_expected_return (ascent direction).

    Enumerates every action, so a test can check that gradient ascent on this
    closed form increases the expected reward, which proves the parameterisation
    is reachable before any sampled estimator is trusted.
    """
    x = np.asarray(inputs, dtype=float)
    if x.ndim == 1:
        x = x.reshape(1, -1)
    probabilities, values = _action_grid(
        flat, x, rewards, temperature=temperature, hidden_dim=hidden_dim
    )
    cache = forward(flat, x, hidden_dim=hidden_dim)
    baseline = float(np.sum(probabilities * values))
    total = np.zeros(INPUT_DIM * hidden_dim + hidden_dim + hidden_dim + 1, dtype=float)
    for index in range(probabilities.size):
        weight = float(probabilities[index]) * (float(values[index]) - baseline)
        # log_probability_gradient returns the gradient of -log pi, so the policy
        # gradient of E[R] is the negative of the weighted sum below.
        total -= weight * log_probability_gradient(
            cache, index, advantage=1.0, temperature=temperature, hidden_dim=hidden_dim
        )
    return total


def listwise_targets(
    rewards: Sequence[float],
    *,
    temperature: float = 0.05,
) -> np.ndarray:
    """Softmax over standardised rewards: the supervised imitation target."""
    values = np.asarray(rewards, dtype=float).reshape(-1)
    if values.size == 0:
        raise RouteBError("empty reward vector")
    spread = float(np.std(values))
    if spread <= SCALE_FLOOR:
        return np.full(values.size, 1.0 / values.size, dtype=float)
    return softmax((values - float(np.mean(values))) / max(SCALE_FLOOR, spread), temperature=temperature)


def listwise_cross_entropy_gradient(
    cache: Mapping[str, np.ndarray],
    targets: np.ndarray,
    *,
    hidden_dim: int = HIDDEN_DIM,
) -> np.ndarray:
    """Gradient of the listwise cross-entropy w.r.t. the flat parameter vector."""
    arrays = {name: np.asarray(cache["arrays"][name], dtype=float) for name in ("w1", "b1", "w2", "b2")}
    hidden = np.asarray(cache["hidden"], dtype=float)
    x = np.asarray(cache["inputs"], dtype=float)
    probabilities = softmax(cache["logits"], temperature=contract.ROUTE_B_TEMPERATURE)
    wanted = np.asarray(targets, dtype=float).reshape(-1)
    if wanted.size != probabilities.size:
        raise RouteBError("imitation target does not match the action set")
    grad_logits = probabilities - wanted
    grad_w2 = hidden.T @ grad_logits
    grad_b2 = np.asarray([float(np.sum(grad_logits))], dtype=float)
    grad_hidden = np.outer(grad_logits, arrays["w2"])
    grad_pre = grad_hidden * (1.0 - hidden * hidden)
    grad_w1 = x.T @ grad_pre
    grad_b1 = np.sum(grad_pre, axis=0)
    return pack_parameters({"w1": grad_w1, "b1": grad_b1, "w2": grad_w2, "b2": grad_b2})


# ---------------------------------------------------------------------------
# rollout
# ---------------------------------------------------------------------------


def run_rollout(
    policy: np.ndarray,
    task: Any,
    lookup: Callable[[np.ndarray], Mapping[str, Any]],
    pool: np.ndarray,
    *,
    group: str,
    budget: int = contract.ROUTE_B_BUDGET,
    source_scale: float,
    warmup: Optional[np.ndarray] = None,
    predictor: Optional[Any] = None,
    bonus_fn: Optional[Callable[[Sequence[Dict[str, Any]], np.ndarray], np.ndarray]] = None,
    temperature: float = contract.ROUTE_B_TEMPERATURE,
    action_set: int = contract.ROUTE_B_ACTION_SET,
    behaviour: str = "ON_POLICY_SAMPLING",
    seed: int = 7,
) -> Tuple[RolloutResult, Optional[np.ndarray]]:
    """Execute one route-B trajectory over a candidate pool.

    behaviour="ON_POLICY_SAMPLING" samples the categorical policy at every step and
    records logits, behaviour probability and log-probability, so the returned
    gradient is a genuine on-policy estimate. behaviour="GREEDY_EVALUATION" takes
    the argmax and returns no gradient, which is the only honest way to run a
    greedy policy without pretending the deterministic choice was sampled.

    The returned gradient is the on-policy estimate of the expected-return gradient;
    the caller performs the ascent, which is exactly what separates the inner update
    of the meta objective from a plain evaluation.
    """
    if behaviour not in ("ON_POLICY_SAMPLING", "GREEDY_EVALUATION"):
        raise RouteBError("unknown rollout behaviour %r" % (behaviour,))
    rows = np.asarray(pool, dtype=float)
    if rows.ndim != 2 or rows.shape[1] != CANDIDATE_DIM:
        raise RouteBError("candidate pool must be (n, %d)" % (CANDIDATE_DIM,))
    total = int(budget)
    if total <= 0:
        raise RouteBError("rollout budget must be positive")
    rng = np.random.default_rng(int(seed) + 15485863)
    parameters = np.asarray(policy, dtype=float).reshape(-1).copy()
    result = RolloutResult(
        task_id=str(task.task_id),
        group=str(group),
        budget=total,
        behaviour=str(behaviour),
        policy_fingerprint=policy_fingerprint(policy),
        metadata={
            "pool_size": int(rows.shape[0]),
            "action_set": int(action_set),
            "temperature": float(temperature),
            "has_predictor": predictor is not None,
            "has_bonus_fn": bonus_fn is not None,
        },
    );
    used: List[int] = []
    used_keys: Dict[str, int] = {}
    pool_keys = [design_key(row) for row in rows]
    pool_key_index: Dict[str, int] = {}
    for index, key in enumerate(pool_keys):
        pool_key_index.setdefault(key, index)
    best: Optional[float] = None
    rewards: List[float] = []
    step_inputs: List[np.ndarray] = []

    def _record(unit: np.ndarray, method: str, answer: Mapping[str, Any], step: float) -> Dict[str, Any]:
        cl = answer.get("cl")
        valid = bool(answer.get("valid", False)) and cl is not None
        return {
            "index": len(result.history),
            "design": [float(value) for value in np.asarray(unit, dtype=float).reshape(-1)],
            "design_key": str(answer.get("design_key", design_key(unit))),
            "status": str(answer.get("status", "UNKNOWN")),
            "valid": bool(valid),
            "cl": float(cl) if valid else None,
            "selection_method": str(method),
            "step_reward": float(step),
        }

    def _advance(record: Mapping[str, Any], step_index: int) -> float:
        nonlocal best
        valid = bool(record["valid"])
        cl = record["cl"]
        previous = best
        if valid and cl is not None and (best is None or float(cl) > best):
            best = float(cl)
        return step_reward(
            previous,
            best,
            step_index,
            budget=total,
            source_scale=source_scale,
            valid=valid,
        )

    if warmup is not None:
        warmup_rows = np.asarray(warmup, dtype=float)
        if warmup_rows.shape[0] > total:
            raise RouteBError("warm start has more points than the budget")
        for unit in warmup_rows:
            key = design_key(unit)
            if key in used_keys:
                raise RouteBError("warm start repeats design %s" % (key,))
            used_keys[key] = len(result.history)
            if key in pool_key_index:
                used.append(int(pool_key_index[key]))
            answer = dict(lookup(unit))
            record = _record(unit, "WARM_START", answer, 0.0)
            record["step_reward"] = _advance(record, len(result.history) + 1)
            result.history.append(record)
            if record["valid"]:
                result.n_valid += 1
            else:
                result.n_invalid += 1
            rewards.append(float(record["step_reward"]))

    while len(result.history) < total:
        pool_index = draw_action_mask(rows, used=used, rng=rng, size=action_set)
        if pool_index.size == 0:
            raise RouteBError(
                "candidate pool exhausted after %d of %d steps" % (len(result.history), total)
            )
        candidates = rows[pool_index]
        inputs = policy_inputs(
            candidates, task, result.history, total_budget=total, source_scale=source_scale
        )
        if bonus_fn is not None:
            bonus = np.asarray(bonus_fn(result.history, candidates), dtype=float).reshape(-1)
            if bonus.size != candidates.shape[0]:
                raise RouteBError(
                    "bonus_fn returned %d bonuses for %d candidates"
                    % (bonus.size, candidates.shape[0])
                )
            if not np.all(np.isfinite(bonus)):
                raise RouteBError("bonus_fn returned non-finite bonuses")
        else:
            bonus = model_bonus(predictor, task, candidates)
        step_index = len(result.history) + 1
        cache = forward(parameters, inputs)
        logits = np.asarray(cache["logits"], dtype=float) + bonus
        probabilities = softmax(logits, temperature=temperature)
        if behaviour == "ON_POLICY_SAMPLING":
            chosen = int(rng.choice(probabilities.size, p=probabilities))
            log_probability = float(np.log(max(probabilities[chosen], 1e-300)))
        else:
            chosen = int(np.argmax(logits))
            log_probability = None
        unit = candidates[chosen]
        key = design_key(unit)
        if key in used_keys:
            raise RouteBError("policy selected an already-evaluated design")
        used_keys[key] = len(result.history)
        used.append(int(pool_index[chosen]))
        answer = dict(lookup(unit))
        record = _record(unit, behaviour, answer, 0.0)
        record["step_reward"] = _advance(record, step_index)
        result.history.append(record)
        if record["valid"]:
            result.n_valid += 1
        else:
            result.n_invalid += 1
        rewards.append(float(record["step_reward"]))
        step_inputs.append(inputs)
        result.step_log.append(
            {
                "step": int(step_index),
                "pool_index": [int(value) for value in pool_index],
                "logits": [float(value) for value in logits],
                "behaviour_probabilities": [float(value) for value in probabilities],
                "chosen_local": int(chosen),
                "chosen_pool_index": int(pool_index[chosen]),
                "log_probability": (None if log_probability is None else float(log_probability)),
                "reward": float(record["step_reward"]),
                "step_reward": float(record["step_reward"]),
            }
        )

    result.total_return = float(np.sum(rewards))
    gradient: Optional[np.ndarray] = None
    if behaviour == "ON_POLICY_SAMPLING" and step_inputs:
        returns = np.asarray([row["step_reward"] for row in result.step_log], dtype=float)
        baseline = float(np.mean(returns)) if returns.size else 0.0
        accumulator = np.zeros(parameters.size, dtype=float)
        for row, inputs, value in zip(result.step_log, step_inputs, returns):
            advantage = float(value) - baseline
            cache = forward(parameters, inputs)
            accumulator += log_probability_gradient(
                cache,
                int(row["chosen_local"]),
                advantage=advantage,
                temperature=temperature,
            )
        # log_probability_gradient returns the gradient of (-log pi), so negating the
        # weighted sum yields the policy gradient of the expected return itself.
        gradient = -accumulator / max(1, len(result.step_log))
    result.metadata["n_steps_logged"] = len(result.step_log)
    result.metadata["final_policy_fingerprint"] = policy_fingerprint(parameters)
    return result, gradient

# ---------------------------------------------------------------------------
# meta training: prefix adaptation + suffix return, reset per task
# ---------------------------------------------------------------------------


@dataclass
class TaskBank:
    """Everything one source task exposes to route-B meta training.

    The prefix bank is the only thing the inner adaptation may see; the suffix bank
    is the only thing the outer return may see. Both are disjoint slices of labels
    the campaign already paid for, so meta training costs no aerodynamic evaluation.

    `pool` is the coordinate set the policy may choose from. In an offline replay it
    is the labelled subset (an unlabelled coordinate cannot be scored without
    paying for it); in the online configuration it is the 4096-design Sobol pool of
    candidate_pool and the lookup is the paid evaluator. `pool_kind` records which
    of the two a rollout was run on, so an artefact can never be misread.
    """

    task: Any
    pool: np.ndarray
    prefix: LabelBank
    suffix: LabelBank
    warmup: np.ndarray
    source_scale: float
    pool_kind: str = "LABELLED_OFFLINE_POOL"

    def __post_init__(self) -> None:
        overlap = set(self.prefix.keys()) & set(self.suffix.keys())
        if overlap:
            raise RouteBError(
                "task %s shares %d labelled designs between the prefix and suffix bank"
                % (self.task.task_id, len(overlap))
            )
        if len(self.prefix) < 2 or len(self.suffix) < 2:
            raise RouteBError("both route-B banks of %s need at least two designs" % (self.task.task_id,))

    @property
    def pool_prefix(self) -> np.ndarray:
        return bank_designs(self.prefix)

    @property
    def pool_suffix(self) -> np.ndarray:
        return bank_designs(self.suffix)


def build_task_bank(
    task: Any,
    labels: Mapping[str, float],
    *,
    seed: int = 20261129,
    prefix_fraction: float = 0.5,
    warmup_count: int = contract.INIT_POINTS,
    pool_kind: str = "LABELLED_OFFLINE_POOL",
) -> TaskBank:
    """Assemble the disjoint prefix/suffix banks of one task from paid labels."""
    table = _unique_bank(labels)
    if len(table) <= int(contract.ROUTE_B_BUDGET):
        raise RouteBError(
            "task %s exposes %d labelled designs, no more than the %d-step budget; "
            "the policy would exhaust the pool" % (task.task_id, len(table), contract.ROUTE_B_BUDGET)
        )
    prefix, suffix = split_label_bank(
        task.task_id, table, prefix_fraction=prefix_fraction, seed=seed
    )
    pool = bank_designs(LabelBank(task.task_id, table, kind="ALL"))
    suffix_keys = list(suffix.keys())
    order = np.random.default_rng(int(seed) + 104729).permutation(len(suffix_keys))
    warmup_keys = [suffix_keys[int(index)] for index in order[: int(warmup_count)]]
    if len(warmup_keys) < int(warmup_count):
        raise RouteBError(
            "suffix bank of %s holds %d designs, fewer than the %d warm-start points"
            % (task.task_id, len(suffix_keys), int(warmup_count))
        )
    warmup = np.asarray([json.loads(key) for key in warmup_keys], dtype=float)
    values = np.asarray(list(table.values()), dtype=float)
    scale = float(np.std(values))
    if not np.isfinite(scale) or scale <= SCALE_FLOOR:
        raise RouteBError("task %s has a degenerate label scale" % (task.task_id,))
    return TaskBank(
        task=task,
        pool=pool,
        prefix=prefix,
        suffix=suffix,
        warmup=warmup,
        source_scale=scale,
        pool_kind=str(pool_kind),
    )


def adapt_policy(
    policy: np.ndarray,
    bank: TaskBank,
    *,
    steps: int,
    learning_rate: float = 0.02,
    seed: int = 7,
    action_set: int = contract.ROUTE_B_ACTION_SET,
    temperature: float = contract.ROUTE_B_TEMPERATURE,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Inner update: run a prefix rollout and ascend the prefix return.

    The rollout starts at the incoming parameters and the returned parameters are
    the adapted phi. Every call starts from the argument, so an outer step always
    resets to the meta parameters rather than chaining across tasks.
    """
    result, gradient = run_rollout(
        policy,
        bank.task,
        bank.prefix.serve,
        bank.pool_prefix,
        group="PREFIX_ADAPTATION",
        budget=int(steps),
        source_scale=bank.source_scale,
        warmup=None,
        predictor=None,
        temperature=temperature,
        action_set=action_set,
        behaviour="ON_POLICY_SAMPLING",
        seed=seed,
    )
    if gradient is None:
        raise RouteBError("prefix adaptation produced no gradient")
    adapted = np.asarray(policy, dtype=float).reshape(-1) + float(learning_rate) * gradient
    return adapted, {
        "prefix_return": float(result.total_return),
        "prefix_best_cl": result.best_cl,
        "prefix_valid": int(result.n_valid),
        "gradient_norm": float(np.linalg.norm(gradient)),
    }


def evaluate_policy(
    policy: np.ndarray,
    bank: TaskBank,
    *,
    bank_side: str = "suffix",
    budget: int = contract.ROUTE_B_BUDGET,
    seed: int = 7,
    adaptation_steps: int = 0,
    adaptation_lr: float = 0.02,
    predictor: Optional[Any] = None,
    bonus_fn: Optional[Callable[[Sequence[Dict[str, Any]], np.ndarray], np.ndarray]] = None,
    group: str = "EVALUATION",
) -> RolloutResult:
    """Greedy evaluation rollout; optionally adapted on the prefix first.

    adaptation_steps = 0 is the B5 case: the meta policy is used as frozen, with no
    target adaptation. Any positive value adapts on the prefix bank only, which is
    the honest analogue of the K-shot support adaptation the experts receive.
    """
    params = np.asarray(policy, dtype=float).reshape(-1)
    if adaptation_steps:
        params, _ = adapt_policy(
            params,
            bank,
            steps=int(adaptation_steps),
            learning_rate=float(adaptation_lr),
            seed=int(seed),
        )
    side = bank.suffix if bank_side == "suffix" else bank.prefix
    result, _ = run_rollout(
        params,
        bank.task,
        side.serve,
        (bank.pool_suffix if bank_side == "suffix" else bank.pool_prefix),
        group=group,
        budget=int(budget),
        source_scale=bank.source_scale,
        warmup=bank.warmup,
        predictor=predictor,
        bonus_fn=bonus_fn,
        behaviour="GREEDY_EVALUATION",
        seed=int(seed),
    )
    result.metadata["adaptation_steps"] = int(adaptation_steps)
    result.metadata["bank_side"] = str(bank_side);
    result.metadata["adapted_policy_fingerprint"] = policy_fingerprint(params)
    return result


@dataclass
class MetaTrainingRecord:
    """One outer step of meta training, kept for the artefact trail."""

    step: int
    outer_return: float
    outer_best_cl: Optional[float]
    prefix_returns: List[float] = field(default_factory=list)
    suffix_returns: List[float] = field(default_factory=list)
    gradient_norm: float = 0.0
    task_ids: List[str] = field(default_factory=list)
    parameter_fingerprint: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step": int(self.step),
            "outer_return": float(self.outer_return),
            "outer_best_cl": self.outer_best_cl,
            "prefix_returns": [float(value) for value in self.prefix_returns],
            "suffix_returns": [float(value) for value in self.suffix_returns],
            "gradient_norm": float(self.gradient_norm),
            "task_ids": list(self.task_ids),
            "parameter_fingerprint": self.parameter_fingerprint,
        }


def meta_train_policy(
    banks: Sequence[TaskBank],
    *,
    outer_steps: int = 40,
    tasks_per_batch: int = 4,
    prefix_steps: int = contract.ROUTE_B_PREFIX_LENGTH,
    suffix_steps: int = contract.ROUTE_B_SUFFIX_LENGTH,
    inner_lr: float = 0.02,
    outer_lr: float = 0.01,
    seed: int = 7,
    initial: Optional[np.ndarray] = None,
    progress: Optional[Callable[[str], None]] = None,
) -> Tuple[np.ndarray, List[MetaTrainingRecord]]:
    """Meta-train the acquisition policy on post-adaptation suffix return.

    Per outer step and per sampled source task:

    1. start from the current meta parameters theta;
    2. run a prefix rollout on the prefix bank and ascend it by inner_lr, giving phi;
    3. run a suffix rollout from phi and take its return as the outer objective;
    4. accumulate the suffix-return policy gradient evaluated at phi (first-order:
       the derivative through the inner step is dropped), and step theta once per
       outer step with the batch mean.

    Step 1 is what guarantees the per-task reset: the policy never inherits phi from
    the previous task. The reset is asserted structurally by adapting from `theta`
    inside the loop instead of from a mutable running value.
    """
    if not banks:
        raise RouteBError("meta training needs at least one source task bank")
    theta = init_policy_parameters(seed) if initial is None else np.asarray(initial, dtype=float).reshape(-1).copy()
    rng = np.random.default_rng(int(seed) + 32452843)
    records: List[MetaTrainingRecord] = []
    for step in range(int(outer_steps)):
        picks = rng.integers(0, len(banks), size=int(tasks_per_batch))
        accum = np.zeros(theta.size, dtype=float)
        prefix_returns: List[float] = []
        suffix_returns: List[float] = []
        chosen_tasks: List[str] = []
        outer_best: Optional[float] = None
        for pick in picks:
            bank = banks[int(pick)]
            phi, prefix_info = adapt_policy(
                theta,
                bank,
                steps=int(prefix_steps),
                learning_rate=float(inner_lr),
                seed=int(seed) + int(step) * 977 + int(pick),
            )
            suffix, gradient = run_rollout(
                phi,
                bank.task,
                bank.suffix.serve,
                bank.pool_suffix,
                group="META_SUFFIX",
                budget=int(suffix_steps),
                source_scale=bank.source_scale,
                warmup=None,
                predictor=None,
                behaviour="ON_POLICY_SAMPLING",
                seed=int(seed) + int(step) * 977 + int(pick) + 13,
            )
            if gradient is None:
                raise RouteBError("suffix rollout produced no gradient")
            accum += -gradient
            prefix_returns.append(float(prefix_info["prefix_return"]))
            suffix_returns.append(float(suffix.total_return))
            chosen_tasks.append(str(bank.task.task_id))
            if suffix.best_cl is not None:
                outer_best = suffix.best_cl if outer_best is None else max(outer_best, suffix.best_cl)
        gradient = accum / max(1, int(tasks_per_batch))
        theta = theta + float(outer_lr) * gradient
        record = MetaTrainingRecord(
            step=int(step),
            outer_return=float(np.mean(suffix_returns)) if suffix_returns else 0.0,
            outer_best_cl=outer_best,
            prefix_returns=prefix_returns,
            suffix_returns=suffix_returns,
            gradient_norm=float(np.linalg.norm(gradient)),
            task_ids=chosen_tasks,
            parameter_fingerprint=policy_fingerprint(theta),
        )
        records.append(record)
        if progress is not None and (step == 0 or (step + 1) % 5 == 0 or step + 1 == int(outer_steps)):
            progress(
                "meta step %d/%d mean suffix return %.6f grad norm %.4f"
                % (step + 1, int(outer_steps), record.outer_return, record.gradient_norm)
            )
    return theta, records


def frozen_meta_policy(policy: np.ndarray) -> np.ndarray:
    """B5: the meta policy is used as trained, with no target adaptation."""
    return np.asarray(policy, dtype=float).reshape(-1).copy()


def supervised_policy(
    banks: Sequence[TaskBank],
    *,
    steps: int = 200,
    tasks_per_batch: int = 4,
    learning_rate: float = 0.02,
    seed: int = 7,
    initial: Optional[np.ndarray] = None,
    temperature: float = 0.05,
    progress: Optional[Callable[[str], None]] = None,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """B4: the same network trained by imitation instead of a meta objective.

    Here there is no inner adaptation and no post-adaptation return: the policy is
    fitted directly to the listwise-softmax of the suffix rewards. Making the
    contrast explicit is the whole point of B4 -- it isolates how much of any B3
    gain comes from the meta objective rather than from the policy class.
    """
    if not banks:
        raise RouteBError("supervised policy needs at least one source task bank")
    theta = init_policy_parameters(seed) if initial is None else np.asarray(initial, dtype=float).reshape(-1).copy()
    rng = np.random.default_rng(int(seed) + 49979687)
    losses: List[float] = []
    for step in range(int(steps)):
        picks = rng.integers(0, len(banks), size=int(tasks_per_batch))
        accum = np.zeros(theta.size, dtype=float)
        batch_loss = 0.0
        for pick in picks:
            bank = banks[int(pick)]
            index = draw_action_mask(
                bank.pool_suffix,
                used=[],
                rng=np.random.default_rng(int(seed) + int(step) * 31 + int(pick)),
            )
            candidates = bank.pool_suffix[index]
            # B4 has no inner adaptation, so its supervised fit reads the suffix
            # labels directly; that is what "no meta objective" means here.
            rewards: List[float] = []
            usable: List[int] = []
            for local, pool_index in enumerate(index):
                answer = dict(bank.suffix.serve(candidates[local]))
                if answer.get("valid"):
                    rewards.append(float(answer["cl"]))
                    usable.append(int(local))
            if len(usable) < 2:
                continue
            inputs = policy_inputs(
                candidates[np.asarray(usable, dtype=int)],
                bank.task,
                [],
                total_budget=contract.ROUTE_B_BUDGET,
                source_scale=bank.source_scale,
            )
            cache = forward(theta, inputs)
            targets = listwise_targets(rewards, temperature=temperature)
            probabilities = softmax(cache["logits"], temperature=contract.ROUTE_B_TEMPERATURE)
            losses.append(float(-np.sum(targets * np.log(np.maximum(probabilities, 1e-300)))))
            accum += listwise_cross_entropy_gradient(cache, targets)
        theta = theta - float(learning_rate) * accum / max(1, int(tasks_per_batch))
        if progress is not None and (step == 0 or (step + 1) % 50 == 0 or step + 1 == int(steps)):
            mean_loss = float(np.mean(losses[-int(tasks_per_batch) :])) if losses else 0.0
            progress("supervised step %d/%d listwise loss %.6f" % (step + 1, int(steps), mean_loss))
    return theta, {
        "steps": int(steps),
        "n_loss_points": len(losses),
        "first_loss": (float(losses[0]) if losses else None),
        "final_loss": (float(losses[-1]) if losses else None),
        "mean_loss_last_batch": (float(np.mean(losses[-int(tasks_per_batch) :])) if losses else None),
    }


# ---------------------------------------------------------------------------
# group assembly and summarising
# ---------------------------------------------------------------------------


GROUP_SCORE_SOURCE: Dict[str, str] = {
    "B0_GP_EI_REFERENCE": "NONE",
    "B1_JT_SCORE_META": "JT",
    "B2_MAML_SCORE_META": "MAML",
    "B3_CMTE_SCORE_META": "CMTE",
    "B4_CMTE_SCORE_SUPERVISED": "CMTE",
    "B5_CMTE_SCORE_FROZEN_META": "CMTE",
}

GROUP_TRAINING: Dict[str, str] = {
    "B0_GP_EI_REFERENCE": "NONE",
    "B1_JT_SCORE_META": "META_OBJECTIVE",
    "B2_MAML_SCORE_META": "META_OBJECTIVE",
    "B3_CMTE_SCORE_META": "META_OBJECTIVE",
    "B4_CMTE_SCORE_SUPERVISED": "SUPERVISED_IMITATION",
    "B5_CMTE_SCORE_FROZEN_META": "META_OBJECTIVE",
}

GROUP_TARGET_ADAPTATION: Dict[str, bool] = {
    "B0_GP_EI_REFERENCE": False,
    "B1_JT_SCORE_META": True,
    "B2_MAML_SCORE_META": True,
    "B3_CMTE_SCORE_META": True,
    "B4_CMTE_SCORE_SUPERVISED": True,
    "B5_CMTE_SCORE_FROZEN_META": False,
}


def validate_group(group: str) -> str:
    if group not in contract.ROUTE_B_GROUPS:
        raise RouteBError("unknown route-B group %r" % (group,))
    return str(group)


def train_group_policies(
    banks: Sequence[TaskBank],
    *,
    seed: int = 7,
    meta_steps: int = 40,
    supervised_steps: int = 200,
    tasks_per_batch: int = 4,
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Train the three policy variants once; the six groups then choose among them.

    B1/B2/B3/B5 share the meta-trained body: nothing in the acquire policy depends on
    which expert scores the candidates, so training one body and swapping the score
    source is the only way to keep the six cells comparable. B4 gets its own
    supervised body, which is the point of the contrast.
    """
    output: Dict[str, Dict[str, Any]] = {}
    meta_policy, meta_records = meta_train_policy(
        banks,
        outer_steps=int(meta_steps),
        tasks_per_batch=int(tasks_per_batch),
        seed=int(seed),
        progress=progress,
    )
    output["META_OBJECTIVE"] = {
        "policy": meta_policy,
        "policy_values": [float(value) for value in meta_policy],
        "fingerprint": policy_fingerprint(meta_policy),
        "training": "META_OBJECTIVE",
        "outer_steps": int(meta_steps),
        "outer_return_curve": [float(record.outer_return) for record in meta_records],
        "gradient_norm_curve": [float(record.gradient_norm) for record in meta_records],
        "records": [record.to_dict() for record in meta_records],
    }
    supervised, supervised_info = supervised_policy(
        banks,
        steps=int(supervised_steps),
        seed=int(seed),
        progress=progress,
    )
    output["SUPERVISED_IMITATION"] = {
        "policy_values": [float(value) for value in supervised],
        "fingerprint": policy_fingerprint(supervised),
        "training": "SUPERVISED_IMITATION",
        "info": supervised_info,
    }
    return output


def group_policy(trained: Mapping[str, Mapping[str, Any]], group: str) -> np.ndarray:
    group = validate_group(group)
    key = GROUP_TRAINING[group]
    if key == "NONE":
        raise RouteBError("group %s has no learned policy" % (group,))
    block = trained.get(key)
    if block is None:
        raise RouteBError("no trained policy for %r" % (key,))
    return np.asarray(block["policy_values"], dtype=float).reshape(-1)



def rollout_group(
    group: str,
    bank: TaskBank,
    *,
    trained: Mapping[str, Mapping[str, Any]],
    predictor: Optional[Any] = None,
    bonus_fn: Optional[Callable[[Sequence[Dict[str, Any]], np.ndarray], np.ndarray]] = None,
    seed: int = 7,
    budget: int = contract.ROUTE_B_BUDGET,
) -> RolloutResult:
    """Evaluate one route-B group greedily under the shared protocol.

    B0 is the GP-EI reference: the same warm start and budget, the same greedy
    "highest current model score" rule as BO, and no learned policy. The other five
    groups differ only in the score source and in whether the policy was
    meta-trained, supervised, or frozen.
    """
    group = validate_group(group)
    if group == "B0_GP_EI_REFERENCE":
        result, _ = run_rollout(
            init_policy_parameters(seed=seed) * 0.0,
            bank.task,
            bank.suffix.serve,
            bank.pool_suffix,
            group=group,
            budget=int(budget),
            source_scale=bank.source_scale,
            warmup=bank.warmup,
            predictor=predictor,
            bonus_fn=bonus_fn,
            behaviour="GREEDY_EVALUATION",
            seed=int(seed),
        );
        result.metadata["score_source"] = "NONE";
        result.metadata["training"] = "NONE";
        result.metadata["target_adaptation"] = False;
        return result
    policy = group_policy(trained, group)
    adapt_steps = contract.ROUTE_B_PREFIX_LENGTH if GROUP_TARGET_ADAPTATION[group] else 0
    result = evaluate_policy(
        policy,
        bank,
        bank_side="suffix",
        budget=int(budget),
        seed=int(seed),
        adaptation_steps=int(adapt_steps),
        predictor=predictor,
        bonus_fn=bonus_fn,
        group=group,
    );
    result.metadata["score_source"] = GROUP_SCORE_SOURCE[group];
    result.metadata["training"] = GROUP_TRAINING[group];
    result.metadata["target_adaptation"] = bool(GROUP_TARGET_ADAPTATION[group]);
    return result


def summarise_rollouts(results: Sequence[RolloutResult]) -> Dict[str, Any]:
    """Group-level means over tasks; the task is the statistical unit throughout."""
    if not results:
        raise RouteBError("no rollouts to summarise")
    by_group: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for result in results:
        by_group.setdefault(result.group, {}).setdefault(result.task_id, []).append(
            {
                "best_cl": result.best_cl,
                "total_return": result.total_return,
                "anytime": result.anytime(),
                "n_valid": result.n_valid,
                "n_invalid": result.n_invalid,
            }
        )
    groups: Dict[str, Any] = {}
    for group, per_task in by_group.items():
        task_best: List[float] = []
        task_area: List[float] = []
        task_return: List[float] = []
        checkpoints = [str(point) for point in contract.ROUTE_B_CHECKPOINTS]
        per_checkpoint: Dict[str, List[float]] = {key: [] for key in checkpoints}
        for task_id, rows in per_task.items():
            bests = [row["best_cl"] for row in rows if row["best_cl"] is not None]
            if bests:
                task_best.append(float(max(bests)))
            areas = []
            for row in rows:
                if row["best_cl"] is None:
                    continue
                series = row["anytime"]
                values = [series[key] for key in checkpoints if series.get(key) is not None]
                if values:
                    areas.append(float(np.mean(values)))
            if areas:
                task_area.append(float(np.mean(areas)))
            for key in checkpoints:
                values = [row["anytime"][key] for row in rows if row["anytime"].get(key) is not None]
                if values:
                    per_checkpoint[key].append(float(np.mean(values)))
            task_return.append(float(np.mean([row["total_return"] for row in rows])))
        groups[group] = {
            "n_tasks": len(per_task),
            "n_rollouts": sum(len(rows) for rows in per_task.values()),
            "mean_best_cl": float(np.mean(task_best)) if task_best else None,
            "mean_anytime_area": float(np.mean(task_area)) if task_area else None,
            "mean_total_return": float(np.mean(task_return)) if task_return else None,
            "mean_anytime_curve": {
                key: (float(np.mean(values)) if values else None)
                for key, values in per_checkpoint.items()
            },
            "mean_n_valid": float(np.mean([np.mean([row["n_valid"] for row in rows]) for rows in per_task.values()])),
            "score_source": GROUP_SCORE_SOURCE.get(group),
            "training": GROUP_TRAINING.get(group),
            "target_adaptation": GROUP_TARGET_ADAPTATION.get(group),
        }
    return {"schema": SCHEMA, "route_b_version": ROUTE_B_VERSION, "groups": groups}

B_CONTRASTS: Tuple[Tuple[str, str, str], ...] = (
    ("B_META_VS_REFERENCE", "B3_CMTE_SCORE_META", "B0_GP_EI_REFERENCE"),
    ("B_META_VS_SUPERVISED", "B3_CMTE_SCORE_META", "B4_CMTE_SCORE_SUPERVISED"),
    ("B_META_VS_FROZEN", "B3_CMTE_SCORE_META", "B5_CMTE_SCORE_FROZEN_META"),
    ("B_SCORE_JT_VS_CMTE", "B1_JT_SCORE_META", "B3_CMTE_SCORE_META"),
    ("B_SCORE_MAML_VS_CMTE", "B2_MAML_SCORE_META", "B3_CMTE_SCORE_META"),
)


def task_values(results: Sequence[RolloutResult], *, value_key: str = "best_cl") -> Dict[str, Dict[str, float]]:
    """Per-task values by group, repeats averaged inside the task first.

    The task is the statistical unit, so repeats never enter as independent
    observations. Whatever the stage layer does with these numbers (bootstrap
    interval, sign test, permutation) it does on one value per task.
    """
    if value_key not in ("best_cl", "anytime_area", "total_return"):
        raise RouteBError("unknown value key %r" % (value_key,))
    buckets: Dict[str, Dict[str, List[float]]] = {}
    for result in results:
        if value_key == "best_cl":
            value = result.best_cl
        elif value_key == "total_return":
            value = result.total_return
        else:
            series = result.anytime()
            numbers = [series[key] for key in series if series.get(key) is not None]
            value = float(np.mean(numbers)) if numbers else None
        if value is None:
            continue
        buckets.setdefault(result.task_id, {}).setdefault(result.group, []).append(float(value))
    return {
        task_id: {group: float(np.mean(values)) for group, values in per_group.items()}
        for task_id, per_group in buckets.items()
    }


def factor_contrasts(
    results: Sequence[RolloutResult],
    *,
    value_key: str = "best_cl",
    contrasts: Sequence[Tuple[str, str, str]] = B_CONTRASTS,
) -> Dict[str, Any]:
    """Paired task-level differences for the six route-B groups.

    Only paired means, signs and the per-task vectors are produced here; the
    bootstrap interval and the multiple-comparison correction belong to the
    stage layer so that every family of contrasts is corrected once, in one
    place, after all stages are in.
    """
    table = task_values(results, value_key=value_key)
    output: Dict[str, Any] = {}
    for label, left, right in contrasts:
        differences: List[float] = []
        tasks: List[str] = []
        for task_id in sorted(table):
            per_group = table[task_id]
            if left in per_group and right in per_group:
                differences.append(float(per_group[left]) - float(per_group[right]))
                tasks.append(task_id)
        if not differences:
            output[label] = {
                "left": left,
                "right": right,
                "n_tasks": 0,
                "mean_difference": None,
                "n_positive": 0,
                "n_negative": 0,
                "n_tied": 0,
                "differences": {},
            }
            continue
        array = np.asarray(differences, dtype=float)
        output[label] = {
            "left": left,
            "right": right,
            "n_tasks": int(array.size),
            "mean_difference": float(np.mean(array)),
            "n_positive": int(np.sum(array > 0.0)),
            "n_negative": int(np.sum(array < 0.0)),
            "n_tied": int(np.sum(array == 0.0)),
            "differences": {task_id: float(value) for task_id, value in zip(tasks, differences)},
        }
    return {"schema": SCHEMA, "route_b_version": ROUTE_B_VERSION, "value_key": value_key, "contrasts": output}


def ab_rows(results: Sequence[RolloutResult]) -> Dict[str, Any]:
    """A x B interaction from the four matching cells, when all four exist.

    interaction = (A1B1 - A1B0) - (A0B1 - A0B0): the part of the joint gain that a
    purely additive reading of the two factors would not predict.
    """
    table = task_values(results, value_key="best_cl")
    needed = ("A0_B0", "A1_B0", "A0_B1", "A1_B1")
    rows: Dict[str, Dict[str, float]] = {}
    for task_id in sorted(table):
        per_group = table[task_id]
        if not all(name in per_group for name in needed):
            continue
        a0b0 = float(per_group["A0_B0"]);
        a1b0 = float(per_group["A1_B0"]);
        a0b1 = float(per_group["A0_B1"]);
        a1b1 = float(per_group["A1_B1"]);
        rows[task_id] = {
            "A0_B0": a0b0,
            "A1_B0": a1b0,
            "A0_B1": a0b1,
            "A1_B1": a1b1,
            "A_effect_at_B0": a1b0 - a0b0,
            "A_effect_at_B1": a1b1 - a0b1,
            "B_effect_at_A0": a0b1 - a0b0,
            "B_effect_at_A1": a1b1 - a1b0,
            "interaction": (a1b1 - a1b0) - (a0b1 - a0b0),
        }
    summary: Dict[str, Any] = {"n_tasks": len(rows), "per_task": rows}
    for key in ("A_effect_at_B0", "A_effect_at_B1", "B_effect_at_A0", "B_effect_at_A1", "interaction"):
        values = [row[key] for row in rows.values()]
        summary[key] = float(np.mean(values)) if values else None
    return {"schema": SCHEMA, "route_b_version": ROUTE_B_VERSION, "ab": summary}

