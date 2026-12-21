"""OpenVSP dimensions and reference quantities for the parameterized v4 airframe."""

from dataclasses import dataclass
from hashlib import sha256
from math import comb
from xml.etree import ElementTree

import numpy as np

from .tail_surfaces import TailFoil, TailSurface
from .wing_cst import chord_stations


def _value(node, name):
    entry = node.find(name)
    if entry is None or "Value" not in entry.attrib:
        raise ValueError(f"Missing OpenVSP value {name}")
    value = float(entry.attrib["Value"])
    if not np.isfinite(value):
        raise ValueError(f"Nonfinite OpenVSP value {name}")
    return value


@dataclass(frozen=True)
class VspWing:
    leading: tuple
    chords: tuple
    sref: float
    bref: float
    cref: float
    moment_origin: tuple
    stored_reference: dict

    def section(self, y):
        xyz = np.asarray(self.leading)
        return (float(np.interp(y, xyz[:, 1], xyz[:, 0])), y,
                float(np.interp(y, xyz[:, 1], xyz[:, 2])))


def read_v4(path, expected_hash):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected_hash:
        raise ValueError("VSP source changed during baseline read")
    root = ElementTree.fromstring(data)

    def component(name):
        matches = [item for item in root.findall("./Vehicle/Geom")
                   if item.findtext("ParmContainer/Name") == name]
        if len(matches) != 1:
            raise ValueError(f"Expected one OpenVSP geometry {name}")
        return matches[0]

    wing = component("main_wing")
    parms = wing.find("ParmContainer")
    if any(_value(parms, f"XForm/{axis}_Rotation") for axis in "XYZ") or any(
            _value(parms, f"WingGeom/{flag}") for flag in
            ("RelativeDihedralFlag", "RelativeTwistFlag", "RotateAirfoilMatchDideralFlag")):
        raise ValueError("Unsupported transformed or relative OpenVSP wing")
    origin = tuple(_value(parms, f"XForm/{axis}_Location") for axis in "XYZ")
    if _value(parms, "Sym/Sym_Planar_Flag") != 2:
        raise ValueError("Expected an XZ-symmetric OpenVSP wing")
    sections = wing.findall("./WingGeom/XSecSurf/XSec/ParmContainer/XSec")[1:]
    if not sections:
        raise ValueError("OpenVSP wing has no spanwise sections")
    chords = [_value(sections[0], "Root_Chord")]
    leading = [origin]
    for section in sections:
        if _value(section, "Twist") or not np.isclose(_value(section, "Root_Chord"), chords[-1]):
            raise ValueError("Expected continuous chords and zero VSP twist")
        span = _value(section, "Span")
        projected = _value(section, "ProjectedSpan")
        chords.append(_value(section, "Tip_Chord"))
        sweep = np.deg2rad(_value(section, "Sweep"))
        offset = (_value(section, "Sweep_Location") * (chords[-2] - chords[-1]))
        dihedral = np.deg2rad(_value(section, "Dihedral"))
        if projected <= 0 or not np.isclose(projected, span * np.cos(dihedral)):
            raise ValueError("VSP section projected span is inconsistent")
        x, y, z = leading[-1]
        leading.append((float(x + span * np.tan(sweep) + offset), y + projected,
                        float(z + span * np.sin(dihedral))))
    sref = _value(parms, "WingGeom/TotalArea")
    bref = _value(parms, "WingGeom/TotalProjectedSpan")
    cref = _value(parms, "WingGeom/TotalChord")
    if not np.isclose(bref, 2 * (leading[-1][1] - origin[1])) or not np.isclose(
            _value(parms, "BBox/Y_Len"), 2 * leading[-1][1]):
        raise ValueError("VSP wing stations do not match span or lateral box")
    analysis = root.find("./VSPAEROSettings/ParmContainer/VSPAERO")
    stored = {name: _value(analysis, name) for name in ("RefFlag", "Sref", "bref", "cref",
                                                       "Xcg", "Ycg", "Zcg")}
    point = tuple(stored[f"{axis}cg"] for axis in "XYZ")
    body = component("fuselage_2")
    bounds = {name: _value(body, f"ParmContainer/BBox/{name}") for name in
              ("X_Min", "X_Len", "Y_Len", "Z_Min", "Z_Len")}
    stations = tuple(sorted(_value(section, "XLocPercent") for section in
                            body.findall("./FuselageGeom/XSecSurf/XSec/ParmContainer/XSec")))
    if len(stations) < 4:
        raise ValueError("Expected fuselage stations in Ma35v4")
    return VspWing(tuple(leading), tuple(chords), sref, bref, cref, point, stored), bounds, stations


def _tail_foil(curve):
    params = curve.find("ParmContainer")
    chord_group = params.find("XSecCurve")
    if any(_value(chord_group, key) for key in ("Invert", "ShiftLE", "Theta")) or not np.isclose(
            _value(chord_group, "Scale"), 1):
        raise ValueError("Unsupported transformed VSP tail airfoil")
    file_section = curve.find("FileAirfoil")
    if file_section is not None:
        upper, lower = (np.array([float(v) for v in file_section.findtext(key).split(",")
                                  if v.strip()]).reshape(-1, 3)
                        for key in ("UpperPnts", "LowerPnts"))
        apex = upper[np.argmax(upper[:, 1])]
        floor = lower[np.argmin(lower[:, 1])]
        if not np.isclose(apex[0], floor[0], atol=1e-8):
            raise ValueError("Double-wedge tail profiles must share one thickness station")
        foil = TailFoil((float(apex[1]),), (float(floor[1]),), float(apex[0]))
        error = max(np.max(np.abs(points[:, 1] - foil.ordinates(points[:, 0])[side]))
                    for side, points in enumerate((upper, lower)))
        if error > 6e-7:
            raise ValueError("Source file airfoil is not represented by the two CST wedge panels")
        return foil, file_section.findtext("AirfoilName"), float(error)

    if curve.findtext("XSecCurve/Type") != "7" or _value(chord_group, "Camber") or not _value(
            chord_group, "SharpTEFlag"):
        raise ValueError("Expected a sharp-TE symmetric NACA four-digit tail section")
    thickness = _value(chord_group, "ThickChord")
    x = chord_stations(401)[1:-1]
    target = 5 * thickness * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2
                              + 0.2843 * x**3 - 0.1036 * x**4)
    basis = np.column_stack([comb(5, i) * x**i * (1 - x)**(5 - i) for i in range(6)])
    weights = np.linalg.lstsq((np.sqrt(x) * (1 - x))[:, None] * basis, target, rcond=None)[0]
    foil = TailFoil(tuple(weights), tuple(-weights))
    error = np.max(np.abs(foil.ordinates(x)[0] - target))
    return foil, f"NACA 00{100 * thickness:02.0f}, sharp trailing edge", float(error)


def read_v4_tail(path, expected_hash):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected_hash:
        raise ValueError("VSP source changed during tail baseline read")
    root = ElementTree.fromstring(data)
    surfaces, references = [], {}
    for source_name, name in (("vertical_stabilizer", "vertical_tail"), ("Fin", "ventral_fin")):
        matches = root.findall(f"./Vehicle/Geom/ParmContainer[Name='{source_name}']/..")
        if len(matches) != 1 or matches[0].findtext("GeomBase/ParentID") != "NONE":
            raise ValueError(f"Expected one standalone VSP tail geometry: {source_name}")
        geom, = matches
        params = geom.find("ParmContainer")
        unsupported = ("XForm/Y_Rotation", "XForm/Z_Rotation", "Sym/Sym_Axial_Flag",
                       "Attach/Rots_Attach_Flag", "Attach/Trans_Attach_Flag",
                       "WingGeom/RelativeDihedralFlag", "WingGeom/RelativeTwistFlag",
                       "WingGeom/RotateAirfoilMatchDideralFlag")
        if any(_value(params, key) for key in unsupported) or _value(params, "Sym/Sym_Planar_Flag") != 2:
            raise ValueError(f"Unsupported symmetry or transform for VSP tail {source_name}")
        origin = tuple(_value(params, f"XForm/{axis}_Location") for axis in "XYZ")
        cant = _value(params, "XForm/X_Rotation")
        leading_x, span_m, chords, foils, names, errors = [0.], [0.], [], [], [], []
        for i, station in enumerate(geom.findall("./WingGeom/XSecSurf/XSec")):
            section = station.find("ParmContainer/XSec")
            chord = _value(section, "Tip_Chord")
            if i:
                span = _value(section, "Span")
                if (span <= 0 or _value(section, "Dihedral") or _value(section, "Twist")
                        or not np.isclose(_value(section, "Root_Chord"), chords[-1])
                        or not np.isclose(_value(section, "ProjectedSpan"), span)):
                    raise ValueError(f"Unsupported VSP tail panel at {source_name} station {i}")
                sweep = np.deg2rad(_value(section, "Sweep"))
                sweep_loc = _value(section, "Sweep_Location")
                leading_x.append(float(leading_x[-1] + span * np.tan(sweep)
                                       + sweep_loc * (chords[-1] - chord)))
                span_m.append(span_m[-1] + span)
            chords.append(chord)
            foil, foil_name, error = _tail_foil(station.find("XSec/XSecCurve"))
            foils.append(foil)
            names.append(foil_name)
            errors.append(error)
        surface = TailSurface(name, origin, cant, tuple(leading_x), tuple(span_m),
                              tuple(chords), tuple(foils))
        area = np.dot(np.diff(span_m), np.asarray(chords[:-1]) + chords[1:])
        if (not np.isclose(area, _value(params, "WingGeom/TotalArea"))
                or not np.isclose(span_m[-1] * 2, _value(params, "WingGeom/TotalSpan"))):
            raise ValueError(f"VSP tail stations do not match the stored span and area: {source_name}")
        raw_bounds = [_value(params, f"BBox/{axis}_{key}")
                      for key in ("Min", "Len") for axis in "XYZ"]
        references[name] = {"vsp_component": source_name, "source_cant_deg": cant,
                            "source_planform_area_both_m2": float(area),
                            "source_airfoils": names, "fit_max_abs_error_over_chord": errors,
                            "vsp_bbox_min_m": raw_bounds[:3],
                            "vsp_bbox_size_m": raw_bounds[3:],
                            "vsp_tip_cap_option": _value(params, "EndCap/CapUMaxOption")}
        surfaces.append(surface)
    return tuple(surfaces), references
