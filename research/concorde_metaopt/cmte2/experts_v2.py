"""CMTE#2 experts: the K-aligned, val-selected versions of the two base experts.

Issue #18 section 2.1 names the defect this module fixes.  CMTE#1 meta-trained
its MAML expert with ``maml_train_support_k = 16`` while every deployment, every
leave-one-out restart and every route-A support set used ``K = 5``.  The
meta-learner therefore optimised an initialisation for a task distribution it
never met at inference time.  Two changes follow from that:

* the meta-training support size defaults to the deployment K (5), and the
  episode layout is *re-drawn independently at every meta step* instead of
  being frozen once per task, so the learner sees many support/query splits of
  the same task family rather than one fixed split;
* both experts are selected on the frozen validation tasks with an explicit
  early-stopping rule, and the chosen step count is recorded, so a longer run
  is a recorded decision and not a quiet retune.

Nothing here is allowed to look at a test task, a sealed query or a held-out
fold.  The only labels that arrive are the source-task labels of the fold being
trained, plus validation-task labels for early stopping (which Issue #18
explicitly permits: model selection uses source/val only).
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte1 import experts as expert_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod
from research.concorde_metaopt.cmte2 import contract
from research.concorde_metaopt.meta_learning import maml as maml_mod

SCHEMA = "cmte2.experts_v2.v1"
EXPERTS_V2_VERSION = "1.0.0"


class ExpertsV2Error(RuntimeError):
    """Raised when a v2 expert cannot be configured, trained or queried."""


def _require_torch():
    return expert_mod._require_torch()


@dataclass(frozen=True)
class ExpertConfigV2:
    """Frozen hyper-parameters for the CMTE#2 base experts.

    The defaults are the *CMTE#1 configuration with the K mismatch repaired*:
    same widths, same learning rates, same number of steps, but the meta
    support size is 5 instead of 16 and episodes are re-drawn every step.
    Everything else is a development knob the S1 grid is allowed to move, and
    the chosen value must be recorded in the S1 selection report.
    """

    input_dim: int = task_mod.FEATURE_DIM
    hidden_sizes: Tuple[int, ...] = (64, 64)
    # JT supervised expert
    jt_steps: int = 600
    jt_lr: float = 5e-3
    jt_batch: int = 256
    # MAML expert
    maml_steps: int = 400
    maml_inner_lr: float = 0.01
    maml_inner_steps: int = 5
    maml_outer_lr: float = 1e-3
    maml_tasks_per_batch: int = 8
    # The repair: deployment K, not 16.
    maml_train_support_k: int = 5
    maml_train_query_k: int = 32
    first_order: bool = False
    seed: int = 7
    # "dynamic" re-draws every meta step; "fixed" reproduces the CMTE#1 layout.
    episode_mode: str = "dynamic"
    # Validation early stopping; None disables it (fixed step count).
    eval_every: int = 50
    validate_on_val: bool = True

    def __post_init__(self) -> None:
        hidden = tuple(int(size) for size in self.hidden_sizes)
        if not hidden or any(size <= 0 for size in hidden):
            raise ExpertsV2Error("hidden_sizes must be positive")
        object.__setattr__(self, "hidden_sizes", hidden)
        if type(self.input_dim) is not int or self.input_dim < 1:
            raise ExpertsV2Error("input_dim must be a positive integer")
        if self.jt_steps < 0 or self.maml_steps < 0:
            raise ExpertsV2Error("training steps must be non-negative")
        if self.maml_steps > contract.MAML_STEP_HARD_CAP:
            raise ExpertsV2Error(
                "maml_steps %d exceeds the pre-registered hard cap %d"
                % (self.maml_steps, contract.MAML_STEP_HARD_CAP)
            )
        if self.jt_steps > contract.JT_STEP_HARD_CAP:
            raise ExpertsV2Error(
                "jt_steps %d exceeds the pre-registered hard cap %d"
                % (self.jt_steps, contract.JT_STEP_HARD_CAP)
            )
        if self.jt_lr <= 0.0 or self.maml_inner_lr <= 0.0 or self.maml_outer_lr <= 0.0:
            raise ExpertsV2Error("learning rates must be positive")
        if self.maml_inner_steps < 0:
            raise ExpertsV2Error("maml_inner_steps must be non-negative")
        if self.maml_tasks_per_batch <= 0:
            raise ExpertsV2Error("maml_tasks_per_batch must be positive")
        if self.maml_train_support_k < 1:
            raise ExpertsV2Error("maml_train_support_k must be at least 1")
        if self.maml_train_query_k < 1:
            raise ExpertsV2Error("maml_train_query_k must be at least 1")
        if self.episode_mode not in ("dynamic", "fixed"):
            raise ExpertsV2Error("episode_mode must be dynamic or fixed")
        if type(self.first_order) is not bool:
            raise ExpertsV2Error("first_order must be a bool")
        if self.eval_every < 1:
            raise ExpertsV2Error("eval_every must be at least 1")

    @property
    def output_dim(self) -> int:
        return 1

    def base_config(self) -> "expert_mod.ExpertConfig":
        """The CMTE#1 expert config with the same numbers (used for the base experts)."""
        return expert_mod.ExpertConfig(
            input_dim=self.input_dim,
            hidden_sizes=self.hidden_sizes,
            jt_steps=self.jt_steps,
            jt_lr=self.jt_lr,
            jt_batch=self.jt_batch,
            maml_steps=self.maml_steps,
            maml_inner_lr=self.maml_inner_lr,
            maml_inner_steps=self.maml_inner_steps,
            maml_outer_lr=self.maml_outer_lr,
            maml_tasks_per_batch=self.maml_tasks_per_batch,
            maml_train_support_k=self.maml_train_support_k,
            first_order=self.first_order,
            seed=self.seed,
        )

    def maml_config(self) -> "maml_mod.MAMLConfig":
        return self.base_config().maml_config()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": SCHEMA,
            "experts_v2_version": EXPERTS_V2_VERSION,
            "input_dim": self.input_dim,
            "hidden_sizes": list(self.hidden_sizes),
            "jt_steps": self.jt_steps,
            "jt_lr": self.jt_lr,
            "jt_batch": self.jt_batch,
            "maml_steps": self.maml_steps,
            "maml_inner_lr": self.maml_inner_lr,
            "maml_inner_steps": self.maml_inner_steps,
            "maml_outer_lr": self.maml_outer_lr,
            "maml_tasks_per_batch": self.maml_tasks_per_batch,
            "maml_train_support_k": self.maml_train_support_k,
            "maml_train_query_k": self.maml_train_query_k,
            "first_order": self.first_order,
            "seed": self.seed,
            "episode_mode": self.episode_mode,
            "eval_every": self.eval_every,
            "validate_on_val": self.validate_on_val,
        }

    def fingerprint(self) -> str:
        payload = "|".join(
            "%s=%s" % (key, value)
            for key, value in sorted(self.to_dict().items())
            if key not in ("schema", "experts_v2_version")
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def default_config(seed: int = 7) -> ExpertConfigV2:
    """The pre-registered CMTE#2 base configuration (K=5, FULL MAML)."""
    return ExpertConfigV2(seed=int(seed))


def k_aligned_config(*, seed: int = 7, support_k: int = contract.SUPPORT_K_MAIN) -> ExpertConfigV2:
    """Explicit spelling: meta-training support size equals the deployment K."""
    return ExpertConfigV2(
        seed=int(seed),
        maml_train_support_k=int(support_k),
    )


def legacy_mismatch_config(*, seed: int = 7) -> ExpertConfigV2:
    """CMTE#1's K=16 meta-training layout, kept only as a development contrast."""
    return ExpertConfigV2(seed=int(seed), maml_train_support_k=16, episode_mode="fixed")


# --------------------------------------------------------------------------
# Dynamic episode sampling (the "independent support/query per step" repair)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class EpisodeSource:
    """Draws a fresh support/query split for every meta step.

    ``task_features`` and ``task_labels`` are the *fold-normalised* feature and
    target tables of the fold's training tasks.  A draw picks ``n`` tasks with
    replacement, then for each of them samples ``support_k`` and ``query_k``
    distinct design indices without replacement.  Because the split is redrawn
    every step, the same task reappears with different support points: that is
    exactly the distribution shift CMTE#1 did not have.
    """

    task_ids: Tuple[str, ...]
    task_features: Mapping[str, np.ndarray]
    task_labels: Mapping[str, np.ndarray]
    support_k: int
    query_k: int
    seed: int

    def __post_init__(self) -> None:
        if not self.task_ids:
            raise ExpertsV2Error("EpisodeSource needs at least one task")
        for task_id in self.task_ids:
            features = self.task_features[task_id]
            labels = self.task_labels[task_id]
            if features.shape[0] != labels.shape[0]:
                raise ExpertsV2Error("task %s features/labels row mismatch" % (task_id,))
            if features.shape[0] < self.support_k + self.query_k:
                raise ExpertsV2Error(
                    "task %s has %d rows, needs support %d + query %d"
                    % (task_id, features.shape[0], self.support_k, self.query_k),
                )

    def draw(self, rng: np.random.Generator, n: int) -> List["maml_mod.TaskEpisode"]:
        """One batch of ``n`` freshly-split episodes."""
        if n <= 0:
            raise ExpertsV2Error("batch size must be positive")
        picks = rng.integers(0, len(self.task_ids), size=int(n))
        episodes: List["maml_mod.TaskEpisode"] = []
        for pick in picks:
            task_id = self.task_ids[int(pick)]
            features = self.task_features[task_id]
            labels = self.task_labels[task_id]
            order = rng.permutation(features.shape[0])
            support_index = np.sort(order[: self.support_k])
            query_index = np.sort(order[self.support_k : self.support_k + self.query_k])
            episodes.append(
                maml_mod.TaskEpisode(
                    support_features=features[support_index],
                    support_targets=labels[support_index].reshape(-1, 1),
                    query_features=features[query_index],
                    query_targets=labels[query_index].reshape(-1, 1),
                    task_id=task_id,
                )
            )
        return episodes


def corpus_feature_tables(
    corpus: "Any",
    task_ids: Sequence[str],
) -> Dict[str, np.ndarray]:
    """The 6-D (4 design + 2 condition) feature table of each task.

    ``P1Corpus.task_features`` holds only the 4-D *design* encoding; the
    condition block has to be appended per task, and doing it here once keeps
    every expert, gate and calibration path on the same feature definition.
    """
    tables: Dict[str, np.ndarray] = {}
    for task_id in task_ids:
        task = corpus.tasks[task_id]
        designs = corpus.task_designs[task_id]
        tables[str(task_id)] = task_mod.stack_features(designs, task)
    return tables


def corpus_labels(corpus: "Any", task_ids: Sequence[str]) -> Dict[str, np.ndarray]:
    """The physical CL labels of each task, in lattice order."""
    return {
        str(task_id): np.asarray(corpus.task_labels[task_id], dtype=float).reshape(-1)
        for task_id in task_ids
    }


def build_episode_source(
    task_ids: Sequence[str],
    task_features: Mapping[str, Sequence[Sequence[float]]],
    task_labels: Mapping[str, Sequence[float]],
    *,
    support_k: int,
    query_k: int,
    seed: int,
) -> EpisodeSource:
    """Stack every task table once; the per-step cost is then pure indexing."""
    ids = tuple(str(task_id) for task_id in task_ids)
    features = {
        task_id: np.asarray(task_features[task_id], dtype=float).reshape(-1, 6)
        for task_id in ids
    }
    labels = {
        task_id: np.asarray(task_labels[task_id], dtype=float).reshape(-1)
        for task_id in ids
    }
    return EpisodeSource(
        task_ids=ids,
        task_features=features,
        task_labels=labels,
        support_k=int(support_k),
        query_k=int(query_k),
        seed=int(seed),
    )


# --------------------------------------------------------------------------
# Validation probes (source/val only; never a test label)
# --------------------------------------------------------------------------


def _mse(prediction: np.ndarray, target: np.ndarray) -> float:
    prediction = np.asarray(prediction, dtype=float).reshape(-1)
    target = np.asarray(target, dtype=float).reshape(-1)
    if prediction.size != target.size:
        raise ExpertsV2Error("prediction/target length mismatch")
    return float(np.mean((prediction - target) ** 2))


@dataclass(frozen=True)
class ValidationTask:
    """One frozen validation episode: fixed support/query indices, drawn once."""

    task_id: str
    support_features: np.ndarray
    support_targets: np.ndarray
    query_features: np.ndarray
    query_targets: np.ndarray


def build_validation_tasks(
    task_ids: Sequence[str],
    task_features: Mapping[str, Sequence[Sequence[float]]],
    task_labels: Mapping[str, Sequence[float]],
    *,
    support_k: int = contract.SUPPORT_K_MAIN,
    query_k: int = 32,
    seed: int = 20261216,
) -> List[ValidationTask]:
    """The early-stopping probe set: K support points and an independent query set.

    The indices are drawn once from a seed that is recorded in the S1 report, so
    every candidate configuration is compared on exactly the same val episodes.
    """
    rng = np.random.default_rng(int(seed))
    tasks: List[ValidationTask] = []
    for task_id in sorted(str(t) for t in task_ids):
        features = np.asarray(task_features[task_id], dtype=float).reshape(-1, 6)
        labels = np.asarray(task_labels[task_id], dtype=float).reshape(-1)
        if features.shape[0] < support_k + query_k:
            raise ExpertsV2Error("validation task %s is too small" % (task_id,))
        order = rng.permutation(features.shape[0])
        support_index = np.sort(order[:support_k])
        query_index = np.sort(order[support_k : support_k + query_k])
        tasks.append(
            ValidationTask(
                task_id=task_id,
                support_features=features[support_index],
                support_targets=labels[support_index].reshape(-1, 1),
                query_features=features[query_index],
                query_targets=labels[query_index].reshape(-1, 1),
            )
        )
    return tasks


def validate_jt(
    expert: "expert_mod.JTSupervisedExpert",
    tensors: Sequence[np.ndarray],
    validation: Sequence[ValidationTask],
    normalizer: "Any",
) -> float:
    """Mean task MSE of the JT expert after K-shot adaptation, in CL units."""
    errors: List[float] = []
    for episode in validation:
        z_support = normalizer.transform(episode.support_targets.reshape(-1)).reshape(-1, 1)
        adapted = expert.adapt(episode.support_features, z_support, initial=tensors)
        prediction = normalizer.inverse(expert.predict_with(episode.query_features, adapted))
        errors.append(_mse(prediction, episode.query_targets))
    return float(np.mean(errors)) if errors else float("nan")


def validate_maml(
    expert: "expert_mod.MAMLExpert",
    parameters: "maml_mod.ParameterSet",
    validation: Sequence[ValidationTask],
    normalizer: "Any",
) -> float:
    """Mean task MSE of the MAML expert after K-shot adaptation, in CL units."""
    errors: List[float] = []
    for episode in validation:
        z_support = normalizer.transform(episode.support_targets.reshape(-1)).reshape(-1, 1)
        adapted = expert.adapt(episode.support_features, z_support, initial=parameters)
        prediction = normalizer.inverse(expert.predict(episode.query_features, parameters=adapted))
        errors.append(_mse(prediction, episode.query_targets))
    return float(np.mean(errors)) if errors else float("nan")


# --------------------------------------------------------------------------
# Training with validation early stopping
# --------------------------------------------------------------------------


def _finite_or_raise(value: float, label: str) -> float:
    if not math.isfinite(float(value)):
        raise ExpertsV2Error("%s became non-finite" % (label,))
    return float(value)


def train_jt(
    config: ExpertConfigV2,
    features: np.ndarray,
    targets: np.ndarray,
    *,
    validation: Optional[Sequence[ValidationTask]] = None,
    normalizer: "Any" = None,
) -> Tuple["expert_mod.JTSupervisedExpert", Dict[str, Any]]:
    """Pooled supervised pre-training with val early stopping.

    The training loop is CMTE#1's (same Adam, same batch sampling, same Xavier
    init) extended with an optional validation probe.  When early stopping is
    enabled the weights with the lowest validation MSE are kept, and the step at
    which that happened is reported.  ``jt_steps`` remains the hard budget, so a
    config that never improves simply runs to the cap.
    """
    torch = _require_torch()
    features = np.asarray(features, dtype=float)
    targets = np.asarray(targets, dtype=float).reshape(-1, 1)
    if features.shape[0] != targets.shape[0]:
        raise ExpertsV2Error("features/targets row mismatch")
    if features.shape[0] < config.jt_batch:
        raise ExpertsV2Error("not enough rows for one JT batch")
    base_config = config.base_config()
    tensors = expert_mod._init_mlp(
        base_config.input_dim, base_config.hidden_sizes, base_config.seed, output_dim=1
    )
    params = [torch.tensor(t, dtype=torch.float64, requires_grad=True) for t in tensors]
    optimizer = torch.optim.Adam(params, lr=base_config.jt_lr)
    x_all = torch.tensor(features, dtype=torch.float64)
    y_all = torch.tensor(targets, dtype=torch.float64)
    rng = np.random.default_rng(base_config.seed + 1)
    history: List[float] = []
    validation_history: List[Dict[str, Any]] = []
    best_value = float("inf")
    best_step = 0
    best_tensors: Optional[List[np.ndarray]] = None
    do_validate = bool(validation) and bool(config.validate_on_val)
    if do_validate and normalizer is None:
        raise ExpertsV2Error("validation early stopping needs a normalizer")
    n_rows = features.shape[0]
    for step in range(base_config.jt_steps):
        index = rng.integers(0, n_rows, size=min(base_config.jt_batch, n_rows))
        x = x_all[torch.as_tensor(index)]
        y = y_all[torch.as_tensor(index)]
        prediction = expert_mod._forward_torch(params, x)
        loss = torch.mean((prediction - y) ** 2)
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
        value = float(loss.detach().item())
        history.append(_finite_or_raise(value, "JT loss at step %d" % (step,)))
        if do_validate and (step + 1) % config.eval_every == 0:
            current = [param.detach().numpy().copy() for param in params]
            probe = expert_mod.JTSupervisedExpert(base_config)
            val_mse = validate_jt(probe, current, validation, normalizer)
            validation_history.append({"step": step + 1, "val_mse": float(val_mse)})
            if val_mse < best_value:
                best_value = float(val_mse)
                best_step = step + 1
                best_tensors = [array.copy() for array in current]
    final = [param.detach().numpy().copy() for param in params]
    if best_tensors is not None:
        kept = best_tensors
        selection = "BEST_VALIDATION"
    else:
        kept = final
        best_value = float("nan")
        selection = "FINAL_STEP"
    expert = expert_mod.JTSupervisedExpert(base_config)
    expert.tensors = kept
    expert.history = history
    record = {
        "schema": SCHEMA,
        "expert": "JT",
        "config": config.to_dict(),
        "config_fingerprint": config.fingerprint(),
        "steps_run": len(history),
        "step_budget": base_config.jt_steps,
        "selection": selection,
        "selected_step": int(best_step) if best_tensors is not None else len(history),
        "validation_mse": best_value,
        "final_train_loss": history[-1] if history else float("nan"),
        "first_train_loss": history[0] if history else float("nan"),
        "validation_history": validation_history,
        "train_loss_curve": history,
    }
    return expert, record


def train_maml(
    config: ExpertConfigV2,
    source: EpisodeSource,
    *,
    validation: Optional[Sequence[ValidationTask]] = None,
    normalizer: "Any" = None,
) -> Tuple["expert_mod.MAMLExpert", Dict[str, Any]]:
    """FULL MAML meta-training over independently re-drawn episodes.

    This is the loop CMTE#1 could not express: ``maml_mod.meta_train`` samples
    from a *fixed* episode list, so every meta step saw the same support points.
    Here the episode batch is rebuilt from ``EpisodeSource`` at every step, which
    is what makes the meta-initialisation robust to *which* K points happen to
    be available at deployment.
    """
    maml_config = config.maml_config()
    # first_order=True is FOMAML.  It is only ever run as a *disclosed*
    # computational ablation; the record below carries the flag so no result can
    # accidentally present a first-order run as the FULL MAML main arm.
    parameters = maml_mod.init_parameters(maml_config, seed=config.seed)
    rng = np.random.default_rng(config.seed + 7)
    history: List[Dict[str, float]] = []
    validation_history: List[Dict[str, Any]] = []
    best_value = float("inf")
    best_step = 0
    best_parameters: Optional["maml_mod.ParameterSet"] = None
    do_validate = bool(validation) and bool(config.validate_on_val)
    if do_validate and normalizer is None:
        raise ExpertsV2Error("validation early stopping needs a normalizer")
    fixed_batch = None
    if config.episode_mode == "fixed":
        # The CMTE#1 layout, kept only as a disclosed development control: one
        # episode batch is drawn once and every meta step sees those same points.
        fixed_batch = source.draw(rng, config.maml_tasks_per_batch)
    for step in range(config.maml_steps):
        batch = (
            fixed_batch if fixed_batch is not None
            else source.draw(rng, config.maml_tasks_per_batch)
        )
        parameters, stats = maml_mod.meta_train_step(parameters, batch, maml_config)
        step_stats = {key: float(value) for key, value in stats.items()}
        step_stats["step"] = float(step)
        history.append(step_stats)
        if do_validate and (step + 1) % config.eval_every == 0:
            probe = expert_mod.MAMLExpert(config.base_config())
            val_mse = validate_maml(probe, parameters, validation, normalizer)
            validation_history.append({"step": step + 1, "val_mse": float(val_mse)})
            if val_mse < best_value:
                best_value = float(val_mse)
                best_step = step + 1
                best_parameters = parameters.copy()
    if best_parameters is not None:
        kept = best_parameters
        selection = "BEST_VALIDATION"
    else:
        kept = parameters.copy()
        best_value = float("nan")
        selection = "FINAL_STEP"
    expert = expert_mod.MAMLExpert(config.base_config())
    expert.parameters = kept
    expert.history = history
    expert.status = "VALID"
    record = {
        "schema": SCHEMA,
        "expert": "MAML",
        "config": config.to_dict(),
        "config_fingerprint": config.fingerprint(),
        "steps_run": len(history),
        "step_budget": config.maml_steps,
        "selection": selection,
        "selected_step": int(best_step) if best_parameters is not None else len(history),
        "validation_mse": best_value,
        "final_outer_loss": history[-1]["outer_loss"] if history else float("nan"),
        "first_outer_loss": history[0]["outer_loss"] if history else float("nan"),
        "final_grad_norm": history[-1]["grad_norm"] if history else float("nan"),
        "validation_history": validation_history,
        "outer_loss_curve": [row["outer_loss"] for row in history],
        "inner_loss_last_curve": [row["inner_loss_last"] for row in history],
        "episode_mode": config.episode_mode,
        "meta_support_k": config.maml_train_support_k,
        "second_order": not bool(config.first_order),
    }
    return expert, record
