"""Build matched full-span exterior tetrahedral meshes from the approved shells."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
RCAIDE = HERE.parents[1]
SOURCE = HERE.parent / "ma35-v4-cst-v-tail-stability-check-20261129"
DEPS = RCAIDE / "Ma35_V4_CST_NSGA2/runs/compromise-dependencies"
MESH_LIB = HERE.parent / "tail-junction-deps"
PREP = HERE.parent / "ma35-v4-joined-tail-roots/prepare_meshing_skin.py"
sys.path.insert(0, str(DEPS))
dll_path = DEPS / "gmsh-4.15.2.data/data/lib"
dll_handle = os.add_dll_directory(str(dll_path))
os.environ["PATH"] = str(dll_path) + os.pathsep + os.environ["PATH"]
import gmsh


def build(variant, level, skin_decimation_error=None):
    folder = HERE / variant / level
    folder.mkdir(parents=True, exist_ok=True)
    source = SOURCE / (variant + ".stl")
    skin = folder / "skin.stl"
    clipper = importlib.util.spec_from_file_location("skin", PREP)
    prep = importlib.util.module_from_spec(clipper)
    clipper.loader.exec_module(prep)
    kwargs = {} if skin_decimation_error is None else {"max_error": skin_decimation_error}
    receipt = prep.prepare(source, skin, MESH_LIB, **kwargs)
    if skin_decimation_error is not None:
        receipt["skin_decimation_error_m"] = skin_decimation_error
    receipt["source_sha256"] = hashlib.file_digest(source.open("rb"), "sha256").hexdigest()
    (folder / "skin.json").write_text(json.dumps(receipt, indent=2))

    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.NumThreads", 6)
        gmsh.option.setNumber("Mesh.Algorithm3D", 10)
        gmsh.option.setNumber("Mesh.Optimize", 1)
        gmsh.option.setNumber("Mesh.OptimizeThreshold", 0.1)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
        gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
        gmsh.merge(str(skin))
        gmsh.model.mesh.removeDuplicateNodes()
        [(dim, body)] = gmsh.model.getEntities(2)
        geo = gmsh.model.geo
        low = (-310., -310., -310.)
        high = (410., 310., 310.)
        x0, y0, z0 = low
        x1, y1, z1 = high
        points = [geo.addPoint(x, y, z) for x,y,z in (
            (x0,y0,z0), (x1,y0,z0), (x1,y1,z0), (x0,y1,z0),
            (x0,y0,z1), (x1,y0,z1), (x1,y1,z1), (x0,y1,z1))]
        lines = [geo.addLine(points[i], points[j]) for i,j in (
            (0,1),(1,2),(2,3),(3,0),(4,5),(5,6),(6,7),(7,4),
            (0,4),(1,5),(2,6),(3,7))]
        faces = [(-4,-3,-2,-1),(5,6,7,8),(1,10,-5,-9),
                 (2,11,-6,-10),(3,12,-7,-11),(4,9,-8,-12)]
        box = [geo.addPlaneSurface([geo.addCurveLoop(
            [lines[abs(i)-1] * (1 if i>0 else -1) for i in face])])
            for face in faces]
        fluid = geo.addVolume([geo.addSurfaceLoop(box), geo.addSurfaceLoop([body])])
        geo.synchronize()
        gmsh.model.addPhysicalGroup(2, [body], name="airframe")
        gmsh.model.addPhysicalGroup(2, box, name="farfield")
        gmsh.model.addPhysicalGroup(3, [fluid], name="fluid")
        field = gmsh.model.mesh.field
        factor = {"coarse": 1., "refined": 0.69}[level]
        patches = []
        for limits, h, transition in (
            ((-7, 109, -30, 30, -13, 13), 2.3, 48),
            ((-2, 94, -28, 28, -9, 9), 1.1, 15),
            ((73, 96, -10, 10, -4, 9), 0.62, 7),
        ):
            tag = field.add("Box")
            for name, value in zip(("XMin","XMax","YMin","YMax","ZMin","ZMax"), limits):
                field.setNumber(tag, name, value)
            for name, value in (("VIn",h*factor),("VOut",68*factor),("Thickness",transition)):
                field.setNumber(tag, name, value)
            patches.append(tag)
        minimum = field.add("Min")
        field.setNumbers(minimum, "FieldsList", patches)
        field.setAsBackgroundMesh(minimum)
        gmsh.model.mesh.generate(3)
        tags = gmsh.model.mesh.getElements(3, fluid)[1][0]
        qual = np.asarray(gmsh.model.mesh.getElementQualities(tags, "minSICN"))
        volumes = np.asarray(gmsh.model.mesh.getElementQualities(tags, "volume"))
        boundary_elements = {}
        for name, surfaces in (("airframe", [body]), ("farfield", box)):
            boundary_elements[name] = sum(sum(map(len,gmsh.model.mesh.getElements(2,t)[1])) for t in surfaces)
        expected = np.prod(np.subtract(high, low)) - receipt["volume_m3"]
        mesh_receipt = {
            "variant": variant, "level": level, "geometry": receipt,
            "farfield_box_m": [low, high], "volume_elements": len(tags),
            "volume_relative_error": float((volumes.sum()-expected)/expected),
            "minimum_signed_inverse_condition_number": float(qual.min()),
            "minSICN_percentiles": np.quantile(qual,[0.01,0.10,0.50]).tolist(),
            "nonpositive_minSICN": int((qual<=0).sum()),
            "nonpositive_volume": int((volumes<=0).sum()),
            "boundary_elements": boundary_elements,
        }
        (folder / "mesh.json").write_text(json.dumps(mesh_receipt, indent=2))
        if np.any(qual <= 0) or np.any(volumes <= 0) or abs(volumes.sum() - expected) > expected*1e-7:
            raise ValueError(mesh_receipt)
        gmsh.write(str(folder / "fluid.su2"))
        print(json.dumps(mesh_receipt, indent=2), flush=True)
    finally:
        gmsh.finalize()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=("with-v-tail","without-v-tail"))
    parser.add_argument("--level", choices=("coarse","refined"), default="coarse")
    args = parser.parse_args()
    build(args.variant, args.level)

