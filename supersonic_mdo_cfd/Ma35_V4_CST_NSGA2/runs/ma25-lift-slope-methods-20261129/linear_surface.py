"""Recover the isolated-wing lift slope from NASA TN D-2570 and D-7713."""
import csv
import math
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.special import ellipe

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "cruise-wing-thickness-2pct-20261129" / "recompute.py"
SPEC = spec_from_file_location("cruise_reference", SOURCE)
reference = module_from_spec(SPEC)
SPEC.loader.exec_module(reference)

BETA = math.sqrt(3.5**2 - 1)
ANGLES = np.array([2., 3., 4.])
RAD = np.radians(ANGLES)


def influence_kernels(nx, ny):
    kernels = [np.zeros(1)]
    for lag in range(1, nx + 1):
        d = lag + .5
        n = np.arange(-min(ny - 1, lag), min(ny - 1, lag) + 1)
        lower, upper = n - .5, n + .5
        influence = (np.sqrt(d*d - lower*lower) / lower
                     - np.sqrt(d*d - upper*upper) / upper) / (d * np.pi)
        kernels.append(influence)
    return kernels


def add_upstream(history, lag_kernels, row, weighted_pressure):
    for lag in range(1, len(history) - row):
        kernel = lag_kernels[lag]
        center = len(kernel) // 2
        convolved = np.convolve(weighted_pressure, kernel)
        history[row + lag] += convolved[center:center + len(weighted_pressure)]


def solve(stations, dx_requested, newer, slope=None, area_limit=None):
    # Mesh intervals are equal in x and beta*y, with a node exactly at the wing tip.
    ys, les, tes = stations.T
    half_count = math.ceil(ys[-1] * BETA / dx_requested)
    dx = ys[-1] * BETA / half_count
    y = np.arange(-half_count, half_count + 1) * dx / BETA
    origin = min(les)
    yl = abs(y)
    xl = np.interp(yl, ys, les)
    xt = np.interp(yl, ys, tes)
    x = origin + dx * np.arange(1, math.ceil((max(xt) - origin) / dx) + 6)
    leading = np.clip((x[:, None] - xl) / dx, 0, 1)
    trailing = np.clip(1. + (xt - x[:, None]) / dx, 0, 1)
    widths = np.ones_like(y)
    widths[[0, -1]] = .5
    area_weights = leading * trailing * widths
    kernels = influence_kernels(len(x), len(y))
    history = np.zeros_like(leading)
    pressure = np.zeros_like(leading)
    if slope is None:
        forcing = np.full_like(leading, 4 / BETA)
    else:
        chord = xt - xl
        frac = np.clip((x[:, None] - xl) / np.maximum(chord, 1e-8), 0, 1)
        forcing = -4 / BETA * slope(frac)

    for row in range(len(x) - 1):
        active = leading[row] > 0
        preliminary = np.where(active, forcing[row] + history[row], 0)
        if newer:
            # D-7713 eqs. (32)-(34), one aft row for potential smoothing.
            weighted = preliminary * area_weights[row]
            next_influence = np.convolve(weighted, kernels[1])[1:1 + len(y)]
            aft = forcing[row + 1] + history[row + 1] + next_influence
            fraction = .5 * leading[row] / (1 + leading[row])
            cp = np.where(active, (1 - fraction) * preliminary + fraction * aft, 0)
            upstream = cp * area_weights[row]
        else:
            # D-2570 eqs. (6)-(7), extended by four cells to smooth supersonic trailing edges.
            first = (row == 0) | (leading[row - 1] == 0)
            cp = np.where(active & (x[row] <= xt + 5 * dx),
                          np.where(first, preliminary,
                                   (2 * preliminary + pressure[row - 1]) / 3), 0)
            upstream = cp * leading[row]
        pressure[row] = cp
        add_upstream(history, kernels, row, upstream)
    if newer:
        integrated_pressure = .75 * pressure[:-1] + .25 * pressure[1:]
        integrated_pressure = np.vstack((integrated_pressure, np.zeros_like(y)))
    else:
        factor = np.array([.2, .4, .6, .8, 1, .8, .6, .4, .2])
        integrated_pressure = np.zeros_like(pressure)
        for j in range(len(y)):
            numerator = np.convolve(pressure[:, j] * leading[:, j], factor, "same")
            denominator = np.convolve(leading[:, j], factor, "same")
            np.divide(numerator, denominator, out=integrated_pressure[:, j],
                      where=denominator > 0)
    # Optional force integration over the exposed wing only. The potential solution still uses
    # the complete isolated planform, including its continuation to the centerline.
    if area_limit is not None:
        inner = np.clip((yl - area_limit) * BETA / dx + .5, 0, 1)
        area_weights *= inner
    area = area_weights.sum() * dx**2 / BETA
    load_derivative = (integrated_pressure * area_weights).sum() * dx**2 / BETA
    return area, load_derivative


def add_row(rows, method, case, dx, area, normalization, increment, offset=0.):
    slope = increment / normalization
    cls = offset / normalization + slope * RAD
    rows.append(dict(method=method, case=case, target_dx_m=dx, area_m2=area,
                     reference_area_m2=normalization, cl0=offset / normalization,
                     cl2=cls[0], cl3=cls[1], cl4=cls[2], slope_per_rad=slope,
                     slope_per_deg=math.radians(slope)))
    print(f"{method:25} {case:29} {str(dx):>5}  {slope:.7f}", flush=True)


def main():
    receipt, *_ = reference.inputs()
    design = reference.design_at(receipt["point"])
    wing = design.wing
    xyz = np.asarray(wing.leading)
    stations = np.c_[xyz[:, 1], xyz[:, 0], xyz[:, 0] + np.asarray(wing.chords)]
    x = np.linspace(0., 1., 2001)
    camber = np.mean(design.airfoil.ordinates(x), axis=0)
    camber_slope = CubicSpline(x, camber).derivative()
    sref = design.reference.area_m2
    print(f"Planform: {stations.tolist()}; Sref={sref}; root exposure={design.junction.wing_root_y_m}",
          flush=True)
    rows = []
    add_row(rows, "Ackeret", "2d", "", "", 1., 4 / BETA)
    for sweep in (37.36, 78.5):
        span = 10.
        tip = span * math.tan(math.radians(sweep))
        m = BETA / math.tan(math.radians(sweep))
        exact = 4 / BETA if m > 1 else 2 * np.pi * m / (BETA * ellipe(1 - m*m))
        add_row(rows, "Torenbeek", f"delta-{sweep}", "", "", 1., exact)
        delta = np.array([[0., 0., tip], [span, tip, tip]])
        for tag, newer in (("D-2570", False), ("D-7713", True)):
            for dx in (.4, .2):
                area, increment = solve(delta, dx, newer)
                add_row(rows, tag, f"delta-{sweep}", dx, area, area, increment)
    for dx in (.8, .4, .2):
        for tag, newer in (("D-2570", False), ("D-7713", True)):
            area, increment = solve(stations, dx, newer)
            offset = solve(stations, dx, True, slope=camber_slope)[1] if newer else 0.
            add_row(rows, tag, "Ma25-isolated-wing", dx, area, sref, increment, offset)
            area, increment = solve(stations, dx, newer, area_limit=design.junction.wing_root_y_m)
            offset = (solve(stations, dx, True, slope=camber_slope,
                            area_limit=design.junction.wing_root_y_m)[1] if newer else 0.)
            add_row(rows, tag, "Ma25-exposed-integration", dx, area, sref, increment, offset)
    with (HERE / "linear-surface-results.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()

