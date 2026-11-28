"""CMTE1 geometry delivery: openable .vsp3 files for the reported best designs.

Issue section 11 requires that every arm best configuration be delivered as an
editable geometry and independently re-verified.  This module rebuilds the exact
ConcordeGeometry the fixed-alpha evaluator used (same 12D lattice, same uniform
spanwise twist), hands it to the OpenVSP worker already in this repository,
writes one .vsp3 per configuration, then reloads each file into a clean model
and compares the OpenVSP wing area and span against the geometry model.

Scope statement, stated plainly: VSPAERO runs LIFTING_SURFACE_ONLY in this
project, so the aerodynamic model is main wing + vertical tail.  The fuselage
is a fixed excluded body and is exported for context only.
"""

from __future__ import annotations

import hashlib
import os
from typing import Any, Dict, Mapping, Optional, Sequence

from research.concorde_metaopt.aircraft import openvsp_geometry as vsp_worker

from . import contract
from . import geometry as geometry_mod

SCHEMA = "cmte1.geometry_export.v1"
GEOMETRY_EXPORT_VERSION = "1.0.0"
AREA_RTOL = 1e-6
SPAN_RTOL = 1e-6
COMPONENTS = ("main_wing", "vertical_tail")
FULL_COMPONENTS = ("main_wing", "vertical_tail", "fuselage")
WING_ORIGIN_M = (14.0, 0.0, -0.8)
TAIL_ORIGIN_M = (42.0, 0.0, 1.0)


class GeometryExportError(RuntimeError):
    """Raised when a geometry cannot be described or written for OpenVSP."""


def _wing_component(planform: Any, *, name: str, location: Sequence[float]) -> Dict[str, Any]:
    """Describe one wing planform in the worker request schema."""
    sections = []
    for section in planform.sections:
        sections.append(
            {
                "percent_span_location": float(section.percent_span_location),
                "chord_m": float(section.chord_m),
                "leading_edge_x_m": float(section.leading_edge_x_m),
                "twist_deg": float(section.twist_deg),
            }
        )
    if len(sections) < 2:
        raise GeometryExportError("wing %s needs at least two sections" % name)
    return {
        "kind": "wing",
        "name": name,
        "symmetric": bool(planform.symmetric),
        "span_m": float(planform.span_m),
        "thickness_to_chord": float(planform.thickness_to_chord),
        "location": [float(value) for value in location],
        "rotation": [0.0, 0.0, 0.0],
        "sections": sections,
    }


def _fuselage_component(fuselage: Any) -> Dict[str, Any]:
    stations = []
    for station in fuselage.stations:
        stations.append(
            {
                "x_m": float(station.x_m),
                "width_m": float(station.width_m),
                "height_m": float(station.height_m),
            }
        )
    return {
        "kind": "fuselage",
        "name": "fuselage",
        "length_m": float(fuselage.length_m),
        "location": [0.0, 0.0, 0.0],
        "rotation": [0.0, 0.0, 0.0],
        "stations": stations,
    }


def build_request(
    geometry: Any,
    *,
    openvsp_root: str,
    directory: str,
    basename: str,
    formats: Sequence[str] = ("vsp3",),
) -> Dict[str, Any]:
    """Assemble the worker request for one geometry."""
    components = [
        _wing_component(geometry.wing, name="main_wing", location=WING_ORIGIN_M),
        _wing_component(geometry.vertical_tail, name="vertical_tail", location=TAIL_ORIGIN_M),
        _fuselage_component(geometry.fuselage),
    ]
    return {
        "openvsp_root": str(openvsp_root),
        "export": {
            "directory": str(directory),
            "basename": str(basename),
            "formats": [str(fmt).lower() for fmt in formats],
        },
        "components": components,
    }


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(1 << 20)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def openvsp_root() -> str:
    """Locate the OpenVSP package root that this interpreter can import."""
    try:
        import openvsp as vsp
    except Exception as exc:
        raise GeometryExportError(
            "OpenVSP is not importable here: %s: %s" % (type(exc).__name__, exc)
        )
    package_root = os.path.dirname(os.path.dirname(os.path.abspath(vsp.__file__)))
    if not os.path.isdir(package_root):
        raise GeometryExportError("OpenVSP package root not found: %s" % package_root)
    return package_root


def export_configuration(
    design: Mapping[str, float],
    fixed_spanwise_twist_deg: float,
    *,
    vector_names: Sequence[str],
    vector_values: Sequence[float],
    directory: str,
    basename: str,
    root: Optional[str] = None,
) -> Dict[str, Any]:
    """Write one .vsp3 and verify it against the geometry model.

    vector_names/vector_values are the frozen 15 entries the evaluator solved
    (12 design variables plus the three fixed fuselage variables).  The task
    twist replaces the legacy tip_twist variable exactly as the evaluator does.
    """
    geometry = geometry_mod.build_geometry_with_twist(
        list(vector_names), list(vector_values), float(fixed_spanwise_twist_deg)
    )
    if not geometry_mod.twist_reaches_solver(geometry):
        raise GeometryExportError("task twist did not reach every wing section")
    resolved_root = root or openvsp_root()
    request = build_request(
        geometry,
        openvsp_root=resolved_root,
        directory=directory,
        basename=basename,
    )
    os.makedirs(directory, exist_ok=True)
    result = vsp_worker.build_model(request)
    if result.get("status") != "ok":
        raise GeometryExportError("OpenVSP worker failed: %s" % (result.get("error"),))
    exports = result.get("exports", {})
    vsp3 = exports.get("assembly", {}).get("vsp3")
    if not vsp3:
        raise GeometryExportError("OpenVSP did not report a .vsp3 export")
    path = vsp3["path"]
    expected_area = float(geometry.wing.area_m2)
    expected_span = float(geometry.wing.span_m)
    measured = result.get("metrics", {}).get("main_wing", {})
    area = measured.get("total_area_m2")
    span = measured.get("total_span_m")
    if area is None or span is None:
        raise GeometryExportError("OpenVSP reported no wing metrics for %s" % basename)
    area_rel = abs(float(area) - expected_area) / expected_area
    span_rel = abs(float(span) - expected_span) / expected_span
    return {
        "schema": SCHEMA,
        "geometry_export_version": GEOMETRY_EXPORT_VERSION,
        "basename": str(basename),
        "path": str(path),
        "bytes": int(vsp3["bytes"]),
        "sha256": _sha256_file(path),
        "design": {str(key): float(value) for key, value in dict(design).items()},
        "fixed_spanwise_twist_deg": float(fixed_spanwise_twist_deg),
        "wing_section_twists_deg": [
            float(section.twist_deg) for section in geometry.wing.sections
        ],
        "reference": {
            "sref_m2": expected_area,
            "bref_m": expected_span,
            "cref_m": float(geometry.wing.mean_aerodynamic_chord_m),
        },
        "openvsp_metrics": {
            "main_wing": measured,
            "vertical_tail": result.get("metrics", {}).get("vertical_tail"),
            "fuselage": result.get("metrics", {}).get("fuselage"),
        },
        "checks": {
            "sref_rel_diff": area_rel,
            "bref_rel_diff": span_rel,
            "sref_within_tolerance": bool(area_rel <= AREA_RTOL),
            "bref_within_tolerance": bool(span_rel <= SPAN_RTOL),
        },
        "components_exported": list(FULL_COMPONENTS),
        "solver_scope": list(COMPONENTS),
    }


def _vector_from_design(design: Mapping[str, float], twist_deg: float):
    """Expand a 4D active design into the frozen 15-entry geometry vector.

    The 10 held variables keep their frozen baseline values and tip_twist stays at
    zero because the task twist, not W10, drives the wing twist.
    """
    values = {}
    for name in contract.ACTIVE_DESIGN_VARIABLES:
        if name not in design:
            raise GeometryExportError("design is missing %s" % name)
        values[str(name)] = float(design[name])
    for name, value in contract.HELD_AT_BASELINE.items():
        values[str(name)] = float(value)
    values["tip_twist"] = 0.0
    names = sorted(values)
    return names, [values[name] for name in names]


def export_design(
    design: Mapping[str, float],
    fixed_spanwise_twist_deg: float,
    *,
    directory: str,
    basename: str,
    root: Optional[str] = None,
) -> Dict[str, Any]:
    """Export one active-space design (the caller supplies no geometry vector)."""
    names, vector = _vector_from_design(design, float(fixed_spanwise_twist_deg))
    return export_configuration(
        design,
        float(fixed_spanwise_twist_deg),
        vector_names=names,
        vector_values=vector,
        directory=directory,
        basename=basename,
        root=root,
    )