"""Native RCAIDE definition of the December Ma25 configuration (SI units)."""

import argparse
import csv
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np
import RCAIDE

from ma25_mvp.wing import Flow, _conditions, _settings
from RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.VLM import VLM
from RCAIDE.Library.Methods.Geometry.Planform.wing_planform import wing_planform


ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs'
CASE = OUT / 'ma25-tail-trim-drag-20261207/tail-plus-1deg-outer-washout'
CFD_MESH = OUT / 'ma25-ch05-cfd-20261209/cruise-h24.3-direct/lift-pitch.json'
SKIN = CASE / 'tagged-source-surface.npz'
WING = OUT / 'ma25-ch04-sec02-uniform3-20261130/geometry.json'
REF = WING.with_name('cg-focus-evidence.json')
MASS = OUT / 'ma25-cg-static-recheck-20261207/巡航配平质量明细.csv'
STATES = MASS.with_name('重心工况.csv')
REPORT = ROOT.parents[1] / 'Projects/总体设计报告撰写/Ma25_主报告/chapters/ch03.tex'
DEFAULT_OUTPUT = OUT / 'ma25-rcaide-vehicle-20261210'
TANKS = ((28.0, 110.0), (45.0, 60.0), (52.5, 25.0), (63.5, 60.0))
X_NOSE_GEAR, X_MAIN_GEAR, GROUND_Z = 12.0, 57.0, -7.0
AXLE_SPACING, TIRE_SPACING = 1.8, 1.0
MAIN_TRACKS = (4.0, 6.5)
NOSE_LOAD_FRACTION = (.08, .15)  # Initial layout criterion in chapter 3.


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def surface_data():
    with np.load(SKIN) as data:
        points, triangles, regions = (data[key] for key in ('points', 'triangles', 'regions'))
    digest = sha256(points.astype('<f8').tobytes() + triangles.astype('<i8').tobytes()
                    + regions.astype('S32').tobytes()).hexdigest()
    if digest != read_json(CASE / 'geometry.json')['geometry_hash']:
        raise ValueError('The exterior mesh differs from the selected aerodynamic case')
    return points, triangles, regions, digest


def segmented_wing(wing, leading, chords, twist_deg, airfoil_file, *, vertical=False, mirrored=True):
    """Create native wing breaks from global leading-edge stations."""
    components = RCAIDE.Library.Components
    leading = np.asarray(leading, dtype=float)
    chords = np.asarray(chords, dtype=float)
    span_axis, offset_axis = (2, 1) if vertical else (1, 2)
    span = leading[-1, span_axis] - leading[0, span_axis]
    wing.origin = [leading[0].tolist()]
    wing.vertical = vertical
    wing.xz_plane_symmetric = mirrored
    wing.spans.projected = span * (2 if mirrored else 1)
    wing.chords.root = float(chords[0])
    wing.twists.root, wing.twists.tip = np.radians([twist_deg[0], twist_deg[-1]])
    for i, (point, chord, twist) in enumerate(zip(leading, chords, twist_deg)):
        seg = components.Wings.Segments.Segment()
        seg.tag = f'station_{i}'
        seg.percent_span_location = (point[span_axis] - leading[0, span_axis]) / span
        seg.root_chord_percent = chord / chords[0]
        seg.twist = math.radians(twist)
        if i + 1 < len(chords):
            delta = leading[i + 1] - point
            seg.dihedral_outboard = math.atan2(delta[offset_axis], delta[span_axis])
            seg.sweeps.quarter_chord = math.atan2(delta[0] + (chords[i+1] - chord) / 4, delta[span_axis])
        foil = components.Airfoils.Airfoil()
        foil.coordinate_file = str(airfoil_file)
        seg.append_airfoil(foil)
        wing.append_segment(seg)
    wing_planform(wing)
    return wing


def write_tail_airfoil(path, thickness, reflex):
    xi = np.unique(np.r_[np.linspace(0, 1, 161), .42])
    half_thickness = .5 * thickness * np.minimum(xi / .42, (1 - xi) / .58)
    camber = reflex * (-.75 * np.sin(np.pi * xi) - .65 * np.sin(2 * np.pi * xi))
    coordinates = np.vstack((np.c_[xi, camber + half_thickness][::-1],
                             np.c_[xi, camber - half_thickness][1:]))
    np.savetxt(path, coordinates, fmt='%.10f', header=path.stem, comments='')


def append_lifting_surfaces(vehicle, output, selected):
    wings = RCAIDE.Library.Components.Wings
    wing = read_json(WING)['geometry']['wing']
    sections = np.array(wing['leading'])
    chords = np.array(wing['chords'])
    twists = selected['wing_local_incidence_deg']
    angle = np.radians(twists)
    # The exterior loft pitches about quarter chord. RCAIDE pitches about its leading edge.
    sections[:, 0] += .25 * chords * (1 - np.cos(angle))
    sections[:, 2] += .25 * chords * np.sin(angle)
    main_airfoil, = CASE.glob('wing_cst_*.dat')
    vehicle.append_component(segmented_wing(wings.Main_Wing(), sections, chords, twists, main_airfoil))

    tail = selected['tail']
    tail_chords = tail['chord'] * np.array([1., .68, .28])
    span = tail['span'] * np.array([0., .34, 1.])
    cant = math.radians(tail['cant'])
    incidence = math.radians(tail['incidence'])
    # Match the canted tail's leading-edge section positions, then use projected incidence in VLM.
    shift = .25 * tail_chords * math.sin(incidence)
    tail_leading = np.c_[tail['x_v'] + np.array([0., 3.2, 8.1]) + .25 * tail_chords * (1 - math.cos(incidence)),
                         2.6 + span * math.cos(cant) - shift * math.sin(cant),
                         1.35 + span * math.sin(cant) + shift * math.cos(cant)]
    projected_incidence = math.degrees(math.atan(math.tan(incidence) * math.cos(cant)))
    tail_airfoil = output / 'v_tail.dat'
    write_tail_airfoil(tail_airfoil, tail['tc'] * math.cos(cant), tail['reflex'] * math.cos(cant))
    v_tail = wings.Wing()
    v_tail.tag = 'v_tail'
    v_tail.source_incidence_deg = tail['incidence']
    vehicle.append_component(segmented_wing(v_tail, tail_leading, tail_chords,
                                            [projected_incidence] * 3, tail_airfoil))

    fin_airfoil = output / 'ventral_fin.dat'
    write_tail_airfoil(fin_airfoil, .05, 0.)
    for side, y in (('right', 1.1), ('left', -1.1)):
        fin = wings.Vertical_Tail()
        fin.tag = f'ventral_fin_{side}'
        leading = [(tail['x_f'] + min(3., tail['height']), y, -.85 - tail['height']),
                   (tail['x_f'], y, -.85)]
        vehicle.append_component(segmented_wing(fin, leading, [.6 * tail['fin_chord'], tail['fin_chord']],
                                                [0., 0.], fin_airfoil, vertical=True, mirrored=False))


def append_fuselage(vehicle, points, triangles, regions, body_bounds):
    """Fit elliptical RCAIDE sections to the body skin, excluding lifting surfaces and fairings."""
    body_tags = ('forebody_upper', 'forebody_lower', 'forebody_transition', 'fuselage')
    faces = points[triangles[np.isin(regions, body_tags)]]
    x_min, x_max = body_bounds
    length = x_max - x_min
    body = RCAIDE.Library.Components.Fuselages.Fuselage()
    body.tag = 'fuselage'
    body.origin = [[x_min, 0., 0.]]
    body.lengths.total = length
    body.supersonic = True
    body.areas.wetted = float(.5 * np.linalg.norm(np.cross(faces[:, 1] - faces[:, 0],
                                                           faces[:, 2] - faces[:, 0]), axis=1).sum())
    leading, trailing = faces, np.roll(faces, -1, axis=1)
    for index, x in enumerate(np.linspace(x_min, x_max, 31)):
        x1, x2 = leading[..., 0], trailing[..., 0]
        mask = ((x1 <= x) & (x <= x2) | (x2 <= x) & (x <= x1)) & (x2 != x1)
        a, b = leading[mask], trailing[mask]
        cut = a + ((x - a[:, 0]) / (b[:, 0] - a[:, 0]))[:, None] * (b - a)
        if not cut.size:
            cut = points[np.isclose(points[:, 0], x, rtol=0, atol=1e-9)]
        low, high = cut.min(axis=0), cut.max(axis=0)
        seg = RCAIDE.Library.Components.Fuselages.Segments.Ellipse_Segment()
        seg.tag = f'section_{index:02d}'
        seg.percent_x_location = (x - x_min) / length
        seg.percent_z_location = .5 * (high[2] + low[2]) / length
        seg.width = float(high[1] - low[1])
        seg.height = float(high[2] - low[2])
        body.append_segment(seg)
    body.width = max(seg.width for seg in body.segments)
    body.heights.maximum = max(seg.height for seg in body.segments)
    vehicle.append_component(body)


def append_layout(vehicle):
    components = RCAIDE.Library.Components
    bay = components.Cargo_Bays.Cargo_Bay()
    bay.origin = [[50., -2.6, -2.2]]
    bay.length, bay.width, bay.height = 26., 5.2, 4.4
    bay.mass_properties.center_of_gravity = np.array([[14., 2.6, 2.2]])
    vehicle.append_component(bay)

    fuel_line = components.Powertrain.Distributors.Fuel_Line()
    fuel_line.active = False  # Layout only, no validated engine or feed model.
    for index, (x, capacity_t) in enumerate(TANKS, 1):
        tank = components.Powertrain.Sources.Fuel_Tanks.Fuel_Tank()
        tank.tag = f't{index}'
        tank.origin = [[x, 0., 0.]]  # Y and Z are placeholders, X is the fuel centroid station.
        tank.capacity_kg = 1000. * capacity_t
        tank.location_is_longitudinal_only = True
        tank.fuel = RCAIDE.Library.Attributes.Propellants.Propellant()
        tank.fuel.tag = f't{index}_fuel'
        fuel_line.fuel_tanks.append(tank)
    network = RCAIDE.Framework.Networks.Fuel()
    network.fuel_lines.append(fuel_line)
    vehicle.append_energy_network(network)

    gear_layout = [('nose_gear', X_NOSE_GEAR, 0., 1)]
    for name, semi_track in zip(('inner', 'outer'), MAIN_TRACKS):
        gear_layout.extend((f'main_gear_{name}_{side}', X_MAIN_GEAR, sign * semi_track, 3)
                           for side, sign in (('left', -1), ('right', 1)))
    for tag, x, y, axles in gear_layout:
        gear = (components.Landing_Gear.Nose_Landing_Gear() if axles == 1
                else components.Landing_Gear.Main_Landing_Gear())
        gear.tag = tag
        gear.xz_plane_symmetric = False
        gear.gear_extended = True
        gear.origin = [[x, y, GROUND_Z]]  # Ground reference, strut/axle Z unknown.
        gear.number_of_gear_types_in_tandem, gear.number_of_wheels_in_gear_type = axles, 2
        gear.wheels = axles * 2
        gear.lateral_wheel_spacing = TIRE_SPACING
        gear.longitudinal_wheel_spacing = AXLE_SPACING if axles > 1 else 0.
        gear.wheel_contacts_m = [[x + AXLE_SPACING * (i - axles//2), y + j*TIRE_SPACING, GROUND_Z]
                                 for i in range(axles) for j in (-.5, .5)]
        vehicle.append_component(gear)


def build_vehicle(output=DEFAULT_OUTPUT, geometry=None):
    """Build a native Vehicle and apply the published representative cruise loading."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    points, triangles, regions, digest = surface_data() if geometry is None else geometry
    vehicle = RCAIDE.Vehicle()
    vehicle.tag = 'Ma25'
    vehicle.source_geometry_hash = digest
    reference = read_json(REF)
    vehicle.reference_area = reference['solver_area_m2']
    vehicle.reference_chord = reference['mac_m']
    vehicle.reference_span = float(np.ptp(points[:, 1]))
    append_lifting_surfaces(vehicle, output, read_json(CASE / 'geometry.json'))
    append_fuselage(vehicle, points, triangles, regions, (float(points[:, 0].min()), 90.))
    append_layout(vehicle)
    vehicle.mass_properties.max_takeoff = 410_000.
    masses = read_csv(MASS)
    dry = [r for r in masses if r['部件或载荷'] != '合计' and not r['部件或载荷'].startswith('T')]
    vehicle.fixed_mass_ledger = dry
    apply_loading(vehicle, tuple(float(r['质量 (t)']) for r in masses if r['部件或载荷'].startswith('T')))
    return vehicle


def apply_loading(vehicle, fuel_t, *, cargo=True):
    """Apply a tank state and update native mass properties with the source longitudinal ledger."""
    tanks = list(vehicle.networks.fuel.fuel_lines.fuel_line.fuel_tanks.values())
    fuel_kg = np.asarray(fuel_t, dtype=float) * 1000.
    if fuel_kg.shape != (len(tanks),) or not np.all(np.isfinite(fuel_kg)):
        raise ValueError('Provide four finite fuel masses in tonnes')
    if any(not 0 <= mass <= tank.capacity_kg for tank, mass in zip(tanks, fuel_kg)):
        raise ValueError('Fuel mass outside tank capacity')
    for tank, mass in zip(tanks, fuel_kg):
        tank.fuel.mass_properties.mass = float(mass)
    vehicle.cargo_bays.cargo_bay.mass_properties.mass = 45_000. if cargo else 0.
    fixed = vehicle.fixed_mass_ledger
    oew = math.fsum(float(row['质量 (t)']) for row in fixed if row['部件或载荷'] != '商载') * 1000
    selected = [row for row in fixed if cargo or row['部件或载荷'] != '商载']
    total = math.fsum([*(1000. * float(r['质量 (t)']) for r in selected), *fuel_kg])
    moment = math.fsum([*(1000. * float(r['质量矩 (t·m)']) for r in selected),
                        *(mass * tank.origin[0][0] for tank, mass in zip(tanks, fuel_kg))])
    vehicle.mass_properties.operating_empty = oew
    vehicle.mass_properties.cargo = vehicle.cargo_bays.cargo_bay.mass_properties.mass
    vehicle.mass_properties.fuel = float(fuel_kg.sum())
    vehicle.mass_properties.takeoff = total  # RCAIDE initial mass for this loading, not the design limit.
    vehicle.mass_properties.center_of_gravity = [[moment / total, 0., 0.]]
    return total, moment / total


def nose_load_fraction(x_cg):
    return (X_MAIN_GEAR - x_cg) / (X_MAIN_GEAR - X_NOSE_GEAR)


def evaluate_loadings(vehicle):
    results = []
    for row in read_csv(STATES):
        source_label = row['工况']
        label = source_label.replace('巡航零舵配平', '代表巡航试算装载')
        fuel = tuple(float(row[f'T{i} (t)']) for i in range(1, 5))
        mass, x_cg = apply_loading(vehicle, fuel, cargo=not label.startswith('使用空机'))
        np.testing.assert_allclose([mass / 1000., x_cg], [float(row['质量 (t)']), float(row['重心 (m)'])], rtol=0, atol=1e-8)
        fraction = nose_load_fraction(x_cg)
        results.append(dict(state=label, fuel_t=fuel, mass_t=mass / 1000., cg_x_m=x_cg,
                            nose_load_pct=100. * fraction, nose_load_kn=mass * 9.80665 * fraction / 1000.))
    return results


def approach_fuel_example(vehicle, loadings):
    """Screen a different allocation of the approach fuel with the same total fuel mass."""
    aft = next(row for row in loadings if row['state'] == '进近容量后界')
    wheelbase = X_MAIN_GEAR - X_NOSE_GEAR
    lower, upper = NOSE_LOAD_FRACTION
    cg_range = (X_MAIN_GEAR - upper * wheelbase, X_MAIN_GEAR - lower * wheelbase)
    arm = TANKS[-1][0] - TANKS[0][0]
    transfer = aft['mass_t'] * (aft['cg_x_m'] - cg_range[1]) / arm
    fuel = list(aft['fuel_t'])
    fuel[0] += transfer
    fuel[-1] -= transfer
    mass, x_cg = apply_loading(vehicle, fuel)
    np.testing.assert_allclose([mass / 1000, x_cg], [aft['mass_t'], cg_range[1]], rtol=0, atol=1e-8)
    return dict(nose_load_band_pct=[100 * lower, 100 * upper], ground_cg_range_m=cg_range,
                allocation_change_t=transfer, fuel_t=fuel, cg_m=x_cg,
                nose_load_pct=100 * nose_load_fraction(x_cg))


def ground_clearance(geometry):
    points, triangles, regions, _ = geometry
    results = []
    for motion, axis, pivot in (('pitch_center', 0, X_MAIN_GEAR),
                                ('pitch_rear_axle', 0, X_MAIN_GEAR + AXLE_SPACING),
                                ('roll_outer_tire', 1, MAIN_TRACKS[-1] + TIRE_SPACING / 2)):
        arm = points[:, axis] - pivot
        angles = np.full(len(points), np.inf)
        mask = arm > 0
        angles[mask] = np.degrees(np.arctan2(points[mask, 2] - GROUND_Z, arm[mask]))
        vertex = int(np.argmin(angles))
        part = sorted(set(regions[np.any(triangles == vertex, axis=1)]))
        results.append(dict(motion=motion, pivot_m=pivot, angle_deg=float(angles[vertex]),
                            limiting_region=part, point_m=points[vertex].tolist()))
    return results


def aero_smoke(vehicle):
    cases = []
    for mach in (.30, 3.50):
        for alpha in (2., 4.):
            flow = Flow(mach=mach, alpha_deg=alpha)
            result = VLM(_conditions(flow), _settings(12, 6), vehicle)
            cl, cm = (float(np.asarray(result[key]).item()) for key in ('CLift', 'CM'))
            if not np.isfinite([cl, cm]).all():
                raise ValueError(f'Nonfinite VLM result at Mach {mach:g}, alpha {alpha:g}')
            cases.append(dict(mach=mach, alpha_deg=alpha, CL=cl, Cm=cm))
    return cases


def plot_layout(output, geometry, contacts, cg):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    points = geometry[0]
    fig, axes = plt.subplots(2, 1, figsize=(11, 9), sharex=True, layout='constrained',
                             height_ratios=[24, 57])
    for ax, axis, label in zip(axes, (2, 1), ('z (m)  |  Side view', 'y (m)  |  Top view')):
        ax.scatter(points[:, 0], points[:, axis], s=.32, color='#7794a9', alpha=.25, rasterized=True)
        low, height = (-2.2, 4.4) if axis == 2 else (-2.6, 5.2)
        ax.add_patch(Rectangle((50, low), 26, height, fill=False, ec='#774eb2', lw=1.4, label='Cargo envelope'))
        ax.scatter(contacts[:, 0], contacts[:, axis], marker='s', s=15, c='#cb4b16', label='Wheel contacts', zorder=4)
        ax.axvline(cg, color='#29725f', linestyle='--', lw=1.1, label='Cruise CG station')
        ax.set_ylabel(label)
        ax.set_aspect('equal')
        ax.grid(alpha=.17)
    axes[0].axhline(GROUND_Z, color='#999999', lw=.75)
    axes[0].set_ylim(-9, 15)
    axes[1].set_ylim(-28.5, 28.5)
    axes[1].set_xlim(-3, 93)
    for index, (x, capacity) in enumerate(TANKS, 1):
        axes[0].plot([x, x], [9.5, 11.], color='#24588e', lw=1)
        axes[0].text(x, 11.5, f'T{index} / {capacity:g} t', ha='center', fontsize=8, c='#24588e')
    axes[0].text(1, 12, 'Tank x stations only', fontsize=9, c='#24588e')
    axes[1].set_xlabel('Aircraft station x (m)')
    axes[1].legend(loc='upper left', fontsize=9)
    fig.suptitle('Ma25 | Fuel stations, cargo envelope and landing gear')
    fig.savefig(output / 'layout.png', dpi=160)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    geometry = surface_data()
    vehicle = build_vehicle(args.output, geometry)
    cruise_x = vehicle.mass_properties.center_of_gravity[0][0]
    smoke = aero_smoke(vehicle)
    loadings = evaluate_loadings(vehicle)
    approach = approach_fuel_example(vehicle, loadings)
    clearance = ground_clearance(geometry)
    contacts = np.concatenate([gear.wheel_contacts_m for gear in vehicle.landing_gears.values()])
    if contacts.shape != (26, 3) or len(np.unique(contacts, axis=0)) != 26:
        raise ValueError('Expected 26 distinct wheel positions')
    with (args.output / 'wheel_contacts.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['gear', 'x_m', 'y_m', 'z_m'])
        for gear in vehicle.landing_gears.values():
            writer.writerows([gear.tag, *contact] for contact in gear.wheel_contacts_m)
    plot_layout(args.output, geometry, contacts, cruise_x)
    report = dict(rcaide_version=RCAIDE.__version__, source_geometry_hash=geometry[3],
                  reference=dict(area_m2=vehicle.reference_area, span_m=vehicle.reference_span, chord_m=vehicle.reference_chord),
                  geometry=dict(lifting_surfaces=list(vehicle.wings.keys()),
                                fuselage_stations=len(vehicle.fuselages.fuselage.segments), wheel_contacts=len(contacts)),
                  sources={str(p.relative_to(ROOT.parents[1])): sha256(p.read_bytes()).hexdigest()
                           for p in (SKIN, CASE / 'geometry.json', WING, REF, MASS, STATES, REPORT, CFD_MESH)},
                  tank_stations_m=[x for x, _ in TANKS], tank_capacity_t=[c for _, c in TANKS],
                  vlm_scope='Execution check on lifting surfaces only. No validated coefficients or drag.',
                  vlm_smoke=smoke, loadings=loadings, approach_fuel_example=approach,
                  rigid_ground_clearance=clearance)
    (args.output / 'verification.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'Built {vehicle.tag}: {len(contacts)} wheel contacts, {len(loadings)} loadings, {len(smoke)} VLM cases.')
    print(args.output / 'verification.json')


if __name__ == '__main__':
    main()
