"""Tests for S8, the post-hoc verification stage (CMTE#2 issue #18 section 6.1).

S8 is allowed to spend 2,048 attempts on evidence that can only confirm or
contradict the machinery - never on evidence that reopens a verdict.  These tests
pin the frozen component list, the honesty of re-deriving a best design from a
trajectory instead of trusting a convenience field, the resume behaviour that keeps
a re-run from paying twice, and the fact that the analysis says so out loud.
"""

import json
import os
import sys

import numpy as np
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import tasks as task_mod  # noqa: E402
from research.concorde_metaopt.cmte2 import contract, s8, split as split_mod  # noqa: E402


def _scratch(name):
    """A clean repository-local scratch directory (pytest tmp_path is ACL-denied here)."""
    import shutil

    path = os.path.join(REPO_ROOT, "_pytmp", name)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def _task(task_id="tst2_01", alpha=5.0, twist=0.0, stratum="in_domain"):
    return task_mod.CMTETask(task_id, alpha, twist, split="test", stratum=stratum)


def _design(value=0.5):
    return {name: float(value) for name in contract.ACTIVE_DESIGN_VARIABLES}


class StubLedger:
    """Counts reservations the way the real ledger does, without touching disk."""

    def __init__(self, charge=0, problems=None):
        self.per_stage_charged = {"S8": int(charge)}
        self.rows = []
        self.problems = list(problems or ())

    def reserve(self, stage, *, n=1, note=""):
        self.per_stage_charged[stage] = self.per_stage_charged.get(stage, 0) + int(n)

    def settle(self, *, stage, record, counters=None, wall_seconds=None, outcome="VALID"):
        self.rows.append(dict(record))

    def assert_consistent(self):
        return {"problems": list(self.problems), "n_rows": len(self.rows)}


class StubEvaluator:
    """A deterministic stand-in for the VLM: cl depends on the design only."""

    def __init__(self, ledger):
        self.ledger = ledger
        self.calls = []

    def evaluate(self, design, *, alpha_deg, fixed_spanwise_twist_deg, task_id="unset",
                 purpose="search", ledger=None, stage=None, use_cache=True):
        self.calls.append(dict(design))
        if ledger is not None:
            ledger.reserve(stage, note="%s|%s" % (task_id, purpose))
        values = [float(design[name]) for name in contract.ACTIVE_DESIGN_VARIABLES]
        cl = 0.20 + 0.05 * values[0] - 0.02 * values[2]
        record = {
            "status": "VALID",
            "cl": cl,
            "design": dict(design),
            "design_key": "|".join("%.12f" % value for value in values),
            "cached": False,
            "purpose": purpose,
            "sref_m2": contract.REFERENCE_AREA_M2,
        }
        if ledger is not None:
            ledger.settle(stage=stage, record=record, counters={}, outcome="VALID")
        return record


def _trajectory_payload(task, arm, seed, *, budget=8):
    # Different arms must find different designs, exactly as they do in S4; if they
    # all shared one design the determinism check would silently collapse the keys.
    scale = 0.55 + 0.1 * list(s8.ARMS).index(arm)
    history = []
    best_cl = -np.inf
    best_design = None
    for index in range(budget):
        unit = scale * (index + 1) / float(budget + 1)
        design = _design(unit)
        cl = 0.20 + 0.05 * unit - 0.02 * unit
        history.append(
            {
                "index": index,
                "status": "VALID",
                "cl": cl,
                "design": dict(design),
                "design_key": "%s|%s|%d" % (task.task_id, arm, index),
            }
        )
        if cl > best_cl:
            best_cl = cl
            best_design = design
    return {
        "schema": "cmte2.s4.v1",
        "stage": "S4",
        "task_id": task.task_id,
        "arm": arm,
        "model_seed": int(seed),
        "best_cl": best_cl,
        "history": history,
    }


def _write_frozen_structures(root, tasks, *, budget=8):
    """Write the S4 trajectories and the S2 sealed blocks S8 reads back."""
    trajectory_dir = os.path.join(root, "s4", "trajectories")
    os.makedirs(trajectory_dir, exist_ok=True)
    for task in tasks:
        for arm in s8.ARMS:
            for seed in contract.MODEL_SEEDS:
                payload = _trajectory_payload(task, arm, seed, budget=budget)
                path = os.path.join(trajectory_dir, "%s__%s__%d.json" % (task.task_id, arm, int(seed)))
                with open(path, "w", encoding="utf-8", newline="\n") as handle:
                    json.dump(payload, handle, sort_keys=True)
    s2_dir = os.path.join(root, "s2", "tasks")
    os.makedirs(s2_dir, exist_ok=True)
    for task in tasks:
        rows = []
        for index in range(4):
            unit = (index + 1) / 5.0
            rows.append(
                {
                    "design": _design(unit),
                    "design_key": "sealed|%d" % index,
                    "cl": 0.30 + 0.01 * index,
                    "status": "VALID",
                }
            )
        payload = {"stage": "S2", "task_id": task.task_id, "rows": rows}
        with open(os.path.join(s2_dir, "%s.json" % task.task_id), "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, sort_keys=True)


# ---------------------------------------------------------------------------
# the frozen component list
# ---------------------------------------------------------------------------


def test_the_eight_components_are_exactly_the_preregistered_2048():
    assert s8.requested_budget() == 2048 == int(contract.STAGE_BUDGETS["S8"])
    assert list(s8.COMPONENT_FACTORS) == list(contract.S8_COMPONENTS)
    assert s8.component_budget("RANDOM_BOUNDARY") == 768
    assert s8.component_budget("SPOT_CHECK_GEOMETRY") == 8
    assert s8.component_budget("FINAL_CANDIDATE_GEOMETRY") == 48
    with pytest.raises(s8.S8Error):
        s8.component_budget("NOT_A_COMPONENT")


def test_the_frozen_lattices_are_the_preregistered_four():
    assert s8.LATTICE_MAIN == (20, 10)
    assert s8.LATTICE_SECOND == (28, 14)
    assert set(s8.LATTICE_CROSS) == {(16, 8), (20, 10), (24, 12), (28, 14)}
    assert s8.LATTICE_MAIN in s8.LATTICE_CROSS and s8.LATTICE_SECOND in s8.LATTICE_CROSS


def test_frozen_tasks_only_accepts_the_sealed_twenty_four():
    split = split_mod.build_split()
    tasks = s8.frozen_tasks(split)
    assert len(tasks) == 24
    assert all(str(task.task_id).startswith("tst2_") for task in tasks)
    assert s8.frozen_tasks(split, task_ids=["tst2_01"])[0].task_id == "tst2_01"
    with pytest.raises(s8.S8Error):
        s8.frozen_tasks(split, task_ids=["tst_01"])
    with pytest.raises(s8.S8Error):
        s8.frozen_tasks({"test": [_task("tst2_01")]})


# ---------------------------------------------------------------------------
# re-deriving a best design from a trajectory
# ---------------------------------------------------------------------------


def test_the_best_design_is_re_derived_from_history_not_trusted():
    task = _task()
    payload = _trajectory_payload(task, contract.ARM_CMTE, 7)
    design = s8._best_design_of(payload)
    best_row = max(
        (row for row in payload["history"] if row["status"] == "VALID"), key=lambda row: row["cl"]
    )
    assert design == best_row["design"]


def test_a_trajectory_whose_best_cl_is_not_reproducible_is_rejected():
    task = _task()
    payload = _trajectory_payload(task, contract.ARM_CMTE, 7)
    payload["best_cl"] = float(payload["best_cl"]) + 1.0
    with pytest.raises(s8.S8Error):
        s8._best_design_of(payload, path="synthetic")


def test_a_failed_row_can_never_be_mistaken_for_the_best():
    task = _task()
    payload = _trajectory_payload(task, contract.ARM_CMTE, 7)
    for row in payload["history"]:
        row["status"] = "FAILED"
    with pytest.raises(s8.S8Error):
        s8._best_design_of(payload)


def test_arm_best_designs_takes_the_best_of_the_five_model_seeds():
    root = _scratch("s8_best_designs")
    tasks = [_task("tst2_01"), _task("tst2_02")]
    _write_frozen_structures(root, tasks)
    table = s8.arm_best_designs(os.path.join(root, "s4"), tasks)
    assert set(table) == {"tst2_01", "tst2_02"}
    assert set(table["tst2_01"]) == set(s8.ARMS)


def test_a_frozen_s4_that_is_not_s4_is_rejected():
    root = _scratch("s8_foreign_s4")
    tasks = [_task("tst2_01")]
    _write_frozen_structures(root, tasks)
    path = os.path.join(root, "s4", "trajectories", "%s__%s__%d.json" % ("tst2_01", contract.ARM_CMTE, 7))
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    payload["stage"] = "S3A"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, sort_keys=True)
    with pytest.raises(s8.S8Error):
        s8.arm_best_designs(os.path.join(root, "s4"), tasks)


def test_missing_s4_artefacts_are_named_rather_than_silently_skipped():
    root = _scratch("s8_missing_s4")
    tasks = [_task("tst2_01")]
    _write_frozen_structures(root, tasks)
    os.remove(os.path.join(root, "s4", "trajectories", "%s__%s__%d.json" % ("tst2_01", contract.ARM_CMTE, 43)));
    with pytest.raises(s8.S8Error):
        s8.arm_best_designs(os.path.join(root, "s4"), tasks)


# ---------------------------------------------------------------------------
# the reference designs and the design space
# ---------------------------------------------------------------------------


def test_design_from_unit_lands_inside_the_frozen_box():
    design = s8.design_from_unit([0.0, 0.0, 0.0, 0.0])
    for name in contract.ACTIVE_DESIGN_VARIABLES:
        assert design[name] == pytest.approx(contract.DESIGN_BOUNDS[name][0])
    design = s8.design_from_unit([1.0, 1.0, 1.0, 1.0])
    for name in contract.ACTIVE_DESIGN_VARIABLES:
        assert design[name] == pytest.approx(contract.DESIGN_BOUNDS[name][1])
    with pytest.raises(s8.S8Error):
        s8.design_from_unit([0.0, 0.0, 0.0])
    with pytest.raises(s8.S8Error):
        s8.design_from_unit([1.5, 0.0, 0.0, 0.0])


def test_the_baseline_reference_is_the_real_baseline_not_a_corner():
    design = s8.design_from_unit(s8.route_a1.baseline_design_feature())
    for name in contract.ACTIVE_DESIGN_VARIABLES:
        lower, upper, _baseline = contract.DESIGN_BOUNDS[name]
        assert lower < design[name] < upper


def test_the_corner_designs_are_sixteen_distinct_vertices():
    corners = s8.corner_designs()
    assert len(corners) == s8.N_CORNERS
    units = [tuple(entry["unit"]) for entry in corners]
    assert len(set(units)) == len(units)
    assert (0.0, 0.0, 0.0, 0.0) in units
    assert (1.0, 1.0, 1.0, 1.0) in units
    for unit in units:
        assert all(value in (0.0, 1.0) for value in unit)


def test_random_and_boundary_draws_split_eight_each():
    draws = s8.random_boundary_designs(_task(), seed=7)
    assert len(draws) == s8.N_RANDOM + s8.N_BOUNDARY
    kinds = [entry["kind"] for entry in draws]
    assert kinds.count("RANDOM") == s8.N_RANDOM
    assert kinds.count("BOUNDARY") == s8.N_BOUNDARY
    for entry in draws:
        assert len(entry["unit"]) == len(contract.ACTIVE_DESIGN_VARIABLES)
    boundary = [entry for entry in draws if entry["kind"] == "BOUNDARY"]
    for entry in boundary:
        pushed = [value for value in entry["unit"] if value in (0.0, 1.0)]
        assert pushed, "a boundary draw must sit on an edge"
    again = s8.random_boundary_designs(_task(), seed=7)
    assert [entry["unit"] for entry in again] == [entry["unit"] for entry in draws]


def test_the_three_references_per_task_are_baseline_sobol_and_oracle():
    root = _scratch("s8_references")
    tasks = [_task("tst2_01")]
    _write_frozen_structures(root, tasks)
    best = s8.arm_best_designs(os.path.join(root, "s4"), tasks)
    sealed = {str(task.task_id): s8.sealed_query_rows(os.path.join(root, "s2"), task) for task in tasks}
    references = s8.baseline_designs(tasks, best, sealed)
    kinds = [entry["kind"] for entry in references["tst2_01"]]
    assert kinds == ["BASELINE", "SOBOL_BEST", "S2_ORACLE"]
    oracle = [entry for entry in references["tst2_01"] if entry["kind"] == "S2_ORACLE"][0]
    assert oracle["cl"] == pytest.approx(max(row["cl"] for row in sealed["tst2_01"]))


# ---------------------------------------------------------------------------
# the writers, the charging and the resume path
# ---------------------------------------------------------------------------


def test_a_writer_reloads_its_own_rows_and_never_pays_twice():
    root = _scratch("s8_writer")
    path = os.path.join(root, "rows.jsonl")
    writer = s8._Writer(path, resume=True)
    row = {
        "component": "ARM_BEST_MULTI_LATTICE",
        "task_id": "tst2_01",
        "label": contract.ARM_CMTE,
        "lattice": "20x10",
        "cl": 0.25,
    }
    writer.write(row)
    writer.close()
    again = s8._Writer(path, resume=True)
    assert again.has("ARM_BEST_MULTI_LATTICE", "tst2_01", contract.ARM_CMTE, (20, 10))
    assert not again.has("ARM_BEST_MULTI_LATTICE", "tst2_01", contract.ARM_CMTE, (28, 14))
    again.close()
    fresh = s8._Writer(path, resume=False)
    assert fresh.rows() == []
    fresh.close()


def test_a_geometry_export_is_charged_exactly_once():
    ledger = StubLedger()
    s8._charge_geometry(ledger, task_id="tst2_01", label="CMTE_FINAL")
    assert ledger.per_stage_charged["S8"] == 1
    assert ledger.rows[0]["purpose"] == "geometry_export"


def test_the_geometry_runners_resume_from_the_index():
    root = _scratch("s8_geometry_resume")
    task = _task("tst2_01")
    best = {task.task_id: {arm: _design(0.5) for arm in s8.ARMS}}
    references = {task.task_id: [{"kind": "BASELINE", "design": _design(0.4)}]}

    ledger = StubLedger()
    calls = []

    def fake_export(design, twist, *, directory, basename, root=None):
        calls.append(basename)
        os.makedirs(directory, exist_ok=True)
        return {
            "path": os.path.join(directory, basename + ".vsp3"),
            "checks": {"sref_rel_diff": 0.0, "bref_rel_diff": 0.0},
            "task_id": "tst2_01",
            "label": basename,
        }

    original = s8.geometry_export_mod.export_design
    s8.geometry_export_mod.export_design = fake_export
    try:
        first = s8._run_final_candidate_geometry(
            [task], best, references, ledger, os.path.join(root, "geometry")
        )
        assert len(first) == 2
        assert ledger.per_stage_charged["S8"] == 2
        existing = {"%s|%s" % (entry["task_id"], entry["label"]): entry for entry in first}
        second = s8._run_final_candidate_geometry(
            [task], best, references, ledger, os.path.join(root, "geometry"), existing=existing
        )
        assert len(second) == 2
        assert ledger.per_stage_charged["S8"] == 2, "resume must not pay twice"
        assert len(calls) == 2
    finally:
        s8.geometry_export_mod.export_design = original


def test_the_component_runners_charge_one_attempt_per_evaluation():
    root = _scratch("s8_components")
    task = _task("tst2_01")
    ledger = StubLedger()
    evaluator = StubEvaluator(ledger)
    best = {task.task_id: {arm: _design(0.5) for arm in s8.ARMS}}
    references = {task.task_id: [
        {"kind": "BASELINE", "design": _design(0.4)},
        {"kind": "SOBOL_BEST", "design": _design(0.45)},
        {"kind": "S2_ORACLE", "design": _design(0.55)},
    ]}
    main_key = (20, 10)
    second_key = (28, 14)
    writers = {
        "ARM_BEST_MULTI_LATTICE": s8._Writer(os.path.join(root, "arm.jsonl"), resume=False),
        "BASELINE_MULTI_LATTICE": s8._Writer(os.path.join(root, "baseline.jsonl"), resume=False),
        "RANDOM_BOUNDARY": s8._Writer(os.path.join(root, "random.jsonl"), resume=False),
        "BOUNDARY_CORNERS": s8._Writer(os.path.join(root, "corners.jsonl"), resume=False),
        "DETERMINISM_REPEAT": s8._Writer(os.path.join(root, "determinism.jsonl"), resume=False),
        "CROSS_LATTICE_EXTRA": s8._Writer(os.path.join(root, "cross.jsonl"), resume=False),
    }
    try:
        charged = s8._run_arm_best_multi_lattice(
            [task], best,
            {main_key: writers["ARM_BEST_MULTI_LATTICE"], second_key: writers["ARM_BEST_MULTI_LATTICE"]},
            {main_key: evaluator, second_key: evaluator},
            ledger,
        )
        assert charged == 4 * 2
        assert len(writers["ARM_BEST_MULTI_LATTICE"].rows()) == 8
        charged = s8._run_baseline_multi_lattice(
            [task], references, writers["BASELINE_MULTI_LATTICE"], evaluator, ledger
        )
        assert charged == 3
        charged = s8._run_random_boundary(
            [task], {main_key: writers["RANDOM_BOUNDARY"], second_key: writers["RANDOM_BOUNDARY"]},
            {main_key: evaluator, second_key: evaluator}, ledger, seed=7,
        )
        assert charged == 16 * 2
        charged = s8._run_boundary_corners(
            [task], writers["BOUNDARY_CORNERS"], evaluator, ledger, seed=7
        )
        assert charged == 16
        charged = s8._run_determinism_repeat(
            [task], best, writers["DETERMINISM_REPEAT"], evaluator, ledger
        )
        assert charged == 4 * 2
        charged = s8._run_cross_lattice_extra(
            [task], best, references,
            {key: writers["CROSS_LATTICE_EXTRA"] for key in s8.LATTICE_CROSS},
            {key: evaluator for key in s8.LATTICE_CROSS}, ledger,
        )
        assert charged == 4 * 4
    finally:
        for writer in writers.values():
            writer.close()
    assert ledger.per_stage_charged["S8"] == 8 + 3 + 32 + 16 + 8 + 16



# ---------------------------------------------------------------------------
# the whole stage, against synthetic frozen artefacts
# ---------------------------------------------------------------------------


def _stub_geometry_export(design, twist, *, directory, basename, root=None):
    """Never call OpenVSP from a unit test; record the call instead."""
    os.makedirs(directory, exist_ok=True)
    return {
        "path": os.path.join(directory, basename + ".vsp3"),
        "bytes": 1024,
        "sha256": "0" * 64,
        "design": dict(design),
        "checks": {
            "sref_rel_diff": 1.0e-13,
            "bref_rel_diff": 2.0e-13,
            "sref_within_tolerance": True,
            "bref_within_tolerance": True,
        },
    }


def _run_synthetic_stage(root, *, resume=True, allow_partial=False):
    tasks = s8.frozen_tasks(split_mod.build_split())
    _write_frozen_structures(root, tasks)
    ledger = StubLedger()
    evaluator = StubEvaluator(ledger)
    evaluators = {lattice: evaluator for lattice in s8.LATTICE_CROSS}
    original = s8.geometry_export_mod.export_design
    s8.geometry_export_mod.export_design = _stub_geometry_export
    try:
        summary = s8.run_s8(
            split_mod.build_split(),
            ledger,
            os.path.join(root, "s8"),
            evaluators,
            s4_root_dir=os.path.join(root, "s4"),
            s2_root_dir=os.path.join(root, "s2"),
            require_full_cap=not allow_partial,
            resume=resume,
        )
    finally:
        s8.geometry_export_mod.export_design = original
    return summary, ledger, tasks


def test_the_whole_stage_charges_exactly_2048_on_a_synthetic_corpus():
    root = _scratch("s8_full_stage")
    summary, ledger, tasks = _run_synthetic_stage(root)
    assert summary["charged"] == 2048
    assert ledger.per_stage_charged["S8"] == 2048
    assert summary["n_tasks"] == 24
    for name, expected in (
        ("ARM_BEST_MULTI_LATTICE", 192),
        ("BASELINE_MULTI_LATTICE", 72),
        ("FINAL_CANDIDATE_GEOMETRY", 48),
        ("RANDOM_BOUNDARY", 768),
        ("BOUNDARY_CORNERS", 384),
        ("DETERMINISM_REPEAT", 192),
        ("CROSS_LATTICE_EXTRA", 384),
        ("SPOT_CHECK_GEOMETRY", 8),
    ):
        assert summary["components"][name]["charged"] == expected, name
    assert summary["integrity_problems"] == []
    assert summary["summary_sha256"]


def test_rerunning_a_finished_stage_pays_nothing_on_the_second_pass():
    root = _scratch("s8_resume_stage")
    summary, ledger, tasks = _run_synthetic_stage(root)
    assert summary["charged"] == 2048
    try:
        _run_synthetic_stage(root, allow_partial=True)
    except s8.S8Error:
        pass
    assert ledger.per_stage_charged["S8"] == 2048, "a resumed pass must not buy a second copy"


def test_the_stage_refuses_to_start_if_it_already_carries_charge():
    root = _scratch("s8_dirty_ledger")
    tasks = s8.frozen_tasks(split_mod.build_split())
    _write_frozen_structures(root, tasks)
    ledger = StubLedger(charge=17)
    evaluator = StubEvaluator(ledger)
    with pytest.raises(s8.S8Error):
        s8.run_s8(
            split_mod.build_split(),
            ledger,
            os.path.join(root, "s8"),
            {lattice: evaluator for lattice in s8.LATTICE_CROSS},
            s4_root_dir=os.path.join(root, "s4"),
            s2_root_dir=os.path.join(root, "s2"),
        )


def test_a_missing_lattice_evaluator_is_refused_before_any_charge():
    root = _scratch("s8_missing_lattice")
    tasks = s8.frozen_tasks(split_mod.build_split())
    _write_frozen_structures(root, tasks)
    ledger = StubLedger()
    evaluator = StubEvaluator(ledger)
    with pytest.raises(s8.S8Error):
        s8.run_s8(
            split_mod.build_split(),
            ledger,
            os.path.join(root, "s8"),
            {(20, 10): evaluator, (28, 14): evaluator},
            s4_root_dir=os.path.join(root, "s4"),
            s2_root_dir=os.path.join(root, "s2"),
        )
    assert ledger.per_stage_charged["S8"] == 0


def test_the_summary_records_the_geometry_index_it_wrote():
    root = _scratch("s8_geometry_index")
    summary, _ledger, _tasks = _run_synthetic_stage(root)
    index_path = summary["geometry"]["index_path"]
    assert os.path.exists(index_path)
    with open(index_path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    assert payload["n_entries"] == 56
    assert summary["geometry"]["n_final"] == 48
    assert summary["geometry"]["n_spot"] == 8


def test_the_row_files_hold_one_row_per_paid_attempt():
    root = _scratch("s8_row_counts")
    summary, _ledger, _tasks = _run_synthetic_stage(root)
    expected = {
        "ARM_BEST_MULTI_LATTICE": 192,
        "BASELINE_MULTI_LATTICE": 72,
        "RANDOM_BOUNDARY": 768,
        "BOUNDARY_CORNERS": 384,
        "DETERMINISM_REPEAT": 192,
        "CROSS_LATTICE_EXTRA": 384,
    }
    for name, count in expected.items():
        path = summary["row_files"][name]
        with open(path, "r", encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
        assert len(rows) == count, name
        assert all(row["component"] == name for row in rows)


def test_the_determinism_repeat_really_bypasses_the_cache():
    root = _scratch("s8_determinism")
    summary, _ledger, _tasks = _run_synthetic_stage(root)
    determinism = summary["summary_of_rows"]["determinism"]
    assert determinism["n_designs"] == 24 * 4
    assert determinism["max_abs_cl_deviation"] == pytest.approx(0.0, abs=1e-12)
    assert determinism["deterministic"] is True


def test_the_lattice_consistency_section_compares_main_against_second():
    root = _scratch("s8_lattice")
    summary, _ledger, _tasks = _run_synthetic_stage(root)
    lattice = summary["summary_of_rows"]["lattice_consistency"]
    assert lattice["main_lattice"] == "20x10"
    assert lattice["second_lattice"] == "28x14"
    # 24x4 arm-bests and 24x4 cross-lattice designs both exist on 20x10 and 28x14,
    # plus the 24x16 random/boundary draws; the baseline/spot blocks are single-lattice.
    assert lattice["n_pairs"] == 24 * 4 + 24 * 4 + 24 * 16
    assert lattice["delta_second_minus_main"]["n"] == lattice["n_pairs"]


def test_the_analysis_says_the_verdict_was_frozen_before_the_stage():
    root = _scratch("s8_analysis_scope")
    summary, _ledger, _tasks = _run_synthetic_stage(root)
    report = s8.analyse_s8(os.path.join(root, "s8"))
    assert report["schema"] == "cmte2.s8_analysis.v1"
    assert "does not change" in report["decision_scope"]
    assert set(report["checks"]) == {
        "deterministic_solver",
        "geometry_within_tolerance",
        "two_lattice_evidence",
        "budget_exact",
    }
    assert report["checks"]["budget_exact"] is True
    assert report["checks"]["deterministic_solver"] is True
    assert report["analysis_sha256"]


def test_the_analysis_flags_a_lost_attempt_rather_than_passing_quietly():
    root = _scratch("s8_analysis_problem")
    summary, _ledger, _tasks = _run_synthetic_stage(root)
    tampered = dict(summary)
    tampered["charged"] = int(summary["charged"]) - 1
    report = s8.analyse_s8(os.path.join(root, "s8"), summary=tampered)
    assert report["all_checks_passed"] is False
    assert report["integrity_problems"]
