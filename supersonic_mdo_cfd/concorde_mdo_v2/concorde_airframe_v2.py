# -*- coding: utf-8 -*-
"""Concorde-MDO v2: Strict Equal-Area 19D Fixed-Root Concorde Airframe Generator & Watertight Half-Model Mesher (Issue #38).

5 Permanent "Golden Skeleton" Invariants aligned to `digital_hangar/Concorde/Concorde.py`:
  1. L_fuse    = 61.66 m (fixed)
  2. D_fuse    = 2.88 m width x 3.32 m height (fixed double-bubble cabin section)
  3. x_root    = 14.00 m (fixed)
  4. c_root    = 33.80 m -> x_TE_root = 47.80 m (fixed)
  5. S_ref     ≡ 358.25 m^2 (STRICT equal wing area solved uniquely via 1D bisection for half_span_m, |dS| < 0.05 m^2)
  + c_tip      = 1.15 m (fixed slender Gothic wingtip chord) & smooth -5 deg outboard anhedral (eta >= 0.48).

Design space: 19D continuous = 16D geometry + 2D VCE propulsion + 1D cruise dynamic pressure q_cr_kpa.
Eliminates any possibility of optimizer cheating via wing-area inflation while preserving 100% seamless
left-baseline vs right-variant half-model overlays along Y = 0.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import threading
import time
from typing import Any

import numpy as np
from manifold3d import Error, Manifold, OpType

_GMSH_PROC_LOCK = threading.Lock()

SRC_ROOT = Path(__file__).resolve().parent.parent
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ma25_mvp.wing_cst import WingCST, chord_stations
from broad_speed_v52.half_model_mesh import (
    make_box_manifold,
    make_manifold,
    resolve_gmsh_executable,
    verify_su2_mesh,
)

# ---------------------------------------------------------------------------
# Permanently Locked "Golden Skeleton" Constants (Aligned to Concorde.py)
# ---------------------------------------------------------------------------
L_FUSE_FIXED = 61.66
D_FUSE_FIXED = 2.88          # Max cabin width [m]
H_FUSE_FIXED = 3.32          # Max cabin height [m] (double-bubble ellipse)
X_ROOT_FIXED = 14.00         # Wing root LE [m]
C_ROOT_FIXED = 33.80         # Wing root chord [m]
X_TE_ROOT_FIXED = 47.80      # Wing root TE [m] = X_ROOT_FIXED + C_ROOT_FIXED
C_TIP_FIXED = 1.15           # Slender Gothic tip chord [m]
S_REF_FIXED = 358.25         # STRICT equal full reference wing area [m^2] (Issue #38 invariant #5!)
HALF_SPAN_MIN_M = 11.20      # L0 equal-area half-span lower guard (AR >= 1.40)
HALF_SPAN_MAX_M = 14.60      # L0 equal-area half-span upper guard (AR <= 2.38)
LAM_LE_MIN_DEG = 42.0        # L0 realized local LE sweep lower guard [deg]
LAM_LE_MAX_DEG = 82.0        # L0 realized local LE sweep upper guard [deg]
Z_WING_ROOT_FIXED = -0.80    # Concorde low-wing origin z [m]
OUTBOARD_ANHEDRAL_DEG = -5.0 # Iconic Concorde -5 deg outboard anhedral (eta >= 0.48)

# Official Concorde.py reference planform stations (for blueprint overlay & unit tests)
CONCORDE_PY_BLUEPRINT = dict(
    L_fuse_m=61.66,
    D_fuse_m=2.88,
    H_fuse_m=3.32,
    b_full_m=25.60,
    S_ref_m2=358.25,
    AR=1.83,
    MAC_m=18.40,
    x_root_m=14.00,
    c_root_m=33.80,
    x_te_root_m=47.80,
    x_le_eta048_m=33.475,
    x_te_eta048_m=47.272,
    x_le_eta0945_m=42.435,
    x_te_eta0945_m=46.833,
    x_le_tip_m=45.304,
    x_te_tip_m=46.404,
    vtail_x_le_root_m=42.00,
    vtail_x_te_root_m=56.50,
    vtail_S_m2=33.91,
    vtail_h_m=6.00,
)

# ---------------------------------------------------------------------------
# Strict Equal-Area 19D Continuous Design Space (Issue #38 Section 1.1)
# Tuple: (name, lower, upper, baseline C_TRUE_000)
# ---------------------------------------------------------------------------
VAR_SPECS_19D: tuple[tuple[str, float, float, float], ...] = (
    # Area-ruled fuselage nose & waist shaping (3D; L_f=61.66m, D_f=2.88m, root chord locked!)
    ("f_nose",            0.19,   0.29,   0.21),    # x1
    ("nose_exp",          0.70,   1.25,   0.85),    # x2
    ("k_area_waist",      0.00,   0.22,   0.06),    # x3
    # Equal-area C-infinity Gothic S-curve wing planform (5D; root [14.0,47.8]m & S_ref=358.25 m^2 double-locked!)
    ("sweep_in_deg",     73.00,  81.50,  80.80),    # x4 (C_TRUE_000 -> b/2=12.800m, S=358.25m^2, AR=1.8295)
    ("sweep_mid_deg",    42.00,  62.00,  50.00),    # x5
    ("sweep_tip_deg",    64.00,  81.00,  74.50),    # x6 (enforced >= x5 + 8 deg)
    ("eta_infl",          0.46,   0.74,   0.58),    # x7
    ("te_sweep_deg",     -8.50,  +1.50,  -6.20),    # x8 (straight TE -> x_TE(1)=46.41 m)
    # Segmented 5th-order CST airfoil, reflex camber & washout twist (6D)
    ("tc_root",           0.025,  0.040,  0.030),   # x9
    ("tc_tip_ratio",      0.60,   0.85,   0.72),    # x10 (tc_tip >= 0.018)
    ("cst_camber_in",    -0.008, +0.020,  0.006),   # x11
    ("cst_camber_out",   -0.010, +0.025,  0.012),   # x12
    ("cst_thick_pos",     0.40,   0.56,   0.48),    # x13
    ("twist_washout_deg",-4.50,   0.00,  -3.00),    # x14
    # Single swept vertical stabilizer (2D)
    ("S_vtail_ratio",     0.085,  0.130,  0.095),   # x15
    ("vtail_sweep_deg",  54.00,  68.00,  60.00),    # x16
    # Variable-cycle propulsion (2D)
    ("TW_sl_reheat",      0.32,   0.46,   0.373),   # x17
    ("BPR_cycle",         0.05,   0.60,   0.10),    # x18
    # Cruise dynamic pressure / altitude-boom lever (1D)
    ("q_cr_kpa",         17.00,  26.00,  24.00),    # x19
)

VAR_SPECS = VAR_SPECS_19D
VAR_NAMES_19D = tuple(s[0] for s in VAR_SPECS_19D)
VAR_NAMES = VAR_NAMES_19D
GEOM_VAR_NAMES_19D = VAR_NAMES_19D[:16]
GEOM_VAR_NAMES = GEOM_VAR_NAMES_19D
PROP_OP_VAR_NAMES_19D = VAR_NAMES_19D[16:]
PROP_OP_VAR_NAMES = PROP_OP_VAR_NAMES_19D
BOUNDS_19D = np.array([[s[1], s[2]] for s in VAR_SPECS_19D], dtype=np.float64)
BASELINE_19D = np.array([s[3] for s in VAR_SPECS_19D], dtype=np.float64)

# Precomputed fixed spanwise integration grid (n=201) for < 0.2 ms equal-area 1D bisection
_ETA_GRID_201 = np.linspace(0.0, 1.0, 201)
_DETA_201 = float(_ETA_GRID_201[1] - _ETA_GRID_201[0])


def solve_equal_area_half_span(
    sweep_in_deg: float,
    sweep_mid_deg: float,
    sweep_tip_deg: float,
    eta_infl: float,
    te_sweep_deg: float,
    s_target: float = S_REF_FIXED,
) -> tuple[float, np.ndarray, np.ndarray, float]:
    """Uniquely solve half_span_m via 1D bisection (< 0.25 ms) so S_ref ≡ s_target (358.25 m^2).

    Returns (half_span_m, phi_eta, t_raw, cum0_end) for immediate reuse in planform computation.
    """
    eta = _ETA_GRID_201
    eta1 = 0.45 * float(eta_infl)
    a1 = 1.0 / (1.0 + np.exp((eta - eta1) / 0.085))
    w_in = (a1 - a1[-1]) / max(a1[0] - a1[-1], 1e-12)

    eta2 = float(eta_infl) + 0.84 * (1.0 - float(eta_infl))
    a2 = 1.0 / (1.0 + np.exp(-(eta - eta2) / 0.055))
    w_tip = (a2 - a2[0]) / max(a2[-1] - a2[0], 1e-12)

    lam_raw_deg = (
        float(sweep_mid_deg)
        + (float(sweep_in_deg) - float(sweep_mid_deg)) * w_in
        + (float(sweep_tip_deg) - float(sweep_mid_deg)) * w_tip
    )
    t_raw = np.tan(np.radians(np.clip(lam_raw_deg, 15.0, 85.0)))
    cum0 = np.concatenate([[0.0], np.cumsum(0.5 * (t_raw[:-1] + t_raw[1:]) * _DETA_201)])
    cum0_end = max(float(cum0[-1]), 1e-12)
    phi = cum0 / cum0_end

    # Exact discrete trapezoidal area as a function of b_half:
    # S_ref(b) = 2*b*A0 + 2*b^2*A1  (monotonically increasing on [5, 25] m!)
    tan_te = math.tan(math.radians(float(te_sweep_deg)))
    a0 = float(np.trapezoid(C_ROOT_FIXED * (1.0 - phi) + C_TIP_FIXED * phi, eta))
    a1_c = tan_te * float(np.trapezoid(eta - phi, eta))

    lo, hi = 5.0, 25.0
    for _ in range(36):
        mid = 0.5 * (lo + hi)
        if 2.0 * mid * (a0 + mid * a1_c) < float(s_target):
            lo = mid
        else:
            hi = mid
    b_half = 0.5 * (lo + hi)
    return float(b_half), phi, t_raw, cum0_end


@dataclass(frozen=True)
class ConcordeDesign19D:
    f_nose: float = 0.21
    nose_exp: float = 0.85
    k_area_waist: float = 0.06
    sweep_in_deg: float = 80.80
    sweep_mid_deg: float = 50.00
    sweep_tip_deg: float = 74.50
    eta_infl: float = 0.58
    te_sweep_deg: float = -6.20
    tc_root: float = 0.030
    tc_tip_ratio: float = 0.72
    cst_camber_in: float = 0.006
    cst_camber_out: float = 0.012
    cst_thick_pos: float = 0.48
    twist_washout_deg: float = -3.00
    S_vtail_ratio: float = 0.095
    vtail_sweep_deg: float = 60.00
    TW_sl_reheat: float = 0.373
    BPR_cycle: float = 0.10
    q_cr_kpa: float = 24.00

    @property
    def half_span_m(self) -> float:
        """Derived half-span uniquely enforcing S_ref ≡ 358.25 m^2."""
        bh, _, _, _ = solve_equal_area_half_span(
            self.sweep_in_deg, self.sweep_mid_deg, self.sweep_tip_deg,
            self.eta_infl, self.te_sweep_deg, S_REF_FIXED,
        )
        return bh

    @classmethod
    def from_vector(cls, x: np.ndarray | list[float]) -> "ConcordeDesign19D":
        arr = [float(v) for v in x]
        if len(arr) != 19:
            raise ValueError(f"Expected 19 variables, got {len(arr)}")
        return cls(**{name: val for name, val in zip(VAR_NAMES_19D, arr)})

    @classmethod
    def from_unit(cls, u: np.ndarray | list[float]) -> "ConcordeDesign19D":
        u_arr = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
        x = BOUNDS_19D[:, 0] + u_arr * (BOUNDS_19D[:, 1] - BOUNDS_19D[:, 0])
        return cls.from_vector(x)

    @classmethod
    def from_dict_compat(cls, dct: dict[str, Any]) -> "ConcordeDesign19D":
        """Construct 19D design from either a 19D dict or legacy 20D dict (drops derived half_span_m)."""
        return cls(**{k: float(dct[k]) for k in VAR_NAMES_19D})

    def to_vector(self) -> np.ndarray:
        return np.array([getattr(self, k) for k in VAR_NAMES_19D], dtype=np.float64)

    def to_unit(self) -> np.ndarray:
        x = self.to_vector()
        return (x - BOUNDS_19D[:, 0]) / (BOUNDS_19D[:, 1] - BOUNDS_19D[:, 0])

    def to_dict(self) -> dict[str, float]:
        return {k: float(getattr(self, k)) for k in VAR_NAMES_19D}

    def geom_key(self) -> str:
        """Content-addressed 16D equal-area airframe geometry hash (independent of propulsion & q_cr)."""
        gvec = self.to_vector()[:16]
        sig = "concorde_v2_19d_eqarea_16d_geom|" + ",".join(f"{v:.7f}" for v in gvec)
        return sha256(sig.encode("utf-8")).hexdigest()[:20]

    def full_key(self) -> str:
        """Content-addressed 19D full design hash."""
        vec = self.to_vector()
        sig = "concorde_v2_19d_eqarea_full|" + ",".join(f"{v:.7f}" for v in vec)
        return sha256(sig.encode("utf-8")).hexdigest()[:20]


# Backward-compatible alias (always resolves to strict equal-area 19D design!)
ConcordeDesign = ConcordeDesign19D


# ---------------------------------------------------------------------------
# STL & Mesh Orientation Helpers
# ---------------------------------------------------------------------------
def write_binary_stl(path: Path, vertices: np.ndarray, faces: np.ndarray) -> None:
    v = np.asarray(vertices, dtype=np.float32)
    f = np.asarray(faces, dtype=np.int64)
    tris = v[f]
    nrm = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    nrm = np.divide(nrm, np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12))

    path.parent.mkdir(parents=True, exist_ok=True)
    rec = np.zeros(len(f), dtype=[
        ("normal", "<f4", (3,)),
        ("v0", "<f4", (3,)),
        ("v1", "<f4", (3,)),
        ("v2", "<f4", (3,)),
        ("attr", "<u2"),
    ])
    rec["normal"] = nrm
    rec["v0"] = tris[:, 0]
    rec["v1"] = tris[:, 1]
    rec["v2"] = tris[:, 2]
    with path.open("wb") as fh:
        fh.write(b"Concorde-MDO-v2 Watertight Airframe STL".ljust(80, b" "))
        fh.write(struct.pack("<I", len(f)))
        fh.write(rec.tobytes())


def _orient_closed_mesh(vertices: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    v = np.asarray(vertices, dtype=np.float64)
    f = np.asarray(faces, dtype=np.int64)
    v0, v1, v2 = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
    if signed_vol < 0.0:
        f = f[:, [0, 2, 1]]
    return v, f


# ---------------------------------------------------------------------------
# Area-Ruled Concorde Fuselage Cross-Section & Centerline Profile
# ---------------------------------------------------------------------------
def fuselage_section_profiles(
    x: np.ndarray,
    d: ConcordeDesign19D,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (ry(x), rz(x), z_cl(x)) for the fixed-length 61.66 m Concorde double-bubble fuselage.

    Matches `Concorde.py`:
      - Nose droop z_cl(0) = -0.61 m -> 0.0 m smoothly by x = 9.5 m
      - Constant cabin width 2.88 m (ry=1.44 m) x height 3.32 m (rz=1.66 m), sculpted by
        Sears-Haack nose fineness (f_nose, nose_exp) and Whitcomb area-rule waist (k_area_waist)
      - Upswept aft tailcone z_cl(61.66) = +1.233 m for high-AoA takeoff tailstrike clearance.
    """
    xa = np.asarray(x, dtype=np.float64)
    Lf = L_FUSE_FIXED
    ry_max = 0.5 * D_FUSE_FIXED   # 1.44 m
    rz_max = 0.5 * H_FUSE_FIXED   # 1.66 m

    L_nose = float(d.f_nose) * Lf
    p_nose = float(d.nose_exp)
    x_tail_start = 46.50          # Tailcone taper starts cleanly near wing root TE (47.8 m)
    L_tail = Lf - x_tail_start

    # Base dimensionless envelope s_env in [0, 1]
    s_env = np.ones_like(xa)

    # 1. Pointed supersonic nose with adjustable Sears-Haack sharpness (nose_exp)
    m_nose = xa < L_nose
    if np.any(m_nose):
        u = np.clip(xa[m_nose] / max(L_nose, 1e-6), 0.0, 1.0)
        # Smooth C1 match at u=1: s = (1 - (1 - u)^2)^p_nose -> s(0)=0, s(1)=1, s'(1)=0
        # Higher nose_exp -> sharper, more slender front tip (lower front sonic boom!)
        s_env[m_nose] = np.power(np.clip(2.0 * u - u * u, 0.0, 1.0), p_nose)

    # 2. Upswept supersonic tailcone tapering smoothly to pointed apex at x = Lf
    m_tail = xa > x_tail_start
    if np.any(m_tail):
        u = np.clip((Lf - xa[m_tail]) / max(L_tail, 1e-6), 0.0, 1.0)
        s_env[m_tail] = np.power(np.clip(2.0 * u - u * u, 0.0, 1.0), 0.80)

    # 3. Whitcomb area-rule waisting over the wing maximum-thickness zone (x in [24, 46] m)
    # Applied smoothly as a Gaussian waist indent preserving structural minimum diameter
    x_w_ctr = 35.5
    x_w_sig = 7.2
    waist = 1.0 - float(d.k_area_waist) * np.exp(-0.5 * ((xa - x_w_ctr) / x_w_sig) ** 2)
    # Taper waist cleanly to 1.0 near nose/tail tips
    mid_win = np.clip((xa - 12.0) / 8.0, 0.0, 1.0) * np.clip((Lf - 6.0 - xa) / 8.0, 0.0, 1.0)
    waist_eff = 1.0 - (1.0 - waist) * mid_win

    ry = ry_max * s_env * waist_eff
    rz = rz_max * s_env * waist_eff

    # 4. Authentic Concorde centerline: drooped supersonic nose + upswept aft tailcone
    z_cl = np.zeros_like(xa)
    x_droop_end = min(L_nose, 10.5)
    m_dr = xa < x_droop_end
    if np.any(m_dr):
        u = 1.0 - np.clip(xa[m_dr] / max(x_droop_end, 1e-6), 0.0, 1.0)
        z_cl[m_dr] = -0.61 * (u ** 1.85)
    x_up_start = 44.0
    m_up = xa > x_up_start
    if np.any(m_up):
        u = np.clip((xa[m_up] - x_up_start) / (Lf - x_up_start), 0.0, 1.0)
        z_cl[m_up] = 1.233 * (u ** 1.90)

    return ry, rz, z_cl


# ---------------------------------------------------------------------------
# C-Infinity Smooth Gothic S-Curve Planform & Analytical Geometry Metrics
# ---------------------------------------------------------------------------
def compute_concorde_v2_planform(d: ConcordeDesign19D) -> dict[str, Any]:
    """Compute exact equal-area (S_ref ≡ 358.25 m^2) C-infinity Gothic S-curve planform, straight TE, fin & volumes."""
    Lf = L_FUSE_FIXED
    Df = D_FUSE_FIXED
    x_root = X_ROOT_FIXED
    c_root = C_ROOT_FIXED
    x_te_root = X_TE_ROOT_FIXED
    c_tip = C_TIP_FIXED

    # 1. Unique 1D bisection equal-area closure -> half_span_m enforcing S_ref ≡ 358.25 m^2 (< 0.25 ms!)
    b_half, phi, t_raw, cum0_end = solve_equal_area_half_span(
        d.sweep_in_deg, d.sweep_mid_deg, d.sweep_tip_deg, d.eta_infl, d.te_sweep_deg, S_REF_FIXED,
    )
    eta = _ETA_GRID_201
    ys = eta * b_half
    dy = float(ys[1] - ys[0])

    # 2. Strictly straight trailing edge (eliminates #36 root diamond bulge!)
    x_te_s = x_te_root + ys * math.tan(math.radians(float(d.te_sweep_deg)))
    x_te_tip = float(x_te_s[-1])
    x_le_tip_req = x_te_tip - c_tip
    dx_req = x_le_tip_req - x_root

    # 3. C-infinity Gothic S-curve leading edge (endpoint-normalized)
    kappa = dx_req / max(b_half * cum0_end, 1e-9)
    t_eff = kappa * t_raw
    x_le_s = x_root + dx_req * phi
    lam_le_deg_s = np.degrees(np.arctan(t_eff))
    dlam_deta_s = np.gradient(lam_le_deg_s, eta)

    chords_s = x_te_s - x_le_s
    S_half = float(np.trapezoid(chords_s, ys))
    S_ref_full = 2.0 * S_half
    span_full = 2.0 * b_half
    AR = (span_full ** 2) / max(S_ref_full, 1e-6)
    mac_m = float(np.trapezoid(chords_s ** 2, ys) / max(S_half, 1e-6))
    x_le_mac = float(np.trapezoid(x_le_s * chords_s, ys) / max(S_half, 1e-6))
    x_ref_mom = x_le_mac + 0.52 * mac_m

    # Smooth outboard -5 deg anhedral profile z_le(y) (transition smoothly centered at eta = 0.48)
    w_anh = 0.5 * (1.0 + np.tanh((eta - 0.48) / 0.06))
    dz_dy = math.tan(math.radians(OUTBOARD_ANHEDRAL_DEG)) * w_anh
    z_le_s = Z_WING_ROOT_FIXED + np.concatenate([[0.0], np.cumsum(0.5 * (dz_dy[:-1] + dz_dy[1:]) * dy)])

    # Thickness distribution & absolute tip thickness (anti-piercing guard >= 4 cm)
    tc_root = float(d.tc_root)
    tc_tip = tc_root * float(d.tc_tip_ratio)
    tc_s = tc_root * (1.0 - (1.0 - float(d.tc_tip_ratio)) * eta)
    abs_thick_tip_m = float(tc_tip * c_tip)

    # Elevon mean aerodynamic centroid along straight trailing edge (eta in [0.14, 0.84])
    el_mask = (eta >= 0.14) & (eta <= 0.84)
    c_el_mean = float(np.mean(chords_s[el_mask]))
    x_elevon_m = float(np.trapezoid((x_te_s[el_mask] - 0.11 * chords_s[el_mask]) * chords_s[el_mask], ys[el_mask])
                       / max(float(np.trapezoid(chords_s[el_mask], ys[el_mask])), 1e-6))

    # Wing internal structural box & fuel volume (outside fuselage half-width y_body)
    y_body = 0.5 * Df * 0.92
    exp_mask = ys >= y_body
    wing_vol_half = float(np.trapezoid(0.64 * tc_s[exp_mask] * (chords_s[exp_mask] ** 2), ys[exp_mask]))
    wing_vol_full = 2.0 * wing_vol_half

    # Fuselage volume & cabin volume
    x_f = np.linspace(0.0, Lf, 201)
    ry_f, rz_f, z_cl_f = fuselage_section_profiles(x_f, d)
    fuse_area_x = math.pi * ry_f * rz_f
    fuse_vol_m3 = float(np.trapezoid(fuse_area_x, x_f))

    # Cabin sits from nose end + 1.5 m to aft bulkhead (46.5 m)
    x_cab0 = float(d.f_nose) * Lf + 1.5
    x_cab1 = 46.5
    cab_mask = (x_f >= x_cab0) & (x_f <= x_cab1)
    cabin_vol_m3 = float(0.62 * np.trapezoid(fuse_area_x[cab_mask], x_f[cab_mask])) if np.any(cab_mask) else 0.0
    cabin_min_diam_m = float(2.0 * np.min(np.sqrt(ry_f[cab_mask] * rz_f[cab_mask]))) if np.any(cab_mask) else 0.0

    # Usable fuel capacity (calibrated to Concorde C_TRUE_000 ~ 95,700 kg; Jet-A = 804 kg/m^3)
    wing_fuel_m3 = 0.72 * wing_vol_full
    fuse_trim_fuel_m3 = 0.186 * fuse_vol_m3
    usable_fuel_m3 = wing_fuel_m3 + fuse_trim_fuel_m3
    usable_fuel_kg = 804.0 * usable_fuel_m3

    # Single swept vertical tail aligned to Concorde.py (root at X = 42.0-56.5 m, S_v ~ 33.9 m^2 baseline)
    S_vtail = float(d.S_vtail_ratio) * S_ref_full
    # Keep Concorde fin planform proportions: taper_v = 0.19, AR_v_exposed ~ 1.06 (h=6.0m at S_v=34m2)
    ar_v = 1.06
    taper_v = 0.19
    h_vtail = math.sqrt(max(S_vtail * ar_v, 1.0))
    # Root chord scales gently with sqrt(S_v/34.0) anchored to Concorde.py's 14.5 m baseline dorsal-integrated root!
    # For a single trapezoid of area S_v and height h_v, mean chord = S_v/h_v; with dorsal root flare c_v_root ~ 14.5 m
    # Let's use a 2-station Concorde fin (matches Concorde.py: c_root=14.5 at z_base, c_mid=7.5 at 40% h, c_tip=2.7 at tip!)
    # Scaled linearly by scale_v = sqrt(S_v / 33.91) so area == S_v EXACTLY!
    # Check raw area of (14.5 -> 7.5 over 0.40*6.0=2.4m) + (7.5 -> 2.7 over 0.60*6.0=3.6m):
    #   raw_area = 0.5*(14.5+7.5)*2.4 + 0.5*(7.5+2.7)*3.6 = 26.4 + 18.36 = 44.76 m^2 (includes 1.0m embedded root!).
    # Above fuselage spine (z_spine ~ 1.55 m, h_exp = 6.0 m -> z_top = 7.55 m):
    #   Make exact single-trapezoid exposed planform with Concorde dorsal-fairing root:
    #   At z_exp = 0 (z = 1.55 m): c_exp_root = 9.50 * scale_v, at z_exp = h_exp: c_tip = 2.70 * scale_v?
    #   Area = 0.5*(9.50+2.70)*5.56 = 33.91 m^2! Even better: keep x_v_te_root = 56.50 m and x_v_le_root = 42.00 m
    #   at fuselage junction (z = 1.0 m) using a clean 2-station fin whose exposed area above fuselage equals S_v!
    scale_v = math.sqrt(S_vtail / 33.91)
    h_v_exp = 5.85 * scale_v          # Exposed height above fuselage top (~5.85 m baseline)
    c_v_root_junc = min(16.5, 14.50 * (scale_v ** 0.65))  # 14.50 m baseline (matches Concorde.py!)
    c_v_mid = 6.75 * scale_v          # Mid station at 35% height (authentic Concorde dorsal fillet)
    c_v_tip = 2.65 * scale_v          # Tip chord (~2.65 m baseline, matches Concorde.py 2.7 m)
    # Adjust h_v_exp slightly so exact exposed area = 0.5*(c_v_root_exp+c_v_mid)*0.35*h + 0.5*(c_v_mid+c_v_tip)*0.65*h == S_vtail
    # At fuselage spine z_spine (~1.45 m), c_spine ~ 11.2 * scale_v
    raw_unit_area = 0.5 * (10.35 * (scale_v ** 0.75) + c_v_mid) * 0.35 + 0.5 * (c_v_mid + c_v_tip) * 0.65
    h_v_exp = S_vtail / max(raw_unit_area, 1.0)
    x_v_te_root = 56.50
    x_v_le_root = max(38.5, x_v_te_root - c_v_root_junc)
    # Supersonic vertical tail aerodynamic center (~45% height, ~48% MAC_v in supersonic flow -> ~52.0 m on C_TRUE_000)
    tan_v = math.tan(math.radians(float(d.vtail_sweep_deg)))
    z_v_ac_exp = 0.45 * h_v_exp
    x_v_le_ac = (x_v_le_root + 2.2) + z_v_ac_exp * tan_v
    mac_v = 0.55 * c_v_mid + 0.45 * c_v_tip + 0.15 * (c_v_root_junc - c_v_mid)
    x_v_ac_m = min(Lf - 2.0, x_v_le_ac + 0.48 * mac_v)
    ar_v_eff = (h_v_exp ** 2) / max(S_vtail, 1.0)

    # Wetted areas
    r_eq = np.sqrt(ry_f * rz_f)
    ds_f = np.sqrt(np.diff(x_f) ** 2 + np.diff(r_eq) ** 2)
    wet_fuse = float(2.0 * math.pi * np.sum(0.5 * (r_eq[:-1] + r_eq[1:]) * ds_f))
    wet_wing_full = 2.0 * (2.0 * float(np.trapezoid(chords_s[exp_mask] * (1.0 + 0.25 * tc_s[exp_mask]), ys[exp_mask])))
    wet_vtail = 2.04 * S_vtail
    est_full_wetted_area_m2 = wet_fuse + wet_wing_full + wet_vtail

    return dict(
        L_fuse_m=Lf,
        D_fuse_m=Df,
        H_fuse_m=H_FUSE_FIXED,
        R_fuse_m=0.5 * Df,
        half_span_m=b_half,
        span_full_m=span_full,
        y_body_m=y_body,
        x_root_m=x_root,
        c_root_m=c_root,
        x_te_root_m=x_te_root,
        c_tip_m=c_tip,
        x_le_tip_m=float(x_le_s[-1]),
        x_te_tip_m=x_te_tip,
        x_le_eta048_m=float(np.interp(0.48, eta, x_le_s)),
        x_te_eta048_m=float(np.interp(0.48, eta, x_te_s)),
        x_le_eta0945_m=float(np.interp(0.945, eta, x_le_s)),
        kappa_le_norm=round(float(kappa), 5),
        lam_le_min_deg=round(float(np.min(lam_le_deg_s)), 3),
        lam_le_max_deg=round(float(np.max(lam_le_deg_s)), 3),
        dlam_deta_max_deg=round(float(np.max(np.abs(dlam_deta_s))), 2),
        min_chord_m=round(float(np.min(chords_s)), 4),
        S_ref_half_m2=S_half,
        S_ref_full_m2=S_ref_full,
        AR=AR,
        mac_m=mac_m,
        x_le_mac_m=x_le_mac,
        x_ref_mom_m=x_ref_mom,
        x_elevon_m=x_elevon_m,
        c_elevon_mean_m=c_el_mean,
        tc_root=tc_root,
        tc_tip=tc_tip,
        abs_thick_tip_m=abs_thick_tip_m,
        wing_vol_full_m3=wing_vol_full,
        fuse_vol_m3=fuse_vol_m3,
        cabin_vol_m3=cabin_vol_m3,
        cabin_min_diam_m=cabin_min_diam_m,
        usable_fuel_m3=usable_fuel_m3,
        usable_fuel_kg=usable_fuel_kg,
        S_vtail_m2=S_vtail,
        h_vtail_m=h_v_exp,
        ar_vtail=ar_v_eff,
        c_v_root_m=c_v_root_junc,
        c_v_mid_m=c_v_mid,
        c_v_tip_m=c_v_tip,
        x_v_le_root_m=x_v_le_root,
        x_v_te_root_m=x_v_te_root,
        x_v_ac_m=x_v_ac_m,
        vtail_sweep_deg=float(d.vtail_sweep_deg),
        est_full_wetted_area_m2=est_full_wetted_area_m2,
        # Arrays for lofting & plotting
        eta=eta,
        ys=ys,
        x_le_s=x_le_s,
        x_te_s=x_te_s,
        z_le_s=z_le_s,
        chords_s=chords_s,
        lam_le_deg_s=lam_le_deg_s,
        tc_s=tc_s,
    )


# ---------------------------------------------------------------------------
# Segmented 5th-Order CST Supersonic Airfoil Section Builder
# ---------------------------------------------------------------------------
def _make_cst_section(tc: float, camber: float, thick_pos: float, te_gap: float = 0.0) -> WingCST:
    shift = (float(thick_pos) - 0.45) / 0.15
    raw_t = np.array([
        max(0.28, 0.72 - 0.32 * shift),
        max(0.38, 0.96 - 0.20 * shift),
        max(0.45, 1.08 - 0.05 * shift),
        max(0.45, 1.08 + 0.10 * shift),
        max(0.35, 0.98 + 0.25 * shift),
        max(0.25, 0.85 + 0.35 * shift),
    ], dtype=np.float64)
    xi_chk = chord_stations(101)
    tmp_cst = WingCST(upper=tuple(0.05 * raw_t), lower=tuple(-0.05 * raw_t), trailing_edge_gap=0.0)
    zu0, zl0 = tmp_cst.ordinates(xi_chk)
    scale = float(tc) / max(float(np.max(zu0 - zl0)), 1e-6)
    wt = 0.05 * raw_t * scale

    # Camber mode with gentle reflex capability when camber < 0
    c_shape = np.array([0.55, 1.05, 1.15, 0.95, 0.65, 0.35], dtype=np.float64)
    wc = float(camber) * c_shape
    return WingCST(upper=tuple(wt + wc), lower=tuple(-wt + wc), trailing_edge_gap=float(te_gap))


# ---------------------------------------------------------------------------
# Solid 1: Watertight Area-Ruled Double-Bubble Concorde Fuselage
# ---------------------------------------------------------------------------
def build_fuselage_manifold(d: ConcordeDesign19D, n_ax: int = 73, n_th: int = 36) -> Manifold:
    Lf = L_FUSE_FIXED
    s = np.linspace(0.0, 1.0, n_ax)
    x_ax = Lf * 0.5 * (1.0 - np.cos(math.pi * s))
    ry_ax, rz_ax, z_cl = fuselage_section_profiles(x_ax, d)

    th = np.linspace(0.0, 2.0 * math.pi, n_th, endpoint=False)
    cos_t = np.cos(th)
    sin_t = np.sin(th)

    verts: list[list[float]] = [[0.0, 0.0, float(z_cl[0])]]
    n_rings = n_ax - 2
    for i in range(1, n_ax - 1):
        xi = float(x_ax[i])
        ryi = max(float(ry_ax[i]), 1e-3)
        rzi = max(float(rz_ax[i]), 1e-3)
        zi = float(z_cl[i])
        for j in range(n_th):
            verts.append([xi, ryi * float(cos_t[j]), zi + rzi * float(sin_t[j])])
    tail_idx = len(verts)
    verts.append([Lf, 0.0, float(z_cl[-1])])

    faces: list[list[int]] = []
    for j in range(n_th):
        jn = (j + 1) % n_th
        faces.append([0, 1 + jn, 1 + j])
    for i in range(n_rings - 1):
        b0 = 1 + i * n_th
        b1 = 1 + (i + 1) * n_th
        for j in range(n_th):
            jn = (j + 1) % n_th
            faces.append([b0 + j, b0 + jn, b1 + jn])
            faces.append([b0 + j, b1 + jn, b1 + j])
    b_last = 1 + (n_rings - 1) * n_th
    for j in range(n_th):
        jn = (j + 1) % n_th
        faces.append([b_last + j, b_last + jn, tail_idx])

    v_arr, f_arr = _orient_closed_mesh(np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64))
    return make_manifold(v_arr, f_arr, "concorde_v2_fuselage")


# ---------------------------------------------------------------------------
# Solid 2: Watertight Symmetric C-Infinity Gothic Main Wing (-5 deg Outboard Anhedral)
# ---------------------------------------------------------------------------
def build_wing_manifold(
    d: ConcordeDesign19D,
    pf: dict[str, Any],
    n_chord: int = 45,
    n_span_half: int = 37,
    te_gap: float = 0.0,
) -> Manifold:
    b_half = float(pf["half_span_m"])
    y_body = float(pf["y_body_m"])

    # Dense smooth cosine-clustered half-span grid (captures concave inner strake & convex Gothic tip crisply!)
    s = np.linspace(0.0, 1.0, n_span_half)
    eta_pos = 0.5 * (1.0 - np.cos(math.pi * s))
    y_pos = eta_pos * b_half
    y_full = np.concatenate([-y_pos[:0:-1], y_pos])
    y_abs = np.abs(y_full)
    eta = y_abs / b_half

    x_le = np.interp(y_abs, pf["ys"], pf["x_le_s"])
    x_te = np.interp(y_abs, pf["ys"], pf["x_te_s"])
    z_le = np.interp(y_abs, pf["ys"], pf["z_le_s"])
    chord = x_te - x_le

    # Root incidence +0.8 deg + smooth monotonic washout twist_washout_deg
    twist_deg = 0.8 + float(d.twist_washout_deg) * np.clip((y_abs - y_body) / max(b_half - y_body, 1e-6), 0.0, 1.0)
    twist_rad = np.radians(twist_deg)

    xi = chord_stations(n_chord)
    n_sec = len(y_full)
    ring_pts = (2 * n_chord - 2) if te_gap <= 1e-9 else (2 * n_chord - 1)
    rings = np.empty((n_sec, ring_pts, 3), dtype=np.float64)

    for i in range(n_sec):
        e_i = float(eta[i])
        tc_i = float(d.tc_root) * (1.0 - (1.0 - float(d.tc_tip_ratio)) * e_i)
        w_out = float(np.clip((e_i - 0.25) / 0.55, 0.0, 1.0))
        cam_i = (1.0 - w_out) * float(d.cst_camber_in) + w_out * float(d.cst_camber_out)
        c_i = float(chord[i])
        # Structural wingtip thickness floor >= 0.040 m (4 cm) prevents ultra-thin Gothic tip piercing in Gmsh
        tc_mesh_i = max(tc_i, 0.040 / max(c_i, 0.5))
        cst_i = _make_cst_section(tc_mesh_i, cam_i, float(d.cst_thick_pos), te_gap=te_gap)
        zu, zl = cst_i.ordinates(xi)

        if te_gap <= 1e-9:
            sx = np.concatenate([xi, xi[-2:0:-1]])
            sz = np.concatenate([zu, zl[-2:0:-1]])
        else:
            sx = np.concatenate([xi, xi[:0:-1]])
            sz = np.concatenate([zu, zl[:0:-1]])

        ca = math.cos(float(twist_rad[i]))
        sa = math.sin(float(twist_rad[i]))
        dx = (sx - 0.25) * c_i
        dz = sz * c_i
        px = float(x_le[i]) + 0.25 * c_i
        pz = float(z_le[i])
        rings[i, :, 0] = px + dx * ca + dz * sa
        rings[i, :, 1] = float(y_full[i])
        rings[i, :, 2] = pz - dx * sa + dz * ca

    verts_list = [rings.reshape(-1, 3)]
    faces: list[list[int]] = []
    for i in range(n_sec - 1):
        b0 = i * ring_pts
        b1 = (i + 1) * ring_pts
        for j in range(ring_pts):
            jn = (j + 1) % ring_pts
            faces.append([b0 + j, b1 + j, b1 + jn])
            faces.append([b0 + j, b1 + jn, b0 + jn])

    left_c = np.mean(rings[0], axis=0, keepdims=True)
    right_c = np.mean(rings[-1], axis=0, keepdims=True)
    left_idx = n_sec * ring_pts
    right_idx = left_idx + 1
    verts_list.extend([left_c, right_c])
    for j in range(ring_pts):
        jn = (j + 1) % ring_pts
        faces.append([left_idx, j, jn])
        b_r = (n_sec - 1) * ring_pts
        faces.append([right_idx, b_r + jn, b_r + j])

    v_arr = np.vstack(verts_list)
    v_arr, f_arr = _orient_closed_mesh(v_arr, np.asarray(faces, dtype=np.int64))
    return make_manifold(v_arr, f_arr, "concorde_v2_main_wing")


# ---------------------------------------------------------------------------
# Solid 3: Watertight Concorde Single Swept Vertical Fin (Concorde.py Aligned!)
# ---------------------------------------------------------------------------
def build_vtail_manifold(
    d: ConcordeDesign19D,
    pf: dict[str, Any],
    n_chord: int = 33,
    n_span: int = 15,
    te_gap: float = 0.0,
) -> Manifold:
    """Build authentic Concorde single fin with dorsal root fillet seated deeply in aft fuselage."""
    h_exp = float(pf["h_vtail_m"])
    c_r = float(pf["c_v_root_m"])
    c_m = float(pf["c_v_mid_m"])
    c_t = float(pf["c_v_tip_m"])
    x_le_r = float(pf["x_v_le_root_m"])
    x_te_r = float(pf["x_v_te_root_m"])
    sw_v = float(d.vtail_sweep_deg)

    # Embed root 0.65 m inside the upswept aft fuselage spine for guaranteed deep boolean union
    _, rz_aft, zcl_aft = fuselage_section_profiles(np.array([x_le_r + 0.5 * c_r]), d)
    z_spine = float(zcl_aft[0] + rz_aft[0])
    z_root = max(0.25, z_spine - 0.65)
    z_top = z_spine + h_exp

    # Construct smooth 2-segment Concorde fin (steep dorsal fillet -> main swept fin -> tip)
    zs = np.linspace(z_root, z_top, n_span)
    u = (zs - z_root) / max(z_top - z_root, 1e-6)
    # Smooth Concorde fin trailing edge leans slightly aft (~22 deg) from x_te_r=56.50 m
    x_tes = x_te_r + np.maximum(0.0, zs - z_spine) * math.tan(math.radians(22.0))
    # Ensure tip TE stays forward of tailcone apex (61.66 m)
    max_te = float(np.max(x_tes))
    if max_te > L_FUSE_FIXED - 0.35:
        x_tes = x_te_r + (x_tes - x_te_r) * ((L_FUSE_FIXED - 0.35 - x_te_r) / max(max_te - x_te_r, 1e-6))

    # Leading edge follows dorsal transition (first 32%) then sweeps at vtail_sweep_deg
    # Smooth C1 leading edge blend from (z_root, x_le_r) through sweep sw_v to tip chord c_t
    x_le_tip = float(x_tes[-1]) - c_t
    # Main straight swept LE extrapolated down from tip at angle sw_v:
    x_le_straight = x_le_tip - (z_top - zs) * math.tan(math.radians(sw_v))
    # Smooth dorsal fillet pulls root LE forward to x_le_r smoothly over lower 35% of fin
    w_dorsal = np.exp(-((u / 0.28) ** 2))
    x_les = x_le_straight + (x_le_r - x_le_straight[0]) * w_dorsal
    chords = np.maximum(c_t * 0.85, x_tes - x_les)

    xi = chord_stations(n_chord)
    cst_v = _make_cst_section(tc=0.042, camber=0.0, thick_pos=0.50, te_gap=te_gap)
    yu, yl = cst_v.ordinates(xi)
    if te_gap <= 1e-9:
        sx = np.concatenate([xi, xi[-2:0:-1]])
        sy = np.concatenate([yu, yl[-2:0:-1]])
    else:
        sx = np.concatenate([xi, xi[:0:-1]])
        sy = np.concatenate([yu, yl[:0:-1]])

    ring_pts = len(sx)
    rings = np.empty((n_span, ring_pts, 3), dtype=np.float64)
    for i in range(n_span):
        c_i = float(chords[i])
        rings[i, :, 0] = float(x_les[i]) + sx * c_i
        rings[i, :, 1] = sy * c_i
        rings[i, :, 2] = float(zs[i])

    verts_list = [rings.reshape(-1, 3)]
    faces: list[list[int]] = []
    for i in range(n_span - 1):
        b0 = i * ring_pts
        b1 = (i + 1) * ring_pts
        for j in range(ring_pts):
            jn = (j + 1) % ring_pts
            faces.append([b0 + j, b1 + j, b1 + jn])
            faces.append([b0 + j, b1 + jn, b0 + jn])

    bot_c = np.mean(rings[0], axis=0, keepdims=True)
    top_c = np.mean(rings[-1], axis=0, keepdims=True)
    bot_idx = n_span * ring_pts
    top_idx = bot_idx + 1
    verts_list.extend([bot_c, top_c])
    for j in range(ring_pts):
        jn = (j + 1) % ring_pts
        faces.append([bot_idx, j, jn])
        b_t = (n_span - 1) * ring_pts
        faces.append([top_idx, b_t + jn, b_t + j])

    v_arr = np.vstack(verts_list)
    v_arr, f_arr = _orient_closed_mesh(v_arr, np.asarray(faces, dtype=np.int64))
    return make_manifold(v_arr, f_arr, "concorde_v2_vertical_tail")


# ---------------------------------------------------------------------------
# Full Unioned Manifold + Exact Y >= 0 Watertight Half-Model STL Builder
# ---------------------------------------------------------------------------
def build_concorde_v2_full_manifold(
    design: ConcordeDesign19D | None = None,
    n_chord: int = 45,
    n_span_half: int = 37,
    te_gap: float = 0.0,
) -> tuple[Manifold, dict[str, Any], dict[str, Any]]:
    """Boolean-union fuselage + Gothic wing + single fin -> closed genus-0 watertight manifold."""
    t0 = time.perf_counter()
    d = design if design is not None else ConcordeDesign19D()
    pf = compute_concorde_v2_planform(d)

    m_fuse = build_fuselage_manifold(d, n_ax=max(65, n_chord + 20), n_th=36)
    m_wing = build_wing_manifold(d, pf, n_chord=n_chord, n_span_half=n_span_half, te_gap=te_gap)
    m_vtail = build_vtail_manifold(d, pf, n_chord=max(25, n_chord - 10), n_span=15, te_gap=te_gap)

    ov_wing = float((m_fuse ^ m_wing).volume())
    ov_vtail = float((m_fuse ^ m_vtail).volume())
    if ov_wing <= 0.1 or ov_vtail <= 0.05:
        raise RuntimeError(f"Insufficient solid overlap: wing={ov_wing:.3f} m3, vtail={ov_vtail:.3f} m3")

    full = Manifold.batch_boolean([m_fuse, m_wing, m_vtail], OpType.Add)
    if full.status() != Error.NoError or len(full.decompose()) != 1 or full.genus() != 0:
        raise RuntimeError(
            f"Full Concorde v2 union failed: status={full.status()}, comps={len(full.decompose())}, genus={full.genus()}"
        )
    meta = dict(
        full_volume_m3=round(float(full.volume()), 3),
        full_surface_area_m2=round(float(full.surface_area()), 3),
        overlap_wing_m3=round(ov_wing, 3),
        overlap_vtail_m3=round(ov_vtail, 3),
        elapsed_s=round(time.perf_counter() - t0, 3),
    )
    return full, pf, meta


def build_concorde_v2_watertight_half_stl(
    out_dir: Path,
    design: ConcordeDesign19D | None = None,
    n_chord: int = 45,
    n_span_half: int = 37,
    te_gap: float = 0.0,
    simplify_tol_m: float = 0.0,
    export_full_stl: bool = True,
) -> tuple[Path, dict[str, Any]]:
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    d = design if design is not None else ConcordeDesign19D()
    full, pf, fmeta = build_concorde_v2_full_manifold(d, n_chord=n_chord, n_span_half=n_span_half, te_gap=te_gap)
    if simplify_tol_m > 0.0:
        full = full.simplify(simplify_tol_m)

    clip_box = make_box_manifold(-10.0, L_FUSE_FIXED + 30.0, 0.0, float(pf["half_span_m"]) + 20.0, -20.0, 30.0)
    half = full ^ clip_box
    if half.status() != Error.NoError or len(half.decompose()) != 1 or half.genus() != 0:
        raise RuntimeError(
            f"Half cut failed: status={half.status()}, comps={len(half.decompose())}, genus={half.genus()}"
        )

    half_m = half.to_mesh64()
    hv = np.array(half_m.vert_properties[:, :3], dtype=np.float64, copy=True)
    hf = np.array(half_m.tri_verts, dtype=np.int64, copy=True)
    hv[np.abs(hv[:, 1]) < 1e-7, 1] = 0.0

    tri_y = hv[hf, 1]
    on_sym = np.all(tri_y <= 1e-7, axis=1)
    ext_f = hf[~on_sym]
    used_ext, inv_ext = np.unique(ext_f, return_inverse=True)
    ext_v = hv[used_ext]
    ext_f = inv_ext.reshape(-1, 3)

    edges = np.sort(ext_f[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    u_edges, counts = np.unique(edges, axis=0, return_counts=True)
    bnd_edges = u_edges[counts == 1]
    nonman = int(np.sum(counts > 2))
    max_bnd_y = float(np.max(np.abs(ext_v[bnd_edges, 1]))) if len(bnd_edges) else -1.0
    if nonman != 0 or max_bnd_y > 1e-6 or len(bnd_edges) == 0:
        raise RuntimeError(
            f"Invalid Concorde v2 half-skin boundary: nonman={nonman}, n_bnd={len(bnd_edges)}, max_bnd_y={max_bnd_y}"
        )

    if export_full_stl:
        full_m = full.to_mesh64()
        write_binary_stl(
            out_dir / "concorde_v2_full_unioned.stl",
            np.asarray(full_m.vert_properties[:, :3]),
            np.asarray(full_m.tri_verts, dtype=np.int64),
        )
    half_skin_stl = out_dir / "concorde_v2_half_skin.stl"
    write_binary_stl(half_skin_stl, ext_v, ext_f)

    info = dict(
        geom_key=d.geom_key(),
        full_volume_m3=fmeta["full_volume_m3"],
        full_surface_area_m2=fmeta["full_surface_area_m2"],
        half_volume_m3=round(float(half.volume()), 3),
        half_skin_vertices=int(len(ext_v)),
        half_skin_triangles=int(len(ext_f)),
        sym_boundary_edges=int(len(bnd_edges)),
        max_sym_boundary_y_m=max_bnd_y,
        overlap_wing_m3=fmeta["overlap_wing_m3"],
        overlap_vtail_m3=fmeta["overlap_vtail_m3"],
        elapsed_s=round(time.perf_counter() - t0, 3),
    )
    return half_skin_stl, info


# ---------------------------------------------------------------------------
# Gmsh Half-Domain Volume Mesher (Serialized on Windows, LE/Tip Refined)
# ---------------------------------------------------------------------------
def mesh_concorde_v2_half_domain_gmsh(
    half_skin_stl: Path,
    out_dir: Path,
    pf: dict[str, Any],
    gmsh_exe: Path | None = None,
    lc_airframe: float = 0.36,
    lc_far: float = 40.0,
    threads: int = 4,
    classify_angle_deg: float = 35.0,
    alg_2d: int = 6,
    alg_3d: int = 10,
    angle_tol_facet_overlap: float | None = None,
    timeout_s: int = 90,
) -> tuple[Path, dict[str, Any]]:
    gmsh_path = gmsh_exe if gmsh_exe is not None else resolve_gmsh_executable()
    atol_line = (
        f"Mesh.AngleToleranceFacetOverlap = {angle_tol_facet_overlap:g};\n"
        if angle_tol_facet_overlap is not None
        else ""
    )
    lc_tip = max(0.14, lc_airframe * 0.58)
    x_tip_min = max(0.0, float(pf["x_le_eta0945_m"]) - 4.0)
    x_tip_max = float(pf["x_te_tip_m"]) + 2.0
    y_tip_min = max(0.5, 0.78 * float(pf["half_span_m"]))
    y_tip_max = float(pf["half_span_m"]) + 1.2

    geo_text = f"""
General.Terminal = 1;
General.NumThreads = {threads};
Merge "{half_skin_stl.name}";

ClassifySurfaces{{{classify_angle_deg:g} * Pi / 180, 1, 1, 180 * Pi / 180}};
CreateGeometry;

af_surfs() = Surface{{:}};
sym_curves() = CombinedBoundary{{ Surface{{af_surfs()}}; }};

lc_far = {lc_far};
p1 = newp; Point(p1) = {{-130,   0, -140, lc_far}};
p2 = newp; Point(p2) = {{ 260,   0, -140, lc_far}};
p3 = newp; Point(p3) = {{ 260,   0,  140, lc_far}};
p4 = newp; Point(p4) = {{-130,   0,  140, lc_far}};
p5 = newp; Point(p5) = {{-130, 150, -140, lc_far}};
p6 = newp; Point(p6) = {{ 260, 150, -140, lc_far}};
p7 = newp; Point(p7) = {{ 260, 150,  140, lc_far}};
p8 = newp; Point(p8) = {{-130, 150,  140, lc_far}};

l1 = newl; Line(l1) = {{p1, p2}};
l2 = newl; Line(l2) = {{p2, p3}};
l3 = newl; Line(l3) = {{p3, p4}};
l4 = newl; Line(l4) = {{p4, p1}};
l5 = newl; Line(l5) = {{p5, p6}};
l6 = newl; Line(l6) = {{p6, p7}};
l7 = newl; Line(l7) = {{p7, p8}};
l8 = newl; Line(l8) = {{p8, p5}};
l9 = newl; Line(l9) = {{p1, p5}};
l10 = newl; Line(l10) = {{p2, p6}};
l11 = newl; Line(l11) = {{p3, p7}};
l12 = newl; Line(l12) = {{p4, p8}};

ll_sym_far = newll; Curve Loop(ll_sym_far) = {{l1, l2, l3, l4}};
ll_sym_body = newll; Curve Loop(ll_sym_body) = {{sym_curves()}};
s_sym = news; Plane Surface(s_sym) = {{ll_sym_far, ll_sym_body}};

ll_f1 = newll; Curve Loop(ll_f1) = {{l5, l6, l7, l8}};     s_f1 = news; Plane Surface(s_f1) = {{ll_f1}};
ll_f2 = newll; Curve Loop(ll_f2) = {{l1, l10, -l5, -l9}};  s_f2 = news; Plane Surface(s_f2) = {{ll_f2}};
ll_f3 = newll; Curve Loop(ll_f3) = {{l2, l11, -l6, -l10}}; s_f3 = news; Plane Surface(s_f3) = {{ll_f3}};
ll_f4 = newll; Curve Loop(ll_f4) = {{l3, l12, -l7, -l11}}; s_f4 = news; Plane Surface(s_f4) = {{ll_f4}};
ll_f5 = newll; Curve Loop(ll_f5) = {{l4, l9, -l8, -l12}};  s_f5 = news; Plane Surface(s_f5) = {{ll_f5}};

sl = newsl; Surface Loop(sl) = {{s_f1, s_f2, s_f3, s_f4, s_f5, s_sym, af_surfs()}};
v_fluid = newv; Volume(v_fluid) = {{sl}};

Physical Surface("airframe") = {{af_surfs()}};
Physical Surface("symmetry") = {{s_sym}};
Physical Surface("farfield") = {{s_f1, s_f2, s_f3, s_f4, s_f5}};
Physical Volume("fluid") = {{v_fluid}};

Mesh.MeshSizeExtendFromBoundary = 0;
Mesh.MeshSizeFromPoints = 0;
Mesh.MeshSizeFromCurvature = 0;
Mesh.MeshSizeMin = {min(0.12, lc_tip * 0.75):.3f};
Mesh.MeshSizeMax = {lc_far};
{atol_line}
Field[1] = Distance;
Field[1].SurfacesList = {{af_surfs()}};

Field[2] = Threshold;
Field[2].InField = 1;
Field[2].SizeMin = {lc_airframe:.4f};
Field[2].SizeMax = {lc_far};
Field[2].DistMin = 0.25;
Field[2].DistMax = 95.0;

Field[3] = Box;
Field[3].VIn = {lc_tip:.4f};
Field[3].VOut = {lc_far};
Field[3].XMin = {x_tip_min:.2f};
Field[3].XMax = {x_tip_max:.2f};
Field[3].YMin = {y_tip_min:.2f};
Field[3].YMax = {y_tip_max:.2f};
Field[3].ZMin = -3.0;
Field[3].ZMax = 2.0;
Field[3].Thickness = 3.0;

Field[4] = Min;
Field[4].FieldsList = {{2, 3}};
Background Field = 4;

Mesh.Algorithm = {alg_2d};
Mesh.Algorithm3D = {alg_3d};
Mesh.Optimize = 1;
Mesh.OptimizeNetgen = 1;
""".strip() + "\n"

    geo_path = out_dir / "half_domain.geo"
    su2_path = out_dir / "fluid.su2"
    if su2_path.exists():
        su2_path.unlink()
    geo_path.write_text(geo_text, encoding="ascii")

    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    with _GMSH_PROC_LOCK:
        t0 = time.perf_counter()
        with (out_dir / "gmsh.log").open("w", encoding="utf-8") as logf:
            proc = subprocess.run(
                [str(gmsh_path), str(geo_path.name), "-3", "-format", "su2", "-o", str(su2_path.name)],
                cwd=out_dir, stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT, timeout=timeout_s, **kwargs,
            )
    if proc.returncode != 0 or not su2_path.is_file():
        tail = (out_dir / "gmsh.log").read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
        raise RuntimeError(f"Gmsh failed (rc={proc.returncode}):\n" + "\n".join(tail))

    v_stats = verify_su2_mesh(su2_path)
    v_stats["elapsed_s"] = round(time.perf_counter() - t0, 2)
    if v_stats["zero_vol_tets"] > 0 or v_stats["volume_tets"] == 0 or v_stats["mixed_sign"]:
        raise RuntimeError(f"Invalid SU2 mesh: {v_stats}")
    return su2_path, v_stats


CONCORDE_V2_GMSH_LADDER: tuple[tuple[int, int, float, float, int, int, float, float | None, int | None], ...] = (
    (45, 37, 1.00, 35.0, 1,  1, 0.0,    0.001,  1),
    (35, 29, 1.00, 35.0, 1,  1, 0.0,    0.001,  1),
    (39, 31, 1.00, 30.0, 6,  1, 0.0,    0.001,  1),
    (45, 37, 1.00, 30.0, 6,  1, 0.0,    0.001,  None),
    (45, 37, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (39, 31, 1.00, 40.0, 1,  1, 0.0,    0.001,  1),
    (53, 41, 1.00, 30.0, 1,  1, 0.0,    0.001,  1),
    (45, 37, 0.96, 30.0, 1,  1, 0.0,    0.001,  1),
    (39, 31, 1.04, 30.0, 6,  1, 0.0,    0.001,  1),
    (41, 33, 1.00, 35.0, 6,  1, 0.0005, 0.001,  1),
    (37, 29, 1.00, 40.0, 1,  1, 0.0008, 0.001,  1),
    (41, 33, 1.00, 40.0, 1,  1, 0.0015, 0.001,  1),
    (37, 29, 1.00, 45.0, 1,  1, 0.0020, 0.001,  1),
    (33, 25, 1.04, 45.0, 1,  1, 0.0025, 0.001,  1),
)


def build_and_mesh_concorde_v2_robust(
    out_dir: Path,
    design: ConcordeDesign19D | None = None,
    gmsh_exe: Path | None = None,
    lc_airframe: float = 0.36,
    lc_far: float = 40.0,
    threads: int = 4,
    export_full_stl: bool = False,
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    d = design if design is not None else ConcordeDesign19D()
    pf = compute_concorde_v2_planform(d)
    gmsh_path = gmsh_exe if gmsh_exe is not None else resolve_gmsh_executable()
    stl_cache: dict[tuple[int, int, float], tuple[Path, dict[str, Any]]] = {}
    last_exc: Exception | None = None
    total_bool_s = 0.0
    total_gmsh_s = 0.0

    for tier, (nc, ns, lc_scale, ang, a2, a3, te_g, atol, th_ov) in enumerate(CONCORDE_V2_GMSH_LADDER):
        key = (nc, ns, te_g)
        if key not in stl_cache:
            stl_dir = out_dir / f"_stl_{nc}_{ns}_{int(round(te_g * 10000))}"
            try:
                stl_p, b_info = build_concorde_v2_watertight_half_stl(
                    stl_dir, design=d, n_chord=nc, n_span_half=ns, te_gap=te_g,
                    simplify_tol_m=0.0, export_full_stl=export_full_stl,
                )
                total_bool_s += float(b_info["elapsed_s"])
                stl_cache[key] = (stl_p, b_info)
            except Exception as exc:
                last_exc = exc
                continue
        stl_p, b_info = stl_cache[key]
        target_stl = out_dir / "concorde_v2_half_skin.stl"
        shutil.copy2(stl_p, target_stl)
        if export_full_stl and (stl_p.parent / "concorde_v2_full_unioned.stl").exists():
            shutil.copy2(stl_p.parent / "concorde_v2_full_unioned.stl", out_dir / "concorde_v2_full_unioned.stl")
        t_g = time.perf_counter()
        try:
            su2_p, m_info = mesh_concorde_v2_half_domain_gmsh(
                target_stl, out_dir, pf=pf, gmsh_exe=gmsh_path,
                lc_airframe=lc_airframe * lc_scale, lc_far=lc_far,
                threads=(th_ov if th_ov is not None else threads),
                classify_angle_deg=ang, alg_2d=a2, alg_3d=a3,
                angle_tol_facet_overlap=atol, timeout_s=60,
            )
            total_gmsh_s += float(m_info["elapsed_s"])
            b_out = dict(b_info, elapsed_s=round(total_bool_s, 3), n_chord=nc, n_span_half=ns, te_gap=te_g)
            m_out = dict(
                m_info, elapsed_s=round(total_gmsh_s, 3), mesh_tier=tier,
                lc_effective_m=round(lc_airframe * lc_scale, 4),
                classify_angle_deg=ang, alg_2d=a2, alg_3d=a3,
            )
            for sub in out_dir.glob("_stl_*"):
                shutil.rmtree(sub, ignore_errors=True)
            return su2_p, b_out, m_out
        except Exception as exc:
            total_gmsh_s += round(time.perf_counter() - t_g, 2)
            last_exc = exc
            continue

    raise RuntimeError(f"All {len(CONCORDE_V2_GMSH_LADDER)} Concorde v2 Gmsh tiers failed; last error: {last_exc}")


if __name__ == "__main__":
    base = ConcordeDesign19D()
    pf = compute_concorde_v2_planform(base)
    print(
        f"C_TRUE_000 (19D Equal-Area): b/2={pf['half_span_m']:.4f} m, S_ref={pf['S_ref_full_m2']:.4f} m^2 (tgt 358.25), "
        f"AR={pf['AR']:.4f} (tgt 1.83), MAC={pf['mac_m']:.2f} m (tgt 18.4), xLE(0.48)={pf['x_le_eta048_m']:.2f} m, "
        f"xTE(1.0)={pf['x_te_tip_m']:.2f} m, lam=[{pf['lam_le_min_deg']:.1f},{pf['lam_le_max_deg']:.1f}] deg, "
        f"tc_tip={pf['tc_tip']:.4f}, S_v={pf['S_vtail_m2']:.2f} m^2, usable_fuel={pf['usable_fuel_kg']/1000:.2f} t"
    )
