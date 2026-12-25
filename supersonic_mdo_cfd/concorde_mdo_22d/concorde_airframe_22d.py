# -*- coding: utf-8 -*-
"""Concorde-Derived 22D Supersonic Airframe Generator & Watertight Half-Model Mesher (Issue #36 v1.1).

Design space: 20D watertight airframe geometry + 2D explicit variable-cycle propulsion:
  - Area-ruled fuselage (4D): x1..x4 (L_fuse_m, D_fuse_m, f_nose, k_area_waist)
  - 3-segment ogival S-shaped main wing (9D): x5..x13
  - Segmented 5th-order CST airfoil & camber/twist (6D): x14..x19
  - Single swept vertical fin (1D): x20 (S_vtail_ratio)
  - Explicit variable-cycle propulsion (2D): x21..x22 (TW_sl_reheat, BPR_cycle)

Anchor baseline C_BASE_000 calibrated to production Concorde:
  L_f=61.66 m, D_f=2.88 m, b/2=12.80 m, S_ref~358.25 m^2, AR~1.83, t/c=3.0%,
  TW_sl=0.373, BPR=0.10, MTOW~185.1 t, OEW~78.7 t, usable_fuel~95.7 t.

Strictly read-only reuse of ma25_mvp/wing_cst.py and broad_speed_v52/half_model_mesh.py helpers.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

_GMSH_PROC_LOCK = threading.Lock()

import numpy as np
from manifold3d import Error, Manifold, Mesh64, OpType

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
# 22D Concorde Continuous Design Space (Issue #36 v1.1 Section 3.1)
# Tuple: (name, lower, upper, baseline)
# ---------------------------------------------------------------------------
VAR_SPECS: tuple[tuple[str, float, float, float], ...] = (
    # Area-ruled fuselage (4D)
    ("L_fuse_m",          52.0,   74.0,   61.66),   # x1
    ("D_fuse_m",          2.60,   3.85,   2.88),    # x2
    ("f_nose",            0.16,   0.30,   0.21),    # x3
    ("k_area_waist",      0.00,   0.28,   0.08),    # x4
    # 3-segment S-shaped ogival main wing planform (9D)
    ("x_root_frac",       0.16,   0.30,   0.227),   # x5
    ("half_span_m",       10.5,   18.5,   12.80),   # x6
    ("c_root_frac",       0.40,   0.62,   0.548),   # x7
    ("sweep_in_deg",      66.0,   80.0,   74.0),    # x8
    ("sweep_mid_deg",     42.0,   66.0,   54.0),    # x9
    ("sweep_tip_deg",     50.0,   75.0,   68.0),    # x10
    ("eta_kink1",         0.28,   0.56,   0.48),    # x11
    ("c_kink1_ratio",     0.30,   0.56,   0.408),   # x12
    ("te_sweep_deg",     -10.0,  +12.0,   +2.0),    # x13
    # Segmented CST airfoil & camber/twist (6D)
    ("tc_root",           0.022,  0.048,  0.030),   # x14
    ("tc_tip_ratio",      0.55,   0.90,   0.72),    # x15
    ("cst_camber_in",    -0.010, +0.030,  0.006),   # x16
    ("cst_camber_out",   -0.015, +0.035,  0.012),   # x17
    ("cst_thick_pos",     0.35,   0.60,   0.48),    # x18
    ("twist_washout_deg", -5.0,   +1.0,  -3.0),     # x19
    # Single swept vertical tail (1D)
    ("S_vtail_ratio",     0.075,  0.135,  0.095),   # x20
    # Explicit variable-cycle propulsion (2D)
    ("TW_sl_reheat",      0.30,   0.48,   0.373),   # x21
    ("BPR_cycle",         0.05,   1.20,   0.10),    # x22
)

VAR_NAMES = tuple(s[0] for s in VAR_SPECS)
GEOM_VAR_NAMES = VAR_NAMES[:20]
PROP_VAR_NAMES = VAR_NAMES[20:]
BOUNDS_22D = np.array([[s[1], s[2]] for s in VAR_SPECS], dtype=np.float64)
BASELINE_22D = np.array([s[3] for s in VAR_SPECS], dtype=np.float64)


@dataclass(frozen=True)
class ConcordeDesign22D:
    L_fuse_m: float = 61.66
    D_fuse_m: float = 2.88
    f_nose: float = 0.21
    k_area_waist: float = 0.08
    x_root_frac: float = 0.227
    half_span_m: float = 12.80
    c_root_frac: float = 0.548
    sweep_in_deg: float = 74.0
    sweep_mid_deg: float = 54.0
    sweep_tip_deg: float = 68.0
    eta_kink1: float = 0.48
    c_kink1_ratio: float = 0.408
    te_sweep_deg: float = 2.0
    tc_root: float = 0.030
    tc_tip_ratio: float = 0.72
    cst_camber_in: float = 0.006
    cst_camber_out: float = 0.012
    cst_thick_pos: float = 0.48
    twist_washout_deg: float = -3.0
    S_vtail_ratio: float = 0.095
    TW_sl_reheat: float = 0.373
    BPR_cycle: float = 0.10

    @classmethod
    def from_vector(cls, x: np.ndarray | list[float]) -> "ConcordeDesign22D":
        arr = [float(v) for v in x]
        if len(arr) != 22:
            raise ValueError(f"Expected 22 variables, got {len(arr)}")
        return cls(**{name: val for name, val in zip(VAR_NAMES, arr)})

    @classmethod
    def from_unit(cls, u: np.ndarray | list[float]) -> "ConcordeDesign22D":
        u_arr = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
        x = BOUNDS_22D[:, 0] + u_arr * (BOUNDS_22D[:, 1] - BOUNDS_22D[:, 0])
        return cls.from_vector(x)

    def to_vector(self) -> np.ndarray:
        return np.array([getattr(self, k) for k in VAR_NAMES], dtype=np.float64)

    def to_unit(self) -> np.ndarray:
        x = self.to_vector()
        return (x - BOUNDS_22D[:, 0]) / (BOUNDS_22D[:, 1] - BOUNDS_22D[:, 0])

    def to_dict(self) -> dict[str, float]:
        return {k: float(getattr(self, k)) for k in VAR_NAMES}

    def geom_key(self) -> str:
        """Content-addressed 20D geometry hash (independent of 2D propulsion x21/x22)."""
        gvec = self.to_vector()[:20]
        sig = "concorde_20d_geom_v1|" + ",".join(f"{v:.7f}" for v in gvec)
        return sha256(sig.encode("utf-8")).hexdigest()[:20]

    def full_key(self) -> str:
        """Content-addressed 22D full design hash."""
        vec = self.to_vector()
        sig = "concorde_22d_full_v1|" + ",".join(f"{v:.7f}" for v in vec)
        return sha256(sig.encode("utf-8")).hexdigest()[:20]


# ---------------------------------------------------------------------------
# Mesh & STL utilities
# ---------------------------------------------------------------------------
def write_binary_stl(path: Path, vertices: np.ndarray, faces: np.ndarray) -> None:
    """Write standard binary STL with outward normals."""
    import struct
    v = np.asarray(vertices, dtype=np.float32)
    f = np.asarray(faces, dtype=np.int64)
    tris = v[f]
    e1 = tris[:, 1] - tris[:, 0]
    e2 = tris[:, 2] - tris[:, 0]
    nrm = np.cross(e1, e2)
    lens = np.linalg.norm(nrm, axis=1, keepdims=True)
    nrm = np.divide(nrm, np.maximum(lens, 1e-12))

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
        fh.write(b"Concorde 22D Watertight Airframe STL".ljust(80, b" "))
        fh.write(struct.pack("<I", len(f)))
        fh.write(rec.tobytes())


def _orient_closed_mesh(vertices: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Ensure positive signed volume (outward normals)."""
    v = np.asarray(vertices, dtype=np.float64)
    f = np.asarray(faces, dtype=np.int64)
    v0, v1, v2 = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
    if signed_vol < 0.0:
        f = f[:, [0, 2, 1]]
    return v, f


# ---------------------------------------------------------------------------
# Analytic Planform & Geometry Metrics (fast < 0.01 s for L0 gate & physics)
# ---------------------------------------------------------------------------
def compute_concorde_planform(d: ConcordeDesign22D) -> dict[str, Any]:
    """Decode 22D vector into exact Concorde ogival 3-segment wing, fuselage, and fin geometry."""
    Lf = float(d.L_fuse_m)
    Df = float(d.D_fuse_m)
    Rf = 0.5 * Df
    b_half = float(d.half_span_m)
    x_root = float(d.x_root_frac) * Lf
    c_root = float(d.c_root_frac) * Lf

    # Fuselage half-width reference & ogival planform stations (LE sweeps cleanly from centerline apex y=0)
    y_body = min(0.42 * Df, 0.16 * b_half)
    y_kink1 = max(y_body + 1.2, float(d.eta_kink1) * b_half)
    # Second kink sits 68% of the way from kink1 to tip -> classic Concorde S-curve shoulder & robust tip chord
    y_kink2 = y_kink1 + 0.68 * (b_half - y_kink1)

    # Leading edge stations via 3 sweep segments (steep strake -> mid wing -> S-tip)
    t_in = math.tan(math.radians(d.sweep_in_deg))
    t_mid = math.tan(math.radians(d.sweep_mid_deg))
    t_tip = math.tan(math.radians(d.sweep_tip_deg))
    t_te = math.tan(math.radians(d.te_sweep_deg))

    # Centerline apex at y=0 (x_root); inner ogive sweeps from y=0 -> y_kink1 -> y_kink2 -> b_half
    x_le_body = x_root
    x_le_k1 = x_le_body + (y_kink1 - y_body) * t_in
    x_le_k2 = x_le_k1 + (y_kink2 - y_kink1) * t_mid
    x_le_tip = x_le_k2 + (b_half - y_kink2) * t_tip

    # Trailing edge & chords
    x_te_root = x_root + c_root
    c_k1 = float(d.c_kink1_ratio) * c_root
    x_te_k1 = x_le_k1 + c_k1
    # Outboard trailing edge follows te_sweep_deg from kink1 to tip
    x_te_k2 = x_te_k1 + (y_kink2 - y_kink1) * t_te
    x_te_tip = x_te_k2 + (b_half - y_kink2) * t_te
    c_k2 = x_te_k2 - x_le_k2
    c_tip = x_te_tip - x_le_tip

    # Sample smooth ogival spanwise planform (y in [0, b_half]) for exact S_ref, MAC, x_mac
    n_int = 121
    ys = np.linspace(0.0, b_half, n_int)
    x_le_s = np.empty(n_int, dtype=np.float64)
    x_te_s = np.empty(n_int, dtype=np.float64)

    for idx, y in enumerate(ys):
        if y <= y_kink1:
            u = y / max(y_kink1, 1e-6)
            # Authentic Concorde concave ogival strake starting smoothly from centerline apex (y=0)
            # Strictly monotone f_og(0)=0, f_og(1)=1, f_og'(u) > 0 everywhere; hits S_ref ~ 358.3 m^2 & AR ~ 1.83
            f_og = 0.08 * u + 0.92 * (1.0 - (1.0 - u) ** 3.45)
            x_le_s[idx] = x_le_body + (x_le_k1 - x_le_body) * f_og
            s_te = u * u * (3.0 - 2.0 * u)
            x_te_s[idx] = x_te_root + (x_te_k1 - x_te_root) * s_te
        elif y <= y_kink2:
            u = (y - y_kink1) / max(y_kink2 - y_kink1, 1e-6)
            # Gentle convex transition toward outer S-tip
            h10 = u * (1.0 - u) ** 2
            h01 = u ** 2 * (3.0 - 2.0 * u)
            h11 = u ** 2 * (u - 1.0)
            f_mid = h01 + 0.85 * h10 + 1.15 * h11
            x_le_s[idx] = x_le_k1 + (x_le_k2 - x_le_k1) * f_mid
            x_te_s[idx] = x_te_k1 + (x_te_k2 - x_te_k1) * u
        else:
            u = (y - y_kink2) / max(b_half - y_kink2, 1e-6)
            # Ogival tip rounding (gentle aft sweep-back toward tip)
            f_tip = 0.72 * u + 0.28 * (u ** 1.65)
            x_le_s[idx] = x_le_k2 + (x_le_tip - x_le_k2) * f_tip
            x_te_s[idx] = x_te_k2 + (x_te_tip - x_te_k2) * u

    chords_s = x_te_s - x_le_s
    S_half = float(np.trapezoid(chords_s, ys))
    S_ref_full = 2.0 * S_half
    span_full = 2.0 * b_half
    AR = (span_full ** 2) / max(S_ref_full, 1e-6)
    mac_m = float(np.trapezoid(chords_s ** 2, ys) / max(S_half, 1e-6))
    x_le_mac = float(np.trapezoid(x_le_s * chords_s, ys) / max(S_half, 1e-6))
    x_qc_mac = x_le_mac + 0.25 * mac_m
    # Reference moment point near Concorde operational mid-CG (~52% MAC)
    x_ref_mom = x_le_mac + 0.52 * mac_m

    # Thickness distribution (t/c) and absolute tip thickness (anti-piercing check)
    tc_root = float(d.tc_root)
    tc_tip = tc_root * float(d.tc_tip_ratio)
    eta_s = ys / b_half
    tc_s = tc_root * (1.0 - (1.0 - float(d.tc_tip_ratio)) * eta_s)
    abs_thick_s = tc_s * chords_s
    abs_thick_tip_m = float(tc_tip * c_tip)

    # Wing internal structural box volume (available fuel tank inside wing, excluding fuselage carry-through)
    exp_mask = ys >= y_body
    # Cross-section area of supersonic CST airfoil ~ 0.64 * tc * c^2; usable tank box fraction ~ 0.54
    wing_vol_half = float(np.trapezoid(0.64 * tc_s[exp_mask] * (chords_s[exp_mask] ** 2), ys[exp_mask]))
    wing_vol_full = 2.0 * wing_vol_half

    # Fuselage area-rule radius profile & cabin / trim-tank volume
    x_f = np.linspace(0.0, Lf, 161)
    r_f = fuselage_radius_profile(x_f, d, x_le_k1, x_te_root)
    # Slight double-bubble aspect (height = 1.04 R, width = 0.96 R) -> area = pi * 0.9984 * R^2
    fuse_area_x = math.pi * 0.9984 * (r_f ** 2)
    fuse_vol_m3 = float(np.trapezoid(fuse_area_x, x_f))

    # Pressurized passenger cabin length: from nose end (f_nose * Lf) to aft pressure bulkhead (0.76 * Lf)
    x_cab0 = float(d.f_nose) * Lf + 2.5  # cockpit behind nose cone
    x_cab1 = 0.76 * Lf
    cab_mask = (x_f >= x_cab0) & (x_f <= x_cab1)
    cabin_len_m = max(0.0, x_cab1 - x_cab0)
    cabin_min_diam_m = float(2.0 * np.min(r_f[cab_mask])) if np.any(cab_mask) else 0.0
    # Usable interior cabin cross-section ~ 62% of outer shell (accounting for structure, insulation, floor)
    cabin_vol_m3 = float(0.62 * np.trapezoid(fuse_area_x[cab_mask], x_f[cab_mask])) if np.any(cab_mask) else 0.0

    # Usable fuel capacity (kg): wing main tanks + Concorde aft/forward fuselage trim tanks
    # Calibrated to Concorde C_BASE_000 usable fuel = 95,700 kg (Jet-A density 804 kg/m^3)
    wing_fuel_m3 = 0.67 * wing_vol_full
    fuse_trim_fuel_m3 = 0.220 * fuse_vol_m3
    usable_fuel_m3 = wing_fuel_m3 + fuse_trim_fuel_m3
    usable_fuel_kg = 804.0 * usable_fuel_m3

    # Single vertical tail geometry
    S_vtail = float(d.S_vtail_ratio) * S_ref_full
    # Aspect ratio of Concorde fin ~ 1.05, taper ~ 0.24, LE sweep ~ 61 deg
    ar_v = 1.05
    taper_v = 0.24
    h_vtail = math.sqrt(max(S_vtail * ar_v, 1.0))
    c_v_root = 2.0 * S_vtail / max(h_vtail * (1.0 + taper_v), 1e-6)
    c_v_tip = taper_v * c_v_root
    # Seat vertical tail cleanly ahead of tailcone tip (x_te_v <= 0.965 * Lf)
    x_v_te_root = min(0.955 * Lf, max(x_te_root + 2.5, 0.88 * Lf))
    x_v_le_root = max(0.55 * Lf, x_v_te_root - c_v_root)

    # Wetted area estimates (full aircraft)
    ds_f = np.sqrt(np.diff(x_f) ** 2 + np.diff(r_f) ** 2)
    r_mid = 0.5 * (r_f[:-1] + r_f[1:])
    wet_fuse = float(2.0 * math.pi * np.sum(r_mid * ds_f))
    wet_wing_full = 2.0 * (2.0 * float(np.trapezoid(chords_s[exp_mask] * (1.0 + 0.25 * tc_s[exp_mask]), ys[exp_mask])))
    wet_vtail = 2.02 * S_vtail
    est_full_wetted_area_m2 = wet_fuse + wet_wing_full + wet_vtail

    # Baseline zero-fuel CG calibrated to SU2 measured Concorde ogival delta aerodynamic center shift:
    # SU2 C_BASE_000: x_ac_low = 37.8% MAC, x_ac_cr = 52.5% MAC (+14.7% MAC aft shift).
    # Placing x_cg_zfw ~ 36.5% MAC yields SM_low ~ +3% (with -1.7% fwd trim) and SM_cr ~ +6.5%
    # (with +9.5% aft Concorde fuel transfer), while halving transfer to +4.5% pushes SM_cr -> +11.5% > 10%.
    x_cg_zfw_m = x_le_mac + 0.365 * mac_m + 0.08 * (0.5 * Lf - (x_le_mac + 0.40 * mac_m))

    return dict(
        L_fuse_m=Lf,
        D_fuse_m=Df,
        R_fuse_m=Rf,
        half_span_m=b_half,
        span_full_m=span_full,
        y_body_m=y_body,
        y_kink1_m=y_kink1,
        y_kink2_m=y_kink2,
        x_root_m=x_root,
        c_root_m=c_root,
        x_le_k1_m=x_le_k1,
        x_le_k2_m=x_le_k2,
        x_le_tip_m=x_le_tip,
        x_te_root_m=x_te_root,
        x_te_k1_m=x_te_k1,
        x_te_k2_m=x_te_k2,
        x_te_tip_m=x_te_tip,
        c_k1_m=c_k1,
        c_k2_m=c_k2,
        c_tip_m=c_tip,
        S_ref_full_m2=S_ref_full,
        S_ref_half_m2=S_half,
        AR=AR,
        mac_m=mac_m,
        x_le_mac_m=x_le_mac,
        x_qc_mac_m=x_qc_mac,
        x_ref_mom_m=x_ref_mom,
        x_cg_zfw_m=x_cg_zfw_m,
        tc_root=tc_root,
        tc_tip=tc_tip,
        abs_thick_tip_m=abs_thick_tip_m,
        min_chord_m=float(np.min(chords_s)),
        max_x_te_m=float(np.max(x_te_s)),
        wing_vol_full_m3=wing_vol_full,
        fuse_vol_m3=fuse_vol_m3,
        cabin_len_m=cabin_len_m,
        cabin_min_diam_m=cabin_min_diam_m,
        cabin_vol_m3=cabin_vol_m3,
        usable_fuel_m3=usable_fuel_m3,
        usable_fuel_kg=usable_fuel_kg,
        S_vtail_m2=S_vtail,
        h_vtail_m=h_vtail,
        c_v_root_m=c_v_root,
        c_v_tip_m=c_v_tip,
        x_v_le_root_m=x_v_le_root,
        x_v_te_root_m=x_v_te_root,
        est_full_wetted_area_m2=est_full_wetted_area_m2,
        ys=ys,
        x_le_s=x_le_s,
        x_te_s=x_te_s,
        chords_s=chords_s,
        tc_s=tc_s,
    )


def fuselage_radius_profile(
    x: np.ndarray,
    d: ConcordeDesign22D,
    x_waist_start: float | None = None,
    x_waist_end: float | None = None,
) -> np.ndarray:
    """Smooth Sears-Haack-inspired pointed nose + area-ruled cabin + sharp supersonic tailcone."""
    Lf = float(d.L_fuse_m)
    R0 = 0.5 * float(d.D_fuse_m)
    L_nose = float(d.f_nose) * Lf
    L_tail = 0.19 * Lf
    x_tail0 = Lf - L_tail

    x = np.asarray(x, dtype=np.float64)
    r = np.full_like(x, R0)

    # Pointed ogive supersonic nose (0 -> L_nose), C1 smooth into cylinder at L_nose
    m_n = x < L_nose
    if np.any(m_n):
        un = np.clip(x[m_n] / max(L_nose, 1e-6), 0.0, 1.0)
        # Concorde slender sharp nose: R ~ R0 * (1 - (1 - un)^1.85) with smooth tangent at un=1
        r[m_n] = R0 * np.power(np.sin(0.5 * math.pi * un), 0.82)

    # Conical-ogive tailcone (x_tail0 -> Lf), tapering smoothly to sharp point at Lf
    m_t = x > x_tail0
    if np.any(m_t):
        ut = np.clip((Lf - x[m_t]) / max(L_tail, 1e-6), 0.0, 1.0)
        r[m_t] = R0 * np.power(np.sin(0.5 * math.pi * ut), 0.85)

    # Smooth Whitcomb area-rule waisting centered over mid-wing peak cross-section
    if d.k_area_waist > 1e-6:
        xw_c = 0.52 * Lf if (x_waist_start is None or x_waist_end is None) else 0.5 * (x_waist_start + x_waist_end)
        xw_hw = 0.16 * Lf
        xi = np.clip((x - xw_c) / max(xw_hw, 1e-6), -1.0, 1.0)
        bump = 0.5 * (1.0 + np.cos(math.pi * xi))
        # Clamp waisting strictly inside cylinder section so nose/tail smoothness stays intact
        cyl_fade = np.clip((x - L_nose) / (0.04 * Lf), 0.0, 1.0) * np.clip((x_tail0 - x) / (0.04 * Lf), 0.0, 1.0)
        r = r * (1.0 - float(d.k_area_waist) * 0.45 * bump * cyl_fade)

    # Ensure finite zero endpoints at x=0 and x=Lf for clean watertight tip closing
    r = np.where((x <= 1e-9) | (x >= Lf - 1e-9), 0.0, np.maximum(r, 1e-4))
    return r


# ---------------------------------------------------------------------------
# Parametric Segmented CST Wing Section Generator
# ---------------------------------------------------------------------------
def _make_cst_section(tc: float, camber: float, thick_pos: float, te_gap: float = 0.0) -> WingCST:
    """Create 5th-order WingCST matching target max thickness ratio, thickness peak position, and camber."""
    # Tilt thickness Bernstein weights smoothly based on thick_pos in [0.35, 0.60] (0.48 = symmetric biconvex-like)
    shift = (float(thick_pos) - 0.48) / 0.13  # in ~[-1, +1]
    raw_t = np.array([
        max(0.25, 0.90 - 0.35 * shift),
        max(0.35, 1.00 - 0.22 * shift),
        max(0.45, 1.08 - 0.05 * shift),
        max(0.45, 1.08 + 0.10 * shift),
        max(0.35, 0.98 + 0.25 * shift),
        max(0.25, 0.85 + 0.35 * shift),
    ], dtype=np.float64)
    # Normalize so exact max(z_u - z_l) over chord == tc
    xi_chk = chord_stations(101)
    tmp_cst = WingCST(upper=tuple(0.05 * raw_t), lower=tuple(-0.05 * raw_t), trailing_edge_gap=0.0)
    zu0, zl0 = tmp_cst.ordinates(xi_chk)
    t_max0 = float(np.max(zu0 - zl0))
    scale = float(tc) / max(t_max0, 1e-6)
    wt = 0.05 * raw_t * scale

    # Camber distribution: smooth conical-camber / reflex-capable Bernstein mode
    # Keep small positive safety floor on thickness so interior thickness stays strictly positive
    c_shape = np.array([0.55, 1.05, 1.15, 0.95, 0.65, 0.35], dtype=np.float64)
    wc = float(camber) * c_shape

    return WingCST(
        upper=tuple(wt + wc),
        lower=tuple(-wt + wc),
        trailing_edge_gap=float(te_gap),
    )


# ---------------------------------------------------------------------------
# Solid 1: Watertight Area-Ruled Fuselage Mesh
# ---------------------------------------------------------------------------
def build_fuselage_manifold(d: ConcordeDesign22D, pf: dict[str, Any], n_ax: int = 65, n_th: int = 36) -> Manifold:
    """Build closed watertight 2-manifold fuselage solid (pointed nose to pointed tailcone)."""
    Lf = float(d.L_fuse_m)
    # Cosine-clustered axial stations near nose & tailcone for crisp curvature
    s = np.linspace(0.0, 1.0, n_ax)
    x_ax = Lf * 0.5 * (1.0 - np.cos(math.pi * s))
    r_ax = fuselage_radius_profile(x_ax, d, pf["x_le_k1_m"], pf["x_te_root_m"])

    # Slight Concorde drooped nose centerline camber near front (0 .. f_nose * Lf)
    L_nose = float(d.f_nose) * Lf
    z_cl = np.where(x_ax < L_nose, -0.28 * ((1.0 - x_ax / max(L_nose, 1e-6)) ** 2), 0.0)

    # Interior rings (skip x=0 and x=Lf which are single apex vertices)
    th = np.linspace(0.0, 2.0 * math.pi, n_th, endpoint=False)
    cos_t = np.cos(th)
    sin_t = np.sin(th)

    verts: list[list[float]] = [[0.0, 0.0, float(z_cl[0])]]  # vertex 0 = nose apex
    n_rings = n_ax - 2
    for i in range(1, n_ax - 1):
        ri = float(r_ax[i])
        ry = 0.96 * ri
        rz = 1.04 * ri
        xi = float(x_ax[i])
        zi = float(z_cl[i])
        for j in range(n_th):
            verts.append([xi, ry * float(cos_t[j]), zi + rz * float(sin_t[j])])
    tail_idx = len(verts)
    verts.append([Lf, 0.0, 0.0])  # tail apex

    faces: list[list[int]] = []
    # Nose fan
    for j in range(n_th):
        jn = (j + 1) % n_th
        faces.append([0, 1 + jn, 1 + j])
    # Quads between rings
    for i in range(n_rings - 1):
        b0 = 1 + i * n_th
        b1 = 1 + (i + 1) * n_th
        for j in range(n_th):
            jn = (j + 1) % n_th
            faces.append([b0 + j, b0 + jn, b1 + jn])
            faces.append([b0 + j, b1 + jn, b1 + j])
    # Tail fan
    b_last = 1 + (n_rings - 1) * n_th
    for j in range(n_th):
        jn = (j + 1) % n_th
        faces.append([b_last + j, b_last + jn, tail_idx])

    v_arr, f_arr = _orient_closed_mesh(np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64))
    return make_manifold(v_arr, f_arr, "concorde_fuselage")


# ---------------------------------------------------------------------------
# Solid 2: Watertight Symmetric 3-Segment Ogival Main Wing Mesh
# ---------------------------------------------------------------------------
def build_wing_manifold(
    d: ConcordeDesign22D,
    pf: dict[str, Any],
    n_chord: int = 45,
    n_span_half: int = 33,
    te_gap: float = 0.0,
) -> Manifold:
    """Build single closed symmetric watertight main wing spanning [-b/2, +b/2]."""
    b_half = float(d.half_span_m)
    z_wing_root = -0.34 * float(pf["R_fuse_m"])  # Concorde low-wing mounting

    # Non-uniform half-span grid including exact kink stations & gentle clustering at tip
    y_body = float(pf["y_body_m"])
    y_k1 = float(pf["y_kink1_m"])
    y_k2 = float(pf["y_kink2_m"])
    n1 = max(5, n_span_half // 4)
    n2 = max(7, n_span_half // 3)
    n3 = max(7, n_span_half // 4)
    n4 = max(5, n_span_half - n1 - n2 - n3)
    y_pos = np.unique(np.concatenate([
        np.linspace(0.0, y_body, max(3, n1 // 2)),
        np.linspace(y_body, y_k1, n2),
        np.linspace(y_k1, y_k2, n3),
        np.linspace(y_k2, b_half, n4),
    ]))
    # Mirror to full span [-b/2, ..., 0, ..., +b/2]
    y_full = np.concatenate([-y_pos[:0:-1], y_pos])
    y_abs = np.abs(y_full)

    # Interpolate smooth planform coordinates from pf
    x_le = np.interp(y_abs, pf["ys"], pf["x_le_s"])
    x_te = np.interp(y_abs, pf["ys"], pf["x_te_s"])
    chord = x_te - x_le
    eta = y_abs / b_half

    # Gentle wing dihedral (+1.5 deg) & monotonic linear washout twist
    z_le = z_wing_root + np.maximum(0.0, y_abs - y_body) * math.tan(math.radians(1.5))
    # Root incidence +1.0 deg + monotonic washout twist_washout_deg
    twist_deg = 1.0 + float(d.twist_washout_deg) * np.clip((y_abs - y_body) / max(b_half - y_body, 1e-6), 0.0, 1.0)
    twist_rad = np.radians(twist_deg)

    xi = chord_stations(n_chord)  # 0 .. 1
    # Closed ring ordering around each airfoil section:
    #   If te_gap == 0: LE (0) -> upper (1..nc-2) -> TE (nc-1) -> lower (nc-2..1) = 2*nc - 2 points
    #   If te_gap > 0:  LE (0) -> upper (1..nc-1) -> lower (nc-1..1) = 2*nc - 1 points
    n_sec = len(y_full)
    ring_pts = (2 * n_chord - 2) if te_gap <= 1e-9 else (2 * n_chord - 1)

    rings = np.empty((n_sec, ring_pts, 3), dtype=np.float64)
    for i in range(n_sec):
        e_i = float(eta[i])
        tc_i = float(d.tc_root) * (1.0 - (1.0 - float(d.tc_tip_ratio)) * e_i)
        # Smooth blend from inner camber to outer conical camber across kink1
        w_out = float(np.clip((e_i - 0.25) / 0.55, 0.0, 1.0))
        cam_i = (1.0 - w_out) * float(d.cst_camber_in) + w_out * float(d.cst_camber_out)
        cst_i = _make_cst_section(tc_i, cam_i, float(d.cst_thick_pos), te_gap=te_gap)
        zu, zl = cst_i.ordinates(xi)

        if te_gap <= 1e-9:
            sx = np.concatenate([xi, xi[-2:0:-1]])
            sz = np.concatenate([zu, zl[-2:0:-1]])
        else:
            sx = np.concatenate([xi, xi[:0:-1]])
            sz = np.concatenate([zu, zl[:0:-1]])

        c_i = float(chord[i])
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

    # Side lofting between consecutive span stations
    for i in range(n_sec - 1):
        b0 = i * ring_pts
        b1 = (i + 1) * ring_pts
        for j in range(ring_pts):
            jn = (j + 1) % ring_pts
            faces.append([b0 + j, b1 + j, b1 + jn])
            faces.append([b0 + j, b1 + jn, b0 + jn])

    # Clean planar tip caps (left tip at i=0, right tip at i=n_sec-1) via centroid fan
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
    return make_manifold(v_arr, f_arr, "concorde_main_wing")


# ---------------------------------------------------------------------------
# Solid 3: Watertight Single Swept Vertical Tail Mesh
# ---------------------------------------------------------------------------
def build_vtail_manifold(
    d: ConcordeDesign22D,
    pf: dict[str, Any],
    n_chord: int = 33,
    n_span: int = 13,
    te_gap: float = 0.0,
) -> Manifold:
    """Build single swept symmetric supersonic vertical stabilizer seated cleanly into aft fuselage."""
    h_v = float(pf["h_vtail_m"])
    c_r = float(pf["c_v_root_m"])
    c_t = float(pf["c_v_tip_m"])
    x_le_r = float(pf["x_v_le_root_m"])
    # Root extends 0.45 m inside aft fuselage so boolean union has guaranteed deep solid overlap
    r_aft = float(fuselage_radius_profile(np.array([x_le_r + 0.5 * c_r]), d, pf["x_le_k1_m"], pf["x_te_root_m"])[0])
    z_root = max(0.05, r_aft - 0.50)
    z_top = z_root + h_v + 0.50
    sweep_v_deg = 60.0

    zs = np.linspace(z_root, z_top, n_span)
    u = (zs - z_root) / max(z_top - z_root, 1e-6)
    chords = c_r + (c_t - c_r) * u
    x_les = x_le_r + (zs - z_root) * math.tan(math.radians(sweep_v_deg))

    xi = chord_stations(n_chord)
    cst_v = _make_cst_section(tc=0.042, camber=0.0, thick_pos=0.50, te_gap=te_gap)
    yu, yl = cst_v.ordinates(xi)  # symmetric around y=0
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
    return make_manifold(v_arr, f_arr, "concorde_vertical_tail")


# ---------------------------------------------------------------------------
# Boolean Union + Exact Y >= 0 Half-Model Watertight STL Builder
# ---------------------------------------------------------------------------
def build_concorde_watertight_half_stl(
    out_dir: Path,
    design: ConcordeDesign22D | None = None,
    n_chord: int = 45,
    n_span_half: int = 33,
    te_gap: float = 0.0,
    simplify_tol_m: float = 0.0,
    export_full_stl: bool = True,
) -> tuple[Path, dict[str, Any]]:
    """Boolean-union Concorde fuselage + ogival wing + single fin and clip cleanly to Y >= 0."""
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    d = design if design is not None else ConcordeDesign22D()
    pf = compute_concorde_planform(d)

    m_fuse = build_fuselage_manifold(d, pf, n_ax=max(53, n_chord + 12), n_th=36)
    m_wing = build_wing_manifold(d, pf, n_chord=n_chord, n_span_half=n_span_half, te_gap=te_gap)
    m_vtail = build_vtail_manifold(d, pf, n_chord=max(25, n_chord - 10), n_span=13, te_gap=te_gap)

    ov_wing = float((m_fuse ^ m_wing).volume())
    ov_vtail = float((m_fuse ^ m_vtail).volume())
    if ov_wing <= 0.1 or ov_vtail <= 0.05:
        raise RuntimeError(f"Insufficient solid overlap: wing={ov_wing:.3f} m3, vtail={ov_vtail:.3f} m3")

    full = Manifold.batch_boolean([m_fuse, m_wing, m_vtail], OpType.Add)
    if simplify_tol_m > 0.0:
        full = full.simplify(simplify_tol_m)
    if full.status() != Error.NoError or len(full.decompose()) != 1 or full.genus() != 0:
        raise RuntimeError(
            f"Full Concorde union failed: status={full.status()}, comps={len(full.decompose())}, genus={full.genus()}"
        )

    clip_box = make_box_manifold(-10.0, d.L_fuse_m + 30.0, 0.0, d.half_span_m + 20.0, -20.0, 30.0)
    half = full ^ clip_box
    if half.status() != Error.NoError or len(half.decompose()) != 1 or half.genus() != 0:
        raise RuntimeError(
            f"Half cut failed: status={half.status()}, comps={len(half.decompose())}, genus={half.genus()}"
        )

    half_m = half.to_mesh64()
    hv = np.array(half_m.vert_properties[:, :3], dtype=np.float64, copy=True)
    hf = np.array(half_m.tri_verts, dtype=np.int64, copy=True)
    hv[np.abs(hv[:, 1]) < 1e-7, 1] = 0.0

    # Remove symmetry-plane triangles (all 3 vertices at Y == 0) to leave open half-skin bounded on Y == 0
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
            f"Invalid Concorde half-skin boundary: nonman={nonman}, n_bnd={len(bnd_edges)}, max_bnd_y={max_bnd_y}"
        )

    if export_full_stl:
        full_m = full.to_mesh64()
        write_binary_stl(
            out_dir / "concorde_full_unioned.stl",
            np.asarray(full_m.vert_properties[:, :3]),
            np.asarray(full_m.tri_verts, dtype=np.int64),
        )
    half_skin_stl = out_dir / "concorde_half_skin.stl"
    write_binary_stl(half_skin_stl, ext_v, ext_f)

    info = dict(
        geom_key=d.geom_key(),
        full_volume_m3=round(float(full.volume()), 3),
        full_surface_area_m2=round(float(full.surface_area()), 3),
        half_volume_m3=round(float(half.volume()), 3),
        half_skin_vertices=int(len(ext_v)),
        half_skin_triangles=int(len(ext_f)),
        sym_boundary_edges=int(len(bnd_edges)),
        max_sym_boundary_y_m=max_bnd_y,
        overlap_wing_m3=round(ov_wing, 3),
        overlap_vtail_m3=round(ov_vtail, 3),
        elapsed_s=round(time.perf_counter() - t0, 3),
    )
    return half_skin_stl, info


# ---------------------------------------------------------------------------
# Gmsh Half-Domain Isotropic Volume Mesher with LE/Tip Local Refinement
# ---------------------------------------------------------------------------
def mesh_concorde_half_domain_gmsh(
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
    """Generate verified half-model fluid.su2 with smooth radial sizing + LE/wingtip refinement."""
    t0 = time.perf_counter()
    gmsh_path = gmsh_exe if gmsh_exe is not None else resolve_gmsh_executable()
    atol_line = (
        f"Mesh.AngleToleranceFacetOverlap = {angle_tol_facet_overlap:g};\n"
        if angle_tol_facet_overlap is not None
        else ""
    )
    # Local LE & wingtip refinement box keeps thin-tip resolution crisp while keeping total tets ~160-200k
    lc_tip = max(0.14, lc_airframe * 0.58)
    x_tip_min = max(0.0, float(pf["x_le_k2_m"]) - 2.0)
    x_tip_max = float(pf["x_te_tip_m"]) + 2.0
    y_tip_min = max(0.5, float(pf["y_kink2_m"]) - 1.0)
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
Field[3].ZMin = -2.5;
Field[3].ZMax = 2.5;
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

    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    # Serialize gmsh.exe on Windows to prevent concurrent-process zero-CPU deadlocks (~4-8s/mesh)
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


CONCORDE_GMSH_LADDER: tuple[tuple[int, int, float, float, int, int, float, float | None, int | None], ...] = (
    # (n_chord, n_span_half, lc_scale, classify_angle_deg, alg_2d, alg_3d, te_gap, angle_tol, threads_override)
    (45, 31, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (37, 27, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (55, 37, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (45, 31, 1.00, 35.0, 1, 10, 0.0,    None,   None),
    (37, 27, 1.00, 40.0, 6, 10, 0.0,    None,   None),
    (45, 31, 1.00, 35.0, 6,  1, 0.0,    0.001,  None),
    (37, 27, 1.00, 35.0, 1,  1, 0.0,    0.001,  None),
    (33, 25, 1.00, 35.0, 6, 10, 0.0,    None,   None),
    (45, 31, 0.96, 40.0, 1,  1, 0.0,    0.001,  1),
    (37, 27, 1.04, 30.0, 6,  1, 0.0,    0.001,  1),
    (41, 29, 1.00, 35.0, 6,  1, 0.0005, 0.001,  None),
    (37, 27, 1.00, 40.0, 1,  1, 0.0008, 0.001,  1),
)


def build_and_mesh_concorde_robust(
    out_dir: Path,
    design: ConcordeDesign22D | None = None,
    gmsh_exe: Path | None = None,
    lc_airframe: float = 0.36,
    lc_far: float = 40.0,
    threads: int = 4,
    export_full_stl: bool = False,
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    """Build watertight half-model STL and generate verified isotropic fluid.su2 with deterministic ladder."""
    out_dir.mkdir(parents=True, exist_ok=True)
    d = design if design is not None else ConcordeDesign22D()
    pf = compute_concorde_planform(d)
    gmsh_path = gmsh_exe if gmsh_exe is not None else resolve_gmsh_executable()
    stl_cache: dict[tuple[int, int, float], tuple[Path, dict[str, Any]]] = {}
    last_exc: Exception | None = None
    total_bool_s = 0.0
    total_gmsh_s = 0.0

    for tier, (nc, ns, lc_scale, ang, a2, a3, te_g, atol, th_ov) in enumerate(CONCORDE_GMSH_LADDER):
        key = (nc, ns, te_g)
        if key not in stl_cache:
            stl_dir = out_dir / f"_stl_{nc}_{ns}_{int(round(te_g * 10000))}"
            try:
                stl_p, b_info = build_concorde_watertight_half_stl(
                    stl_dir, design=d, n_chord=nc, n_span_half=ns, te_gap=te_g,
                    simplify_tol_m=0.0, export_full_stl=export_full_stl,
                )
                total_bool_s += float(b_info["elapsed_s"])
                stl_cache[key] = (stl_p, b_info)
            except Exception as exc:
                last_exc = exc
                continue
        stl_p, b_info = stl_cache[key]
        target_stl = out_dir / "concorde_half_skin.stl"
        shutil.copy2(stl_p, target_stl)
        if export_full_stl and (stl_p.parent / "concorde_full_unioned.stl").exists():
            shutil.copy2(stl_p.parent / "concorde_full_unioned.stl", out_dir / "concorde_full_unioned.stl")
        t_g = time.perf_counter()
        try:
            su2_p, m_info = mesh_concorde_half_domain_gmsh(
                target_stl, out_dir, pf=pf, gmsh_exe=gmsh_path,
                lc_airframe=lc_airframe * lc_scale, lc_far=lc_far,
                threads=(th_ov if th_ov is not None else threads),
                classify_angle_deg=ang, alg_2d=a2, alg_3d=a3,
                angle_tol_facet_overlap=atol, timeout_s=45,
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

    raise RuntimeError(f"All {len(CONCORDE_GMSH_LADDER)} Concorde Gmsh tiers failed; last error: {last_exc}")


if __name__ == "__main__":
    base = ConcordeDesign22D()
    pf = compute_concorde_planform(base)
    print(
        f"C_BASE_000 planform: S_ref={pf['S_ref_full_m2']:.2f} m^2, AR={pf['AR']:.3f}, "
        f"MAC={pf['mac_m']:.2f} m, c_root={pf['c_root_m']:.2f} m, c_k1={pf['c_k1_m']:.2f} m, "
        f"c_k2={pf['c_k2_m']:.2f} m, c_tip={pf['c_tip_m']:.2f} m, tc_tip={pf['tc_tip']:.4f} "
        f"({pf['abs_thick_tip_m']*100:.1f} cm), usable_fuel={pf['usable_fuel_kg']/1000:.2f} t, "
        f"S_vtail={pf['S_vtail_m2']:.2f} m^2, wet_area={pf['est_full_wetted_area_m2']:.1f} m^2, "
        f"cabin_vol={pf['cabin_vol_m3']:.1f} m^3, cabin_min_D={pf['cabin_min_diam_m']:.2f} m"
    )
