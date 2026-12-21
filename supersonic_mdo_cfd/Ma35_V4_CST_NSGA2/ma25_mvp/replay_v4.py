"""Rebuild a selected Pareto design from its resolved input record."""

import argparse
import json
from pathlib import Path

import numpy as np

from .airframe_cli import _write_stl
from .optimize_v4 import (
    BodyCST, CargoBox, Design, GeometryConfig, Junction, VerticalEnvelope, VspWing,
    WingCST, _write_json, inspect_joins,
)


def replay(run_directory, candidate_id):
    records = json.loads((run_directory / "pareto_parameters.json").read_text(encoding="utf-8"))
    candidate = next((row for row in records if row["id"] == candidate_id), None)
    if candidate is None:
        raise ValueError(f"ID {candidate_id} is absent from the refined Pareto set")
    saved = candidate["resolved_design"]
    forebody = dict(saved["forebody"])
    forebody["vertical_envelope"] = VerticalEnvelope(**forebody["vertical_envelope"])
    design = Design(GeometryConfig(**forebody), CargoBox(**saved["cargo"]),
                    BodyCST(**saved["body"]), Junction(**saved["junction"]),
                    WingCST(**saved["airfoil"]), VspWing(**saved["wing"]))
    output = run_directory / "replay" / str(candidate_id)
    output.mkdir(parents=True, exist_ok=False)
    joins = {}

    def capture(*patches):
        joins.update(inspect_joins(*patches))

    model, _ = design.assemble(output / "airfoils", capture)
    if model.geometry_hash != candidate["geometry"]["geometry_hash"]:
        raise ValueError("Replayed geometry hash differs from the optimizer record")
    np.savez_compressed(output / "airframe.npz", vertices=model.vertices,
                        faces=model.faces, regions=model.regions)
    _write_stl(output / "airframe.stl", model)
    _write_json(output / "geometry_checks.json",
                {**candidate["geometry"], "geometry_hash": model.geometry_hash, "joins": joins})
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--id", type=int, required=True)
    args = parser.parse_args()
    print(replay(args.run.resolve(), args.id))


if __name__ == "__main__":
    main()
