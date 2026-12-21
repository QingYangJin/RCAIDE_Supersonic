"""Build and sample sealed elevon and independently deflected V-tail shapes."""
import argparse
from dataclasses import replace
import inspect
import json
import math
import sys

import numpy as np
import trimesh

from batch import ROOT, SOURCE, solve
from tail_cases import build_tail_case, load_builder

SELECTED = SOURCE.parents[1]


def with_elevon(folder, right, left, baseline):
    baseline_builder = load_builder()
    g = baseline_builder.wing.gb
    wing = json.loads((g.SOURCE / "geometry.json").read_text())["geometry"]["wing"]
    stations, chords = np.asarray(wing["leading"]), np.asarray(wing["chords"])
    # Same sealed elevon sizing as the previous conceptual control study.
    start, chord_fraction, taper_length, area = 6.25, .80, .40, 68.4
    knots = np.linspace(start, 18., 2351)
    local_chord = np.interp(knots, stations[:, 1], chords)
    areas = np.r_[0., np.cumsum((1 - chord_fraction) *
                                (local_chord[:-1] + local_chord[1:]) * np.diff(knots))]
    if areas[-1] < area:
        raise ValueError("Could not attain the specified elevon area")
    end = np.interp(area, areas, knots)
    with np.load(baseline / "tagged-source-surface.npz") as data:
        points, faces, regions = (data[name] for name in ("points", "triangles", "regions"))
    nodes = np.unique(faces[regions == "main_wing"])
    signed_y = points[nodes, 1]
    y = abs(signed_y)
    hinge = (np.interp(y, stations[:, 1], stations[:, 0]) +
             chord_fraction * np.interp(y, stations[:, 1], chords))
    span_taper = np.sin(np.pi/2*np.clip(np.minimum(y-start, end-y) / taper_length, 0, 1))**2
    angle = np.radians(np.where(signed_y >= 0, right, left)) * span_taper
    downstream = np.maximum(0, points[nodes, 0] - hinge)
    points[nodes, 0] += downstream * (np.cos(angle) - 1)
    points[nodes, 2] -= downstream * np.sin(angle)
    shape = trimesh.Trimesh(points, faces, process=False)
    if not shape.is_volume or shape.euler_number != 2:
        raise ValueError("Elevon deformation did not preserve a closed outer skin")
    folder.mkdir(exist_ok=True)
    shape.export(folder / "airframe.stl")
    (folder / "elevon.json").write_text(json.dumps(dict(
        right_deg=right, left_deg=left, positive="trailing edge down",
        hinge_chord_fraction=chord_fraction, span_start_m=start, span_end_m=float(end),
        allocated_projected_area_m2=area), indent=2))
    baseline_builder.mesh_only(folder.name, 3)


def tail_pair(folder, right, left):
    builder = load_builder()
    from ma25_mvp import tail_attachment

    # The stock union mirrors one surface grid. Keep its intersection checks and
    # union logic and supply a separate grid inside the existing side loop.
    before = """        right = surface.surface_grid()
        if np.min(right[..., 1]) <= 0:
            raise ValueError(f"Mirrored {surface.name} shells cross the symmetry plane")
        right, check = extend_root(right, body, center_z)
        checks[surface.name] = check
        for side, reflection in (("right", 1), ("left", -1)):
            skins = right * [1, reflection, 1]"""
    after = """        checks[surface.name] = {}
        for side, reflection in (("right", 1), ("left", -1)):
            half = (replace(surface, ruddervator_deg=deflection_by_side[side])
                    if surface.name == "vertical_tail" else surface)
            grid = half.surface_grid()
            if np.min(grid[..., 1]) <= 0:
                raise ValueError(f"Tail shell {surface.name} crosses the symmetry plane")
            grid, check = extend_root(grid, body, center_z)
            checks[surface.name].update({side+"_"+key: val for key, val in check.items()})
            skins = grid * [1, reflection, 1]"""
    original = tail_attachment.union_tail_shells
    implementation = inspect.getsource(original)
    if implementation.count(before) != 1:
        raise RuntimeError("Tail attachment implementation changed")
    namespace = dict(vars(tail_attachment), deflection_by_side={"right": right, "left": left})
    exec(compile(implementation.replace(before, after), inspect.getsourcefile(original),
                 "exec"), namespace)
    tail_attachment.union_tail_shells = namespace["union_tail_shells"]
    selected = json.loads((SELECTED / "geometry.json").read_text())
    try:
        builder.generate(folder.name, selected["wing_local_incidence_deg"], selected["tail"])
    finally:
        tail_attachment.union_tail_shells = original
    (folder/"deflection.json").write_text(json.dumps({"ruddervator_right_deg":right,
        "ruddervator_left_deg":left, "positive":"trailing edge up"}, indent=2))
    builder.mesh_only(folder.name, 3)


def parse():
    parser = argparse.ArgumentParser()
    parser.add_argument("family", choices=("tail", "elevon"))
    parser.add_argument("right", type=float)
    parser.add_argument("left", type=float)
    parser.add_argument("--mesh-only", action="store_true")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse()
    label = f"{args.family}-r{args.right:+g}-l{args.left:+g}"
    folder = ROOT / ("shape-" + label)
    if not (folder/"airframe"/"coarse"/"fluid.su2").exists():
        if args.family == "tail":
            tail_pair(folder, args.right, args.left)
        else:
            with_elevon(folder, args.right, args.left, SELECTED)
    if not args.mesh_only:
        for base in ("m0288-a500", "m0319-a200"):
            solve(f"{base}-{label}", ROOT / base, {},
                  mesh=folder/"airframe"/"coarse"/"fluid.su2", ranks=3)
