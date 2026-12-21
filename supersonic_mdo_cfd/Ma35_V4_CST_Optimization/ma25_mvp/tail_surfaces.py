"""Spanwise CST lofts for the mirrored vertical tails and ventral fins."""

from dataclasses import dataclass

import numpy as np

from .wing_cst import WingCST, chord_stations


@dataclass(frozen=True)
class TailFoil:
    upper: tuple
    lower: tuple
    wedge_break: float | None = None

    def __post_init__(self):
        if self.wedge_break is None:
            WingCST(self.upper, self.lower)
        elif not (0 < self.wedge_break < 1 and len(self.upper) == len(self.lower) == 1
                  and np.isfinite([*self.upper, *self.lower]).all()
                  and self.upper[0] > self.lower[0]):
            raise ValueError("Double-wedge CST requires a positive thickness and an interior knot")

    def ordinates(self, x):
        if self.wedge_break is None:
            return WingCST(self.upper, self.lower).ordinates(x)
        # Each wedge panel has a linear class function and one Bernstein weight.
        knot = self.wedge_break
        shape = np.minimum(x / knot, (1 - x) / (1 - knot))
        return np.asarray((self.upper, self.lower)) * shape


@dataclass(frozen=True)
class TailSurface:
    name: str
    origin_m: tuple
    cant_deg: float
    leading_x_m: tuple
    span_m: tuple
    chords_m: tuple
    sections: tuple[TailFoil, ...]

    def __post_init__(self):
        count = len(self.sections)
        stations = np.asarray((self.leading_x_m, self.span_m, self.chords_m), dtype=float)
        if (count < 2 or stations.shape != (3, count) or not np.isfinite(stations).all()
                or len(self.origin_m) != 3 or not np.isfinite(self.origin_m).all()
                or not np.isfinite(self.cant_deg) or self.name not in ("vertical_tail", "ventral_fin")
                or np.any(stations[:2, 0] != 0) or np.any(np.diff(stations[1]) <= 0)
                or np.any(stations[2] <= 0)):
            raise ValueError(f"Invalid tail span stations or placement: {self.name}")

    @property
    def frame(self):
        c, s = np.cos(np.deg2rad(self.cant_deg)), np.sin(np.deg2rad(self.cant_deg))
        return np.array([0., c, s]), np.array([0., -s, c])

    def leading_edges(self):
        span, _ = self.frame
        return (np.asarray(self.origin_m) + np.outer(self.span_m, span)
                + np.outer(self.leading_x_m, [1., 0., 0.]))

    def surface_grid(self):
        """Return right-hand skins as upper/lower, span station, chord station, XYZ."""
        x = np.unique(np.r_[chord_stations(81),
                            [foil.wedge_break for foil in self.sections if foil.wedge_break is not None]])
        _, normal = self.frame
        leading = self.leading_edges()
        stations = np.array([point + chord * (np.outer(x, [1., 0., 0.])
                             + foil.ordinates(x)[..., None] * normal)
                             for point, chord, foil in zip(leading, self.chords_m, self.sections)])
        # Interpolate dimensional sections inside each trapezoidal panel.
        t = np.linspace(0, 1, 17, endpoint=False)[:, None, None, None]
        panels = [(1 - t) * a + t * b for a, b in zip(stations[:-1], stations[1:])]
        return np.concatenate((*panels, stations[-1:]), axis=0).swapaxes(0, 1)
