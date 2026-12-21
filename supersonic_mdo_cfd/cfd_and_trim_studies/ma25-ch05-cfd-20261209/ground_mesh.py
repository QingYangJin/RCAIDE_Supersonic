"""Build a moving-air inviscid ground-effect pilot from the selected skin."""
import math
import sys

import numpy as np
import trimesh

from batch import ROOT, SOURCE, solve

sys.path.insert(0, str(ROOT.parent / "cst-stability-recalculation-20261129"))
from mesh import gmsh


def ground_mesh(pitch, sink):
    folder = ROOT / f"shape-ground-p{pitch:g}-s{sink:g}"
    folder.mkdir(exist_ok=False)
    skin = trimesh.load_mesh(SOURCE / "skin.stl", process=False)
    x, _, z = skin.vertices.T.copy()
    t = math.radians(pitch)
    skin.vertices[:, 0] = 57 + (x-57)*math.cos(t) + (z+7)*math.sin(t)
    skin.vertices[:, 2] = -(x-57)*math.sin(t) + (z+7)*math.cos(t) - sink
    clearance = float(skin.vertices[:, 2].min())
    if clearance <= 0:
        raise ValueError(f"Ground intersects airframe by {-clearance:.3f} m")
    skin.export(folder / "skin.stl")
    gmsh.initialize()
    try:
        for key, value in dict(NumThreads=3).items():
            gmsh.option.setNumber(f"General.{key}", value)
        for key, value in dict(Algorithm3D=10, Optimize=1, OptimizeThreshold=.003,
                               MeshSizeExtendFromBoundary=0, MeshSizeFromPoints=0,
                               MeshSizeFromCurvature=0).items():
            gmsh.option.setNumber(f"Mesh.{key}", value)
        gmsh.merge(str(folder / "skin.stl"))
        gmsh.model.mesh.removeDuplicateNodes()
        [(_, body)] = gmsh.model.getEntities(2)
        geo = gmsh.model.geo
        x0, y0, z0, x1, y1, z1 = -310, -310, 0, 410, 310, 310
        points = [geo.addPoint(*xyz) for xyz in
                  ((x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),
                   (x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1))]
        lines = [geo.addLine(points[i], points[j]) for i,j in
                 ((0,1),(1,2),(2,3),(3,0),(4,5),(5,6),(6,7),(7,4),(0,4),(1,5),(2,6),(3,7))]
        polygons = [(-4,-3,-2,-1),(5,6,7,8),(1,10,-5,-9),(2,11,-6,-10),(3,12,-7,-11),(4,9,-8,-12)]
        outer = [geo.addPlaneSurface([geo.addCurveLoop(
                  [lines[abs(i)-1]*(1 if i>0 else -1) for i in polygon])])
                 for polygon in polygons]
        volume = geo.addVolume([geo.addSurfaceLoop(outer),geo.addSurfaceLoop([body])])
        geo.synchronize()
        gmsh.model.addPhysicalGroup(2, [body], name="airframe")
        gmsh.model.addPhysicalGroup(2, outer[1:], name="farfield")
        gmsh.model.addPhysicalGroup(2, outer[:1], name="ground")
        gmsh.model.addPhysicalGroup(3, [volume], name="fluid")
        field = gmsh.model.mesh.field
        patches = []
        for limits, size, transition in (
            ((-7, 109, -32, 32, 0, 18), 2.3, 48),
            ((-2, 94, -29, 29, 0, 10), 1.2, 15),
            ((38, 92, -29, 29, 0, 2.5), .6, 6)):
            tag = field.add("Box")
            for label, value in zip(("XMin","XMax","YMin","YMax","ZMin","ZMax"), limits):
                field.setNumber(tag, label, value)
            for label, value in (("VIn",size),("VOut",68),("Thickness",transition)):
                field.setNumber(tag, label, value)
            patches.append(tag)
        minimum = field.add("Min")
        field.setNumbers(minimum, "FieldsList", patches)
        field.setAsBackgroundMesh(minimum)
        gmsh.model.mesh.generate(3)
        tags = gmsh.model.mesh.getElements(3, volume)[1][0]
        quality = np.asarray(gmsh.model.mesh.getElementQualities(tags, "minSICN"))
        volumes = np.asarray(gmsh.model.mesh.getElementQualities(tags, "volume"))
        if quality.min() <= 0 or volumes.min() <= 0:
            raise ValueError("Ground mesh has inverted cells")
        expected = (x1-x0)*(y1-y0)*(z1-z0) - abs(skin.volume)
        if abs(volumes.sum() - expected) > 1e-7 * expected:
            raise ValueError("Unexpected ground mesh fluid volume")
        out = folder / "fluid.su2"
        gmsh.write(str(out))
        print("GROUND MESH", folder.name, "min_clearance_m", clearance,
              "cells", len(tags), "min_sicn", quality.min(), flush=True)
    finally:
        gmsh.finalize()
    a = math.radians(pitch)
    dx = 44.816 - 57
    reference_x = 57 + dx*math.cos(a) + 7*math.sin(a)
    reference_z = -dx*math.sin(a) + 7*math.cos(a) - sink
    return out, {"REF_ORIGIN_MOMENT_X": str(reference_x), "REF_ORIGIN_MOMENT_Z": str(reference_z)}


if __name__ == "__main__":
    for pitch in (0., 5.):
        mesh, reference = ground_mesh(pitch, .45)
        solve(f"m0288-ground-p{pitch:g}", ROOT / "m0288-a500",
              dict(reference, AOA="0.0", MARKER_SYM="( ground )"), mesh=mesh, ranks=3)
