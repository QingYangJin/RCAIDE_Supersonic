"""Conical-flow streamline forebody demonstrator, in SI units.

The sharp leading edge is a finite arc on a conical shock.  Its streamlines
form the lower surface; a CST thickness distribution closes the upper surface.
This standalone body is not an aircraft or a cargo-volume demonstration.
"""

from dataclasses import dataclass
import hashlib
import json
from math import comb

import numpy as np
from scipy.integrate import solve_ivp


V3_FUSELAGE_WIDTH_M = 8.5


@dataclass(frozen=True)
class VerticalEnvelope:
    z_min_m: float
    z_max_m: float
    tail_corner_z_m: float

    def __post_init__(self):
        if not (np.isfinite([self.z_min_m, self.z_max_m, self.tail_corner_z_m]).all()
                and self.z_min_m < self.z_max_m
                and self.z_min_m <= self.tail_corner_z_m <= self.z_max_m):
            raise ValueError("Invalid fuselage vertical envelope or tail corner height")

    def check(self, z, component):
        lower, upper = float(np.min(z)), float(np.max(z))
        if lower < self.z_min_m - 1e-8 or upper > self.z_max_m + 1e-8:
            raise ValueError(f"{component} Z range [{lower:.3f}, {upper:.3f}] m is outside "
                             f"fuselage limits [{self.z_min_m:.3f}, {self.z_max_m:.3f}] m")


@dataclass(frozen=True)
class GeometryConfig:
    M_design: float = 3.5
    shock_angle_deg: float = 30.0
    gamma: float = 1.4
    leading_station: float = 3.0
    length: float = 24.0
    half_arc_deg: float | None = None  # Explicit angle overrides the width-based fit.
    tail_width_m: float = V3_FUSELAGE_WIDTH_M
    thickness: float = 2.0
    cst_coefficients: tuple = (1.0, 1.15, 0.8)
    trailing_thickness: float = 0.2
    spanwise_points: int = 31
    streamwise_points: int = 41
    vertical_envelope: VerticalEnvelope | None = None
    upper_crown_controls_m: tuple[float, float, float] = (0., 0., 0.)
    axial_offset_m: float = 0.0


@dataclass(frozen=True)
class Mesh:
    vertices: np.ndarray
    faces: np.ndarray
    regions: np.ndarray
    normals: np.ndarray
    areas: np.ndarray
    centroids: np.ndarray
    leading_edge: np.ndarray
    side_edges: np.ndarray
    tail_section: np.ndarray
    tail_tangents: np.ndarray
    half_arc_deg: float
    volume: float
    wetted_area: float
    geometry_hash: str
    vertical_envelope: VerticalEnvelope | None = None


def _flow(config):
    """Solve Taylor-Maccoll from the oblique shock to the cone wall."""
    m, gamma = config.M_design, config.gamma
    beta = np.deg2rad(config.shock_angle_deg)
    if not (m > 1 and 1 < gamma < 2 and np.arcsin(1 / m) < beta < np.pi / 2):
        raise ValueError("Mach, gamma, and shock angle do not define an attached shock")
    mn = m * np.sin(beta)
    density_ratio = (gamma + 1) * mn**2 / ((gamma - 1) * mn**2 + 2)
    speed = np.sqrt((gamma - 1) * m**2 / (2 + (gamma - 1) * m**2))
    initial = [speed * np.cos(beta), -speed * np.sin(beta) / density_ratio]

    def rhs(theta, velocity):
        vr, vt = velocity
        a2 = (gamma - 1) / 2 * (1 - vr * vr - vt * vt)
        denominator = a2 - vt * vt
        return [vt, (vt * vt * vr - a2 * (2 * vr + vt / np.tan(theta))) / denominator]

    def wall(theta, velocity):
        return velocity[1]

    wall.terminal = True
    wall.direction = 0
    sol = solve_ivp(rhs, (beta, 1e-5), initial, events=wall, dense_output=True,
                    rtol=1e-10, atol=1e-12, max_step=0.005)
    if not sol.success or len(sol.t_events[0]) != 1:
        raise ValueError("Taylor-Maccoll flow did not reach a regular cone wall")
    theta_wall = sol.t_events[0][0]
    return beta, theta_wall, sol.sol


def generate_forebody(config=GeometryConfig()):
    """Return a deterministic, closed and region-labelled triangular Mesh."""
    ns, nx = config.spanwise_points, config.streamwise_points
    coefficients = np.asarray(config.cst_coefficients, dtype=float)
    crown = np.asarray(config.upper_crown_controls_m, dtype=float)
    if crown.shape != (3,) or not np.isfinite(crown).all() or np.any(crown < 0):
        raise ValueError("Forebody upper crown requires three finite nonnegative controls")
    scalars = np.asarray([config.M_design, config.shock_angle_deg, config.gamma,
                          config.leading_station, config.length, config.tail_width_m,
                          config.thickness, config.trailing_thickness, config.axial_offset_m], dtype=float)
    if (not np.isfinite(scalars).all() or not np.isfinite(coefficients).all()
            or coefficients.ndim != 1 or len(coefficients) == 0
            or np.any(coefficients <= 0) or config.thickness <= 0
            or config.trailing_thickness <= 0 or config.leading_station <= 0
            or config.length <= 0 or config.tail_width_m <= 0
            or (config.half_arc_deg is not None and not 0 < config.half_arc_deg < 90)
            or not isinstance(ns, int) or not isinstance(nx, int) or ns < 5 or nx < 5
            or ns % 2 == 0):
        raise ValueError("Invalid forebody configuration")

    beta, theta_wall, flow = _flow(config)
    x0 = config.leading_station
    x = np.linspace(x0, x0 + config.length, nx)
    r0 = x0 * np.tan(beta)

    def radial_slope(axial, radius):
        theta = np.arctan2(radius[0], axial)
        if theta < theta_wall - 1e-8 or theta > beta + 1e-8:
            raise ValueError("Streamline left the solved conical-flow region")
        vr, vt = flow(np.clip(theta, theta_wall, beta))
        vx = vr * np.cos(theta) - vt * np.sin(theta)
        if vx <= 0:
            raise ValueError("Streamline axial velocity is not positive")
        return [(vr * np.sin(theta) + vt * np.cos(theta)) / vx]

    traced = solve_ivp(radial_slope, (x[0], x[-1]), [r0], t_eval=x,
                       rtol=1e-10, atol=1e-11)
    if not traced.success or len(traced.t) != nx:
        raise ValueError("Streamline integration failed")
    radius = traced.y[0]
    if config.half_arc_deg is None:
        ratio = config.tail_width_m / (2 * radius[-1])
        if not 0 < ratio < 1:
            raise ValueError("tail width must be smaller than the aft streamline diameter")
        half_arc = np.arcsin(ratio)
    else:
        half_arc = np.deg2rad(config.half_arc_deg)
    phi = np.linspace(-half_arc, half_arc, ns)
    t = np.linspace(0.0, 1.0, nx)
    span_shape = np.sin(np.linspace(0.0, np.pi, ns))
    span_shape[[0, -1]] = 0.0
    n = len(coefficients) - 1
    shape = sum(c * comb(n, i) * t**i * (1 - t)**(n - i)
                for i, c in enumerate(coefficients))
    crown_rise = sum(control * comb(3, i) * t**i * (1 - t)**(3 - i)
                     for i, control in enumerate(crown, start=1))
    gap = np.outer(config.thickness * np.sqrt(t) * (1 - t) * shape
                   + config.trailing_thickness * t + crown_rise, span_shape)
    if (not np.isfinite(x).all() or not np.isfinite(radius).all()
            or np.any(radius <= 0) or not np.isfinite(gap).all()
            or np.any(gap[1:, 1:-1] <= 0)):
        raise ValueError("Invalid thickness or streamline")

    vertices = []
    lower = np.empty((nx, ns), dtype=int)
    upper = np.empty((nx, ns), dtype=int)
    for i in range(nx):
        for j in range(ns):
            lower[i, j] = len(vertices)
            vertices.append((x[i], radius[i] * np.sin(phi[j]),
                             -radius[i] * np.cos(phi[j])))
            if i == 0 or j == 0 or j == ns - 1:
                upper[i, j] = lower[i, j]
            else:
                upper[i, j] = len(vertices)
                vertices.append((x[i], radius[i] * np.sin(phi[j]),
                                 -radius[i] * np.cos(phi[j]) + gap[i, j]))
    faces, regions = [], []

    def add(a, b, c, region):
        if len({a, b, c}) == 3:
            faces.append((a, b, c))
            regions.append(region)

    for i in range(nx - 1):
        for j in range(ns - 1):
            for grid, region, reverse in ((lower, "lower", False), (upper, "upper", True)):
                a, b = grid[i, j], grid[i + 1, j]
                c, d = grid[i + 1, j + 1], grid[i, j + 1]
                if i == 0 and j == ns - 2:
                    if reverse:
                        add(a, d, b, region)
                        add(b, d, c, region)
                    else:
                        add(a, b, d, region)
                        add(b, c, d, region)
                elif reverse:
                    add(a, c, b, region)
                    add(a, d, c, region)
                else:
                    add(a, b, c, region)
                    add(a, c, d, region)
    for j in range(ns - 1):
        a, b, c, d = lower[-1, j], lower[-1, j + 1], upper[-1, j + 1], upper[-1, j]
        add(a, c, b, "base")
        add(a, d, c, "base")

    vertices = np.asarray(vertices, dtype=np.float64)
    if config.axial_offset_m:
        vertices[:, 0] += config.axial_offset_m
    envelope = config.vertical_envelope
    if envelope is not None:
        offset = envelope.tail_corner_z_m - vertices[lower[-1, -1], 2]
        vertices[:, 2] += offset
        envelope.check(vertices[:, 2], "Forebody")
    faces = np.asarray(faces, dtype=np.int64)
    regions = np.asarray(regions)
    tri = vertices[faces]
    signed_volume = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6
    if signed_volume < 0:
        faces = faces[:, [0, 2, 1]]
        tri = vertices[faces]
        signed_volume = -signed_volume
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    magnitude = np.linalg.norm(cross, axis=1)
    if signed_volume <= 0 or np.any(magnitude <= 1e-12):
        raise ValueError("Degenerate or zero-volume mesh")
    edges = np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
    undirected = np.sort(edges, axis=1)
    _, inverse, counts = np.unique(undirected, axis=0, return_inverse=True, return_counts=True)
    directions = np.where(edges[:, 0] < edges[:, 1], 1, -1)
    if np.any(counts != 2) or np.any(np.bincount(inverse, weights=directions) != 0):
        raise ValueError(f"Mesh is not a consistently oriented closed manifold: counts={np.unique(counts, return_counts=True)}, oriented={np.count_nonzero(np.bincount(inverse, weights=directions))}")
    # x increases strictly, y is strictly ordered on each x station, and the
    # upper/lower meshes share a projection with strictly positive interior gap.
    # These properties exclude self-intersection for this structured mesh.
    digest = hashlib.sha256()
    digest.update(vertices.astype("<f8").tobytes())
    digest.update(faces.astype("<i8").tobytes())
    digest.update(json.dumps(regions.tolist(), separators=(",", ":")).encode("ascii"))
    side_edges = vertices[lower[:, [0, -1]].T]
    tail_section = vertices[[lower[-1], upper[-1]]]
    tail_slope = radial_slope(x[-1], radius[-1:])[0]
    lower_tangent = np.column_stack((np.ones(ns), tail_slope * np.sin(phi),
                                     -tail_slope * np.cos(phi)))
    upper_tangent = lower_tangent.copy()
    # The aft derivative of a cubic Bezier polynomial is 3(P3 - P2).
    upper_gap_slope = (config.trailing_thickness - config.thickness * coefficients[-1]
                       + 3 * (crown[-1] - crown[-2])) / config.length
    upper_tangent[:, 2] += upper_gap_slope * span_shape
    return Mesh(vertices, faces, regions, cross / magnitude[:, None], magnitude / 2,
                tri.mean(axis=1), vertices[lower[0]].copy(), side_edges, tail_section,
                np.stack((lower_tangent, upper_tangent)), float(np.rad2deg(half_arc)),
                float(signed_volume),
                float((magnitude / 2).sum()), digest.hexdigest(), envelope)


def fuselage_transition(mesh, length_m=3.0):
    """Build a short afterbody loft with tangent continuity at the forebody tail."""
    if not np.isfinite(length_m) or length_m <= 0:
        raise ValueError("fuselage transition length must be finite and positive")
    t = np.linspace(0, 1, 31)[:, None, None, None]
    # Return to the nominal width and relax the vertical tangents to zero.
    offsets = length_m * np.concatenate((t, t * (1 - t)**2, t * (1 - t / 2)), axis=-1)
    points = mesh.tail_section + offsets * mesh.tail_tangents
    vertical_tangent = mesh.tail_tangents[:, :, 2]
    narrowest_gap = (mesh.tail_section[1, :, 2] - mesh.tail_section[0, :, 2]
                     + length_m / 2 * np.minimum(0, vertical_tangent[1] - vertical_tangent[0]))
    if np.any(narrowest_gap[1:-1] <= 0):
        raise ValueError("fuselage transition would invert the upper and lower surfaces")
    if mesh.vertical_envelope is not None:
        mesh.vertical_envelope.check(points[..., 2], "Fuselage transition")
    return points
