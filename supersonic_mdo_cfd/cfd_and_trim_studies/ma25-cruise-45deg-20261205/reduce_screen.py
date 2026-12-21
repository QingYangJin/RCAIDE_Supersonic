"""Reduce direct cases to equal-lift altitude, trim CG, drag and stability."""
from pathlib import Path
from statistics import mean
import csv
import json
import math

HERE = Path(__file__).resolve().parent
LAYOUT = HERE.parent/'ma25-cg-layout-station76-20261202'
BASE = json.loads((LAYOUT/'performance-76-summary.json').read_text())['cruise']
W, CG0, MASS = (BASE[k] for k in ('lift_required_kn','cg_m','mass_t'))
XREF, C, S, MAC = 44.816,34.8472212710228,1200.,34.79946436537119
QREF,TREF,R,G,LAPSE = 18.4627,222.65,287.05287,9.80665,.001
PROP, CF, WET, REFERENCE_THRUST = .8,.00115,BASE['wet_area_m2'],.45*1724.48
TANK_X, TANK_CAP, TANK_CRUISE = (28.,45.,52.5,63.5),(110.,60.,25.,60.),(3.,25.9,25.,60.)
TANK_FORWARD = (110.,3.9,0.,0.)
CG_LOW = CG0 + sum((a-b)*x for x,a,b in zip(TANK_X,TANK_FORWARD,TANK_CRUISE))/MASS
CG_HIGH = CG0
LABELS = {
    'main-zero':'原安装角·主网格',
    'check-zero':'原安装角·独立网格',
    'check-up5':'原安装角·尾舵上偏 5°',
    'check-down5':'原安装角·尾舵下偏 5°',
    'fixed-inc17':'固定安装角 −17°',
    'check-inc17':'固定安装角 −17°·独立网格',
    'fixed-inc18':'固定安装角 −18°',
    'check-inc18':'固定安装角 −18°·独立网格',
}
def param(q):
    h=26+TREF*((q/QREF)**(-R*LAPSE/G)-1)/(1000*LAPSE)
    return h,TREF+1000*LAPSE*(h-26)

def sample(file):
    a=json.loads(file.read_text(encoding='utf-8-sig'))
    if not a.get('stable') or not a['exit_code']==0:
        return None
    a['tag'] = file.parents[3].name
    return a

def evaluate(a,power=PROP,body_axis=False):
    cl,cd,cm,cz=[a[k] for k in ('cl','cd_p','cm','cfz')]
    cd_sum=cd+CF*WET/S
    alpha=math.radians(a['alpha_deg'])
    q=W/(S*(cl+cd_sum*math.tan(alpha) if body_axis else cl))
    h,temp=param(q)
    qs=q*S
    vertical_kN=qs*cz
    mref=qs*cm*C/1000
    maero=mref+(CG0-XREF)*vertical_kN/1000
    total=maero+power
    trimcg=XREF-1000*(mref+power)/vertical_kN
    transfer=(CG0-trimcg)*MASS/(TANK_X[3]-TANK_X[1])
    possible=CG_LOW<=trimcg<=CG_HIGH
    exact_transfer=0<=transfer<=min(TANK_CRUISE[3],TANK_CAP[1]-TANK_CRUISE[1])
    drag=qs*cd_sum
    required_thrust=drag/math.cos(alpha) if body_axis else drag
    return dict(tag=a['tag'],alpha_deg=a['alpha_deg'],q_kpa=q,
                equal_lift_height_km=h,geometric_height_km=h*6356.766/(6356.766-h),temp_k=temp,cl=cl,cz=cz,cd_pressure=cd,cm_ref=cm,
                lift_kN=qs*cl,thrust_vertical_kN=required_thrust*math.sin(alpha) if body_axis else 0.,
                weight_kN=W,drag_pressure_kN=qs*cd,drag_skin_kN=q*CF*WET,total_drag_kN=drag,
                l_over_d_est=cl/cd_sum,net_thrust_kN=required_thrust,net_thrust_kN_per_engine=required_thrust/6,
                shortfall_vs_45pct_kN=required_thrust-REFERENCE_THRUST,
                cg_base_m=CG0,pitch_aero_at_cg_base_MNm=maero,prop_pitch_assumption_MNm=power,
                pitch_residual_at_base_MNm=total,reference_pitch_MNm=mref,normal_force_kN=vertical_kN,
                max_fuel_cg_m=CG_HIGH,min_geometric_fuel_cg_m=CG_LOW,trim_cg_m=trimcg,
                trim_cg_within_fuel_bounds=possible,
                aft_to_mid_transfer_t_for_trim=max(0.,transfer) if exact_transfer else None,
                pitch_residual_at_trim_cg_MNm=mref+(trimcg-XREF)*vertical_kN/1000+power,
                last30_moment_span_MNm=a['cm_span']*qs*C/1000,
                residual_drop=a['residual_drop'], rms_rho_last=a.get('rms_rho_last'),
                cm_span=a['cm_span'],cl_span=a['cl_span'],cd_span=a['cd_span'],thrust_body_axis=body_axis)

def static(a,b):
    return XREF-C*(b['cm']-a['cm'])/(b['cfz']-a['cfz'])

def slopes(raw,a):
    samples={r['alpha_deg']:r for r in raw if r['tag']==a['tag']}
    if not all(x in samples for x in (4.3,4.5,4.7)):
        return {}
    lo,mid,hi=[samples[x] for x in (4.3,4.5,4.7)]
    lower,upper = {4.3:(lo,mid),4.5:(lo,hi),4.7:(mid,hi)}.get(a['alpha_deg'],(lo,hi))
    neutral=static(lower,upper)
    return dict(neutral_m=neutral,
                neutral_left_slope_m=static(lo,mid),neutral_right_slope_m=static(mid,hi),
                margin_at_base_pct=100*(neutral-CG0)/MAC,
                margin_at_trim_pct=100*(neutral-a['trim_cg_m'])/MAC,
                trim_Cma_per_rad=(upper['cm']-lower['cm']+(a['trim_cg_m']-XREF)/C*(upper['cfz']-lower['cfz']))/math.radians(upper['alpha_deg']-lower['alpha_deg']),
                required_neutral_min_at_trim_m=a['trim_cg_m']+.03*MAC,
                required_neutral_max_at_trim_m=a['trim_cg_m']+.05*MAC,
                forward_focus_shift_for_5pct_m=neutral-(a['trim_cg_m']+.05*MAC),
                cg_for_5pct_m=neutral-.05*MAC,
                cg_for_3pct_m=neutral-.03*MAC)

def save_csv(path,rows):
    fields=list(dict.fromkeys(k for a in rows for k in a))
    with (HERE/path).open('w',encoding='utf-8-sig',newline='') as f:
        out=csv.DictWriter(f,fieldnames=fields)
        out.writeheader()
        out.writerows(rows)

def reduce():
    raw=[x for f in sorted(HERE.glob('*/airframe/coarse/*/result.json')) if (x:=sample(f))]
    vals=[evaluate(a) for a in raw]
    rounded=[r for r in vals if r['alpha_deg']==4.5]
    for a in vals:
        a.update(slopes(raw,a))
    save_csv('direct-polar.csv',vals)
    groups={'原尾翼零舵':('main-zero','check-zero'),'固定安装角 -17°':('fixed-inc17','check-inc17'),'固定安装角 -18°':('fixed-inc18','check-inc18')}
    comparisons=[]
    for key,pair in groups.items():
        for alpha in (4.3,4.5,4.7):
            group={r['tag']:r for r in vals if r['tag'] in pair and r['alpha_deg']==alpha}
            if len(group)!=2:
                continue
            a,b=(group[k] for k in pair)
            f,g=a['normal_force_kN'],b['normal_force_kN']
            opt=(f*a['trim_cg_m']+g*b['trim_cg_m'])/(f+g)
            opt=max(CG_LOW,min(CG_HIGH,opt))
            comparisons.append(dict(design=key,alpha_deg=alpha,minimax_cg_m=opt,main_trim_cg_m=a['trim_cg_m'],
                check_trim_cg_m=b['trim_cg_m'],minimax_main_error_MNm=f*(opt-a['trim_cg_m'])/1000,
                minimax_check_error_MNm=g*(opt-b['trim_cg_m'])/1000,
                both_grid_trim_cgs_within_fuel_bounds=a['trim_cg_within_fuel_bounds'] and b['trim_cg_within_fuel_bounds'],
                cg_span_m=abs(a['trim_cg_m']-b['trim_cg_m']),h_main_km=a['equal_lift_height_km'],h_check_km=b['equal_lift_height_km'],
                drag_main_kN=a['total_drag_kN'],drag_check_kN=b['total_drag_kN']))
    if comparisons:
        save_csv('grid-comparison.csv',comparisons)
    save_csv('4p5-candidates.csv',rounded)
    save_csv('4p5-power-sensitivity.csv',[evaluate(r,power=m,body_axis=b) for r in raw if r['alpha_deg']==4.5
                                         for b in (False,True) for m in (0.,.4,.8,1.2)])
    (HERE/'screen-results.json').write_text(json.dumps(rounded,indent=2,allow_nan=False))
    print('4.5° candidates:')
    for a in rounded:
        print(a['tag'],*[f'{a[k]:.4f}' for k in ['equal_lift_height_km','cl','pitch_residual_at_base_MNm','trim_cg_m','total_drag_kN']],a.get('neutral_m'))
    return rounded,vals

if __name__=='__main__':
    reduce()
