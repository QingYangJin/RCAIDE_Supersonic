"""Tests for the CMTE#2 route-A analysis layer."""

from __future__ import annotations

import json
import os

import pytest

from research.concorde_metaopt.cmte2 import analysis, contract

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def _write_trajectory(
    root,
    *,
    task_id,
    arm,
    seed,
    best_cl,
    anytime,
    stage="S3A",
    budget=contract.ROUTE_A_BUDGET,
    history=None,
    predictor=None,
    guided_kind="MODEL_GUIDED_DIVERSE",
):
    payload = {
        "schema": "cmte2.s3a.v1",
        "stage": stage,
        "split": "val",
        "task_id": task_id,
        "arm": arm,
        "seed": int(seed),
        "model_seed": int(seed),
        "budget": int(budget),
        "best_cl": best_cl,
        "anytime_best_cl": {str(key): value for key, value in anytime.items()},
        "history": history or [],
        "initial": {"guided_kind": guided_kind},
        "predictor": predictor,
        "wall_seconds": 1.0,
    }
    directory = os.path.join(root, "trajectories")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "%s__%s__%d.json" % (task_id, arm, int(seed)))
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=1, sort_keys=True)
        handle.write("\n")
    return path


def _history(index, key, cl):
    rows = []
    for position in range(index):
        rows.append({"index": position, "cl": 0.10, "design_key": "filler-%d" % position})
    rows.append({"index": index, "cl": cl, "design_key": key})
    return rows


ANYS = {5: 0.20, 8: 0.22, 16: 0.24, 32: 0.26, 64: 0.30}


@pytest.fixture(scope="module")
def stage_dir():
    root = os.path.join(REPO_ROOT, "_pytmp", "cmte2_analysis_tiny")
    for arm in contract.ROUTE_A_ARMS:
        for task in ("val_01", "val_02"):
            cl = 0.30 if arm == contract.ARM_CMTE else 0.28
            key = "shared" if arm in (contract.ARM_CMTE, contract.ARM_COND_JT) else arm
            for seed in (7, 19):
                predictor = None
                if arm == contract.ARM_CMTE:
                    predictor = {
                        "weight": 0.4,
                        "w0": 0.5,
                        "accepted": True,
                        "rejection_reason": None,
                        "fallback_to": None,
                    }
                _write_trajectory(
                    root,
                    task_id=task,
                    arm=arm,
                    seed=seed,
                    best_cl=cl,
                    anytime=ANYS,
                    history=_history(3, key, cl),
                    predictor=predictor,
                )
    return root


def test_load_trajectories_reads_every_arm(stage_dir):
    rows = analysis.load_trajectories(stage_dir, split_name="val", stage="S3A")
    assert len(rows) == 4 * 2 * 2
    assert {row["arm"] for row in rows} == set(contract.ROUTE_A_ARMS)
    assert {row["seed"] for row in rows} == {7, 19}


def test_load_trajectories_rejects_a_foreign_stage(stage_dir):
    with pytest.raises(analysis.AnalysisError):
        analysis.load_trajectories(stage_dir, split_name="val", stage="S4")


def test_load_trajectories_rejects_a_missing_directory():
    with pytest.raises(analysis.AnalysisError):
        analysis.load_trajectories(
            os.path.join(REPO_ROOT, "_pytmp", "cmte2_analysis_absent"), split_name="val"
        )


def test_anytime_area_matches_the_pre_registered_checkpoints(stage_dir):
    rows = analysis.add_anytime_area(
        analysis.load_trajectories(stage_dir, split_name="val", stage="S3A")
    )
    for row in rows:
        assert row["anytime_area"] is not None
    # Step-function integral over the pre-registered checkpoints, normalised by
    # the horizon: 3*0.20 + 8*0.22 + 16*0.24 + 32*0.26, divided by 64 - 5.
    expected = (3 * 0.20 + 8 * 0.22 + 16 * 0.24 + 32 * 0.26) / (64 - 5)
    assert rows[0]["anytime_area"] == pytest.approx(expected, abs=1e-12)


def test_task_level_table_averages_repeats_inside_a_task(stage_dir):
    rows = analysis.add_anytime_area(
        analysis.load_trajectories(stage_dir, split_name="val", stage="S3A")
    )
    table = analysis.task_level_table(rows)
    assert len(table) == 2 * 4
    cmte = [row for row in table if row["arm"] == contract.ARM_CMTE]
    assert all(row["n_repeats"] == 2 for row in cmte)
    assert all(row["best_cl_mean"] == pytest.approx(0.30) for row in cmte)
    assert all(row["weight_mean"] == pytest.approx(0.4) for row in cmte)


def test_primary_contrasts_report_cmte_minus_jt_and_maml(stage_dir):
    rows = analysis.add_anytime_area(
        analysis.load_trajectories(stage_dir, split_name="val", stage="S3A")
    )
    table = analysis.task_level_table(rows)
    payload = analysis.primary_contrasts(table, value_key="best_cl", resamples=200)
    assert payload["reference"] == contract.ARM_CMTE
    assert sorted(payload["comparisons"]) == [contract.ARM_COND_JT, contract.ARM_COND_MAML]
    for entry in payload["comparisons"].values():
        assert entry["mean_difference"] == pytest.approx(0.02)
        assert entry["n_positive"] == 2
        assert "p_value_holm" in entry


def test_paired_endpoint_uses_sobol_as_the_descriptive_anchor(stage_dir):
    rows = analysis.add_anytime_area(
        analysis.load_trajectories(stage_dir, split_name="val", stage="S3A")
    )
    table = analysis.task_level_table(rows)
    payload = analysis.paired_endpoint(table, value_key="anytime_area", resamples=200)
    assert payload["control"] == contract.ARM_SOBOL
    assert payload["n_tasks"] == 2
    assert contract.ARM_CMTE in payload["comparisons"]


def test_provenance_separates_shared_initialisation_from_search(stage_dir):
    rows = analysis.load_trajectories(stage_dir, split_name="val", stage="S3A")
    payload = analysis.provenance(rows)
    assert payload["n_trajectories"] == 16
    assert payload["best_in_initial"] == 16
    assert payload["best_in_search"] == 0
    assert payload["initial_fraction"] == pytest.approx(1.0)
    agreement = payload["best_design_agreement_with_control"]
    # In this fixture only the learned arms share a key; Sobol keeps its own.
    assert agreement[contract.ARM_COND_JT]["same_as_control"] == 0
    assert agreement[contract.ARM_COND_JT]["n_paired_tasks"] == 2


def test_provenance_detects_a_design_found_by_the_search(stage_dir):
    root = os.path.join(REPO_ROOT, "_pytmp", "cmte2_analysis_search")
    _write_trajectory(
        root,
        task_id="val_01",
        arm=contract.ARM_CMTE,
        seed=7,
        best_cl=0.30,
        anytime=ANYS,
        history=_history(contract.INIT_POINTS + 2, "search-key", 0.30),
    )
    rows = analysis.load_trajectories(root, split_name="val", arms=[contract.ARM_CMTE])
    payload = analysis.provenance(rows)
    assert payload["best_in_search"] == 1
    assert payload["initial_fraction"] == pytest.approx(0.0)


def test_weight_diagnostics_counts_the_deployed_weights(stage_dir):
    rows = analysis.load_trajectories(stage_dir, split_name="val", stage="S3A")
    payload = analysis.weight_diagnostics(rows)
    assert payload["n"] == 4
    assert payload["mean"] == pytest.approx(0.4)
    assert payload["n_zero_weight"] == 0


def test_per_arm_means_covers_every_arm(stage_dir):
    rows = analysis.add_anytime_area(
        analysis.load_trajectories(stage_dir, split_name="val", stage="S3A")
    )
    means = analysis.per_arm_means(analysis.task_level_table(rows))
    assert set(means) == set(contract.ROUTE_A_ARMS)
    assert means[contract.ARM_CMTE]["best_cl_mean"] == pytest.approx(0.30)
    assert means[contract.ARM_COND_JT]["best_cl_mean"] == pytest.approx(0.28)


def test_analyse_route_a_assembles_the_payload(stage_dir):
    payload = analysis.analyse_route_a(
        stage_dir, stage="S3A", split_name="val", resamples=200
    )
    assert payload["schema"] == analysis.SCHEMA
    assert payload["n_trajectories"] == 16
    assert payload["budget"] == contract.ROUTE_A_BUDGET
    assert payload["checkpoints"] == list(contract.ROUTE_A_CHECKPOINTS)
    assert set(payload["primary_contrasts"]) == {"best_cl", "anytime_area"}


def test_analyse_route_a_refuses_mixed_budgets(stage_dir):
    root = os.path.join(REPO_ROOT, "_pytmp", "cmte2_analysis_mixed")
    _write_trajectory(root, task_id="val_01", arm=contract.ARM_CMTE, seed=7, best_cl=0.3, anytime=ANYS)
    _write_trajectory(
        root, task_id="val_02", arm=contract.ARM_CMTE, seed=7, best_cl=0.3, anytime=ANYS, budget=96
    )
    with pytest.raises(analysis.AnalysisError):
        analysis.load_trajectories(root, split_name="val")


def test_write_analysis_round_trips(stage_dir):
    payload = analysis.analyse_route_a(stage_dir, stage="S3A", split_name="val", resamples=200)
    path = os.path.join(REPO_ROOT, "_pytmp", "cmte2_analysis_out", "s3a_analysis.json")
    digest = analysis.write_analysis(payload, path)
    assert len(digest) == 64
    with open(path, encoding="utf-8") as handle:
        again = json.load(handle)
    assert again["stage"] == "S3A"