"""A5 audit checks added for S5..S8 and the R reserve.

Every test builds the smallest artefact the check can honestly recompute and
then tampers with it, so a check that silently passes would be caught.
"""

from __future__ import annotations

import json
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte2 import contract
from research.concorde_metaopt.cmte2.scripts import audit_a5

_B_CP = (16, 32, 48, 64, 80, 96)


def _scratch(name):
    root = os.path.join(REPO_ROOT, "_pytmp", name)
    if os.path.isdir(root):
        shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root, exist_ok=True)
    return root


def _dump(path, payload):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
    return path


def _dump_rows(path, rows):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    return path


def _b_trajectory(task, group, *, bump=0.0, stage="S6"):
    anytime = dict((str(point), 0.1 + 0.001 * (point - 1) + bump) for point in _B_CP)
    return {
        "task_id": task,
        "group": group,
        "budget": 96,
        "anytime_best_cl": anytime,
        "best_cl": anytime["96"],
        "stage": stage,
    }


_BUMPS = {
    "B3_CMTE_SCORE_META": 0.02,
    "B1_JT_SCORE_META": 0.0,
    "B2_MAML_SCORE_META": 0.01,
}


def _write_s6(root, *, tasks=("t1", "t2"), stage="S6"):
    for task in tasks:
        for group, bump in _BUMPS.items():
            _dump(os.path.join(root, "%s__%s__7.json" % (task, group)), _b_trajectory(task, group, bump=bump, stage=stage))


def _s6_blocks(jt=0.02, maml=0.01):
    return {
        "CMTE_MINUS_JT": {"mean_difference": jt},
        "CMTE_MINUS_MAML": {"mean_difference": maml},
    }


def test_s6_primary_recompute_matches_the_published_family():
    root = _scratch("audit_s6_ok")
    _write_s6(root)
    analysis = _dump(os.path.join(root, "..", "s6_analysis.json"), {
        "stage": "S6",
        "contrasts": {
            "primary_best_cl": {"blocks": _s6_blocks()},
            "primary_anytime_area": {"blocks": _s6_blocks()},
        },
    })
    report = audit_a5.audit_s6_primary(root, analysis, expected_files=6)
    assert report["ok"] is True
    assert report["worst_abs_delta"] == pytest.approx(0.0, abs=1e-15)
    block = report["recomputed"]["primary_best_cl"]["CMTE_MINUS_JT"]
    assert block["mean_difference"] == pytest.approx(0.02, abs=1e-15)
    assert block["n_positive"] == 2
    assert block["n_negative"] == 0


def test_s6_primary_flags_a_disagreeing_analysis():
    root = _scratch("audit_s6_bad")
    _write_s6(root, tasks=("t1",))
    analysis = _dump(os.path.join(root, "..", "s6_analysis.json"), {
        "stage": "S6",
        "contrasts": {
            "primary_best_cl": {"blocks": _s6_blocks()},
            "primary_anytime_area": {"blocks": _s6_blocks(jt=0.5)},
        },
    })
    report = audit_a5.audit_s6_primary(root, analysis, expected_files=3)
    assert report["ok"] is False
    assert any("primary_anytime_area/CMTE_MINUS_JT" in problem for problem in report["problems"])


def test_s6_primary_flags_a_wrong_stage():
    root = _scratch("audit_s6_stage")
    _write_s6(root, tasks=("t1",), stage="S3B")
    analysis = _dump(os.path.join(root, "..", "s6_analysis.json"), {
        "stage": "S3B",
        "contrasts": {
            "primary_best_cl": {"blocks": _s6_blocks(jt=0.0, maml=0.0)},
            "primary_anytime_area": {"blocks": _s6_blocks(jt=0.0, maml=0.0)},
        },
    })
    report = audit_a5.audit_s6_primary(root, analysis, expected_files=3)
    assert report["ok"] is False
    assert any("expected S6" in problem for problem in report["problems"])


def _write_s7(root, *, a1_bump=0.03, stage="S7"):
    s7 = os.path.join(root, "s7")
    s6 = os.path.join(root, "s6")
    for task in ("t1", "t2"):
        _dump(os.path.join(s7, "trajectories", "%s__A1_B0__7.json" % (task,)), _b_trajectory(task, "A1_B0", bump=a1_bump, stage=stage))
        _dump(os.path.join(s7, "trajectories", "%s__A1_B1__7.json" % (task,)), _b_trajectory(task, "A1_B1", bump=a1_bump, stage=stage))
        _dump(os.path.join(s6, "trajectories", "%s__B0_GP_EI_REFERENCE__7.json" % (task,)), _b_trajectory(task, "B0_GP_EI_REFERENCE", bump=0.0, stage="S6"))
        _dump(os.path.join(s6, "trajectories", "%s__B3_CMTE_SCORE_META__7.json" % (task,)), _b_trajectory(task, "B3_CMTE_SCORE_META", bump=0.0, stage="S6"))
    blocks = {
        "INIT_EFFECT_AT_B0": {"mean_difference": a1_bump},
        "INIT_EFFECT_AT_B1": {"mean_difference": a1_bump},
        "INTERACTION": {"mean_difference": 0.0},
    }
    return _dump(os.path.join(s7, "s7_analysis.json"), {
        "stage": "S7",
        "contrasts": {"best_cl": {"blocks": blocks}, "anytime_area": {"blocks": blocks}},
    })


def test_s7_family_recompute_matches_the_published_family():
    root = _scratch("audit_s7_ok")
    analysis = _write_s7(root)
    report = audit_a5.audit_s7_family(os.path.join(root, "s7"), os.path.join(root, "s6"), analysis)
    assert report["ok"] is True
    assert report["worst_abs_delta"] == pytest.approx(0.0, abs=1e-15)
    block = report["recomputed"]["best_cl"]["INIT_EFFECT_AT_B0"]
    assert block["mean_difference"] == pytest.approx(0.03, abs=1e-15)
    assert report["recomputed"]["best_cl"]["INTERACTION"]["mean_difference"] == pytest.approx(0.0, abs=1e-15)


def test_s7_family_flags_a_disagreeing_interaction():
    root = _scratch("audit_s7_bad")
    analysis = _write_s7(root)
    payload = audit_a5._json(analysis)
    payload["contrasts"]["anytime_area"]["blocks"]["INTERACTION"]["mean_difference"] = 0.25
    _dump(analysis, payload)
    report = audit_a5.audit_s7_family(os.path.join(root, "s7"), os.path.join(root, "s6"), analysis)
    assert report["ok"] is False
    assert any("anytime_area/INTERACTION" in problem for problem in report["problems"])


_S8_COMPONENTS = {
    "ARM_BEST_MULTI_LATTICE": (2, 2, 1),
    "FINAL_CANDIDATE_GEOMETRY": (2, 1),
    "SPOT_CHECK_GEOMETRY": (1,),
}


def _write_s8(root, *, charged=7):
    rows = [
        {"task_id": "t1", "label": "CMTE_FINAL", "status": "VALID", "cl": 0.3, "lattice": "20x10", "design_key": "k1"},
        {"task_id": "t1", "label": "CMTE_FINAL_ALT", "status": "VALID", "cl": 0.31, "lattice": "28x14", "design_key": "k1"},
        {"task_id": "t2", "label": "CMTE_FINAL", "status": "VALID", "cl": 0.2, "lattice": "20x10", "design_key": "k2"},
        {"task_id": "t2", "label": "CMTE_FINAL_ALT", "status": "VALID", "cl": 0.21, "lattice": "28x14", "design_key": "k2"},
    ]
    _dump_rows(os.path.join(root, "rows_arm_best_multi_lattice.jsonl"), rows)
    entries = [
        {"path": "a.vsp3", "checks": {"sref_rel_diff": 1e-9, "bref_rel_diff": 1e-9}},
        {"path": "b.vsp3", "checks": {"sref_rel_diff": 2e-9, "bref_rel_diff": 2e-9}},
        {"path": "c.vsp3", "checks": {"sref_rel_diff": 1e-9, "bref_rel_diff": 1e-9}},
    ]
    _dump(os.path.join(root, "geometry", "index.json"), {"entries": entries})
    summary = {
        "charged": charged,
        "components": {
            "ARM_BEST_MULTI_LATTICE": {"requested": 4, "charged": 4},
            "FINAL_CANDIDATE_GEOMETRY": {"requested": 2, "charged": 2},
            "SPOT_CHECK_GEOMETRY": {"requested": 1, "charged": 1},
        },
    }
    return _dump(os.path.join(root, "s8_summary.json"), summary)


def test_s8_components_recompute_the_frozen_factorisation():
    root = _scratch("audit_s8_ok")
    summary = _write_s8(root)
    report = audit_a5.audit_s8_components(root, summary, components=_S8_COMPONENTS, expected_charge=7)
    assert report["ok"] is True
    assert report["detail"]["ARM_BEST_MULTI_LATTICE"]["rows"] == 4
    assert report["detail"]["geometry"]["entries"] == 3


def test_s8_components_flag_a_missing_row():
    root = _scratch("audit_s8_short")
    summary = _write_s8(root)
    _dump_rows(os.path.join(root, "rows_arm_best_multi_lattice.jsonl"), [{"task_id": "t1", "label": "X", "status": "VALID", "cl": 0.3}])
    report = audit_a5.audit_s8_components(root, summary, components=_S8_COMPONENTS, expected_charge=7)
    assert report["ok"] is False
    assert any("holds 1 rows" in problem for problem in report["problems"])


def test_s8_components_flag_a_bad_reference_area():
    root = _scratch("audit_s8_area")
    summary = _write_s8(root)
    _dump(os.path.join(root, "geometry", "index.json"), {"entries": [
        {"path": "a.vsp3", "checks": {"sref_rel_diff": 1e-3, "bref_rel_diff": 1e-9}},
        {"path": "b.vsp3", "checks": {"sref_rel_diff": 1e-9, "bref_rel_diff": 1e-9}},
        {"path": "c.vsp3", "checks": {"sref_rel_diff": 1e-9, "bref_rel_diff": 1e-9}},
    ]})
    report = audit_a5.audit_s8_components(root, summary, components=_S8_COMPONENTS, expected_charge=7)
    assert report["ok"] is False
    assert any("Sref relative deviation" in problem for problem in report["problems"])


def test_s8_components_flag_a_wrong_charge():
    root = _scratch("audit_s8_charge")
    summary = _write_s8(root, charged=99)
    report = audit_a5.audit_s8_components(root, summary, components=_S8_COMPONENTS, expected_charge=7)
    assert report["ok"] is False
    assert any("S8 charged" in problem for problem in report["problems"])


def _r_allowance():
    return dict((name, int(contract._product(factors))) for name, factors in contract.R_COMPONENTS.items())


def _write_r(root, *, reserve, registered, summary_charged):
    _dump_rows(os.path.join(root, "ledger", "ledger.jsonl"), [
        {"_kind": "reserve", "stage": "R", "n": reserve},
        {"_kind": "settle", "stage": "R"},
    ])
    _dump_rows(os.path.join(root, "r", "book", "r_withdrawals.jsonl"), [
        {"purpose": "MECHANISM_DEVELOPMENT", "count": registered},
    ])
    limits = _r_allowance()
    summary = {
        "stage": "R",
        "charged": summary_charged,
        "withdrawals": {
            "allowance": limits,
            "used": {"MECHANISM_DEVELOPMENT": registered},
            "allowance_total": int(sum(limits.values())),
        },
    }
    return _dump(os.path.join(root, "r", "r_summary.json"), summary)


def test_r_book_accepts_a_consistent_book():
    root = _scratch("audit_r_ok")
    _write_r(root, reserve=64, registered=64, summary_charged=64)
    report = audit_a5.audit_r_book(root)
    assert report["ok"] is True
    assert report["registered"] == 64
    assert report["ledger_charged"] == 64


def test_r_book_flags_an_unregistered_charge():
    root = _scratch("audit_r_bad")
    _write_r(root, reserve=64, registered=32, summary_charged=64)
    report = audit_a5.audit_r_book(root)
    assert report["ok"] is False
    assert any("withdrawal book records 32" in problem for problem in report["problems"])


def test_r_book_flags_an_overdrawn_purpose():
    root = _scratch("audit_r_over")
    _write_r(root, reserve=4000, registered=4000, summary_charged=4000)
    report = audit_a5.audit_r_book(root)
    assert report["ok"] is False
    assert any("MECHANISM_DEVELOPMENT withdrew 4000" in problem for problem in report["problems"])


def test_run_audit_skips_the_unbuilt_stages():
    root = _scratch("audit_run_empty")
    report = audit_a5.run_audit(root)
    names = dict((entry.get("check"), entry.get("status")) for entry in report["checks"])
    for name in ("S6_PRIMARY", "S7_FAMILY", "S8_COMPONENTS", "R_BOOK"):
        assert name in names
        assert names[name] == "skipped"
