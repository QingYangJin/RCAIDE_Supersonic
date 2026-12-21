"""Run the 1% and 1.5% CST wings at the established Ma 3.5 cruise condition."""
import csv
import json
from importlib.util import module_from_spec, spec_from_file_location
import sys
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

OUTPUT = Path(__file__).resolve().parent
reference_path = OUTPUT.parent / "cruise-wing-thickness-2pct-20261129" / "recompute.py"
reference_spec = spec_from_file_location("ma25_reference_thickness_run", reference_path)
reference_run = module_from_spec(reference_spec)
reference_spec.loader.exec_module(reference_run)


def main():
    fidelity = sys.argv[1]
    grid = reference_run.GRIDS[fidelity]
    receipt, *_ = reference_run.inputs()
    baseline = reference_run.design_at(receipt["point"])
    mesh = reference_run.forebody_grid(baseline, grid["forebody"])
    reference_run.solver.Flow = reference_run.cruise_flow
    reference_results = json.loads((Path(reference_run.__file__).resolve().parent
                                    / fidelity / "results.json").read_text(encoding="utf8"))
    assert reference_results["candidate"] == receipt["key"]
    assert reference_results["source_geometry_sha256"] == receipt["geometry"]["hash"]
    destination = OUTPUT / fidelity
    cases = dict(reference_results["results"])
    baseline_ordinates = baseline.airfoil.ordinates(reference_run.X)
    for name, target in (("wing_1p5pct", .015), ("wing_1pct", .01)):
        airfoil = reference_run.airfoil_with_thickness(baseline.airfoil, target)
        case = reference_run.run_case(replace(baseline, airfoil=airfoil), mesh, grid, destination / name)
        assert np.allclose(np.sum(baseline_ordinates, axis=0), np.sum(airfoil.ordinates(reference_run.X), axis=0),
                           rtol=0, atol=1e-14)
        assert np.isclose(case["max_t_over_c"], target, rtol=0, atol=1e-12)
        assert case["exposed_projected_area_m2"] == cases["baseline_4pct"]["exposed_projected_area_m2"]
        cases[name] = case
    data = {**reference_results, "results": cases,
            "reference_results": str(Path(reference_run.__file__).resolve().parent / fidelity / "results.json"),
            "flow": asdict(reference_run.cruise_flow(reference_run.MACH, 0))}
    (destination / "results.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
    for filename, rows in (
        ("cruise.csv", [dict(case=name, max_t_over_c=case["max_t_over_c"], **case["cruise"])
                        for name, case in cases.items()]),
        ("polar.csv", [dict(case=name, max_t_over_c=case["max_t_over_c"], **row)
                       for name, case in cases.items() for row in case["polar"]]),
    ):
        with (destination / filename).open("w", newline="", encoding="ascii") as stream:
            writer = csv.DictWriter(stream, list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    for name, case in cases.items():
        print(name, json.dumps(case["cruise"]))


if __name__ == "__main__":
    main()

