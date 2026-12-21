"""Direct wing-incidence screen on the existing Ma25 low-cruise tail/body."""
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from statistics import mean
import csv
import json
import os
import sys
import numpy as np
from scipy.spatial import cKDTree
import trimesh

HERE=Path(__file__).resolve().parent
OUT=HERE.parent
PREV=OUT/'ma25-cruise-45deg-20261205'
sys.path.insert(0,str(OUT/'ma25-fixed-tail-20261201'))
import geometry_build as gb
sys.path.insert(0,str(OUT/'ma35-m02-incidence-limited-20261130'))
import study
study.HERE=HERE
study.exp.VARIANT='airframe'

DESIGNS={
    'outboard': (3.,3.,2.30),
    'graded': (3.,2.75,2.65),
    'uniform275': (2.75,2.75,2.75),
    'root275': (2.75,3.,3.),
}
def geometry(tag):
    p=HERE/tag
    p.mkdir(exist_ok=True)
    src_design=json.loads((PREV/'main-zero/design.json').read_text())
    old=OUT/'ma25-cruise-altitude-trim-20261205'/'elevator+0.00'
    root,kink,tip=DESIGNS[tag]
    assert max(map(abs,(root,kink,tip))) <= 3.
    front, cargo, body, junction, foil, _, _ = gb.load_baseline()
    ref=gb.VspWing(**json.loads((gb.SOURCE/'geometry.json').read_text())['geometry']['wing'])
    x,y,z=ref.leading[0]
    junction=replace(junction,wing_root_x_m=x,wing_root_y_m=y,wing_root_z_m=z)
    shape,_=gb.generate_airframe(front,cargo,body,junction,foil,vsp_wing=ref,airfoil_directory=p,
                   chordwise_points=121,fairing_spanwise_points=65,
                   forebody_incidence_deg=-.5,wing_incidence_deg=(root,kink-root,tip-root),
                   tail_surfaces=gb.design_surfaces(src_design),join_tail_roots=True)
    solid=trimesh.Trimesh(shape.vertices,shape.faces,process=False)
    if not solid.is_volume or solid.euler_number != 2:
        raise RuntimeError('Expected one closed airframe')
    def tagged(pts,ts,rs,n):
        sel=np.char.startswith(rs,n)
        return pts[np.unique(ts[sel])]
    with np.load(old/'tagged-source-surface.npz') as a:
        for name in ('forebody_upper','forebody_lower','forebody_transition','vertical_tail','ventral_fin'):
            u=tagged(shape.vertices,shape.faces,shape.regions,name)
            v=tagged(a['points'],a['triangles'],a['regions'],name)
            d=max(cKDTree(u).query(v)[0].max(),cKDTree(v).query(u)[0].max())
            if d>2e-6:
                raise RuntimeError(f'Moved protected surface {name}, {d:g} m')
    solid.export(p/'airframe.stl')
    np.savez_compressed(p/'tagged-source-surface.npz',points=shape.vertices,triangles=shape.faces,regions=shape.regions)
    meta=dict(wing_local_incidence_deg=(root,kink,tip,tip),
              station_y_m=[float(x) for x in ref.semispan_stations] if hasattr(ref,'semispan_stations') else [float(a[1]) for a in ref.leading],
              relative_twist_deg=(kink-root,tip-root),forebody_incidence_deg=-.5,
              tail=src_design, wetted_m2=float(solid.area),geometry_hash=shape.geometry_hash)
    (p/'geometry.json').write_text(json.dumps(meta,indent=2))

def remesh(tag):
    p=HERE/tag
    import mesh
    mesh.HERE=mesh.SOURCE=p
    orig=mesh.gmsh.option.setNumber
    def set_opt(k,v):
        orig(k,.003 if k=="Mesh.OptimizeThreshold" else v)
    mesh.gmsh.option.setNumber=set_opt
    mesh.build('airframe','coarse',skin_decimation_error=.00005)

def run(tag,a,ranks,iters):
    target=HERE/tag
    res=study.run_case(target,3.5,a,iters,ranks)
    c=study.case_path(target,3.5,a)
    if not res.get("stable") or res.get("cm_span",1) > 3e-4:
        return res
    with (c/'history.csv').open(newline='') as f:
        r=csv.reader(f,skipinitialspace=True)
        names=[x.strip() for x in next(r)]
        rows=list(r)[-30:]
    res=dict(res,cfz=mean(float(row[names.index('CFz')]) for row in rows),
             rms_rho_last=float(rows[-1][names.index('rms[Rho]')]))
    (c/'result.json').write_text(json.dumps(res,indent=2))
    return res

def launch(tag,args):
    if args.geometry and not (HERE/tag/'airframe/coarse/fluid.su2').exists():
        if not (HERE/tag/'geometry.json').exists():
            geometry(tag)
        remesh(tag)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        return list(pool.map(lambda a:run(tag,a,args.ranks,args.iters),args.angles))

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('tag',choices=DESIGNS)
    parser.add_argument('--angles',nargs='+',type=float,default=[4.3,4.7])
    parser.add_argument('--ranks',type=int,default=3)
    parser.add_argument('--iters',type=int,default=375)
    parser.add_argument('--workers',type=int,default=2)
    parser.add_argument('--geometry',action='store_true')
    args=parser.parse_args()
    for r in launch(args.tag,args):
        print(r,flush=True)
