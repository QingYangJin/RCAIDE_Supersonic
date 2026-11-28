"""Statistics tests: task-level pairing, Holm, bootstrap, anytime area."""

from __future__ import annotations

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import stats


def test_repeats_collapse_inside_a_task_before_pairing():
    rows = [
        {"task_id": "t1", "arm": "A", "best_cl": 1.0},
        {"task_id": "t1", "arm": "A", "best_cl": 3.0},
        {"task_id": "t2", "arm": "A", "best_cl": 5.0},
    ]
    averaged = stats.average_within_task(rows, "best_cl")
    assert averaged == {"t1": 2.0, "t2": 5.0}


def test_paired_difference_is_treatment_minus_control_on_shared_tasks():
    treatment = {"t1": 2.0, "t2": 4.0, "t3": 9.0}
    control = {"t1": 1.0, "t2": 5.0}
    differences = stats.paired_differences(treatment, control)
    assert differences == {"t1": 1.0, "t2": -1.0}
    with pytest.raises(stats.StatsError):
        stats.paired_differences({"a": 1.0}, {"b": 2.0})


def test_paired_summary_counts_signs_and_standard_error():
    summary = stats.paired_summary({"a": 1.0, "b": 2.0, "c": 3.0})
    assert summary["n_tasks"] == 3
    assert summary["mean_difference"] == pytest.approx(2.0)
    assert summary["n_positive"] == 3 and summary["n_negative"] == 0
    assert summary["standard_error"] == pytest.approx(0.5773502691896258)


def test_holm_is_monotone_and_bounded():
    result = stats.holm_adjust([0.01, 0.04, 0.03])
    assert result["adjusted"] == [pytest.approx(0.03), pytest.approx(0.06), pytest.approx(0.06)]
    assert result["rejected_at_0.05"] == [True, False, False]
    with pytest.raises(stats.StatsError):
        stats.holm_adjust([])
    with pytest.raises(stats.StatsError):
        stats.holm_adjust([1.5])


def test_bootstrap_is_reproducible_and_brackets_the_mean():
    differences = {"t%d" % index: float(index - 5) for index in range(11)}
    first = stats.bootstrap_interval(differences, resamples=500, seed=7)
    second = stats.bootstrap_interval(differences, resamples=500, seed=7)
    assert first == second
    assert first["lower"] <= first["mean_difference"] <= first["upper"]
    single = stats.bootstrap_interval({"only": 0.25})
    assert single["lower"] == single["upper"] == 0.25


def test_permutation_test_is_one_for_all_zero_differences():
    p_value = stats.paired_permutation_p_value({"a": 0.0, "b": 0.0}, resamples=200)
    assert p_value == 1.0


def test_compare_arms_pairs_every_arm_against_the_control():
    rows = []
    rng = np.random.default_rng(3)
    for task in ("t1", "t2", "t3", "t4", "t5", "t6"):
        base = float(rng.uniform(0.4, 0.6))
        rows.append({"task_id": task, "arm": "SOBOL", "best_cl": base})
        rows.append({"task_id": task, "arm": "CMTE", "best_cl": base + 0.05})
        rows.append({"task_id": task, "arm": "COND_JT", "best_cl": base + 0.01})
    report = stats.compare_arms(rows, resamples=400)
    assert report["control"] == "SOBOL"
    assert set(report["comparisons"]) == {"CMTE", "COND_JT"}
    assert report["comparisons"]["CMTE"]["mean_difference"] == pytest.approx(0.05)
    assert report["comparisons"]["CMTE"]["n_tasks"] == 6
    assert report["comparisons"]["CMTE"]["bootstrap"]["lower"] > 0.0
    assert all("p_value_holm" in item for item in report["comparisons"].values())


def test_anytime_area_is_a_left_step_integral():
    flat = {"5": 0.5, "8": 0.5, "16": 0.5, "32": 0.5, "64": 0.5}
    assert stats.anytime_area(flat, 64) == pytest.approx(0.5)
    late = {"5": 0.0, "8": 0.0, "16": 0.0, "32": 0.0, "64": 1.0}
    early = {"5": 1.0, "8": 1.0, "16": 1.0, "32": 1.0, "64": 1.0}
    assert stats.anytime_area(early, 64) == pytest.approx(1.0)
    assert stats.anytime_area(late, 64) == pytest.approx(0.0)
    assert stats.anytime_area({"5": None}, 64) is None


def test_paired_metrics_table_reports_both_endpoints():
    rows = [
        {
            "task_id": "t1",
            "arm": "SOBOL",
            "best_cl": 0.4,
            "anytime_best_cl": {"5": 0.3, "8": 0.35, "16": 0.4, "32": 0.4, "64": 0.4},
            "budget": 64,
        },
        {
            "task_id": "t1",
            "arm": "CMTE",
            "best_cl": 0.5,
            "anytime_best_cl": {"5": 0.45, "8": 0.48, "16": 0.5, "32": 0.5, "64": 0.5},
            "budget": 64,
        },
    ]
    table = stats.paired_metrics_table(rows, resamples=100)
    assert table["best_cl"]["comparisons"]["CMTE"]["mean_difference"] == pytest.approx(0.1)
    assert table["anytime_area"]["comparisons"]["CMTE"]["mean_difference"] > 0.0
