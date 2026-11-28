"""CMTE1 experts: the JT (joint supervised) expert and the MAML expert.

Both experts consume the exact same 6D feature vector built by
tasks.stack_features: 4 normalised design coordinates followed by the 2
normalised task conditions.  Nothing here may look at a label that belongs to a
held-out task, a held-out support point, or a sealed test query.

The two experts are deliberately *not* the same object with different flags:

* JTSupervisedExpert is trained once on the pooled source designs and then
  performs **no** per-task adaptation.  It is the "no adaptation" reference and
  the fallback arm when the gate collapses to JT.
* MAMLExpert learns a shared initialisation with an explicit meta objective
  and then adapts on the task support set with inner_steps gradient steps.
  first_order=False runs the true second-order (FULL_MAML) graph.

Targets are always the fold-normalised CL values; the normaliser lives in
crossfit.FoldNormalizer so both experts and the gate see one scale.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract, tasks as task_mod
from research.concorde_metaopt.meta_learning import maml as maml_mod

SCHEMA = "cmte1.experts.v1"
EXPERT_VERSION = "1.0.0"


class ExpertError(RuntimeError):
    """Raised when an expert cannot be built, trained or queried."""


@dataclass(frozen=True)
class ExpertConfig:
    """Frozen hyper-parameters for both experts (source/val selected, never test)."""

    # Feature width: 6 for the aircraft family (4 design + 2 condition dims),
    # overridable so the same experts can run the 1D sine reproduction.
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
    maml_train_support_k: int = 16
    first_order: bool = False           # False => FULL_MAML (main), True => FOMAML ablation
    seed: int = 7

    def __post_init__(self) -> None:
        hidden = tuple(int(size) for size in self.hidden_sizes)
        if not hidden or any(size <= 0 for size in hidden):
            raise ExpertError("hidden_sizes must be positive")
        object.__setattr__(self, "hidden_sizes", hidden)
        if self.jt_steps < 0 or self.maml_steps < 0:
            raise ExpertError("training steps must be non-negative")
        if self.jt_lr <= 0.0 or self.maml_inner_lr <= 0.0 or self.maml_outer_lr <= 0.0:
            raise ExpertError("learning rates must be positive")
        if self.maml_inner_steps < 0:
            raise ExpertError("maml_inner_steps must be non-negative")
        if self.maml_tasks_per_batch <= 0:
            raise ExpertError("maml_tasks_per_batch must be positive")
        if self.maml_train_support_k < 1:
            raise ExpertError("maml_train_support_k must be at least 1")
        if type(self.first_order) is not bool:
            raise ExpertError("first_order must be a bool")
        if type(self.input_dim) is not int or self.input_dim < 1:
            raise ExpertError("input_dim must be a positive integer")

    @property
    def output_dim(self) -> int:
        return 1

    def maml_config(self) -> "maml_mod.MAMLConfig":
        return maml_mod.MAMLConfig(
            input_dim=self.input_dim,
            output_dim=1,
            hidden_sizes=self.hidden_sizes,
            inner_lr=self.maml_inner_lr,
            inner_steps=self.maml_inner_steps,
            outer_lr=self.maml_outer_lr,
            tasks_per_batch=self.maml_tasks_per_batch,
            first_order=self.first_order,
            seed=self.seed,
            backend="torch",
            head_only=False,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": SCHEMA,
            "expert_version": EXPERT_VERSION,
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
            "first_order": self.first_order,
            "seed": self.seed,
            "feature_dim": self.input_dim,
        }

    def fingerprint(self) -> str:
        payload = "|".join(
            "%.9g" % float(value) if isinstance(value, (int, float)) else str(value)
            for value in (
                list(self.hidden_sizes) + [
                    self.jt_steps, self.jt_lr, self.jt_batch,
                    self.maml_steps, self.maml_inner_lr, self.maml_inner_steps,
                    self.maml_outer_lr, self.maml_tasks_per_batch,
                    self.maml_train_support_k, self.seed, self.input_dim,
                ]
            )
        ) + ("|" + str(self.first_order))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _require_torch():
    if not maml_mod.torch_available():
        raise ExpertError("torch unavailable: " + str(maml_mod.torch_import_error()))
    import torch  # local import keeps module import cheap

    torch.set_num_threads(1)
    return torch


def _forward_numpy(tensors: Sequence[np.ndarray], features: np.ndarray) -> np.ndarray:
    current = np.asarray(features, dtype=float)
    n_layers = len(tensors) // 2
    for layer in range(n_layers):
        current = current @ tensors[2 * layer] + tensors[2 * layer + 1]
        if layer < n_layers - 1:
            current = np.tanh(current)
    return current


def _forward_torch(tensors, features):
    import torch

    current = features
    n_layers = len(tensors) // 2
    for layer in range(n_layers):
        current = current @ tensors[2 * layer] + tensors[2 * layer + 1]
        if layer < n_layers - 1:
            current = torch.tanh(current)
    return current


def _init_mlp(
    input_dim: int,
    layer_sizes: Sequence[int],
    seed: int,
    output_dim: int = 1,
) -> List[np.ndarray]:
    rng = np.random.default_rng(int(seed))
    widths = [int(input_dim), *[int(size) for size in layer_sizes], int(output_dim)]
    tensors: List[np.ndarray] = []
    for fan_in, fan_out in zip(widths[:-1], widths[1:]):
        limit = math.sqrt(6.0 / (fan_in + fan_out))
        tensors.append(rng.uniform(-limit, limit, size=(fan_in, fan_out)))
        tensors.append(np.zeros(fan_out, dtype=float))
    return tensors


class JTSupervisedExpert:
    """Pooled supervised regressor over all source tasks; no per-task adaptation."""

    kind = "JT"

    def __init__(self, config: ExpertConfig):
        self.config = config
        self.tensors: Optional[List[np.ndarray]] = None
        self.history: List[float] = []

    @property
    def trained(self) -> bool:
        return self.tensors is not None

    def fit(self, features: np.ndarray, targets: np.ndarray) -> "JTSupervisedExpert":
        torch = _require_torch()
        features = np.asarray(features, dtype=float)
        targets = np.asarray(targets, dtype=float).reshape(len(features), self.config.output_dim)
        if features.shape[0] != targets.shape[0]:
            raise ExpertError("features/targets row mismatch")
        tensors = _init_mlp(
            self.config.input_dim,
            self.config.hidden_sizes,
            self.config.seed,
            output_dim=self.config.output_dim,
        )
        params = [torch.tensor(t, dtype=torch.float64, requires_grad=True) for t in tensors]
        optimizer = torch.optim.Adam(params, lr=self.config.jt_lr)
        x_all = torch.tensor(features, dtype=torch.float64)
        y_all = torch.tensor(targets, dtype=torch.float64)
        rng = np.random.default_rng(self.config.seed + 1)
        history: List[float] = []
        n = features.shape[0]
        for _step in range(self.config.jt_steps):
            index = rng.integers(0, n, size=min(self.config.jt_batch, n))
            x = x_all[torch.as_tensor(index)]
            y = y_all[torch.as_tensor(index)]
            prediction = _forward_torch(params, x)
            loss = torch.mean((prediction - y) ** 2)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            history.append(float(loss.detach().item()))
            if not math.isfinite(history[-1]):
                raise ExpertError("JT loss became non-finite at step %d" % (_step,))
        self.tensors = [param.detach().numpy().copy() for param in params]
        self.history = history
        return self

    def frozen_initial_tensors(self) -> List[np.ndarray]:
        """The frozen supervised pre-training weights (a leave-one-out restart point)."""
        if self.tensors is None:
            raise ExpertError("JTSupervisedExpert has no frozen weights yet")
        return [array.copy() for array in self.tensors]

    def adapt(
        self,
        support_features: np.ndarray,
        support_targets: np.ndarray,
        *,
        initial: Optional[Sequence[np.ndarray]] = None,
    ) -> List[np.ndarray]:
        """Support-set fine-tuning from a frozen supervised initialisation (CMTE "JT").

        This is the JT half of the double expert: supervised pre-training plus
        support fine-tuning, not a pure zero-shot regressor.  Use predict()
        without adapt() for the explicit no-adaptation ablation.
        """
        torch = _require_torch()
        base = self.frozen_initial_tensors() if initial is None else [np.array(a, dtype=float) for a in initial]
        support = np.asarray(support_features, dtype=float)
        targets = np.asarray(support_targets, dtype=float).reshape(len(support), self.config.output_dim)
        params = [torch.tensor(array, dtype=torch.float64, requires_grad=True) for array in base]
        x = torch.tensor(support, dtype=torch.float64)
        y = torch.tensor(targets, dtype=torch.float64)
        for _step in range(self.config.maml_inner_steps):
            prediction = _forward_torch(params, x)
            loss = torch.mean((prediction - y) ** 2)
            grads = torch.autograd.grad(loss, params, create_graph=False)
            with torch.no_grad():
                for param, grad in zip(params, grads):
                    param.data = param.data - self.config.maml_inner_lr * grad
        return [param.detach().numpy().copy() for param in params]

    def predict(self, features: np.ndarray) -> np.ndarray:
        if self.tensors is None:
            raise ExpertError("JTSupervisedExpert.predict before fit()")
        values = _forward_numpy(self.tensors, np.asarray(features, dtype=float))
        return values.reshape(-1)

    def predict_with(self, features: np.ndarray, tensors: Sequence[np.ndarray]) -> np.ndarray:
        values = _forward_numpy([np.asarray(a, dtype=float) for a in tensors], np.asarray(features, dtype=float))
        return values.reshape(-1)

    def save(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "config": self.config.to_dict(),
            "tensors": None if self.tensors is None else [t.tolist() for t in self.tensors],
            "final_loss": self.history[-1] if self.history else None,
        }


class MAMLExpert:
    """Meta-trained initialisation + support-set adaptation (FULL_MAML by default)."""

    kind = "MAML"

    def __init__(self, config: ExpertConfig):
        self.config = config
        self._maml_config = config.maml_config()
        self.parameters: Optional["maml_mod.ParameterSet"] = None
        self.history: List[Dict[str, float]] = []
        self.status = "UNINITIALISED"

    @property
    def trained(self) -> bool:
        return self.parameters is not None

    def fit(self, episodes: Sequence["maml_mod.TaskEpisode"]) -> "MAMLExpert":
        if not episodes:
            raise ExpertError("MAMLExpert.fit needs at least one episode")
        result = maml_mod.meta_train(list(episodes), self._maml_config, self.config.maml_steps)
        self.status = str(result.get("status"))
        self.history = list(result.get("history") or [])
        if self.status != "VALID":
            raise ExpertError(
                "MAML meta-training failed: %s (%s)" % (self.status, result.get("failure"))
            )
        self.parameters = maml_mod.ParameterSet.from_dict(result["final_parameters"])
        return self

    def frozen_initial_parameters(self) -> "maml_mod.ParameterSet":
        """The frozen meta-initialisation: every leave-one-out restart begins here."""
        if self.parameters is None:
            raise ExpertError("MAMLExpert has no frozen initialisation yet")
        return self.parameters.copy()

    def adapt(
        self,
        support_features: np.ndarray,
        support_targets: np.ndarray,
        *,
        initial: Optional["maml_mod.ParameterSet"] = None,
    ) -> "maml_mod.ParameterSet":
        """Adapt from a *frozen* initialisation using the support set only."""
        base = self.frozen_initial_parameters() if initial is None else initial.copy()
        support = np.asarray(support_features, dtype=float)
        targets = np.asarray(support_targets, dtype=float).reshape(
            len(support), self.config.output_dim
        )
        episode = maml_mod.TaskEpisode(
            support_features=support,
            support_targets=targets,
            query_features=support,
            query_targets=targets,
            task_id="adapt",
        )
        adapted, _losses = maml_mod.inner_adapt(base, episode, self._maml_config)
        return adapted

    def predict(
        self,
        features: np.ndarray,
        *,
        parameters: Optional["maml_mod.ParameterSet"] = None,
    ) -> np.ndarray:
        params = self.parameters if parameters is None else parameters
        if params is None:
            raise ExpertError("MAMLExpert.predict before fit()/adapt()")
        values = _forward_numpy(params.tensors, np.asarray(features, dtype=float))
        return values.reshape(-1)

    def save(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "config": self.config.to_dict(),
            "status": self.status,
            "parameters": None if self.parameters is None else self.parameters.to_dict(),
            "final_inner_loss": self.history[-1] if self.history else None,
        }


def build_maml_episodes(
    task_designs: Mapping[str, Sequence[Mapping[str, float]]],
    task_labels: Mapping[str, Sequence[float]],
    tasks: Mapping[str, "task_mod.CMTETask"],
    *,
    support_k: int,
    seed: int,
) -> List["maml_mod.TaskEpisode"]:
    """Split each source training task into a support/query episode.

    The split is deterministic per (task, seed) so the episode layout is
    auditable and cannot drift between the JT expert and the MAML expert.
    """
    episodes: List["maml_mod.TaskEpisode"] = []
    rng = np.random.default_rng(int(seed))
    for task_id in sorted(task_designs):
        designs = list(task_designs[task_id])
        labels = np.asarray(task_labels[task_id], dtype=float).reshape(-1)
        if len(designs) != labels.size:
            raise ExpertError(
                "task %s has %d designs but %d labels" % (task_id, len(designs), labels.size)
            )
        count = min(int(support_k), len(designs) - 1)
        if count < 1:
            raise ExpertError("task %s has too few designs for an episode" % (task_id,))
        order = rng.permutation(len(designs))
        support_index = np.sort(order[:count])
        query_index = np.sort(order[count:])
        task = tasks[task_id]
        support_x = task_mod.stack_features([designs[i] for i in support_index], task)
        query_x = task_mod.stack_features([designs[i] for i in query_index], task)
        episodes.append(
            maml_mod.TaskEpisode(
                support_features=support_x,
                support_targets=labels[support_index],
                query_features=query_x,
                query_targets=labels[query_index],
                task_id=task_id,
            )
        )
    return episodes
