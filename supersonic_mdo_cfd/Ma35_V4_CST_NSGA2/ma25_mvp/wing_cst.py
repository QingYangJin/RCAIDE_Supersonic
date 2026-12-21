"""Fifth-order CST section shared by the equivalent double-delta wing."""

from dataclasses import dataclass
from hashlib import sha256
from math import comb
from pathlib import Path
import tempfile

import numpy as np
from numpy.polynomial import Polynomial


_UPPER_4_PERCENT = (0.05699587, 0.05178478, 0.05302692, 0.04595891, 0.04825866, 0.04794150)


@dataclass(frozen=True)
class WingCST:
    """Independent upper/lower weights, with a symmetric trailing-edge gap in z/c."""

    upper: tuple[float, ...] = _UPPER_4_PERCENT
    lower: tuple[float, ...] = tuple(-value for value in _UPPER_4_PERCENT)
    trailing_edge_gap: float = 0.0

    def __post_init__(self):
        for name in ("upper", "lower"):
            weights = np.asarray(getattr(self, name), dtype=float)
            if weights.shape != (6,) or not np.isfinite(weights).all():
                raise ValueError(f"{name} CST surface requires six finite Bernstein weights")
            object.__setattr__(self, name, tuple(map(float, weights)))
        gap = float(self.trailing_edge_gap)
        if not np.isfinite(gap) or gap < 0:
            raise ValueError("trailing_edge_gap must be finite and nonnegative")
        object.__setattr__(self, "trailing_edge_gap", gap)
        # Check the extrema of the thickness after removing its vanishing edge factors.
        t = Polynomial([0., 1.])
        x = t if gap == 0 else t**2
        difference = sum((up - lo) * comb(5, i) * x**i * (1 - x)**(5 - i)
                         for i, (up, lo) in enumerate(zip(self.upper, self.lower)))
        thickness = difference if gap == 0 else (1 - x) * difference + gap * t
        roots = thickness.deriv().roots()
        interior = [v.real for v in roots if abs(v.imag) < 1e-9 and 0 < v.real < 1]
        if np.any(thickness([0., *interior, 1.]) <= 0):
            raise ValueError("CST upper and lower surfaces must have positive interior thickness")

    def ordinates(self, x):
        """Return the upper and lower z/c values at the supplied x/c stations."""
        x = np.asarray(x, dtype=float)
        if not np.isfinite(x).all() or np.any((x < 0) | (x > 1)):
            raise ValueError("CST chord stations must be finite and lie in [0, 1]")
        basis = np.stack([comb(5, i) * x**i * (1 - x)**(5 - i) for i in range(6)])
        return (np.sqrt(x) * (1 - x) * np.tensordot(
            [self.upper, self.lower], basis, axes=1)
            + np.stack((x, -x)) * (self.trailing_edge_gap / 2))

    def coordinate_file(self, directory: Path | None = None) -> Path:
        """Materialize immutable Selig coordinates for RCAIDE's repeated file reads."""
        x = chord_stations(201)
        upper, lower = self.ordinates(x)
        points = [*zip(x[::-1], upper[::-1]), *zip(x[1:], lower[1:])]
        content = ("Ma25 fifth-order CST\n" + "".join(
            f"{xi:.17g} {zi:.17g}\n" for xi, zi in points)).encode("ascii")
        digest = sha256(content).hexdigest()
        if directory is None:
            directory = Path(tempfile.gettempdir()) / "ma25-wing-cst"
        directory = directory.resolve()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"wing_cst_{digest}.dat"
        if path.exists() and path.read_bytes() == content:
            return path
        # Publish the complete file atomically so parallel analyses can share it.
        with tempfile.TemporaryDirectory(dir=directory) as staging:
            pending = Path(staging) / path.name
            pending.write_bytes(content)
            pending.replace(path)
        return path


def chord_stations(count: int):
    """Cosine spacing resolves the curved leading edge in the surface export."""
    return (1 - np.cos(np.linspace(0, np.pi, count))) / 2
