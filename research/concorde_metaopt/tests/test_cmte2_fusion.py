"""Tests for the CMTE#2 scale-consistent fusion and its rejection policy (issue #18 2.2).

Two arithmetic facts shape this file.  First, CMTE#1 calibrated on the physical
CL scale where mean(d^2) is ~1e-8 while lambda is ~1, so the shrinkage prior
outweighed the data term by eight orders of magnitude and w* sat in 0.303-0.375.
Second, leave-one-out residuals satisfy sum_i b_i = 0 exactly, so a constant
expert gap always drives the closed-form weight to zero - the risk gate can
never be reached end to end and is therefore tested as a pure function.
"""

import math

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod
from research.concorde_metaopt.cmte1 import support_calibration as calib1
from research.concorde_metaopt.cmte1 import tasks as task_mod
from research.concorde_metaopt.cmte2 import contract
from research.concorde_metaopt.cmte2 import fusion


class _StubExpert:
    """An expert whose adapted prediction is an affine map of the support mean."""

    def __init__(self, slope: float, offset: float = 0.0):
        self.slope = slope
        self.offset = offset
        self._initial = [np.zeros((1, 1))]

    def frozen_initial_tensors(self):
        return [array.copy() for array in self._initial]

    def frozen_initial_parameters(self):
        class _Parameters:
            tensors = [np.zeros((1, 1))]

            def copy(self):
                return _Parameters()

        return _Parameters()

    def adapt(self, features, targets, *, initial=None):
        return [np.atleast_2d(np.mean(np.asarray(targets, dtype=float)))]

    def predict(self, features, *, parameters=None):
        mean = float(np.asarray(parameters[0]).reshape(-1)[0])
        return np.full(len(features), self.slope * mean + self.offset)

    def predict_with(self, features, tensors):
        mean = float(np.asarray(tensors[0]).reshape(-1)[0])
        return np.full(len(features), self.slope * mean + self.offset)


def _normalizer(fold=0):
    return crossfit_mod.FoldNormalizer(mean=0.25, std=0.05, fold=fold, n_tasks=24)


def _fold_model(*, jt_slope=1.0, maml_slope=1.0, maml_offset=0.004):
    return crossfit_mod.FoldModel(
        fold=0,
        normalizer=_normalizer(),
        jt=_StubExpert(slope=jt_slope),
        maml=_StubExpert(slope=maml_slope, offset=maml_offset),
    )


def _task():
    return task_mod.CMTETask(
        task_id="tst2_01",
        alpha_deg=5.0,
        fixed_spanwise_twist_deg=0.0,
        split="test",
        stratum="in_domain",
    )


def _support():
    return task_mod.sample_designs(5, seed=11), np.array([0.20, 0.24, 0.28, 0.22, 0.26])


def test_train_scale_is_a_floored_standard_deviation():
    assert fusion.train_scale([0.1, 0.2, 0.3]) == pytest.approx(float(np.std([0.1, 0.2, 0.3])))
    # A constant label set has no spread; the frozen floor takes over.
    assert fusion.train_scale([0.3, 0.3, 0.3]) == pytest.approx(contract.SCALE_FLOOR)
    assert fusion.train_scale([0.0]) == pytest.approx(1e-3)
    with pytest.raises(fusion.FusionError):
        fusion.train_scale([])
    with pytest.raises(fusion.FusionError):
        fusion.train_scale([0.1, float("nan")])


def test_scale_floor_matches_the_registered_contract_value():
    assert contract.SCALE_FLOOR == 1e-3
    assert contract.LAMBDA_BASE_DEFAULT == 1e-3
    assert contract.LAMBDA_BASE_DEFAULT in contract.LAMBDA_GRID


def test_scaled_lambda_ratio_is_four_orders_below_the_raw_rule():
    # The stub adds its offset in normalised units; with std = 0.05 an offset of
    # 0.02 normalised units is a 1e-3 CL expert gap, i.e. exactly the size where
    # CMTE#1 saw the shrinkage prior swamp the data term on the raw scale.
    designs, labels = _support()
    raw = fusion.scaled_calibration(
        _fold_model(maml_offset=0.02), _task(), designs, labels,
        w0=0.3, scale=0.05, lambda_base=1.0,
    )
    assert raw["mean_d_squared_raw"] == pytest.approx(1e-6, rel=1e-6)
    assert raw["lambda_ratio_raw"] == pytest.approx(1e6, rel=1e-6)
    # The scale-consistent path divides by s_train^2 and uses the registered
    # small lambda, so the data term is finally the larger one.
    scaled = fusion.scaled_calibration(
        _fold_model(maml_offset=0.02), _task(), designs, labels,
        w0=0.3, scale=0.05, lambda_base=contract.LAMBDA_BASE_DEFAULT,
    )
    assert scaled["mean_d_squared_scaled"] == pytest.approx(4e-4, rel=1e-6)
    assert scaled["lambda_ratio_scaled"] < 10.0
    assert scaled["lambda_ratio_raw"] / scaled["lambda_ratio_scaled"] == pytest.approx(
        1.0 / 0.05 ** 2, rel=1e-9
    )


def test_scaled_calibration_records_both_scales():
    designs, labels = _support()
    scale = 0.05
    record = fusion.scaled_calibration(
        _fold_model(), _task(), designs, labels, w0=0.3, scale=scale,
    )
    assert record["schema"] == fusion.SCHEMA
    assert record["scale"] == scale
    assert record["effective_support_k"] == 5
    assert record["requested_support_k"] == 5
    assert record["failed_points"] == []
    # The two scales are the same numbers divided by s_train squared.
    assert record["mean_d_squared_scaled"] == pytest.approx(
        record["mean_d_squared_raw"] / scale ** 2, rel=1e-12
    )
    assert record["lambda_ratio_raw"] / record["lambda_ratio_scaled"] == pytest.approx(
        1.0 / scale ** 2, rel=1e-12
    )
    frozen = record["frozen_initialisation"]
    assert set(frozen) == {"jt_fingerprint", "maml_fingerprint"}


def test_scaled_weight_responds_to_the_support_labels():
    designs, labels = _support()
    small_lambda = fusion.scaled_calibration(
        _fold_model(), _task(), designs, labels, w0=0.3, scale=0.05, lambda_base=0.0,
        policy=fusion.RejectionPolicy(loo_risk_ratio_max=10.0),
    )
    large_lambda = fusion.scaled_calibration(
        _fold_model(), _task(), designs, labels, w0=0.3, scale=0.05, lambda_base=1.0,
        policy=fusion.RejectionPolicy(loo_risk_ratio_max=10.0),
    )
    # lambda=0 lets the support decide; lambda=1 pulls back towards w0.
    assert small_lambda["weight"] != pytest.approx(large_lambda["weight"])
    assert abs(large_lambda["weight"] - 0.3) < abs(small_lambda["weight"] - 0.3)


def test_zero_lambda_matches_plain_least_squares():
    # A deliberately biased JT (slope 0.9) so the LOO residual mean is not zero.
    designs, labels = _support()
    model = _fold_model(jt_slope=0.9)
    record = fusion.scaled_calibration(
        model, _task(), designs, labels, w0=0.3, scale=0.05, lambda_base=0.0,
        policy=fusion.RejectionPolicy(loo_risk_ratio_max=10.0),
    )
    loo = calib1.loo_predictions(model, _task(), designs, labels)
    deltas = []
    residuals = []
    for jt_value, maml_value, truth in zip(loo["jt_points"], loo["maml_points"], loo["labels"]):
        if jt_value is None or maml_value is None:
            continue
        deltas.append((maml_value - jt_value) / 0.05)
        residuals.append((truth - jt_value) / 0.05)
    expected = float(np.mean(np.multiply(deltas, residuals)) / np.mean(np.square(deltas)))
    assert record["weight"] == pytest.approx(min(1.0, max(0.0, expected)), abs=1e-12)
    assert record["fallback_to"] is None


def test_rejection_when_experts_are_identical():
    model = crossfit_mod.FoldModel(
        fold=0, normalizer=_normalizer(), jt=_StubExpert(slope=1.0), maml=_StubExpert(slope=1.0)
    )
    designs, labels = _support()
    record = fusion.scaled_calibration(model, _task(), designs, labels, w0=0.3, scale=0.05)
    assert record["accepted"] is False
    assert record["rejection_reason"] == fusion.REASON_EXPERTS_IDENTICAL
    assert record["fallback_to"] == "JT"
    assert record["weight"] == 0.0


def test_rejection_when_too_few_leave_one_out_points():
    designs = task_mod.sample_designs(2, seed=11)
    labels = np.array([0.20, 0.24])
    record = fusion.scaled_calibration(
        _fold_model(), _task(), designs, labels, w0=0.7, scale=0.05,
    )
    assert record["accepted"] is False
    assert record["rejection_reason"] == fusion.REASON_TOO_FEW_POINTS
    assert record["effective_support_k"] == 2
    # The prior is still reported; the applied weight is the JT fallback.
    assert record["w0"] == pytest.approx(0.7)
    assert record["fallback_to"] == "JT"
    assert record["weight"] == 0.0


def test_rejection_verdict_fires_when_fusion_is_worse_than_the_better_expert():
    # Pure gate: fused risk 1.5x the better single expert, JT is the better one.
    verdict = fusion.rejection_verdict(1.0, 2.0, 1.5)
    assert verdict["accepted"] is False
    assert verdict["rejection_reason"] == fusion.REASON_LOO_RISK
    assert verdict["fallback_to"] == "JT"
    assert verdict["weight"] == 0.0
    assert verdict["risk_ratio"] == pytest.approx(1.5)
    # Mirror case: MAML is the better expert and must be the fallback.
    mirrored = fusion.rejection_verdict(2.0, 1.0, 1.5)
    assert mirrored["fallback_to"] == "MAML"
    assert mirrored["weight"] == 1.0


def test_rejection_verdict_accepts_within_the_risk_tolerance():
    verdict = fusion.rejection_verdict(1.0, 2.0, 1.0)
    assert verdict["accepted"] is True
    assert verdict["rejection_reason"] == fusion.REASON_ACCEPTED
    assert verdict["fallback_to"] is None
    assert verdict["weight"] is None  # the caller keeps its calibrated weight
    assert verdict["risk_ratio"] == pytest.approx(1.0)
    loose = fusion.RejectionPolicy(loo_risk_ratio_max=2.0)
    assert fusion.rejection_verdict(1.0, 2.0, 1.9, policy=loose)["accepted"] is True


def test_rejection_verdict_rejects_non_finite_risk():
    verdict = fusion.rejection_verdict(1.0, float("nan"), 1.5)
    assert verdict["accepted"] is False
    assert verdict["rejection_reason"] == fusion.REASON_NONFINITE
    assert verdict["fallback_to"] == "JT"
    assert verdict["weight"] == 0.0
    assert math.isinf(verdict["risk_ratio"])


def test_risk_ratio_is_one_when_the_best_expert_is_perfect():
    assert fusion.risk_ratio_vs_best_single(0.0, 1.0, 0.0) == pytest.approx(1.0)
    assert fusion.risk_ratio_vs_best_single(0.0, 1.0, 0.5) == float("inf")
    assert math.isinf(fusion.risk_ratio_vs_best_single(1.0, 2.0, float("inf")))


def test_accepted_record_keeps_its_weight():
    designs, labels = _support()
    record = fusion.scaled_calibration(
        _fold_model(), _task(), designs, labels, w0=0.3, scale=0.05,
        policy=fusion.RejectionPolicy(loo_risk_ratio_max=10.0),
    )
    assert record["accepted"] is True
    assert record["rejection_reason"] == fusion.REASON_ACCEPTED
    assert record["fallback_to"] is None
    assert 0.0 <= record["weight"] <= 1.0
    assert fusion.predicted_weight(record) == pytest.approx(record["weight"])


def test_fuse_is_a_convex_combination():
    jt = np.array([0.1, 0.2, 0.3])
    maml = np.array([0.2, 0.4, 0.6])
    assert np.allclose(fusion.fuse(jt, maml, 0.0), jt)
    assert np.allclose(fusion.fuse(jt, maml, 1.0), maml)
    assert np.allclose(fusion.fuse(jt, maml, 0.5), 0.5 * (jt + maml))
    assert np.allclose(fusion.fuse(jt, maml, 2.0), maml)  # clipped
    assert np.allclose(fusion.fuse(jt, maml, -1.0), jt)
    with pytest.raises(fusion.FusionError):
        fusion.fuse(jt, maml[:2], 0.5)


def test_spearman_handles_ties_and_degeneracy():
    assert fusion._spearman([1, 2, 3], [1, 2, 3]) == pytest.approx(1.0)
    assert fusion._spearman([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)
    assert math.isnan(fusion._spearman([1, 1, 1], [1, 2, 3]))
    assert math.isnan(fusion._spearman([1.0], [1.0]))
    # Ties get average ranks: [1, 2, 2, 3] -> [1, 2.5, 2.5, 4].
    assert np.allclose(fusion._average_ranks(np.array([1.0, 2.0, 2.0, 3.0])), [1.0, 2.5, 2.5, 4.0])


def test_cmte1_lambda_base_is_the_historical_reference():
    # CMTE#1 froze lambda_base = 1.0; the new default must come from the scaled grid.
    assert calib1.LAMBDA_BASE == 1.0
    assert contract.LAMBDA_BASE_DEFAULT != calib1.LAMBDA_BASE


def test_rejection_policy_validation():
    with pytest.raises(fusion.FusionError):
        fusion.RejectionPolicy(loo_risk_ratio_max=0.5)
    with pytest.raises(fusion.FusionError):
        fusion.RejectionPolicy(min_loo_points=0)
    with pytest.raises(fusion.FusionError):
        fusion.RejectionPolicy(min_mean_d_squared=-1.0)
    policy = fusion.RejectionPolicy()
    assert policy.to_dict()["min_loo_points"] == contract.REJECTION_K_MIN
    assert fusion.DEFAULT_POLICY.loo_risk_ratio_max == 1.02
