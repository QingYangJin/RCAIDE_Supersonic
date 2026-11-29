"""Tests for the CMTE1 reporting layer."""

from __future__ import annotations

import json
import os
import shutil

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import report
from research.concorde_metaopt.cmte1 import stats as stats_mod

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "_pytmp",
    "cmte1_tests",
)
_COUNTER = [0]


def _fresh_dir(tag):
    _COUNTER[0] += 1
    path = os.path.join(_TMP_ROOT, "report_%s_%03d" % (tag, _COUNTER[0]))
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def _write_trajectories(root, tasks, arms, seeds, *, scale):
    directory = os.path.join(root, "trajectories")
    os.makedirs(directory, exist_ok=True)
    for task in tasks:
        for arm_index, arm in enumerate(arms):
            for seed in seeds:
                base = 0.20 + 0.01 * arm_index + 0.001 * seed
                anytime = {str(point): base + 0.001 * point for point in contract.ROUTE_A_CHECKPOINTS}
                payload = {
                    "task_id": task.task_id,
                    "arm": arm,
                    "seed": int(seed),
                    "budget": contract.ROUTE_A_BUDGET,
                    "best_cl": float(anytime[str(contract.ROUTE_A_BUDGET)]),
                    "anytime_best_cl": {key: float(value) for key, value in anytime.items()},
                    "n_valid": contract.ROUTE_A_BUDGET,
                    "n_failed": 0,
                    "initial_guided_kind": "MODEL_GUIDED_DIVERSE",
                }
                path = os.path.join(directory, "%s__%s__%d.json" % (task.task_id, arm, seed))
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle)
    return root


def _split():
    from research.concorde_metaopt.cmte1 import tasks as task_mod

    return task_mod.build_split(seed=20261129)


def test_task_level_table_averages_seeds_inside_a_task():
    split = _split()
    tasks = list(split["test"])[:4]
    root = _write_trajectories(_fresh_dir("load"), tasks, contract.ROUTE_A_ARMS[:2], (7, 19), scale=1.0)
    rows = report.load_trajectories(root, split_name="test", arms=contract.ROUTE_A_ARMS[:2])
    assert len(rows) == len(tasks) * 2 * 2
    table = report.task_level_table(rows)
    assert len(table) == len(tasks) * 2
    first = [row for row in table if row["arm"] == contract.ROUTE_A_ARMS[0]][0]
    assert first["n_seeds"] == 2
    expected = np.mean([0.20 + 0.001 * 7 + 0.001 * 64, 0.20 + 0.001 * 19 + 0.001 * 64])
    assert abs(first["best_cl_mean"] - float(expected)) <= 1e-9


def test_load_trajectories_refuses_an_empty_directory():
    directory = _fresh_dir("empty")
    with pytest.raises(report.ReportError):
        report.load_trajectories(directory, split_name="test")


def test_add_anytime_area_matches_the_step_integral():
    rows = [
        {
            "task_id": "t1",
            "arm": "CMTE",
            "budget": contract.ROUTE_A_BUDGET,
            "anytime": {str(point): 0.1 for point in contract.ROUTE_A_CHECKPOINTS},
        }
    ]
    enriched = report.add_anytime_area(rows)
    assert abs(enriched[0]["anytime_area"] - 0.1) <= 1e-12


def test_write_csv_is_utf8_and_deterministic(tmp_path=None):
    directory = _fresh_dir("csv")
    path = os.path.join(directory, "table.csv")
    rows = [{"task_id": "tst_01", "arm": "CMTE", "best_cl_mean": 0.31}]
    report.write_csv(path, rows, ["task_id", "arm", "best_cl_mean"])
    with open(path, "rb") as handle:
        head = handle.read(3)
    assert head == b"\xef\xbb\xbf"
    with open(path, "r", encoding="utf-8-sig") as handle:
        text = handle.read()
    assert "tst_01" in text and "CMTE" in text


def test_paired_report_covers_every_arm_against_the_control():
    split = _split()
    tasks = list(split["test"])[:6]
    root = _write_trajectories(_fresh_dir("paired"), tasks, contract.ROUTE_A_ARMS[:3], (7,), scale=1.0)
    rows = report.add_anytime_area(
        report.load_trajectories(root, split_name="test", arms=contract.ROUTE_A_ARMS[:3])
    )
    table = report.task_level_table(rows)
    comparison = report.paired_report(table, resamples=200)
    assert set(comparison) == {"schema", "best_cl", "anytime_area"}
    best = comparison["best_cl"]
    assert best["control"] == contract.ARM_SOBOL
    assert set(best["comparisons"]) == set(contract.ROUTE_A_ARMS[1:3])
    for arm, entry in best["comparisons"].items():
        assert entry["n_tasks"] == len(tasks)
        assert "bootstrap" in entry and "p_value_holm" in entry


def test_build_report_writes_figures_and_tables():
    split = _split()
    tasks = list(split["test"])[:4]
    results = _fresh_dir("build")
    p4 = _write_trajectories(os.path.join(results, "p4"), tasks, contract.ROUTE_A_ARMS[:3], (7, 19), scale=1.0)
    assert os.path.isdir(os.path.join(p4, "trajectories"))
    output = os.path.join(results, "report")
    built = report.build_report(results_root=results, output_dir=output)
    assert built["stages"]["P4"]["n_task_arm_rows"] == len(tasks) * 3
    assert set(built["missing"]) >= {"P5", "P6", "P7"}
    for path in built["files"]:
        assert os.path.exists(path), path
    assert os.path.exists(os.path.join(output, "report.json"))
    assert any(path.endswith("fig_p4_best_cl.png") for path in built["files"])


def test_build_report_reports_missing_stages_instead_of_faking_them():
    results = _fresh_dir("bare")
    output = os.path.join(results, "report")
    built = report.build_report(results_root=results, output_dir=output)
    assert built["files"] == []
    assert set(built["missing"]) == {
        "P3",
        "P4",
        "P5",
        "P6",
        "P7",
        "KSHOT",
        "R",
        "GEOMETRY",
        "P2_EVAL",
        "ROUTE_A_PROVENANCE",
        "FACTOR_ANALYSIS",
        "DELIVERY",
    }
    assert built["stages"] == {}


def _write_route_a_analysis(output_dir, stage, *, shared, searched):
    """Write a route-A provenance artefact in the shape analyse_route_a.py emits."""
    arms = ["CMTE", "COND_JT", "SOBOL"]
    total = shared + searched
    provenance = {
        "CMTE": {"initial": shared, "search": searched},
        "COND_JT": {"initial": shared, "search": searched},
        "SOBOL": {"initial": 0, "search": total},
    }
    payload = {
        "schema": "cmte1.route_a_analysis.v1",
        "stage": stage,
        "split": "test" if stage == "P4" else "val",
        "n_trajectories": len(arms) * total,
        "n_tasks": total,
        "budget": [contract.ROUTE_A_BUDGET],
        "arms": arms,
        "per_arm": {
            arm: {"n_tasks": total, "best_cl_mean": 0.28, "anytime_area_mean": 0.27}
            for arm in arms
        },
        "paired_vs_sobol": {},
        "by_stratum": {},
        "best_index_provenance": provenance,
        "best_index_histogram": {},
        "best_design_agreement_with_sobol": {
            arm: {"same_as_control": 0, "n_paired_tasks": total}
            for arm in ("CMTE", "COND_JT")
        },
    }
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, "%s_route_a_analysis.json" % stage.lower())
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    return path


def test_route_a_provenance_table_splits_initial_and_search():
    analysis = {
        "best_index_provenance": {
            "CMTE": {"initial": 3, "search": 1},
            "COND_JT": {"initial": 4},
            "SOBOL": {"search": 4},
        },
        "per_arm": {"CMTE": {"best_cl_mean": 0.30, "anytime_area_mean": 0.29}},
        "best_design_agreement_with_sobol": {
            "CMTE": {"same_as_control": 1, "n_paired_tasks": 4}
        },
    }
    rows = report.route_a_provenance_table(analysis, stage="P3")
    by_arm = {row["arm"]: row for row in rows}
    assert by_arm["CMTE"]["n_trajectories"] == 4
    assert by_arm["CMTE"]["best_in_initial"] == 3
    assert by_arm["CMTE"]["initial_fraction"] == 0.75
    assert by_arm["CMTE"]["best_cl_mean"] == 0.30
    assert by_arm["CMTE"]["same_best_design_as_control"] == 1
    assert by_arm["SOBOL"]["initial_fraction"] == 0.0
    assert by_arm["COND_JT"]["best_in_search"] == 0


def test_build_report_consumes_route_a_provenance():
    split = _split()
    tasks = list(split["test"])[:4]
    results = _fresh_dir("routea")
    _write_trajectories(
        os.path.join(results, "p4"), tasks, contract.ROUTE_A_ARMS[:2], (7,), scale=1.0
    )
    output = os.path.join(results, "report")
    _write_route_a_analysis(output, "P4", shared=3, searched=1)
    built = report.build_report(results_root=results, output_dir=output)
    section = built["stages"]["ROUTE_A_PROVENANCE"]["P4"]
    assert section["n_trajectories"] == 12
    assert section["best_in_initial"] == 6
    assert section["shared_init_points"] == contract.INIT_BUDGET_POINTS
    assert section["initial_fraction"] == 0.5
    assert "P3" not in built["stages"]["ROUTE_A_PROVENANCE"]
    assert "ROUTE_A_PROVENANCE" not in built["missing"]
    assert any(path.endswith("route_a_provenance.csv") for path in built["files"])
    assert any(path.endswith("fig_p4_provenance.png") for path in built["files"])
