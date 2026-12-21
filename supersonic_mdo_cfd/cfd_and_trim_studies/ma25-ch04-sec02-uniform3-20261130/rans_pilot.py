"""Near-wall mesh and adiabatic SA pilot on the approved airframe."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np

run = Path(__file__).resolve().parent
rcaide = run.parents[1]
get_deps = rcaide / "Ma35_V4_CST_NSGA2/runs/compromise-dependencies"
sys.path[:0] = [str(rcaide / "Ma35_V4_CST_NSGA2")]
if (get_deps / "gmsh-4.15.2.data/data/lib").exists():
    dll = os.add_dll_directory(str(get_deps / "gmsh-4.15.2.data/data/lib"))
src = rcaide / "Ma35_V4_CST_NSGA2/check_compromise.py"
src_body = src.read_text(encoding="utf-8")
start, end = src_body.index("def layer_stack"), src_body.index('if __name__ == "__main__":')
import re
import subprocess
import time
config = json.loads((run / "evidence.json").read_text(encoding="utf-8"))
reference = config["solver_reference"]
parameters = {
    "geometry": {"hash": config["geometry_hash"]},
    "resolved_design": {"wing": {"moment_origin": [reference["moment_x_m"], 0, 0],
        "cref": reference["length_m"], "sref": reference["area_m2"]}}
}
with np.load(run / "tagged-source-surface.npz") as data:
    points, faces = data["points"], data["triangles"]

sys.path.insert(0, str(run.parent / "ma35-m02-incidence-limited-20261130"))
import study
import mesh
su2 = study.exp.solve.SU2
gas_temperature = 222.65
gas_density = reference["dynamic_pressure_pa"] / (.5*1.4*3.5**2*287.05*gas_temperature)
def flow(_mach, _alpha):
    return SimpleNamespace(temperature_k=gas_temperature, density_kg_m3=gas_density)
def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")
namespace = dict(globals(), OUTPUT=run, Flow=flow, SU2=su2,
                 MPI=Path("C:/Program Files/Microsoft MPI/Bin/mpiexec.exe"),
                 inputs=lambda: (None, parameters, points, faces))
exec(compile(src_body[start:end], str(src), "exec"), namespace)
failures = []
for count, layers, cap, algorithm in ((80000, 20, .025, 10), (24000, 20, .025, 10), (None, 16, .025, 10)):
    mesh_id = f"mesh-rans-{count}-{layers}"
    try:
        if not (run / mesh_id / "mesh.json").exists():
            namespace["build_mesh"](mesh_id, algorithm, None, 1.0, count, False, 0.,
                                    False, "vtk", layers, False, True, cap, True, True)
        namespace["solve"](mesh_id, 3.5, 4.5, 280, 8, False, 1, 1.2, "sa-airframe",
                           flux="ROE", turbulence="SA")
        break
    except Exception as exc:
        failures.append({"mesh": mesh_id, "failure": str(exc)})
        write_json(run / "rans-mesh-attempts-final.json", failures)
        print(mesh_id, exc, flush=True)
else:
    raise SystemExit(1)


