"""Projected cross sections of a closed airframe in Mach planes."""

import numpy as np


def mach_plane_areas(vertices, faces, stations, mach, azimuths_deg):
    """Return YZ-projected section area by azimuth and axial intercept.

    Each slicing plane satisfies x + sqrt(M**2-1)*(y*cos(phi)+z*sin(phi)) = x0.
    Integrate oriented intersection segments to account for multiple contours.
    """
    if not np.isfinite(mach) or mach < 1:
        raise ValueError("Mach-plane slicing requires M >= 1; M=1 gives normal sections")
    triangles = np.asarray(vertices)[faces]
    yz = triangles[..., 1:]
    beta = np.sqrt(mach**2 - 1)
    areas = np.zeros((len(azimuths_deg), len(stations)))
    for i, angle in enumerate(np.deg2rad(azimuths_deg)):
        intercept = triangles[..., 0] + beta * (yz @ [np.cos(angle), np.sin(angle)])
        lower, upper = intercept.min(axis=1), intercept.max(axis=1)
        for j, station in enumerate(stations):
            active = (lower <= station) & (station < upper)
            levels = intercept[active]
            points = yz[active]
            below = levels <= station
            starts = np.argmax(below & ~np.roll(below, -1, axis=1), axis=1)
            ends = np.argmax(~below & np.roll(below, -1, axis=1), axis=1)
            rows = np.arange(len(points))

            def crossing(edge):
                nxt = (edge + 1) % 3
                a, b = levels[rows, edge], levels[rows, nxt]
                fraction = (station - a) / (b - a)
                p, q = points[rows, edge], points[rows, nxt]
                return p + fraction[:, None] * (q - p)

            p, q = crossing(starts), crossing(ends)
            areas[i, j] = abs(np.sum(p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0])) / 2
    return areas


def curvature_rms(areas, spacing):
    """RMS discrete area curvature across axial stations and azimuths."""
    return float(np.sqrt(np.mean((np.diff(areas, n=2, axis=-1) / spacing**2)**2)))
