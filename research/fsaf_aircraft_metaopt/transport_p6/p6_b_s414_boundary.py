# -*- coding: utf-8 -*-
"""P6 B-line: S4_14 boundary/point diagnostics from existing v0.3 points (no new sim)."""
import json, math, os, statistics, csv
from collections import Counter, defaultdict
from pathlib import Path
ROOT=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
P6=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'); VAL=P6/'validation'
A=json.loads((VAL/'p6_b_audit.json').read_text(encoding='utf-8'))
RR=[r for r in A['records'] if r['task']=='S4_14']
fold={'common33':'p5_16task','gap50':'p5_16task_gap','L':'p5_16task_s414','M':'p5_16task_s414_r2'}

def load_points(r):
    # points.json is final path: list per iteration; last iteration is the converged one (record.history[-1])
    p=ROOT/'runs'/fold[r['round']]/('S4_14_'+r['design'])/'points.json'
    return json.loads(p.read_text(encoding='utf-8'))[-1]

# final-iteration peak and surrounding segments for every record
per=[]
allpts={}
for r in RR:
    pts=load_points(r); allpts[r['design']]=pts
    pk=max(pts,key=lambda z:z['throttle'])
    segs=defaultdict(list)
    for p in pts: segs[p['tag']].append(p)
    seg_peak={k:max(v,key=lambda z:z['throttle']) for k,v in segs.items()}
    # count points with throttle>1 in each segment
    over=Counter(p['tag'] for p in pts if p['throttle']>1.0)
    # throttle profile statistics around peak: how many points above 1, max margin_N
    per.append(dict(design=r['design'],round=r['round'],stratum=r['stratum'],throttle_max=pk['throttle'],
                    peak_tag=pk['tag'],peak_i=pk['i'],peak_alt=pk['alt_m'],peak_mach=pk['mach'],
                    peak_mass=pk['mass_kg'],peak_drag=pk['drag_N'],peak_req=pk['required_body_x_N'],
                    peak_thr_kw={k:round(max(z['throttle'] for z in v),4) for k,v in segs.items()},
                    over_points=sum(over.values()),over_segs=dict(over),
                    n_points=len(pts),
                    burn=r['burn_kg'],reserve_margin=r['reserve_margin_kg'],fuel_target=None))

# segment-level max throttle over all 147
segmax=defaultdict(lambda: {'max':0,'design':None,'n_over1':0})
for r in RR:
    pts=allpts[r['design']]
    for p in pts:
        s=segmax[p['tag']]
        s['n_over1']+= (p['throttle']>1.0)
        if p['throttle']>s['max']: s['max']=p['throttle']; s['design']=r['design']

# Top-10 by throttle: per-segment throttle max and details
top=sorted(per,key=lambda z:z['throttle_max'])[:20]
top_rows=[]
for z in top[:12]:
    r=next(x for x in RR if x['design']==z['design'])
    top_rows.append(dict(design=z['design'],round=z['round'],stratum=z['stratum'],throttle_max=round(z['throttle_max'],4),
        x1=round(r['x1'],3),x2=round(r['x2'],3),x15=round(r['x15'],4),
        peak_alt=round(z['peak_alt'],1),peak_mach=round(z['peak_mach'],4),peak_mass=round(z['peak_mass'],1),
        peak_drag_N=round(z['peak_drag'],0),peak_req_N=round(z['peak_req'],0),
        peak_thr_by_seg={k:round(v,4) for k,v in z['peak_thr_kw'].items()},
        n_over1=z['over_points'],over_segs=z['over_segs'],burn_kg=round(z['burn'],1),
        reserve_margin_kg=round(z['reserve_margin'],3),throttle_min=round(r['throttle_min'],4),
        stall_ratio=round(r['stall_ratio'],3),min_thrust_N=round(r['min_thrust_N'],1),
        tank_margin_kg=round(r['tank_margin_kg'],0),mtow_margin_kg=round(r['mtow_margin_kg'],0),mzfw_margin_kg=round(r['mzfw_margin_kg'],0)))

# budget: how many points in the peak segment, slack needed
# linear sensitivity proxy: for top designs, d(throttle)/d(x) from pair differences is not causal; report design x table instead
design_x={}
for r in RR: design_x[r['design']]={k:r[k] for k in ('x1','x2','x15','throttle_max','throttle_min','violation','round','stratum')}

# pairwise nearest neighbour distance in normalized x space among top 20 (all 17 dims from design table)
# reload full x from p5_designs_* CSV
def read_csv(p):
    with open(p,encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
xfull={}
for fn in ['p5_designs.csv','p5_designs_r2.csv','p5_designs_s414.csv','p5_designs_s414_r2.csv']:
    for row in read_csv(ROOT/'validation'/fn):
        xfull[row['design_id']]=[float(row['x%d'%i]) for i in range(1,18)]
bounds=[]
for i in range(1,18):
    # bounds from variables.csv
    pass
import csv as _csv
vrows=read_csv(ROOT/'tables'/'variables.csv')
lo=[float(v['minimum']) for v in vrows]; hi=[float(v['maximum']) for v in vrows]
def dist(a,b): return math.sqrt(sum(((xfull[a][i]-xfull[b][i])/(hi[i]-lo[i]))**2 for i in range(17)))
nn={}
for z in top[:20]:
    ds=sorted((dist(z['design'],o['design']),o['design'],o['throttle_max']) for o in per if o['design']!=z['design'])[:3]
    nn[z['design']]=[(round(d,4),o,round(t,4)) for d,o,t in ds]
# how many identical? distinct x among 147
from collections import Counter
xsig=Counter(tuple(round(v,10) for v in xfull[r['design']]) for r in RR)
duplicate_x=[r['design'] for r in RR if xsig[tuple(round(v,10) for v in xfull[r['design']])]>1]

summary=dict(
 schema='p6_b_s414_boundary_v1',
 generated_at=__import__('datetime').datetime.now().astimezone().isoformat(timespec='seconds'),
 n=len(RR),
 peak_segment_all=dict(Counter(z['peak_tag'] for z in per)),
 peak_alt_all=sorted(set(round(z['peak_alt'],2) for z in per)),
 peak_mach_all=sorted(set(round(z['peak_mach'],6) for z in per)),
 over1_segments=dict(Counter(k for z in per for k,v in z['peak_thr_kw'].items() if v>1.0)),
 per_segment_global_max={k:dict(max=round(v['max'],4),design=v['design'],n_points_over1=v['n_over1']) for k,v in segmax.items()},
 all_segments_peak=Counter(z['peak_tag'] for z in per),
 top20=top_rows,
 nearest_neighbours_top20=nn,
 duplicate_x_designs=duplicate_x,
 iteration_counts=dict(Counter(r['mission_calls'] for r in RR)),
 top10_throttle_gaps=dict(
   top1=top[0]['throttle_max'], top2=top[1]['throttle_max'], top10=top[9]['throttle_max'], top20=top[19]['throttle_max'],
   required_improvement_abs=round(top[0]['throttle_max']-1.0,6), required_improvement_pct=round(100*(top[0]['throttle_max']-1.0),3)),
 notes=['All 147 S4_14 records peak in the same segment climb_3 at 12894.6 m / M0.640 (end-of-climb altitude equals cruise altitude); bottleneck is end-of-climb thrust demand, not cruise.',
        'throttle_min stays 0.07-0.10 and stall ratio >1.97 for best designs, so no low-thrust idle/stall feasibility concern.',
        'Top designs share x1=400 (Min loading), x2=12 (max AR), x15=0.4 (max thrust weight); boundary handhold.'],
)
(VAL/'p6_b_s414_boundary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
print('peak segs',summary['peak_segment_all'])
print('over1 segs',summary['over1_segments'])
print('seg global max', {k:v['max'] for k,v in summary['per_segment_global_max'].items()})
print('top20 rows:')
for z in top_rows: print(z['design'],z['throttle_max'],z['x1'],z['x2'],z['x15'],'thr_by_seg',z['peak_thr_by_seg'],'over1',z['n_over1'],z['over_segs'],'reserve_margin',z['reserve_margin_kg'],'minthr',z['throttle_min'],'stall',z['stall_ratio'])
print('nn top20 first 5', {k:nn[k] for k in list(nn)[:5]})
print('duplicate_x', duplicate_x[:20], len(duplicate_x))
print('gap', summary['top10_throttle_gaps'])
