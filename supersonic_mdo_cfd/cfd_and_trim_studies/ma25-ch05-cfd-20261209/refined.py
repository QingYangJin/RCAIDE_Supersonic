import argparse
import os
import sys
import time

from batch import ROOT, SOURCE, solve
from reduce import read_case

sys.path.insert(0, str(ROOT.parent / "cst-stability-recalculation-20261129"))
import mesh

parser = argparse.ArgumentParser()
parser.add_argument("--existing-mesh", action="store_true")
args = parser.parse_args()

shape = ROOT / "shape-clean-refined"
if not args.existing_mesh:
    shape.mkdir(exist_ok=False)
    os.link(SOURCE.parents[1] / "airframe.stl", shape / "airframe.stl")
    mesh.SOURCE = mesh.HERE = shape
    original = mesh.gmsh.option.setNumber
    def set_option(key, value):
        return original(key, {"General.NumThreads": 3, "Mesh.OptimizeThreshold": .003}.get(key, value))
    mesh.gmsh.option.setNumber = set_option
    mesh.build("airframe", "refined", skin_decimation_error=.00005)

refined_mesh = shape / "airframe" / "refined" / "fluid.su2"
for name in ("m350-a463", "m350-a550", "m350-a630"):
    for _ in range(360):
        if read_case(ROOT / name)["state"] in ("PASSED_WINDOW", "FAILED_WINDOW"):
            break
        time.sleep(10)
    solve(name + "-refined", ROOT / name, {"ITER": "1100"}, mesh=refined_mesh, ranks=4)
