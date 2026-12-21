"""Directly resolve the screened wing at the baseline 4-degree drag coefficient."""
import csv
import sys
from dataclasses import replace

import screen

CASES = ("incidence_plus2", "smaller_nose_plus1")
TOLERANCE = .00001


def trial(label, alpha, design, forebody, grid, path):
    options = screen.CASES[label]
    leading, chords, x, _, _, radii = screen.solver.wing_sections(design)
    upper, lower = screen.ordinates(design.airfoil, x, options, len(chords))
    sections = leading, chords, x, upper, lower, radii * options.get("nose", 1.)**2
    ref = (design.reference.area_m2, design.reference.chord_m, design.wing.bref,
           design.reference.cg_m)
    wing, = screen.solver.vorlax(sections, ref, grid, (alpha,), path)
    flow = screen.reference.cruise_flow(screen.reference.MACH, alpha)
    front = screen.solver.analyze_forebody(forebody, flow, design.reference)
    if front.status != "MODELED_PRESSURE_ONLY":
        raise ValueError(front.reason)
    front_friction = (screen.solver._skin_cf(flow, design.forebody.length)
                       * forebody.areas[forebody.regions != "base"].sum() / design.reference.area_m2)
    cl = wing["cl"] + front.cl
    cd = (wing["cd_pressure"] + front.cd + screen.friction(design, leading, chords, options)
          + float(front_friction))
    return dict(case=label, alpha=alpha, cl=cl, cd=cd, ld=cl / cd)


def main(grid_name):
    receipt, *_ = screen.reference.inputs()
    base = screen.reference.design_at(receipt["point"])
    design = replace(base, airfoil=screen.reference.airfoil_with_thickness(base.airfoil, .015))
    grid = screen.reference.GRIDS[grid_name]
    forebody = screen.reference.forebody_grid(design, grid["forebody"])
    path = screen.ROOT / grid_name
    with (path/"polar.csv").open(newline="") as stream:
        records = [{k: v if k == "case" else float(v) for k, v in row.items()} for row in csv.DictReader(stream)]
    base = next(row for row in records if row["case"] == "baseline" and row["alpha"] == 4.)
    output = []
    for label in CASES:
        polar = [row for row in records if row["case"] == label]
        low, high = next((a, b) for a, b in zip(polar, polar[1:])
                         if a["cd"] <= base["cd"] <= b["cd"])
        for i in range(5):
            fraction = (base["cd"] - low["cd"]) / (high["cd"] - low["cd"])
            alpha = round(low["alpha"] + fraction * (high["alpha"] - low["alpha"]), 4)
            row = trial(label, alpha, design, forebody, grid["high"],
                        path / label / f"equal-drag-{i + 1}")
            if 0 <= base["cd"] - row["cd"] <= TOLERANCE:
                break
            if row["cd"] < base["cd"]:
                low = row
            else:
                high = row
        else:
            if abs(base["cd"] - row["cd"]) > TOLERANCE:
                raise ValueError(f"Could not resolve baseline drag for {label}: {row}")
        row["target_cd"] = base["cd"]
        row["delta_cd"] = row["cd"] - base["cd"]
        row["delta_cl"] = row["cl"] - base["cl"]
        row["delta_lift_kn"] = row["delta_cl"] * screen.reference.Q * design.reference.area_m2 / 1000
        output.append(row)
        print(row, flush=True)
    with (path/"equal_drag.csv").open("w", newline="", encoding="ascii") as stream:
        writer = csv.DictWriter(stream, list(output[0]))
        writer.writeheader()
        writer.writerows(output)


if __name__ == "__main__":
    main(sys.argv[1])
