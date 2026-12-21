"""Concept-level fixed-fin and V-tail sizing using stored pressure polars."""
import csv
from itertools import product
import json
from pathlib import Path
import glob
import math
import numpy as np

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent
BASE = OUT / 'ma25-ch04-sec02-uniform3-20261130'
OLD = OUT / 'ma25-conceptual-stability-20261201'
FIN = OUT / 'ma35-cst-exposed-wing-20261129' / 'ventral-fin-recalculation'
def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))
def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))

S, B, MAC, CREF, REF = 1200., 53.9602565, 34.79946436537119, 34.8472212710228, 44.816
G, QS, X0 = 9.80665, 18462.7, 53.99316802423407
TANK_X = np.array([28., 45., 52.5, 63.5])
CAP = np.array([110., 60., 25., 60.])
F_NOM = np.array([3., 47., 8.9, 55.])
DRY, DRY_M = 237.341, 18964.61433-F_NOM@TANK_X
THRUST = 287.4  # static rating, kN each
Y_ENGINE = 8.55
ELEVON_X = 78.0128
SCENARIOS = dict(rotate=(5.,0.,.45,57.,0.), flare=(5.5,0.,.60,58.8,0.),
                 crosswind=(5.5,3.,.60,58.8,7.), stress=(6.,5.,.85,58.8,7.),
                 rigid_center=(0.,0.,0.,57.,0.), rigid_rear=(0.,0.,0.,58.8,0.))
STAGES = dict(rotation=(.288, .5*1.225*98**2,162.744, 5*THRUST, 5., 0.),
              takeoff_oei=(.288,.5*1.225*98**2,162.744,5*THRUST,None,0.),
              M085=(.85,.5*1.4*22632*.85**2,128.9, None,None,0.),
              M120=(1.2,.5*1.4*17934*1.2**2,123.9,None,None,0.),
              M250=(2.5,.5*1.4*5475*2.5**2,113.9,None,None,0.),
              cruise=(3.5,QS,113.9,None,None,0.),
              approach=(.319,.5*1.225*108.6**2,17.137,6*.20*THRUST,None,6.),
              flare=(.319,.5*1.225*108.6**2,17.137,6*.12*THRUST,5.5,0.),
              go_around=(.319,.5*1.225*108.6**2,17.137,5*THRUST,None,0.))
with np.load(ROOT/'without-tail'/'tagged-source-surface.npz') as surface:
    tags = surface['regions']
    p, tri = surface['points'], surface['triangles']
    WING = p[np.unique(tri[np.isin(tags, ['main_wing','wing_body_fairing'])])]
    BODY = p[np.unique(tri[~np.isin(tags, ['main_wing','wing_body_fairing'])])]
nacelles = []
theta = np.linspace(0,2*np.pi,73)
for x,y in [(68.10,4.05),(70.35,6.30),(70.35,8.55)]:
    for sign in (-1,1):
        for station in (x,x+12):
            nacelles.extend(zip(np.full_like(theta,station),sign*y+.99*np.cos(theta),-1.22+.99*np.sin(theta)))
NACELLES = np.asarray(nacelles)

def ground(points, state, alpha=None):
    pitch, roll, sink, pivot, yg = state
    if alpha is not None:
        pitch = alpha
    t,r = np.radians([pitch,roll])
    # Pitch about the main axle followed by roll about the low side wheel contact.
    _, yy, _ = points.T
    return -(points[:,0]-pivot)*np.sin(t)*np.cos(r)+(points[:,2]+7)*np.cos(t)*np.cos(r)-(yy-yg)*np.sin(r)-sink

FROZEN = {'wing':WING, 'body':BODY, 'nacelles':NACELLES}
FROZEN_CLEAR = {k:{part:float(ground(p,state).min()) for part,p in FROZEN.items()} for k,state in SCENARIOS.items()}

def fin_points(d):
    p = np.array([[d['x_f']+sweep+chord*x, sign*(2.55+thick),z]
                  for sweep,chord,z in [(0,d['fin_chord'],-.85),(min(3.,d['height']),.6*d['fin_chord'],-.85-d['height'])]
                  for x,thick in [(0,0),(.42,-.025*chord),(.42,.025*chord),(1,0)] for sign in (-1,1)])
    return p

def envelope(fuel, dry, moment, reserve):
    low = np.array([reserve,0.,0.,0.])
    left = fuel-low.sum()
    limits = []
    for order in (range(4),range(3,-1,-1)):
        rem, tank = left, low.copy()
        for j in order:
            fill = min(rem,CAP[j]-tank[j])
            tank[j] += fill
            rem -= fill
        assert abs(rem)<1e-8
        limits.append(dict(cg=float((moment+tank@TANK_X)/(dry+fuel)), fuel=tank.tolist()))
    return limits

def fit(points):
    a = [row['alpha_deg'] for row in points]
    return np.array([np.polyfit(a,[row[key] for row in points],1)[::-1] for key in ('cl','cm','cd_p')])
old_loads = load(OLD/'installed-pressure.json')[0]['points']
cruise_parts = []
for row in old_loads:
    alpha = row['alpha_deg']
    total,v = [row['groups'][key] for key in ('total','v_tail')]
    lift = (total['lift_kn']-v['lift_kn'])*1000/(QS*S)
    cm = ((total['moment_mnm']-v['moment_mnm'])*1e6/(QS*S)-(X0-REF)*lift)/CREF
    cruise_parts.append(dict(alpha_deg=alpha,cl=lift,cm=cm,cd_p=0.))
HIGH = fit(cruise_parts)
case_dirs = sorted((ROOT/'without-tail'/'airframe'/'coarse').glob('M3.5-*/result.json'))
no_tail = [load(path) for path in case_dirs]
if len(no_tail)>=2 and all(row['stable'] for row in no_tail):
    LOW_HIGH = fit(no_tail)
else:
    prior_cr = load(OUT/'ma25-cruise-cg-trim-20261201'/'evidence.json')
    LOW_HIGH = HIGH.copy()
    # Remove the old tail slope from the lower of the two installed focus results.
    LOW_HIGH[1,1] += (prior_cr['focus_m'][0]-prior_cr['focus_m'][1])*HIGH[0,1]/CREF
    LOW_HIGH[1,0] -= 4.27*(LOW_HIGH[1,1]-HIGH[1,1])
if not np.any(HIGH[2]):
    high_drag = [row for row in rows(BASE/'pressure-polar.csv') if row['spatial_order']=='1' and 4<=float(row['alpha_deg'])<=5]
    HIGH[2] = np.polyfit([float(row['alpha_deg']) for row in high_drag],[float(row['cd_p']) for row in high_drag],1)[::-1]
if not np.any(LOW_HIGH[2]):
    LOW_HIGH[2] = HIGH[2]
LOW = fit([load(path) for path in sorted((BASE/'with-v-tail'/'coarse').glob('chapter4-lowMach-*/result.json'))])
OTHER = {}
for mach in (.85,1.2,2.5):
    OTHER[mach] = fit([{k:float(row[k]) for k in ('alpha_deg','cl','cm','cd_p')}
                       for row in rows(BASE/'other-mach-pressure-polar.csv') if float(row['mach'])==mach])
prior = load(FIN/'comparison.json')
TAIL_OLD = (50.2531,54.463,85.69,85.23)
DEG = np.pi/180
V_LIM,E_LIM = 25.,25.
t = np.linspace(0,np.pi,301)
xi = .5*(1-np.cos(t))
camber_grad = -.75*np.pi*np.cos(np.pi*xi)-1.30*np.pi*np.cos(2*np.pi*xi)
REFLEX_LOW_ZERO = np.trapezoid(camber_grad*(1-np.cos(t)),t)/np.pi
REFLEX_LOW_CM = .5*np.trapezoid(camber_grad*(np.cos(2*t)-np.cos(t)),t)

def properties(d, mach):
    s = np.linspace(0,1,31)
    c = d['chord']*np.interp(s,[0,.34,1],[1.,.68,.28])
    le = d['x_v']+np.interp(s,[0,.34,1],[0.,3.2,8.1])
    g = d['cant']*DEG
    cs,sn = np.cos(g),np.sin(g)
    area = np.trapezoid(c,s)*d['span']*2
    cbar = np.trapezoid(c*c,s)/np.trapezoid(c,s)
    station = .25 if mach<1.0 else .5
    x = np.trapezoid(c*(le+station*c),s)/np.trapezoid(c,s)
    sf = np.trapezoid(s*c,s)/np.trapezoid(c,s)
    # First-order allowance for roots buried in the fuselage.
    exposed = .94
    area *= exposed
    ar = 2*d['span']**2*exposed/area
    if mach<=1.2:
        a = 2*np.pi*ar/(2+np.sqrt(4+ar**2*max(.25,1-mach**2)))
        eta = .72 if mach<.8 else .60
    else:
        a = 4/np.sqrt(mach*mach-1)
        eta = .30 if mach==3.5 else .45
    f_area = 2*.8*d['height']*d['fin_chord']*.78
    x_f = d['x_f']+min(3.,d['height'])*.458333+station*d['fin_chord']*.816667
    return dict(area=area, a=a, eta=eta, cy=sn, cz=cs, x=x, cbar=cbar, ar=ar,
                y=2.6+sf*d['span']*cs, z=1.35+sf*d['span']*sn, f_area=f_area,x_f=x_f)

def coeff(d,mach,xcg,base,tail_factor=1.):
    p = properties(d,mach)
    a = p['a']*p['eta']*tail_factor*p['area']/S
    cz = p['cz']
    x = p['x']
    tau = .40 if mach>1.2 else .58
    # Older low/transonic sources are wing-body with the old tail attached.
    b = base.copy()
    if mach!=3.5:
        old_h,_,old_x,_=TAIL_OLD
        old_slope = p['a']*p['eta']*old_h/S*DEG
        if mach<1.:
            old_x -= 3.
        b[0,1] -= old_slope
        b[1,1] += old_slope*(old_x-REF)/CREF
    b[1] = b[1]*CREF+b[0]*(xcg-REF)
    offset = d['incidence']*DEG
    reflex_m = 0.
    if mach<=1.2:
        offset -= REFLEX_LOW_ZERO*d['reflex']
        reflex_m = p['eta']*p['area']/S*p['cbar']*cz*REFLEX_LOW_CM*d['reflex']
    else:
        reflex_m = -p['area']/S*p['cbar']*cz*p['a']*p['eta']*tail_factor*(-1.5/np.pi)*d['reflex']
    vt0 = a*cz*offset
    vta = a*cz**2*DEG
    vtd = -a*cz*tau*DEG
    e = -.000356 if mach==3.5 else -.0011 if mach<=1.2 else -.0006
    # Cruise control takes the installed equal-lift moment from the small-deflection secant.
    if mach==3.5:
        body_xnp = xcg-b[1,1]/b[0,1]
        em = 1.112977756/12.5*1e6/(QS*S)+e*(xcg-body_xnp)
    else:
        em = e*(xcg-ELEVON_X)
    return dict(cl0=b[0,0]+vt0, cla=b[0,1]+vta, cle=e, cls=vtd,
                ml0=b[1,0]-(x-xcg)*vt0+reflex_m, mla=b[1,1]-(x-xcg)*vta,
                mle=em, mls=-(x-xcg)*vtd, vt0=vt0, vta=vta, vtd=vtd,
                vtreflex=reflex_m, body_cd=b[2].tolist(), body_cl=b[0].tolist(), tail=p,tau=tau)

def lateral(d,mach,xcg,p):
    ref = prior['coarse']['C' if mach>1.2 else 'A']
    old = ref['before']
    dcy, dcn = ref['increment']['CY_beta'],ref['increment']['Cn_beta']
    if mach>1.2:
        fine = prior['refined']
        old= fine['before']
        dcy = fine['after']['CY_beta']-old['CY_beta']
        dcn = fine['after']['Cn_beta']-old['Cn_beta']
    old_cy = old['CY_beta']
    old_cn = old['Cn_beta']+old_cy*(xcg-old['cg_reference_m'])/B
    # Scale the measured installed fin increment by exposed area and lever arm.
    scale = p['f_area']/(2*16.54)
    f_cy = scale*dcy
    ac_fin = old['cg_reference_m']-B*dcn/dcy
    f_cn = -f_cy*(ac_fin+(p['x_f']-76.28)-xcg)/B
    eta = (.42 if mach>1.2 else .75)
    old_v = p['a']*eta*TAIL_OLD[1]/S
    vt = p['a']*eta*p['area']/S*p['cy']**2
    a_y = p['a']*eta*p['area']/S*p['cy']
    old_x = TAIL_OLD[3] if mach>=1 else TAIL_OLD[3]-3
    body_cy = old_cy+old_v
    body_cn = old_cn-old_v*(old_x-xcg)/B
    # C_l uses conventional right-wing-down sign. Carry the old whole-airframe
    # roll slope as an anchor and add the fin delta. Current roll data are absent.
    f_cl = scale*ref['increment']['Cl_beta']
    clb = old['Cl_beta']+f_cl
    tau = .40 if mach>1.2 else .58
    return dict(cyb=body_cy-vt+f_cy,cnb=body_cn+vt*(p['x']-xcg)/B+f_cn,
                clb=clb, cnd=a_y*tau*(p['x']-xcg)/B,
                cyd=-a_y*tau,cld=-p['a']*eta*p['area']/S*tau*(p['y']*p['cz']+p['z']*p['cy'])/B,
                fin_cnb=f_cn,vt_cnb=vt*(p['x']-xcg)/B,body_cnb=body_cn)

def solve(d,stage,xcg,mass,model='high',factor=1.):
    mach,q,_, thrust, theta, beta = STAGES[stage]
    base = (HIGH if model=='high' else LOW_HIGH) if stage=='cruise' else LOW if mach<.8 else OTHER[mach]
    c = coeff(d,mach,xcg,base,factor)
    p = c['tail']
    l = lateral(d,mach,xcg,p)
    qS=q*S
    weight=mass*1000*G
    aero_thrust = 1.22*thrust*1000 if thrust else .8e6 if stage=='cruise' else 0.
    # x/z body axes. Lift and vertical body force are equated for this linear screen.
    vertical_thrust = (thrust*1000 if thrust else aero_thrust/1.22)*np.sin((theta or 0.)*DEG)
    # Resolve vertical thrust at the trial trimmed angle in the linear model.
    t_slope = 0. if theta is not None else (thrust*1000 if thrust else aero_thrust/1.22)*DEG/qS
    required=(weight-vertical_thrust)/qS
    mb=c['ml0']+aero_thrust/qS
    ca=c['cla']+t_slope
    yaw_fail = (THRUST*1000*Y_ENGINE if stage in ('rotation','takeoff_oei','go_around') else 0.)
    delta_d = (yaw_fail/(qS*B)-l['cnb']*beta*DEG)/(l['cnd']*DEG)
    bank = -(l['cyb']*beta+l['cyd']*delta_d)*DEG*qS/weight/DEG
    roll_de = -(l['clb']*beta+l['cld']*delta_d)/.040  # sensitivity anchor per rad
    # At fixed attitude calculate available vertical force and rotation torque.
    if stage=='rotation':
        xa=57.
        demand=1.42e8*2*DEG # illustrative pitch acceleration
        lever=xa-xcg
        mb += lever*(c['cl0']-required)-demand/qS
        ml_a=c['mla']+lever*ca
        ml_e=c['mle']+lever*c['cle']; ml_s=c['mls']+lever*c['cls']
    else:
        ml_a,ml_e,ml_s=c['mla'],c['mle'],c['mls']
    if abs(ml_s)<1e-8:
        raise ValueError('Degenerate pitch control')
    if theta is None:
        alfa0=(required-c['cl0'])/ca
        ms_eff=ml_s-ml_a*c['cls']/ca
        me_eff=ml_e-ml_a*c['cle']/ca
        ds0=-(mb+ml_a*alfa0)/ms_eff
    else:
        alfa0=theta
        ms_eff,me_eff=ml_s,ml_e
        ds0=-(mb+ml_a*theta)/ms_eff
    # Use the smallest main-wing deflection that can fit simultaneous V-tail travel.
    # With no feasible interval, report the point nearest the travel envelope.
    ratio=me_eff/ms_eff
    free_elimit=3. if stage=='cruise' else max(0.,E_LIM-abs(roll_de))
    v_free=max(0.,V_LIM-abs(delta_d))
    ds_goal=np.clip(ds0,-v_free,v_free)
    elevon=float(np.clip((ds0-ds_goal)/ratio,-free_elimit,free_elimit)) if abs(ratio)>1e-8 else 0.
    delta_s=ds0-ratio*elevon
    alpha=alfa0-(c['cle']*elevon+c['cls']*delta_s)/ca if theta is None else theta
    cl=c['cl0']+c['cla']*alpha+c['cle']*elevon+c['cls']*delta_s
    nz=(cl+t_slope*alpha+vertical_thrust/qS)*qS/weight
    ltail=c['vt0']+c['vta']*alpha+c['vtd']*delta_s
    mtail=(c['vtreflex']-(p['x']-xcg)*ltail)*qS/1e6
    xnp = xcg-c['mla']/c['cla']
    mu0=d['incidence']*DEG+p['cz']*alfa0*DEG
    mu=d['incidence']*DEG+p['cz']*alpha*DEG-c['tau']*delta_s*DEG
    sigma=0. if mach<=1.2 else 4/np.sqrt(mach*mach-1)*p['eta']*factor*p['area']/S
    # Section wave drag is the chord-weighted mean square surface slope.
    xj=np.linspace(0,1,501)
    cmgrad=d['reflex']*(-.75*np.pi*np.cos(np.pi*xj)-1.30*np.pi*np.cos(2*np.pi*xj))
    thick=(d['tc']/2)**2*(1/.42+1/.58)
    fin_thick=(.05/2)**2*p['f_area']/S*(1/.42+1/.58)*(4/np.sqrt(mach*mach-1) if mach>1.2 else 0.)
    qdrag= qS/1000
    cd_tail=sigma*(mu**2+np.trapezoid(cmgrad**2,xj)+thick)
    cd_tail0=sigma*(mu0**2+np.trapezoid(cmgrad**2,xj)+thick)
    # Equal-lift tabulated wing-control pressure increment near zero, positive up.
    dcd_e=(.000410242/12.5)*abs(elevon) if stage=='cruise' else 0.
    trim_delta=(cd_tail-cd_tail0+c['body_cd'][1]*(alpha-alfa0)+dcd_e)*qdrag
    slide = dict(alpha=float(alpha),lift_ratio=float(nz),cg=xcg,xnp=float(xnp),sm=float(100*(xnp-xcg)/MAC),
                 cl_alpha=float(c['cla']/DEG),cm_alpha=float(c['mla']/MAC/DEG),
                 elevon_up=elevon, roll_elevon=float(roll_de), tail_sym=float(delta_s),tail_diff=float(delta_d),
                 tail_left=float(delta_s+delta_d),tail_right=float(delta_s-delta_d),
                 bank_deg=float(bank), tail_reserve=float(V_LIM-abs(delta_s)-abs(delta_d)),
                 elevon_reserve=float(E_LIM-abs(elevon)-abs(roll_de)),
                 cnb=float(l['cnb']),cyb=float(l['cyb']), clb=float(l['clb']),
                 fin_cnb=float(l['fin_cnb']),vt_cnb=float(l['vt_cnb']),body_cnb=float(l['body_cnb']),
                 control_yaw_nmn_deg=float(qS*B*l['cnd']*DEG/1e6), beta_deg=beta,
                 tail_lift_kn=float(ltail*qS/1000),tail_m_mnm=float(mtail),
                 prop_m_mnm=aero_thrust/1e6,
                 zero_control_alpha=float(alfa0),zero_control_pitch_mnm=float((mb+ml_a*alfa0)*qS/1e6),
                 tail_m_per_deg_equal_lift=float(ms_eff*qS/1e6),
                 elevon_m_per_deg_equal_lift=float(me_eff*qS/1e6),
                 residual_at_available_travel_mnm=float(max(0.,abs(delta_s)-v_free)*abs(ms_eff)*qS/1e6),
                 drag_tail_kn=float(qdrag*cd_tail),fin_thick_drag_kn=float(qdrag*fin_thick),
                 drag_trim_increment_kn=float(trim_delta), drag_pressure_kn=float(qdrag*(c['body_cd'][0]+c['body_cd'][1]*alpha+cd_tail+fin_thick+dcd_e)))
    return slide

def mass_model(d,replace_mass=4.0):
    p=properties(d,3.5)
    # Concept-level areal masses, t/m2, include controls and attachments.
    mass_v,mass_f=.039*p['area'],.045*p['f_area']
    return DRY-replace_mass+mass_v+mass_f, DRY_M-replace_mass*64.8+mass_v*p['x']+mass_f*p['x_f'], mass_v+mass_f

def surface_values(d,stage,which='max'):
    dry,moment,_=mass_model(d)
    fuel=STAGES[stage][2]
    ends=envelope(fuel,dry,moment,3. if stage in ('M250','cruise') else 0.)
    mass = dry+fuel
    k=0 if which=='min' else 1
    return ends[k]['cg'], mass

def score(d, fin_clear):
    x,m=surface_values(d,'cruise')
    cruise=solve(d,'cruise',x,m)
    if cruise['tail_lift_kn']>=0:
        return 1e4
    rot=solve(d,'rotation',*surface_values(d,'rotation'))
    oei=solve(d,'takeoff_oei',*surface_values(d,'takeoff_oei'))
    app=solve(d,'approach',*surface_values(d,'approach','min'))
    go=solve(d,'go_around',*surface_values(d,'go_around','min'))
    flare=solve(d,'flare',*surface_values(d,'flare','min'))
    margins=[rot['tail_reserve'],oei['tail_reserve'],app['tail_reserve'],go['tail_reserve'],flare['tail_reserve'],cruise['tail_reserve']]
    yaw_values=[cruise['cnb'],rot['cnb'],app['cnb']]
    return (3*sum(max(0.,-v) for v in margins)+100*sum(max(0.,.002-v) for v in yaw_values)
            +150*max(0.,.98-rot['lift_ratio'])+50*max(0.,.98-flare['lift_ratio'])
            +25*max(0.,.20-min(fin_clear[v] for v in ('rotate','flare','crosswind')))
            +10*max(0.,-fin_clear['stress'])+.29*(cruise['sm']-5)**2+3.0*abs(cruise['alpha']-4.27)
            +.06*cruise['drag_pressure_kn']+.38*mass_model(d)[2]+.05*abs(cruise['tail_sym']))

def find():
    fins=[]
    for x,h,c in product([71.,73.,75.],[1.65,2.15,2.65,3.15],[6.8,8.4,10.]):
        d=dict(x_f=x,height=h,fin_chord=c)
        fp=fin_points(d)
        clear={k:float(ground(fp,s).min()) for k,s in SCENARIOS.items()}
        if min(clear[k] for k in ('rotate','flare','crosswind'))<.20 or clear['stress']<0.:
            continue
        fins.append((d,clear))
    # Use the best-by-lever designs across three different height bands.
    reduced=[]
    for h in sorted(set(f['height'] for f,_ in fins)):
        subset=[(f,clear) for f,clear in fins if f['height']==h]
        subset.sort(key=lambda pair:pair[0]['fin_chord']*(pair[0]['x_f']-54),reverse=True)
        reduced.extend(subset[:1])
    candidates=[]
    for v,fc in product(product([71.5,73.],[10.,12.5,15.5],[9.5,12.,14.5],[35.,43.,51.],[-7.,-10.,-13.,-16.],[0.,.014],[.04,.05]),reduced):
        xv,ch,sp,cant,inc,reflex,tc=v
        if xv+ch>89.7:
            continue
        fin,clear=fc
        d=dict(x_v=xv,chord=ch,span=sp,cant=cant,incidence=inc,reflex=reflex,tc=tc,**fin)
        candidates.append((score(d,clear),d))
    candidates.sort(key=lambda row:row[0])
    sym=next(d for cost,d in candidates if d['reflex']==0.)
    refl=next(d for cost,d in candidates if d['reflex']!=0.)
    best,alt=(sym,refl) if candidates[0][1]['reflex']==0 else (refl,sym)
    return best,alt,candidates

def rigid_clear(points,state):
    low,high=0.,20.
    for _ in range(22):
        mid=(low+high)/2
        if ground(points,state,mid).min()>0:
            low=mid
        else:
            high=mid
    return (low+high)/2

def detail(d):
    dry,moment,tail_mass=mass_model(d)
    stage_rows=[]
    schedule={}
    for stage,vals in STAGES.items():
        fuel=vals[2]
        reserve=3. if stage in ('cruise','M250') else 0.
        ends=envelope(fuel,dry,moment,reserve)
        if stage=='cruise':
            schedule[stage]={'mass_t':dry+fuel,'fuel_t':fuel,'physical':envelope(fuel,dry,moment,0.),'design':ends}
        else:
            schedule[stage]={'mass_t':dry+fuel,'fuel_t':fuel,'design':ends}
        for label,e in zip(('min','max'),ends):
            r=solve(d,stage,e['cg'],dry+fuel)
            stage_rows.append(dict(stage=stage,mach=vals[0],q_pa=vals[1],cg_case=label,**r))
    sens=[]
    for removal in (2.,4.,6.4):
        for floor in (0.,3.):
            dr,mo,_=mass_model(d,removal)
            for model,factor in product(('high','lower'),(.65,1.,1.5)):
                e=envelope(113.9,dr,mo,floor)[1]
                sens.append(dict(legacy_removed_t=removal,fuel_floor_t=floor,anchor=model,tail_eff_factor=factor,
                                 **solve(d,'cruise',e['cg'],dr+113.9,model,factor)))
    r=solve(d,'cruise',(moment+F_NOM@TANK_X)/(dry+113.9),dry+113.9)
    geo=properties(d,3.5)
    x=schedule['cruise']['design'][1]['cg']
    k=geo['area']/S
    volumes=dict(horizontal=k*geo['cz']**2*(geo['x']-x)/MAC,
                 vertical_v=k*geo['cy']**2*(geo['x']-x)/B,
                 vertical_fin=geo['f_area']/S*(geo['x_f']-x)/B)
    return dict(stages=stage_rows, fuel=schedule, cruise_nominal_fuel=r, sensitivity=sens,
                no_tail_focus_high=REF-CREF*HIGH[1,1]/HIGH[0,1],
                no_tail_focus_lower=REF-CREF*LOW_HIGH[1,1]/LOW_HIGH[0,1],
                volumes=volumes, surfaces=geo,tail_mass_t=tail_mass,
                cruise_min_cg_for_5pct=[v['xnp']-.05*MAC for v in stage_rows if v['stage']=='cruise'][-1],
                clearance={name:{**FROZEN_CLEAR[name],'fin':float(ground(fin_points(d),state).min())}
                           for name,state in SCENARIOS.items() if not name.startswith('rigid')},
                rigid_angles={name:{part:rigid_clear(p,state) for part,p in {**FROZEN,'fin':fin_points(d)}.items()}
                              for name,state in SCENARIOS.items() if name.startswith('rigid')})

def make_csv(path,data):
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)

if __name__=='__main__':
    best,alt,candidates=find()
    result=dict(candidate=best,alternative=alt,n_screened=len(candidates),cfD_without_tail=no_tail,
                candidate_results=detail(best),alternative_results=detail(alt),ground_inputs=SCENARIOS)
    (ROOT/'screen.json').write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    make_csv(ROOT/'cases.csv',result['candidate_results']['stages'])
    make_csv(ROOT/'cruise-sensitivity.csv',result['candidate_results']['sensitivity'])
    make_csv(ROOT/'design-trade.csv',[dict(cost=cost,**d) for cost,d in candidates])
    print(best,alt,len(candidates),flush=True)


