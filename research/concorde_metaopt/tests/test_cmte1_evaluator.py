"""CMTE1 evaluator tests: fixed alpha, frozen area, L = q S CL, twist reaches the solver.

These are the §9 checklist items that need the real aerodynamic path but not a
full campaign: each test solves one or two tiny VLM cases.
"""

from __future__ import annotations

import math
import os

import numpy as np
import pytest

from research.concorde_metaopt.cmte1 import contract, evaluator as ev_mod, geometry as geo_mod, tasks as task_mod

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
CONFIG = os.path.join(
    REPO_ROOT, "research", "concorde_metaopt", "configs", "design_space_12d_lifting_surfaces.yaml"
)


def _expanded_baseline_vector():
    """The 15 frozen-model entries: 12 design variables + 3 fixed fuselage values."""
    values = dict(contract.HELD_AT_BASELINE)
    values["tip_twist"] = 0.0  # superseded by the task condition, but still 15D-required
    for name in contract.ACTIVE_DESIGN_VARIABLES:
        values[name] = contract.DESIGN_BOUNDS[name][2]
    names = sorted(values)
    assert len(names) == 15, names
    return names, [values[name] for name in names]


@pytest.fixture(scope="module")
def evaluator():
    os.environ.setdefault("TEMP", os.path.join(REPO_ROOT, "_pytmp"))
    os.environ.setdefault("TMP", os.path.join(REPO_ROOT, "_pytmp"))
    return ev_mod.FixedAlphaEvaluator(REPO_ROOT, CONFIG)


def test_evaluate_returns_finite_cl_at_the_requested_alpha(evaluator):
    design = task_mod.sample_designs(1, seed=1)[0]
    record = evaluator.evaluate(design, alpha_deg=4.0, fixed_spanwise_twist_deg=0.0, task_id="t_eval")
    assert record["status"] == "VALID", record.get("diagnostics")
    assert math.isclose(record["alpha_deg"], 4.0, rel_tol=0.0, abs_tol=1e-12)
    assert math.isfinite(record["cl"]) and record["cl"] > 0.0
    # the objective is -CL so that the optimiser minimises
    assert record["objective"] == pytest.approx(-record["cl"], rel=0.0, abs=1e-12)
    assert record["objective_name"] == "-CL"


def test_reference_area_stays_at_the_frozen_value(evaluator):
    for index in range(3):
        design = task_mod.sample_designs(1, seed=10 + index)[0]
        record = evaluator.evaluate(design, alpha_deg=5.0, fixed_spanwise_twist_deg=0.5)
        assert record["status"] == "VALID", record.get("diagnostics")
        assert record["sref_m2"] == pytest.approx(contract.REFERENCE_AREA_M2, rel=0.0, abs=1e-6)


def test_lift_identity_l_equals_q_s_cl(evaluator):
    design = task_mod.sample_designs(1, seed=2)[0]
    record = evaluator.evaluate(design, alpha_deg=6.0, fixed_spanwise_twist_deg=-0.5)
    assert record["status"] == "VALID", record.get("diagnostics")
    relative = ev_mod.assert_lift_identity(record)
    assert relative <= 1e-9


def test_alpha_is_an_input_not_a_solved_quantity(evaluator):
    design = task_mod.sample_designs(1, seed=3)[0]
    low = evaluator.evaluate(design, alpha_deg=3.0, fixed_spanwise_twist_deg=0.0)
    high = evaluator.evaluate(design, alpha_deg=7.0, fixed_spanwise_twist_deg=0.0)
    assert low["status"] == "VALID" and high["status"] == "VALID"
    # the fixed-alpha path must not re-solve alpha to hit a lift target
    assert low["alpha_deg"] == 3.0 and high["alpha_deg"] == 7.0
    assert not low["alpha_solver_used"] and not high["alpha_solver_used"]
    assert high["cl"] > low["cl"]


def test_fixed_twist_reaches_the_solver(evaluator):
    design = task_mod.sample_designs(1, seed=4)[0]
    zero = evaluator.evaluate(design, alpha_deg=4.0, fixed_spanwise_twist_deg=0.0)
    twisted = evaluator.evaluate(design, alpha_deg=4.0, fixed_spanwise_twist_deg=2.0)
    assert zero["status"] == "VALID" and twisted["status"] == "VALID"
    assert all(math.isclose(v, 0.0, abs_tol=1e-12) for v in zero["wing_section_twists_deg"])
    assert all(math.isclose(v, 2.0, abs_tol=1e-12) for v in twisted["wing_section_twists_deg"])
    assert twisted["cl"] != pytest.approx(zero["cl"], abs=1e-9), "twist never reached the VLM"


def test_twist_changes_geometry_but_keeps_area():
    names, vector = _expanded_baseline_vector()
    flat = geo_mod.build_geometry_with_twist(names, vector, 0.0)
    twist = geo_mod.build_geometry_with_twist(names, vector, 3.0)
    assert flat.wing.area_m2 == pytest.approx(contract.REFERENCE_AREA_M2, abs=1e-6)
    assert twist.wing.area_m2 == pytest.approx(contract.REFERENCE_AREA_M2, abs=1e-6)
    assert twist.wing.tip_leading_edge_z_m != pytest.approx(flat.wing.tip_leading_edge_z_m)
    assert geo_mod.twist_reaches_solver(twist)


def test_evaluator_provenance_declares_the_contract(evaluator):
    provenance = evaluator.provenance()
    assert provenance["fixed_alpha_direct"] is True
    assert provenance["alpha_solver_used"] is False
    assert provenance["objective_name"] == "-CL"
    assert provenance["reference_area_contract_m2"] == pytest.approx(contract.REFERENCE_AREA_M2)
    assert provenance["mach"] == pytest.approx(contract.MACH)
