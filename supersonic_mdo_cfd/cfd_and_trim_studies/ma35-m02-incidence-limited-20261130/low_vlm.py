"""RCAIDE low-speed sectional incidence sensitivities for the expanded wing."""
import json
from pathlib import Path
from hashlib import sha256
import math

import numpy as np

from study import HERE, FORE, LOW, OLD, SOURCE, exp, geom

from ma25_mvp.geometry import generate_forebody
from ma25_mvp.vsp_baseline import VspWing
from ma25_mvp.wing import Flow, _conditions, _settings, build_vsp_wing
from RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.VLM import VLM
from ma25_mvp.wing_cst import chord_stations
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




front, _, _, _, foil, _, _ = geom.previous.load_baseline()
wing = VspWing(**json.loads((exp.BASE_GEOMETRY / "geometry.json").read_text())["wing"])
directory = HERE / "vlm-sections"
directory.mkdir(exist_ok=True)
fore = generate_forebody(front)


def value(point, angles, grid):
    f, i, t1, t2 = point
    vehicle = build_vsp_wing(wing, wing.leading[0][1], foil, directory)
    vehicle.reference_area = exp.SREF
    vehicle.mass_properties.center_of_gravity = [[44.816, 0., 0.]]
    front_surface = forebody_wing(fore, 17, directory)
    for segment in front_surface.segments.values():
        segment.twist = np.deg2rad(f)
    vehicle.append_component(front_surface)
    for segment, tilt in zip(vehicle.wings.main_wing.segments.values(), (i, i+t1, i+t2, i+t2)):
        segment.twist = np.deg2rad(tilt)
    conditions = _conditions(Flow(.2, angles[0], temperature_k=288.15, density_kg_m3=1.225))
    conditions.aerodynamics.angles.alpha = np.deg2rad(np.array(angles)[:, None])
    for group, key in ((conditions.aerodynamics.angles, "beta"), (conditions.freestream, "mach_number"),
                       (conditions.freestream, "velocity"), (conditions.static_stability, "pitch_rate"),
                       (conditions.static_stability, "roll_rate"), (conditions.static_stability, "yaw_rate")):
        group[key] = np.repeat(group[key], len(angles), axis=0)
    return VLM(conditions, _settings(*grid), vehicle).CLift.ravel().tolist()


def main():
    designs = [[FORE, 0., 0., 0.], [FORE, 1., 0., 0.], [FORE, 0., 1., 0.],
               [FORE, 0., 0., 1.], [0., 0., 0., 0.], [FORE, *OLD], [FORE, 2., 3., 3.]]
    output = []
    for grid in ((20, 6), (30, 10)):
        for design in designs:
            case = dict(grid=grid, design=design, alpha=LOW, cl=value(design, LOW, grid))
            print(case, flush=True)
            output.append(case)
    (HERE / "vlm.json").write_text(json.dumps(output, indent=2))

if __name__ == "__main__":
    main()

