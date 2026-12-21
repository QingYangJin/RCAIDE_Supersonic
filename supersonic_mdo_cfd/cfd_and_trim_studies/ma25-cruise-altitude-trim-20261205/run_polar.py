"""Run pressure polars for the Ma25 station-76 cruise altitude screen."""
import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
FIXED = OUT / 'ma25-fixed-tail-20261201'
TAIL = OUT / 'ma25-vtail-aft-small-20261201'
LAYOUT = OUT / 'ma25-cg-layout-station76-20261202'
sys.path.insert(0, str(FIXED))
from geometry_build import build, design_surfaces
sys.path.insert(0, str(OUT / 'ma35-m02-incidence-limited-20261130'))
import study

study.HERE = HERE
study.exp.VARIANT = 'airframe'

def folder(delta):
    return HERE / f'elevator{delta:+05.2f}'

def geometry(delta):
    target = folder(delta)
    cruise = json.loads((LAYOUT / 'performance-76-summary.json').read_text())['cruise']
    params = json.loads((TAIL / 'area-165-aft-3-inc-18/design.json').read_text())
    params.update(incidence=cruise['trim_incidence_deg'], tail_deflection=delta)
    if not (target / 'geometry.json').is_file():
        print('GEOMETRY', delta, flush=True)
        build(target, design_surfaces(params))
    (target / 'design.json').write_text(json.dumps(params, indent=2))
    if os.environ.get("MA25_MESH_OPTIMIZE_THRESHOLD"):
        import mesh
        original = mesh.gmsh.option.setNumber
        def set_option(name, value):
            threshold = float(os.environ["MA25_MESH_OPTIMIZE_THRESHOLD"])
            if name == "Mesh.OptimizeThreshold":
                value = threshold
            if name == "Mesh.Optimize" and threshold == 0:
                value = 0
            original(name, value)
        mesh.gmsh.option.setNumber = set_option
    if "MA25_MESH_SKIN_TOL" in os.environ:
        import mesh
        mesh.HERE = mesh.SOURCE = target
        mesh.build("airframe","coarse",skin_decimation_error=float(os.environ["MA25_MESH_SKIN_TOL"]))
    else:
        study.geom.build_mesh(target)
    print('MESH', delta, flush=True)

def run(delta, angles, ranks, workers, iterations=280):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda a: study.run_case(folder(delta), 3.5, a, iterations, ranks), angles))
    if not all(x['stable'] for x in results):
        raise SystemExit('Pressure run did not meet convergence criteria')

if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('delta', type=float)
    p.add_argument('angles', type=float, nargs='+')
    p.add_argument('--ranks', type=int, default=3)
    p.add_argument('--workers', type=int, default=2)
    p.add_argument('--iterations', type=int, default=280)
    args = p.parse_args()
    geometry(args.delta)
    run(args.delta, args.angles, args.ranks, args.workers,args.iterations)
