from pathlib import Path
from collections import defaultdict
import csv
import json
import math

from run import HERE, OUT, BASE, CASES
import integrate_wing
from reduce_wing import Q, S, C, TARGET, MAC, CG0, CG_LOW, PROP, CF, XC, XREF, W

wall = integrate_wing.w

def passed(row):
    return (row.get('exit_code') == 0 and row.get('stable') and row.get('cfz') is not None
            and row['residual_drop'] >= 2
            and max(row[k] for k in ('cl_span', 'cd_span', 'cm_span')) <= 0.0003)

def interpolate(lower, upper, fraction, fields):
    return {key: lower[key] + fraction*(upper[key]-lower[key]) for key in fields}

def evaluate(name, folder):
    config = json.loads((folder/'geometry.json').read_text(encoding='utf-8'))
    raw = []
    for file in sorted(folder.glob('airframe/coarse/M3.5-a*/result.json')):
        data = json.loads(file.read_text(encoding='utf-8'))
        if passed(data):
            raw.append((file.parent, data))
    row = dict(name=name, tail_incidence_deg=config['tail']['incidence'],
               tail_reflex=config['tail']['reflex'], qualified_samples=len(raw))
    for path, data in raw:
        if data['alpha_deg'] == 5.:
            row['cl_at_5deg'] = data['cl']
    if not raw:
        return dict(row, status='pending'), []
    raw.sort(key=lambda sample: sample[1]['alpha_deg'])
    bracket = [(lo,hi) for lo,hi in zip(raw,raw[1:]) if lo[1]['cl'] <= TARGET <= hi[1]['cl']]
    if not bracket:
        return dict(row, status='unbracketed'), []
    (lo_path,lo),(hi_path,hi) = bracket[0]
    fraction = (TARGET-lo['cl'])/(hi['cl']-lo['cl'])
    point = interpolate(lo,hi,fraction,('alpha_deg','cd_p','cfz','cm'))
    static_neutral = XREF - C*(hi['cm']-lo['cm'])/(hi['cfz']-lo['cfz'])
    pressure = Q*S*point['cd_p']
    friction = Q*CF*config['wetted_m2']
    drag = pressure + friction
    normal = Q*S*point['cfz']
    m_ref = Q*S*C*point['cm']/1000 + PROP
    zero_cg = XREF - 1000*m_ref/normal
    at_xc = m_ref+(XC-XREF)*normal/1000
    at_aft = m_ref+(CG0-XREF)*normal/1000
    row.update(status='equal_lift', alpha_deg=point['alpha_deg'],
               a_lo_deg=lo['alpha_deg'], a_hi_deg=hi['alpha_deg'],
               cd_pressure=point['cd_p'], cd_pressure_skin=drag/(Q*S),
               pressure_drag_kN=pressure, skin_drag_kN=friction, drag_kN=drag, L_D=W/drag,
               pitch_at_55p20_MNm=at_xc, pitch_at_aft_cg_MNm=at_aft,
               zero_trim_cg_m=zero_cg, zero_trim_in_envelope=CG_LOW <= zero_cg <= CG0,
               neutral_point_m=static_neutral, static_margin_at_zero_trim_pct=100*(static_neutral-zero_cg)/MAC,
               static_margin_at_aft_cg_pct=100*(static_neutral-CG0)/MAC)
    rows = []
    if (lo_path/'restart.dat').is_file() and (hi_path/'restart.dat').is_file():
        loads = []
        for path, data in ((lo_path, lo), (hi_path,hi)):
            items = wall.integrate(path,dict(mach=3.5,cg=XC,alpha=data['alpha_deg'],
                                 beta=0.,variant=folder,state='cruise',level='coarse',order=1))
            loads.append({item['region']:item for item in items})
        for region in sorted(loads[0]):
            pressure_at_alpha = []
            for (_, data), load in zip(((lo_path,lo),(hi_path,hi)), loads):
                a = math.radians(data['alpha_deg'])
                v = load[region]
                pressure_at_alpha.append(dict(
                    drag=Q*S*(v['CFx']*math.cos(a)+v['CFz_up']*math.sin(a)),
                    lift=Q*S*(-v['CFx']*math.sin(a)+v['CFz_up']*math.cos(a)),
                    pitch=Q*S*C*v['Cm']/1000))
            point_load = interpolate(*pressure_at_alpha,fraction,('drag','lift','pitch'))
            rows.append(dict(name=name,region=region,pressure_drag_kN=point_load['drag'],
                             lift_kN=point_load['lift'],pitch_at_55p20_MNm=point_load['pitch']))
            if region == 'vertical_tail':
                row['tail_pressure_drag_kN'] = point_load['drag']
                row['tail_lift_kN'] = point_load['lift']
            if region == 'total':
                row['pressure_integration_error_kN'] = point_load['drag'] - pressure
    return row,rows

def write(file,rows):
    columns = list(dict.fromkeys(k for row in rows for k in row))
    with (HERE/file).open('w',newline='',encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream,fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

if __name__ == '__main__':
    cases = [('baseline-original',BASE)]
    cases.extend((dirpath.name,dirpath) for dirpath in sorted(HERE.iterdir())
                 if (dirpath/'geometry.json').is_file())
    summary, components = [],[]
    for name,folder in cases:
        row,parts = evaluate(name,folder)
        summary.append(row)
        components.extend(parts)
    original = summary[0]
    for row in summary:
        if 'drag_kN' in row:
            row['drag_delta_vs_original_kN'] = row['drag_kN'] - original['drag_kN']
            row['gap_to_45pct_thrust_kN'] = row['drag_kN']-0.45*1724.48
    write('巡航等升力配平对比.csv',summary)
    write('壁面压力载荷分解.csv',components)
    for row in summary:
        print(json.dumps(row,ensure_ascii=False))

