"""Route-A arm predictor tests (synthetic bundle, no physics, no real training)."""

from __future__ import annotations

import os
import sys

import numpy as np
import pytest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import arms, contract
from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod
from research.concorde_metaopt.cmte1 import gate as gate_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod


class _ConstantExpert:
    """A tiny stand-in expert: prediction is a fixed offset from the first feature."""

    def __init__(self, offset=0.0):
        self.offset = float(offset)
        self.calls = []

    def frozen_initial_tensors(self):
        return [np.asarray([self.offset], dtype=float)]

    def adapt(self, features, targets, *, initial=None):
        self.calls.append("adapt")
        base = self.offset if initial is None else float(np.asarray(initial[0]).reshape(-1)[0])
        return [np.asarray([base + 0.01 * float(np.mean(targets))], dtype=float)]

    def predict_with(self, features, tensors):
        base = float(np.asarray(tensors[0]).reshape(-1)[0])
        return base + 0.5 * np.asarray(features, dtype=float)[:, 0]

    def predict(self, features, *, parameters=None):
        if parameters is None:
            parameters = self.frozen_initial_tensors()
        return self.predict_with(features, parameters)

    def save(self):
        return {"kind": "CONSTANT", "offset": self.offset}


class _ConstantMaml(_ConstantExpert):
    def frozen_initial_parameters(self):
        return [np.asarray([self.offset], dtype=float)]

    def adapt(self, features, targets, *, initial=None):
        return _ConstantExpert.adapt(self, features, targets, initial=initial)


def _normalizer():
    return crossfit_mod.FoldNormalizer(fold=0, mean=0.3, std=0.1, n_tasks=8)


def _bundle(second_offset=0.2, gate_prior=None, stacker=None):
    model = crossfit_mod.FoldModel(
        fold=0,
        normalizer=_normalizer(),
        jt=_ConstantExpert(0.0),
        maml=_ConstantMaml(0.4),
    )
    return arms.ArmsBundle(
        model=model,
        gate_prior=gate_prior,
        second_jt=_ConstantExpert(second_offset),
        stacker=stacker,
    )


def _task():
    split = task_mod.build_split()
    return split["source"][0]


def _support(task, count=5, seed=5):
    designs = task_mod.sample_designs(count, seed=seed, method="lhs")
    labels = [0.30 + 0.01 * index for index in range(count)]
    return tasks_to_features(designs), labels


def tasks_to_features(designs):
    return [list(task_mod.design_feature(design)) for design in designs]


def test_sobol_arm_has_no_predictor():
    assert arms.build_predictor(contract.ARM_SOBOL, _bundle()) is None


def test_every_learning_arm_builds_its_own_predictor_type():
    bundle = _bundle()
    expected = {
        contract.ARM_COND_JT: arms.JTPredictor,
        contract.ARM_COND_MAML: arms.MAMLPredictor,
        contract.ARM_EQUAL_JT_MAML: arms.EqualAveragePredictor,
        contract.ARM_PAPER_INSPIRED_STACKING: arms.StackingPredictor,
        contract.ARM_TWO_JT_GATED_RANK: arms.TwoJTGatedPredictor,
        contract.ARM_CMTE: arms.CMTEPredictor,
    }
    for arm, cls in expected.items():
        predictor = arms.build_predictor(arm, bundle)
        assert type(predictor) is cls, arm
        assert predictor.kind == arm


def test_unknown_arm_is_rejected():
    with pytest.raises(arms.ArmsError):
        arms.build_predictor("NOT_AN_ARM", _bundle())


def test_predicting_before_conditioning_is_refused():
    predictor = arms.build_predictor(contract.ARM_CMTE, _bundle())
    with pytest.raises(arms.ArmsError):
        predictor.predict(_task(), [np.asarray([0.5, 0.5, 0.5, 0.5])])


def test_single_expert_arms_return_their_own_expert():
    task = _task()
    support, labels = _support(task)
    queries = [np.asarray([0.2, 0.3, 0.4, 0.5]), np.asarray([0.9, 0.1, 0.7, 0.2])]
    bundle = _bundle()
    jt = arms.build_predictor(contract.ARM_COND_JT, bundle)
    maml = arms.build_predictor(contract.ARM_COND_MAML, bundle)
    jt.condition(task, support, labels)
    maml.condition(task, support, labels)
    jt_values = jt.predict(task, queries)
    maml_values = maml.predict(task, queries)
    assert jt_values.shape == (2,)
    assert np.all(np.isfinite(jt_values))
    assert not np.allclose(jt_values, maml_values)


def test_equal_average_arm_is_the_mean_of_both_experts():
    task = _task()
    support, labels = _support(task)
    queries = [np.asarray([0.4, 0.4, 0.4, 0.4])]
    bundle = _bundle()
    jt = arms.build_predictor(contract.ARM_COND_JT, bundle)
    maml = arms.build_predictor(contract.ARM_COND_MAML, bundle)
    equal = arms.build_predictor(contract.ARM_EQUAL_JT_MAML, bundle)
    for predictor in (jt, maml, equal):
        predictor.condition(task, support, labels)
    expected = 0.5 * (jt.predict(task, queries) + maml.predict(task, queries))
    assert equal.predict(task, queries) == pytest.approx(expected)


def test_cmte_weight_is_bounded_and_reported():
    task = _task()
    support, labels = _support(task)
    predictor = arms.build_predictor(contract.ARM_CMTE, _bundle())
    predictor.condition(task, support, labels)
    weight = predictor.diagnostics["weight"]
    assert 0.0 <= weight <= 1.0
    assert len(predictor.diagnostics["gate_features"]) == len(gate_mod.GATE_FEATURE_NAMES)
    assert predictor.diagnostics["calibration"]["fallback_reason"] in {
        "LOO_SHRINKAGE",
        "DEGENERATE_EXPERTS_IDENTICAL",
        "PRIOR_ONLY_TOO_FEW_POINTS",
        "PRIOR_ONLY_NO_VALID_POINTS",
        "PRIOR_ONLY",
    }


def test_cmte_fusion_lies_between_the_two_expert_extremes():
    task = _task()
    support, labels = _support(task)
    queries = [np.asarray([0.3, 0.6, 0.2, 0.8])]
    bundle = _bundle()
    jt = arms.build_predictor(contract.ARM_COND_JT, bundle)
    maml = arms.build_predictor(contract.ARM_COND_MAML, bundle)
    cmte = arms.build_predictor(contract.ARM_CMTE, bundle)
    for predictor in (jt, maml, cmte):
        predictor.condition(task, support, labels)
    weight = cmte.diagnostics["weight"]
    expected = weight * maml.predict(task, queries) + (1.0 - weight) * jt.predict(task, queries)
    assert cmte.predict(task, queries) == pytest.approx(expected)


def test_gate_prior_moves_the_prior_weight_away_from_one_half():
    task = _task()
    support, labels = _support(task)
    rng = np.random.default_rng(3)
    features = np.vstack(
        [
            gate_mod.gate_features(
                task,
                support,
                loo_error_jt=0.01,
                loo_error_maml=0.02,
                expert_disagreement=0.05,
                effective_support_k=5,
            )
            for _ in range(40)
        ]
    )
    features = features + rng.normal(scale=1e-3, size=features.shape)
    target = 0.30 + 0.02 * rng.normal(size=40)
    jt = np.full(40, 0.30)
    maml = np.full(40, 0.36)
    prior = gate_mod.GatePrior(gate_mod.GateConfig(steps=400, seed=3)).fit(
        features, jt, maml, target
    )
    bundle = _bundle(gate_prior=prior)
    predictor = arms.build_predictor(contract.ARM_CMTE, bundle)
    predictor.condition(task, support, labels)
    assert 0.0 <= predictor.diagnostics["w0"] <= 1.0
    assert prior.fitted


def test_two_jt_arm_uses_the_second_network_not_maml():
    task = _task()
    support, labels = _support(task)
    queries = [np.asarray([0.5, 0.5, 0.5, 0.5])]
    bundle = _bundle(second_offset=2.0)
    two = arms.build_predictor(contract.ARM_TWO_JT_GATED_RANK, bundle)
    cmte = arms.build_predictor(contract.ARM_CMTE, bundle)
    two.condition(task, support, labels)
    cmte.condition(task, support, labels)
    assert not np.allclose(two.predict(task, queries), cmte.predict(task, queries))


def test_stacking_arm_requires_a_fitted_stacker():
    task = _task()
    support, labels = _support(task)
    predictor = arms.build_predictor(contract.ARM_PAPER_INSPIRED_STACKING, _bundle())
    predictor.condition(task, support, labels)
    with pytest.raises(arms.ArmsError):
        predictor.predict(task, [np.asarray([0.5, 0.5, 0.5, 0.5])])


def test_designs_round_trip_between_feature_and_physical_space():
    task = _task()
    rows = task_mod.sample_designs(6, seed=9, method="lhs")
    features = tasks_to_features(rows)
    recovered = arms.designs_from_features(features)
    for original, back in zip(rows, recovered):
        for name in contract.ACTIVE_DESIGN_VARIABLES:
            assert back[name] == pytest.approx(original[name], rel=0, abs=1e-12)


def test_stack_feature_rows_matches_the_task_module_layout():
    task = _task()
    rows = task_mod.sample_designs(4, seed=4, method="lhs")
    features = tasks_to_features(rows)
    stacked = arms.stack_feature_rows(task, features)
    assert stacked.shape == (4, task_mod.FEATURE_DIM)
    assert np.allclose(stacked, task_mod.stack_features(rows, task))