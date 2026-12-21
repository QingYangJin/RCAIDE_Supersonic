"""Audit signed tetrahedron volumes and mean ratios in ASCII Gmsh 2.2 files."""

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree


def read_mesh(path):
    with path.open() as stream:
        if next(stream).strip() != "$MeshFormat" or next(stream).split()[:2] != ["2.2", "0"]:
            raise ValueError("Expected ASCII Gmsh 2.2")
        for line in stream:
            if line.strip() == "$Nodes":
                break
        nodes = {}
        for _ in range(int(next(stream))):
            tag, *coords = next(stream).split()
            nodes[int(tag)] = list(map(float, coords))
        for line in stream:
            if line.strip() == "$Elements":
                break
        tets, aircraft = [], []
        for _ in range(int(next(stream))):
            fields = next(stream).split()
            tags_end = 3 + int(fields[2])
            if fields[1] == "4":
                tets.append(list(map(int, fields[tags_end:])))
            elif fields[1] == "2" and fields[3] == "1":
                aircraft.append(list(map(int, fields[tags_end:])))
    if not tets or not aircraft:
        raise ValueError("Expected tetrahedra and physical surface 1 (AIRCRAFT)")
    return (np.array([[nodes[tag] for tag in tet] for tet in tets]),
            np.array([[nodes[tag] for tag in face] for face in aircraft]))


def audit(mesh, airframe):
    points, boundary = read_mesh(mesh)
    volume = np.einsum("ij,ij->i", points[:, 1] - points[:, 0],
                       np.cross(points[:, 2] - points[:, 0],
                                points[:, 3] - points[:, 0])) / 6
    edge_square_sum = sum(np.einsum("ij,ij->i", edge, edge)
                          for i in range(4) for j in range(i)
                          for edge in [points[:, i] - points[:, j]])
    mean_ratio = 12 * np.power(3 * np.abs(volume), 2 / 3) / edge_square_sum
    poor = mean_ratio < 0.01
    centers = points.mean(axis=1)
    with np.load(airframe) as skin:
        triangles = skin["vertices"][skin["faces"]]
        tree = cKDTree(triangles.mean(axis=1))
        _, nearby = tree.query(centers[poor])
        by_region = dict(Counter(skin["regions"][nearby].tolist()))
    body_volume = abs(np.einsum("ij,ij->", boundary[:, 0],
                               np.cross(boundary[:, 1], boundary[:, 2])) / 6)
    expected_volume = 140 * 104 * 62 - body_volume
    return {
        "mesh": mesh.name,
        "tetrahedra": len(volume),
        "nonpositive_signed_volume": int(np.count_nonzero(volume <= 0)),
        "nonpositive_cell_centers_m": centers[volume <= 0].tolist(),
        "minimum_cell_volume_m3": float(volume.min()),
        "fluid_volume_m3": float(volume.sum()),
        "expected_box_minus_aircraft_m3": float(expected_volume),
        "fluid_volume_error_m3": float(volume.sum() - expected_volume),
        "tet_mean_ratio_min": float(mean_ratio.min()),
        "tet_mean_ratio_p01": float(np.quantile(mean_ratio, 0.01)),
        "tet_mean_ratio_below_0_01": int(poor.sum()),
        "poor_cells_by_nearest_surface_triangle_center": by_region,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesh", type=Path)
    parser.add_argument("--airframe", type=Path, default=Path("airframe.npz"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(audit(args.mesh, args.airframe), indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(result + "\n", encoding="utf-8")
    print(result)
