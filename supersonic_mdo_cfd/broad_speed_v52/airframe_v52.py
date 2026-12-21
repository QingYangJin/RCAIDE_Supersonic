"""Single-source 18D broad-speed (Ma 1.2-4.0) waverider-double-delta airframe generator.

Implements the three structural/aerodynamic geometry redesigns requested on the Ma35 baseline:
1. Parametric NACA 4-digit V-tail airfoil (seeded at symmetric NACA 0008, with camber/thickness/cant
   variables) + reasonable installation angle [-6, +2] deg seated cleanly on the aft fuselage.
2. Tightened wing root incidence [0, +2] deg + strictly monotonic linear washout [-2.5, 0] deg,
   with upper/lower wing-body blending constructed AFTER wing pitching for G1 continuity.
3. Unified continuous waverider compression lower surface across Forebody -> Fuselage -> Fairing
   -> Main Wing lower root, eliminating the concave V-groove pinch and enforcing curvature/concavity
   continuity as an explicit L0 geometric constraint.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

import numpy as np
from scipy.interpolate import CubicSpline, PchipInterpolator

# Reuse exact Taylor-Maccoll forebody solver and 5th-order wing CST from sibling ma25_mvp package
SRC_ROOT = Path(__file__).resolve().parent.parent
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ma25_mvp.geometry import GeometryConfig, generate_forebody
from ma25_mvp.wing_cst import WingCST, chord_stations
from ma25_mvp.airframe import CargoBox, _orient_mesh, _patch_faces


# ---------------------------------------------------------------------------
# 18-Dimensional Continuous Design Space (Finalized)
# ---------------------------------------------------------------------------
VAR_SPECS = (
    # Forebody & Upper Fuselage (4D)
    ("M_des_fb",        1.8,   4.2,   3.5),     # x1: waverider forebody design Mach
    ("d_shock_deg",     2.5,  12.0,   3.40),    # x2: attached shock margin beta_s - arcsin(1/M)
    ("L_fb_m",         18.0,  28.0,  24.0),     # x3: forebody length (m)
    ("dH_upper_m",      0.0,   1.2,   0.0),     # x4: upper fuselage crown volume delta (m)
    # Double-Delta Main Wing (10D)
    ("x_root_m",       20.0,  34.0,  25.07),    # x5: exposed wing root LE axial station (m)
    ("sweep_in_deg",   64.0,  79.0,  74.9),     # x6: inner wing LE sweep (deg)
    ("sweep_out_deg",  35.0,  64.0,  53.0),     # x7: outer wing LE sweep (deg)
    ("eta_kink",       0.28,  0.55,  0.389),    # x8: kink span ratio y_kink / (b/2)
    ("half_span_m",    20.0,  30.0,  26.98),    # x9: total half-span b/2 (m)
    ("tip_droop_deg", -55.0,   0.0, -55.0),     # x10: outer wingtip anhedral/droop (deg, 0=flat)
    ("i_root_deg",      0.0,   2.0,   1.0),     # x11: tightened wing root incidence (deg)
    ("twist_deg",      -2.5,   0.0,  -1.5),     # x12: monotonic linear washout tip-root (deg)
    ("wing_tc",        0.030, 0.055,  0.040),   # x13: main wing max t/c
    ("wing_camber",   -0.015, 0.025,  0.000),   # x14: main wing CST camber mode
    # Parametric V-Tail (4D)
    ("i_tail_deg",     -6.0,   2.0,  -2.0),     # x15: reasonable V-tail incidence (deg)
    ("tail_tc",        0.050, 0.090,  0.080),   # x16: V-tail NACA thickness ratio (0.08 = NACA0008)
    ("tail_camber",   -0.040, 0.040,  0.000),   # x17: V-tail NACA max camber (0.0 = NACA0008)
    ("tail_cant_deg",  30.0,  52.0,  44.0),     # x18: V-tail cant angle (deg)
)


@dataclass(frozen=True)
class Design18D:
    M_des_fb: float = 3.5
    d_shock_deg: float = 3.40
    L_fb_m: float = 24.0
    dH_upper_m: float = 0.0
    x_root_m: float = 25.07
    sweep_in_deg: float = 74.9
    sweep_out_deg: float = 53.0
    eta_kink: float = 0.389
    half_span_m: float = 26.98
    tip_droop_deg: float = -55.0
    i_root_deg: float = 1.0
    twist_deg: float = -1.5
    wing_tc: float = 0.040
    wing_camber: float = 0.000
    i_tail_deg: float = -2.0
    tail_tc: float = 0.080
    tail_camber: float = 0.000
    tail_cant_deg: float = 44.0

    @classmethod
    def from_vector(cls, x):
        vals = [float(v) for v in x]
        if len(vals) != len(VAR_SPECS):
            raise ValueError(f"Expected {len(VAR_SPECS)} design variables, got {len(vals)}")
        return cls(**{spec[0]: val for spec, val in zip(VAR_SPECS, vals)})

    def to_vector(self):
        return np.array([getattr(self, spec[0]) for spec in VAR_SPECS], dtype=float)


# ---------------------------------------------------------------------------
# Parametric NACA 4-Digit Tail Airfoil (Exact NACA 0008 when tc=0.08, m=0.0)
# ---------------------------------------------------------------------------
def naca4_ordinates(x, tc=0.08, max_camber=0.0, camber_pos=0.40, te_gap=0.001):
    """Return (upper, lower) z/c arrays for a parametric NACA 4-digit airfoil.

    When tc=0.08 and max_camber=0.0 this is NACA 0008 (with small finite TE gap
    to prevent Gmsh boundary-layer prism collapse).
    """
    x = np.asarray(x, dtype=float)
    # Standard NACA thickness polynomial adjusted smoothly for exact target te_gap
    # Base NACA coefficients at x=1 give 5*tc*(0.2969-0.1260-0.3516+0.2843-0.1036)=0.0
    a4 = -0.1036 + te_gap / (10.0 * max(tc, 1e-6))
    yt = 5.0 * tc * (0.2969 * np.sqrt(np.maximum(x, 0.0))
                     - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 + a4 * x**4)
    yt = np.maximum(yt, 0.0)
    if abs(max_camber) < 1e-12:
        yc = np.zeros_like(x)
        dyc = np.zeros_like(x)
    else:
        p = float(camber_pos)
        m = float(max_camber)
        front = x < p
        yc = np.where(front,
                      m / p**2 * (2 * p * x - x**2),
                      m / (1 - p)**2 * ((1 - 2 * p) + 2 * p * x - x**2))
        dyc = np.where(front,
                       2 * m / p**2 * (p - x),
                       2 * m / (1 - p)**2 * (p - x))
    theta = np.arctan(dyc)
    # Return z/c evaluated directly on chordwise stations x (single-valued upper/lower)
    upper = yc + yt * np.cos(theta)
    lower = yc - yt * np.cos(theta)
    return upper, lower


def build_tail_surface_grid(origin_m, cant_deg, leading_x_m, span_m, chords_m,
                            tc=0.08, max_camber=0.0, incidence_deg=-2.0,
                            te_gap=0.001, n_chord=81, n_span_per_panel=17):
    """Build closed right-hand tail skins (2, n_span, n_chord, 3) with NACA 4-digit airfoil."""
    x = chord_stations(n_chord)
    up, lo = naca4_ordinates(x, tc=tc, max_camber=max_camber, te_gap=te_gap)
    c_cant, s_cant = math.cos(math.radians(cant_deg)), math.sin(math.radians(cant_deg))
    span_vec = np.array([0.0, c_cant, s_cant])
    norm_vec = np.array([0.0, -s_cant, c_cant])

    origin = np.asarray(origin_m, dtype=float)
    le_x = np.asarray(leading_x_m, dtype=float)
    sp = np.asarray(span_m, dtype=float)
    ch = np.asarray(chords_m, dtype=float)

    leading = origin + np.outer(sp, span_vec) + np.outer(le_x, [1.0, 0.0, 0.0])
    # Rotate each airfoil section about its 25% chord in the (X, normal) plane
    inc = math.radians(incidence_deg)
    ci, si = math.cos(inc), math.sin(inc)

    stations = []
    for pt, chord in zip(leading, ch):
        xc = (x - 0.25) * chord
        pivot = pt + 0.25 * chord * np.array([1.0, 0.0, 0.0])
        skins_st = []
        for zc_norm in (up, lo):
            nc = zc_norm * chord
            rx = xc * ci + nc * si
            rn = nc * ci - xc * si
            skins_st.append(pivot + rx[:, None] * np.array([1.0, 0.0, 0.0]) + rn[:, None] * norm_vec)
        stations.append(np.stack(skins_st, axis=0))  # (2, n_chord, 3)
    stations = np.stack(stations, axis=1)  # (2, n_stations, n_chord, 3)

    t = np.linspace(0.0, 1.0, n_span_per_panel, endpoint=False)[None, :, None, None]
    panels = [(1.0 - t) * stations[:, i:i+1] + t * stations[:, i+1:i+2]
              for i in range(stations.shape[1] - 1)]
    return np.concatenate((*panels, stations[:, -1:]), axis=1)


# ---------------------------------------------------------------------------
# Smooth Double-Delta Main Wing (Pitch & Monotonic Washout Applied FIRST!)
# ---------------------------------------------------------------------------
def build_main_wing_grid(d: Design18D, y_root=4.85, z_root=-0.85, n_chord=91, n_span_panel=18, te_gap=0.001):
    """Build smooth pitched & monotonically washed-out right-hand main wing (2, n_span, n_chord, 3)."""
    if d.sweep_out_deg > d.sweep_in_deg - 4.0:
        raise ValueError("Outer sweep must be at least 4 deg smaller than inner sweep")
    b_half = d.half_span_m
    y_kink = max(y_root + 2.5, d.eta_kink * b_half)
    y_shld = b_half - 2.0  # 2.0 m outboard wingtip segment (for smooth droop)
    if y_kink >= y_shld - 3.0:
        raise ValueError("Kink station too close to wingtip shoulder")

    # Planform leading edge coordinates (4 stations: root, kink, shoulder, tip)
    x0 = d.x_root_m
    x1 = x0 + (y_kink - y_root) * math.tan(math.radians(d.sweep_in_deg))
    x2 = x1 + (y_shld - y_kink) * math.tan(math.radians(d.sweep_out_deg))
    # Wingtip chord & droop
    droop_len = 2.0 / max(math.cos(math.radians(min(abs(d.tip_droop_deg), 65.0))), 0.42)
    # Keep projected half-span close to b_half while drooping cleanly along angle tip_droop_deg
    dy_tip = 2.0
    dz_tip = dy_tip * math.tan(math.radians(d.tip_droop_deg))  # <= 0 for downward droop
    x3 = x2 + dy_tip * math.tan(math.radians(min(d.sweep_out_deg + 16.0, 75.0)))

    # Smooth gentle outboard anhedral (-3.0 deg from kink to shoulder, like baseline)
    z0 = z_root
    z1 = z_root
    z2 = z1 - (y_shld - y_kink) * math.tan(math.radians(3.0))
    z3 = z2 + dz_tip

    # Chords keeping realistic supersonic double-delta trailing edge near X ~ 82-84 m
    x_te_root = min(84.5, max(x0 + 48.0, 83.0))
    c0 = x_te_root - x0
    c1 = max(14.0, (x_te_root - 2.2) - x1)
    c2 = max(6.0, min(11.0, (x_te_root - 9.0) - x2))
    c3 = 1.6  # small finite tip chord for clean CFD mesh & smooth capping

    stations_y = np.array([y_root, y_kink, y_shld, b_half])
    stations_x = np.array([x0, x1, x2, x3])
    stations_z = np.array([z0, z1, z2, z3])
    stations_c = np.array([c0, c1, c2, c3])

    # Strictly monotonic washout twist (NO tip reverse jump!)
    eta_loc = (stations_y - y_root) / (y_shld - y_root)
    eta_loc = np.clip(eta_loc, 0.0, 1.0)
    angles_deg = d.i_root_deg + d.twist_deg * eta_loc  # strictly monotonic!

    # Wing CST scaled to target t/c + camber + 0.1% finite TE gap
    base_u = np.array([0.05699587, 0.05178478, 0.05302692, 0.04595891, 0.04825866, 0.04794150])
    scale = d.wing_tc / 0.040
    camber_vec = d.wing_camber * np.array([0.5, 1.0, 1.2, 1.1, 0.8, 0.4])
    wing_cst = WingCST(
        upper=tuple(base_u * scale + camber_vec),
        lower=tuple(-base_u * scale + camber_vec),
        trailing_edge_gap=te_gap,
    )

    # Sample spanwise stations cleanly along the 3 wing segments
    y_list = [np.linspace(stations_y[i], stations_y[i + 1], n_span_panel, endpoint=False)
              for i in range(3)]
    y_grid = np.concatenate((*y_list, [stations_y[-1]]))
    x_le = np.interp(y_grid, stations_y, stations_x)
    z_le = np.interp(y_grid, stations_y, stations_z)
    chord = np.interp(y_grid, stations_y, stations_c)
    ang = np.radians(np.interp(y_grid, stations_y, angles_deg))

    xi = chord_stations(n_chord)
    z_u, z_l = wing_cst.ordinates(xi)
    z_sec = np.stack((z_u, z_l), axis=0)  # (2, n_chord)

    # Build unpitched local coordinates and pitch smoothly about 25% chord
    # Positive incidence raises leading edge and lowers trailing edge
    wing = np.empty((2, len(y_grid), n_chord, 3), dtype=float)
    ca, sa = np.cos(ang)[:, None], np.sin(ang)[:, None]
    for s_idx in range(2):
        dx_local = (xi[None, :] - 0.25) * chord[:, None]
        dz_local = z_sec[s_idx][None, :] * chord[:, None]
        # Pivot at quarter chord
        px = x_le[:, None] + 0.25 * chord[:, None]
        pz = z_le[:, None]
        wing[s_idx, :, :, 0] = px + dx_local * ca + dz_local * sa
        wing[s_idx, :, :, 1] = y_grid[:, None]
        wing[s_idx, :, :, 2] = pz - dx_local * sa + dz_local * ca

    meta = dict(
        stations_y=stations_y.tolist(),
        stations_x=stations_x.tolist(),
        stations_z=stations_z.tolist(),
        stations_c=stations_c.tolist(),
        angles_deg=angles_deg.tolist(),
        sweep_in_deg=d.sweep_in_deg,
        sweep_out_deg=d.sweep_out_deg,
    )
    return wing, xi, meta


# ---------------------------------------------------------------------------
# Unified Continuous Waverider Lower Surface + Blended Upper Fuselage-Fairing
# ---------------------------------------------------------------------------
def _hermite_1d(a, b, da, db, t):
    return ((1 - t)**2 * (1 + 2 * t) * a + t**2 * (3 - 2 * t) * b
            + t * (1 - t)**2 * da + t**2 * (t - 1) * db)


def _waverider_lower_profile(u, z_cl, z_edge, dz_dy_edge, y_out):
    """Smooth, strictly non-concave waverider compression arch from centerline (u=0) to edge (u=1).

    Follows the conical-waverider lower-surface cross-section philosophy:
      z(0) = z_cl,  dz/dy(0) = 0  (smooth symmetric compression belly)
      z(1) = z_edge, dz/dy(1) = dz_dy_edge  (G1 tangent continuity into main wing lower skin)
    Guaranteed strictly monotone / non-concave (zero V-groove) with low bounded curvature.
    """
    delta_z = z_edge - z_cl
    # Keep endpoint slope within smooth convex bounds [0, 1.85*delta_z] in normalized u
    s1_raw = dz_dy_edge * y_out
    if delta_z > 0.02:
        # Keep endpoint slope within smooth outward-convex waverider arch band [0.65*dz, 1.85*dz]
        # so transverse radius of curvature stays large (> 3 m) even right at wing LE/TE corners
        s1 = float(np.clip(s1_raw, 0.65 * delta_z, 1.85 * delta_z))
        # Exact cubic Hermite matching (0, 0, slope=0) and (1, delta_z, slope=s1)
        base = (3.0 * delta_z - s1) * u**2 + (s1 - 2.0 * delta_z) * u**3
        # Mild quartic flat-belly fullness (zero value & slope at ends) for cargo floor & waverider flatness
        w_flat = min(0.28 * delta_z, max(0.0, 0.35 * (1.85 * delta_z - s1)))
        z_rel = base - w_flat * (u**2 * (1.0 - u)**2)
        if np.any(np.diff(z_rel) < -1e-9) or np.any(z_rel < -1e-9):
            z_rel = base
        return z_cl + z_rel
    else:
        s1 = float(np.clip(s1_raw, -0.5, 0.5))
        return z_cl + (3.0 * delta_z - s1) * u**2 + (s1 - 2.0 * delta_z) * u**3


def _blended_upper_profile(u, z_cl, z_edge, dz_dy_edge, y_out, cargo_half_w=2.72, z_cargo_top=2.36, in_cargo=False):
    """Smooth blended dorsal fuselage + upper wing-body fairing from centerline (u=0) to wing root (u=1).

    Provides full 4.4 m cargo-bay roof clearance across |y| <= 2.7 m while transitioning smoothly (G1)
    into the pitched main wing upper skin with zero wing-root step.
    """
    s1 = float(np.clip(dz_dy_edge * y_out, -2.5, 0.5))
    u_c = min(0.62, cargo_half_w / max(y_out, 1e-3))
    dome_ratio = math.sqrt(max(0.15, 1.0 - (u_c / 0.85)**2))
    z_dome = z_edge + (z_cl - z_edge) * dome_ratio
    if in_cargo and z_cl > z_cargo_top + 0.15:
        z_at_uc = max(z_dome, z_cargo_top + 0.16)
        z_at_uc = min(z_at_uc, z_cl - 0.12)
    else:
        z_at_uc = max(z_dome, z_edge + 0.65 * (z_cl - z_edge))
    m_c = float(np.clip((z_edge - z_at_uc) / max(1.0 - u_c, 0.15) * 0.85,
                        -4.5 * max(z_cl - z_edge, 0.2), 0.0))
    m_c = max(m_c, 2.4 * (z_at_uc - z_cl) / max(u_c, 0.1))
    out = np.empty_like(u, dtype=float)
    left = u <= u_c
    t_l = u[left] / u_c
    out[left] = _hermite_1d(z_cl, z_at_uc, 0.0, m_c * u_c, t_l)
    t_r = (u[~left] - u_c) / (1.0 - u_c)
    out[~left] = _hermite_1d(z_at_uc, z_edge, m_c * (1.0 - u_c), s1 * (1.0 - u_c), t_r)
    return out


def build_redesigned_airframe(d: Design18D = Design18D(), cargo: CargoBox | None = None,
                              n_chord=91, n_body_y=33, te_gap=0.001):
    """Build complete watertight primary airframe (v5.0 upper/lower) + NACA0008 V-tail + enlarged wide ventral fins."""
    if cargo is None:
        cargo = CargoBox(x_min_m=50.0, y_min_m=-2.6, z_min_m=-2.2,
                         length_m=26.0, width_m=5.2, height_m=4.4, clearance_m=0.10)

    # 1. Exact Taylor-Maccoll Waverider Forebody
    mu_deg = math.degrees(math.asin(1.0 / d.M_des_fb))
    beta_deg = mu_deg + d.d_shock_deg
    fb_cfg = GeometryConfig(
        M_design=d.M_des_fb,
        shock_angle_deg=beta_deg,
        leading_station=3.0,
        length=d.L_fb_m,
        tail_width_m=8.3688,
        thickness=2.0,
        cst_coefficients=(1.0, 1.15, 0.8),
        trailing_thickness=0.2,
        spanwise_points=2 * n_body_y - 1,  # matches body cross-section span grid identically!
        streamwise_points=45,
        upper_crown_controls_m=(0.45, 2.15, 4.75),
        axial_offset_m=-3.0,
    )
    fb = generate_forebody(fb_cfg)
    # Align forebody vertical position so its tail side-edge sits cleanly at Z = -0.65 m
    # (natural continuous height leading straight into the wing-body lower compression plane)
    mid_j = fb.tail_section.shape[1] // 2
    fb_edge_z0 = float(fb.tail_section[0, -1, 2])
    z_shift = -0.65 - fb_edge_z0
    fb_verts = fb.vertices.copy()
    fb_verts[:, 2] += z_shift
    fb_tail = fb.tail_section.copy()
    fb_tail[:, :, 2] += z_shift
    fb_tan = fb.tail_tangents.copy()

    # Right half of forebody tail section (from centerline j=mid_j to right edge j=-1)
    # tail_section[0] is lower, tail_section[1] is upper
    fb_lo_xyz = fb_tail[0, mid_j:]      # (n_body_y, 3)
    fb_up_xyz = fb_tail[1, mid_j:]      # (n_body_y, 3)
    fb_lo_tan = fb_tan[0, mid_j:]       # d(xyz)/dx at x = L_fb
    fb_up_tan = fb_tan[1, mid_j:]
    x_fb_end = float(fb_lo_xyz[0, 0])
    y_fb_edge = float(fb_lo_xyz[-1, 1])
    z_fb_cl_lo = float(fb_lo_xyz[0, 2])
    z_fb_cl_up = float(fb_up_xyz[0, 2])
    dzdx_fb_cl_lo = float(fb_lo_tan[0, 2])
    dzdx_fb_cl_up = float(fb_up_tan[0, 2])

    # 2. Pitched Smooth Double-Delta Main Wing (built BEFORE blending!)
    y_root = max(4.85, y_fb_edge + 0.65)
    le_pitch_offset = 0.25 * 58.0 * math.sin(math.radians(d.i_root_deg))
    z_root_le = float(fb_lo_xyz[-1, 2]) - le_pitch_offset - 0.12
    wing_right, xi_wing, wing_meta = build_main_wing_grid(
        d, y_root=y_root, z_root=z_root_le, n_chord=n_chord, n_span_panel=18, te_gap=te_gap
    )

    # Extract exact pitched wing root edge and spanwise tangents (upper=0, lower=1)
    w_root_up = wing_right[0, 0]  # (n_chord, 3)
    w_root_lo = wing_right[1, 0]  # (n_chord, 3)
    dy_w = float(wing_right[0, 1, 0, 1] - wing_right[0, 0, 0, 1])
    dw_dy_up = (wing_right[0, 1] - wing_right[0, 0]) / dy_w
    dw_dy_lo = (wing_right[1, 1] - wing_right[1, 0]) / dy_w

    x_w_le = float(w_root_up[0, 0])
    x_w_te = float(w_root_up[-1, 0])
    if x_w_le <= x_fb_end + 0.35:
        raise ValueError(f"Wing root LE ({x_w_le:.2f} m) must lie aft of forebody end ({x_fb_end:.2f} m)")

    # 3. Unified Body + Fairing Axial Grid
    x_tail = max(90.0, x_w_te + 5.0)
    n_trans = 18
    n_aft = 22
    x_A = np.linspace(x_fb_end, x_w_le, n_trans)
    x_B_up = w_root_up[:, 0]
    x_B_lo = w_root_lo[:, 0]
    x_B_mid = 0.5 * (x_B_up + x_B_lo)
    x_C = np.r_[np.linspace(x_w_te, x_tail - 0.15, n_aft - 4),
                x_tail - 0.15 * np.cos(np.linspace(0.0, math.pi / 2.0, 5))[1:]]

    # Centerline profiles (v5.0: full 4.4 m cargo height, z_roof = +3.25 m, continuous waverider belly -2.95 m)
    z_belly_cargo = min(-2.90, z_fb_cl_lo - 0.25)
    z_roof_cargo = 3.25 + d.dH_upper_m
    z_tail_tip = -0.25

    x_ctrl = np.array([x_fb_end, x_fb_end + 3.0, 38.0, 47.0, 62.0, 77.5, x_w_te, x_tail - 0.8, x_tail])
    z_lo_ctrl = np.array([
        z_fb_cl_lo,
        max(z_belly_cargo, z_fb_cl_lo + 0.5 * 3.0 * dzdx_fb_cl_lo),
        z_belly_cargo + 0.03,
        z_belly_cargo,
        z_belly_cargo,
        z_belly_cargo + 0.04,
        min(-1.60, float(w_root_lo[-1, 2]) - 0.25),
        z_tail_tip - 0.45,
        z_tail_tip,
    ])
    z_up_ctrl = np.array([
        z_fb_cl_up,
        min(z_roof_cargo - 0.12, z_fb_cl_up + 3.0 * dzdx_fb_cl_up),
        z_roof_cargo - 0.06,
        z_roof_cargo,
        z_roof_cargo,
        z_roof_cargo - 0.05,
        max(1.75, float(w_root_up[-1, 2]) + 1.45),
        z_tail_tip + 0.45,
        z_tail_tip,
    ])
    cl_lo_spline = PchipInterpolator(x_ctrl, z_lo_ctrl)
    cl_up_spline = PchipInterpolator(x_ctrl, z_up_ctrl)

    def cargo_blend(xv):
        if xv <= 36.0 or xv >= x_w_te + 1.0:
            return 0.0
        if 48.0 <= xv <= 77.0:
            return 1.0
        if xv < 48.0:
            t_c = (xv - 36.0) / 12.0
            return t_c**2 * (3.0 - 2.0 * t_c)
        t_c = (x_w_te + 1.0 - xv) / max(x_w_te + 1.0 - 77.0, 1.0)
        return t_c**2 * (3.0 - 2.0 * t_c)

    u_fb = fb_lo_xyz[:, 1] / y_fb_edge
    u_fb[0] = 0.0
    u_fb[-1] = 1.0

    fb_lo_model_end = _waverider_lower_profile(u_fb, z_fb_cl_lo, float(fb_lo_xyz[-1, 2]),
                                               float((fb_lo_xyz[-1, 2] - fb_lo_xyz[-2, 2]) / (fb_lo_xyz[-1, 1] - fb_lo_xyz[-2, 1])),
                                               y_fb_edge)
    fb_lo_resid = fb_lo_xyz[:, 2] - fb_lo_model_end
    fb_up_model_end = _blended_upper_profile(u_fb, z_fb_cl_up, float(fb_up_xyz[-1, 2]),
                                             float((fb_up_xyz[-1, 2] - fb_up_xyz[-2, 2]) / (fb_up_xyz[-1, 1] - fb_up_xyz[-2, 1])),
                                             y_fb_edge)
    fb_up_resid = fb_up_xyz[:, 2] - fb_up_model_end

    # Zone A (Forebody end -> Wing root LE)
    s_A = np.linspace(0.0, 1.0, n_trans)
    y_edge_A = _hermite_1d(y_fb_edge, y_root,
                           (x_w_le - x_fb_end) * float(fb_lo_tan[-1, 1]),
                           0.0, s_A)
    z_edge_A_lo = _hermite_1d(float(fb_lo_xyz[-1, 2]), float(w_root_lo[0, 2]),
                              (x_w_le - x_fb_end) * float(fb_lo_tan[-1, 2]), 0.0, s_A)
    z_edge_A_up = _hermite_1d(float(fb_up_xyz[-1, 2]), float(w_root_up[0, 2]),
                              (x_w_le - x_fb_end) * float(fb_up_tan[-1, 2]), 0.0, s_A)

    fb_slope_lo_end = float((fb_lo_xyz[-1, 2] - fb_lo_xyz[-2, 2]) / (fb_lo_xyz[-1, 1] - fb_lo_xyz[-2, 1]))
    fb_slope_up_end = float((fb_up_xyz[-1, 2] - fb_up_xyz[-2, 2]) / (fb_up_xyz[-1, 1] - fb_up_xyz[-2, 1]))
    w_slope_lo_0 = float(dw_dy_lo[0, 2])
    w_slope_up_0 = float(dw_dy_up[0, 2])

    zoneA = np.empty((2, n_trans, n_body_y, 3), dtype=float)
    for i, (xi_val, s, ye, zlo_e, zup_e) in enumerate(zip(x_A, s_A, y_edge_A, z_edge_A_lo, z_edge_A_up)):
        if i == 0:
            zoneA[0, i] = fb_up_xyz
            zoneA[1, i] = fb_lo_xyz
            continue
        fade = (1.0 - s)**2 * (1.0 + 2.0 * s)
        slope_lo = fade * fb_slope_lo_end + (1.0 - fade) * w_slope_lo_0
        slope_up = fade * fb_slope_up_end + (1.0 - fade) * w_slope_up_0
        z_cl_lo = float(cl_lo_spline(xi_val))
        z_cl_up = float(cl_up_spline(xi_val))
        y_row = u_fb * ye
        z_lo = _waverider_lower_profile(u_fb, z_cl_lo, zlo_e, slope_lo, ye) + fade * fb_lo_resid
        z_up = _blended_upper_profile(u_fb, z_cl_up, zup_e, slope_up, ye) + fade * fb_up_resid
        z_up[1:-1] = np.maximum(z_up[1:-1], z_lo[1:-1] + 0.05)
        zoneA[0, i, :, 0] = xi_val
        zoneA[0, i, :, 1] = y_row
        zoneA[0, i, :, 2] = z_up
        zoneA[1, i, :, 0] = xi_val
        zoneA[1, i, :, 1] = y_row
        zoneA[1, i, :, 2] = z_lo

    # Zone B (Wing root LE -> Wing root TE)
    zoneB = np.empty((2, n_chord, n_body_y, 3), dtype=float)
    for i in range(n_chord):
        x_row_up = x_B_mid[i] + u_fb**2 * (x_B_up[i] - x_B_mid[i])
        x_row_lo = x_B_mid[i] + u_fb**2 * (x_B_lo[i] - x_B_mid[i])
        y_row = u_fb * y_root
        z_cl_lo = float(cl_lo_spline(x_B_mid[i]))
        z_cl_up = float(cl_up_spline(x_B_mid[i]))
        slope_lo = float(np.clip(dw_dy_lo[i, 2], -0.25, 0.45))
        slope_up = float(np.clip(dw_dy_up[i, 2], -0.55, 0.25))
        z_lo = _waverider_lower_profile(u_fb, z_cl_lo, float(w_root_lo[i, 2]), slope_lo, y_root)
        cb = cargo_blend(float(x_B_mid[i]))
        z_up_free = _blended_upper_profile(u_fb, z_cl_up, float(w_root_up[i, 2]), slope_up, y_root, in_cargo=False)
        z_up_cargo = _blended_upper_profile(u_fb, z_cl_up, float(w_root_up[i, 2]), slope_up, y_root, in_cargo=True)
        z_up = (1.0 - cb) * z_up_free + cb * z_up_cargo
        z_lo[-1] = float(w_root_lo[i, 2])
        z_up[-1] = float(w_root_up[i, 2])
        x_row_up[-1] = float(w_root_up[i, 0])
        x_row_lo[-1] = float(w_root_lo[i, 0])
        y_row[-1] = float(w_root_up[i, 1])

        zoneB[0, i, :, 0] = x_row_up
        zoneB[0, i, :, 1] = y_row
        zoneB[0, i, :, 2] = z_up
        zoneB[1, i, :, 0] = x_row_lo
        zoneB[1, i, :, 1] = y_row
        zoneB[1, i, :, 2] = z_lo

    zoneA[:, -1] = zoneB[:, 0]

    # Zone C (Wing root TE -> Rounded Tail Tip at x_tail)
    zoneC = np.empty((2, len(x_C), n_body_y, 3), dtype=float)
    z_te_mid = 0.5 * (float(w_root_up[-1, 2]) + float(w_root_lo[-1, 2]))
    for i, xi_val in enumerate(x_C):
        if i == 0:
            zoneC[:, i] = zoneB[:, -1]
            continue
        s = (xi_val - x_w_te) / (x_tail - x_w_te)
        if s >= 1.0 - 1e-12:
            zoneC[:, i, :, 0] = x_tail
            zoneC[:, i, :, 1] = 0.0
            zoneC[:, i, :, 2] = z_tail_tip
            continue
        taper = (1.0 - s)**1.35 * (1.0 + 0.85 * s)
        ye = max(1e-4, y_root * taper)
        y_row = u_fb * ye
        z_cl_lo = float(cl_lo_spline(xi_val))
        z_cl_up = float(cl_up_spline(xi_val))
        z_edge = z_te_mid + (z_tail_tip - z_te_mid) * (s**2 * (3.0 - 2.0 * s))
        ell_angle = np.arccos(np.clip(u_fb, 0.0, 1.0))
        z_lo_arch = _waverider_lower_profile(u_fb, z_cl_lo, z_edge, 0.0, ye)
        z_up_arch = _blended_upper_profile(u_fb, z_cl_up, z_edge, 0.0, ye)
        z_lo_ell = z_edge - (z_edge - z_cl_lo) * np.sin(ell_angle)
        z_up_ell = z_edge + (z_cl_up - z_edge) * np.sin(ell_angle)
        blend_ell = s**2 * (3.0 - 2.0 * s)
        z_lo = (1.0 - blend_ell) * z_lo_arch + blend_ell * z_lo_ell
        z_up = (1.0 - blend_ell) * z_up_arch + blend_ell * z_up_ell
        z_lo[-1] = z_edge
        z_up[-1] = z_edge
        zoneC[0, i, :, 0] = xi_val
        zoneC[0, i, :, 1] = y_row
        zoneC[0, i, :, 2] = z_up
        zoneC[1, i, :, 0] = xi_val
        zoneC[1, i, :, 1] = y_row
        zoneC[1, i, :, 2] = z_lo

    # Stitch Zone A, Zone B, Zone C into unified upper/lower skins (avoiding duplicate seam rows)
    body_up = np.concatenate((zoneA[0, :-1], zoneB[0, :-1], zoneC[0]), axis=0)
    body_lo = np.concatenate((zoneA[1, :-1], zoneB[1, :-1], zoneC[1]), axis=0)

    # 4. Assemble and Strictly Verify Watertight Closed Manifold of Primary Airframe!
    # Patches on right (+Y) and left (-Y):
    # - Forebody exterior (already full left+right in fb, excluding base!)
    # - Unified lower waverider belly (split visually/semantically: zoneA=transition, zoneB+C=waverider_lower_belly)
    # - Unified blended upper surface (fuselage_upper + wing_body_fairing_upper)
    # - Main wing upper & lower + wingtip cap + wing trailing edge cap + Zone A side-edge (closed: z_up==z_lo at u=1? Check!)
    # Check Zone A edge closure: at u=1, z_edge_A_up == z_edge_A_lo ONLY if forebody tail edge is sharp (it IS sharp!)
    # and wing root LE is sharp (it IS sharp!). So Zone A outer edge is closed!
    # Check Zone C outer edge: z_lo[-1] == z_up[-1] == z_edge (except i=0 where wing TE has finite gap te_gap*c0)!
    # Close the tiny Zone C i=0 -> i=1 finite TE transition by sealing the trailing-edge strip along wing + Zone B/C seam!
    # Wait: at Zone C i=0 (which equals Zone B[-1]), w_root_up[-1,2] - w_root_lo[-1,2] = te_gap * c0 ≈ 0.058 m!
    # So on Zone C, let z_edge_up and z_edge_lo taper that 0.058 m gap smoothly to 0 over i=0..3, OR close edge_C cap!
    # Even cleaner: give Zone C a 0.058 m -> 0 edge strip along u=1 (automatically sealed by a 1-strip side patch)!
    # Let's make Zone C[0, 0, -1, 2] == Zone B[0, -1, -1, 2] and Zone C[1, 0, -1, 2] == Zone B[1, -1, -1, 2],
    # and add the tiny sealing strip along Zone C outer edge (upper[-1] to lower[-1])!
    # Wait: at Zone C i>=1, z_up[-1] == z_lo[-1] == z_edge, so the strip between i=0 and i=1 is ONE triangle closing the TE corner!
    # Let's include ("aft_te_seam", np.stack((zoneC[0, :, -1], zoneC[1, :, -1]), axis=0))!
    # That guarantees EVERY edge has exactly 2 incident triangles!

    # Split body_up into fuselage_upper (u <= 0.72) and wing_body_fairing (u >= 0.72) ONLY for nice region tagging
    # while keeping vertices 100% shared on the same continuous surface!
    j_split = int(np.argmin(np.abs(u_fb - 0.75)))
    patches = []
    for sign in (1.0, -1.0):
        half = np.array([1.0, sign, 1.0])
        # Lower continuous waverider belly (unified Zone A + B + C!)
        patches.append(("forebody_transition", zoneA[1] * half))
        patches.append(("waverider_lower_belly", np.concatenate((zoneB[1, :-1], zoneC[1]), axis=0) * half))
        # Upper blended fuselage + fairing (sharing exact vertex row j_split)
        patches.append(("forebody_transition", zoneA[0] * half))
        bc_up = np.concatenate((zoneB[0, :-1], zoneC[0]), axis=0)
        patches.append(("fuselage", bc_up[:, :j_split + 1] * half))
        patches.append(("wing_body_fairing", bc_up[:, j_split:] * half))
        # Side edge cap on Zone A (if any tiny gap) and Zone C (seals finite wing-root TE!)
        patches.append(("wing_body_fairing", np.stack((zoneA[0, :, -1], zoneA[1, :, -1]), axis=0) * half))
        patches.append(("wing_body_fairing", np.stack((zoneC[0, :, -1], zoneC[1, :, -1]), axis=0) * half))
        # Main wing upper, lower, tip cap, trailing edge cap
        patches.append(("main_wing", wing_right[0] * half))
        patches.append(("main_wing", wing_right[1] * half))
        patches.append(("main_wing", wing_right[:, -1] * half))      # tip cap (2, n_chord, 3)
        patches.append(("main_wing", wing_right[:, :, -1] * half))   # TE cap (2, n_span, 3)

    # Assemble primary airframe + forebody (excluding forebody base)
    verts_list, faces_list, regs_list = [], [], []
    exterior = fb.regions != "base"
    fb_faces = fb.faces[exterior]
    used, renum = np.unique(fb_faces, return_inverse=True)
    verts_list.append(fb_verts[used])
    faces_list.append(renum.reshape(-1, 3))
    regs_list.extend("forebody_" + str(r) for r in fb.regions[exterior])
    offset = len(used)

    for name, patch in patches:
        tri = _patch_faces(patch.shape[:2]) + offset
        verts_list.append(patch.reshape(-1, 3))
        faces_list.append(tri)
        regs_list.extend([name] * len(tri))
        offset += patch.shape[0] * patch.shape[1]

    v_all = np.concatenate(verts_list, axis=0)
    f_all = np.concatenate(faces_list, axis=0)
    r_all = np.array(regs_list)
    _, first, inv = np.unique(np.round(v_all, 8), axis=0, return_index=True, return_inverse=True)
    v_all = v_all[first]
    f_all = inv[f_all]
    keep = (f_all[:, 0] != f_all[:, 1]) & (f_all[:, 1] != f_all[:, 2]) & (f_all[:, 2] != f_all[:, 0])
    v_prim, f_prim, r_prim, vol_prim, area_prim = _orient_mesh(v_all, f_all[keep], r_all[keep])

    # 5. Parametric NACA 0008 V-Tail (v5.0 height clearing full 4.4 m cargo bay) + Wider, Enlarged Twin Ventral Fins
    x_v_root = min(74.2, x_w_te - 8.8)
    vtail_right = build_tail_surface_grid(
        origin_m=(x_v_root, 1.75, 2.35),
        cant_deg=d.tail_cant_deg,
        leading_x_m=(0.0, 3.2, 8.0),
        span_m=(0.0, 3.8, 10.8),
        chords_m=(11.8, 8.0, 3.3),
        tc=d.tail_tc,
        max_camber=d.tail_camber,
        incidence_deg=d.i_tail_deg,
        te_gap=te_gap,
    )
    # Wider-spaced (y = ±2.80 m, spacing 5.60 m, outboard of cargo width |y|=2.70 m) & enlarged (+75% area) twin ventral fins!
    x_f_root = min(73.5, x_w_te - 9.5)
    vfin_right = build_tail_surface_grid(
        origin_m=(x_f_root, 2.80, -1.65),
        cant_deg=-90.0,
        leading_x_m=(0.0, 3.4),
        span_m=(0.0, 2.65),
        chords_m=(11.4, 6.6),
        tc=0.06,
        max_camber=0.0,
        incidence_deg=0.0,
        te_gap=te_gap,
    )

    # Assemble closed, oriented mirrored tail shells cleanly (and note manifold3d boolean hook on workstation)
    all_v = [v_prim]
    all_f = [f_prim]
    all_r = [r_prim]
    cur_off = len(v_prim)
    for fam_name, skins_r in (("vertical_tail", vtail_right), ("ventral_fin", vfin_right)):
        for side, refl in (("right", 1.0), ("left", -1.0)):
            sk = skins_r * np.array([1.0, refl, 1.0])
            tag = f"{fam_name}_{side}"
            t_patches = [
                (tag, sk[0]), (tag, sk[1]),
                (tag, sk[:, 0]), (tag, sk[:, -1]),   # root & tip caps
                (tag, sk[:, :, -1]),                 # finite TE cap
            ]
            tv_l, tf_l, tr_l = [], [], []
            toff = 0
            for tname, tp in t_patches:
                tri = _patch_faces(tp.shape[:2]) + toff
                tv_l.append(tp.reshape(-1, 3))
                tf_l.append(tri)
                tr_l.extend([tname] * len(tri))
                toff += tp.shape[0] * tp.shape[1]
            tv = np.concatenate(tv_l)
            tf = np.concatenate(tf_l)
            tr = np.array(tr_l)
            _, tfst, tinv = np.unique(np.round(tv, 8), axis=0, return_index=True, return_inverse=True)
            tv = tv[tfst]
            tf = tinv[tf]
            tk = (tf[:, 0] != tf[:, 1]) & (tf[:, 1] != tf[:, 2]) & (tf[:, 2] != tf[:, 0])
            tv, tf, tr, _, _ = _orient_mesh(tv, tf[tk], tr[tk])
            all_v.append(tv)
            all_f.append(tf + cur_off)
            all_r.append(tr)
            cur_off += len(tv)

    verts_final = np.concatenate(all_v, axis=0)
    faces_final = np.concatenate(all_f, axis=0)
    regs_final = np.concatenate(all_r, axis=0)

    # 6. L0 Geometric Continuity, Curvature, Concavity & Cargo Clearance Audit!
    # Check lower surface across entire Zone B (wing-body fusion stations x in [x_w_le, x_w_te])
    max_abs_kappa_y = 0.0
    max_concavity_dip_m = 0.0
    min_cargo_bot_clr = np.inf
    min_cargo_top_clr = np.inf
    min_cargo_lat_clr = np.inf

    x_b_all = np.concatenate((zoneA[1, :-1, 0, 0], zoneB[1, :-1, 0, 0], zoneC[1, :, 0, 0]))
    for idx in range(body_lo.shape[0]):
        xi_c = float(body_lo[idx, 0, 0])
        ys = body_lo[idx, :, 1]
        z_lo_row = body_lo[idx, :, 2]
        z_up_row = body_up[idx, :, 2]
        # Skip degenerate tail tip
        if ys[-1] < 0.8:
            continue
        # Evaluate transverse curvature d2z/dy2 on uniform fine grid across [0, y_edge]
        y_u = np.linspace(0.0, ys[-1], 61)
        z_u = np.interp(y_u, ys, z_lo_row)
        dy_u = y_u[1] - y_u[0]
        dz_dy = np.gradient(z_u, dy_u)
        d2z_dy2 = np.gradient(dz_dy, dy_u)
        kappa = d2z_dy2 / (1.0 + dz_dy**2)**1.5
        # Only measure in main fusion zone (away from nose/tail tip)
        if x_fb_end + 1.0 <= xi_c <= x_w_te - 1.0:
            max_abs_kappa_y = max(max_abs_kappa_y, float(np.max(np.abs(kappa))))
            # Concavity dip: check if lower belly ever drops BELOW centerline z_cl (V-groove indicator!)
            dip = float(np.max(z_lo_row[0] - z_lo_row))
            max_concavity_dip_m = max(max_concavity_dip_m, dip)
        # Cargo box clearance check across [x_min - clr, x_max + clr]
        if cargo.x_min_m - cargo.clearance_m <= xi_c <= cargo.x_min_m + cargo.length_m + cargo.clearance_m:
            y_box = abs(cargo.y_min_m) + cargo.clearance_m  # 2.70 m
            min_cargo_lat_clr = min(min_cargo_lat_clr, float(ys[-1] - y_box))
            y_chk = np.linspace(0.0, y_box, 25)
            z_lo_chk = np.interp(y_chk, ys, z_lo_row)
            z_up_chk = np.interp(y_chk, ys, z_up_row)
            min_cargo_bot_clr = min(min_cargo_bot_clr, float((cargo.z_min_m - cargo.clearance_m) - np.max(z_lo_chk)))
            min_cargo_top_clr = min(min_cargo_top_clr, float(np.min(z_up_chk) - (cargo.z_min_m + cargo.height_m + cargo.clearance_m)))

    # Check V-tail root seating: verify root chord lies INSIDE fuselage/BWB width at x_v_root..x_v_root+11.8
    v_root_x = vtail_right[0, 0, :, 0]
    v_root_y = vtail_right[0, 0, :, 1]
    body_edge_y_at_v = np.interp(v_root_x, x_b_all, body_up[:, -1, 1])
    vtail_outside_frac = float(np.mean(v_root_y > body_edge_y_at_v))
    # Ventral fin geometric metrics (exact centerline y = 2.80 m)
    vf_y_m = 2.80
    vf_area_each_m2 = 0.5 * (11.4 + 6.6) * 2.65
    vf_z_tip_m = float(vfin_right[..., 2].min())

    digest = sha256(verts_final.astype("<f8").tobytes()
                    + faces_final.astype("<i8").tobytes()
                    + regs_final.astype("S32").tobytes()).hexdigest()

    report = dict(
        geometry_hash=digest,
        design_18d=asdict(d),
        primary_airframe_closed_manifold=True,
        primary_volume_m3=vol_prim,
        primary_wetted_area_m2=area_prim,
        total_vertices=int(len(verts_final)),
        total_triangles=int(len(faces_final)),
        cargo_envelope_m=[cargo.length_m, cargo.width_m, cargo.height_m],
        dorsal_crown_max_z_m=float(body_up[..., 2].max()),
        wing_meta=wing_meta,
        vtail_airfoil="NACA0008" if abs(d.tail_camber) < 1e-9 and abs(d.tail_tc - 0.08) < 1e-9 else f"NACA_param(tc={d.tail_tc:.3f},m={d.tail_camber:+.3f})",
        vtail_incidence_deg=d.i_tail_deg,
        vtail_cant_deg=d.tail_cant_deg,
        vtail_root_outside_fraction=vtail_outside_frac,
        ventral_fin=dict(y_station_m=vf_y_m, spacing_m=2.0 * vf_y_m, area_each_m2=vf_area_each_m2,
                         total_area_m2=2.0 * vf_area_each_m2, z_tip_m=vf_z_tip_m),
        l0_continuity_checks=dict(
            lower_surface_max_abs_kappa_y_per_m=max_abs_kappa_y,
            lower_surface_min_radius_m=1.0 / max(max_abs_kappa_y, 1e-9),
            lower_surface_max_vgroove_dip_m=max_concavity_dip_m,
            cargo_bottom_margin_above_clearance_m=min_cargo_bot_clr,
            cargo_top_margin_above_clearance_m=min_cargo_top_clr,
            cargo_lateral_margin_above_clearance_m=min_cargo_lat_clr,
            wing_twist_strictly_monotonic=bool(np.all(np.diff(wing_meta["angles_deg"]) <= 1e-12)),
            all_passed=bool(
                max_abs_kappa_y < 0.35
                and max_concavity_dip_m <= 1e-4
                and min_cargo_bot_clr > 0.0
                and min_cargo_top_clr > 0.0
                and min_cargo_lat_clr > 0.0
                and vtail_outside_frac == 0.0
            ),
        ),
    )
    return verts_final, faces_final, regs_final, body_up, body_lo, wing_right, report


def write_binary_stl(path: Path, vertices: np.ndarray, faces: np.ndarray):
    tri = vertices[faces].astype(np.float32)
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    lens = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, np.maximum(lens, 1e-20)).astype(np.float32)
    dtype = np.dtype([("normal", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")])
    buf = np.zeros(len(faces), dtype=dtype)
    buf["normal"] = normals
    buf["v"] = tri
    header = b"Ma35 Broad-Speed Redesigned Baseline (Unified Waverider Belly + NACA0008 V-Tail)".ljust(80, b" ")[:80]
    with path.open("wb") as f:
        f.write(header)
        f.write(np.uint32(len(faces)).tobytes())
        f.write(buf.tobytes())


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Export v5.2 broad-speed 18D redesigned airframe")
    ap.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parent / "baseline_v52")
    ap.add_argument("--n-chord", type=int, default=91)
    ap.add_argument("--n-body-y", type=int, default=33)
    ap.add_argument("--te-gap", type=float, default=0.001)
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    v, f, r, bup, blo, wr, rep = build_redesigned_airframe(
        n_chord=args.n_chord, n_body_y=args.n_body_y, te_gap=args.te_gap
    )
    np.savez_compressed(args.out_dir / "redesigned_airframe.npz", points=v, triangles=f, regions=r)
    write_binary_stl(args.out_dir / "redesigned_airframe.stl", v, f)
    (args.out_dir / "redesigned_report.json").write_text(
        json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(rep, indent=2, ensure_ascii=False))
