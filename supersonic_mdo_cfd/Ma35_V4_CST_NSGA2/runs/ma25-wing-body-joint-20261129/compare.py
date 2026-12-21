"""Write the paired comparisons and equal-lift interpolation from completed CFD runs."""
from collections import defaultdict

import numpy as np

from joint import OUTPUT
from postprocess import FORCE, WEIGHT, extract, write_csv


def comparisons(rows):
    matched = defaultdict(dict)
    for row in rows:
        key = row["level"], row["order"], row["flux"], row["alpha_deg"]
        matched[key][row["variant"]] = row
    paired = []
    for key, variants in sorted(matched.items()):
        if len(variants) != 2:
            continue
        base, modified = (variants[v] for v in ("baseline", "modified"))
        paired.append(dict(zip(("level", "order", "flux", "alpha_deg"), key)) | {
            "baseline_cl": base["Cl"], "modified_cl": modified["Cl"],
            "delta_cl": modified["Cl"] - base["Cl"],
            "baseline_cd_pressure": base["Cd_pressure"], "modified_cd_pressure": modified["Cd_pressure"],
            "delta_cd_pressure": modified["Cd_pressure"] - base["Cd_pressure"],
            "delta_lift_kN": modified["lift_kN"] - base["lift_kN"],
            "baseline_lift_kN": base["lift_kN"], "modified_lift_kN": modified["lift_kN"],
            "modified_lift_shortfall_kN": modified["lift_shortfall_kN"],
            "modified_lift_requirement_pct": modified["lift_req_pct"]})
    return paired


def equal_lift(rows, target_cl=.06):
    by_polar = defaultdict(list)
    for row in rows:
        if row["Cd_pressure"] >= .0005:
            by_polar[row["level"], row["order"], row["flux"], row["variant"]].append(row)
    interpolated = defaultdict(dict)
    for (level, order, flux, variant), polar in by_polar.items():
        polar.sort(key=lambda row: row["Cl"])
        lift = [row["Cl"] for row in polar]
        if len(polar) < 2 or not lift[0] <= target_cl <= lift[-1]:
            continue
        estimates = [float(np.interp(target_cl, lift, [row[column] for row in polar]))
                     for column in ("alpha_deg", "Cd_pressure", "pressure_plus_friction_diagnostic")]
        interpolated[level, order, flux][variant] = estimates
    summaries = []
    for key, entry in sorted(interpolated.items()):
        if len(entry) != 2:
            continue
        base, mod = entry["baseline"], entry["modified"]
        summaries.append(dict(zip(("level", "order", "flux"), key)) | {
            "target_cl": target_cl, "target_lift_kN": target_cl * FORCE / 1000,
            "fraction_of_level_flight_lift": target_cl * FORCE / WEIGHT,
            "baseline_alpha": base[0], "modified_alpha": mod[0],
            "baseline_cd_pressure": base[1], "modified_cd_pressure": mod[1],
            "delta_cd_pressure": mod[1] - base[1],
            "baseline_cd_p_plus_cf": base[2], "modified_cd_p_plus_cf": mod[2],
            "baseline_ld_p_plus_cf": target_cl / base[2], "modified_ld_p_plus_cf": target_cl / mod[2],
        })
    return summaries


if __name__ == "__main__":
    cases, _ = extract()
    write_csv(OUTPUT / "paired-comparison.csv", comparisons(cases))
    write_csv(OUTPUT / "equal-lift-diagnostic.csv", equal_lift(cases))

