"""Zero-aerodynamics tests for the CMTE#2 split (24 NEW test conditions).

Issue #18 section 1 allows exactly one thing to change about the task set: the
confirmatory test conditions, because the CMTE#1 ones were already unblinded.
These tests pin the reuse of source/val, the newness of test, and the stratum
definition, so a silent re-blinding cannot slip through.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import tasks as task1
from research.concorde_metaopt.cmte2 import contract, split


@pytest.fixture(scope="module")
def built():
    return split.build_split()


@pytest.fixture(scope="module")
def report():
    return split.validate_split()


def test_split_module_stays_dependency_light():
    """The split module itself must stay torch/RCAIDE free (fresh interpreter)."""
    assert split.SCHEMA == "cmte2.split.v1"
    assert split.SPLIT_VERSION == "1.0.0"
    probe = (
        "import sys\n"
        "import research.concorde_metaopt.cmte2.split as split\n"
        "bad = [name for name in ('RCAIDE', 'openvsp', 'torch') if name in sys.modules]\n"
        "print(','.join(bad))\n"
        "raise SystemExit(1 if bad else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], cwd=REPO_ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_source_and_val_are_the_cmte1_tasks_verbatim(built):
    previous = task1.build_split(seed=contract.CMTE1_SPLIT_SEED)
    for name in ("source", "val"):
        assert [t.task_id for t in built[name]] == [t.task_id for t in previous[name]]
        for new_task, old_task in zip(built[name], previous[name]):
            assert new_task.alpha_deg == old_task.alpha_deg
            assert new_task.fixed_spanwise_twist_deg == old_task.fixed_spanwise_twist_deg
            assert new_task.stratum == old_task.stratum


def test_test_tasks_are_new_ids_and_new_conditions(built):
    previous = task1.build_split(seed=contract.CMTE1_SPLIT_SEED)
    old_ids = {t.task_id for t in previous["test"]}
    new_ids = {t.task_id for t in built["test"]}
    assert not (old_ids & new_ids)
    assert all(task_id.startswith("tst2_") for task_id in new_ids)
    old_conditions = {
        (round(t.alpha_deg, 9), round(t.fixed_spanwise_twist_deg, 9)) for t in previous["test"]
    }
    new_conditions = {
        (round(t.alpha_deg, 9), round(t.fixed_spanwise_twist_deg, 9)) for t in built["test"]
    }
    assert not (old_conditions & new_conditions)


def test_strata_keep_the_cmte1_definition(built):
    strata = [t.stratum for t in built["test"]]
    assert strata.count("in_domain") == contract.N_TEST_STRATA
    assert strata.count("near_offset") == contract.N_TEST_STRATA
    assert strata.count("far_offset") == contract.N_TEST_STRATA
    # the bands are contiguous slices of the offset-sorted order
    assert strata[:8] == ["in_domain"] * 8
    assert strata[8:16] == ["near_offset"] * 8
    assert strata[16:] == ["far_offset"] * 8


def test_offset_order_is_ascending(built):
    scores = [
        task1._offset_score(t.alpha_deg, t.fixed_spanwise_twist_deg) for t in built["test"]
    ]
    assert scores == sorted(scores)


def test_report_counts_and_unique_conditions(report):
    assert report["schema"] == "cmte2.split.v1"
    assert report["campaign_id"] == "CMTE2"
    assert report["seed"] == contract.CMTE2_SPLIT_SEED
    assert report["n_source"] == 32
    assert report["n_val"] == 8
    assert report["n_test"] == 24
    assert report["stratum_counts"] == {"in_domain": 8, "near_offset": 8, "far_offset": 8}
    assert report["unique_test_conditions"] == 24
    assert report["old_test_conditions_reused"] == 0


def test_separation_from_every_existing_task_set_exceeds_the_floor(report):
    floor = report["min_condition_separation_floor"]
    assert floor == pytest.approx(contract.MIN_CONDITION_SEPARATION)
    assert report["worst_new_pairwise_separation"] >= floor
    assert report["separation_vs_old_test"] >= floor
    assert report["separation_vs_source"] >= floor
    assert report["separation_vs_val"] >= floor


def test_in_domain_band_is_actually_near_the_source_box(report):
    # CMTE#1 itself had 7 of 8 strictly inside; the same slack is allowed here.
    assert report["n_in_domain_band_inside_source_box"] >= contract.N_TEST_STRATA - 1
    assert report["n_test_inside_source_box"] >= report["n_in_domain_band_inside_source_box"]


def test_condition_vectors_are_normalised_into_the_unit_square():
    for alpha, twist in split.new_test_conditions():
        vector = split._condition_vector(alpha, twist)
        assert vector.shape == (2,)
        assert 0.0 <= vector[0] <= 1.0
        assert 0.0 <= vector[1] <= 1.0


def test_min_condition_separation_is_zero_for_a_shared_point():
    assert split.min_condition_separation([(5.0, 0.0)], [(5.0, 0.0)]) == pytest.approx(0.0)
    assert split.min_condition_separation([], [(5.0, 0.0)]) == float("inf")
    far = split.min_condition_separation([(2.0, -2.0)], [(8.0, 2.0)])
    assert far == pytest.approx(2.0 ** 0.5, rel=1e-9)


def test_fingerprint_is_stable_and_condition_sensitive(built):
    first = split.split_fingerprint(built)
    second = split.split_fingerprint()
    assert first == second
    assert len(first) == 64
    changed = dict(built)
    shifted = [
        task1.CMTETask(t.task_id, t.alpha_deg + 1e-6, t.fixed_spanwise_twist_deg, t.split, t.stratum)
        for t in built["test"]
    ]
    changed["test"] = shifted
    assert split.split_fingerprint(changed) != first


def test_validate_split_raises_on_a_reused_old_condition():
    built = split.build_split()
    previous = task1.build_split(seed=contract.CMTE1_SPLIT_SEED)
    leaked = list(built["test"])
    old_task = previous["test"][0]
    leaked[0] = task1.CMTETask(
        "tst2_01", old_task.alpha_deg, old_task.fixed_spanwise_twist_deg, "test", "in_domain"
    )
    with pytest.raises(split.SplitError):
        split.validate_split({"source": built["source"], "val": built["val"], "test": leaked})


def test_validate_split_raises_on_duplicate_conditions():
    built = split.build_split()
    duplicated = list(built["test"])
    duplicated[1] = task1.CMTETask(
        "tst2_02", duplicated[0].alpha_deg, duplicated[0].fixed_spanwise_twist_deg, "test", "in_domain"
    )
    with pytest.raises(split.SplitError):
        split.validate_split({"source": built["source"], "val": built["val"], "test": duplicated})


def test_write_split_report_round_trips(tmp_path_factory=None):
    root = os.path.join(REPO_ROOT, "_pytmp", "cmte2_split_tests")
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, "split_report.json")
    written = split.write_split_report(path)
    with open(path, "r", encoding="utf-8") as handle:
        loaded = json.load(handle)
    assert loaded["split_fingerprint"] == written["split_fingerprint"]
    assert loaded["split_fingerprint"] == split.split_fingerprint()
    assert loaded["n_test"] == 24
    assert len(loaded["test_conditions"]) == 24
    assert all("offset_score" in row for row in loaded["test_conditions"])
    os.remove(path)
