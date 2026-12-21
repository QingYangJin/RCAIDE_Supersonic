"""Generate a near-wall mesh for the selected low-speed outer shape."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

import numpy as np

from batch import MPI, ROOT, SOURCE, SU2
from reduce import config, read_case

# Reuse the repository near-wall prism generator and its validity checks.
driver = ROOT.parents[1] / "Ma35_V4_CST_NSGA2" / "check_compromise.py"
src = driver.read_text(encoding="utf-8")
geom_path = SOURCE.parents[1] / "tagged-source-surface.npz"
provenance = json.loads((SOURCE.parents[1] / "geometry.json").read_text())
with np.load(geom_path) as geometry:
    vertices, faces, regions = (geometry[key] for key in ("points", "triangles", "regions"))
assert hashlib.sha256(vertices.astype("<f8").tobytes() + faces.astype("<i8").tobytes() +
                      regions.astype("S32").tobytes()).hexdigest() == provenance["geometry_hash"]
params = {"geometry": {"hash": provenance["geometry_hash"]},
          "resolved_design": {"wing": {"moment_origin": [44.816, 0, 0],
                                      "cref": 34.8472212710228, "sref": 1200}}}
import sys
deps = driver.parent / "runs" / "compromise-dependencies"
sys.path[:0] = [str(deps), str(ROOT.parent / "tail-junction-deps")]
dll_path = deps / "gmsh-4.15.2.data/data/lib"
dll = os.add_dll_directory(str(dll_path))
os.environ["PATH"] = str(dll_path) + os.pathsep + os.environ["PATH"]

def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")

from hashlib import sha256
import re
namespace = dict(globals(), OUTPUT=ROOT, inputs=lambda: (None, params, vertices, faces))
begin, end = src.index("def layer_stack"), src.index("def solve(")
exec(compile(src[begin:end], str(driver), "exec"), namespace)

attempts = ((40000, False),) if "--native-extrusion" in sys.argv else ((64000, True), (40000, True))
for count, collar in attempts:
    label = f"rans-mesh-{count}" + ("" if collar else "-native")
    try:
        namespace["build_mesh"](label, 10, None, 1.2, count, False, 0, False, "vtk",
                                22, False, collar, .025, True, True)
    except Exception as exc:
        print("MESH FAILED", label, repr(exc), flush=True)
        continue
    mesh_info = json.loads((ROOT / label / "mesh.json").read_text())
    assert mesh_info["prisms"] > 0 and mesh_info["nonpositive_minSICN"] == 0
    print("RANS MESH READY", label, mesh_info["prisms"], flush=True)
    break
else:
    raise SystemExit("No valid near-wall prism mesh")

settings = config(ROOT / "m0319-a200" / "case.cfg")
settings.pop("MARKER_EULER")
settings.update(SOLVER="RANS", KIND_TURB_MODEL="SA", VISCOSITY_MODEL="SUTHERLAND",
                INIT_OPTION="TD_CONDITIONS", REYNOLDS_LENGTH="34.8472212710228",
                MARKER_HEATFLUX="( airframe, 0.0 )", CFL_REDUCTION_TURB="0.3",
                CONV_NUM_METHOD_FLOW="ROE", CFL_NUMBER="1.0",
                MESH_FILENAME="fluid.su2", ITER="1050")
target = ROOT / "m0319-a200-rans-pilot"
target.mkdir(exist_ok=False)
os.link(ROOT / label / "fluid.su2", target / "fluid.su2")
(target / "case.cfg").write_text("".join(f"{key}= {value}\n" for key, value in settings.items()),
                                 encoding="ascii")
with (target / "solver.log").open("w") as stdout, (target / "solver.err").open("w") as stderr:
    run = subprocess.run([str(MPI), "-n", "4", str(SU2), "-t", "1", "case.cfg"],
                         cwd=target, stdout=stdout, stderr=stderr,
                         creationflags=subprocess.CREATE_NO_WINDOW)
print("RANS", run.returncode, read_case(target), flush=True)
