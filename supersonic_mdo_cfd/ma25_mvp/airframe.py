"""Parameterized outer mold line for the forebody, fuselage and double-delta wing."""

from dataclasses import dataclass, replace
from hashlib import sha256
from math import comb
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
from scipy.interpolate import CubicSpline, PchipInterpolator

from .geometry import GeometryConfig, VerticalEnvelope, generate_forebody
from .wing import WingPlanform, build_v3_equivalent_wing, build_vsp_wing, wing_surface_grid
from .wing_cst import WingCST, chord_stations


_ELLIPTIC_WEIGHTS = ((1., 1., 1.), (1., 1., 1.), (1., 1., 1.))
_ZERO_WEIGHTS = ((0., 0., 0.), (0., 0., 0.), (0., 0., 0.))
AIRFRAME_FOREBODY = GeometryConfig(shock_angle_deg=20.0,
                                   upper_crown_controls_m=(0.45, 2.15, 4.75))


@dataclass(frozen=True)
class BodyCST:
    cabin_start_m: float = 34.0
    taper_start_m: float = 63.0
    tail_x_m: float = 73.0
    half_width_m: float = 4.23
    mid_z_m: float = -0.25
    upper_height_m: float = 3.35
    lower_height_m: float = 2.90
    upper_weights: tuple = _ELLIPTIC_WEIGHTS
    lower_weights: tuple = _ELLIPTIC_WEIGHTS
    tail_cap_radius_m: float = 0.0
    tail_cone_angle_deg: float = 18.0
    tail_cone_length_m: float = 1.2
    waist_width_delta_m: float = 0.0
    waist_height_delta_m: float = 0.0
    full_section_x_m: float | None = None
    entry_scale: float = 1.0


@dataclass(frozen=True)
class Junction:
    wing_root_x_m: float = 37.0
    wing_root_y_m: float = 5.15
    wing_root_z_m: float = -0.50
    body_start_m: float = 34.5
    body_end_m: float = 66.0
    max_opening_deg: float = 35.0
    upper_weights_m: tuple = _ZERO_WEIGHTS
    lower_weights_m: tuple = _ZERO_WEIGHTS
    smooth_edges: bool = False
    leading_handle_m: float = 1.4
    trailing_handle_m: float = 0.1
    aft_opening_scale: float = 0.75
    wrap_forebody: bool = False


@dataclass(frozen=True)
class CargoBox:
    x_min_m: float
    y_min_m: float
    z_min_m: float
    length_m: float
    width_m: float
    height_m: float
    clearance_m: float = 0.10


@dataclass(frozen=True)
class Airframe:
    vertices: np.ndarray
    faces: np.ndarray
    regions: np.ndarray
    geometry_hash: str
    volume_m3: float
    wetted_area_m2: float
    cargo_vertical_margin_m: float
    cargo_lateral_margin_m: float
    wing_root_le_m: tuple
    forebody_tail_x_m: float
    leading_guide_m: np.ndarray | None = None
    tail_root_checks: dict | None = None

    def centerline_roof(self, region):
        """Return the X-Z roofline vertices cut by the aircraft symmetry plane."""
        if region not in ("forebody_upper", "forebody_transition", "fuselage"):
            raise ValueError(f"Unsupported roofline region: {region}")
        points = self.vertices[np.unique(self.faces[self.regions == region])]
        points = points[np.isclose(points[:, 1], 0, atol=1e-9, rtol=0)]
        x, inverse = np.unique(points[:, 0], return_inverse=True)
        roof = np.full(len(x), -np.inf)
        np.maximum.at(roof, inverse, points[:, 2])
        return np.column_stack((x, roof))


def vsp_references(path):
    data = path.read_bytes()
    root = ElementTree.fromstring(data)

    def values(component, group, fields):
        results = []
        for field in fields:
            matches = root.findall(f"./Vehicle/Geom/ParmContainer[Name='{component}']/{group}/{field}")
            if len(matches) != 1 or "Value" not in matches[0].attrib:
                raise ValueError(f"Expected one {component}/{group}/{field} in the VSP reference")
            results.append(float(matches[0].attrib["Value"]))
        return results

    z_min, height = values("fuselage_2", "BBox", ("Z_Min", "Z_Len"))
    z_wing, = values("main_wing", "XForm", ("Z_Location",))
    box = values("Box", "BBox", ("X_Min", "Y_Min", "Z_Min", "X_Len", "Y_Len", "Z_Len"))
    return VerticalEnvelope(z_min, z_min + height, z_wing), CargoBox(*box), sha256(data).hexdigest()


def _bernstein(t, order):
    return np.stack([comb(order, i) * t**i * (1 - t)**(order - i) for i in range(order + 1)],
                    axis=-1)


def _body_section(body, x, angle):
    """Evaluate both skins at transverse angle measured inward from the widest point."""
    s = (x - body.cabin_start_m) / (body.tail_x_m - body.cabin_start_m)
    f = np.clip((x - body.taper_start_m) / (body.tail_x_m - body.taper_start_m), 0, 1)
    scale = (1 - f)**2 * (1 + 2 * f)
    waist_s = np.clip((x - body.cabin_start_m) / (body.taper_start_m - body.cabin_start_m), 0, 1)
    waist = 16 * waist_s**2 * (1 - waist_s)**2
    width = body.half_width_m * scale + body.waist_width_delta_m * waist
    top = body.upper_height_m * scale + body.waist_height_delta_m * waist
    bottom = body.lower_height_m * scale + body.waist_height_delta_m * waist
    if body.full_section_x_m is not None:
        q = np.clip((x - body.cabin_start_m) / (body.full_section_x_m - body.cabin_start_m), 0, 1)
        entry = body.entry_scale + (1 - body.entry_scale) * q**2 * (3 - 2 * q)
        width, top, bottom = width * entry, top * entry, bottom * entry
    weight_scale = 1.0
    if body.tail_cap_radius_m:
        cone_start, cap_start, cap_edge = _tail_joins(body)
        slope = -np.tan(np.deg2rad(body.tail_cone_angle_deg))
        cone_radius = cap_edge + slope * (x - cap_start)
        shoulder_length = cone_start - body.taper_start_m
        u = np.clip((x - body.taper_start_m) / shoulder_length, 0, 1)
        start_radius = cap_edge + slope * (cone_start - cap_start)
        # Polar sampling of the sphere avoids axial clustering near its pole.
        depth = np.clip(body.tail_x_m - x.real, 0, body.tail_x_m - cap_start)
        cap_radius = np.sqrt(depth * (2 * body.tail_cap_radius_m - depth))

        def dimension(before, initial):
            shoulder = _hermite(initial, start_radius, 0, slope * shoulder_length, u)
            return np.where(x.real < body.taper_start_m, before,
                            np.where(x.real < cone_start, shoulder,
                                     np.where(x.real < cap_start, cone_radius, cap_radius)))

        width = dimension(width, body.half_width_m)
        top = dimension(top, body.upper_height_m)
        bottom = dimension(bottom, body.lower_height_m)
        weight_scale = (1 - u)**2 * (1 + 2 * u)
    transverse = np.cos(angle)
    dtype = np.result_type(x, angle, float)
    section = np.empty((2, *np.broadcast_shapes(np.shape(x), np.shape(angle)), 3), dtype=dtype)
    section[..., 0] = x
    section[..., 1] = width * transverse
    for i, (height, weights) in enumerate(((top, body.upper_weights),
                                          (-bottom, body.lower_weights))):
        shape = np.einsum("...i,ij,...j->...", _bernstein(s, 2), weights,
                          _bernstein(transverse**2, 2))
        if body.tail_cap_radius_m:
            shape = 1 + weight_scale * (shape - 1)
        section[i, ..., 2] = body.mid_z_m + height * np.sin(angle) * shape
    return section


def _tail_joins(body):
    angle = np.deg2rad(body.tail_cone_angle_deg)
    cap_start = body.tail_x_m - body.tail_cap_radius_m * (1 - np.sin(angle))
    return cap_start - body.tail_cone_length_m, cap_start, body.tail_cap_radius_m * np.cos(angle)


def _aft_stations(body, attach_end):
    if not body.tail_cap_radius_m:
        return np.linspace(attach_end, body.tail_x_m, 31)[1:]
    cone_start, cap_start, _ = _tail_joins(body)
    angles = np.linspace(np.deg2rad(body.tail_cone_angle_deg), np.pi / 2, 7)
    cap_x = body.tail_x_m - body.tail_cap_radius_m * (1 - np.sin(angles))
    return np.r_[np.linspace(attach_end, cone_start, 27)[1:],
                 np.linspace(cone_start, cap_start, 5)[1:], cap_x[1:]]


def _hermite(a, b, da, db, t):
    return ((1 - t)**2 * (1 + 2 * t) * a + t**2 * (3 - 2 * t) * b
            + t * (1 - t)**2 * da + t**2 * (t - 1) * db)


def _pitch(points, angle):
    """Rotate about the lateral axis, with positive angle raising the nose."""
    c, s = np.cos(angle), np.sin(angle)
    result = np.empty_like(points)
    result[..., 0] = c * points[..., 0] + s * points[..., 2]
    result[..., 1] = points[..., 1]
    result[..., 2] = -s * points[..., 0] + c * points[..., 2]
    return result


def _pitch_forebody(mesh, angle):
    mid = mesh.tail_section.shape[1] // 2
    pivot = mesh.tail_section[:, mid].mean(axis=0)
    def positions(points):
        return _pitch(points - pivot, angle) + pivot
    return replace(mesh, vertices=positions(mesh.vertices),
                   tail_section=positions(mesh.tail_section),
                   tail_tangents=_pitch(mesh.tail_tangents, angle))


def _pitch_wing(wing, stations, increments):
    angle = PchipInterpolator(stations, increments)(wing[0, :, 0, 1])
    leading = wing[:, :, 0:1].mean(axis=0, keepdims=True)
    trailing = wing[:, :, -1:].mean(axis=0, keepdims=True)
    pivot = leading + .25 * (trailing - leading)
    return _pitch(wing - pivot, np.radians(angle)[:, None]) + pivot


def _forebody_bridge(body, mesh, x, angle, base_angle, reference_x=None):
    """Evaluate the same forebody loft at both full and cut cross sections."""
    middle = mesh.tail_section.shape[1] // 2
    tail = mesh.tail_section[::-1, middle:]
    tangent = mesh.tail_tangents[::-1, middle:]
    if angle.ndim == 1:
        values, slopes = tail, tangent
    else:
        values, slopes = (CubicSpline(base_angle[::-1], sample[:, ::-1], axis=1)(angle)
                          for sample in (tail, tangent))
    start_x = tail[0, 0, 0] if reference_x is None else reference_x
    length = body.cabin_start_m - start_x
    target = _body_section(body, body.cabin_start_m, angle)
    target_dx = _body_section(body, body.cabin_start_m + 1e-25j, angle).imag / 1e-25
    if angle.ndim == 1:
        values, slopes, target, target_dx = (v[:, None] for v in (values, slopes, target, target_dx))
    u = np.linspace(0, 1, len(x)) if angle.ndim == 1 else (x - start_x) / length
    u = u[None, :, None, None]
    return _hermite(values, target, length * slopes, length * target_dx, u)


def _wrapped_fairing(body, mesh, x, opening, base_angle, body_edge, wing_edge,
                     wing_direction, span, reference_x=None):
    """Build a Hermite patch with each cross-boundary derivative in its skin plane."""
    if wing_direction[0, 0, 0] <= 0:
        raise ValueError("A continuous leading guide requires an aft-swept inner wing")
    step = 1e-5
    ahead = x < body.cabin_start_m
    body_dx = np.empty_like(body_edge)
    body_da = np.empty_like(body_edge)
    for before in (True, False):
        use = ahead == before
        stations, angles = x[use], opening[use]
        if before:
            def section(x, angle):
                return _forebody_bridge(body, mesh, x, angle[:, None],
                                        base_angle, reference_x)[:, :, 0]
        else:
            def section(x, angle):
                return _body_section(body, x, angle)
        body_dx[:, use] = (section(stations + step, angles)
                           - section(stations - step, angles)) / (2 * step)
        body_da[:, use] = (section(stations, angles + step)
                           - section(stations, angles - step)) / (2 * step)
    body_dx[:, 0] = mesh.tail_tangents[::-1, -1]
    dx = wing_edge[0, :, 0] - body_edge[0, :, 0]
    # Walk aft along the body and outward toward its widest point.
    body_tangent = dx[:, None] * body_dx - 3 * opening[:, None] * body_da
    wing_tangent = wing_direction * (dx[0] / wing_direction[0, 0, 0])
    lead_growth = wing_edge[0, 0, 1] - body_edge[0, 0, 1]
    start_growth, end_growth = body_tangent[0, 0, 1], wing_tangent[0, 0, 1]
    if min(start_growth, 3 * lead_growth - start_growth - end_growth, end_growth) <= 0:
        raise ValueError("Leading guide control points must widen continuously")
    points = _hermite(body_edge[:, None], wing_edge[:, None], body_tangent[:, None],
                      wing_tangent[:, None], span[None, :, None, None])
    return points, points[0, :, 0].copy()


def _smooth_fairing(body, junction, x, angle, t, span, body_edge, wing_edge, wing_tangent):
    """Blend spatial edge guides while matching the adjoining skin derivatives."""
    slide = junction.leading_handle_m * (1 - t)**4 - junction.trailing_handle_m * t**4
    step = 1e-3
    body_tangent = _body_section(body, x + 1e-25j * slide, angle * (1 - 1e-25j)).imag / 1e-25
    plus = _body_section(body, x + step * slide, angle * (1 - step))
    minus = _body_section(body, x - step * slide, angle * (1 + step))
    curvature = (plus - 2 * body_edge + minus) / step**2

    order = 8
    start = body_edge + body_tangent / order
    start_second = 2 * start - body_edge + curvature / (order * (order - 1))
    end = wing_edge - wing_tangent / order
    end_second = 2 * end - wing_edge
    controls = np.stack((body_edge, start, start_second,
                         (3 * start_second + end_second) / 4,
                         (start_second + end_second) / 2,
                         (start_second + 3 * end_second) / 4,
                         end_second, end, wing_edge), axis=1)
    return np.einsum("vi,sitc->svtc", _bernstein(span, order), controls)


def _cargo_margins(body_sections, x, cargo):
    limits = np.array([cargo.x_min_m, cargo.y_min_m, cargo.z_min_m,
                       cargo.length_m, cargo.width_m, cargo.height_m, cargo.clearance_m])
    if (not np.isfinite(limits).all() or min(limits[3:6]) <= 0 or cargo.clearance_m < 0):
        raise ValueError("Invalid cargo box or clearance")
    x0 = cargo.x_min_m - cargo.clearance_m
    x1 = cargo.x_min_m + cargo.length_m + cargo.clearance_m
    if x0 < x[0] or x1 >= x[-1]:
        raise ValueError("Cargo and clearance must fit within the central and aft fuselage stations")
    y_box = max(abs(cargo.y_min_m), abs(cargo.y_min_m + cargo.width_m)) + cargo.clearance_m
    z_bottom = cargo.z_min_m - cargo.clearance_m
    z_top = cargo.z_min_m + cargo.height_m + cargo.clearance_m
    samples = np.unique(np.r_[x0, x[(x > x0) & (x < x1)], x1])
    side_clearance = np.interp(samples, x, body_sections[0, :, -1, 1]) - y_box
    if np.min(side_clearance) <= 0:
        raise ValueError("Fuselage width at the cargo box is insufficient")
    triangles = _patch_faces(body_sections.shape[1:3])
    upper = _clipped_z_extrema(body_sections[0].reshape(-1, 3)[triangles], x0, x1, y_box)
    lower = _clipped_z_extrema(body_sections[1].reshape(-1, 3)[triangles], x0, x1, y_box)
    vertical = min(upper[0] - z_top, z_bottom - lower[1])
    if vertical <= 0:
        raise ValueError("Fuselage height at the cargo box is insufficient")
    return vertical, float(np.min(side_clearance))


def _clipped_z_extrema(triangles, x0, x1, y_max):
    # Clip to the rectangular footprint before measuring clearance on planar facets.
    candidates = triangles[(triangles[:, :, 0].max(axis=1) >= x0)
                           & (triangles[:, :, 0].min(axis=1) <= x1)
                           & (triangles[:, :, 1].min(axis=1) <= y_max)]
    low, high = np.inf, -np.inf
    for triangle in candidates:
        polygon = list(triangle)
        for axis, bound, sign in ((0, x0, 1), (0, x1, -1), (1, y_max, -1)):
            clipped = []
            for start, end in zip(polygon, polygon[1:] + polygon[:1]):
                inside_start = sign * (start[axis] - bound) >= 0
                inside_end = sign * (end[axis] - bound) >= 0
                if inside_start != inside_end:
                    fraction = (bound - start[axis]) / (end[axis] - start[axis])
                    clipped.append(start + fraction * (end - start))
                if inside_end:
                    clipped.append(end)
            polygon = clipped
        if polygon:
            z = [point[2] for point in polygon]
            low, high = min(low, min(z)), max(high, max(z))
    return low, high


def _patch_faces(shape):
    ix = np.arange(np.prod(shape)).reshape(shape)
    a, b, c, d = ix[:-1, :-1], ix[1:, :-1], ix[1:, 1:], ix[:-1, 1:]
    return np.stack((np.stack((a, b, d), -1), np.stack((b, c, d), -1)), axis=-2).reshape(-1, 3)


def _check_fairing_projection(xy, body_x, body_edge_y):
    """Check the projected triangles against the piecewise-linear body boundary."""
    along_x = xy[..., 0]
    along_y = xy[..., 1]
    if (np.any(along_x < body_x[0]) or np.any(along_x > body_x[-1])
            or np.any(along_y < np.interp(along_x, body_x, body_edge_y) - 2e-7)):
        raise ValueError("Wing-body blend overlaps or extends beyond its body stations")
    flat = xy.reshape(-1, 2)
    faces = _patch_faces(xy.shape[:2])
    edges = np.unique(np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1), axis=0)
    first, second = flat[edges].transpose(1, 0, 2)
    for station, edge_y in zip(body_x, body_edge_y):
        crosses = (first[:, 0] < station) & (second[:, 0] > station)
        crosses |= (first[:, 0] > station) & (second[:, 0] < station)
        start, end = first[crosses], second[crosses]
        fraction = (station - start[:, 0]) / (end[:, 0] - start[:, 0])
        if np.any(start[:, 1] + fraction * (end[:, 1] - start[:, 1]) < edge_y - 2e-7):
            raise ValueError("Wing-body blend facets cross the body boundary")


def _assemble(patches, mesh=None):
    """Weld the patch boundaries, leaving out the base of an optional forebody."""
    vertices, faces, regions = [], [], []
    offset = 0
    if mesh is not None:
        exterior = mesh.regions != "base"
        forebody_faces = mesh.faces[exterior]
        used, renumbered = np.unique(forebody_faces, return_inverse=True)
        vertices.append(mesh.vertices[used])
        faces.append(renumbered.reshape(-1, 3))
        regions.extend("forebody_" + region for region in mesh.regions[exterior])
        offset = len(used)
    for name, patch in patches:
        tri = _patch_faces(patch.shape[:2]) + offset
        vertices.append(patch.reshape(-1, 3))
        faces.append(tri)
        regions.extend([name] * len(tri))
        offset += patch.shape[0] * patch.shape[1]
    vertices, faces, regions = np.concatenate(vertices), np.concatenate(faces), np.array(regions)
    _, first, inverse = np.unique(np.round(vertices, 9), axis=0, return_index=True, return_inverse=True)
    vertices = vertices[first]
    faces = inverse[faces]
    keep = ((faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2])
            & (faces[:, 2] != faces[:, 0]))
    return _orient_mesh(vertices, faces[keep], regions[keep])


def _orient_mesh(vertices, faces, regions):
    n = len(faces)
    edges = faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
    key = np.sort(edges, axis=1)
    order = np.lexsort((key[:, 1], key[:, 0]))
    pair = order.reshape(-1, 2)
    paired_keys = key[pair]
    if (np.any(paired_keys[:, 0] != paired_keys[:, 1])
            or np.any(np.all(paired_keys[:-1, 0] == paired_keys[1:, 0], axis=1))):
        raise ValueError("Airframe must have exactly two triangles incident to every edge")
    adjacent = np.empty(3 * n, dtype=int)
    adjacent[pair] = pair[:, ::-1]
    same = (edges[:, 0] == edges[adjacent, 0]).reshape(n, 3)
    adjacent = adjacent.reshape(n, 3) // 3
    orientation = np.zeros(n, dtype=np.int8)
    orientation[0] = 1
    stack = [0]
    while stack:
        face = stack.pop()
        for neighbor, same_dir in zip(adjacent[face], same[face]):
            expected = -orientation[face] if same_dir else orientation[face]
            if orientation[neighbor] == 0:
                orientation[neighbor] = expected
                stack.append(neighbor)
            elif orientation[neighbor] != expected:
                raise ValueError("Airframe faces cannot be consistently oriented")
    if np.any(orientation == 0):
        raise ValueError("Airframe mesh is disconnected")
    faces[orientation < 0] = faces[orientation < 0][:, [0, 2, 1]]
    tri = vertices[faces]
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    areas = np.linalg.norm(cross, axis=1) / 2
    volume = np.einsum("ij,ij->i", tri[:, 0], cross).sum() / 6
    if not np.isfinite(areas).all() or np.min(areas) <= 1e-12 or abs(volume) <= 1e-9:
        raise ValueError("Airframe mesh has degenerate faces or zero volume")
    if volume < 0:
        faces = faces[:, [0, 2, 1]]
    return vertices, faces, regions, abs(float(volume)), float(areas.sum())


def generate_airframe(forebody: GeometryConfig, cargo: CargoBox, body=BodyCST(),
                      junction=Junction(), wing_cst=WingCST(), *, wing_planform=WingPlanform(),
                      airfoil_directory: Path | None = None, vsp_wing=None,
                      chordwise_points=81, fairing_spanwise_points=33, tail_surfaces=(),
                      join_tail_roots=False, forebody_incidence_deg=0.,
                      wing_incidence_deg=(0., 0., 0.)):
    """Build the primary skin and optional individually closed, mirrored tail shells."""
    forebody_end = forebody.leading_station + forebody.length + forebody.axial_offset_m
    values = (body.cabin_start_m, body.taper_start_m, body.tail_x_m, body.half_width_m,
              body.mid_z_m, body.upper_height_m, body.lower_height_m, body.tail_cap_radius_m,
              body.tail_cone_angle_deg, body.tail_cone_length_m, body.waist_width_delta_m,
              body.waist_height_delta_m, junction.body_start_m,
              junction.body_end_m, junction.wing_root_x_m, junction.wing_root_y_m,
              junction.wing_root_z_m, junction.max_opening_deg)
    valid_start = (np.isclose(junction.body_start_m, forebody_end, rtol=0, atol=1e-8)
                   if junction.wrap_forebody else body.cabin_start_m <= junction.body_start_m)
    if (not np.isfinite(values).all() or not valid_start
            or not forebody_end < body.cabin_start_m < junction.body_end_m < body.tail_x_m
            or not junction.body_start_m < junction.body_end_m
            or not body.cabin_start_m < body.taper_start_m < body.tail_x_m
            or min(body.half_width_m, body.upper_height_m, body.lower_height_m) <= 0
            or min(body.half_width_m + body.waist_width_delta_m,
                   body.upper_height_m + body.waist_height_delta_m,
                   body.lower_height_m + body.waist_height_delta_m) <= 0
            or body.tail_cap_radius_m < 0
            or junction.wing_root_x_m <= forebody_end
            or junction.wing_root_y_m <= body.half_width_m + max(0, body.waist_width_delta_m)
            or not 0 < junction.max_opening_deg < 70):
        raise ValueError("Invalid body stations, wing placement or junction opening")
    if body.full_section_x_m is not None and (
            not body.cabin_start_m < body.full_section_x_m <= body.taper_start_m
            or not 0 < body.entry_scale <= 1):
        raise ValueError("Invalid approach to the full fuselage section")
    if ((junction.smooth_edges or junction.wrap_forebody) and not 0 < junction.aft_opening_scale <= 1
            or junction.smooth_edges and (
                not np.isfinite([junction.leading_handle_m, junction.trailing_handle_m]).all()
                or min(junction.leading_handle_m, junction.trailing_handle_m) < 0)):
        raise ValueError("Invalid fairing edge handles or aft opening scale")
    if body.tail_cap_radius_m:
        cone_start, cap_start, cap_edge = _tail_joins(body)
        slope = np.tan(np.deg2rad(body.tail_cone_angle_deg))
        cone_radius = cap_edge + slope * body.tail_cone_length_m
        min_shoulder_drop = min(body.half_width_m, body.upper_height_m, body.lower_height_m) - cone_radius
        if (not 0 < body.tail_cone_angle_deg < 90 or body.tail_cone_length_m <= 0
                or body.tail_x_m - cap_start <= 1e-6
                or cone_start <= max(body.taper_start_m, junction.body_end_m)
                or slope * (cone_start - body.taper_start_m) > 3 * min_shoulder_drop):
            raise ValueError("Rounded tail requires a monotone shoulder, cone and spherical cap")
    for weights in (body.upper_weights, body.lower_weights):
        matrix = np.asarray(weights, dtype=float)
        if matrix.shape != (3, 3) or not np.isfinite(matrix).all() or np.any(matrix <= 0):
            raise ValueError("Body CST requires positive finite 3-by-3 weight matrices")
    fairing_weights = np.asarray((junction.upper_weights_m, junction.lower_weights_m), dtype=float)
    if fairing_weights.shape != (2, 3, 3) or not np.isfinite(fairing_weights).all():
        raise ValueError("Fairing CST requires finite 3-by-3 weight matrices")
    mesh = generate_forebody(forebody)
    if not np.isfinite(forebody_incidence_deg) or not np.isfinite(wing_incidence_deg).all():
        raise ValueError("Incidence angles must be finite")
    bridge_reference_x = None
    if forebody_incidence_deg:
        bridge_reference_x = forebody_end
        mesh = _pitch_forebody(mesh, np.radians(forebody_incidence_deg))
    wing_root = (junction.wing_root_x_m, junction.wing_root_y_m, junction.wing_root_z_m)
    if vsp_wing is None:
        vehicle = build_v3_equivalent_wing(wing_root, wing_cst, planform=wing_planform,
                                           airfoil_directory=airfoil_directory)
    else:
        if not np.allclose(vsp_wing.section(junction.wing_root_y_m), wing_root, rtol=0, atol=1e-8):
            raise ValueError("Exposed root does not lie on the reference OpenVSP wing")
        vehicle = build_vsp_wing(vsp_wing, junction.wing_root_y_m, wing_cst, airfoil_directory)
    t = chord_stations(chordwise_points)
    if junction.wrap_forebody:
        entry = (body.cabin_start_m - forebody_end) / (junction.body_end_m - forebody_end)
        if np.min(np.abs(t - entry)) > 1e-9:
            t = np.sort(np.r_[t, entry])
    wing = wing_surface_grid(vehicle.wings.main_wing, t)[0]
    if any(wing_incidence_deg):
        if vsp_wing is None or len(vsp_wing.leading) != 4:
            raise ValueError("Wing incidence requires the four-station reference wing")
        y = [junction.wing_root_y_m] + [p[1] for p in vsp_wing.leading[1:]]
        i, t1, t2 = wing_incidence_deg
        wing = _pitch_wing(wing, y, (i, i + t1, i + t2, i + t2))
    attach_x = junction.body_start_m + t * (junction.body_end_m - junction.body_start_m)
    if junction.wrap_forebody:
        attach_x[np.argmin(np.abs(t - entry))] = body.cabin_start_m
    opening = np.deg2rad(junction.max_opening_deg) * (3 * np.sqrt(3) / 2) * np.sqrt(t) * (1 - t)
    if junction.smooth_edges or junction.wrap_forebody:
        opening *= 1 - (1 - junction.aft_opening_scale) * t**2
    span_axis = mesh.tail_section[0, :, 1]
    mid = len(span_axis) // 2
    base_angle = np.arccos(np.clip(span_axis[mid:] / span_axis[-1], 0, 1))
    base_angle = (np.pi / 2) * (base_angle * 2 / np.pi)**1.35
    aft = _aft_stations(body, attach_x[-1])
    nose_stations = 0 if junction.wrap_forebody else 8
    x = np.r_[np.linspace(body.cabin_start_m, attach_x[0], nose_stations + 1)[:-1], attach_x, aft]
    cut = np.r_[np.zeros(nose_stations), opening, np.zeros(len(aft))]
    angle = cut[:, None] + (1 - cut[:, None] * 2 / np.pi) * base_angle
    if junction.wrap_forebody:
        bridge_end = np.searchsorted(t, entry - 1e-9)
        bridge = _forebody_bridge(body, mesh, x[:bridge_end + 1], angle[:bridge_end + 1],
                                 base_angle, bridge_reference_x)
        sections = np.concatenate((bridge, _body_section(body, x[bridge_end + 1:, None],
                                                        angle[bridge_end + 1:])), axis=1)
    else:
        sections = _body_section(body, x[:, None], angle)
        bridge = _forebody_bridge(body, mesh, np.linspace(forebody_end, body.cabin_start_m, 41),
                                  base_angle, base_angle, bridge_reference_x)
    if np.any(np.diff(sections[:, :-1, :, 1], axis=-1) <= 1e-10):
        raise ValueError("Body section samples are not ordered from centerline to side")
    if np.any(sections[0, :-1, :-1, 2] <= sections[1, :-1, :-1, 2]):
        raise ValueError("Fuselage skins intersect")
    vertical_margin, lateral_margin = _cargo_margins(sections, x, cargo)
    if (np.any(np.diff(bridge[0, :, :, 1], axis=-1) <= 0)
            or np.min(bridge[0, :, :-1, 2] - bridge[1, :, :-1, 2]) <= 0):
        raise ValueError("Forebody-to-body transition folds or inverts")
    if forebody.vertical_envelope is not None:
        forebody.vertical_envelope.check(np.r_[bridge[..., 2].ravel(), sections[..., 2].ravel()],
                                        "Fuselage")
    body_edge = sections[:, nose_stations:nose_stations + len(t), -1]
    wing_root_edge = wing[:, 0]
    width = wing_root_edge[0, :, 1] - body_edge[0, :, 1]
    wing_direction = (wing[:, 1] - wing[:, 0]) / (wing[0, 1, 0, 1] - wing[0, 0, 0, 1])
    wing_tangent = wing_direction * width[None, :, None]
    span = chord_stations(fairing_spanwise_points)
    guide = None
    if junction.wrap_forebody:
        fairing, guide = _wrapped_fairing(body, mesh, attach_x, opening, base_angle, body_edge,
                                          wing_root_edge, wing_direction, span, bridge_reference_x)
        reference_angle = np.zeros_like(guide[:, :1])
        ahead = guide[:, 0] <= body.cabin_start_m
        bare_side = np.empty(len(guide))
        bridge_x = guide[ahead, 0].copy()
        if bridge_reference_x is not None:
            # Invert the loft's axial coordinate on the bare lateral boundary.
            for _ in range(5):
                actual_x = _forebody_bridge(body, mesh, bridge_x, reference_angle[ahead],
                                            base_angle, bridge_reference_x)[0, :, 0, 0]
                bridge_x -= actual_x - guide[ahead, 0]
        bare_side[ahead] = _forebody_bridge(body, mesh, bridge_x, reference_angle[ahead],
                                            base_angle, bridge_reference_x)[0, :, 0, 1]
        bare_side[~ahead] = _body_section(body, guide[~ahead, 0], 0.0)[0, :, 1]
        if (np.any(np.diff(guide[:, 1]) <= 0)
                or np.any(guide[1:, 1] <= bare_side[1:])):
            raise ValueError("Leading guide must widen continuously outside the bare fuselage")
    elif junction.smooth_edges:
        fairing = _smooth_fairing(body, junction, attach_x, opening, t, span,
                                 body_edge, wing_root_edge, wing_tangent)
    else:
        axis = _body_section(body, attach_x, opening + 1e-25j).imag / 1e-25
        body_tangent = -axis * opening[None, :, None]
        fairing = _hermite(body_edge[:, None], wing_root_edge[:, None],
                          body_tangent[:, None], wing_tangent[:, None], span[None, :, None, None])
    # The class functions preserve the boundaries and the selected derivative order.
    amplitude = np.einsum("vi,sij,tj->svt", _bernstein(span, 2), fairing_weights, _bernstein(t, 2))
    envelope = (4 * span * (1 - span))**3 if junction.smooth_edges or junction.wrap_forebody else 16 * span**2 * (1 - span)**2
    fairing[..., 2] += (envelope[None, :, None]
                        * (4 * t * (1 - t))[None, None, :] * amplitude)
    if (np.any(np.diff(fairing[0, :, :, 0], axis=1) <= 0)
            or np.any(np.diff(fairing[0, :, :, 1], axis=0) <= 0)
            or np.any(fairing[0, 1:, 1:-1, 2] <= fairing[1, 1:, 1:-1, 2])):
        raise ValueError("Wing-body blend folds or inverts")
    # Reject overlap with the adjacent body and folds in the projected fairing.
    xy = fairing[0, ..., :2]
    body_x = sections[0, :, -1, 0] if bridge_reference_x is not None else x
    if np.any(np.diff(body_x) <= 0):
        raise ValueError("Body projection is not ordered by the axial coordinate")
    _check_fairing_projection(xy, body_x, sections[0, :, -1, 1])
    a, b, c, d = xy[:-1, :-1], xy[1:, :-1], xy[1:, 1:], xy[:-1, 1:]

    def det(p, q):
        return p[..., 0] * q[..., 1] - p[..., 1] * q[..., 0]

    if np.any(det(b - a, d - a) >= 0) or np.any(det(c - b, d - b) >= 0):
        raise ValueError("Wing-body blend has inverted projected triangles")
    aft_sections = sections[:, bridge_end:] if junction.wrap_forebody else sections
    vertices, faces, regions, volume, area = _close_airframe(mesh, bridge, aft_sections, fairing, wing)
    root_checks = None
    if join_tail_roots:
        if not tail_surfaces:
            raise ValueError("Tail-root joining requires at least one tail family")
        from .tail_attachment import union_tail_shells

        vertices, faces, regions, volume, area, root_checks = union_tail_shells(
            vertices, faces, regions, tail_surfaces, body.mid_z_m)
    elif tail_surfaces:
        vertices, faces, regions = _append_tail_shells(vertices, faces, regions, tail_surfaces)
    digest = sha256(vertices.astype("<f8").tobytes() + faces.astype("<i8").tobytes()
                    + regions.astype("S32").tobytes()).hexdigest()
    return (Airframe(vertices, faces, regions, digest, volume, area, vertical_margin,
                     lateral_margin, wing_root, float(bridge[0, 0, 0, 0]), guide, root_checks), vehicle)


def _append_tail_shells(vertices, faces, regions, tail_surfaces):
    if len({surface.name for surface in tail_surfaces}) != len(tail_surfaces):
        raise ValueError("Each tail family can only occur once in the geometry parameters")
    vertex_parts, face_parts, region_parts = [vertices], [faces], [regions]
    offset = len(vertices)
    for surface in tail_surfaces:
        right = surface.surface_grid()
        if np.min(right[..., 1]) <= 0:
            raise ValueError(f"Mirrored {surface.name} shells cross the symmetry plane")
        for side, reflection in (("right", 1), ("left", -1)):
            skins = right * [1, reflection, 1]
            name = f"{surface.name}_{side}"
            patches = [(name, patch) for patch in (*skins, skins[:, 0], skins[:, -1])]
            tail_v, tail_f, tail_r, _, _ = _assemble(patches)
            vertex_parts.append(tail_v)
            face_parts.append(tail_f + offset)
            region_parts.append(tail_r)
            offset += len(tail_v)
    return tuple(np.concatenate(parts) for parts in (vertex_parts, face_parts, region_parts))


def _close_airframe(mesh, bridge, sections, fairing, wing):
    patches = []
    for half in (np.array([1, 1, 1]), np.array([1, -1, 1])):
        for name, skins in (("forebody_transition", bridge), ("fuselage", sections),
                            ("wing_body_fairing", fairing), ("main_wing", wing)):
            patches.extend((name, skin * half) for skin in skins)
        patches.append(("wing_tip", wing[:, -1] * half))
        patches.append(("wing_trailing_edge", wing[:, :, -1] * half))
        patches.append(("fairing_trailing_edge", fairing[:, :, -1] * half))
    return _assemble(patches, mesh)
