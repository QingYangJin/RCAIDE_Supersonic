"""Tests for the route-A diagnostics CLI helper.

This module deliberately avoids pytest's tmp_path factory: on this host the
per-user pytest temp root inherits an unreadable ACL from an earlier run, and
the factory's scandir of that root raises PermissionError before any test body
runs.  The helper only needs a scratch directory, so each test makes one with
tempfile.mkdtemp under the repository temp root and removes it afterwards.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile

import pytest

from research.concorde_metaopt.cmte1 import contract

analyse = pytest.importorskip("research.concorde_metaopt.cmte1.scripts.analyse_route_a")


@pytest.fixture()
def scratch():
    path = tempfile.mkdtemp(prefix="cmte1_analyse_")
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _trajectory(task_id, arm, seed, cl_values, keys):
    history = []
    for index, (cl, key) in enumerate(zip(cl_values, keys)):
        history.append(
            {
                "index": index,
                "cl": cl,
                "design_key": key,
                "status": "VALID",
            }
        )
    return {
        "schema": "cmte1.stages.v1",
        "stage": "P4",
        "split": "test",
        "task_id": task_id,
        "arm": arm,
        "seed": seed,
        "budget": len(history),
        "best_cl": max(cl_values),
        "anytime_best_cl": {"1": max(cl_values[:1]), str(len(history)): max(cl_values)},
        "history": history,
        "wall_seconds": 1.0,
    }


def test_best_index_prefers_initial_when_shared_point_wins(scratch):
    path = os.path.join(scratch, "t.json")
    values = [0.5] + [0.1] * (contract.INIT_BUDGET_POINTS - 1) + [0.2] * 5
    keys = ["k%d" % i for i in range(len(values))]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(_trajectory("tst_01", "CMTE", 7, values, keys), handle)
    index, key = analyse._best_index(path)
    assert index == 0
    assert key == "k0"


def test_best_index_falls_into_search_segment(scratch):
    path = os.path.join(scratch, "t.json")
    values = [0.1] * contract.INIT_BUDGET_POINTS + [0.9, 0.2]
    keys = ["k%d" % i for i in range(len(values))]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(_trajectory("tst_01", "CMTE", 7, values, keys), handle)
    index, key = analyse._best_index(path)
    assert index == contract.INIT_BUDGET_POINTS
    assert key == "k%d" % contract.INIT_BUDGET_POINTS


def test_best_index_tolerates_empty_history(scratch):
    path = os.path.join(scratch, "t.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"history": []}, handle)
    assert analyse._best_index(path) == (None, None)


def test_main_writes_analysis_artifact(scratch, monkeypatch):
    payload = {
        "schema": "cmte1.route_a_analysis.v1",
        "stage": "P4",
        "split": "test",
        "n_trajectories": 2,
        "n_tasks": 1,
        "budget": [64],
        "arms": ["CMTE", "SOBOL"],
        "per_arm": {
            "CMTE": {"n_tasks": 1, "best_cl_mean": 0.3, "anytime_area_mean": 0.2},
            "SOBOL": {"n_tasks": 1, "best_cl_mean": 0.2, "anytime_area_mean": 0.1},
        },
        "paired_vs_sobol": {},
        "by_stratum": {},
        "best_index_provenance": {"CMTE": {"initial": 1}, "SOBOL": {"search": 1}},
        "best_index_histogram": {"0": 1},
        "best_design_agreement_with_sobol": {"CMTE": {"same_as_control": 0, "n_paired_tasks": 1}},
    }
    monkeypatch.setattr(analyse, "analyse", lambda stage, split_name: payload)
    monkeypatch.setattr(analyse, "RESULTS", scratch)
    path = analyse.main(["analyse_route_a.py", "P4", "test"])
    assert os.path.exists(path)
    with open(path, "r", encoding="utf-8") as handle:
        written = json.load(handle)
    assert written["schema"] == "cmte1.route_a_analysis.v1"
    assert written["best_design_agreement_with_sobol"]["CMTE"]["n_paired_tasks"] == 1
