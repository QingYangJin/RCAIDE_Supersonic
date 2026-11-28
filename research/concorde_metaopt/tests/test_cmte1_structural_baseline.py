"""Structural baseline tests (closed form, no physics)."""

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

from research.concorde_metaopt.cmte1 import contract, structural_baseline as sb, tasks as tasks_mod


def _row(design, alpha, twist, cl):
    return {
        "design": dict(design),
        "alpha_deg": float(alpha),
        "fixed_spanwise_twist_deg": float(twist),
        "cl": float(cl),
        "status": "VALID",
    }


def _rows(n=120, seed=3):
    rng = np.random.default_rng(seed)
    designs = tasks_mod.sample_designs(n, seed=seed, method="lhs")
    rows = []
    for index, design in enumerate(designs):
        alpha = float(rng.uniform(*contract.FULL_ALPHA_RANGE))
        twist = float(rng.uniform(*contract.FULL_TWIST_RANGE))
        u = tasks_mod.design_feature(design)
        cl = (
            0.07 * alpha
            + 0.012 * twist
            + 0.30 * u[0]
            - 0.18 * u[1]
            + 0.05 * u[2]
            + 0.02 * u[3]
            + 0.004 * alpha * (u[0] - 0.5)
        )
        rows.append(_row(design, alpha, twist, cl))
    return rows


def test_matrix_shape_and_columns():
    rows = _rows(20)
    matrix = sb.design_matrix_from_rows(rows)
    assert matrix.shape == (20, sb.N_PARAMETERS)
    assert sb.N_PARAMETERS == 15
    assert np.allclose(matrix[:, 0], 1.0)


def test_fit_recovers_a_generated_linear_surface():
    rows = _rows(140)
    baseline = sb.StructuralBaseline().fit(rows)
    assert baseline.fitted
    assert baseline.r2 is not None and baseline.r2 > 0.999
    prediction = baseline.predict_rows(rows)
    target = np.asarray([row["cl"] for row in rows])
    assert float(np.max(np.abs(prediction - target))) < 1e-9
    metadata = baseline.to_dict()
    assert metadata["schema"] == sb.SCHEMA
    assert metadata["n_parameters"] == sb.N_PARAMETERS
    assert len(metadata["coefficients"]) == sb.N_PARAMETERS


def test_alpha_slope_is_per_task_condition_not_a_constant():
    rows = []
    designs = tasks_mod.sample_designs(8, seed=11, method="lhs")
    for index, design in enumerate(designs):
        for alpha in (3.0, 5.0, 7.0):
            for twist in (-1.0, 1.0):
                u = tasks_mod.design_feature(design)
                slope = 0.06 + 0.03 * u[0]
                cl = slope * alpha + 0.01 * twist + 0.2 * u[2]
                rows.append(_row(design, alpha, twist, cl))
    baseline = sb.StructuralBaseline().fit(rows)
    low = baseline.predict([designs[0]], 3.0, 0.0)[0]
    high = baseline.predict([designs[0]], 7.0, 0.0)[0]
    assert high - low > 0.0
    other_low = baseline.predict([designs[1]], 3.0, 0.0)[0]
    other_high = baseline.predict([designs[1]], 7.0, 0.0)[0]
    assert abs((high - low) - (other_high - other_low)) > 1e-6


def test_insufficient_rows_are_rejected():
    rows = _rows(4)
    with pytest.raises(sb.StructuralBaselineError):
        sb.StructuralBaseline().fit(rows)


def test_unfitted_prediction_is_rejected():
    with pytest.raises(sb.StructuralBaselineError):
        sb.StructuralBaseline().predict_rows(_rows(2))


def test_compare_to_arms_reports_error_scales():
    rows = _rows(140)
    baseline = sb.StructuralBaseline().fit(rows)
    metrics = sb.compare_to_arms(baseline, rows)
    assert metrics["n_rows"] == len(rows)
    assert metrics["rmse"] < 1e-9
    assert metrics["mae"] < 1e-9


def test_non_valid_rows_are_ignored_by_fit_and_scoring():
    rows = _rows(140)
    broken = dict(rows[0])
    broken["status"] = "FAILED"
    broken["cl"] = None
    polluted = rows + [broken]
    baseline = sb.StructuralBaseline().fit(polluted)
    assert baseline.n_rows == len(rows)


def test_fit_on_p1_rows_returns_a_serialisable_record():
    rows = _rows(140)
    payload = sb.fit_on_p1_rows(rows)
    assert payload["schema"] == sb.SCHEMA
    assert payload["r2"] > 0.99
    assert isinstance(payload["coefficients"], list)