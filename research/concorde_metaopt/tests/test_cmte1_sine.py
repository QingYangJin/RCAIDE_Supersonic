"""Sine reproduction: the CMTE pieces must work on the paper's toy family."""
from __future__ import annotations

import math

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import contract, gate as gate_mod, sine as sine_mod


def test_sine_family_is_deterministic_and_in_range():
    first = sine_mod.build_sine_family(6, seed=123)
    second = sine_mod.build_sine_family(6, seed=123)
    assert [t.task_id for t in first] == [t.task_id for t in second]
    for left, right in zip(first, second):
        assert left.amplitude == pytest.approx(right.amplitude)
        assert left.omega == pytest.approx(right.omega)
        assert left.phase == pytest.approx(right.phase)
        assert sine_mod.AMPLITUDE_RANGE[0] <= left.amplitude <= sine_mod.AMPLITUDE_RANGE[1]
        assert sine_mod.OMEGA_RANGE[0] <= left.omega <= sine_mod.OMEGA_RANGE[1]
        assert sine_mod.PHASE_RANGE[0] <= left.phase <= sine_mod.PHASE_RANGE[1]


def test_sine_task_target_matches_formula():
    task = sine_mod.SineTask("toy", amplitude=2.0, omega=1.5, phase=0.25)
    x = np.array([-1.0, 0.0, 1.0])
    expected = 2.0 * np.sin(1.5 * x + 0.25)
    assert np.allclose(task.target(x), expected)
    condition = task.condition
    assert 0.0 <= condition[0] <= 1.0
    assert 0.0 <= condition[1] <= 1.0


def test_sine_reproduction_runs_and_reports_every_regime():
    result = sine_mod.reproduce(
        n_source=6,
        n_eval=3,
        support_k=5,
        query_k=12,
        steps=60,
        seed=20261129,
    )
    assert result["schema"] == sine_mod.SCHEMA
    regimes = result["regimes"]
    assert set(regimes) == {"in_domain", "near_offset", "far_offset"}
    for name, block in regimes.items():
        assert block["n_tasks"] == 3
        for key in ("jt_mse", "maml_mse", "fused_mse", "mean_weight"):
            assert math.isfinite(block[key])
        assert 0.0 <= block["mean_weight"] <= 1.0
        # fused is a convex combination, so it can never be worse than both parents
        assert block["fused_mse"] <= max(block["jt_mse"], block["maml_mse"]) + 1e-9


def test_sine_offset_really_moves_the_query_domain():
    """The offset regimes must shift the query inputs, not just relabel them."""
    tasks = sine_mod.build_sine_family(4, seed=20261129)
    zero = sine_mod._episodes_for(
        tasks, support_k=5, query_k=12, rng=np.random.default_rng(7), offset=0.0
    )
    far = sine_mod._episodes_for(
        tasks, support_k=5, query_k=12, rng=np.random.default_rng(7), offset=3.0
    )
    base_mean = float(np.mean(np.concatenate([e.query_features[:, 0] for e in zero])))
    far_mean = float(np.mean(np.concatenate([e.query_features[:, 0] for e in far])))
    assert far_mean - base_mean == pytest.approx(3.0, abs=1e-9)
    # support sets stay in the shared source range: only the query side is shifted
    for left, right in zip(zero, far):
        assert np.allclose(left.support_features, right.support_features)


def test_sine_gate_features_are_label_free():
    result = sine_mod.reproduce(
        n_source=6,
        n_eval=3,
        support_k=5,
        query_k=12,
        steps=60,
        seed=20261129,
    )
    assert result["gate_feature_names"] == list(gate_mod.GATE_FEATURE_NAMES)
    # the sine path must still respect the contract that gate inputs never carry labels
    assert "target" not in " ".join(result["gate_feature_names"]).lower()
    assert "label" not in " ".join(result["gate_feature_names"]).lower()
