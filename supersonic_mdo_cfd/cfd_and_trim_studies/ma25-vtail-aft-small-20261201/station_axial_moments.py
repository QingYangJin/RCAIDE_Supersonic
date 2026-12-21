import re
import numpy as np
from station_compare import ROOT, XCG, Q, S, C_REF, wall_loads, CASES, at_value, read_json, write_csv, TARGET_CL

region_tree=wall_loads.region_tree
def axial_regions(name):
    tree, regions = region_tree(name)
    x = tree.data[:,0]
    boundaries = [28.5, 40, 55, 65, 70, 73, 78, 85]
    labels = ['x < 28.5','28.5 <= x < 40','40 <= x < 55','55 <= x < 65','65 <= x < 70','70 <= x < 73','73 <= x < 78','78 <= x < 85','85 <= x']
    return tree,np.array([r.partition('_left')[0].partition('_right')[0]+" | "+labels[i]
                          for r,i in zip(regions, np.searchsorted(boundaries,x,side='right'))])
wall_loads.region_tree=axial_regions
table=[]
for name in CASES:
    candidates=sorted((ROOT / name / 'airframe' / 'coarse').glob('M3.5-a*/result.json'))
    points=[]
    for path in candidates:
        result=read_json(path)
        if not result['stable']: continue
        alpha=result['alpha_deg']
        p=wall_loads.integrate(path.parent, dict(mach=3.5,cg=XCG,alpha=alpha,beta=0.,variant=name,state='cruise',level='coarse',order=1))
        row={'alpha_deg': alpha, 'cl': result['cl']}
        for group in p[1:]:
            prefix, place=group['region'].split(' | ')
            part='forebody' if prefix.startswith('forebody') else 'wing' if prefix in {'main_wing','wing_body_fairing'} else prefix
            key=(part,place)
            row[key]=row.get(key,0.)+group['Cm']*Q*S*C_REF/1e6
        points.append(row)
    if len(points)!=2: continue
    first,second=points
    for key in first.keys() | second.keys():
        first.setdefault(key,0.)
        second.setdefault(key,0.)
    for condition, axis, target in (('alpha_5.5','alpha_deg',5.5), ('equal_lift','cl',TARGET_CL)):
        point=at_value(points, axis, target)
        if point is not None:
            table.extend(dict(case=name, condition=condition, component=key[0], station_m=key[1], moment_mnm=value)
                         for key,value in point.items() if isinstance(key,tuple))
comparison = read_json(ROOT / 'station-compare.json')
for base, (first, second) in comparison['trim_brackets'].items():
    trim = comparison['trim'].get(base)
    if trim is None:
        continue
    baseline_incidence = comparison['equal_lift'][first]['incidence_deg']
    control_incidence = comparison['equal_lift'][second]['incidence_deg']
    fraction = (trim['incidence_deg'] - baseline_incidence) / (control_incidence - baseline_incidence)
    paired = {case: {(row['component'], row['station_m']): row['moment_mnm']
                     for row in table if row['condition'] == 'equal_lift' and row['case'] == case}
              for case in (first, second)}
    for part, station in sorted(paired[first].keys() | paired[second].keys()):
        key = (part, station)
        moment = (1 - fraction) * paired[first].get(key, 0.) + fraction * paired[second].get(key, 0.)
        table.append(dict(case=base, condition='trim', component=part,
                          station_m=station, moment_mnm=moment))

write_csv(ROOT / 'station-axial-moments.csv', table)
for a,b in (CASES[:2],CASES[2:4]):
    idx={(r['component'],r['station_m'],r['case']):r['moment_mnm'] for r in table if r['condition']=='alpha_5.5'}
    print(a,b)
    for part,place in sorted({(k[0],k[1]) for k in idx if k[2] in (a,b)}):
        before=idx.get((part,place,a),0)
        after=idx.get((part,place,b),0)
        if abs(after-before)>.01:
            print(part,place,round(before,3),round(after,3),round(after-before,3))
