"""Build and run paired Ma25 wing-body CFD cases for the 1.5% section change."""
import argparse
import json
import os
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
import sys

import numpy as np

OUTPUT = Path(__file__).resolve().parent
PROJECT = OUTPUT.parents[1]
sys.path.insert(0, str(PROJECT))
from check_compromise import inputs as replay_inputs
import check_compromise as cfd
from ma25_mvp.optimize_v4 import inspect_joins
from ma25_mvp.wing import Flow
from ma25_mvp.wing_cst import WingCST, chord_stations
from nsga2.model import design_at

MACH = 3.5
Q = 18463.
SPEED = 1046.95
WEIGHT = Q * 710.6094 * .2737
THICKNESS = .015
VARIANTS = ("baseline", "modified")
LEVELS = {"medium": (32000, .74), "fine": (50000, .60),
          "survey": (20000, .86)}
SU2_PATHS = (
    Path("D:/Program Files/CFD/SU2-v8.5.0-win64-mpi/win64-mpi/bin/SU2_CFD.exe"),
    cfd.SU2,
)


@dataclass(frozen=True)
class MountedSection(WingCST):
    incidence_deg: float = 0.
    nose_scale: float = 1.

    def ordinates(self, x):
        x = np.asarray(x, dtype=float)
        upper, lower = super().ordinates(x)
        camber = (upper + lower) / 2 - x * np.tan(np.deg2rad(self.incidence_deg))
        half_thickness = (upper - lower) / 2
        half_thickness *= 1 - (1 - self.nose_scale) * np.maximum(1 - x / .25, 0)**3
        return np.array((camber + half_thickness, camber - half_thickness))


def flow(mach, alpha):
    return Flow(mach, alpha, (SPEED / MACH)**2 / (1.4 * 287.05), 2 * Q / SPEED**2)


def config_geometry(variant, chord, span):
    return section_geometry(variant, chord, span)[0]

def section_geometry(variant, chord=121, span=65):
    receipt, reference_params, _, _ = replay_inputs()
    source = design_at(receipt["point"])
    dense_x = np.linspace(0., 1., 10001)
    upper, lower = source.airfoil.ordinates(dense_x)
    camber = (np.asarray(source.airfoil.upper) + np.asarray(source.airfoil.lower)) / 2
    half = (np.asarray(source.airfoil.upper) - np.asarray(source.airfoil.lower)) / 2
    half *= THICKNESS / np.max(upper - lower)
    incidence, nose_scale = (1., .7) if variant == "modified" else (0., 1.)
    foil = MountedSection(tuple(camber + half), tuple(camber - half),
                          incidence_deg=incidence, nose_scale=nose_scale)
    design = replace(source, airfoil=foil)
    upper, lower = foil.ordinates(dense_x)
    assert np.isclose(np.max(upper - lower), THICKNESS, rtol=0, atol=1e-12)
    folder = OUTPUT / variant
    folder.mkdir(exist_ok=True)
    joins = {}

    def capture(*args):
        joins.update(inspect_joins(*args))

    from ma25_mvp.airframe import generate_airframe
    surface, vehicle = generate_airframe(
        design.forebody, design.cargo, design.body, design.junction, design.airfoil,
        airfoil_directory=folder / "airfoils", vsp_wing=design.wing, chordwise_points=chord,
        fairing_spanwise_points=span, inspect_joins=capture,
    )
    return surface, vehicle, foil, joins, receipt, reference_params, folder, upper, lower


def make_geometry(variant):
    (surface, vehicle, foil, joins, receipt, reference_params, folder,
     upper, lower) = section_geometry(variant)
    incidence, nose_scale = foil.incidence_deg, foil.nose_scale
    path = folder / "airframe.npz"
    np.savez_compressed(path, vertices=surface.vertices, faces=surface.faces, regions=surface.regions)
    import trimesh
    triangle_surface = trimesh.Trimesh(vertices=surface.vertices, faces=surface.faces, process=False)
    if not triangle_surface.is_watertight or not triangle_surface.is_winding_consistent:
        raise ValueError("The assembled CFD skin is not a consistently oriented watertight shell")
    triangle_surface.export(folder / "airframe.stl")
    wing = vehicle.wings.main_wing
    stations = np.array([s.origin[0] for s in wing.segments.values()]) + wing.origin[0]
    chords = np.array([wing.chords.root * s.root_chord_percent for s in wing.segments.values()])
    exposed_area = float(np.sum(np.diff(stations[:, 1]) * (chords[1:] + chords[:-1])))
    triangles = surface.vertices[surface.faces]
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    face_area = np.linalg.norm(cross, axis=1) / 2
    region_area = {str(region): float(face_area[surface.regions == region].sum())
                   for region in np.unique(surface.regions)}
    metadata = {"geometry": {"hash": surface.geometry_hash, "faces": len(surface.faces),
                             "area_m2": surface.wetted_area_m2, "volume_m3": surface.volume_m3,
                             "projected_exposed_wing_area_m2": exposed_area,
                             "wetted_area_by_region_m2": region_area,
                             "cargo_vertical_clearance_m": surface.cargo_vertical_margin_m,
                             "cargo_lateral_clearance_m": surface.cargo_lateral_margin_m,
                             "joins": joins},
                "source_geometry_hash": receipt["geometry"]["hash"],
                "resolved_design": reference_params["resolved_design"],
                "wing_modification": {"t_c_max": float(np.max(upper-lower)),
                                      "incidence_increment_deg": incidence,
                                      "leading_edge_radius_ratio": nose_scale**2,
                                      "leading_edge_shape_blend_x_c": .25,
                                      "forebody_geometry_held_fixed": True}}
    cfd.write_json(folder / "geometry.json", metadata)
    print(variant, metadata["geometry"], flush=True)


def activate(variant):
    folder = OUTPUT / variant
    metadata = json.loads((folder / "geometry.json").read_text(encoding="utf8"))
    with np.load(folder / "airframe.npz") as data:
        vertices, faces, regions = (data[key] for key in ("vertices", "faces", "regions"))
    digest = sha256(vertices.astype("<f8").tobytes() + faces.astype("<i8").tobytes()
                    + regions.astype("S32").tobytes()).hexdigest()
    if digest != metadata["geometry"]["hash"]:
        raise ValueError("Geometry provenance check failed")
    cfd.OUTPUT = folder
    cfd.inputs = lambda: (None, metadata, vertices, faces)
    cfd.Flow = flow
    cfd.SU2 = next(path for path in SU2_PATHS if path.is_file())
    return folder


def build_mesh(variant, level):
    folder = activate(variant)
    dependencies = PROJECT / "runs" / "compromise-dependencies"
    library = dependencies / "gmsh-4.15.2.data" / "data" / "lib"
    sys.path.insert(0, str(dependencies))
    os.environ["PATH"] = str(library) + os.pathsep + os.environ["PATH"]
    faces, scale = LEVELS[level]
    cfd.build_mesh(level, 10, None, scale, faces, False, 5e-8, False, "vtk", 0,
                   False, False, .2)
    meta = folder / level / "mesh.json"
    result = json.loads(meta.read_text(encoding="utf8"))
    if result["nonpositive_minSICN"]:
        cfd.build_mesh(level, 10, "Netgen", scale, faces, False, 5e-8, False, "vtk", 0,
                       False, False, .2)
        result = json.loads(meta.read_text(encoding="utf8"))
    if result["nonpositive_minSICN"]:
        raise RuntimeError(f"{variant} {level} has invalid cell quality")
    print(variant, level, result["tetrahedra"], result["airframe_triangles"], flush=True)


def solve(variant, level, alpha, ranks, threads, iterations, second_order=False,
          restart=None):
    activate(variant)
    cfd.solve(level, MACH, alpha, iterations, ranks, second_order, threads,
              4. if second_order else 5., "wing-body", restart_case=restart,
              adaptive_cfl=8. if second_order else 14.)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("geometry", "mesh", "solve"))
    parser.add_argument("variant", choices=VARIANTS)
    parser.add_argument("--level", default="medium", choices=tuple(LEVELS))
    parser.add_argument("--alpha", type=float, default=4.)
    parser.add_argument("--ranks", type=int, default=2)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--iterations", type=int, default=220)
    parser.add_argument("--second-order", action="store_true")
    parser.add_argument("--restart")
    args = parser.parse_args()
    if args.task == "geometry":
        make_geometry(args.variant)
    elif args.task == "mesh":
        build_mesh(args.variant, args.level)
    else:
        solve(args.variant, args.level, args.alpha, args.ranks, args.threads,
              args.iterations, args.second_order, args.restart)


