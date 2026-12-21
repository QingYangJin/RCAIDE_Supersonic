"""Wing-only RCAIDE VLM diagnostics, with explicit qualification boundaries."""

from __future__ import annotations

from dataclasses import dataclass, field
import copy
import importlib
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np

from .wing_cst import WingCST, chord_stations


V3_FOLD_STATION_M = 7.3
V3_PROJECTED_SPAN_M = 35.898275927714195
V3_GROSS_AREA_M2 = 728.4145


@dataclass(frozen=True)
class WingPlanform:
    projected_span_m: float = V3_PROJECTED_SPAN_M
    fold_station_m: float = V3_FOLD_STATION_M
    centerline_chord_m: float = 57.0
    fold_chord_m: float = 15.86
    tip_chord_m: float | None = None
    inner_sweep_deg: float = 78.5
    outer_sweep_deg: float = 45.0


@dataclass(frozen=True)
class Flow:
    mach: float
    alpha_deg: float
    temperature_k: float = 216.65
    density_kg_m3: float = 0.0889

    @property
    def gamma(self) -> float:
        return 1.4

    @property
    def alpha_rad(self) -> float:
        return math.radians(self.alpha_deg)

    @property
    def sound_speed_m_s(self) -> float:
        return math.sqrt(self.gamma * 287.05 * self.temperature_k)

    @property
    def speed_m_s(self) -> float:
        return self.mach * self.sound_speed_m_s

    @property
    def q_pa(self) -> float:
        return 0.5 * self.density_kg_m3 * self.speed_m_s**2

    def validate(self) -> None:
        values = (self.mach, self.alpha_deg, self.temperature_k, self.density_kg_m3)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("flow values must be finite")
        if min(self.mach, self.temperature_k, self.density_kg_m3) <= 0:
            raise ValueError("Mach, temperature and density must be positive")
        if not math.isfinite(self.q_pa) or self.q_pa <= 0:
            raise ValueError("derived dynamic pressure must be finite and positive")


@dataclass(frozen=True)
class Reference:
    area_m2: float
    chord_m: float
    cg_m: tuple[float, float, float]

    def validate(self) -> None:
        if len(self.cg_m) != 3 or not all(
                math.isfinite(value) for value in (self.area_m2, self.chord_m, *self.cg_m)):
            raise ValueError("reference values must be finite and cg must have three coordinates")
        if self.area_m2 <= 0 or self.chord_m <= 0:
            raise ValueError("reference area and chord must be positive")


@dataclass(frozen=True)
class WingResult:
    status: str
    reason: str
    method: str
    branch: str
    cl: float | None
    cd: float | None
    cm: float | None
    leading_edge_normal_mach: float | None
    receipts: dict[str, Any] = field(default_factory=dict)


def build_demo_wing():
    """Return a fixed, symmetric, swept native RCAIDE wing-only vehicle."""
    import RCAIDE

    vehicle = RCAIDE.Vehicle()
    wing = RCAIDE.Library.Components.Wings.Main_Wing()
    wing.tag = "main_wing"
    wing.origin = [[11.0, 0.0, 0.0]]
    wing.xz_plane_symmetric = True
    wing.spans.projected = 14.0
    wing.chords.root = 6.0
    wing.chords.tip = 1.5
    wing.chords.mean_aerodynamic = 4.2
    wing.areas.reference = 52.5
    wing.areas.projected = wing.areas.reference
    wing.aspect_ratio = 14.0**2 / 52.5
    wing.taper = 0.25
    wing.sweeps.quarter_chord = math.radians(50.0)
    wing.twists.root = 0.0
    wing.twists.tip = 0.0
    wing.thickness_to_chord = 0.04
    root = RCAIDE.Library.Components.Wings.Segments.Segment()
    root.tag = "root"
    root.percent_span_location = 0.0
    root.root_chord_percent = 1.0
    root.sweeps.quarter_chord = wing.sweeps.quarter_chord
    tip = RCAIDE.Library.Components.Wings.Segments.Segment()
    tip.tag = "tip"
    tip.percent_span_location = 1.0
    tip.root_chord_percent = wing.taper
    wing.append_segment(root)
    wing.append_segment(tip)
    vehicle.append_component(wing)
    vehicle.reference_area = wing.areas.reference
    vehicle.reference_chord = wing.chords.mean_aerodynamic
    vehicle.reference_span = wing.spans.projected
    return vehicle


def build_v3_equivalent_wing(origin_m: tuple[float, float, float],
                             airfoil: WingCST = WingCST(), *,
                             planform: WingPlanform = WingPlanform(),
                             airfoil_directory: Path | None = None):
    """Build the v3 equivalent, omitting the strip inside the positive root Y."""
    import RCAIDE
    from RCAIDE.Library.Methods.Geometry.Planform.wing_planform import wing_planform

    semispan = planform.projected_span_m / 2
    fold = planform.fold_station_m
    inset = origin_m[1]
    if not np.isfinite(origin_m).all() or not 0 <= inset < fold:
        raise ValueError("wing root must be finite and between centerline and sweep break")
    root, kink = planform.centerline_chord_m, planform.fold_chord_m
    sweeps = planform.inner_sweep_deg, planform.outer_sweep_deg
    if (not np.isfinite((semispan, fold, root, kink, *sweeps)).all()
            or not fold < semispan or min(root, kink) <= 0
            or not all(0 <= angle < 89 for angle in sweeps)):
        raise ValueError("invalid double-delta span, chords or leading-edge sweeps")
    if planform.tip_chord_m is None:
        area = V3_GROSS_AREA_M2
        tip = (area - fold * (root + kink)) / (semispan - fold) - kink
    else:
        tip = planform.tip_chord_m
        area = fold * (root + kink) + (semispan - fold) * (kink + tip)
    if not np.isfinite(tip) or tip <= 0:
        raise ValueError("wing tip chord must be finite and positive")
    gross_chord = 2 / (3 * area) * (
        fold * (root**2 + root * kink + kink**2)
        + (semispan - fold) * (kink**2 + kink * tip + tip**2))
    root += (kink - root) * inset / fold
    spans = (fold - inset, semispan - fold)
    chords = (root, kink, tip)
    leading_sweeps = tuple(map(math.radians, sweeps))

    vehicle = RCAIDE.Vehicle()
    wing = RCAIDE.Library.Components.Wings.Main_Wing()
    wing.tag = "main_wing"
    wing.origin = [list(origin_m)]
    wing.xz_plane_symmetric = True
    wing.spans.projected = 2 * (semispan - inset)
    wing.chords.root = root
    wing.twists.root = wing.twists.tip = 0.0
    wing.cst_section = airfoil
    coordinate_file = str(airfoil.coordinate_file(airfoil_directory))
    for index, (tag, y, chord) in enumerate(zip(
            ("root", "fold", "tip"), (0.0, fold - inset, semispan - inset), chords)):
        segment = RCAIDE.Library.Components.Wings.Segments.Segment()
        segment.tag = tag
        segment.percent_span_location = y / (semispan - inset)
        segment.root_chord_percent = chord / root
        segment.dihedral_outboard = segment.twist = 0.0
        native_airfoil = RCAIDE.Library.Components.Airfoils.Airfoil()
        native_airfoil.coordinate_file = coordinate_file
        segment.append_airfoil(native_airfoil)
        if index < len(spans):
            sweep = leading_sweeps[index]
            segment.sweeps.leading_edge = sweep
            segment.sweeps.quarter_chord = math.atan(
                math.tan(sweep) + (chords[index + 1] - chord) / (4 * spans[index]))
        wing.append_segment(segment)
    wing_planform(wing)
    vehicle.append_component(wing)
    vehicle.reference_area = area
    vehicle.reference_chord = gross_chord
    vehicle.reference_span = planform.projected_span_m
    return vehicle


def wing_surface_grid(wing, chord_coordinates=None):
    """Return XYZ samples ordered by right/left, upper/lower, span, then chord."""
    segments = list(wing.segments.values())
    chords = np.array([wing.chords.root * segment.root_chord_percent for segment in segments])
    leading = np.array([segment.origin[0] for segment in segments]) + wing.origin[0]
    y = np.concatenate([np.linspace(inner, outer, 17, endpoint=False)
                        for inner, outer in zip(leading[:-1, 1], leading[1:, 1])]
                       + [leading[-1:, 1]])
    chord = np.interp(y, leading[:, 1], chords)
    x_le = np.interp(y, leading[:, 1], leading[:, 0])
    z_le = np.interp(y, leading[:, 1], leading[:, 2])
    x = chord_stations(81) if chord_coordinates is None else np.asarray(chord_coordinates)
    z = wing.cst_section.ordinates(x)
    right = np.empty((2, len(y), len(x), 3))
    right[..., 0] = x_le[:, None] + chord[:, None] * x
    right[..., 1] = y[:, None]
    right[..., 2] = z_le[:, None] + chord[:, None] * z[:, None, :]
    return np.stack((right, right * [1, -1, 1]))


def build_vsp_wing(reference, exposed_y, airfoil, airfoil_directory):
    """Build the exposed VSP planform and retain the full-wing analysis references."""
    import RCAIDE
    from RCAIDE.Library.Methods.Geometry.Planform.wing_planform import wing_planform

    full = np.asarray(reference.leading)
    if not full[0, 1] <= exposed_y < full[1, 1]:
        raise ValueError("Exposed root must lie within the OpenVSP inner wing section")
    xyz = np.vstack((reference.section(exposed_y), full[1:]))
    chords = np.r_[np.interp(exposed_y, full[:, 1], reference.chords), reference.chords[1:]]
    semispan = xyz[-1, 1] - exposed_y
    wing = RCAIDE.Library.Components.Wings.Main_Wing()
    wing.tag = "main_wing"
    wing.origin = [xyz[0].tolist()]
    wing.xz_plane_symmetric = True
    wing.spans.projected = 2 * semispan
    wing.chords.root = chords[0]
    wing.twists.root = wing.twists.tip = 0.
    wing.cst_section = airfoil
    coordinate_file = str(airfoil.coordinate_file(airfoil_directory))
    for index, (station, chord) in enumerate(zip(xyz, chords)):
        segment = RCAIDE.Library.Components.Wings.Segments.Segment()
        segment.tag = ("root" if index == 0 else
                       "tip" if index == len(chords) - 1 else f"break_{index}")
        segment.percent_span_location = (station[1] - exposed_y) / semispan
        segment.root_chord_percent = chord / chords[0]
        segment.twist = 0.
        if index + 1 < len(chords):
            dx, dy, dz = xyz[index + 1] - station
            segment.dihedral_outboard = math.atan2(dz, dy)
            segment.sweeps.quarter_chord = math.atan2(dx + (chords[index + 1] - chord) / 4, dy)
        native_airfoil = RCAIDE.Library.Components.Airfoils.Airfoil()
        native_airfoil.coordinate_file = coordinate_file
        segment.append_airfoil(native_airfoil)
        wing.append_segment(segment)
    wing_planform(wing)
    vehicle = RCAIDE.Vehicle()
    vehicle.append_component(wing)
    vehicle.reference_area = reference.sref
    vehicle.reference_span = reference.bref
    vehicle.reference_chord = reference.cref
    return vehicle


def _settings(spanwise: int = 30, chordwise: int = 15):
    import RCAIDE

    settings = RCAIDE.Framework.Analyses.Aerodynamics.Vortex_Lattice_Method().settings
    settings.use_surrogate = False
    settings.model_fuselage = False
    settings.number_of_spanwise_vortices = spanwise
    settings.number_of_chordwise_vortices = chordwise
    settings.number_of_fuselage_spanwise_vortices = None
    settings.number_of_fuselage_chordwise_vortices = None
    settings.floating_point_precision = np.float64
    return settings


def _conditions(flow: Flow):
    from RCAIDE.Framework.Core import Data

    conditions = Data()
    conditions.aerodynamics = Data()
    conditions.aerodynamics.angles = Data()
    conditions.aerodynamics.angles.alpha = np.array([[flow.alpha_rad]])
    conditions.aerodynamics.angles.beta = np.zeros((1, 1))
    conditions.freestream = Data()
    conditions.freestream.mach_number = np.array([[flow.mach]])
    conditions.freestream.velocity = np.array([[flow.speed_m_s]])
    conditions.static_stability = Data()
    conditions.static_stability.pitch_rate = np.zeros((1, 1))
    conditions.static_stability.roll_rate = np.zeros((1, 1))
    conditions.static_stability.yaw_rate = np.zeros((1, 1))
    return conditions


def wing_polygons(vehicle):
    """Return native RCAIDE lattice quadrilaterals as an (N, 4, 3) array."""
    from RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.generate_vortex_distribution import (
        generate_aircraft_vortex_distribution,
    )

    vd = generate_aircraft_vortex_distribution(copy.deepcopy(vehicle), _settings())
    vertices = []
    for suffix in ("A1", "B1", "B2", "A2"):
        vertices.append(np.column_stack([np.asarray(getattr(vd, axis + suffix)).ravel()
                                         for axis in ("X", "Y", "Z")]))
    return np.stack(vertices, axis=1)


def thin_wing_lift_benchmark(mach: float, alpha_rad: float) -> float:
    """Linear theory for a flat, unswept, infinite-span thin plate.

    This is an independent lift diagnostic, not validation of a finite swept wing.
    """
    if not math.isfinite(mach) or mach <= 1 or not math.isfinite(alpha_rad):
        raise ValueError("linear supersonic thin-wing theory requires finite Mach > 1")
    return 4.0 * alpha_rad / math.sqrt(mach * mach - 1.0)


def grid_converged(coarse: float, fine: float) -> bool:
    """Apply the requested absolute-or-relative refinement tolerance."""
    return (math.isfinite(coarse) and math.isfinite(fine)
            and abs(fine - coarse) <= max(0.005, 0.05 * abs(fine)))


def run_thin_wing_benchmark(mach: float = 3.0, alpha_deg: float = 3.0) -> dict[str, Any]:
    """Compare an unswept high-aspect-ratio diagnostic to linear 2-D theory."""
    vehicle = build_demo_wing()
    wing = next(iter(vehicle.wings.values()))
    wing.spans.projected = 40.0
    wing.chords.root = wing.chords.tip = 1.0
    wing.chords.mean_aerodynamic = 1.0
    wing.areas.reference = wing.areas.projected = 40.0
    wing.aspect_ratio = 40.0
    wing.taper = 1.0
    wing.sweeps.quarter_chord = 0.0
    wing.segments.root.sweeps.quarter_chord = 0.0
    wing.segments.tip.root_chord_percent = 1.0
    vehicle.reference_area = 40.0
    vehicle.reference_chord = 1.0
    vehicle.reference_span = 40.0
    flow = Flow(mach, alpha_deg)
    theory = thin_wing_lift_benchmark(mach, flow.alpha_rad)
    result = analyze_wing(vehicle, flow, Reference(40.0, 1.0, (11.5, 0.0, 0.0)))
    candidate = result.receipts.get("candidate_cl")
    return {"analytic_cl": theory, "candidate_cl": candidate,
            "absolute_error": None if candidate is None else abs(candidate - theory),
            "relative_error": None if candidate is None or theory == 0 else abs((candidate - theory) / theory),
            "mach": mach, "alpha_deg": alpha_deg, "aspect_ratio": 40.0,
            "status": result.status, "reason": result.reason,
            "scope": "unswept high-aspect-ratio diagnostic; not validation of swept demo wing",
            "solver_receipts": result.receipts}


def _segment_normal_machs(wing, mach: float) -> list[dict[str, Any]]:
    segments = list(wing.segments.values())
    if len(segments) < 2:
        raise ValueError("at least two native wing segments are required")
    half_span = wing.spans.projected / 2.0 if wing.xz_plane_symmetric else wing.spans.projected
    normals = []
    for inner, outer in zip(segments, segments[1:]):
        span = half_span * (outer.percent_span_location - inner.percent_span_location)
        if span <= 0:
            raise ValueError("segment span locations must increase")
        sweep = inner.sweeps.leading_edge
        if sweep is None:
            root_chord = wing.chords.root * inner.root_chord_percent
            tip_chord = wing.chords.root * outer.root_chord_percent
            sweep = math.atan(math.tan(inner.sweeps.quarter_chord)
                              + (root_chord - tip_chord) / (4.0 * span))
        if not math.isfinite(sweep):
            raise ValueError("segment leading-edge sweep must be finite")
        normal = mach * abs(math.cos(sweep))
        normals.append({"segment": inner.tag, "leading_edge_sweep_deg": math.degrees(sweep),
                        "normal_mach": normal,
                        "leading_edge_branch": "supersonic" if normal > 1.0 else "subsonic"})
    return normals


class _KernelMismatch(RuntimeError):
    pass


def _traced_vlm(conditions, settings, geometry, expected, called):
    """Observe actual kernel calls without modifying installed RCAIDE modules."""
    from RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.VLM import VLM

    module = importlib.import_module(
        "RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.compute_wing_induced_velocity")
    codes = {module.subsonic.__code__: "subsonic_kernel",
             module.supersonic.__code__: "supersonic_kernel"}
    previous = sys.getprofile()

    def profile(frame, event, arg):
        if previous is not None:
            previous(frame, event, arg)
        if event == "call" and frame.f_code in codes:
            called.append(codes[frame.f_code])
            if codes[frame.f_code] != expected:
                raise _KernelMismatch("unexpected RCAIDE kernel blocked before execution")

    sys.setprofile(profile)
    try:
        with np.errstate(all="ignore"):
            result = VLM(conditions, settings, geometry)
    finally:
        sys.setprofile(previous)
    return result


def analyze_wing(vehicle, flow: Flow, reference: Reference, *,
                 spanwise: int = 30, chordwise: int = 15) -> WingResult:
    """Run the installed direct VLM; return unqualified diagnostics separately.

    ``cd`` is deliberately unavailable: the VLM's induced drag alone is not
    total wing drag. No swept-wing validation evidence is bundled here.
    """
    method = "RCAIDE direct VLM"
    branch = "not_run"
    normal_mach = None
    diagnostic = {"solver_executed": False, "kernel_calls": []}
    try:
        flow.validate()
        reference.validate()
        if any(type(count) is not int or count < 2 for count in (spanwise, chordwise)):
            raise ValueError("VLM grid counts must be integers >= 2")
        if 0.8 < flow.mach < 1.2:
            return WingResult("UNSUPPORTED_TRANSONIC", "transonic gap; no solver invoked",
                              method, branch, None, None, None, None, diagnostic)
        if abs(flow.alpha_deg) > 8.0:
            raise ValueError("linear VLM diagnostic limited to |alpha| <= 8 degrees")
        wings = list(vehicle.wings.values())
        if len(wings) != 1 or len(vehicle.fuselages) or len(vehicle.booms):
            raise ValueError("wing-only calculation requires exactly one wing and no bodies")
        wing = wings[0]
        if (not np.isfinite([wing.spans.projected, wing.chords.root, wing.chords.tip]).all()
                or wing.spans.projected <= 0 or wing.chords.root <= 0 or wing.chords.tip < 0):
            raise ValueError("wing span and root chord must be positive, tip chord nonnegative")
        segment_normals = _segment_normal_machs(wing, flow.mach)
        normal_mach = max(item["normal_mach"] for item in segment_normals)
        geometry = copy.deepcopy(vehicle)
        geometry.reference_area = reference.area_m2
        geometry.reference_chord = reference.chord_m
        geometry.reference_span = vehicle.reference_span
        geometry.mass_properties.center_of_gravity = [list(reference.cg_m)]
        diagnostic["segment_leading_edges"] = segment_normals
        conditions, settings = _conditions(flow), _settings(spanwise, chordwise)
        diagnostic["solver_executed"] = True
        expected = "subsonic_kernel" if flow.mach <= 0.8 else "supersonic_kernel"
        calls = diagnostic["kernel_calls"]
        result = _traced_vlm(conditions, settings, geometry, expected, calls)
        branch = ",".join(dict.fromkeys(calls)) if calls else "unobserved"
        cl = float(np.asarray(result.CLift).ravel()[0])
        split_wing = wing.xz_plane_symmetric and wing.origin[0][1] != 0
        cdi = None
        if not split_wing:
            # The RCAIDE 1.5.0 Trefftz-plane drag is normalized by wing area.
            native_cdi = result.CDrag_induced_wings[wing.tag]
            cdi = float(np.asarray(native_cdi).ravel()[0]) * wing.areas.reference / reference.area_m2
        cm = float(np.asarray(result.CM).ravel()[0])
        receipts = {
            **diagnostic,
            "candidate_cl": cl if math.isfinite(cl) else None,
            "candidate_cd_induced": cdi if cdi is not None and math.isfinite(cdi) else None,
            "induced_drag_note": ("withheld: native symmetric Trefftz calculation omits root vortices"
                                  if split_wing else None),
            "candidate_cm": cm if math.isfinite(cm) else None,
            "grid_spanwise": spanwise, "grid_chordwise": chordwise,
            "reference_area_m2": reference.area_m2,
            "reference_chord_m": reference.chord_m,
            "moment_convention": "RCAIDE CM about cg x,z; normalized by q*S_ref*c_ref; source BMY sign",
        }
        if branch != expected:
            return WingResult("KERNEL_MISMATCH", "observed kernel did not match requested regime",
                              method, branch, None, None, None, normal_mach, receipts)
        if (not all(math.isfinite(x) for x in (cl, cm))
                or (cdi is not None and (not math.isfinite(cdi) or cdi < -1e-10))):
            return WingResult("failed", "non-finite output or negative induced drag",
                              method, branch, None, None, None, normal_mach, receipts)
        status = "UNVALIDATED_SUBSONIC" if flow.mach <= 0.8 else "UNVALIDATED_SUPERSONIC"
        return WingResult(status, "matching validation and grid evidence absent; total wing drag unavailable",
                          method, branch, None, None, None, normal_mach, receipts)
    except _KernelMismatch as exc:
        return WingResult("KERNEL_MISMATCH", str(exc), method, "blocked",
                          None, None, None, normal_mach, diagnostic)
    except (ValueError, TypeError, AttributeError, KeyError, IndexError, ImportError, AssertionError,
            ArithmeticError, RuntimeError, np.linalg.LinAlgError) as exc:
        observed = ",".join(dict.fromkeys(diagnostic["kernel_calls"])) or branch
        return WingResult("failed", f"{type(exc).__name__}: {exc}", method, observed,
                          None, None, None, normal_mach, diagnostic)
