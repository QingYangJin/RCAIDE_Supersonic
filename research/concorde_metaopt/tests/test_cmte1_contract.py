"""Zero-aerodynamics tests for the CMTE1 contract, ledger and geometry mapping.

These tests must pass in under a second and must never build a vehicle: they are
the gate that protects the 100,000 evaluation budget from a broken bookkeeping
layer.
"""

from __future__ import annotations

import json
import math
import os
import sys

import pytest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract

_TMP_ROOT = os.environ.get("CMTE1_TEST_TMP") or os.path.join(REPO_ROOT, "_pytmp", "cmte1_tests")


@pytest.fixture()
def ledger_dir():
    """A writable scratch directory; pytest's tmp_path is unusable on this host."""
    os.makedirs(_TMP_ROOT, exist_ok=True)
    path = os.path.join(_TMP_ROOT, "ledger_%d_%d" % (os.getpid(), _next_seq()))
    os.makedirs(path, exist_ok=True)
    return path


_SEQ = [0]


def _next_seq():
    _SEQ[0] += 1
    return _SEQ[0]
from research.concorde_metaopt.cmte1.geometry import (
    build_geometry_with_twist,
    twist_reaches_solver,
    wing_twist_signature,
)
from research.concorde_metaopt.cmte1.ledger import CMTE1Ledger, StageBudgetExceeded


def test_contract_budget_sums_to_one_hundred_thousand():
    total = contract.validate_budget()
    assert total == 100000
    assert len(contract.STAGE_BUDGETS) == 9


def test_stage_formulas_multiply_out_to_their_caps():
    formulas = {
        "P1": 32 * 256 + 8 * 256,
        "P2": 24 * 128,
        "P3": 8 * 7 * 2 * 32,
        "P4": 24 * 7 * 5 * 64,
        "P5": 6 * 2 * 3 * 2 * 128,
        "P6": 12 * 6 * 2 * 96,
    }
    for stage, value in formulas.items():
        assert value == contract.STAGE_BUDGETS[stage], stage


def test_ledger_reserve_charges_before_and_never_refunds(ledger_dir):
    ledger = CMTE1Ledger(ledger_dir)
    ledger.reserve("P0")
    ledger.reserve("P0")
    assert ledger.per_stage_charged["P0"] == 2
    assert ledger.counters["evaluation_attempts_charged"] == 2
    ledger.settle(stage="P0", record={"status": "FAILED"}, counters={"failed_attempts": 1}, outcome="FAILED")
    assert ledger.counters["failed_attempts"] == 1
    assert ledger.counters["evaluation_attempts_charged"] == 2
    assert ledger.remaining("P0") == contract.STAGE_BUDGETS["P0"] - 2


def test_ledger_refuses_a_stage_that_would_break_its_cap(ledger_dir):
    ledger = CMTE1Ledger(ledger_dir, stage_caps={"P0": 3, "P1": 10240, "P2": 3072,
                                                "P3": 3584, "P4": 53760, "P5": 9216,
                                                "P6": 13824, "P7": 1536, "R": 3744})
    ledger.reserve("P0", n=3)
    with pytest.raises(StageBudgetExceeded):
        ledger.reserve("P0")


def test_ledger_refuses_a_campaign_that_would_break_the_total(ledger_dir):
    caps = dict(contract.STAGE_BUDGETS)
    ledger = CMTE1Ledger(ledger_dir, stage_caps=caps, total_cap=2)
    ledger.reserve("P0", n=2)
    with pytest.raises(StageBudgetExceeded):
        ledger.reserve("R")


def test_ledger_is_hash_chained_and_replays(ledger_dir):
    ledger = CMTE1Ledger(ledger_dir)
    for _ in range(4):
        ledger.reserve("R")
    last = ledger.last_hash
    reopened = CMTE1Ledger(ledger_dir)
    assert reopened.last_hash == last
    assert reopened.counters["evaluation_attempts_charged"] == 4
    rows = [json.loads(line) for line in open(reopened.ledger_path, encoding="utf-8")]
    assert len(rows) == 4
    for previous, row in zip(rows, rows[1:]):
        assert row["_prev"] == previous["_hash"]


def test_ledger_shard_seals_at_the_configured_cadence(ledger_dir):
    ledger = CMTE1Ledger(ledger_dir, shard_every=3)
    for _ in range(3):
        ledger.reserve("R")
    shards = os.listdir(ledger.shard_dir)
    assert len(shards) == 1
    payload = json.load(open(os.path.join(ledger.shard_dir, shards[0]), encoding="utf-8"))
    assert payload["rows"] == 3
    assert len(payload["sha256"]) == 64


def test_ledger_consistency_identity(ledger_dir):
    ledger = CMTE1Ledger(ledger_dir)
    ledger.reserve("P0", n=3)
    ledger.reserve("P1", n=5)
    report = ledger.assert_consistent()
    assert report["charged"] == 8
    assert report["stage_sum"] == 8


def _expanded_baseline(twist_deg):
    from research.concorde_metaopt.aircraft.design_space import load_design_space

    space = load_design_space()
    values = space.full_baseline_dict()
    names = [name for name in values]
    values["fixed_spanwise_twist_deg"] = twist_deg
    return space, values


def test_uniform_twist_reaches_every_section():
    from research.concorde_metaopt.aircraft.design_space import load_design_space

    space = load_design_space()
    baseline = space.full_baseline_dict()
    expanded = space.expand(baseline)
    names = tuple(expanded)
    vector = tuple(expanded.values())
    geometry = build_geometry_with_twist(names, vector, 1.5)
    assert twist_reaches_solver(geometry)
    assert [round(s.twist_deg, 9) for s in geometry.wing.sections] == [1.5, 1.5, 1.5, 1.5]
    assert wing_twist_signature(1.5) == (1.5, 1.5, 1.5, 1.5)


def test_uniform_twist_changes_geometry_not_just_provenance():
    from research.concorde_metaopt.aircraft.design_space import load_design_space

    space = load_design_space()
    baseline = space.full_baseline_dict()
    expanded = space.expand(baseline)
    flat = build_geometry_with_twist(tuple(expanded), tuple(expanded.values()), 0.0)
    tilted = build_geometry_with_twist(tuple(expanded), tuple(expanded.values()), 2.0)
    assert flat.wing.tip_leading_edge_z_m != tilted.wing.tip_leading_edge_z_m
    assert flat.wing.area_m2 == pytest.approx(tilted.wing.area_m2, rel=0, abs=1e-12)
    assert flat.wing.area_m2 == pytest.approx(contract.REFERENCE_AREA_M2, abs=1e-6)


def test_area_stays_frozen_across_the_active_subspace():
    from research.concorde_metaopt.aircraft.design_space import load_design_space

    space = load_design_space()
    corners = [
        {"aspect_ratio": 1.50, "sweep_1": 62.0, "span_location_2": 0.35, "chord_ratio_2": 0.30},
        {"aspect_ratio": 2.20, "sweep_1": 72.0, "span_location_2": 0.58, "chord_ratio_2": 0.50},
    ]
    for corner in corners:
        values = space.full_baseline_dict()
        values.update(corner)
        expanded = space.expand(values)
        geometry = build_geometry_with_twist(tuple(expanded), tuple(expanded.values()), 0.0)
        assert geometry.wing.area_m2 == pytest.approx(contract.REFERENCE_AREA_M2, abs=1e-6)
