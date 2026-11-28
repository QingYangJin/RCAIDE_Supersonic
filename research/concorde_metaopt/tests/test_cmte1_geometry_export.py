"""Tests for the CMTE1 geometry delivery module (no solver, real OpenVSP write)."""
from __future__ import annotations

import json
import os
import shutil

import pytest

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import geometry_export as gx

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
_TMP = os.path.join(_REPO, "_pytmp", "cmte1_geometry_export_tests")


def _fresh(tag):
    path = os.path.join(_TMP, tag)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def _baseline_design():
    return {name: float(contract.DESIGN_BOUNDS[name][2])
            for name in contract.ACTIVE_DESIGN_VARIABLES}


def test_vector_from_design_uses_the_frozen_held_values():
    names, vector = gx._vector_from_design(_baseline_design(), 1.5)
    assert len(names) == 15 and len(vector) == 15
    values = dict(zip(names, vector))
    for name, expected in contract.HELD_AT_BASELINE.items():
        assert values[name] == pytest.approx(float(expected))
    assert values["tip_twist"] == 0.0
    for name in contract.ACTIVE_DESIGN_VARIABLES:
        assert values[name] == pytest.approx(float(contract.DESIGN_BOUNDS[name][2]))


def test_vector_from_design_rejects_missing_active_variable():
    design = _baseline_design()
    design.pop("sweep_1")
    with pytest.raises(gx.GeometryExportError):
        gx._vector_from_design(design, 0.0)


def test_build_request_describes_all_three_components():
    from research.concorde_metaopt.cmte1 import geometry as geometry_mod

    names, vector = gx._vector_from_design(_baseline_design(), 2.0)
    geometry = geometry_mod.build_geometry_with_twist(names, vector, 2.0)
    request = gx.build_request(
        geometry, openvsp_root="unused", directory="unused", basename="unused"
    )
    kinds = [component["kind"] for component in request["components"]]
    assert kinds == ["wing", "wing", "fuselage"]
    assert [component["name"] for component in request["components"]] == list(gx.FULL_COMPONENTS)
    wing = request["components"][0]
    assert len(wing["sections"]) == 4
    assert all(section["twist_deg"] == pytest.approx(2.0) for section in wing["sections"])


def test_export_design_writes_an_openable_vsp3_with_matching_reference_area():
    pytest.importorskip("openvsp")
    directory = _fresh("export")
    record = gx.export_design(
        _baseline_design(),
        1.5,
        directory=directory,
        basename="probe",
    )
    assert os.path.isfile(record["path"])
    assert record["bytes"] > 10000
    assert len(record["sha256"]) == 64
    assert record["checks"]["sref_within_tolerance"] is True
    assert record["checks"]["bref_within_tolerance"] is True
    assert record["reference"]["sref_m2"] == pytest.approx(contract.REFERENCE_AREA_M2, abs=1e-6)
    assert record["wing_section_twists_deg"] == pytest.approx([1.5, 1.5, 1.5, 1.5])


def test_export_is_deterministic_for_the_same_design():
    pytest.importorskip("openvsp")
    directory = _fresh("repeat")
    first = gx.export_design(_baseline_design(), 1.5, directory=directory, basename="a")
    second = gx.export_design(_baseline_design(), 1.5, directory=directory, basename="b")
    assert first["reference"] == second["reference"]
    assert first["checks"]["sref_rel_diff"] == pytest.approx(second["checks"]["sref_rel_diff"])


def test_export_reports_a_changed_geometry_as_a_new_span():
    pytest.importorskip("openvsp")
    directory = _fresh("span")
    narrow = _baseline_design()
    narrow["aspect_ratio"] = float(contract.DESIGN_BOUNDS["aspect_ratio"][0])
    wide = _baseline_design()
    wide["aspect_ratio"] = float(contract.DESIGN_BOUNDS["aspect_ratio"][1])
    first = gx.export_design(narrow, 0.0, directory=directory, basename="narrow")
    second = gx.export_design(wide, 0.0, directory=directory, basename="wide")
    assert second["reference"]["bref_m"] > first["reference"]["bref_m"]
    assert first["reference"]["sref_m2"] == pytest.approx(second["reference"]["sref_m2"], abs=1e-6)
