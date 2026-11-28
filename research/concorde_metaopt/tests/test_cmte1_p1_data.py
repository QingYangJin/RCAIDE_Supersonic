"""P1 lattice and recorded-data tests driven by a stub evaluator (no physics)."""

from __future__ import annotations

import json
import os
import shutil
import sys

import pytest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract, ledger as ledger_mod, p1_data, tasks as tasks_mod

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(REPO_ROOT, "_pytmp", "cmte1_tests")
_SEQ = [0]


def _fresh_dir(tag):
    """A directory this test process has never used before.

    Sequence numbers restart with the process, so a directory left behind by an earlier
    pytest run must be removed rather than reused: stale rows would look like progress
    and silently short-circuit the resume logic under test.
    """
    _SEQ[0] += 1
    path = os.path.join(_TMP_ROOT, "p1_%s_%03d" % (tag, _SEQ[0]))
    if os.path.isdir(path):
        shutil.rmtree(path)
    os.makedirs(path, exist_ok=True)
    return path


class _StubEvaluator:
    """Deterministic stand-in that mimics the real record shape."""

    def __init__(self, *, fail_every=0):
        self.fail_every = int(fail_every)
        self.calls = 0
        self.seen = []

    def __call__(self, entry):
        self.calls += 1
        self.seen.append((entry["task_id"], entry["design_index"]))
        design = entry["design"]
        q = 0.5 * 1.225 * (contract.MACH * 340.0) ** 2
        sref = contract.REFERENCE_AREA_M2
        if self.fail_every and self.calls % self.fail_every == 0:
            return {
                "status": "FAILED",
                "cl": None,
                "objective": None,
                "diagnostics": "StubFailure: injected",
                "sref_m2": sref,
                "lattice": [20, 10],
                "cached": False,
                "wall_seconds": 0.001,
            }
        cl = (
            0.055 * float(entry["alpha_deg"])
            + 0.012 * float(entry["fixed_spanwise_twist_deg"])
            + 0.01 * float(design["aspect_ratio"])
            - 0.02 * abs(float(entry["feature"][1]) - 0.5)
        )
        return {
            "status": "VALID",
            "cl": cl,
            "objective": -cl,
            "cdi_trefftz": 0.01,
            "design_key": "stub",
            "sref_m2": sref,
            "lattice": [20, 10],
            "cached": False,
            "wall_seconds": 0.001,
        }


def _split():
    return tasks_mod.build_split()


# -- lattice ---------------------------------------------------------------
def test_manifest_covers_every_task_and_the_p1_cap():
    manifest = p1_data.build_manifest(_split())
    assert manifest["schema"] == p1_data.MANIFEST_SCHEMA
    assert manifest["n_source"] == contract.N_SOURCE_TASKS
    assert manifest["n_val"] == contract.N_VAL_TASKS
    assert len(manifest["segments"]) == contract.N_SOURCE_TASKS + contract.N_VAL_TASKS
    assert manifest["total_evaluations"] == contract.STAGE_BUDGETS["P1"]
    for segment in manifest["segments"]:
        assert segment["count"] == contract.DESIGNS_PER_TASK_P1
        assert len(segment["rows"]) == contract.DESIGNS_PER_TASK_P1
        indices = [row["design_index"] for row in segment["rows"]]
        assert indices == list(range(contract.DESIGNS_PER_TASK_P1))


def test_lattice_is_deterministic_and_task_specific():
    split = _split()
    first = p1_data.build_manifest(split)
    second = p1_data.build_manifest(split)
    assert first["manifest_digest"] == second["manifest_digest"]
    digests = {}
    for segment in first["segments"]:
        digests[segment["task"]["task_id"]] = segment["segment_digest"]
    assert len(set(digests.values())) == len(digests), "tasks must not share one lattice"
    seeds = [segment["design_seed"] for segment in first["segments"]]
    assert len(set(seeds)) == len(seeds)


def test_lattice_designs_stay_inside_the_four_active_bounds():
    manifest = p1_data.build_manifest(_split(), count=8, strict=False)
    for segment in manifest["segments"]:
        for row in segment["rows"]:
            for name, value in row["design"].items():
                lower, upper, _baseline = contract.DESIGN_BOUNDS[name]
                assert lower - 1e-12 <= float(value) <= upper + 1e-12
            assert len(row["feature"]) == 4
            assert all(0.0 <= float(v) <= 1.0 for v in row["feature"])


def test_plan_order_matches_manifest_order():
    manifest = p1_data.build_manifest(_split(), count=4, strict=False)
    plan = p1_data.build_plan(manifest)
    assert len(plan) == manifest["total_evaluations"]
    assert plan[0]["task_id"] == manifest["segments"][0]["task"]["task_id"]
    assert plan[0]["design_index"] == 0
    assert plan[0]["task_fingerprint"] == tasks_mod.task_fingerprint(
        tasks_mod.CMTETask(
            task_id=manifest["segments"][0]["task"]["task_id"],
            alpha_deg=manifest["segments"][0]["task"]["alpha_deg"],
            fixed_spanwise_twist_deg=manifest["segments"][0]["task"]["fixed_spanwise_twist_deg"],
            split=manifest["segments"][0]["task"]["split"],
            stratum=manifest["segments"][0]["task"]["stratum"],
        )
    )


def test_manifest_round_trips_through_disk():
    path = os.path.join(_fresh_dir("manifest"), "manifest.json")
    manifest = p1_data.build_manifest(_split(), count=4, strict=False)
    digest = p1_data.write_manifest(path, manifest)
    assert len(digest) == 64
    reloaded = p1_data.load_manifest(path)
    assert reloaded["manifest_digest"] == manifest["manifest_digest"]
    assert len(reloaded["segments"]) == len(manifest["segments"])


# -- execution -------------------------------------------------------------
def _small_manifest(tasks=2, count=3):
    split = _split()
    subset = {"source": split["source"][:tasks], "val": []}
    return p1_data.build_manifest(subset, count=count, strict=False)


def test_run_p1_writes_every_row_and_charges_each_attempt():
    manifest = _small_manifest()
    plan = p1_data.build_plan(manifest)
    root = _fresh_dir("run")
    ledger = ledger_mod.CMTE1Ledger(os.path.join(root, "ledger"))
    stub = _StubEvaluator()
    result = p1_data.run_p1(plan, ledger, root, stub)
    assert result["rows_written"] == len(plan)
    assert result["charged_after"] == len(plan)
    assert result["rows_skipped"] == 0
    assert ledger.per_stage_charged["P1"] == len(plan)
    verification = p1_data.verify_against_plan(plan, root)
    assert verification["ok"] is True
    assert verification["n_checked"] == len(plan)


def test_run_p1_is_resumable_without_rebuying_rows():
    manifest = _small_manifest(tasks=2, count=4)
    plan = p1_data.build_plan(manifest)
    root = _fresh_dir("resume")
    ledger = ledger_mod.CMTE1Ledger(os.path.join(root, "ledger"))
    stub = _StubEvaluator()
    first = p1_data.run_p1(plan[:4], ledger, root, stub)
    assert first["rows_written"] == 4
    second = p1_data.run_p1(plan, ledger, root, stub)
    assert second["rows_written"] == len(plan) - 4
    assert second["rows_skipped"] == 4
    assert second["charged_after"] == len(plan)
    assert stub.calls == len(plan)
    assert p1_data.verify_against_plan(plan, root)["ok"] is True


def test_resume_refuses_a_ledger_that_charged_more_than_the_files():
    manifest = _small_manifest(tasks=1, count=3)
    plan = p1_data.build_plan(manifest)
    root = _fresh_dir("deficit")
    ledger = ledger_mod.CMTE1Ledger(os.path.join(root, "ledger"))
    stub = _StubEvaluator()
    p1_data.run_p1(plan[:2], ledger, root, stub)
    os.remove(p1_data.task_rows_path(root, plan[0]["task_id"]))
    with pytest.raises(p1_data.P1Error):
        p1_data.run_p1(plan, ledger, root, stub)
    recovered = p1_data.run_p1(plan, ledger, root, stub, allow_unaccounted_deficit=True)
    assert recovered["unaccounted_rows"] == 2
    assert recovered["charged_after"] == len(plan)


def test_failed_attempts_still_cost_budget_and_are_recorded():
    manifest = _small_manifest(tasks=1, count=4)
    plan = p1_data.build_plan(manifest)
    root = _fresh_dir("failed")
    ledger = ledger_mod.CMTE1Ledger(os.path.join(root, "ledger"))
    stub = _StubEvaluator(fail_every=2)
    result = p1_data.run_p1(plan, ledger, root, stub)
    assert result["charged_after"] == len(plan)
    rows = p1_data.read_task_rows(p1_data.task_rows_path(root, plan[0]["task_id"]))
    assert [row["status"] for row in rows].count("FAILED") == 2
    assert ledger.counters["failed_attempts"] == 2
    assert ledger.counters["fresh_solver_evaluations"] == 2


def test_slices_seal_at_the_requested_interval():
    manifest = _small_manifest(tasks=1, count=6)
    plan = p1_data.build_plan(manifest)
    root = _fresh_dir("slices")
    ledger = ledger_mod.CMTE1Ledger(os.path.join(root, "ledger"))
    stub = _StubEvaluator()
    result = p1_data.run_p1(plan, ledger, root, stub, slice_evaluations=2)
    assert len(result["slices"]) == 4
    names = sorted(os.listdir(os.path.join(root, "slices")))
    assert names == ["slice_0000.json", "slice_0001.json", "slice_0002.json", "slice_0003.json"]
    sealed = json.load(open(os.path.join(root, "slices", "slice_0002.json"), "r", encoding="utf-8"))
    assert sealed["schema"] == p1_data.SLICE_SCHEMA
    assert sealed["charged_total"] == 4
    assert sealed["rows_total"] == 4
    assert sealed["tasks"][plan[0]["task_id"]]["rows"] == 4
    assert len(sealed["tasks"][plan[0]["task_id"]]["sha256"]) == 64


def test_summary_reports_per_task_cl_extremes():
    manifest = _small_manifest(tasks=2, count=4)
    plan = p1_data.build_plan(manifest)
    root = _fresh_dir("summary")
    ledger = ledger_mod.CMTE1Ledger(os.path.join(root, "ledger"))
    stub = _StubEvaluator()
    p1_data.run_p1(plan, ledger, root, stub)
    summary = p1_data.summarise_p1(plan, root, ledger=ledger)
    assert summary["schema"] == p1_data.SUMMARY_SCHEMA
    assert summary["n_tasks"] == 2
    assert summary["rows_total"] == len(plan)
    assert summary["failed_total"] == 0
    for task in summary["tasks"]:
        assert task["rows"] == 4
        assert task["cl_min"] <= task["cl_max"]
        assert task["best_design_index"] is not None
    assert summary["ledger_problems"]["problems"] == []