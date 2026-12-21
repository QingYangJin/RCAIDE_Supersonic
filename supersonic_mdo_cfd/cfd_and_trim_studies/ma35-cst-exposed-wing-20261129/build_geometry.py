"""Replay the approved CST shell and build a larger exposed-wing variant."""
import csv
import json
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
import sys

import numpy as np
import trimesh
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
OUTPUTS = HERE.parent
RCAIDE = OUTPUTS.parent
sys.path.insert(0, str(RCAIDE))
sys.path.append(str(OUTPUTS / "tail-junction-deps"))

from ma25_mvp.airframe import BodyCST, CargoBox, Junction, generate_airframe, vsp_references
from ma25_mvp.geometry import GeometryConfig
from ma25_mvp.vsp_baseline import VspWing, read_v4_tail
from ma25_mvp.wing_cst import WingCST

BASELINE = OUTPUTS / "ma35-v4-no-tail-surfaces"
STABILITY = OUTPUTS / "cst-stability-recalculation-20261129"
TARGET_AREA = 1200


def load_baseline():
    params = json.loads((BASELINE / "parameters.json").read_text())
    geometry = json.loads((BASELINE / "geometry_checks.json").read_text())
    comparison = OUTPUTS / "ma35-v4-geometry-comparison-20261129/wing_tail_stations.csv"
    with comparison.open(encoding="utf-8-sig", newline="") as stream:
        rows = [r for r in csv.DictReader(stream) if r["surface"] == "main_wing"]
    leading = tuple(tuple(float(r[f"LE_CST_{axis}_m"]) for axis in "xyz") for r in rows)
    chords = tuple(float(r["chord_CST_m"]) for r in rows)
    wing = VspWing(leading, chords, TARGET_AREA, geometry["wing_reference_span_m"],
                   geometry["wing_reference_chord_m"], (0., 0., 0.), {})
    source = RCAIDE.parents[1] / "Projects/Models/Ma35v4.vsp3"
    source_hash = sha256(source.read_bytes()).hexdigest()
    approved = json.loads((STABILITY / "approved-geometry.json").read_text())
    if source_hash != approved["vsp_tail_source_sha256"]:
        raise ValueError("The V-tail source no longer matches the approved case")
    tails, _ = read_v4_tail(source, source_hash)
    vertical = tuple(t for t in tails if t.name == "vertical_tail")
    if len(vertical) != 1:
        raise ValueError("Expected the approved external V-tail family")
    envelope, _, _ = vsp_references(source)
    return (GeometryConfig(**params["forebody"], vertical_envelope=envelope),
            CargoBox(**geometry["cargo_envelope"]),
            BodyCST(**params["fuselage"]), Junction(**params["junction"]),
            WingCST(**params["wing_cst"]), wing, vertical)


def area(stations, chords):
    return float(np.diff(stations[:, 1]) @ (chords[:-1] + chords[1:]))


def changes(original, y, area_target=None):
    base = np.asarray(original.leading)
    stations = np.vstack((original.section(y), base[1:]))
    chords = np.r_[np.interp(y, base[:, 1], original.chords), original.chords[1:]]
    if area_target is not None:
        growth_shape = np.array([0., 1., .45, 0.])
        added_chord = growth_shape * (area_target - area(stations, chords)) / area(stations, growth_shape)
        # Place 75% of each chord increment ahead of the original leading edge.
        # This keeps the enlarged midspan trailing edge inside the aircraft length.
        stations[:, 0] -= .75 * added_chord
        chords += added_chord
    return replace(original, leading=tuple(map(tuple, stations)), chords=tuple(chords))


def build(config, wing, tail=()):
    front, cargo, body, junction, foil, _, _ = config
    x, y, z = wing.leading[0]
    junction = replace(junction, wing_root_x_m=x, wing_root_y_m=y, wing_root_z_m=z)
    model, _ = generate_airframe(
        front, cargo, body, junction, foil, vsp_wing=wing, airfoil_directory=HERE,
        chordwise_points=121, fairing_spanwise_points=65,
        tail_surfaces=tail, join_tail_roots=bool(tail),
    )
    return model, junction


def measure(model):
    p = model.vertices[model.faces]
    normals = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]) / 2
    fields = {}
    for name in ("main_wing", "wing_body_fairing"):
        n = normals[model.regions == name]
        fields[name] = dict(projected_skin_area_m2=float(abs(n[:, 2]).sum() / 2),
                            wetted_area_m2=float(np.linalg.norm(n, axis=1).sum()))
    return fields


def export(name, model, wing, junction, foil):
    output = HERE / name
    output.mkdir(exist_ok=True)
    shape = trimesh.Trimesh(vertices=model.vertices, faces=model.faces, process=False)
    if not shape.is_watertight or not shape.is_winding_consistent or shape.euler_number != 2:
        raise ValueError(f"{name} must be one closed, consistently oriented shell")
    shape.export(output / "with-v-tail.stl")
    np.savez_compressed(output / "tagged-source-surface.npz",
                        points=model.vertices, triangles=model.faces, regions=model.regions)
    record = dict(geometry_hash=model.geometry_hash,
                  sref_m2=TARGET_AREA,
                  wing=asdict(wing), junction=asdict(junction), airfoil=asdict(foil),
                  areas=measure(model), bounds_m=shape.bounds.tolist(),
                  volume_m3=model.volume_m3, wet_area_m2=model.wetted_area_m2,
                  cargo_vertical_clearance_m=model.cargo_vertical_margin_m,
                  cargo_lateral_clearance_m=model.cargo_lateral_margin_m,
                  open_edges=0, nonmanifold_edges=0, tail_root_checks=model.tail_root_checks)
    (output / "geometry.json").write_text(json.dumps(record, indent=2))
    return record


def main():
    config = load_baseline()
    _, _, _, junction, foil, original, tail = config
    baseline_wing = changes(original, junction.wing_root_y_m)
    model, junction = build(config, baseline_wing, tail)
    with np.load(STABILITY / "with-v-tail/tagged-source-surface.npz") as approved:
        for region in np.unique(model.regions):
            actual = model.vertices[np.unique(model.faces[model.regions == region])]
            expected = approved["points"][np.unique(approved["triangles"][approved["regions"] == region])]
            distance = max(cKDTree(expected).query(actual)[0].max(),
                           cKDTree(actual).query(expected)[0].max())
            print(f"Baseline {region} point distance: {distance:.3g} m", flush=True)
            if distance > 2e-3:
                raise ValueError(f"Baseline replay differs from {region} by {distance} m")
    baseline = export("baseline", model, baseline_wing, junction, foil)
    attempts = []
    selected = None
    for y in (4.50, 4.65, 4.80, 5.00, 5.20, 5.40, 5.60, 5.80):
        for target in (None, TARGET_AREA):
            wing = changes(original, y, target)
            row = dict(root_y_m=y, requested_area_m2=target,
                       wing_planform_m2=area(np.asarray(wing.leading), np.asarray(wing.chords)))
            try:
                model, connection = build(config, wing)
                row.update(status="passed", areas=measure(model))
                if target is not None and selected is None:
                    joined, connection = build(config, wing, tail)
                    selected = export("enlarged", joined, wing, connection, foil)
            except ValueError as exc:
                row.update(status="rejected", reason=str(exc))
            attempts.append(row)
            print(row, flush=True)
    (HERE / "geometry_comparison.json").write_text(json.dumps(
        dict(baseline=baseline, enlarged=selected, attempts=attempts), indent=2))
    if selected is None:
        raise ValueError("No candidate reached the target area and passed geometric checks")


if __name__ == "__main__":
    main()
