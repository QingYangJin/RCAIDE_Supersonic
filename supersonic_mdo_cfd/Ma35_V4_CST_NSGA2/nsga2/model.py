"""Eight design variables and the RCAIDE two-surface low-speed model."""

from dataclasses import replace
from hashlib import sha256
import math
from pathlib import Path

import numpy as np

from ma25_mvp.aero import _shock_limit
from ma25_mvp.geometry import generate_forebody
from ma25_mvp.optimize_v4 import Design, inspect_joins
from ma25_mvp.wing import Flow, _conditions, _settings
from ma25_mvp.wing_cst import chord_stations


ROOT = Path(__file__).resolve().parents[1]
NAMES = ("a0", "a1", "a2", "thickness_m", "camber_a2", "camber_a4", "sweep_deg",
         "outer_chord_ratio")
BOUNDS = np.array([(0.05, 1.10), (0.85, 1.45), (0.55, 1.05), (1.45, 2.20),
                   (-.035, .035), (-.035, .035), (-8., 8.), (.80, 1.25)])
CONTROL = np.array([.1, 1.15, .8, 2., 0., 0., 0., 1.])
GRIDS = {
    "search": {"forebody": (121, 161), "low": (45, 20), "front_stations": 17, "high": (16, 54)},
    "fine": {"forebody": (121, 321), "low": (60, 30), "front_stations": 25, "high": (24, 60)},
}


def design_at(point):
    base, _ = Design.load(ROOT / "baseline")
    a0, a1, a2, thickness, camber2, camber4, sweep, chord_ratio = map(float, point)
    model = base.perturb((a0, thickness, camber2, sweep))
    perturbation = np.array([0., 0., 0., 0., camber4, 0.])
    airfoil = replace(model.airfoil, upper=tuple(model.airfoil.upper + perturbation),
                      lower=tuple(model.airfoil.lower + perturbation))
    chords = list(model.wing.chords)
    chords[-2] *= chord_ratio
    return replace(model, airfoil=airfoil, wing=replace(model.wing, chords=tuple(chords)),
                   forebody=replace(model.forebody, cst_coefficients=(a0, a1, a2)))


def assembly(design, directory):
    joins = {}

    def capture(*patches):
        joins.update(inspect_joins(*patches))

    geometry, vehicle = design.assemble(directory, capture)
    checks = {
        "hash": geometry.geometry_hash,
        "vertical_clearance_m": geometry.cargo_vertical_margin_m,
        "lateral_clearance_m": geometry.cargo_lateral_margin_m,
        "join_angle_deg": max(join["plane_angle_deg"] for join in joins.values()),
        "join_gap_m": max(join["position_gap_m"] for join in joins.values()),
        "joins": joins,
    }
    violations = [
        (0.1 - checks["vertical_clearance_m"]) / 0.1,
        (0.1 - checks["lateral_clearance_m"]) / 0.1,
        (checks["join_angle_deg"] - 3.) / 3.,
        checks["join_gap_m"] / 1e-8 - 1.,
    ]
    return geometry, vehicle, checks, violations


def forebody_grid(design, grid):
    spanwise, streamwise = grid
    return generate_forebody(replace(design.forebody, spanwise_points=spanwise,
                                     streamwise_points=streamwise))


def shock_margin(mesh, alpha):
    angle = math.radians(alpha)
    stream = (math.cos(angle), 0., math.sin(angle))
    turn = np.arcsin(np.clip(np.max(-mesh.normals[mesh.regions != "base"] @ stream), -1., 1.))
    return math.degrees(_shock_limit(3.5, 1.4)[2] - turn)


def _chord_sections(mesh, count, trim_m):
    points = mesh.vertices
    xy, inverse = np.unique(points[:, :2], axis=0, return_inverse=True)
    top, bottom = np.full(len(xy), -np.inf), np.full(len(xy), np.inf)
    np.maximum.at(top, inverse, points[:, 2])
    np.minimum.at(bottom, inverse, points[:, 2])
    x = np.unique(xy[:, 0])
    y = xy[:, 1].reshape(len(x), -1)
    mid = ((top + bottom) / 2.).reshape(y.shape)
    aft = x[-1] - trim_m
    half_span = float(np.interp(aft, x, y[:, -1]))
    edges = y[:, -1]
    if (np.diff(edges) <= 0).any() or not x[0] < aft <= x[-1]:
        raise ValueError("Forebody projection does not have a monotone exposed edge")
    span_stations = np.linspace(0., half_span, count)
    span_stations = np.sort(np.unique(np.r_[span_stations, edges[0]]))
    section_x = chord_stations(121)
    for yi in span_stations:
        leading_x = np.interp(yi, edges, x)
        chord = aft - leading_x
        if chord <= 1e-10:
            yield np.array([aft, yi, np.interp(aft, x, mid[:, -1])]), 0., None
            continue
        ordinates = np.array([np.interp(yi, yr, zr) for yr, zr in zip(y, mid)])
        xyz_x = leading_x + chord * section_x
        z = np.interp(xyz_x, x, ordinates)
        yield np.array([leading_x, yi, z[0]]), chord, (section_x, (z - z[0]) / chord)


def _camber_file(directory, section):
    x, camber = section
    gap = 1e-4 * np.sin(np.pi * x)
    points = zip(np.r_[x[::-1], x[1:]], np.r_[(camber + gap)[::-1], (camber - gap)[1:]])
    text = "Ma35 forebody section\n" + "".join(f"{xi:.17g} {zi:.17g}\n" for xi, zi in points)
    path = directory / f"forebody_{sha256(text.encode('ascii')).hexdigest()}.dat"
    if not path.is_file():
        path.write_text(text, encoding="ascii")
    return path


def forebody_wing(mesh, count, directory, trim_m=0., vortex_lift=False):
    import RCAIDE
    from RCAIDE.Library.Methods.Geometry.Planform.wing_planform import wing_planform

    sections = list(_chord_sections(mesh, count, trim_m))
    wing = RCAIDE.Library.Components.Wings.Wing()
    wing.tag = "forebody"
    wing.xz_plane_symmetric = True
    wing.vortex_lift = vortex_lift
    wing.origin = [sections[0][0].tolist()]
    span = sections[-1][0][1]
    wing.spans.projected = 2. * span
    wing.chords.root = sections[0][1]
    for index, (position, chord, section) in enumerate(sections):
        seg = RCAIDE.Library.Components.Wings.Segments.Segment()
        seg.tag = f"station_{index:02d}"
        seg.percent_span_location = position[1] / span
        seg.root_chord_percent = chord / wing.chords.root
        if index < len(sections) - 1:
            next_pos, next_chord, _ = sections[index + 1]
            dx, dy, dz = next_pos - position
            seg.dihedral_outboard = math.atan2(dz, dy)
            seg.sweeps.quarter_chord = math.atan2(dx + (next_chord - chord) / 4., dy)
        else:
            section = sections[-2][2]
        foil = RCAIDE.Library.Components.Airfoils.Airfoil()
        foil.coordinate_file = str(_camber_file(directory, section))
        seg.append_airfoil(foil)
        wing.append_segment(seg)
    wing_planform(wing)
    return wing


def low_speed(vehicle, design, mesh, grid, angles, directory, *, trim=0., vortex=False):
    from copy import deepcopy
    from RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.VLM import VLM

    vehicle = deepcopy(vehicle)
    vehicle.append_component(forebody_wing(mesh, grid["front_stations"], directory, trim, vortex))
    vehicle.mass_properties.center_of_gravity = [list(design.reference.cg_m)]
    loads = []
    for alpha in angles:
        flow = Flow(.2, alpha, temperature_k=288.15, density_kg_m3=1.225)
        result = VLM(_conditions(flow), _settings(*grid["low"]), vehicle)
        cl = float(result.CLift.item())
        cm = float(result.CM.item())
        parts = {wing.tag: float(result.CLift_wings[wing.tag].item()) * wing.areas.reference
                 / design.reference.area_m2 for wing in vehicle.wings.values()}
        if not np.isfinite([cl, cm, *parts.values()]).all() or abs(sum(parts.values()) - cl) > 1e-9:
            raise ValueError("RCAIDE joint lift is nonfinite or inconsistent with component lift")
        loads.append(dict(alpha=alpha, cl=cl, cm=cm, forebody_cl=parts["forebody"],
                          wing_cl=parts["main_wing"]))
    return loads
