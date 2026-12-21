"""Audit the installed forebody and tail against the stored fine Euler solutions."""
import json
from math import cos, radians, sin
from pathlib import Path
import sys

import numpy as np
from scipy.spatial import cKDTree

here = Path(__file__).resolve().parent
outputs = here.parent
base = outputs / 'ma25-ch04-sec02-uniform3-20261130'
sys.path.insert(0, str(outputs / 'cst-stability-recalculation-20261129'))
import wall_loads

with np.load(base / 'tagged-source-surface.npz') as shell:
    tagged_regions = shell['regions']
    tree = cKDTree(shell['points'][shell['triangles']].mean(axis=1))

wall_loads.region_tree = lambda _: (tree, tagged_regions)
wall_loads.HERE = base
evidence = json.loads((outputs / 'ma25-cruise-cg-trim-20261201' / 'evidence.json').read_text(encoding='utf-8'))
s, ref_chord, q = (evidence[key] for key in ('reference_area_m2', 'reference_chord_m', 'q_pa'))
wall_loads.REF = dict(area=s, chord=ref_chord, span=1.)
groups = dict(forebody=('forebody_lower', 'forebody_transition', 'forebody_upper'),
              wing=('main_wing',), fairing=('wing_body_fairing',), fuselage=('fuselage',),
              v_tail=('vertical_tail_left', 'vertical_tail_right'), total=('total',))
layouts = []
for xcg in (evidence['xcg_m'], evidence['goals']['second_4']):
    points = []
    for alpha in (4.0, 4.5):
        directory = base / 'with-v-tail' / 'refined' / f'M3.5-a{alpha:+05.2f}'
        inputs = dict(mach=3.5, cg=xcg, alpha=alpha, beta=0., variant='with-v-tail',
                      state='cruise', level='refined', order=1)
        integrated = wall_loads.integrate(directory, inputs)
        c, sn = cos(radians(alpha)), sin(radians(alpha))
        point = dict(alpha_deg=alpha, groups={})
        for name, tags in groups.items():
            group = [r for r in integrated if r['region'] in tags]
            cl = sum(r['CFz_up']*c-r['CFx']*sn for r in group)
            cm = sum(r['Cm'] for r in group)
            point['groups'][name] = dict(lift_kn=cl*q*s/1000, moment_mnm=cm*q*s*ref_chord/1e6)
        reference = json.loads((directory / 'result.json').read_text())
        point['integration_cl_error'] = point['groups']['total']['lift_kn']*1000/(q*s)-reference['cl']
        assert abs(point['integration_cl_error']) < 3e-4
        historical_ref_x = 44.816
        force_z = next(row['CFz_up'] for row in integrated if row['region'] == 'total')*q*s
        moment_at_ref = point['groups']['total']['moment_mnm'] - force_z*(xcg-historical_ref_x)/1e6
        point['integration_cm_error'] = moment_at_ref*1e6/(q*s*ref_chord)-reference['cm']
        assert abs(point['integration_cm_error']) < 3e-4
        error = sum(v['moment_mnm'] for k, v in point['groups'].items() if k != 'total')-point['groups']['total']['moment_mnm']
        assert abs(error) < 1e-9
        points.append(point)
    target_lift = evidence['target_cl']*q*s/1000
    lower, upper = points
    lo, hi = (row['groups']['total']['lift_kn'] for row in points)
    assert min(lo, hi) <= target_lift <= max(lo, hi)
    fraction = (target_lift-lo)/(hi-lo)
    interpolated = {name: {key: (1-fraction)*lower['groups'][name][key]+fraction*upper['groups'][name][key]
                           for key in ('lift_kn', 'moment_mnm')} for name in groups}
    layouts.append(dict(cg_m=xcg, target_lift_kn=target_lift, points=points,
                        equal_lift=dict(alpha_deg=lower['alpha_deg']+fraction*(upper['alpha_deg']-lower['alpha_deg']),
                                        groups=interpolated)))

(here / 'installed-pressure.json').write_text(json.dumps(layouts, indent=2), encoding='utf-8')
for layout in layouts:
    print(layout['cg_m'], layout['equal_lift'])
