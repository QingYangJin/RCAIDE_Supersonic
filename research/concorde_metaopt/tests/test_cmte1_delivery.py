"""Tests for the section-11 delivery exports (all recomputed, no aero budget)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

import pytest

from research.concorde_metaopt.cmte1 import contract, delivery, gate


@pytest.fixture()
def scratch():
    path = tempfile.mkdtemp(prefix="cmte1_delivery_")
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _write(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)


def _design(i=1):
    return {"aspect_ratio": 1.83, "sweep_1": 67.0, "span_location_2": 0.480469 + 0.001 * i, "chord_ratio_2": 0.408284}


def _trajectory(task_id, arm, seed, values, *, budget=None):
    history = []
    for index, value in enumerate(values):
        history.append(
            {
                "index": index,
                "design": _design(index),
                "design_key": "k%d" % (index,),
                "status": "VALID" if value is not None else "EVALUATION_FAILED",
                "cl": value,
                "objective": None if value is None else -float(value),
                "alpha_deg": 5.0,
                "fixed_spanwise_twist_deg": 0.0,
                "cached": True,
            }
        )
    valid = [value for value in values if value is not None]
    return {
        "anytime_best_cl": {},
        "arm": arm,
        "best_cl": max(valid) if valid else None,
        "budget": len(values) if budget is None else budget,
        "history": history,
        "initial": {"arm": arm, "guided_kind": "MODEL_GUIDED_DIVERSE", "learning": True, "task_id": task_id},
        "predictor": {
            "weight": 0.32,
            "w0": 0.32,
            "calibration": {"fallback_reason": "LOO_SHRINKAGE", "effective_support_k": 5},
            "gate_feature_names": list(gate.GATE_FEATURE_NAMES),
            "gate_features": [0.5, 0.5, 0.1, 0.6, 0.9, 1e-5, 2e-4, 1e-4, 5.0],
        },
        "schema": "cmte1.route_a_trajectory.v1",
        "search_status": "SEARCH_COMPLETE",
        "seed": seed,
        "split": "test",
        "stage": "P4",
        "task_id": task_id,
        "termination_reason": "MAX_DESIGN_EVALUATIONS",
        "wall_seconds": 2.5,
    }


def _p4_fixture(root):
    for task_id in ("tst_01", "tst_02"):
        _write(os.path.join(root, "p4", "trajectories", "%s__SOBOL__7.json" % (task_id,)), _trajectory(task_id, "SOBOL", 7, [0.1, 0.2, 0.25, 0.3]));
        _write(os.path.join(root, "p4", "trajectories", "%s__CMTE__7.json" % (task_id,)), _trajectory(task_id, "CMTE", 7, [0.1, 0.31, 0.29, 0.35]));


def test_running_best_and_first_hit_and_percentile():
    assert delivery._running_best([0.1, None, 0.3, 0.2]) == pytest.approx([0.1, 0.1, 0.3, 0.3])
    assert delivery._running_best([None, 0.5]) == pytest.approx([float("nan"), 0.5], nan_ok=True)
    assert delivery._first_hit([0.1, 0.2, 0.3], 0.25) == 2
    assert delivery._first_hit([0.1], 0.9) is None
    assert delivery._percentile([1.0, 2.0, 3.0], 0.5) == pytest.approx(2.0)


def test_cost_to_target_reports_censoring_not_fake_costs(scratch):
    _p4_fixture(scratch)
    out = os.path.join(scratch, "out");
    result = delivery.cost_to_target(scratch, out)
    payload = json.load(open(result["json"], encoding="utf-8"))
    assert payload["stage"] == "COST_TO_TARGET"
    assert set(payload["targets"]) == {"tst_01", "tst_02"}
    cmte = payload["per_arm"]["CMTE"][delivery.TARGET_SOBOL]
    assert cmte["n_reached"] == 2 and cmte["n_censored"] == 0
    assert cmte["median_evaluations"] == pytest.approx(2.0)
    assert os.path.exists(result["figure"])

def test_cost_to_target_rejects_missing_control(scratch):
    _write(os.path.join(scratch, "p4", "trajectories", "tst_01__CMTE__7.json"), _trajectory("tst_01", "CMTE", 7, [0.1, 0.2]));
    with pytest.raises(delivery.DeliveryError):
        delivery.cost_to_target(scratch, os.path.join(scratch, "out"))


def test_error_complementarity_reads_oof_block(scratch):
    m1 = os.path.join(scratch, "m1");
    _write(
        os.path.join(m1, "m1_report.json"),
        {
            "oof": {
                "by_support_k": {
                    "5": {
                        "task_errors": {
                            "src_01": {"jt": 1e-6, "maml": 4e-4, "fused": 2e-5},
                            "src_02": {"jt": 2e-6, "maml": 1e-4, "fused": 3e-5},
                        }
                    }
                }
            }
        },
    )
    result = delivery.export_error_complementarity(m1, os.path.join(scratch, "out"))
    assert result["summary"]["jt_wins"] == 2
    assert result["summary"]["maml_wins"] == 0
    assert result["summary"]["n_tasks_where_fused_beats_both"] == 0
    assert result["summary"]["geometric_mean_error_ratio_maml_over_jt"] > 50.0


def test_error_complementarity_requires_support_block(scratch):
    m1 = os.path.join(scratch, "m1");
    _write(os.path.join(m1, "m1_report.json"), {"oof": {"by_support_k": {}}})
    with pytest.raises(delivery.DeliveryError):
        delivery.export_error_complementarity(m1, os.path.join(scratch, "out"))


def test_gate_landscape_collects_weights(scratch):
    _p4_fixture(scratch)
    result = delivery.export_gate_landscape(scratch, os.path.join(scratch, "out"))
    assert result["summary"]["n_trajectories"] == 2
    assert result["summary"]["weight_median"] == pytest.approx(0.32)
    assert result["summary"]["n_fallback"] == {"LOO_SHRINKAGE": 2}
    assert os.path.exists(result["figure"])


def test_ranking_consistency_mean_rank(scratch):
    _p4_fixture(scratch)
    result = delivery.export_ranking_consistency(scratch, os.path.join(scratch, "out"))
    assert result["mean_rank"]["CMTE"] == pytest.approx(1.0)
    assert result["mean_rank"]["SOBOL"] == pytest.approx(2.0)
    assert result["lattice_resolution"]["available"] is False


def test_ranking_consistency_sees_lattice_change(scratch):
    for index, arm in enumerate(contract.ROUTE_A_ARMS):
        _write(
            os.path.join(scratch, "p4", "trajectories", "tst_01__%s__7.json" % (arm,)),
            _trajectory("tst_01", arm, 7, [0.10 + 0.01 * index, 0.12 + 0.01 * index]),
        )
    task = {
        arm: {"cl_by_lattice": {"20x10": 0.2 + 0.01 * index, "28x14": 0.21 + 0.01 * index}, "deterministic": True}
        for index, arm in enumerate(contract.ROUTE_A_ARMS)
    }
    _write(os.path.join(scratch, "p7", "tasks", "tst_01.json"), task)
    result = delivery.export_ranking_consistency(scratch, os.path.join(scratch, "out"))
    lattice = result["lattice_resolution"]
    assert lattice["available"] is True
    assert lattice["n_tasks"] == 1
    assert lattice["n_same_order"] == 1
    assert lattice["mean_delta_cl"] == pytest.approx(0.01)


def test_export_costs_builds_actual_and_equivalent(scratch):
    _write(
        os.path.join(scratch, "ledger", "ledger_summary.json"),
        {"total_charged": 1000, "counters": {"cache_hits": 400, "fresh_solver_evaluations": 600}, "per_stage_charged": {"P1": 1000}},
    )
    rows = [{"cached": False, "wall_seconds": 0.2}, {"cached": False, "wall_seconds": 0.4}, {"cached": True, "wall_seconds": 0.0}]
    os.makedirs(os.path.join(scratch, "p1", "tasks"), exist_ok=True)
    with open(os.path.join(scratch, "p1", "tasks", "src_01.jsonl"), "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    result = delivery.export_costs(scratch, os.path.join(scratch, "out"), offline_steps=[{"step": "training", "seconds": 2.5}])
    assert result["actual"]["charged_evaluations"] == 1000
    assert result["actual"]["cache_hits"] == 400
    assert result["actual"]["per_evaluation_median_seconds"] == pytest.approx(0.3)
    assert result["equivalent"]["cache_avoided_seconds"] == pytest.approx(120.0)
    assert result["equivalent"]["no_reuse_seconds"] == pytest.approx(300.0)


def test_pin_geometry_links_leaves_unresolved_null(scratch):
    _write(
        os.path.join(scratch, "geometry", "geometry_index.json"),
        {"entries": [{"basename": "tst_01__sobol", "path": "results/cmte1/geometry/tst_01/tst_01__sobol.vsp3"}]},
    )
    result = delivery.pin_geometry_links(scratch, repo_root=scratch)
    payload = json.load(open(os.path.join(scratch, "geometry", "geometry_index.json"), encoding="utf-8"))
    assert payload["entries"][0]["commit_sha"] is None
    assert payload["entries"][0]["source_url"] is None
    assert result["n_unpinned"] == 1


def test_run_delivery_rejects_unknown_step(scratch):
    with pytest.raises(delivery.DeliveryError):
        delivery.run_delivery(scratch, os.path.join(scratch, "out"), steps=("nope",))


