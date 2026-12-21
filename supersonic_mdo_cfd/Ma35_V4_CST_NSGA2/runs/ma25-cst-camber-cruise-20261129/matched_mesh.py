"""Deform the reference tetrahedra to the candidate wall for a paired-grid check."""
import argparse
from dataclasses import replace
import json
import shutil
from unittest.mock import patch

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import cg
from scipy.spatial import cKDTree

from optimize_camber import ALL_CANDIDATES, REFERENCE, ROOT, joint, postprocess, run_parallel


def candidate_wall(candidate):
    joint.OUTPUT = ROOT / candidate
    source = joint.config_geometry("modified", 55, 27)
    delta = np.r_[0., ALL_CANDIDATES[candidate], 0.]
    section_type = joint.MountedSection

    def section(upper, lower, **kwargs):
        foil = section_type(upper, lower, **kwargs)
        return replace(foil, upper=tuple(foil.upper + delta), lower=tuple(foil.lower + delta))

    with patch.object(joint, "MountedSection", section):
        target = joint.config_geometry("modified", 55, 27)
    np.testing.assert_array_equal(source.faces, target.faces)
    half = (source.vertices[source.faces, 1] >= -1e-10).all(axis=1)
    ids = np.unique(source.faces[half])
    assert half.sum() == 24660
    return source.vertices[ids], target.vertices[ids]


def verify_remeshed_wall(candidate, path):
    _, target = candidate_wall(candidate)
    wall = np.unique(postprocess.wall_triangles(path))
    with path.open(encoding="ascii") as mesh:
        count = next(int(line.split("=")[1]) for line in mesh if line.startswith("NPOIN"))
        points = np.array([np.fromstring(next(mesh), sep=" ")[:3] for _ in range(count)])
    distance, stations = cKDTree(target).query(points[wall], workers=4)
    assert len(wall) == len(target) == np.unique(stations).size and distance.max() < 1e-6
    return float(distance.max())


def deform(candidate, level, reverse=False):
    if reverse:
        assert candidate == "aft-minus" and level == "half-param-fine"
        base_level = ROOT / candidate / "modified" / f"{level}-remeshed"
        mesh = json.loads((base_level / "mesh.json").read_text())
        assert mesh["candidate_wall_applied"]
        target_level = ROOT / "remeshed-reference" / "modified" / f"{level}-matched"
        target_level.parent.mkdir(parents=True, exist_ok=True)
        for name in ("geometry.json", "airframe.npz"):
            shutil.copy2(REFERENCE / "modified" / name, target_level.parent / name)
    else:
        base_level = REFERENCE / "modified" / level
        target_level = ROOT / candidate / "modified" / f"{level}-matched"
    target_geometry = json.loads((target_level.parent / "geometry.json").read_text())
    target_level.mkdir(exist_ok=True)
    lines = (base_level / "fluid.su2").read_text(encoding="ascii").splitlines()
    point_header = next(i for i, line in enumerate(lines) if line.startswith("NPOIN"))
    cells = np.array([np.fromstring(line, sep=" ", dtype=int)[:5] for line in lines[2:point_header]])
    assert np.all(cells[:, 0] == 10)
    tetrahedra = cells[:, 1:]
    point_count = int(lines[point_header].split("=")[1])
    first = point_header + 1
    last = first + point_count
    points = np.array([np.fromstring(line, sep=" ") for line in lines[first:last]])
    np.testing.assert_array_equal(points[:, 3], np.arange(point_count))
    points = points[:, :3].copy()
    markers = {}
    for index in range(last, len(lines)):
        if lines[index].startswith("MARKER_TAG"):
            name = lines[index].split("=")[1].strip()
            count = int(lines[index+1].split("=")[1])
            faces = np.array([np.fromstring(line, sep=" ", dtype=int)
                              for line in lines[index+2:index+2+count]])
            assert np.all(faces[:, 0] == 5)
            markers[name] = np.unique(faces[:, 1:4])

    source, target = candidate_wall(candidate)
    if reverse:
        source, target = target, source
    wall_ids, far_ids, sym_ids = (markers[name] for name in ("airframe", "farfield", "symmetry"))
    distance, station = cKDTree(source).query(points[wall_ids], workers=4)
    mapping = (float(distance.max()), np.unique(station).size, len(source), len(wall_ids))
    assert mapping[0] < 1e-6 and mapping[1] == mapping[2] == mapping[3], mapping
    displacement = np.zeros_like(points)
    displacement[wall_ids] = target[station] - source[station]
    displacement[sym_ids, 1] = 0.

    pairs = np.array([(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)])
    edges = np.unique(np.sort(tetrahedra[:, pairs].reshape(-1, 2), axis=1), axis=0)
    a, b = edges.T
    length = np.linalg.norm(points[a] - points[b], axis=1)
    weights = 1 / np.maximum(length, .006)**2
    graph = sparse.coo_matrix((np.r_[weights, weights], (np.r_[a, b], np.r_[b, a])),
                              shape=(point_count, point_count)).tocsr()
    laplacian = sparse.csgraph.laplacian(graph).tocsr()
    fixed = np.zeros(point_count, dtype=bool)
    fixed[np.union1d(wall_ids, far_ids)] = True
    for axis in range(3):
        constrained = fixed.copy()
        if axis == 1:
            constrained[sym_ids] = True
        free = ~constrained
        prescribed = displacement[:, axis].copy()
        if np.max(np.abs(prescribed)) < 1e-12:
            continue
        interior = laplacian[free][:, free]
        rhs = -laplacian[free][:, constrained] @ prescribed[constrained]
        result, status = cg(interior, rhs, M=sparse.diags(1 / interior.diagonal()),
                            rtol=2e-7, maxiter=3000)
        assert status == 0, (axis, status)
        displacement[free, axis] = result

    deformed = points + displacement
    def six_volumes(nodes):
        tetra = nodes[tetrahedra]
        return np.einsum("ij,ij->i", np.cross(tetra[:, 1] - tetra[:, 0], tetra[:, 2] - tetra[:, 0]),
                         tetra[:, 3] - tetra[:, 0])

    original_volume = six_volumes(points)
    volume_ratio = six_volumes(deformed) / original_volume
    percentiles = np.quantile(volume_ratio, [0, .01, .5, .99, 1])
    print("Wall match max:", distance.max(), "Wall displacement m:",
          np.max(np.linalg.norm(displacement[wall_ids], axis=1)),
          "Volume ratio percentiles:", percentiles, flush=True)
    if not np.all(np.isfinite(volume_ratio)) or np.any(volume_ratio <= 0):
        raise ValueError(f"{np.count_nonzero(volume_ratio <= 0)} inverted or collapsed cells")

    def min_sicn(vertices):
        tet = vertices[tetrahedra]
        reciprocal_conditions = []
        for first_node in range(4):
            others = [i for i in range(4) if i != first_node]
            jac = (tet[:, others] - tet[:, first_node, None, :]).transpose(0, 2, 1)
            # Transform reference corner edges into those of a unit equilateral tetrahedron.
            metric = np.array([[1., .5, .5],
                               [0., np.sqrt(3)/2, np.sqrt(3)/6],
                               [0., 0., np.sqrt(2/3)]])
            singular = np.linalg.svd(jac @ np.linalg.inv(metric), compute_uv=False)
            reciprocal_conditions.append(singular[:, -1]/singular[:, 0])
        return np.min(reciprocal_conditions, axis=0)

    quality = min_sicn(deformed)
    assert np.all(quality > 0)
    lines[first:last] = ["%.17g %.17g %.17g %d" % (*xyz, i)
                         for i, xyz in enumerate(deformed)]
    (target_level / "fluid.su2").write_text("\n".join(lines) + "\n", encoding="ascii")
    mesh = json.loads((base_level / "mesh.json").read_text())
    mesh.update(geometry_hash=target_geometry["geometry"]["hash"], candidate_wall_applied=True,
                minSICN_quantiles=np.quantile(quality, [0, .01, .05, .5, 1]).tolist(),
                minSICN_quantile_method="min over corners of singular value ratio with equilateral reference",
                matched_topology_source=str(base_level), volume_ratio_quantiles=percentiles.tolist(),
                max_wall_mapping_error_m=float(distance.max()))
    (target_level / "mesh.json").write_text(json.dumps(mesh, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", choices=tuple(ALL_CANDIDATES))
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--level", choices=("half-param", "half-param-fine"), default="half-param-fine")
    parser.add_argument("--angles", type=int, nargs="+", default=[3, 4], choices=(2, 3, 4))
    args = parser.parse_args()
    deform(args.candidate, args.level, args.reverse)
    name = "remeshed-reference" if args.reverse else args.candidate
    raise SystemExit(bool(run_parallel([("solve", name, f"{args.level}-matched", alpha)
                                        for alpha in args.angles])))

