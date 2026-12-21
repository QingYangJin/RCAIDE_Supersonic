"""Screen Ma 3.5 wing incidence under a 3-degree cap at every section."""
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ma35-m02-incidence-limited-20261130"))
import search


def main():
    source, measurements = search.cruise_data()
    coefficients = search.fit_cruise(source, measurements)
    cv = search.cross_validate(source, measurements)
    angles = np.arange(-30, 31) / 10.
    station = np.column_stack([a.ravel() for a in np.meshgrid(angles, angles, angles, indexing="ij")])
    root, kink, tip = station.T
    twist_kink, twist_tip = kink - root, tip - root
    designs = np.column_stack([np.full(len(station), -.5), root, twist_kink, twist_tip])
    test_level = 4.5
    conditions = np.column_stack([designs, np.full(len(designs), test_level)])
    predicted = search.features(conditions) @ coefficients

    # The prior fitted data cover relative twists through +/-3 degrees.
    in_fit_range = (np.maximum(abs(twist_kink), abs(twist_tip)) <= 3. + 1e-10)
    candidates = np.flatnonzero(in_fit_range & (predicted[:, 1] > 0))
    old_root_limit = candidates[abs(root[candidates]) <= 2.]
    nominal = candidates[predicted[candidates, 0] >= search.CUTOFF_NOMINAL]
    heavy = candidates[predicted[candidates, 0] >= search.CUTOFF_HEAVY]

    def describe(index):
        return dict(section_incidence_deg=station[index].tolist(),
                    forebody_root_relative_twist_deg=designs[index].tolist(),
                    cl=float(predicted[index, 0]), cd_p=float(predicted[index, 1]))

    data = dict(
        alpha_deg=test_level,
        mach=3.5,
        input_points=len(source),
        input_geometries=len(np.unique(source[:, :4], axis=0)),
        leave_one_geometry_out=cv,
        total_station_combinations=len(station),
        fit_domain_combinations=int(in_fit_range.sum()),
        predicted_nominal_count=len(nominal),
        predicted_heavy_count=len(heavy),
        max_lift=describe(candidates[np.argmax(predicted[candidates, 0])]),
        max_lift_with_inherited_root_2deg_limit=describe(old_root_limit[np.argmax(predicted[old_root_limit, 0])]),
        min_pressure_drag_at_nominal=None if len(nominal) == 0 else describe(nominal[np.argmin(predicted[nominal, 1])]),
        max_lift_outside_fit_domain=describe(np.flatnonzero(~in_fit_range)[np.argmax(predicted[~in_fit_range, 0])]),
    )
    (HERE / "screening.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()

