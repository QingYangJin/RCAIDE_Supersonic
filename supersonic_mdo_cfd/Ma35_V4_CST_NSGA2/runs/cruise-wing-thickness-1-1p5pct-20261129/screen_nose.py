"""Screen a smaller leading-edge radius at unchanged maximum wing thickness."""
import csv
import sys
from dataclasses import dataclass, replace

import numpy as np

from recompute import OUTPUT, reference_run


@dataclass(frozen=True)
class NoseRefinement:
    airfoil: object
    nose_scale: float = .7
    blend_end: float = .25

    @property
    def upper(self):
        top, bottom = self.airfoil.upper[0], self.airfoil.lower[0]
        return ((top + bottom) / 2 + self.nose_scale * (top - bottom) / 2,)

    @property
    def lower(self):
        top, bottom = self.airfoil.upper[0], self.airfoil.lower[0]
        return ((top + bottom) / 2 - self.nose_scale * (top - bottom) / 2,)

    def ordinates(self, x):
        upper, lower = self.airfoil.ordinates(x)
        camber = (upper + lower) / 2
        half = (upper - lower) / 2
        half *= 1 - (1 - self.nose_scale) * np.maximum(1 - x / self.blend_end, 0)**3
        return camber + half, camber - half


def main():
    fidelity = sys.argv[1]
    grid = reference_run.GRIDS[fidelity]
    receipt, *_ = reference_run.inputs()
    baseline = reference_run.design_at(receipt["point"])
    mesh = reference_run.forebody_grid(baseline, grid["forebody"])
    reference_run.solver.Flow = reference_run.cruise_flow
    reference_run.ANGLES = (8, 9, 10, 10.25, 10.5, 11, 12)
    destination = OUTPUT / fidelity
    rows = []
    for label, target in (("wing_2pct_nose", .02), ("wing_1p5pct_nose", .015)):
        base_airfoil = reference_run.airfoil_with_thickness(baseline.airfoil, target)
        airfoil = NoseRefinement(base_airfoil)
        base_upper, base_lower = base_airfoil.ordinates(reference_run.X)
        upper, lower = airfoil.ordinates(reference_run.X)
        assert np.allclose(base_upper + base_lower, upper + lower, rtol=0, atol=1e-14)
        case = reference_run.run_case(replace(baseline, airfoil=airfoil), mesh, grid,
                                      destination / label)
        assert np.isclose(case["max_t_over_c"], target, rtol=0, atol=1e-12)
        row = dict(case=label, max_t_over_c=case["max_t_over_c"], **case["cruise"])
        rows.append(row)
        print(label, row)
    with (destination / "nose-cruise.csv").open("w", newline="", encoding="ascii") as stream:
        writer = csv.DictWriter(stream, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()

