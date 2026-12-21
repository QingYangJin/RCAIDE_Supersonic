from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import argparse
import csv
import json
import importlib
import os
import subprocess
import sys

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
BASE = OUT / 'ma25-cruise-nsga-wing-20261205/cases/wing-d18672a4b5531'
sys.path[:0] = [str(OUT.parent), str(OUT/'ma25-low-cruise-wing-20261205')]
import numpy as np
from scipy.spatial import cKDTree
import trimesh
import run_wing as wing

wing.HERE = wing.study.HERE = HERE
SOURCE = json.loads((BASE/'geometry.json').read_text())
BASE_ANGLES = SOURCE['wing_local_incidence_deg']
BASE_TAIL = SOURCE['tail']
CASES = {
    'baseline-remesh': (BASE_ANGLES, {}),
    'tail-plus-1deg': (BASE_ANGLES, dict(incidence=BASE_TAIL['incidence']+1)),
    'tail-minus-1deg': (BASE_ANGLES, dict(incidence=BASE_TAIL['incidence']-1)),
    'tail-half-reflex': (BASE_ANGLES, dict(reflex=BASE_TAIL['reflex']/2)),
    'tail-plus-1deg-outer-washout': (
        [*BASE_ANGLES[:2], BASE_ANGLES[2]-.45, BASE_ANGLES[3]],
        dict(incidence=BASE_TAIL['incidence']+1)),
}

def generate(name, angles, overrides):
    folder = HERE/name
    folder.mkdir(exist_ok=True)
    g = wing.gb
    front, cargo, body, junction, foil, *_ = g.load_baseline()
    ref = g.VspWing(**json.loads((g.SOURCE/'geometry.json').read_text())['geometry']['wing'])
    x,y,z = ref.leading[0]
    junction = replace(junction, wing_root_x_m=x, wing_root_y_m=y, wing_root_z_m=z)
    tail = dict(BASE_TAIL, **overrides)
    airframe = importlib.import_module(g.generate_airframe.__module__)
    original = airframe._pitch_wing
    def apply_four_stations(planform, stations, increments):
        if not np.allclose(increments[:3], angles[:3], rtol=0, atol=1e-10):
            raise ValueError(f"Unexpected station angles: {increments}")
        return original(planform, stations, tuple(angles))
    airframe._pitch_wing = apply_four_stations
    try:
        model,_ = g.generate_airframe(front,cargo,body,junction,foil,
            vsp_wing=ref, airfoil_directory=folder, chordwise_points=121,
            fairing_spanwise_points=65, tail_surfaces=g.design_surfaces(tail),
            join_tail_roots=True, forebody_incidence_deg=SOURCE['forebody_incidence_deg'],
            wing_incidence_deg=(angles[0], *(a-angles[0] for a in angles[1:3])))
    finally:
        airframe._pitch_wing = original

    mesh = trimesh.Trimesh(model.vertices, model.faces, process=False)
    if not mesh.is_volume or mesh.euler_number != 2 or not mesh.is_watertight:
        raise ValueError('Expected one closed airframe')
    prefixes = ['forebody','ventral_fin']
    if angles == BASE_ANGLES:
        prefixes.extend(['main_wing','wing_body_fairing'])
    matches = {}
    with np.load(BASE/'tagged-source-surface.npz') as b:
        for prefix in prefixes:
            aa=model.vertices[np.unique(model.faces[np.char.startswith(model.regions,prefix)])]
            bb=b['points'][np.unique(b['triangles'][np.char.startswith(b['regions'],prefix)])]
            h=max(cKDTree(aa).query(bb)[0].max(), cKDTree(bb).query(aa)[0].max())
            if h > 2e-6:
                raise ValueError(f'Unexpected {prefix} movement: {h}')
            matches[prefix] = h
    mesh.export(folder/'airframe.stl')
    np.savez_compressed(folder/'tagged-source-surface.npz',
                        points=model.vertices,triangles=model.faces,regions=model.regions)
    (folder/'geometry.json').write_text(json.dumps(dict(tail=tail,
        wing_local_incidence_deg=angles,wetted_m2=float(mesh.area),
        geometry_hash=model.geometry_hash,protected_surface_change_m=matches),indent=2))

def mesh_only(name, threads):
    import mesh
    mesh.HERE = mesh.SOURCE = HERE/name
    original = mesh.gmsh.option.setNumber
    def option(key, value):
        value = {"General.NumThreads":threads,"Mesh.OptimizeThreshold":.003}.get(key, value)
        original(key,value)
    mesh.gmsh.option.setNumber=option
    mesh.build("airframe","coarse",skin_decimation_error=.00005)

def mesh_case(name):
    folder = HERE/name
    record = folder/'airframe/coarse/mesh.json'
    if not record.exists():
        for threads in (4,1):
            with (folder/f'mesh-{threads}threads.log').open('a') as log:
                try:
                    proc=subprocess.run([sys.executable,'-B',__file__,'--mesh',name,str(threads)],
                        cwd=HERE,stdout=log,stderr=subprocess.STDOUT,timeout=240)
                except subprocess.TimeoutExpired:
                    print('MESH TIMEOUT',name,threads,flush=True)
                    continue
            if proc.returncode==0:
                break
    data=json.loads(record.read_text())
    if data['nonpositive_volume'] or data['nonpositive_minSICN'] or data['geometry']['components'] != 1:
        raise ValueError(f'Invalid volume mesh: {name}')
    print('MESH READY',name,data['volume_elements'],flush=True)

def run_case(name, alpha, ranks, iters):
    rec=wing.run(name,alpha,ranks,iters)
    print('RESULT',name,alpha,rec.get('stable'),rec.get('cl'),rec.get('cd_p'),rec.get('cfz'),flush=True)

if __name__ == '__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--mesh',nargs=2)
    p.add_argument('--cases',nargs='+',default=[name for name in CASES if name != 'baseline-remesh'])
    p.add_argument('--angles',nargs='+',type=float,default=[3.8,5.0])
    p.add_argument('--ranks',type=int,default=4)
    p.add_argument('--iterations',type=int,default=375)
    p.add_argument('--extra-incidence',type=float)
    args=p.parse_args()
    if args.mesh:
        mesh_only(args.mesh[0],int(args.mesh[1]))
    else:
        if args.extra_incidence is not None:
            CASES['tail-trim-confirm'] = (BASE_ANGLES, dict(incidence=args.extra_incidence))
            if 'tail-trim-confirm' not in args.cases:
                args.cases.append('tail-trim-confirm')
        for name in args.cases:
            if not (HERE/name/'geometry.json').exists():
                generate(name,*CASES[name])
                print('GEOMETRY READY',name,flush=True)
        with ThreadPoolExecutor(max_workers=min(4,len(args.cases))) as pool:

            def solve_design(name):
                mesh_case(name)
                with ThreadPoolExecutor(max_workers=min(2,len(args.angles))) as inner:
                    results = [inner.submit(run_case,name,a,args.ranks,args.iterations) for a in args.angles]
                    for result in results:
                        result.result()
            results = [pool.submit(solve_design,n) for n in args.cases]
            for r in results:
                r.result()



