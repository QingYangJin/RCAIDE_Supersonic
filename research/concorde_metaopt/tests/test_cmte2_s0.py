"""Tests for CMTE2 stage S0 (carrier regression and new-condition smoke)."""

import json
import os
import sys

import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte2 import contract, s0  # noqa: E402


class _FakeLedger:
    """Minimal stand-in for CMTE2Ledger: it only has to count charged attempts."""

    def __init__(self):
        self.stage_used = {"S0": 0}
        self.rows = 0

    def summary(self):
        return {"stage_used": dict(self.stage_used), "total_used": sum(self.stage_used.values())}

    def assert_consistent(self):
        return {"charged": self.stage_used["S0"], "stage_sum": self.stage_used["S0"], "problems": []}


class _FakeEvaluator:
    """Deterministic carrier stand-in with the same record shape as the real one."""

    def __init__(self, cl_fn=None):
        self.calls = []
        self.cl_fn = cl_fn or (lambda design, alpha, twist: 0.1 + 0.02 * alpha - 0.01 * twist)

    def evaluate(self, design, *, alpha_deg, fixed_spanwise_twist_deg, task_id, purpose, ledger, stage, use_cache=True):
        ledger.stage_used[stage] = ledger.stage_used.get(stage, 0) + 1
        ledger.rows += 1
        cl = float(self.cl_fn(design, alpha_deg, fixed_spanwise_twist_deg))
        dynamic = 0.5 * 1.225 * (0.2 * 340.0) ** 2
        sref = contract.REFERENCE_AREA_M2
        self.calls.append({"design": dict(design), "alpha": alpha_deg, "twist": fixed_spanwise_twist_deg, "task_id": task_id})
        return {
            "design": {name: float(design[name]) for name in contract.ACTIVE_DESIGN_VARIABLES},
            "design_key": "k-%d" % (len(self.calls),),
            "alpha_deg": float(alpha_deg),
            "fixed_spanwise_twist_deg": float(fixed_spanwise_twist_deg),
            "wing_section_twists_deg": [float(fixed_spanwise_twist_deg)] * 4,
            "sref_m2": sref,
            "dynamic_pressure_pa": dynamic,
            "cl": cl,
            "objective": -cl,
            "alpha_solver_used": False,
            "lift_n": dynamic * sref * cl,
            "status": "VALID",
            "diagnostics": "",
        }

    def provenance(self):
        return {"evaluator": "FAKE"}


def _published_rows(count=8):
    rows = []
    for index in range(count):
        design = {name: float(bounds[2]) for name, bounds in contract.DESIGN_BOUNDS.items()}
        design["aspect_ratio"] = 1.5 + 0.1 * index
        rows.append(
            {
                "task_id": "p0_a30_t-10",
                "alpha_deg": 3.0,
                "fixed_spanwise_twist_deg": -1.0,
                "design_index": index,
                "design": design,
                "cl": 0.1 + 0.02 * 3.0 - 0.01 * -1.0,
                "status": "VALID",
            }
        )
    return rows


def test_smoke_designs_start_at_the_frozen_baseline_and_are_unique():
    designs = s0.smoke_designs(4, seed=20261216)
    assert len(designs) == 4
    for name, bounds in contract.DESIGN_BOUNDS.items():
        assert designs[0][name] == pytest.approx(float(bounds[2]))
    keys = {tuple(sorted(design.items())) for design in designs}
    assert len(keys) == 4


def test_reproducibility_accepts_exact_values_and_charges_every_row():
    ledger = _FakeLedger()
    evaluator = _FakeEvaluator()
    batch = s0.run_reproducibility(evaluator, ledger, _published_rows())
    assert batch["n_rows"] == 8
    assert batch["n_mismatch"] == 0
    assert batch["worst_abs_delta"] == pytest.approx(0.0, abs=1e-15)
    assert ledger.stage_used["S0"] == 8


def test_reproducibility_flags_a_drifted_carrier():
    rows = _published_rows()
    evaluator = _FakeEvaluator(cl_fn=lambda design, alpha, twist: 0.1 + 0.02 * alpha - 0.01 * twist + 1e-6)
    batch = s0.run_reproducibility(evaluator, _FakeLedger(), rows)
    assert batch["n_mismatch"] == 8
    assert batch["worst_abs_delta"] == pytest.approx(1e-6, rel=1e-6)


def test_reproducibility_rejects_an_empty_reference_set():
    with pytest.raises(s0.S0Error):
        s0.run_reproducibility(_FakeEvaluator(), _FakeLedger(), [])


def test_row_check_catches_each_carrier_invariant():
    good = {
        "status": "VALID",
        "sref_m2": contract.REFERENCE_AREA_M2,
        "alpha_solver_used": False,
        "wing_section_twists_deg": [0.5, 0.5, 0.5, 0.5],
        "dynamic_pressure_pa": 1000.0,
        "cl": 0.2,
        "lift_n": 1000.0 * contract.REFERENCE_AREA_M2 * 0.2,
    }
    assert s0._check_row(good) == []

    for mutation, expected in (
        ({"status": "FAILED"}, "status"),
        ({"sref_m2": 350.0}, "reference area"),
        ({"alpha_solver_used": True}, "alpha was resolved"),
        ({"wing_section_twists_deg": [0.5, 0.4, 0.5, 0.5]}, "twist is not uniform"),
        ({"lift_n": 1.0}, "lift identity"),
    ):
        broken = dict(good)
        broken.update(mutation)
        problems = s0._check_row(broken)
        assert problems, expected
        assert any(expected in problem for problem in problems), problems


def test_new_condition_smoke_covers_every_frozen_test_task():
    ledger = _FakeLedger()
    evaluator = _FakeEvaluator()
    batch = s0.run_new_condition_smoke(evaluator, ledger, designs_per_condition=2)
    assert batch["n_tasks"] == contract.N_TEST_TASKS
    assert batch["n_rows"] == contract.N_TEST_TASKS * 2
    assert batch["n_problems"] == 0
    task_ids = {row["task_id"] for row in batch["rows"]}
    assert len(task_ids) == contract.N_TEST_TASKS
    assert all(task_id.startswith("tst2_") for task_id in task_ids)
    assert ledger.stage_used["S0"] == contract.N_TEST_TASKS * 2


def _scratch_repo(name: str, rows=None) -> str:
    import shutil

    repo = os.path.join(REPO_ROOT, "_pytmp", "cmte2_s0_tests", name)
    shutil.rmtree(repo, ignore_errors=True)
    target = os.path.join(repo, "results", "cmte1", "p0_smoke")
    os.makedirs(target, exist_ok=True)
    with open(os.path.join(target, "p0_smoke_rows.json"), "w", encoding="utf-8") as handle:
        json.dump(_published_rows() if rows is None else rows, handle)
    return repo


def test_run_s0_requires_charged_to_equal_attempts():
    class _LeakyLedger(_FakeLedger):
        """Charges seven extra attempts after the opening balance is read."""

        def __init__(self):
            super().__init__()
            self._reads = 0

        def summary(self):
            self._reads += 1
            leak = 7 if self._reads > 1 else 0
            return {"stage_used": {"S0": self.stage_used["S0"] + leak}, "total_used": 0}

    repo = _scratch_repo("leaky")
    with pytest.raises(s0.S0Error, match="charged"):
        s0.run_s0(_FakeEvaluator(), _LeakyLedger(), repo_root=repo, designs_per_condition=2)


def test_run_s0_end_to_end_against_the_published_rows():
    repo = _scratch_repo("endtoend")
    ledger = _FakeLedger()
    payload = s0.run_s0(_FakeEvaluator(), ledger, repo_root=repo, designs_per_condition=2)
    assert payload["charged"] == payload["attempts"] == 8 + contract.N_TEST_TASKS * 2
    assert payload["checks"]["cmte1_p0_reproduced"] is True
    assert payload["checks"]["new_conditions_valid"] is True
    assert payload["checks"]["charged_equals_attempts"] is True
    assert payload["checks"]["within_stage_cap"] is True
    assert payload["attempts"] <= contract.STAGE_BUDGETS["S0"]
    assert payload["split_fingerprint"]


def test_run_s0_refuses_to_run_when_the_carrier_drifted():
    repo = _scratch_repo("drift")
    drifted = _FakeEvaluator(cl_fn=lambda design, alpha, twist: 0.1 + 0.02 * alpha - 0.01 * twist + 1e-6)
    with pytest.raises(s0.S0Error, match="reproduce"):
        s0.run_s0(drifted, _FakeLedger(), repo_root=repo, designs_per_condition=2)


def test_load_published_rows_rejects_a_missing_file():
    with pytest.raises(s0.S0Error, match="missing"):
        s0.load_cmte1_p0_rows(os.path.join(REPO_ROOT, "_pytmp", "cmte2_s0_tests", "nowhere"))
