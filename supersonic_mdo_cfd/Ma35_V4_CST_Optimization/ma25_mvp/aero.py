"""Independent tangent-wedge pressure screening on a closed forebody mesh."""

from dataclasses import dataclass
from functools import lru_cache
import math

import numpy as np
from scipy.optimize import brentq, minimize_scalar


def _check_gas(mach, gamma):
    if not (math.isfinite(mach) and math.isfinite(gamma) and mach > 1 and gamma > 1):
        raise ValueError("Shock-expansion requires finite Mach > 1 and gamma > 1")


@lru_cache(maxsize=32)
def _shock_limit(mach, gamma):
    mu = math.asin(1 / mach)

    def deflection(beta):
        return math.atan(
            2 / math.tan(beta) * (mach**2 * math.sin(beta)**2 - 1)
            / (mach**2 * (gamma + math.cos(2 * beta)) + 2)
        )

    peak = minimize_scalar(lambda beta: -deflection(beta), bounds=(mu, math.pi / 2),
                           method="bounded", options={"xatol": 1e-13})
    return mu, peak.x, deflection(peak.x), deflection


def oblique_shock(mach, turn_rad, gamma=1.4):
    """Return the weak attached shock angle and static pressure ratio."""
    _check_gas(mach, gamma)
    mu, peak, limit, deflection = _shock_limit(mach, gamma)
    if not math.isfinite(turn_rad) or not 0 <= turn_rad <= limit:
        raise ValueError("No weak attached oblique shock for the requested deflection")
    if turn_rad == 0:
        return mu, 1.0
    beta = brentq(lambda angle: deflection(angle) - turn_rad, mu, peak)
    return beta, 1 + 2 * gamma / (gamma + 1) * ((mach * math.sin(beta))**2 - 1)


def _prandtl_meyer(mach, gamma):
    parameter = math.sqrt((gamma + 1) / (gamma - 1))
    x = math.sqrt(mach**2 - 1)
    return parameter * math.atan(x / parameter) - math.atan(x)


def panel_pressure_ratio(mach, turn_rad, gamma=1.4):
    """Static pressure ratio for a signed local turn, positive in compression."""
    _check_gas(mach, gamma)
    if not math.isfinite(turn_rad):
        raise ValueError("Panel deflection must be finite")
    if turn_rad >= 0:
        return oblique_shock(mach, turn_rad, gamma)[1]
    target = _prandtl_meyer(mach, gamma) - turn_rad
    limit = (math.sqrt((gamma + 1) / (gamma - 1)) - 1) * math.pi / 2
    if target >= limit:
        raise ValueError("Expansion exceeds the Prandtl-Meyer limit")
    upper = 2 * mach
    while _prandtl_meyer(upper, gamma) < target:
        upper *= 2
    downstream = brentq(lambda candidate: _prandtl_meyer(candidate, gamma) - target,
                         mach, upper)
    k = (gamma - 1) / 2
    return ((1 + k * mach**2) / (1 + k * downstream**2))**(gamma / (gamma - 1))


def integrate_pressure(mesh, gauge_pressure_pa, cg_m):
    pressure = np.broadcast_to(np.asarray(gauge_pressure_pa, dtype=float), mesh.areas.shape)
    reference_point = np.asarray(cg_m, dtype=float)
    if not np.all(np.isfinite(pressure)) or reference_point.shape != (3,) or not np.all(
        np.isfinite(reference_point)
    ):
        raise ValueError("Expected finite panel pressures and XYZ moment reference")
    forces = -pressure[:, None] * mesh.areas[:, None] * mesh.normals
    return forces.sum(axis=0), np.cross(mesh.centroids - reference_point, forces).sum(axis=0)


@dataclass(frozen=True)
class ForebodyResult:
    status: str
    reason: str
    cl: float | None = None
    cd: float | None = None
    cm: float | None = None
    force_n: tuple[float, ...] | None = None
    moment_nm: tuple[float, ...] | None = None


def analyze_forebody(mesh, flow, reference):
    try:
        flow.validate()
        reference.validate()
    except (ValueError, TypeError, ArithmeticError) as error:
        return ForebodyResult("INVALID_INPUT", str(error))
    if flow.mach < 1.2:
        return ForebodyResult("UNSUPPORTED_FOREBODY_REGIME", "Supersonic pressure model only")
    alpha = flow.alpha_rad
    stream = np.array([math.cos(alpha), 0.0, math.sin(alpha)])
    lift = np.array([-math.sin(alpha), 0.0, math.cos(alpha)])
    turns = np.arcsin(np.clip(-mesh.normals @ stream, -1, 1))
    modeled = mesh.regions != "base"
    gauge = np.zeros(len(turns))
    p_inf = 2 * flow.q_pa / (flow.gamma * flow.mach**2)
    try:
        for index in np.flatnonzero(modeled):
            gauge[index] = p_inf * (panel_pressure_ratio(flow.mach, turns[index], flow.gamma) - 1)
    except ValueError as error:
        return ForebodyResult("INVALID_PANEL_FLOW", f"Panel {index}: {error}")
    force, moment = integrate_pressure(mesh, gauge, reference.cg_m)
    scale = flow.q_pa * reference.area_m2
    # With X aft and Z up, positive right-hand moment about +Y is nose-up.
    return ForebodyResult("MODELED_PRESSURE_ONLY", "Tail-base pressure and skin friction excluded",
                          float(force @ lift / scale), float(force @ stream / scale),
                          float(moment[1] / (scale * reference.chord_m)),
                          tuple(force), tuple(moment))
