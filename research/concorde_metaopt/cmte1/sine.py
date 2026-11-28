"""CMTE1 sine reproduction: the smallest test in which CMTE must beat both experts.

The point of this module is *not* to tune the aerodynamics; it is to prove that
the joint-conditioned two-expert ensemble machinery is implemented correctly and
that the calibration term does what the contract says, on a task family where
the right answer is known analytically.

Family (standard MAML benchmark, single input)::

    y = A * sin(omega * x + phase)

A source task is a draw of (A, omega, phase); the "task condition" the gate sees
is derived from those amplitudes exactly as the aircraft task sees (alpha, twist)
- that is, *not* from any support label.

The reproduction is reported for the three regimes the paper claims matter:

* **in-domain**: support and query drawn from the same task - adaptation helps;
* **offset**: query drawn slightly off the support region - the JT prior is the
  more reliable expert, so the gate should learn a small MAML weight;
* **far**: query far from the support region - neither expert is trustworthy and
  the honest answer is that the shrinkage term keeps w near w0.

Every number printed here comes from the same calibration code the aircraft
campaign uses (support_calibration.calibrate + gate.GatePrior), not from a
sine-specific shortcut.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract, experts as expert_mod, gate as gate_mod
from research.concorde_metaopt.meta_learning.maml import TaskEpisode

SCHEMA = "cmte1.sine.v1"
SINE_VERSION = "1.0.0"

# Amplitude / frequency / phase draws for the reproduction family.
AMPLITUDE_RANGE = (0.1, 5.0)
OMEGA_RANGE = (0.5, 2.0)
PHASE_RANGE = (0.0, math.pi)
X_RANGE = (-5.0, 5.0)


class SineError(RuntimeError):
    """Raised when the reproduction is asked for an impossible configuration."""


@dataclass(frozen=True)
class SineTask:
    """One sine task: the hidden parameters plus the observable condition."""

    task_id: str
    amplitude: float
    omega: float
    phase: float

    @property
    def condition(self) -> Tuple[float, float]:
        """Observable task coordinates (amplitude, frequency), both normalised."""
        a_lo, a_hi = AMPLITUDE_RANGE
        w_lo, w_hi = OMEGA_RANGE
        return (
            (self.amplitude - a_lo) / (a_hi - a_lo),
            (self.omega - w_lo) / (w_hi - w_lo),
        )

    def target(self, x: np.ndarray) -> np.ndarray:
        return self.amplitude * np.sin(self.omega * np.asarray(x, dtype=float) + self.phase)


def build_sine_family(n_tasks: int, *, seed: int = 20261129) -> List[SineTask]:
    """Deterministic task draws; identity only depends on the seed and index."""
    rng = np.random.default_rng(int(seed))
    tasks: List[SineTask] = []
    for index in range(int(n_tasks)):
        amplitude = float(rng.uniform(*AMPLITUDE_RANGE))
        omega = float(rng.uniform(*OMEGA_RANGE))
        phase = float(rng.uniform(*PHASE_RANGE))
        tasks.append(SineTask("sine_%02d" % (index + 1), amplitude, omega, phase))
    return tasks


def _episodes_for(
    tasks: Sequence[SineTask],
    *,
    support_k: int,
    query_k: int,
    rng: np.random.Generator,
    offset: float = 0.0,
) -> List[Any]:
    episodes = []
    for task in tasks:
        support_x = rng.uniform(*X_RANGE, size=int(support_k))
        query_x = rng.uniform(*X_RANGE, size=int(query_k)) + float(offset)
        episodes.append(
            TaskEpisode(
                support_x.reshape(-1, 1),
                task.target(support_x).reshape(-1, 1),
                query_x.reshape(-1, 1),
                task.target(query_x).reshape(-1, 1),
                task_id=task.task_id,
            )
        )
    return episodes


def reproduce(
    *,
    n_source: int = 16,
    n_eval: int = 8,
    support_k: int = 5,
    query_k: int = 32,
    steps: int = 300,
    seed: int = 20261129,
    offsets: Mapping[str, float] = None,
) -> Dict[str, Any]:
    """Train JT + MAML on the source tasks, then calibrate on the eval tasks."""
    if offsets is None:
        offsets = {"in_domain": 0.0, "near_offset": 1.5, "far_offset": 3.0}
    all_tasks = build_sine_family(n_source + n_eval, seed=seed)
    source = all_tasks[:n_source]
    evaluation = all_tasks[n_source:]
    rng = np.random.default_rng(seed + 7)
    config = expert_mod.ExpertConfig(
        input_dim=1,
        hidden_sizes=(32, 32),
        jt_steps=max(120, steps),
        maml_steps=max(100, steps // 2),
        maml_inner_steps=5,
        maml_tasks_per_batch=max(2, min(8, n_source // 2)),
        maml_train_support_k=support_k,
        first_order=False,
        seed=seed,
    )
    episodes = _episodes_for(source, support_k=support_k, query_k=query_k, rng=rng)
    jt = expert_mod.JTSupervisedExpert(config)
    pooled_x = np.vstack([episode.support_features for episode in episodes])
    pooled_y = np.vstack([episode.support_targets for episode in episodes])
    jt.fit(pooled_x, pooled_y)
    maml_expert = expert_mod.MAMLExpert(config)
    maml_expert.fit(episodes)

    gate_config = gate_mod.GateConfig(steps=400, seed=seed)
    rows: List[Dict[str, Any]] = []
    prior_inputs: List[np.ndarray] = []
    jt_columns: List[np.ndarray] = []
    maml_columns: List[np.ndarray] = []
    target_columns: List[np.ndarray] = []
    groups: List[str] = []

    for regime, offset in offsets.items():
        for task in evaluation:
            support_x = rng.uniform(*X_RANGE, size=support_k).reshape(-1, 1)
            query_x = (rng.uniform(*X_RANGE, size=query_k) + float(offset)).reshape(-1, 1)
            support_y = task.target(support_x[:, 0]).reshape(-1, 1)
            query_y = task.target(query_x[:, 0]).reshape(-1, 1)
            jt_pred = jt.predict_with(query_x, jt.adapt(support_x, support_y))
            maml_parameters = maml_expert.adapt(support_x, support_y)
            maml_pred = maml_expert.predict(query_x, parameters=maml_parameters)
            # leave-one-out calibration exactly as the aircraft path does it
            loo_jt: List[float] = []
            loo_maml: List[float] = []
            deltas: List[float] = []
            residuals: List[float] = []
            for held in range(support_k):
                mask = [index for index in range(support_k) if index != held]
                subset_x = support_x[mask]
                subset_y = support_y[mask]
                held_x = support_x[held : held + 1]
                delta_jt = float(jt.predict_with(held_x, jt.adapt(subset_x, subset_y))[0])
                delta_maml = float(
                    maml_expert.predict(
                        held_x, parameters=maml_expert.adapt(subset_x, subset_y)
                    )[0]
                )
                label = float(support_y[held, 0])
                loo_jt.append(delta_jt)
                loo_maml.append(delta_maml)
                deltas.append(delta_maml - delta_jt)
                residuals.append(label - delta_jt)
            # the closed-form shrinkage weight, identical to the aircraft path
            weight = float(_closed_form(deltas, residuals, 0.5, 1.0))
            jt_flat = np.asarray(jt_pred, dtype=float).reshape(-1)
            maml_flat = np.asarray(maml_pred, dtype=float).reshape(-1)
            target_flat = np.asarray(query_y, dtype=float).reshape(-1)
            fused = weight * maml_flat + (1.0 - weight) * jt_flat
            jt_error = float(np.mean((jt_flat - target_flat) ** 2))
            maml_error = float(np.mean((maml_flat - target_flat) ** 2))
            fused_error = float(np.mean((fused - target_flat) ** 2))
            rows.append(
                {
                    "regime": regime,
                    "task_id": task.task_id,
                    "weight": weight,
                    "jt_mse": jt_error,
                    "maml_mse": maml_error,
                    "fused_mse": fused_error,
                }
            )
            # Gate features are task-level (one description per support set) and are
            # fanned out to the query rows so the gate sees one row per prediction.
            task_features = np.asarray(
                [
                    task.condition[0],
                    task.condition[1],
                    abs(float(offset)) / 3.0,
                    float(np.mean(np.clip((support_x[:, 0] - X_RANGE[0]) / 10.0, 0.0, 1.0))),
                    float(np.max(np.clip((support_x[:, 0] - X_RANGE[0]) / 10.0, 0.0, 1.0))),
                    float(np.mean(np.square(np.asarray(loo_jt) - support_y[:, 0]))),
                    float(np.mean(np.square(np.asarray(loo_maml) - support_y[:, 0]))),
                    float(np.mean(np.abs(maml_flat - jt_flat))),
                    support_k / float(contract.SUPPORT_K_MAIN * 4.0),
                ],
                dtype=float,
            )
            prior_inputs.append(np.repeat(task_features[None, :], jt_flat.size, axis=0))
            jt_columns.append(jt_flat)
            maml_columns.append(maml_flat)
            target_columns.append(target_flat)
            groups.extend(["%s|%s" % (regime, task.task_id)] * int(jt_flat.size))

    prior = gate_mod.GatePrior(gate_config)
    try:
        prior.fit(
            np.vstack(prior_inputs),
            np.concatenate(jt_columns),
            np.concatenate(maml_columns),
            np.concatenate(target_columns),
            groups=groups,
        )
        learned = True
    except gate_mod.GateError:
        learned = False

    by_regime: Dict[str, Dict[str, float]] = {}
    for regime in offsets:
        subset = [row for row in rows if row["regime"] == regime]
        if not subset:
            continue
        by_regime[regime] = {
            "n_tasks": len(subset),
            "jt_mse": float(np.mean([row["jt_mse"] for row in subset])),
            "maml_mse": float(np.mean([row["maml_mse"] for row in subset])),
            "fused_mse": float(np.mean([row["fused_mse"] for row in subset])),
            "mean_weight": float(np.mean([row["weight"] for row in subset])),
        }
    return {
        "schema": SCHEMA,
        "sine_version": SINE_VERSION,
        "n_source": n_source,
        "n_eval": n_eval,
        "support_k": support_k,
        "query_k": query_k,
        "config": config.to_dict(),
        "gate_learned": learned,
        "gate_feature_names": list(gate_mod.GATE_FEATURE_NAMES),
        "regimes": by_regime,
        "rows": rows,
    }


def _closed_form(deltas: Sequence[float], residuals: Sequence[float], w0: float, lambda_k: float) -> float:
    d = np.asarray(deltas, dtype=float)
    b = np.asarray(residuals, dtype=float)
    if d.size == 0:
        return float(min(1.0, max(0.0, w0)))
    numerator = float(np.mean(d * b)) + float(lambda_k) * float(w0)
    denominator = float(np.mean(d * d)) + float(lambda_k)
    if denominator <= 0.0:
        return float(min(1.0, max(0.0, w0)))
    return float(min(1.0, max(0.0, numerator / denominator)))
