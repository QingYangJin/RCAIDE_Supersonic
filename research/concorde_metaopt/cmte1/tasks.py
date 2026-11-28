"""CMTE1 task definitions and the shared feature encoding.

A CMTE task is a pair of *task conditions*:

    z_task = (alpha_deg, fixed_spanwise_twist_deg)

and a design is the 4D active subspace of the frozen 12D schema.  Everything
the experts see is built here, once, so the JT expert, the MAML expert and the
gate prior cannot disagree about what a feature means (the classic silent bug
where one arm gets a normalised alpha and another gets degrees).

Encoding (deliberately affine and label-free)
---------------------------------------------
design  : (x - lower) / (upper - lower)                    -> 4 values in [0, 1]
task    : alpha inside FULL_ALPHA_RANGE, twist inside
          FULL_TWIST_RANGE, both mapped to [0, 1]          -> 2 values in [0, 1]

The clamp is recorded, not silent: a task outside the declared condition box is
reported with \`\`in_domain=False\`\` and the caller decides whether that is a
near-offset test task (allowed) or a data error (rejected).
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract

SCHEMA = "cmte1.tasks.v1"
DESIGN_DIM = len(contract.ACTIVE_DESIGN_VARIABLES)
TASK_DIM = 2
FEATURE_DIM = DESIGN_DIM + TASK_DIM


class TaskError(ValueError):
    """Raised when a task condition or design cannot be encoded."""


def design_vector(design: Mapping[str, float]) -> np.ndarray:
    """The 4D active design in physical units, in contract order."""
    values = []
    for name in contract.ACTIVE_DESIGN_VARIABLES:
        if name not in design:
            raise TaskError("design is missing active variable %r" % (name,))
        value = float(design[name])
        if not math.isfinite(value):
            raise TaskError("design variable %r is not finite: %r" % (name, design[name]))
        values.append(value)
    return np.asarray(values, dtype=float)


def design_feature(design: Mapping[str, float]) -> np.ndarray:
    """The 4D active design normalised to the unit box."""
    physical = design_vector(design)
    lower = np.array([contract.DESIGN_BOUNDS[name][0] for name in contract.ACTIVE_DESIGN_VARIABLES])
    upper = np.array([contract.DESIGN_BOUNDS[name][1] for name in contract.ACTIVE_DESIGN_VARIABLES])
    return (physical - lower) / (upper - lower)


def design_from_feature(feature: Sequence[float]) -> Dict[str, float]:
    """Inverse of design_feature; used by the arms to hand designs to the solver."""
    values = np.asarray(feature, dtype=float).reshape(-1)
    if values.size != DESIGN_DIM:
        raise TaskError("expected %d design features, got %d" % (DESIGN_DIM, values.size))
    out: Dict[str, float] = {}
    for name, value in zip(contract.ACTIVE_DESIGN_VARIABLES, values):
        lower, upper, _baseline = contract.DESIGN_BOUNDS[name]
        out[name] = float(min(upper, max(lower, lower + float(value) * (upper - lower))))
    return out


def task_feature(alpha_deg: float, fixed_spanwise_twist_deg: float) -> np.ndarray:
    """The 2D task condition normalised to the declared condition box."""
    alpha_lo, alpha_hi = contract.FULL_ALPHA_RANGE
    twist_lo, twist_hi = contract.FULL_TWIST_RANGE
    alpha = float(alpha_deg)
    twist = float(fixed_spanwise_twist_deg)
    if not (math.isfinite(alpha) and math.isfinite(twist)):
        raise TaskError("task conditions must be finite, got %r/%r" % (alpha_deg, fixed_spanwise_twist_deg))
    return np.asarray(
        [
            (alpha - alpha_lo) / (alpha_hi - alpha_lo),
            (twist - twist_lo) / (twist_hi - twist_lo),
        ],
        dtype=float,
    )


def task_in_domain(alpha_deg: float, fixed_spanwise_twist_deg: float) -> bool:
    alpha_lo, alpha_hi = contract.FULL_ALPHA_RANGE
    twist_lo, twist_hi = contract.FULL_TWIST_RANGE
    return (
        alpha_lo <= float(alpha_deg) <= alpha_hi
        and twist_lo <= float(fixed_spanwise_twist_deg) <= twist_hi
    )


def task_in_source_domain(alpha_deg: float, fixed_spanwise_twist_deg: float) -> bool:
    alpha_lo, alpha_hi = contract.SOURCE_ALPHA_RANGE
    twist_lo, twist_hi = contract.SOURCE_TWIST_RANGE
    return (
        alpha_lo <= float(alpha_deg) <= alpha_hi
        and twist_lo <= float(fixed_spanwise_twist_deg) <= twist_hi
    )


@dataclass(frozen=True)
class CMTETask:
    """One task: a condition pair plus its split role."""

    task_id: str
    alpha_deg: float
    fixed_spanwise_twist_deg: float
    split: str = "source"           # source / val / test
    stratum: str = "in_domain"      # in_domain / near_offset / far_offset

    @property
    def condition(self) -> Tuple[float, float]:
        return (float(self.alpha_deg), float(self.fixed_spanwise_twist_deg))

    @property
    def feature(self) -> np.ndarray:
        return task_feature(self.alpha_deg, self.fixed_spanwise_twist_deg)

    @property
    def in_domain(self) -> bool:
        return task_in_domain(self.alpha_deg, self.fixed_spanwise_twist_deg)

    def to_dict(self) -> Dict[str, object]:
        return {
            "task_id": self.task_id,
            "alpha_deg": float(self.alpha_deg),
            "fixed_spanwise_twist_deg": float(self.fixed_spanwise_twist_deg),
            "split": self.split,
            "stratum": self.stratum,
            "in_domain": self.in_domain,
            "feature": [float(v) for v in self.feature],
        }


def task_fingerprint(task: CMTETask) -> str:
    """Stable identity for cache keys and manifests."""
    payload = "|".join(
        [
            task.task_id,
            "%.9f" % task.alpha_deg,
            "%.9f" % task.fixed_spanwise_twist_deg,
            task.split,
            task.stratum,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def sample_designs(n: int, seed: int, *, method: str = "lhs") -> List[Dict[str, float]]:
    """Pre-registered designs over the 4D active box (Latin hypercube or Sobol-like)."""
    n = int(n)
    if n <= 0:
        raise TaskError("n must be positive")
    rng = np.random.default_rng(int(seed))
    if method == "lhs":
        unit = np.empty((n, DESIGN_DIM), dtype=float)
        for column in range(DESIGN_DIM):
            strata = (np.arange(n) + rng.random(n)) / n
            rng.shuffle(strata)
            unit[:, column] = strata
    elif method == "uniform":
        unit = rng.random((n, DESIGN_DIM))
    elif method == "sobol":
        unit = _sobol(n, DESIGN_DIM, rng)
    else:
        raise TaskError("unknown design sampler %r" % (method,))
    return [design_from_feature(row) for row in unit]


def _sobol(n: int, dim: int, rng: np.random.Generator) -> np.ndarray:
    """A scrambled Sobol sequence over the unit cube.

    scipy ships a correct Joe-Kuo implementation; the hand-rolled table that used
    to live here collapsed (first 2,048 points sat inside a 1e-4 ball), which
    would have made every route-A arm buy its shared pool from one corner.  The
    dependency-free Halton fallback keeps the pool space-filling on hosts without
    scipy; the caller records which generator actually ran.
    """
    try:
        from scipy.stats import qmc

        sampler = qmc.Sobol(d=int(dim), scramble=True, seed=int(rng.integers(0, 2**31 - 1)))
        return np.asarray(sampler.random(int(n)), dtype=float)
    except Exception:
        return _halton(int(n), int(dim), rng)


def _halton(n: int, dim: int, rng: np.random.Generator) -> np.ndarray:
    """Van der Corput sequence per prime axis plus a random digital shift."""
    primes = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37]
    if dim > len(primes):
        raise TaskError("Halton fallback supports at most %d dimensions" % (len(primes),))
    out = np.empty((int(n), int(dim)), dtype=float)
    for axis in range(dim):
        base = primes[axis]
        values = np.zeros(int(n), dtype=float)
        for index in range(int(n)):
            k = index + 1
            factor = 1.0 / base
            value = 0.0
            while k > 0:
                value += factor * (k % base)
                k //= base
                factor /= base
            values[index] = value
        out[:, axis] = values
    return (out + rng.random(int(dim))) % 1.0


def _legacy_sobol(n: int, dim: int, rng: np.random.Generator) -> np.ndarray:
    """Deprecated hand-rolled sequence kept only for provenance of old runs."""
    # Direction numbers are the standard Bratley-Fox table for dimensions 1..8.
    directions = {
        1: [1],
        2: [1, 3],
        3: [1, 3, 5],
        4: [1, 1, 7],
        5: [1, 3, 1],
        6: [1, 1, 5],
        7: [1, 3, 3],
        8: [1, 1, 1],
    }
    bits = max(1, int(math.ceil(math.log2(max(2, n + 1)))))
    out = np.zeros((n, dim), dtype=float)
    for axis in range(dim):
        v = np.array(directions[(axis % 8) + 1], dtype=np.uint64)
        # Pad the direction vector to \`bits\` entries by recurrence v[k] = v[k-s] ^ (v[k-s] >> s)
        s = len(v)
        table = np.zeros(bits, dtype=np.uint64)
        table[: min(bits, s)] = v[: min(bits, s)]
        for k in range(s, bits):
            table[k] = table[k - s] ^ (table[k - s] >> np.uint64(s))
        scale = float(1 << bits)
        for index in range(n):
            value = 0
            for bit in range(bits):
                if (index + 1) >> bit & 1:
                    value ^= int(table[bit])
            out[index, axis] = float(value) / scale
    # Random shift (Cranley-Patterson) keeps the design reproducible per seed but
    # not aligned across arms.
    out = (out + rng.random(dim)) % 1.0
    return out


def sample_task_conditions(n: int, seed: int, *, domain: str = "source") -> List[Tuple[float, float]]:
    """Latin hypercube over the declared condition box (a proposal, not an envelope)."""
    if domain == "source":
        alpha_lo, alpha_hi = contract.SOURCE_ALPHA_RANGE
        twist_lo, twist_hi = contract.SOURCE_TWIST_RANGE
    elif domain == "full":
        alpha_lo, alpha_hi = contract.FULL_ALPHA_RANGE
        twist_lo, twist_hi = contract.FULL_TWIST_RANGE
    else:
        raise TaskError("unknown condition domain %r" % (domain,))
    rng = np.random.default_rng(int(seed))
    u = (np.arange(n) + rng.random(n)) / n
    v = (np.arange(n) + rng.random(n)) / n
    rng.shuffle(u)
    rng.shuffle(v)
    return [
        (
            float(alpha_lo + u[i] * (alpha_hi - alpha_lo)),
            float(twist_lo + v[i] * (twist_hi - twist_lo)),
        )
        for i in range(n)
    ]


def build_split(
    *,
    seed: int = 20261129,
) -> Dict[str, List[CMTETask]]:
    """The 32 / 8 / 24 split from the contract.

    test tasks are stratified 8 in-domain / 8 near-offset / 8 far-offset, where
    offset means distance outside the source condition box in normalised
    condition space.
    """
    source_conditions = sample_task_conditions(contract.N_SOURCE_TASKS, seed + 1, domain="source")
    valley_conditions = sample_task_conditions(contract.N_VAL_TASKS, seed + 2, domain="source")

    source = [
        CMTETask("src_%02d" % (i + 1), a, t, split="source", stratum="in_domain")
        for i, (a, t) in enumerate(source_conditions)
    ]
    val = [
        CMTETask("val_%02d" % (i + 1), a, t, split="val", stratum="in_domain")
        for i, (a, t) in enumerate(valley_conditions)
    ]

    full_conditions = sample_task_conditions(contract.N_TEST_TASKS, seed + 3, domain="full")
    ordered = sorted(
        full_conditions,
        key=lambda pair: _offset_score(pair[0], pair[1]),
    )
    test: List[CMTETask] = []
    per_stratum = contract.N_TEST_STRATA
    for index, (a, t) in enumerate(ordered):
        if index < per_stratum:
            stratum = "in_domain"
        elif index < 2 * per_stratum:
            stratum = "near_offset"
        else:
            stratum = "far_offset"
        test.append(
            CMTETask("tst_%02d" % (index + 1), a, t, split="test", stratum=stratum)
        )
    return {"source": source, "val": val, "test": test}


def _offset_score(alpha_deg: float, twist_deg: float) -> float:
    """How far a condition sits outside the source box, in normalised units."""
    sa_lo, sa_hi = contract.SOURCE_ALPHA_RANGE
    st_lo, st_hi = contract.SOURCE_TWIST_RANGE
    fa_lo, fa_hi = contract.FULL_ALPHA_RANGE
    ft_lo, ft_hi = contract.FULL_TWIST_RANGE
    a_scale = max(1e-9, (fa_hi - fa_lo))
    t_scale = max(1e-9, (ft_hi - ft_lo))
    a = float(alpha_deg)
    t = float(twist_deg)
    outside_alpha = max(0.0, sa_lo - a, a - sa_hi) / a_scale
    outside_twist = max(0.0, st_lo - t, t - st_hi) / t_scale
    return outside_alpha + outside_twist


def fold_assignment(n_tasks: int, n_folds: int = contract.N_FOLDS, seed: int = 20261129) -> List[int]:
    """Balanced 4-fold assignment over the source tasks (24 train / 8 evaluate)."""
    if n_tasks % n_folds != 0:
        raise TaskError("%d source tasks do not divide into %d folds" % (n_tasks, n_folds))
    rng = np.random.default_rng(seed + 11)
    order = rng.permutation(n_tasks)
    assignment = [0] * n_tasks
    for rank, index in enumerate(order):
        assignment[int(index)] = rank % n_folds
    return assignment


def stack_features(designs: Sequence[Mapping[str, float]], task: CMTETask) -> np.ndarray:
    """(n, FEATURE_DIM) design+condition matrix for one task."""
    if not designs:
        return np.zeros((0, FEATURE_DIM), dtype=float)
    design_block = np.vstack([design_feature(design) for design in designs])
    task_block = np.tile(task.feature, (len(designs), 1))
    return np.hstack([design_block, task_block])
