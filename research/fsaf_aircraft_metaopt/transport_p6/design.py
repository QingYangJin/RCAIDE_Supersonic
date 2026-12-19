"""Two independent sliced Latin hypercubes. No solver or training on import."""
from pathlib import Path
import csv, hashlib, json
import numpy as np

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'tables'
SEED = 20261217
VERSION = 'transport-lhs-v1'
T = ['cruise_mach','cruise_range_km','payload_kg','cruise_alt_m']
BOUNDS = np.array([[.60,.85],[350.,6500.],[7000.,55000.],[8000.,13000.]])
ENVELOPE = np.array([[.50,.85],[350.,6500.],[7000.,55000.],[8000.,16500.]])
VARS = [
    ('x1','loading_kg_m2',580.,400.,850.),
    ('x2','aspect_ratio',9.23,6.5,12.),
    ('x3','kink_root',.50,.35,.70),
    ('x4','section2_kink',.44,.30,.70),
    ('x5','tip_section2',.458,.25,.75),
    ('x6','inboard_sweep_deg',28.225,15.,40.),
    ('x7','outboard_sweep_deg',25.,10.,40.),
    ('x8','kink_eta',.324,.20,.50),
    ('x9','kink_twist_deg',.047193,-3.,3.),
    ('x10','outboard_twist_delta_deg',0.,-4.,2.),
    ('x11','inboard_dihedral_deg',2.5,0.,6.),
    ('x12','outboard_dihedral_deg',5.5,0.,9.),
    ('x13','inboard_tc_scale',1.,.85,1.20),
    ('x14','outboard_tc_scale',1.,.85,1.20),
    ('x15','static_thrust_weight',.35,.22,.40),
    ('x16','fuselage_fineness',10.1,7.,13.),
    ('x17','horizontal_tail_volume',.90,.65,1.15),
]
X = [v[0] for v in VARS]
XB = np.array([v[3:] for v in VARS])
X0 = {v[0]:v[2] for v in VARS}


def sliced(n, groups, dim, seed, tries=128):
    """Maximin over randomized designs. Each slice has one row per marginal stratum."""
    rng = np.random.default_rng(seed)
    best = -np.inf
    for _ in range(tries):
        u = np.empty((groups,n,dim))
        for j in range(dim):
            ranks = rng.random((n,groups)).argsort(axis=1)
            for k in range(groups):
                u[k,:,j] = ((np.arange(n)*groups + ranks[:,k] +
                             rng.uniform(.01,.99,n))/(n*groups))[rng.permutation(n)]
        flat = u.reshape(-1,dim)
        dist = ((flat[:,None]-flat[None,:])**2).sum(axis=2)
        np.fill_diagonal(dist,np.inf)
        score = dist.min() + .15*min(dist[k*n:(k+1)*n,k*n:(k+1)*n].min()
                                     for k in range(groups))
        if score > best:
            chosen, best = flat.copy(), score
    return chosen


def scale(u, bounds):
    return bounds[:,0]+u*(bounds[:,1]-bounds[:,0])


def read(name):
    with (DATA / (name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def write(name, rows):
    with (DATA / (name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        w = csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def values(row, keys):
    return {k:float(row[k]) for k in keys}


def make_tasks():
    rows=[]
    for index,(prefix,split,groups) in enumerate([
            ('S4','source',4),('D4','dev',1),('I4','test_id',1),('O4','test_ood',1)]):
        u = sliced(8,groups,4,SEED+index)
        for i,v in enumerate(u):
            z = scale(v,BOUNDS)
            edge = ''
            if prefix=='O4':
                if i<4:
                    z[0]=.50+.10*v[0]
                    edge='mach_low'
                else:
                    z[3]=13000+3500*v[3]
                    edge='alt_high'
            rows.append(dict(task_id=f'{prefix}_{i+1:02}',split=split,
                             batch=i//8+1 if index==0 else 0,
                             **dict(zip(T,np.round(z,8))),extrapolation=edge))
    probes=list(scale(sliced(16,4,4,SEED),ENVELOPE))
    for j in range(4):
        for val in ENVELOPE[j]:
            z=ENVELOPE.mean(1)
            z[j]=val
            probes.append(z)
    probes.extend(ENVELOPE.T)
    for i,z in enumerate(probes):
        rows.append(dict(task_id=f'W{i+1:02}',split='probe' if i<64 else 'edge',
                         batch=0,**dict(zip(T,np.round(z,8))),extrapolation=''))
    from profile4 import ranges
    for row in rows:
        row.update(ranges(row))
    return rows


def make_wings():
    u=sliced(32,4,len(X),SEED+10,64)
    return [dict(design_id=f'X{i+1:03}',use='fit' if i<96 else 'holdout',
                 block=i//32+1,**dict(zip(X,np.round(scale(v,XB),11))))
            for i,v in enumerate(u)]


def manifest():
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(DATA.glob('*.csv'))}


def verify():
    if manifest()!=json.loads((DATA/'sha256.json').read_text()):
        raise ValueError('Sample tables changed. Use a separate version for new samples.')


def generate():
    DATA.mkdir(exist_ok=True)
    tasks,wings=make_tasks(),make_wings()
    write('tasks',tasks)
    write('wings',wings)
    write('variables',[dict(id=k,name=n,reference=x,minimum=a,maximum=b)
                       for k,n,x,a,b in VARS])
    # First cover all 32 tasks at x0. Then process the same wing across tasks.
    jobs=[]
    for wing in [dict(design_id='X000',use='reference',block=0,**X0)]+wings:
        for task in tasks:
            if task['split']!='source':
                continue
            jobs.append(dict(job_id=task['task_id']+'_'+wing['design_id'],**task,**wing))
    write('source_jobs',jobs)
    (DATA/'sha256.json').write_text(json.dumps(manifest(),indent=2)+'\n')


if __name__=='__main__':
    generate()
    print('Prepared tables only. No RCAIDE calls.')
