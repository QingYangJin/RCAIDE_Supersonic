# -*- coding: utf-8 -*-
"""737 全任务剖面综合核算：单位/闭合/储备/航程口径，输出 report_metrics.json"""
import json, os, math

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
d = json.load(open(os.path.join(OUT, 'baseline_segments.json'), encoding='utf-8'))
segs = d['segments']

LB = 0.45359237
KG = 1.0
FT = 0.3048
KT = 0.514444
NM = 1852.0

rows = []
for s in segs:
    t = s.get('t') or []
    m = s.get('mass') or []
    r = s.get('range') or []
    alt = s.get('altitude') or []
    v = s.get('true_airspeed') or []
    cf = s.get('cum_fuel') or []
    def f(x): return float(x) if x is not None else None
    rows.append(dict(
        tag=s['tag'], npts=len(t),
        t0=f(t[0]) if t else None, t1=f(t[-1]) if t else None,
        dt=(f(t[-1])-f(t[0])) if t else None,
        alt0=f(alt[0]) if alt else None, alt1=f(alt[-1]) if alt else None,
        v0=f(v[0]) if v else None, v1=f(v[-1]) if v else None,
        m0=f(m[0]) if m else None, m1=f(m[-1]) if m else None,
        dMass=(f(m[0])-f(m[-1])) if m else None,
        r0=f(r[0]) if r else None, r1=f(r[-1]) if r else None,
        dRange=(f(r[-1])-f(r[0])) if r else None,
        cumfuel0=f(cf[0]) if cf else None, cumfuel1=f(cf[-1]) if cf else None,
    ))

# 总账
m_start = rows[0]['m0']; m_end = rows[-1]['m1']
r_start = rows[0]['r0']; r_end = rows[-1]['r1']
total_fuel = m_start - m_end
sum_dmass = sum(x['dMass'] for x in rows if x['dMass'] is not None)
sum_drange = sum(x['dRange'] for x in rows if x['dRange'] is not None)
# 闭合误差（逐段 dMass 之和 vs 端到端）
closure_mass = sum_dmass - total_fuel
closure_range = sum_drange - (r_end - r_start)
# 段间连续性能（上一段 m1 vs 下一段 m0）
cont = []
for i in range(1, len(rows)):
    cont.append(dict(boundary=rows[i-1]['tag']+'->'+rows[i]['tag'],
                     dM=rows[i]['m0']-rows[i-1]['m1'],
                     dR=rows[i]['r0']-rows[i-1]['r1']))

# 时间总账
t_total = rows[-1]['t1'] - rows[0]['t0']

out = dict(
    units_note=dict(lb_to_kg=LB, ft_to_m=FT, knot_to_mps=KT, nmi_to_km=NM/1000),
    totals=dict(
        mass_start_kg=m_start, mass_end_kg=m_end, fuel_burn_kg=total_fuel,
        range_start_m=r_start, range_end_m=r_end, range_total_m=r_end-r_start,
        range_total_km=(r_end-r_start)/1000.0, range_total_nmi=(r_end-r_start)/NM,
        time_total_s=t_total, time_total_h=t_total/3600.0,
        sum_segment_dMass=sum_dmass, closure_error_mass=closure_mass,
        sum_segment_dRange=sum_drange, closure_error_range=closure_range,
    ),
    segments=rows,
    continuity=cont,
)

# 储备与设计口径
veh = d.get('vehicle_spec') or {}
out['design_spec'] = dict(
    max_takeoff_kg=79000.0, takeoff_kg=79000.0,
    max_fuel_lb=70000.0, max_fuel_kg=70000.0*LB,
    operating_empty_lb=41412.0, operating_empty_kg=41412.0*LB,
    max_payload_kg=21000.0, payload_set_kg=0.5*21000.0,
    fuel_set_kg=0.5*70000.0*LB,
    max_zero_fuel_kg=62732.0,
    design_range_nmi=3500.0, design_range_km=3500.0*NM/1000.0,
    cruise_distance_set_km=7370.0,
    reference_area_m2=124.862,
    passengers=166,
)
# 实际起飞重量分解（来自 evaluate 打印，已记录）
out['weight_breakdown_actual'] = dict(
    operating_empty_kg=36385.55, payload_kg=10500.00, fuel_kg=17646.08,
    takeoff_kg=79000.00, zero_fuel_kg=46885.55, max_takeoff_kg=79000.00,
)
out['weight_breakdown_set'] = dict(
    operating_empty_kg=41412.0*LB, payload_kg=10500.0, fuel_kg=0.5*70000.0*LB,
    takeoff_kg=79000.0, zero_fuel_kg=62732.0,
)
# 偏差
wb_a = out['weight_breakdown_actual']; wb_s = out['weight_breakdown_set']
out['weight_breakdown_dev'] = {k: wb_a[k]-wb_s[k] for k in wb_a if k in wb_s}

# 分段油量占总量比
for r_ in rows:
    r_['fuel_share'] = r_['dMass']/total_fuel if total_fuel else None
    r_['range_share'] = r_['dRange']/(r_end-r_start) if (r_end-r_start) else None

json.dump(out, open(os.path.join(OUT,'report_metrics.json'),'w',encoding='utf-8'), ensure_ascii=False, indent=2)

print('=== TOTALS ===')
for k,v in out['totals'].items():
    print(' ', k, '=', v)
print('=== SEGMENTS ===')
for r_ in rows:
    print(' %-22s dt=%8.1f  alt %8.1f->%8.1f  v %6.1f->%6.1f  m %9.2f->%9.2f  dM %8.2f  dR %9.1f km' % (
        r_['tag'], r_['dt'] or 0, r_['alt0'] or 0, r_['alt1'] or 0, r_['v0'] or 0, r_['v1'] or 0,
        r_['m0'] or 0, r_['m1'] or 0, r_['dMass'] or 0, (r_['dRange'] or 0)/1000.0))
print('=== CONTINUITY ===')
for c in cont: print(' ', c)
print('=== WEIGHT DEV ===')
for k,v in out['weight_breakdown_dev'].items(): print(' ', k, '=', round(v,4))
print('OK')
