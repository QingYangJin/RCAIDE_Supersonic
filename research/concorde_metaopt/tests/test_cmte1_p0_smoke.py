"""P0 smoke regression tests driven by a stub evaluator (no physics)."""

from __future__ import annotations

import os
import sys

import pytest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract, ledger as ledger_mod, p0_smoke, tasks as tasks_mod

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(REPO_ROOT, "_pytmp", "cmte1_tests")


class _StubEvaluator:
    """Deterministic stand-in that mimics the real record shape."""

    def __init__(self, *, fail_every: int = 0):
        self.fail_every = int(fail_every)
        self.calls = 0

    def evaluate(self, design, *, alpha_deg, fixed_spanwise_twist_deg, task_id, purpose, ledger, stage, use_cache=False):
        self.calls += 1
        if ledger is not None and stage is not None:
            ledger.reserve(stage, note="stub")
        cl = 0.055 * float(alpha_deg) + 0.012 * float(fixed_spanwise_twist_deg) + 0.01 * float(design["aspect_ratio"])
        sref = contract.REFERENCE_AREA_M2
        q = 0.5 * 1.225 * (contract.MACH * 340.0) ** 2
        record = {
            "design": dict(design),
            "status": "VALID",
            "cl": cl,
            "objective": -cl,
            "objective_name": "-CL",
            "sref_m2": sref,
            "cref_m": 18.0,
            "bref_m": 25.6,
            "dynamic_pressure_pa": q,
            "lift_n": q * sref * cl,
            "wing_section_twists_deg": [float(fixed_spanwise_twist_deg)] * 4,
            "alpha_solver_used": False,
            "wall_seconds": 0.0,
            "diagnostics": [],
            "task_id": task_id,
        }
        if self.fail_every and self.calls % self.fail_every == 0:
            record["status"] = "FAILED"
            record.pop("lift_n")
        if ledger is not None and stage is not None:
            if record["status"] == "VALID":
                ledger.settle(stage=stage, record={"task_id": task_id}, counters={"fresh_solver_evaluations": 1}, wall_seconds={"solver": 0.0})
            else:
                ledger.settle(stage=stage, record={"task_id": task_id}, counters={"failed_attempts": 1}, outcome="FAILED")
        return record


_SEQ = [0]


def _next_seq():
    _SEQ[0] += 1
    return _SEQ[0]


@pytest.fixture()
def ledger_dir():
    root = os.path.join(_TMP_ROOT, "p0_smoke_%d_%d" % (os.getpid(), _next_seq()))
    os.makedirs(root, exist_ok=True)
    return root


def test_smoke_designs_star_with_the_true_baseline():
    designs = p0_smoke.smoke_designs(8)
    assert len(designs) == 8
    first = designs[0]
    for name, bounds in contract.DESIGN_BOUNDS.items():
        assert first[name] == pytest.approx(float(bounds[2]))
    unit_first = tasks_mod.design_feature(first)
    assert all(0.0 < value < 1.0 for value in unit_first)


def test_smoke_batch_charges_exactly_the_requested_evaluations(ledger_dir):
    ledger = ledger_mod.CMTE1Ledger(ledger_dir)
    payload = p0_smoke.run_p0_smoke(_StubEvaluator(), ledger, evaluations=32)
    summary = payload["summary"]
    assert summary["evaluations"] == 32
    assert summary["n_valid"] == 32 and summary["n_failed"] == 0
    assert summary["passed"] is True
    assert ledger.counters["evaluation_attempts_charged"] == 32
    assert ledger.per_stage_charged["P0"] == 32
    assert ledger.assert_consistent()["problems"] == []


def test_alpha_increases_cl_at_fixed_twist(ledger_dir):
    ledger = ledger_mod.CMTE1Ledger(ledger_dir)
    payload = p0_smoke.run_p0_smoke(_StubEvaluator(), ledger, evaluations=32)
    conditions = payload["summary"]["conditions"]
    twisted = {
        key: value for key, value in conditions.items() if value["fixed_spanwise_twist_deg"] == -1.0
    }
    assert len(twisted) >= 2
    ordered = sorted(twisted.values(), key=lambda item: item["alpha_deg"])
    for previous, current in zip(ordered, ordered[1:]):
        assert current["cl_mean"] > previous["cl_mean"]


def test_failed_rows_are_still_charged_and_fail_the_gate(ledger_dir):
    ledger = ledger_mod.CMTE1Ledger(ledger_dir)
    payload = p0_smoke.run_p0_smoke(_StubEvaluator(fail_every=4), ledger, evaluations=32)
    summary = payload["summary"]
    assert summary["n_failed"] > 0
    assert summary["checks"]["all_rows_valid"] is False
    assert summary["passed"] is False
    assert ledger.counters["evaluation_attempts_charged"] == 32
    assert ledger.counters["failed_attempts"] == summary["n_failed"]


def test_smoke_budget_must_divide_across_conditions(ledger_dir):
    ledger = ledger_mod.CMTE1Ledger(ledger_dir)
    with pytest.raises(p0_smoke.SmokeError):
        p0_smoke.run_p0_smoke(_StubEvaluator(), ledger, evaluations=30)
