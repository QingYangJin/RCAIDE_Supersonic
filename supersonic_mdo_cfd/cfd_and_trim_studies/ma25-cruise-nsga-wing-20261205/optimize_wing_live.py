"""Direct SU2 NSGA-II at the Ma25 fixed-altitude cruise point."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import datetime
from hashlib import sha256
import importlib
import json
import msvcrt
import os
from pathlib import Path
import pickle
import shutil
import subprocess
import sys
import time
import traceback

HERE=Path(__file__).resolve().parent
OUT=HERE.parent
RCA=OUT.parent
LEGACY=OUT/'ma25-low-cruise-wing-20261205'
sys.path[:0]=[str(RCA),str(RCA/'Ma35_V4_CST_NSGA2/tools/python'),str(LEGACY)]
import numpy as np
from scipy.stats import qmc
from pymoo.algorithms.moo.nsga2 import NSGA2
from pymoo.core.problem import Problem
from pymoo.util.nds.non_dominated_sorting import NonDominatedSorting
from reduce_wing import Q,H,S,C,TARGET,MAC,CG0,CG_LOW,PROP,CF,XC,XREF,W,MASS
from run_wing import study

CASES=HERE/'cases'
NAMES=('root_incidence_deg','kink_twist_deg','outboard_twist_deg','tip_twist_deg')
LB=np.array([0.,-1.,-1.,-1.])
UB=np.array([2.5,1.,1.,1.])
ALPHA_LIMIT=5.
LOCAL_LIMIT=3.
SEED=251205
POP=12
N_GEN=6
WORKERS=5
RANKS=3
ITER=375
MESH_TIMEOUT_S=180
STATUSES=('FEASIBLE_CFD','LIFT_LIMIT','GEOMETRY_LIMIT','NOT_COMPUTABLE')

def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')

def js(path, data):
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(data,indent=2,allow_nan=False),encoding='utf-8')
    for n in range(5):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if n==4:
                raise
            time.sleep(.1)

def write_csv(path, rows):
    rows=list(rows)
    fields=['tag','status',*NAMES,'i_kink_deg','i_outboard_deg','i_tip_deg','alpha_deg',
            'drag_kN','moment_at_55p20_MNm','zero_trim_cg_m','zero_trim_in_fuel_envelope',
            'neutral_point_m','static_margin_pct','static_margin_at_aft_cg_pct','delta_alpha_to_4p5_deg',
            'cl_at_5deg','lift_kN','mesh_mode','mesh_cells','bracket_low_deg','bracket_high_deg',
            'g_local_deg','g_lift_fraction','g_alpha_deg','g_solver','detail']
    tmp=path.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        wr=csv.DictWriter(f,fields,extrasaction='ignore')
        wr.writeheader()
        wr.writerows(rows)
    tmp.replace(path)

def point(x):
    return np.round(np.asarray(x,float),6)

def identifier(x):
    return 'wing-'+sha256(np.asarray(point(x),dtype='<f8').tobytes()).hexdigest()[:13]

def local(x):
    return np.r_[x[0],x[0]+x[1:]]

def stage(case, value):
    js(case/'stage.json',{'stage':value,'time':now()})

def stable(r):
    return r.get('exit_code')==0 and bool(r.get('stable')) and r.get('cfz') is not None and max(
        r.get(k,1.) for k in ('cl_span','cd_span','cm_span'))<=3e-4

def incidence_geometry(wing, tag, x):
    installed=local(x)
    p=CASES/tag
    grid=importlib.import_module(wing.gb.generate_airframe.__module__)
    original=grid._pitch_wing
    applied=[]
    def pitch(stations, ys, increments):
        if not np.allclose(increments[:3],installed[:3],rtol=0,atol=1e-10):
            raise RuntimeError(f'Unexpected incidence {increments}')
        angles=tuple(float(v) for v in installed)
        applied.append(angles)
        return original(stations,ys,angles)
    grid._pitch_wing=pitch
    try:
        wing.DESIGNS[tag]=tuple(installed[:3]) if any(installed[:3]) else (1e-12,0.,0.)
        wing.geometry(tag)
    finally:
        grid._pitch_wing=original
    if len(applied)!=1:
        raise RuntimeError(f'Wrong number of incidence rotations: {len(applied)}')
    meta=json.loads((p/'geometry.json').read_text())
    meta.update(wing_local_incidence_deg=list(applied[0]),relative_twist_deg=x[1:].tolist(),
                parameters=dict(zip(NAMES,x.tolist())))
    js(p/'geometry.json',meta)

def mesh_job(tag, n_threads):
    import mesh
    mesh.HERE=mesh.SOURCE=CASES/tag
    original=mesh.gmsh.option.setNumber
    def option(k,v):
        if k=='General.NumThreads':
            v=n_threads
        if k=='Mesh.OptimizeThreshold':
            v=.003
        original(k,v)
    mesh.gmsh.option.setNumber=option
    mesh.build('airframe','coarse',skin_decimation_error=.00005)

def safe_mesh(case):
    if (case/'airframe/coarse/mesh.json').is_file():
        return 'original-mesh'
    for threads in (6,1):
        stage(case,f'meshing with {threads} threads')
        cmd=[sys.executable,'-B',str(Path(__file__).resolve()),'mesh',case.name,str(threads)]
        with (case/f'mesh-{threads}threads.log').open('a',encoding='utf-8') as log:
            try:
                ret=subprocess.run(cmd,cwd=HERE,stdout=log,stderr=subprocess.STDOUT,
                                   check=False,timeout=MESH_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                log.write(f'\nMesh subprocess exceeded {MESH_TIMEOUT_S} seconds and was stopped.\n')
                continue
        if ret.returncode==0:
            audit_mesh(case)
            return f'{threads}-thread-mesh'
    raise RuntimeError('Both Gmsh attempts failed or timed out; see per-attempt logs')

def audit_mesh(case):
    m=json.loads((case/'airframe/coarse/mesh.json').read_text())
    if not m['geometry']['closed'] or m['geometry']['components']!=1 or m['nonpositive_volume'] or m['nonpositive_minSICN']:
        raise RuntimeError('Mesh failed geometry / positive tetrahedron checks')
    return m['volume_elements']

def case_row(x):
    ins=local(x)
    return dict(tag=identifier(x),**dict(zip(NAMES,x.tolist())),i_kink_deg=ins[1].item(),
                i_outboard_deg=ins[2].item(),i_tip_deg=ins[3].item(),
                g_local_deg=float(np.max(np.abs(ins))-LOCAL_LIMIT),g_lift_fraction=0.,
                g_alpha_deg=0.,g_solver=0.,F=[2000.,40.,40.])

def operating_point(a,b,wet):
    if not a['cl']<=TARGET<=b['cl'] or a['alpha_deg']>=b['alpha_deg'] or b['cl']-a['cl']<=1e-8 or b['cfz']-a['cfz']<=1e-8:
        raise ValueError('No valid increasing equal-lift bracket')
    t=(TARGET-a['cl'])/(b['cl']-a['cl'])
    get=lambda k: a[k]+t*(b[k]-a[k])
    aa=get('alpha_deg')
    normal=Q*S*get('cfz')
    mr=Q*S*C*get('cm')/1000+PROP
    moment=mr+(XC-XREF)*normal/1000
    cg=XREF-1000*mr/normal
    neutral=XREF-C*(b['cm']-a['cm'])/(b['cfz']-a['cfz'])
    sm=100*(neutral-XC)/MAC
    gap=max(3-sm,sm-5,0.)
    d=Q*S*get('cd_p')+Q*CF*wet
    return dict(alpha_deg=aa,drag_kN=d,moment_at_55p20_MNm=moment,zero_trim_cg_m=cg,
                zero_trim_in_fuel_envelope=bool(CG_LOW<=cg<=CG0),neutral_point_m=neutral,
                static_margin_pct=sm,static_margin_at_aft_cg_pct=100*(neutral-CG0)/MAC,
                delta_alpha_to_4p5_deg=abs(aa-4.5),lift_kN=Q*S*get('cl'),
                g_alpha_deg=aa-ALPHA_LIMIT,
                bracket_low_deg=a['alpha_deg'],bracket_high_deg=b['alpha_deg'],
                F=[d,abs(moment),gap])

def evaluate(x):
    import run_wing as wing
    wing.HERE=wing.study.HERE=CASES
    x=point(x)
    r=case_row(x)
    tag=r['tag']
    case=CASES/tag
    case.mkdir(parents=True,exist_ok=True)
    result=case/'evaluation.json'
    if result.is_file():
        return json.loads(result.read_text(encoding='utf-8'))
    try:
        if np.any(x<LB) or np.any(x>UB) or r['g_local_deg']>1e-9:
            r.update(status='GEOMETRY_LIMIT',g_local_deg=max(r['g_local_deg'],float(np.max(np.r_[LB-x,x-UB])),0.000001),
                     detail='Root/twist bounds or local incidence cap exceeded.')
        else:
            stage(case,'building_geometry')
            if not (case/'geometry.json').exists():
                incidence_geometry(wing,tag,x)
            stage(case,'meshing')
            r['mesh_mode']=safe_mesh(case)
            r['mesh_cells']=audit_mesh(case)
            stage(case,'CFD at alpha 5.00 deg')
            upper=wing.run(tag,ALPHA_LIMIT,RANKS,ITER)
            if not stable(upper):
                raise RuntimeError('Upper angle CFD did not pass residual/force/moment checks')
            r['cl_at_5deg']=upper['cl']
            stage(case,'CFD at alpha 4.30 deg')
            lower=wing.run(tag,4.30,RANKS,ITER)
            if not stable(lower):
                raise RuntimeError('Lower angle CFD did not pass residual/force/moment checks')
            if upper['cl']<=lower['cl']:
                raise RuntimeError('Non-increasing cruise polar')
            if upper['cl']<TARGET:
                r.update(status='LIFT_LIMIT',g_lift_fraction=(TARGET-upper['cl'])/TARGET,
                         detail='Lift deficit at 5 deg on an increasing CFD branch.')
            else:
                for alpha in (3.80,3.0):
                    if lower['cl']<=TARGET:
                        break
                    upper=lower
                    stage(case,f'CFD at alpha {alpha:.2f} deg')
                    lower=wing.run(tag,alpha,RANKS,ITER)
                    if not stable(lower):
                        raise RuntimeError('Extra lower angle CFD did not pass residual/force/moment checks')
                wingjson=json.loads((case/'geometry.json').read_text())
                r.update(operating_point(lower,upper,wingjson['wetted_m2']))
                r['g_lift_fraction']=(TARGET-r['cl_at_5deg'])/TARGET
                r['status']='FEASIBLE_CFD'
    except Exception as exc:
        r.update(status='NOT_COMPUTABLE',g_solver=1.,detail=f'{type(exc).__name__}: {exc}')
        (case/'error.txt').write_text(traceback.format_exc(),encoding='utf-8')
    gkeys=('g_local_deg','g_lift_fraction','g_alpha_deg','g_solver')
    r['G']=[r[k] for k in gkeys]
    js(result,r)
    stage(case,r['status'])
    print(tag,r['status'],flush=True)
    return r

def initial():
    near=[
        [2.5,0.50,0.50,0.50],
        [2.5,0.50,0.,-0.35],
        [2.5,0.,0.50,0.50],
        [2.5,-0.25,-0.20,-0.60],
        [2.25,0.75,0.75,0.55],
        [2.40,0.15,0.25,0.40],
        [2.50,0.,0.,0.],
        [2.,1.,1.,1.],
    ]
    sample=qmc.scale(qmc.LatinHypercube(4,seed=SEED).random(20),LB,UB)
    near.extend(x for x in sample if max(abs(local(x)))<=LOCAL_LIMIT)
    return np.array(near[:POP])

def make_algorithm():
    problem=Problem(n_var=4,n_obj=3,n_ieq_constr=4,xl=LB,xu=UB)
    return NSGA2(pop_size=POP,sampling=initial(),eliminate_duplicates=True).setup(
        problem,seed=SEED,termination=('n_gen',N_GEN),verbose=False)

def progress(gen,points,cache,state,error=None):
    waiting=[identifier(x) for x in points if identifier(x) not in cache]
    counts={s:sum(c['status']==s for c in cache.values()) for s in STATUSES}
    js(HERE/'status.json',dict(state=state,pid=os.getpid(),updated=now(),generation=gen,generations=N_GEN,
       population=POP,unique_completed=len(cache),counts=counts,current_cases=[identifier(x) for x in points],
       outstanding=waiting,error=error))

def save_outputs(cache):
    rows=list(cache.values())
    write_csv(HERE/'evaluations.csv',rows)
    valid=[r for r in rows if r['status']=='FEASIBLE_CFD' and max(r['G'])<=1e-9]
    ix=NonDominatedSorting().do(np.array([r['F'] for r in valid]),only_non_dominated_front=True) if valid else []
    front=sorted([valid[int(i)] for i in ix],key=lambda r:r['drag_kN'])
    write_csv(HERE/'pareto-first-grid.csv',front)
    js(HERE/'pareto-first-grid.json',front)

def launch_case(x):
    tag=identifier(x)
    case=CASES/tag
    case.mkdir(exist_ok=True)
    result=case/'evaluation.json'
    if result.is_file():
        return json.loads(result.read_text(encoding='utf-8'))
    args=[sys.executable,'-B',str(Path(__file__).resolve()),'eval',*(f'{v:.6f}' for v in x)]
    for attempt in range(2):
        with (case/'job.log').open('a',encoding='utf-8') as log:
            child=subprocess.run(args,cwd=HERE,stdout=log,stderr=subprocess.STDOUT,check=False)
        if result.is_file():
            return json.loads(result.read_text(encoding='utf-8'))
    r=case_row(x)
    r.update(status='NOT_COMPUTABLE',g_solver=1.,G=[r['g_local_deg'],0.,0.,1.],
             detail=f'Worker exited {child.returncode} without a result after two attempts.')
    js(result,r)
    stage(case,'NOT_COMPUTABLE')
    return r

def execute():
    CASES.mkdir(exist_ok=True)
    cfg=dict(analysis='direct Euler NSGA-II first topology',seed=SEED,variables=dict(zip(NAMES,zip(LB.tolist(),UB.tolist()))),
             absolute_local_incidence_limit_deg=LOCAL_LIMIT,alpha_limit_deg=ALPHA_LIMIT,mach=3.5,h_km=H,
             q_kpa=Q,reference_area_m2=S,mass_t=MASS,weight_kN=W,target_cl=TARGET,cg_trial_m=XC,
             cg_bounds_m=[CG_LOW,CG0],propulsive_pitch_assumption_MNm=PROP,skin_cf=CF,population=POP,
             generations=N_GEN,workers=WORKERS,mpi_ranks=RANKS,iterations=ITER,mesh_timeout_s=MESH_TIMEOUT_S,
             initial_population=initial().tolist(),
             objectives=['min zero-control equal-lift drag','min absolute pitch residual at trial CG',
                         'min distance to 3–5% MAC static margin at trial CG'],
             station_semispan_m=[4.65,10.5,24.98012825394132,26.98012825394132],
             reference_geometry=str(LEGACY/'24.3km巡航翼角筛选.md'),
             solver_executable=str(study.exp.solve.SU2),scope='fixed wing planform, CST profiles, forebody, V-tail, ventral fins')
    cfg['source_sha256']=sha256(Path(__file__).read_bytes()).hexdigest()
    mf=HERE/'run-config.json'
    if mf.exists():
        prior=json.loads(mf.read_text(encoding='utf-8'))
        current=json.loads(json.dumps(cfg))
        if prior!=current:
            previous_hash=prior.get('source_sha256')
            reference=HERE/'attempt-recovery-original.py'
            previous_rules={k:v for k,v in prior.items() if k!='source_sha256'}
            updated_rules={k:v for k,v in current.items() if k not in ('source_sha256','mesh_timeout_s')}
            if (not reference.is_file() or sha256(reference.read_bytes()).hexdigest()!=previous_hash
                    or previous_rules!=updated_rules):
                raise RuntimeError('Stored run configuration differs.')
            js(HERE/'attempt-recovery-original-config.json',prior)
            js(mf,cfg)
    else:
        js(mf,cfg)
    saved=HERE/'checkpoint.pkl'
    algorithm=pickle.loads(saved.read_bytes()) if saved.is_file() else make_algorithm()
    cache={f.parent.name:json.loads(f.read_text(encoding='utf-8')) for f in CASES.glob('*/evaluation.json')}
    lockfile=HERE/'run.lock'
    gen=0
    points=[]
    with lockfile.open('a+b') as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            try:
                while algorithm.has_next():
                    gen=algorithm.n_iter or 1
                    infill=algorithm.ask()
                    points=[point(x) for x in infill.get('X')]
                    progress(gen,points,cache,'RUNNING')
                    print(f'GENERATION {gen}, jobs={len(points)}, pid={os.getpid()}',flush=True)
                    save_outputs(cache)
                    todo={identifier(x):x for x in points if identifier(x) not in cache}
                    queue={pool.submit(launch_case,x):tag for tag,x in todo.items()}
                    for future in as_completed(queue):
                        r=future.result()
                        cache[r['tag']]=r
                        save_outputs(cache)
                        progress(gen,points,cache,'RUNNING')
                    results=[cache[identifier(x)] for x in points]
                    if all(r['status']=='NOT_COMPUTABLE' for r in results):
                        raise RuntimeError('All numerically evaluated candidates failed.')
                    infill.set('F',np.array([r['F'] for r in results]))
                    infill.set('G',np.array([r['G'] for r in results]))
                    for rec in infill:
                        rec.evaluated.update(('F','G'))
                    algorithm.evaluator.n_eval+=len(results)
                    algorithm.tell(infills=infill)
                    temp=saved.with_suffix('.tmp')
                    temp.write_bytes(pickle.dumps(algorithm,pickle.HIGHEST_PROTOCOL))
                    temp.replace(saved)
                save_outputs(cache)
                progress(gen,points,cache,'COMPLETED_FIRST_GRID')
            except Exception as exc:
                progress(gen,points,cache,'FAILED',str(exc))
                raise

def check():
    x=initial()
    assert x.shape==(POP,4) and np.max(np.abs(np.stack([local(z) for z in x])))<=LOCAL_LIMIT
    assert (x>=LB).all() and (x<=UB).all()
    assert study.exp.solve.SU2.is_file() and shutil.which('mpiexec')
    import mesh
    assert mesh.gmsh.__version__
    alg=make_algorithm()
    p=alg.ask()
    assert np.allclose(p.get('X'),x)
    p.set('F',np.stack([np.arange(POP),np.arange(POP)[::-1],np.zeros(POP)],axis=1))
    p.set('G',np.zeros((POP,4)))
    for i in p:
        i.evaluated.update(('F','G'))
    alg.tell(infills=p)
    assert len(pickle.loads(pickle.dumps(alg)).ask())==POP
    print(f'pymoo ask/tell and resume, initial bounds, SU2, MPI and Gmsh verified; CL={TARGET:.8f}')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('command',choices=('run','check','eval','mesh'))
    p.add_argument('x',nargs='*')
    args=p.parse_args()
    if args.command=='run':
        execute()
    elif args.command=='check':
        check()
    elif args.command=='mesh':
        mesh_job(args.x[0],int(args.x[1]))
    else:
        evaluate([float(v) for v in args.x])
