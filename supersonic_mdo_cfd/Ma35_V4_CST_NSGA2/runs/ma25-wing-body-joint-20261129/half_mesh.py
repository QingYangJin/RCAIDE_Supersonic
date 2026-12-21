"""Build a symmetry-plane Euler mesh from the paired wing-body skins."""
import argparse
import json
import os
import sys

import numpy as np
from joint import PROJECT, activate, cfd, config_geometry


def halve(variant, level, wall_target, size_factor):
    folder = activate(variant) / level
    folder.mkdir(exist_ok=True)
    dependencies = PROJECT / "runs" / "compromise-dependencies"
    sys.path.insert(0, str(dependencies))
    os.environ["PATH"] = str(dependencies / "gmsh-4.15.2.data/data/lib") + os.pathsep + os.environ["PATH"]
    import gmsh
    import pyvista as pv

    _, metadata, vertices, faces = cfd.inputs()
    if level.startswith('half-param'):
        surface_source = config_geometry(variant, 55, 27)
        vertices, faces = surface_source.vertices, surface_source.faces
    keep = (vertices[faces, 1] >= -1e-10).all(axis=1)
    used, indices = np.unique(faces[keep], return_inverse=True)
    half_points = vertices[used].copy()
    half_points[np.abs(half_points[:, 1]) < 1e-10, 1] = 0
    half_faces = indices.reshape(-1, 3)
    surface = pv.PolyData(half_points, np.c_[np.full(len(half_faces), 3), half_faces].ravel())
    reduced = surface if wall_target >= len(half_faces) else surface.decimate_pro(1 - wall_target / len(half_faces), preserve_topology=True,
                                   splitting=False, boundary_vertex_deletion=False)
    points = np.asarray(reduced.points, dtype=float)
    faces = reduced.faces.reshape(-1, 4)[:, 1:]
    edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    edges, counts = np.unique(edges, axis=0, return_counts=True)
    boundary = edges[counts == 1]
    ring = np.unique(boundary)
    assert np.all(points[ring, 1] == 0) and np.count_nonzero(points[:, 1] == 0) == len(ring)
    adjacency = {v: [] for v in ring}
    for a, b in boundary:
        adjacency[a].append(b)
        adjacency[b].append(a)
    assert all(len(pair) == 2 for pair in adjacency.values())
    loop = [int(ring[0]), int(adjacency[ring[0]][0])]
    for _ in range(len(ring)-2):
        loop.append(next(int(v) for v in adjacency[loop[-1]] if v != loop[-2]))
    assert len(set(loop)) == len(ring) and loop[0] in adjacency[loop[-1]]
    directions = np.random.default_rng(6741).normal(size=(len(points), 3))
    directions[ring] = 0
    points = points + 5e-8 * directions
    lower = points.min(0) - [180., 0., 180.]
    upper = points.max(0) + [261., 180., 180.]

    gmsh.initialize()
    try:
        gmsh.model.add("wing_body_half")
        geo = gmsh.model.geo
        cad_ring = [geo.addPoint(*points[v], 0) for v in loop]
        ring_curves = [geo.addLine(a, b) for a, b in zip(cad_ring, cad_ring[1:] + cad_ring[:1])]
        geo.synchronize()
        wall = gmsh.model.addDiscreteEntity(2, 101, ring_curves)
        corners = [geo.addPoint(*[upper[j] if k & (1 << j) else lower[j] for j in range(3)],
                                36 * size_factor) for k in range(8)]
        quads = [(0, 4, 6, 2), (1, 3, 7, 5), (0, 1, 5, 4),
                 (2, 6, 7, 3), (0, 2, 3, 1), (4, 5, 7, 6)]
        outer_surfaces, lines = [], {}
        for i, quad in enumerate(quads):
            curves = []
            for a, b in zip(quad, quad[1:] + quad[:1]):
                key = min(a, b), max(a, b)
                if key not in lines:
                    lines[key] = geo.addLine(corners[key[0]], corners[key[1]])
                curves.append(lines[key] if a < b else -lines[key])
            loops = [geo.addCurveLoop(curves)]
            if i == 2:
                loops.append(geo.addCurveLoop(ring_curves))
            outer_surfaces.append(geo.addPlaneSurface(loops))
        volume = geo.addVolume([geo.addSurfaceLoop([*outer_surfaces, wall])])
        geo.synchronize()
        gmsh.model.addPhysicalGroup(2, [wall], name="airframe")
        gmsh.model.addPhysicalGroup(2, [outer_surfaces[2]], name="symmetry")
        gmsh.model.addPhysicalGroup(2, [s for i, s in enumerate(outer_surfaces) if i != 2],
                                    name="farfield")
        gmsh.model.addPhysicalGroup(3, [volume], name="fluid")
        for option, value in {"General.NumThreads": 4, "Mesh.Algorithm3D": 10,
                              "Mesh.Optimize": 1, "Mesh.MeshSizeMin": .16 * size_factor,
                              "Mesh.MeshSizeMax": 36 * size_factor,
                              "Mesh.MeshSizeExtendFromBoundary": 0}.items():
            gmsh.option.setNumber(option, value)
        field = gmsh.model.mesh.field
        block = field.add("Box")
        for name, val in dict(VIn=4.5 * size_factor, VOut=36 * size_factor,
                              XMin=-32, XMax=157, YMin=-52, YMax=52, ZMin=-38,
                              ZMax=38, Thickness=48).items():
            field.setNumber(block, name, val)
        field.setAsBackgroundMesh(block)
        gmsh.option.setNumber("General.Verbosity", 2)
        for curve in ring_curves:
            gmsh.model.mesh.setTransfiniteCurve(curve, 2)
        gmsh.model.mesh.generate(2)
        node_map = np.empty(len(points), dtype=np.uint64)
        for vertex, endpoint in zip(loop, cad_ring):
            node_map[vertex] = gmsh.model.mesh.getNodes(0, endpoint)[0].item()
        interior = np.setdiff1d(np.arange(len(points)), ring)
        start = gmsh.model.mesh.getMaxNodeTag() + 1
        node_map[interior] = np.arange(start, start+len(interior), dtype=np.uint64)
        gmsh.model.mesh.addNodes(2, wall, node_map[interior], points[interior].ravel())
        gmsh.model.mesh.addElementsByType(wall, 2, [], node_map[faces].ravel())
        gmsh.option.setNumber("Mesh.MeshOnlyEmpty", 1)
        gmsh.model.mesh.generate(3)
        tags = gmsh.model.mesh.getElementsByType(4, volume)[0]
        quality = np.asarray(gmsh.model.mesh.getElementQualities(tags, "minSICN"))
        if (quality <= 0).any():
            gmsh.model.mesh.optimize("Netgen", force=True, niter=2, dimTags=[(3, volume)])
            tags = gmsh.model.mesh.getElementsByType(4, volume)[0]
            quality = np.asarray(gmsh.model.mesh.getElementQualities(tags, "minSICN"))
        assert len(tags) and not (quality <= 0).any()
        assert len(gmsh.model.mesh.getElementsByType(2, wall)[0]) == len(faces)
        gmsh.write(str(folder / "fluid.su2"))
        state = {"geometry_hash": metadata["geometry"]["hash"], "tetrahedra": len(tags),
                 "airframe_triangles": len(faces), "nodes": len(gmsh.model.mesh.getNodes()[0]),
                 "size_multiplier": size_factor, "nonpositive_minSICN": 0,
                 "minSICN_quantiles": np.quantile(quality, [0, .01, .05, .5, 1]).tolist(),
                 "symmetry_plane_y": 0, "wall_target": wall_target}
        (folder / "mesh.json").write_text(json.dumps(state, indent=2), encoding="utf8")
        print(state, flush=True)
    finally:
        gmsh.finalize()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=("baseline", "modified"))
    parser.add_argument("level")
    parser.add_argument("wall_target", type=int)
    parser.add_argument("size_factor", type=float)
    args = parser.parse_args()
    halve(args.variant, args.level, args.wall_target, args.size_factor)





