"""Integrate SU2 restart pressures over the physical wall and record case checks."""
import csv
import json
import re
import struct

import numpy as np
from scipy.spatial import cKDTree

from joint import OUTPUT, VARIANTS, Q, WEIGHT

SREF = 1231.
FORCE = Q * SREF
GAMMA = 1.4
ALPHAS = (2, 3, 4)
FRICTION_LENGTH = {"forebody_lower": 24., "forebody_upper": 24.,
                   "forebody_transition": 4.5, "fuselage": 66.,
                   "main_wing": 22., "wing_body_fairing": 22.}


def wall_triangles(path):
    with path.open(encoding="ascii") as mesh:
        for line in mesh:
            if line.split("=")[0].strip() == "MARKER_TAG" and line.split("=")[1].strip() == "airframe":
                count = int(next(mesh).split("=")[1])
                data = np.array([np.fromstring(next(mesh), sep=" ", dtype=int) for _ in range(count)])
                assert np.all(data[:, 0] == 5)
                return data[:, 1:4]
    raise ValueError(f"{path}: missing airframe marker")


def skin_friction(area):
    """Project convention: fully turbulent compressible flat plate, wet areas by region."""
    speed = 1046.95
    temperature = (speed / 3.5)**2 / (GAMMA * 287.05)
    density = 2 * Q / speed**2
    viscosity = 1.458e-6 * temperature**1.5 / (temperature + 110.4)
    return sum(wet * .455 / (np.log10(density * speed * FRICTION_LENGTH[name] / viscosity)**2.58
               * (1 + .144 * 3.5**2)**.65) for name, wet in area.items()) / SREF


def pressure_on_wall(directory, triangles, area_divisor):
    with (directory / "restart.dat").open("rb") as binary:
        magic, fields, nodes, _, _ = struct.unpack("<5i", binary.read(20))
        assert magic == 535532 and fields == 8
        labels = [binary.read(33).split(b"\0")[0].decode() for _ in range(fields)]
        assert labels[3:] == ["Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy"]
        values = np.fromfile(binary, dtype="<f8", count=fields*nodes).reshape(nodes, fields)
    pressure = (GAMMA - 1) * (values[:, 7] - .5 * np.sum(values[:, 4:7]**2, axis=1) / values[:, 3])
    p_inf = 1 / (3.5**2 * GAMMA)
    cp = (pressure - p_inf) * 2
    surface = values[triangles, :3]
    normals = np.cross(surface[:, 1] - surface[:, 0], surface[:, 2] - surface[:, 0]) / 2
    # The exported marker can have either winding. Closing at y=0 adds zero
    # signed-volume contribution because the symmetry plane passes through the origin.
    signed_volume = np.einsum("ij,ij->", surface[:, 0], normals) / 3
    if abs(signed_volume) < 1e-10:
        raise ValueError(f"{directory}: cannot determine wall triangle orientation")
    forces = -np.sign(signed_volume) * normals * np.mean(cp[triangles], axis=1)[:, None] / area_divisor
    return surface.mean(axis=1), forces


def extract():
    rows, region_rows = [], []
    for variant in VARIANTS:
        folder = OUTPUT / variant
        geom = json.loads((folder / "geometry.json").read_text(encoding="utf8"))["geometry"]
        friction = skin_friction(geom["wetted_area_by_region_m2"])
        original = np.load(folder / "airframe.npz")
        source_regions = original["regions"]
        centroids = original["vertices"][original["faces"]].mean(axis=1)
        tree = cKDTree(centroids)
        for level in sorted(folder.iterdir()):
            if not (level / "mesh.json").exists():
                continue
            mesh = json.loads((level / "mesh.json").read_text())
            half = "symmetry_plane_y" in mesh
            triangles = wall_triangles(level / "fluid.su2")
            for result in sorted(level.glob("*/result.json")):
                status = json.loads(result.read_text())
                directory = result.parent
                final = status.get("last_history")
                if not final or status["exit_code"]:
                    continue
                radians = np.deg2rad(status["alpha"])
                drag_axis = np.array((np.cos(radians), 0., np.sin(radians)))
                lift_axis = np.array((-np.sin(radians), 0., np.cos(radians)))
                log = (directory / "solver.log").read_text(errors="replace")
                volume_ratio = re.search(r"CV Sub-Volume Ratio\|\s*[^|]+\|\s*([^|]+)\|", log)
                cl, cd = final["CL"], final["CD"]
                estimated_total = cd + friction if cd >= .0005 else None
                rows.append({"variant": variant, "level": level.name, "alpha_deg": status["alpha"],
                             "order": status["order"], "flux": status["flux"], "cells": mesh["tetrahedra"], "wall": mesh["airframe_triangles"],
                             "iterations": status["iterations"], "nonphysical_points": status["nonphysical_points"],
                             "log_rms_density": final["rms[Rho]"],
                             "last50_dcl": status["last_50_span"]["CL"],
                             "last50_dcd": status["last_50_span"]["CD"],
                             "cv_subvolume_ratio_max": float(volume_ratio.group(1)) if volume_ratio else None,
                             "Cs": final["CSF"], "Cl": cl, "Cd_pressure": cd, "Cm_y_origin": final["CMy"],
                             "pressure_only_ratio_diagnostic": cl/cd if cd > 0 else None,
                             "estimated_cf_drag": friction,
                             "pressure_plus_friction_diagnostic": estimated_total,
                             "lift_to_estimated_drag_diagnostic": cl / estimated_total if estimated_total else None,
                             "lift_kN": cl * FORCE / 1000, "lift_required_kN": WEIGHT / 1000,
                             "lift_shortfall_kN": (WEIGHT - cl*FORCE) / 1000, "lift_req_pct": 100*cl*FORCE/WEIGHT})
                if not (directory / "restart.dat").exists():
                    continue
                centers, forces = pressure_on_wall(directory, triangles, SREF / (2 if half else 1))
                regions = source_regions[tree.query(centers, workers=4)[1]]
                integrated = forces.sum(axis=0)
                integrated_cl, integrated_cd = integrated @ lift_axis, integrated @ drag_axis
                rows[-1]["Cl_wall_integral_delta"] = integrated_cl - cl
                rows[-1]["Cd_wall_integral_delta"] = integrated_cd - cd
                for name in np.unique(regions):
                    force = forces[regions == name].sum(axis=0)
                    region_rows.append({"variant": variant, "level": level.name, "alpha_deg": status["alpha"],
                                        "order": status["order"], "flux": status["flux"], "region": name, "Cl": force @ lift_axis,
                                        "Cd_pressure": force @ drag_axis,
                                        "Cl_integral_delta": integrated_cl - cl,
                                        "Cd_integral_delta": integrated_cd - cd})
    return rows, region_rows


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=list(dict.fromkeys(key for row in rows for key in row)))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    cases, components = extract()
    write_csv(OUTPUT / "polar-and-lift-balance.csv", cases)
    write_csv(OUTPUT / "pressure-by-region-diagnostic.csv", components)
    print(f"Exported {len(cases)} cases and {len(components)} surface contributions")



