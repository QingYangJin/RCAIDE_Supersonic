"""Native RCAIDE fuel and extended landing gear layout for Ma25."""

from copy import deepcopy
import json
from pathlib import Path
from shutil import copyfile

import numpy as np
import RCAIDE
from RCAIDE.Framework.Core import Data
from RCAIDE.Library.Methods.Geometry.Airfoil.import_airfoil_geometry import import_airfoil_geometry
from RCAIDE.Library.Methods.Geometry.Planform.wing_planform import wing_planform
from RCAIDE.Library.Plots.Geometry.generate_3d_fuel_tank_points import generate_integral_fuel_tank_points

from ma25_vehicle import DEFAULT_OUTPUT, build_vehicle, surface_data


LAYOUT = Path(__file__).with_name('ma25_layout.json')
NATIVE_FILE = 'Ma25_Layout.rcaide.json'
TANK_IDS = ('t1', 't2', 't3', 't4')
WING_PRIMARY_LAYOUT = Path(__file__).with_name('ma25_layout_wing_primary.json')
WING_PRIMARY_OUTPUT = DEFAULT_OUTPUT.with_name('ma25-rcaide-wing-primary-20261210')
CONTINUOUS_LAYOUT = Path(__file__).with_name('ma25_layout_continuous.json')
CONTINUOUS_OUTPUT = DEFAULT_OUTPUT.with_name('ma25-rcaide-continuous-tanks-20261210')


def tank_collection(vehicle):
    return vehicle.networks.fuel.fuel_lines.fuel_line.fuel_tanks


def tank_specs(config):
    return config['tanks'] if 'tanks' in config else {tag: config[tag] for tag in TANK_IDS}


def tank_sections(host, limits):
    """Expand the native pair of boundary tags to all plotting stations."""
    tags = list(host.segments.keys())
    first, last = (tags.index(tag) for tag in limits)
    if last <= first:
        raise ValueError(f'油箱起止截面必须按顺序排列。{limits}')
    return tags[first:last + 1]


def add_fuselage_frames(body, positions):
    segments = list(body.segments)
    locations = np.array([segment.percent_x_location for segment in segments])
    for tag, x in positions.items():
        station = (x - body.origin[0][0]) / body.lengths.total
        if not 0 < station < 1 or tag in body.segments or any(
                abs(station - segment.percent_x_location) < 1e-8 for segment in body.segments):
            raise ValueError(f'机身截面 {tag} 与现有截面重合或超出机身。')
        new = RCAIDE.Library.Components.Fuselages.Segments.Ellipse_Segment()
        new.tag = tag
        new.percent_x_location = station
        for field in ('width', 'height', 'percent_y_location', 'percent_z_location', 'curvature'):
            new[field] = float(np.interp(station, locations, [segment[field] for segment in segments]))
        body.append_segment(new)
    ordered = sorted(body.segments, key=lambda segment: segment.percent_x_location)
    body.segments.clear()
    for segment in ordered:
        body.append_segment(segment)


def add_wing_ribs(wing, positions):
    """Insert ribs at interpolated sections of the existing main wing."""
    segments = list(wing.segments)
    y_root = wing.origin[0][1]
    semi_span = wing.spans.projected / 2
    stations = np.array([segment.percent_span_location for segment in segments])
    for tag, y in positions.items():
        station = (y - y_root) / semi_span
        if not 0 < station < 1 or tag in wing.segments or np.isclose(station, stations, atol=1e-8).any():
            raise ValueError(f'翼肋 {tag} 与已有截面重合或超出主翼。')
        inboard, outboard = np.searchsorted(stations, station) - 1, np.searchsorted(stations, station)
        if segments[inboard].airfoil.coordinate_file != segments[outboard].airfoil.coordinate_file:
            raise ValueError(f'翼肋 {tag} 两侧需要使用相同的翼型。')
        rib = deepcopy(segments[inboard])
        rib.tag = tag
        rib.percent_span_location = station
        for field in ('root_chord_percent', 'twist'):
            rib[field] = float(np.interp(station, stations, [segment[field] for segment in segments]))
        wing.append_segment(rib)
    ordered = sorted(wing.segments, key=lambda segment: segment.percent_span_location)
    wing.segments.clear()
    for segment in ordered:
        wing.append_segment(segment)
    wing_planform(wing)


def annulus_sections(fuselage, tank):
    sections = [fuselage.segments[tag] for tag in tank_sections(fuselage, tank.segments_bounding_tank)]
    centers = np.array([[s.percent_x_location, s.percent_y_location, s.percent_z_location]
                        for s in sections]) * fuselage.lengths.total + fuselage.origin[0]
    outer = (np.array([[s.width, s.height] for s in sections]) / 2
             - tank.ma25_annulus.outer_inset_m)
    inner = outer - tank.ma25_annulus.radial_depth_m
    return centers, outer, inner


def aisle_bounds(fuselage, tank):
    centers, _, _ = annulus_sections(fuselage, tank)
    half_width = tank.ma25_annulus.aisle_width_m / 2
    half_height = tank.ma25_annulus.aisle_height_m / 2
    return (centers[0, 0], centers[-1, 0], -half_width, half_width, -half_height, half_height)


def fit_annulus(fuselage, tank):
    dimensions = [tank.ma25_annulus[key] for key in ('outer_inset_m', 'radial_depth_m',
                                                    'aisle_width_m', 'aisle_height_m')]
    if not np.all(np.isfinite(dimensions)) or not np.all(np.asarray(dimensions) > 0):
        raise ValueError('环形油箱的间隙、径向厚度和通道尺寸必须为正数。')
    centers, outer, inner = annulus_sections(fuselage, tank)
    _, _, y0, y1, z0, z1 = aisle_bounds(fuselage, tank)
    corners = np.array([[y, z] for y in (y0, y1) for z in (z0, z1)])
    if (inner <= 0).any() or (((corners - centers[:, None, 1:]) / inner[:, None])**2).sum(2).max() >= 1:
        raise ValueError('环形油箱侵入中部通行包络。')
    # Three-point Gauss quadrature integrates the sectional area and its first
    # moment exactly with linearly lofted elliptical semiaxes and centers.
    fraction = (1 + np.array([-np.sqrt(3/5), 0., np.sqrt(3/5)])) / 2
    weight = np.array([5/18, 4/9, 5/18])
    def interpolate(rows):
        return rows[:-1, None] + np.diff(rows, axis=0)[:, None] * fraction[None, :, None]
    areas = np.pi * (interpolate(outer).prod(2) - interpolate(inner).prod(2))
    volumes = areas * weight * np.diff(centers[:, 0])[:, None]
    volume = float(volumes.sum())
    centroid = (volumes[..., None] * interpolate(centers)).sum(axis=(0, 1)) / volume
    tank.origin = tank.fuel.origin = [centers[0].tolist()]
    tank.fuel.mass_properties.center_of_gravity = [(centroid - centers[0]).tolist()]
    tank.volume_properties.gross_volume = tank.volume_properties.net_volume = volume
    tank.lengths.external = float(centers[-1, 0] - centers[0, 0])
    tank.widths.external, tank.heights.external = (2 * outer.max(axis=0)).tolist()


def tank_surfaces(vehicle, tank):
    if tank.get('ma25_annulus'):
        centers, outer, inner = annulus_sections(vehicle.fuselages[tank.fuselage_tag], tank)
        theta = np.linspace(0, 2*np.pi, 97)
        radial = np.c_[np.cos(theta), np.sin(theta)]
        def surface(axes):
            rings = np.broadcast_to(centers[:, None], (len(centers), len(theta), 3)).copy()
            rings[..., 1:] += axes[:, None] * radial
            return rings
        outside, inside = surface(outer), surface(inner)
        return [outside, inside[:, ::-1], np.stack((inside[0], outside[0])),
                np.stack((outside[-1], inside[-1]))]
    if tank.wing_tag:
        wing = vehicle.wings[tank.wing_tag]
        sections = [wing.segments[tag] for tag in tank_sections(wing, tank.segments_bounding_tank)]
        foils = [import_airfoil_geometry(section.airfoil.coordinate_file, 101) for section in sections]
        bounds = np.column_stack((tank.segments_percent_chord_start, tank.segments_percent_chord_end))

        def wing_ring(index, x):
            section, foil = sections[index], foils[index]
            upper = np.interp(x, foil.x_upper_surface, foil.y_upper_surface)
            lower = np.interp(x, foil.x_lower_surface, foil.y_lower_surface)
            chord = wing.chords.root * section.root_chord_percent
            chord_x = np.r_[x, x[::-1], x[0]] * chord
            chord_z = np.r_[upper, lower[::-1], upper[0]] * chord
            cos, sin = np.cos(section.twist), np.sin(section.twist)
            ring = np.c_[cos * chord_x + sin * chord_z, np.zeros(len(chord_x)),
                         -sin * chord_x + cos * chord_z]
            return ring + np.asarray(wing.origin[0]) + section.origin[0]

        # Sample the wing loft at matching chord fractions on both ribs. The
        # stock preview clamps X on each rib while retaining its old thickness.
        points = []
        for index in range(len(sections) - 1):
            for weight in np.linspace(0, 1, 8, endpoint=False):
                front, rear = (1 - weight) * bounds[index] + weight * bounds[index + 1]
                x = np.linspace(front, rear, 41)
                points.append((1 - weight) * wing_ring(index, x) + weight * wing_ring(index + 1, x))
        points.append(wing_ring(-1, np.linspace(*bounds[-1], 41)))
        points = np.stack([np.tile(points[0].mean(axis=0), (len(points[0]), 1)),
                           *points, np.tile(points[-1].mean(axis=0), (len(points[0]), 1))])
        return [points, points * [1, -1, 1]] if wing.xz_plane_symmetric else [points]
    fuselage = vehicle.fuselages[tank.fuselage_tag]
    sections = tank_sections(fuselage, tank.segments_bounding_tank)
    return [generate_integral_fuel_tank_points(fuselage, tank, sections, 97).PTS]


def skin_heights(geometry, x, y):
    """Intersect a vertical line with the source mesh by barycentric interpolation."""
    points, triangles, _, _ = geometry
    faces = points[triangles]
    xy = faces[..., :2]
    mask = np.all(xy.min(axis=1) <= [x, y], axis=1) & np.all(xy.max(axis=1) >= [x, y], axis=1)
    a, b, c = faces[mask].transpose(1, 0, 2)
    p, q = b - a, c - a
    denom = p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]
    dx, dy = x - a[:, 0], y - a[:, 1]
    regular = np.abs(denom) > 1e-10
    denom = np.where(regular, denom, 1.)
    u = (dx * q[:, 1] - dy * q[:, 0]) / denom
    v = (p[:, 0] * dy - p[:, 1] * dx) / denom
    inside = regular & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1. + 1e-9)
    heights = a[inside, 2] + u[inside] * p[inside, 2] + v[inside] * q[inside, 2]
    if heights.size == 0:
        raise ValueError(f'起落架安装点超出外形范围。X={x:g}, Y={y:g}')
    return heights


def build_gears(vehicle, config, geometry):
    specs = [('nose_gear', config['nose_x'], 0., config['nose_tire'], 1)]
    for name in ('inner', 'outer'):
        for side, sign in (('left', -1), ('right', 1)):
            specs.append((f'main_gear_{name}_{side}', config['main_x'],
                          sign * config[f'{name}_y'], config['main_tire'], 3))
    if not 0 < config['inner_y'] < config['outer_y'] or config['nose_x'] >= config['main_x']:
        raise ValueError('检查前主轴站位以及内外主架横向位置。')
    if not all(np.isfinite(value) for value in (
        config['nose_x'], config['main_x'], config['ground_z'], config['inner_y'],
        config['outer_y'], config['axle_pitch'], config['tire_pitch'],
    )):
        raise ValueError('起落架坐标和尺寸必须是有限数。')
    for name, x, y, dimension, axles in specs:
        diameter, rim, width = (dimension[key] for key in ('diameter', 'rim', 'width'))
        pitch_x, pitch_y = config['axle_pitch'], config['tire_pitch']
        if not 0 < rim < diameter or not 0 < width < pitch_y or (axles > 1 and diameter >= pitch_x):
            raise ValueError(f'{name} 的轮胎直径、轮辋、宽度和轮距不相容。')
        axle_z = config['ground_z'] + diameter / 2
        # Use the outer skin underside for the concept attachment datum.
        strut_z = float(skin_heights(geometry, x, y).min())
        if strut_z <= axle_z:
            raise ValueError(f'{name} 支柱下端高于安装点。')
        gear = vehicle.landing_gears[name]
        gear.origin = [[float(x), float(y), strut_z]]
        gear.strut_length = strut_z - axle_z
        gear.tire_diameter, gear.rim_diameter, gear.tire_width = diameter, rim, width
        # RCAIDE stores clear tire spacing and adds D/w when plotting wheel centres.
        gear.longitudinal_wheel_spacing = pitch_x - diameter if axles > 1 else 0.
        gear.lateral_wheel_spacing = pitch_y - width
        gear.wheel_contacts_m = wheel_centers(gear).tolist()
        for point in gear.wheel_contacts_m:
            point[2] -= diameter / 2
    contacts = np.concatenate([gear.wheel_contacts_m for gear in vehicle.landing_gears])
    if len(np.unique(contacts, axis=0)) != 26:
        raise ValueError('起落架应有 26 个独立接地点。')
    for i, gear in enumerate(vehicle.landing_gears):
        for neighbor in list(vehicle.landing_gears)[i + 1:]:
            dx = np.abs(wheel_centers(gear)[:, None, 0] - wheel_centers(neighbor)[None, :, 0])
            dy = np.abs(wheel_centers(gear)[:, None, 1] - wheel_centers(neighbor)[None, :, 1])
            if ((dx < (gear.tire_diameter + neighbor.tire_diameter) / 2)
                    & (dy < (gear.tire_width + neighbor.tire_width) / 2)).any():
                raise ValueError(f'{gear.tag} 与 {neighbor.tag} 轮胎布置相交。')


def wheel_centers(gear):
    n_x = gear.number_of_gear_types_in_tandem
    n_y = gear.number_of_wheels_in_gear_type
    pitch_x = gear.longitudinal_wheel_spacing + gear.tire_diameter
    pitch_y = gear.lateral_wheel_spacing + gear.tire_width
    x, y, z = gear.origin[0]
    return np.array([[x + (i - (n_x-1)/2) * pitch_x, y + (j - (n_y-1)/2) * pitch_y,
                      z - gear.strut_length] for i in range(n_x) for j in range(n_y)])


def wing_tank_gear_clearances(vehicle, tank):
    """Chordwise clearance behind the plan projection of the deployed main wheels."""
    rings = tank_surfaces(vehicle, tank)[0][1:-1]
    y = rings[:, 0, 1]
    front = rings[..., 0].min(axis=1)
    clearances = {}
    for gear in vehicle.landing_gears:
        if not gear.tag.startswith('main_gear'):
            continue
        wheels = wheel_centers(gear)
        low = max(y[0], np.abs(wheels[:, 1]).min() - gear.tire_width / 2)
        high = min(y[-1], np.abs(wheels[:, 1]).max() + gear.tire_width / 2)
        if low <= high:
            stations = np.r_[low, y[(y > low) & (y < high)], high]
            aft_wheel = wheels[:, 0].max() + gear.tire_diameter / 2
            clearances[gear.tag] = float(np.interp(stations, y, front).min() - aft_wheel)
    return clearances


def build_tanks(vehicle, config):
    tanks = tank_collection(vehicle)
    tanks.clear()
    fill = float(config['fill_fraction'])
    if not 0 < fill <= 1:
        raise ValueError('油箱可装比例必须在 0 至 1 之间。')
    for name, row in tank_specs(config).items():
        host_tag = row['host']
        classes = RCAIDE.Library.Components.Powertrain.Sources.Fuel_Tanks
        tank = classes.Fuel_Tank() if 'annulus' in row else classes.Integral_Tank()
        tank.tag = name
        # Jet A provides an editable reference density for the volume screen.
        tank.fuel = RCAIDE.Library.Attributes.Propellants.Jet_A()
        tank.fuel.tag = f'{name}_jet_a'
        tank.segments_bounding_tank = row['segments']
        if host_tag in vehicle.fuselages:
            tank.fuselage_tag = host_tag
            host = vehicle.fuselages[host_tag]
            tank_sections(host, row['segments'])
            front, rear = (float(host.origin[0][0] + host.lengths.total
                                * host.segments[tag].percent_x_location) for tag in row['segments'])
            bay = vehicle.cargo_bays.cargo_bay
            if front < bay.origin[0][0] + bay.length and rear > bay.origin[0][0]:
                raise ValueError(f'{name} 的机身油箱与货舱包络重合。')
            if front <= vehicle.landing_gears.nose_gear.origin[0][0] <= rear:
                raise ValueError(f'{name} 的机身油箱跨越前起落架站位。')
            if 'annulus' in row:
                tank.ma25_annulus = Data(row['annulus'])
                if rear > bay.origin[0][0] - float(config['annulus_cargo_gap_m']):
                    raise ValueError(f'{name} 的后端超出货舱前保留区。')
        else:
            tank.wing_tag = host_tag
            host = vehicle.wings[host_tag]
            segments = tank_sections(host, row['segments'])
            head, tail = np.asarray(row['front']), np.asarray(row['rear'])
            if head.shape != (len(segments),) or tail.shape != head.shape or not np.all(
                    (0 < head) & (head < tail) & (tail < 1)):
                raise ValueError(f'{name} 每个翼段截面都需要一对 0 至 1 的前后弦向边界。')
            if any(host.segments[tag].root_chord_percent <= 0 for tag in segments):
                raise ValueError(f'{name} 油箱截面不能位于零弦长翼尖。')
            tank.segments_percent_chord_start = head.tolist()
            tank.segments_percent_chord_end = tail.tolist()
            tank.xz_plane_symmetric = host.xz_plane_symmetric
            if row.get('route_behind_main_gear'):
                clearances = wing_tank_gear_clearances(vehicle, tank)
                if any(distance <= 0 for distance in clearances.values()):
                    raise ValueError(f'{name} 的前边界侵入放下的主轮投影。')
        tanks[name] = tank
    validate_tank_separation(vehicle)
    for tank in tanks:
        if tank.get('ma25_annulus'):
            fit_annulus(vehicle.fuselages[tank.fuselage_tag], tank)
        else:
            tank.compute_volume(vehicle.wings, vehicle.fuselages, tanks)
        volume = float(tank.volume_properties.net_volume)
        if not np.isfinite(volume) or volume <= 0:
            raise ValueError(f'{tank.tag} 未生成有效容积。')
        tank.capacity_kg = volume * tank.fuel.density * fill
        tank.fuel.volume_properties.net_volume = volume
        if tank.fuselage_tag and not tank.get('ma25_annulus'):
            # The installed RCAIDE fuselage routine reports absolute local X as a
            # CG offset and uses section height as Z. Reset to consistent axes.
            host = vehicle.fuselages[tank.fuselage_tag]
            sections = tank_sections(host, tank.segments_bounding_tank)
            rings = [host.segments[tag] for tag in sections]
            x = np.array([s.percent_x_location * host.lengths.total + host.origin[0][0] for s in rings])
            area = np.array([np.pi * s.width * s.height / 4 for s in rings])
            z = np.array([s.percent_z_location * host.lengths.total + host.origin[0][2] for s in rings])
            weights = np.diff(x) * (area[:-1] + area[1:] + np.sqrt(area[:-1] * area[1:])) / 3
            cg = np.array([np.average((x[:-1] + x[1:]) / 2, weights=weights), 0.,
                           np.average((z[:-1] + z[1:]) / 2, weights=weights)])
            tank.origin = tank.fuel.origin = [[x[0], 0., z[0]]]
            tank.fuel.mass_properties.center_of_gravity = [(cg - tank.origin[0]).tolist()]
        elif tank.xz_plane_symmetric:
            x, _, z = tank.origin[0]
            tank.origin = tank.fuel.origin = [[x, 0., z]]
        tank.mass_properties.center_of_gravity = deepcopy(tank.fuel.mass_properties.center_of_gravity)
    vehicle.volume_properties.max_fuel = float(sum(tank.volume_properties.net_volume for tank in tanks))
    vehicle.mass_properties.max_fuel = float(sum(tank.capacity_kg for tank in tanks))


def validate_tank_separation(vehicle):
    tanks = list(tank_collection(vehicle))
    for i, tank in enumerate(tanks):
        for other in tanks[i+1:]:
            if tank.fuselage_tag and tank.fuselage_tag == other.fuselage_tag:
                host = vehicle.fuselages[tank.fuselage_tag]
                overlap = set(tank_sections(host, tank.segments_bounding_tank)) & set(
                    tank_sections(host, other.segments_bounding_tank))
                if len(overlap) > 1:
                    raise ValueError(f'{tank.tag} 与 {other.tag} 的机身油箱相交。')
            if tank.wing_tag and tank.wing_tag == other.wing_tag:
                host = vehicle.wings[tank.wing_tag]
                tags = tank_sections(host, tank.segments_bounding_tank)
                other_tags = tank_sections(host, other.segments_bounding_tank)
                common = [tag for tag in tags if tag in other_tags]
                if len(common) < 2:
                    continue
                a = [tags.index(tag) for tag in common]
                b = [other_tags.index(tag) for tag in common]
                same_side = any(np.all(np.asarray(left)[idx] <= np.asarray(right)[idx2])
                                for left, right, idx, idx2 in (
                                    (tank.segments_percent_chord_end, other.segments_percent_chord_start, a, b),
                                    (other.segments_percent_chord_end, tank.segments_percent_chord_start, b, a),
                                ))
                if not same_side:
                    raise ValueError(f'{tank.tag} 与 {other.tag} 的机翼油箱相交。')


def tank_cg(tank):
    return np.asarray(tank.fuel.origin[0]) + tank.fuel.mass_properties.center_of_gravity[0]


def build_packaged_vehicle(config=None, output=DEFAULT_OUTPUT):
    if config is None:
        config = json.loads(LAYOUT.read_text(encoding='utf-8'))
    geometry = surface_data()
    vehicle = build_vehicle(output, geometry)
    previous = [tank.fuel.mass_properties.mass for tank in tank_collection(vehicle)]
    if 'cargo_x_bounds_m' in config:
        front, rear = config['cargo_x_bounds_m']
        bay = vehicle.cargo_bays.cargo_bay
        cargo_cg_x = bay.origin[0][0] + bay.mass_properties.center_of_gravity[0][0]
        if not 0 < front < cargo_cg_x < rear < vehicle.fuselages.fuselage.lengths.total:
            raise ValueError('货舱前后边界必须在机身内，且包围商载重心。')
        bay.origin[0][0] = front
        bay.length = rear - front
        bay.mass_properties.center_of_gravity[0][0] = cargo_cg_x - front
    add_fuselage_frames(vehicle.fuselages.fuselage, config['fuel']['fuselage_frames_m'])
    if config['fuel'].get('wing_ribs_y_m'):
        add_wing_ribs(vehicle.wings.main_wing, config['fuel']['wing_ribs_y_m'])
    build_gears(vehicle, config['gear'], geometry)
    build_tanks(vehicle, config['fuel'])
    tanks = list(tank_collection(vehicle))
    capacities = np.array([tank.capacity_kg for tank in tanks])
    if 'reference_fuel_t' in config:
        loads = 1000 * np.array([config['reference_fuel_t'][tank.tag] for tank in tanks], dtype=float)
        if not np.all(np.isfinite(loads) & (loads >= 0) & (loads <= capacities)):
            raise ValueError('参考燃油分配必须在各箱容量内。')
    else:
        # Retain the original layout's loading convention for its existing users.
        loads = np.minimum(previous, capacities)
        missing = float(sum(previous) - sum(loads))
        if missing > 1e-8:
            target = np.dot(np.asarray(previous) - loads, [28., 45., 52.5, 63.5]) / missing
            for i in np.argsort([abs(tank_cg(t)[0] - target) for t in tanks]):
                addition = min(missing, capacities[i] - loads[i])
                loads[i] += addition
                missing -= addition
    for tank, load in zip(tanks, loads):
        tank.fuel.mass_properties.mass = float(load)
    dry = vehicle.fixed_mass_ledger
    total = sum(float(row['质量 (t)']) * 1000 for row in dry) + float(loads.sum())
    moment = sum(float(row['质量矩 (t·m)']) * 1000 for row in dry)
    moment += np.dot(loads, [tank_cg(tank)[0] for tank in tanks])
    vehicle.mass_properties.takeoff = total
    vehicle.mass_properties.fuel = float(loads.sum())
    vehicle.mass_properties.center_of_gravity = [[float(moment / total), 0., 0.]]
    return vehicle


def export_native(vehicle, path):
    import rcaide_io

    for wing in vehicle.wings:
        for section in wing.segments:
            airfoil = Path(section.airfoil.coordinate_file)
            local = path.parent / airfoil.name
            if airfoil.resolve() != local.resolve() and (
                    not local.exists() or local.read_bytes() != airfoil.read_bytes()):
                copyfile(airfoil, local)
    old_vehicle = rcaide_io.vehicle
    try:
        rcaide_io.vehicle = vehicle
        document = rcaide_io.write_to_json()
    finally:
        rcaide_io.vehicle = old_vehicle
    temporary = path.with_suffix('.tmp')
    temporary.write_text(document, encoding='utf-8')
    temporary.replace(path)


def main():
    vehicle = build_packaged_vehicle()
    path = DEFAULT_OUTPUT / NATIVE_FILE
    export_native(vehicle, path)
    import rcaide_io
    rcaide_io.read_from_json(path.read_text(encoding='utf-8'), source_dir=str(path.parent))
    loaded = rcaide_io.vehicle
    for before, after in zip(tank_collection(vehicle), tank_collection(loaded), strict=True):
        assert type(before) is type(after) and before.tag == after.tag
        assert list(before.segments_bounding_tank) == list(after.segments_bounding_tank)
        np.testing.assert_allclose(before.capacity_kg, after.capacity_kg)
        for points in tank_surfaces(loaded, after):
            assert np.isfinite(points).all()
        print(after.tag, after.wing_tag or after.fuselage_tag,
              round(after.volume_properties.net_volume, 3), round(after.capacity_kg/1000, 3),
              round(after.fuel.mass_properties.mass/1000, 3), tank_cg(after).round(3))
    for before, after in zip(vehicle.landing_gears, loaded.landing_gears, strict=True):
        assert type(before) is type(after) and before.tag == after.tag
        np.testing.assert_allclose(wheel_centers(before), wheel_centers(after))
        print(after.tag, np.round(after.origin, 3), round(after.strut_length, 3))
    print('total', loaded.mass_properties.max_fuel / 1000, loaded.mass_properties.fuel / 1000,
          loaded.mass_properties.center_of_gravity, path)


if __name__ == '__main__':
    main()
