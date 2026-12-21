"""Postprocess candidate hardware, motion envelope and stored pressure solutions."""
import csv
import json
from pathlib import Path
import numpy as np
import screen as s
from screen import DEG, S, B, MAC, CREF, REF, QS, G

HERE = Path(__file__).resolve().parent
record=s.load(HERE/'screen.json')
STUDY=record['candidate']
GEOM=s.load(HERE/'candidate'/'geometry.json')['installed_surfaces']

def shell():
    with np.load(HERE/'candidate'/'tagged-source-surface.npz') as src:
        groups=dict(s.FROZEN)
        for label,tag in [('fin','ventral_fin'),('v_tail','vertical_tail')]:
            groups[label]=src['points'][np.unique(src['triangles'][np.char.startswith(src['regions'],tag)])]
    return groups
PARTS=shell()

def clean_ground(theta,phi,sink,axle):
    state=(theta,phi,sink,axle,7. if phi else 0.)
    return {key:float(s.ground(p,state).min()) for key,p in PARTS.items()}

def positive_limit(fn, max_value=12.):
    if fn(0.)<0:
        return None
    lo,hi=0.,max_value
    for _ in range(28):
        m=(lo+hi)/2.
        if fn(m)<0:
            hi=m
        else:
            lo=m
    return (lo+hi)/2.

def pressure(folder):
    results=[]
    for f in sorted((HERE/folder/'airframe'/'coarse').glob('*/result.json')):
        if '-b' in f.parent.name:
            continue
        r=s.load(f)
        with (f.parent/'history.csv').open() as stream:
            tail=list(csv.DictReader(stream,skipinitialspace=True))[-30:]
        for k in ('CFz','CD','CL','CMy'):
            r[k]=float(np.mean([float({key.strip():val for key,val in row.items()}[k]) for row in tail]))
        results.append(r)
    return results

def group_data(data,xcg,cl):
    data=sorted((r for r in data if r['stable']),key=lambda r:r['alpha_deg'])
    if len(data)<2:
        return None
    index=np.searchsorted([r['CL'] for r in data],cl)
    index=int(np.clip(index,1,len(data)-1))
    data=data[index-1:index+1]
    a=[r['alpha_deg'] for r in data]
    x=lambda k:np.polyfit(a,[r[k] for r in data],1)
    dcl,cl0=x('CL')
    dcm,cm0=x('CMy')
    dfz,fz0=x('CFz')
    angle=(cl-cl0)/dcl
    m=lambda theta:((dcm*theta+cm0)*CREF+(dfz*theta+fz0)*(xcg-REF))*QS*S/1e6
    cd=np.polyval(x('CD'),angle)
    return dict(x_neutral=float(REF-CREF*dcm/dfz), lift_based_x_neutral=float(REF-CREF*dcm/dcl),
                cl_alpha=float(dcl/DEG), cx_force_ref_alpha=float(dfz/DEG),
                cm_alpha=float((dcm+dfz*(xcg-REF)/CREF)/DEG),
                alpha=float(angle), moment_mnm=float(m(angle)), cd=float(cd), pressure_kn=float(cd*QS*S/1000),
                zero_point_inside_range=bool(min(a)<=angle<=max(a)))

def calibrate_geometry(params,mach):
    c=initial_properties(params,mach)
    if params not in (record['candidate'],record['alternative']):
        return c
    c['f_area']=GEOM['ventral_fin']['side_area_m2']
    if mach>1.2:
        # Component pressure normal force is near midchord. Mesh centroid estimates its position.
        c['x']=GEOM['vertical_tail']['lift_x_m']
        c['x_f']=GEOM['ventral_fin']['side_x_m']
    return c

initial_properties=s.properties
s.properties=calibrate_geometry
p=s.detail(STUDY)
palt=s.detail(record['alternative'])
end=p['fuel']['cruise']['design'][1]
target=p['fuel']['cruise']['mass_t']*1000*G/(QS*S)
naked=pressure('without-tail')
tail=pressure('candidate')
deflected=pressure('tail-up')
adjusted=pressure('incidence-adjusted')
naked_metrics=group_data(naked,end['cg'],target)
tail_metrics=group_data(tail,end['cg'],target)
check=dict(target_cl=target, cg=end['cg'], without_tail=naked, candidate=tail, tail_up=deflected,
           naked_metrics=naked_metrics,tail_metrics=tail_metrics,
           adjusted=adjusted,adjusted_metrics=group_data(adjusted,end['cg'],target))
for metrics in (tail_metrics,check['adjusted_metrics']):
    if metrics:
        metrics['sm_pct']=(metrics['x_neutral']-end['cg'])*100/MAC
        metrics['cg_required_5']=metrics['x_neutral']-.05*MAC
if tail_metrics and check['adjusted_metrics']:
    first,second=tail_metrics,check['adjusted_metrics']
    f=(-.8-first['moment_mnm'])/(second['moment_mnm']-first['moment_mnm'])
    check['incidence_trim']={'fraction':f,'incidence_deg':-16+3.5*f,
                             'alpha':first['alpha']+f*(second['alpha']-first['alpha']),
                             'pressure_kn':first['pressure_kn']+f*(second['pressure_kn']-first['pressure_kn']),
                             'x_neutral':first['x_neutral']+f*(second['x_neutral']-first['x_neutral'])}
if tail_metrics and naked_metrics:
    check['increment_at_equal_lift'] = {
        'moment_mnm':tail_metrics['moment_mnm']-naked_metrics['moment_mnm'],
        'pressure_kn':tail_metrics['pressure_kn']-naked_metrics['pressure_kn']}
if tail_metrics and len(deflected)==1 and deflected[0]['stable']:
    tip=deflected[0]
    angle=tip['alpha_deg']
    delta=8.
    zero_tail=next(row for row in tail if row['alpha_deg']==angle)
    dcl0=(tip['CL']-zero_tail['CL'])/delta
    dfz=(tip['CFz']-zero_tail['CFz'])/delta
    dcm=(tip['CMy']-zero_tail['CMy'])/delta
    moment_eff=((dcm*CREF+dfz*(end['cg']-REF))-tail_metrics['cm_alpha']*CREF*dcl0/tail_metrics['cl_alpha'])*QS*S/1e6
    moment_need=-tail_metrics['moment_mnm']-.8
    wing_eff=1.112977756/12.5
    rem_need=float(np.sign(moment_need)*max(0.,abs(moment_need)-3*wing_eff))
    d_v=rem_need/moment_eff if abs(moment_eff)>1e-6 else None
    at_eq_angle=angle-delta*dcl0/(tail_metrics['cl_alpha']*DEG)
    # The 8 degree perturbation is at 5.5 degrees. Prefer the interval
    # immediately above it because this deflection increases matched alpha.
    pairs=sorted([r for r in tail if r['alpha_deg']>=angle],key=lambda r:r['alpha_deg'])
    if len(pairs)<2:
        pairs=tail[-2:]
    dcd_dalpha=(pairs[1]['CD']-pairs[0]['CD'])/(pairs[1]['alpha_deg']-pairs[0]['alpha_deg'])
    check['control'] = dict(up_deg=delta,alpha=angle,cl_per_deg=dcl0,
        fixed_alpha_pitch_mnm_per_deg=(dcm*CREF+dfz*(end['cg']-REF))*QS*S/1e6,
        equal_lift_pitch_mnm_per_deg=float(moment_eff),required_tail_up_deg=d_v,
        residual_at_25_mnm=float(np.sign(rem_need)*max(0.,abs(rem_need)-25*abs(moment_eff))),
        equivalent_alpha_at_8_up=at_eq_angle,
        pressure_delta_kN_equal_lift=(tip['CD']-zero_tail['CD']+dcd_dalpha*(at_eq_angle-angle))*QS*S/1000)
yaw_files=sorted((HERE/'candidate'/'airframe'/'coarse').glob('*-b*/result.json'))
yaw=[s.load(f) for f in yaw_files]
if len(yaw)==2 and all(r['stable'] for r in yaw):
    yaw.sort(key=lambda r:r['beta_deg'])
    dy=-(yaw[1]['CFy']-yaw[0]['CFy'])/(4*DEG)
    # Convert SU2 signs and the chord-normalized C_Mz using the same convention as
    # the archived matched sideslip runs. Move the reference to the actual CG.
    cn=(yaw[1]['CMz']-yaw[0]['CMz'])*CREF/B/(4*DEG)+dy*(end['cg']-REF)/B
    cl=(yaw[1]['CMx']-yaw[0]['CMx'])*CREF/B/(4*DEG)
    check['yaw']={'rows':yaw,'cy_beta':dy,'cn_beta':cn,'cl_beta':cl,
                  'note':'zero tail control, alpha 5.5 deg'}
ground={}
for key,state in s.SCENARIOS.items():
    theta,phi,sink,axle,y=state
    if key.startswith('rigid'):
        ground[key]={'angles':{label:positive_limit(lambda angle:clean_ground(angle,0.,0.,axle)[label],20.) for label in PARTS}}
    else:
        c=clean_ground(theta,phi,sink,axle)
        ground[key]={'clearance':c,'limiting':min(c,key=c.get),
                      'pitch_limit_deg':positive_limit(lambda angle:min(clean_ground(angle,phi,sink,axle).values())),
                      'roll_limit_deg':positive_limit(lambda roll:min(clean_ground(theta,roll,sink,axle).values())),
                      'required_lift_for_0p2m':max(0.,.20-min(c.values()))}
ground['rotate_rear_axle']={'clearance':clean_ground(5.,0.,.45,58.8)}

low=[]
for stage in ('rotation','takeoff_oei','approach','flare','go_around'):
    mach,q,fuel,thrust,theta,beta=s.STAGES[stage]
    case='max' if stage in ('rotation','takeoff_oei') else 'min'
    dr,mo,_=s.mass_model(STUDY)
    x=s.envelope(fuel,dr,mo,0.)[int(case=='max')]['cg']
    orig=s.LOW.copy()
    for factor,cm in [(0.90,-.02),(1.,0.),(1.10,.02)]:
        s.LOW[0]=orig[0]*factor
        s.LOW[1,0]=orig[1,0]+cm
        low.append(dict(stage=stage,lift_factor=factor,body_cm_offset=cm,
            **s.solve(STUDY,stage,x,dr+fuel)))
    s.LOW[:]=orig
s.make_csv(HERE/'low-speed-sensitivity.csv',low)
s.make_csv(HERE/'cases.csv',p['stages'])
s.make_csv(HERE/'cruise-sensitivity.csv',p['sensitivity'])
(HERE/'results.json').write_text(json.dumps(dict(candidate=p,alternative=palt,ground=ground,
       cfd=check,geometric_fins=GEOM,low_speed_sensitivity=low),indent=2,allow_nan=False),encoding='utf-8')
if __name__=='__main__':
    print(json.dumps(dict(cfd=check,ground=ground),indent=2,allow_nan=False))



