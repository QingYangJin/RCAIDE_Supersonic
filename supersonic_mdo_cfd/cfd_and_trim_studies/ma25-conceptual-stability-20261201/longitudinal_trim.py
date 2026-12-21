"""Recompute the equal-lift moment budget and screen symmetric V-tail control."""
import csv
import json
from math import cos, degrees, radians
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager

HERE = Path(__file__).resolve().parent
BASELINE = HERE.parent / 'ma25-ch04-sec02-uniform3-20261130'
CFD = HERE.parent / 'ma25-cruise-cg-trim-20261201'
data = json.loads((HERE / 'first-pass.json').read_text())
cruise = data['cruise']
q, area, chord, weight = (cruise[k] for k in ('q_pa', 'sref_m2', 'chord_m', 'required_lift_n'))
slope = data['ackeret_slope_per_rad']
parts = {name: tuple(part) for name, part in data['pitch_components'].items()}
cg_values = [item['xcg_m'] for item in data['layouts'] if item['forebody_factor'] == 1]
tail_effective, tail_x, _ = parts['v_tail']
thrust_moment = 0.8  # Earlier thrust-line estimate, MN m.
tail_control_area, tail_control_deg = 14.2, 25.0  # Prior rudder design allocation.
tail_control_angle = radians(55)
tail_control_force_per_deg = q * slope * tail_control_area * cos(tail_control_angle) * radians(1)
wing_control_force_per_deg = q * slope * data['flap_effective_projected_area_m2'] * radians(1)
wing_control_x = data['flap_centroid_m']


def equal_lift(xcg, active_parts, elevon=0.0, tail=0.0):
    """Positive controls decrease vertical loads at the aft control stations."""
    control_forces = {'elevon': (-elevon*wing_control_force_per_deg, wing_control_x),
                      'v_tail_control': (-tail*tail_control_force_per_deg, tail_x)}
    area_sum = sum(part[0] for part in active_parts.values())
    xnp = sum(part[0]*part[1] for part in active_parts.values()) / area_sum
    delivered_by_controls = sum(force for force, _ in control_forces.values())
    incidence_load = sum(part[0]*part[2] for part in active_parts.values())
    alpha = ((weight - delivered_by_controls)/(q*slope) - incidence_load)/area_sum
    forces = {name: (q*slope*size*(alpha+incidence), x)
              for name, (size, x, incidence) in active_parts.items()}
    forces.update(control_forces)
    moments = {name: force*(xcg-x)/1e6 for name, (force, x) in forces.items()}
    assert abs(sum(force for force, _ in forces.values()) - weight) < 1e-6
    return dict(alpha_deg=degrees(alpha), xnp_m=xnp, static_margin_percent=100*(xnp-xcg)/chord,
                lift_kn={name: force/1000 for name, (force, _) in forces.items()},
                moments_mnm=moments, aerodynamic_moment_mnm=sum(moments.values()))


with np.load(BASELINE / 'tagged-source-surface.npz') as shell:
    regions = shell['regions']
    mask = np.isin(regions, ['vertical_tail_left', 'vertical_tail_right'])
    faces = shell['points'][shell['triangles'][mask]]
    right_faces = faces[regions[mask] == 'vertical_tail_right']


def projected_tail_mac_side(points):
    """Integrate spanwise projected chord envelopes for the geometry comparison."""
    ends = np.roll(points, 1, axis=1)
    spans = ends[:, :, 1]-points[:, :, 1]
    inclined = abs(spans) > 1e-10
    start, end, dy = points[inclined], ends[inclined], spans[inclined]
    y = np.linspace(points[:, :, 1].min(), points[:, :, 1].max(), 2000)
    c, first_moment = np.zeros_like(y), np.zeros_like(y)
    for i, y_station in enumerate(y):
        selected = (np.minimum(start[:, 1], end[:, 1]) <= y_station) & (y_station <= np.maximum(start[:, 1], end[:, 1]))
        crossings = start[selected, 0] + (y_station-start[selected, 1])*(end[selected, 0]-start[selected, 0])/dy[selected]
        if crossings.size:
            c[i] = np.ptp(crossings)
            first_moment[i] = (crossings.min()+.25*c[i])*c[i]
    half_area = np.trapezoid(c, y)
    return 2*half_area, np.trapezoid(first_moment, y)/half_area


outline_area, outline_x25 = projected_tail_mac_side(right_faces[:, :, :2])
normal_area = np.cross(faces[:, 1]-faces[:, 0], faces[:, 2]-faces[:, 0])/2
tri_x = faces[:, :, 0].mean(axis=1)
projection_weight = abs(normal_area[:, 2])/2
tail_projected = float(projection_weight.sum())
tail_projected_x = float(np.average(tri_x, weights=projection_weight))
# The exposed root extensions have a distinct, shallower panel normal than the outer tails.
shallow_tail_root = np.degrees(np.arctan2(abs(normal_area[:, 1]), abs(normal_area[:, 2]))) < 40
face_area = np.linalg.norm(normal_area, axis=1)
equivalent_weight = np.divide(normal_area[:, 2]**2, 2*face_area,
                              out=np.zeros_like(face_area), where=face_area > 1e-12)
wing_x = parts['wing'][1]
cg_evidence = json.loads((BASELINE / 'cg-focus-evidence.json').read_text(encoding='utf-8'))
wing_quarter_chord_x = cg_evidence['mac_le_m'] + 0.25*chord

with (CFD / 'elevon-loads.csv').open(encoding='utf-8-sig', newline='') as stream:
    cfd_rows = [row for row in csv.DictReader(stream) if row['kind'] == 'equal_lift']

result = dict(cruise=cruise, tail_projected_m2=tail_projected, tail_projected_x_m=tail_projected_x,
              tail_equivalent_m2=tail_effective, tail_equivalent_x_m=tail_x,
              shallow_tail_root_projected_m2=float(projection_weight[shallow_tail_root].sum()),
              shallow_tail_root_equivalent_m2=float(equivalent_weight[shallow_tail_root].sum()),
              wing_quarter_chord_x_m=wing_quarter_chord_x,
              tail_projection_outline_area_m2=outline_area, tail_projection_quarter_chord_x_m=outline_x25,
              tail_volume_geometric_quarter_chord=outline_area*(outline_x25-wing_quarter_chord_x)/(area*chord),
              tail_volume_effective_wing_quarter_chord=tail_effective*(tail_x-wing_quarter_chord_x)/(area*chord),
              tail_volume_projected_wing_quarter_chord=tail_projected*(tail_projected_x-wing_quarter_chord_x)/(area*chord),
              tail_volume_effective_wing_station=tail_effective*(tail_x-wing_x)/(area*chord),
              tail_volume_projected_wing_station=tail_projected*(tail_projected_x-wing_x)/(area*chord),
              symmetric_tail_control_assumption=dict(panel_area_m2=tail_control_area, degrees=tail_control_deg,
                  inclination_deg=degrees(tail_control_angle), station_m=tail_x,
                  q_local_over_q=1, vertical_force_kn_per_deg=tail_control_force_per_deg/1000),
              thrust_moment_mnm=thrust_moment, layouts=[])
result['historical_tail_volume'] = {
    'NASA_TN_D_6943_F104': dict(wing_area_m2=18.2, wing_mac_m=2.91, horizontal_tail_area_m2=4.48,
                               wing_quarter_chord_arm_m=17.70-12.00,
                               wing_quarter_chord_volume=4.48*(17.70-12.00)/(18.2*2.91)),
}

for xcg, moment_column in zip(cg_values, ('moment_current_MNm', 'moment_candidate_MNm')):
    zero = equal_lift(xcg, parts)
    without_forebody = equal_lift(xcg, {k: v for k, v in parts.items() if k != 'forebody'})
    without_tail = equal_lift(xcg, {k: v for k, v in parts.items() if k != 'v_tail'})
    xnp = zero['xnp_m']
    k_tail = tail_control_force_per_deg*(tail_x-xnp)/1e6
    k_wing = wing_control_force_per_deg*(wing_control_x-xnp)/1e6
    layout = dict(cg_m=xcg, zero=zero, without_forebody=without_forebody, without_fixed_tail=without_tail,
                  tail_volume_effective_cg=tail_effective*(tail_x-xcg)/(area*chord),
                  tail_volume_projected_cg=tail_projected*(tail_projected_x-xcg)/(area*chord),
                  tail_moment_per_deg_mnm=k_tail, elevon_moment_per_deg_mnm=k_wing, cases=[])
    for row in cfd_rows:
        elevon = float(row['elevon_up_deg'])
        analytic = equal_lift(xcg, parts, elevon)
        analytic_residual = -analytic['aerodynamic_moment_mnm']-thrust_moment
        with_tail = equal_lift(xcg, parts, elevon, tail_control_deg)
        assert abs(with_tail['aerodynamic_moment_mnm'] - analytic['aerodynamic_moment_mnm']
                   - tail_control_deg*k_tail) < 1e-10
        cfd_residual = -float(row[moment_column])-thrust_moment
        layout['cases'].append(dict(elevon_up_deg=elevon, theory_need_mnm=analytic_residual,
            theory_tail_deg_extrapolated=analytic_residual/k_tail,
            theory_residual_at_tail_limit_mnm=-with_tail['aerodynamic_moment_mnm']-thrust_moment,
            cfd_pressure_mnm=float(row[moment_column]), cfd_need_mnm=cfd_residual,
            cfd_residual_at_tail_limit_mnm=cfd_residual-tail_control_deg*k_tail,
            cfd_tail_moment_per_deg_at_limit_mnm=cfd_residual/tail_control_deg,
            cfd_required_tail_vertical_load_kn=cfd_residual*1000/(tail_x-xnp),
            cfd_required_tail_effective_control_m2=cfd_residual/(tail_control_deg*k_tail)*tail_control_area*cos(tail_control_angle),
            cfd_elevon_increment_drag_kn=float(row['drag_kN'])-float(cfd_rows[0]['drag_kN'])))
    result['layouts'].append(layout)

(HERE / 'longitudinal-trim.json').write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')

font = Path('C:/Windows/Fonts/msyh.ttc')
if font.exists():
    font_manager.fontManager.addfont(font)
    plt.rcParams['font.family'] = font_manager.FontProperties(fname=font).get_name()
plt.rcParams.update({'axes.unicode_minus': False, 'axes.spines.top': False, 'axes.spines.right': False,
                     'svg.fonttype': 'none'})
figure, (budget, authority) = plt.subplots(1, 2, figsize=(11.5, 4.3), layout='constrained')
layout = result['layouts'][1]
pressure = json.loads((HERE / 'installed-pressure.json').read_text())
moments = pressure[1]['equal_lift']['groups']
labels = ['乘波前体及过渡段', '主翼', '翼身融合段', '其余机身', 'V 尾固定面', '推力矩估计']
values = [moments[key]['moment_mnm'] for key in ('forebody', 'wing', 'fairing', 'fuselage', 'v_tail')] + [thrust_moment]
for index, value in enumerate(values):
    color = '#11796f' if value > 0 else '#ad4f42'
    budget.barh(index, value, color=color, height=.6)
    budget.annotate(f'{value:+.2f}', (value, index), xytext=(5 if value > 0 else -5, 0),
                    textcoords='offset points', ha='left' if value > 0 else 'right', va='center')
budget.set(yticks=range(len(labels)), yticklabels=labels, xlabel='俯仰力矩（MN·m，抬头为正）',
           title='零舵时的分项力矩（装机压力积分）', xlim=(-24, 14))
budget.invert_yaxis()
budget.axvline(0, color='#333333', linewidth=.8)
cases = layout['cases']
elevon = [case['elevon_up_deg'] for case in cases]
need = [case['cfd_need_mnm'] for case in cases]
authority.plot(elevon, need, 'o-', color='#ad4f42', label='升降副翼偏转后仍需的抬头力矩')
available = layout['tail_moment_per_deg_mnm']*tail_control_deg
authority.axhline(available, color='#11796f', ls='--', label='V 尾对称偏转 25° 的一阶估算')
authority.set(xlabel='升降副翼上偏（°）', ylabel='抬头力矩（MN·m）', title='V 尾舵效需求（压力计算对照）',
              xticks=elevon, ylim=(0, 12))
authority.legend(frameon=False, loc='lower left', bbox_to_anchor=(0, .25))
authority.grid(axis='y', alpha=.25)
figure.suptitle('Ma 3.5 巡航纵向配平 | 候选重心站位 56.026 m', fontsize=15)
figure.savefig(HERE / 'longitudinal-trim.png', dpi=190)
figure.savefig(HERE / 'longitudinal-trim.svg')
