"""Compare matched Ma25 planforms with flat-wing RCAIDE VLM at Mach 3.5."""
from pathlib import Path
import csv
from math import atan2, cos, radians
import json

import numpy as np
import RCAIDE
from threadpoolctl import threadpool_limits
from RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.VLM import VLM

from ma25_mvp.wing import Flow, _conditions, _settings


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'outputs/ma25-ch04-sec02-uniform3-20261130/geometry.json'
OUTPUT = ROOT / 'outputs/ma25-planform-focus-screen-20261210'
MACH = 3.5
MOMENT_X = 44.816
REFERENCE_CHORD = 34.8472212710228
GRIDS = ((16, 8), (24, 12), (36, 16))
# Previously integrated installed-airframe pressure increments at Ma 3.5,
# 24.3 km, with airframe alpha = 4.302 deg +/- 0.4 deg.
INSTALLED_WING_X = 61.5595
INSTALLED_WING_CN_FRACTION = 370.1888 / 573.1719
INSTALLED_AIRFRAME_X = 58.58898537689927


def planform_properties(y, leading, chord):
    nodes, weights = np.polynomial.legendre.leggauss(3)
    strips = .5 * np.diff(y)[:, None] * weights
    t = (1. + nodes) / 2.
    c = chord[:-1, None] + np.diff(chord)[:, None] * t
    x = leading[:-1, None] + np.diff(leading)[:, None] * t
    half_area = np.sum(strips * c)
    mac = np.sum(strips * c**2) / half_area
    mac_le = np.sum(strips * c * x) / half_area
    return dict(area_m2=2 * half_area, mac_m=mac, mac_le_m=mac_le,
                half_chord_center_m=mac_le + .5 * mac)


def build_wing(y, leading, chord, props, moment_x):
    vehicle = RCAIDE.Vehicle()
    wing = RCAIDE.Library.Components.Wings.Main_Wing()
    span = y[-1] - y[0]
    wing.origin = [[leading[0], y[0], 0.]]
    wing.xz_plane_symmetric = True
    wing.spans.projected = 2 * span
    wing.chords.root, wing.chords.tip = chord[0], chord[-1]
    wing.chords.mean_aerodynamic = props['mac_m']
    wing.areas.reference = wing.areas.projected = props['area_m2']
    wing.aspect_ratio = (2 * span)**2 / wing.areas.reference
    wing.taper = chord[-1] / chord[0]
    wing.thickness_to_chord = 0.
    for i in range(len(y)):
        section = RCAIDE.Library.Components.Wings.Segments.Segment()
        section.tag = f'station_{i}'
        section.percent_span_location = (y[i] - y[0]) / span
        section.root_chord_percent = chord[i] / chord[0]
        section.origin = [[leading[i] - leading[0], y[i] - y[0], 0.]]
        if i + 1 < len(y):
            dx, dy, dc = leading[i + 1] - leading[i], y[i + 1] - y[i], chord[i + 1] - chord[i]
            section.sweeps.leading_edge = atan2(dx, dy)
            section.sweeps.quarter_chord = atan2(dx + .25 * dc, dy)
        wing.append_segment(section)
    vehicle.reference_area = props['area_m2']
    vehicle.reference_span = 2 * span
    vehicle.reference_chord = REFERENCE_CHORD
    vehicle.mass_properties.center_of_gravity = [[moment_x, 0., 0.]]
    vehicle.append_component(wing)
    return vehicle


def solve(y, x, c, props, grid, moment_x=MOMENT_X, half_step_deg=.5):
    wing = build_wing(y, x, c, props, moment_x)
    settings = _settings(*grid)
    settings.leading_edge_suction_multiplier = 0.
    conditions = _conditions(Flow(MACH, half_step_deg))
    conditions.freestream.mach_number = np.repeat(conditions.freestream.mach_number, 2, axis=0)
    conditions.freestream.velocity = np.repeat(conditions.freestream.velocity, 2, axis=0)
    conditions.aerodynamics.angles.alpha = np.radians([[-half_step_deg], [half_step_deg]])
    conditions.aerodynamics.angles.beta = np.zeros((2, 1))
    for tag in ('pitch_rate', 'roll_rate', 'yaw_rate'):
        conditions.static_stability[tag] = np.zeros((2, 1))
    with np.errstate(divide='ignore', invalid='ignore'):
        loads = VLM(conditions, settings, wing)
    vertices = settings.vortex_distribution
    for x_panels, y_panels, x_target in [
        (vertices.XA1[0, ::grid[1]], vertices.YA1[0, ::grid[1]], x),
        (vertices.XA2[0, grid[1]-1::grid[1]], vertices.YA2[0, grid[1]-1::grid[1]], x + c),
    ]:
        np.testing.assert_allclose(x_panels, np.interp(np.abs(y_panels), y, x_target),
                                   rtol=0, atol=1e-5)
    # For a horizontal plate with axial leading-edge suction disabled,
    # CL = CN cos(alpha). The common moment origin is on the plate.
    interval = radians(2 * half_step_deg)
    cn_alpha = np.diff(loads.CLift[:, 0])[0] / (interval * cos(radians(half_step_deg)))
    cm_alpha = np.diff(loads.CM[:, 0])[0] / interval
    if not np.isfinite([cn_alpha, cm_alpha]).all() or cn_alpha <= 0:
        raise ValueError('Invalid flat-wing VLM slopes')
    return dict(spanwise=grid[0], chordwise=grid[1], cn_alpha_per_rad=cn_alpha,
                cm_alpha_per_rad=cm_alpha, wing_focus_m=moment_x - REFERENCE_CHORD * cm_alpha / cn_alpha)


def plot_cases(y, cases):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 3, figsize=(12, 5), sharex=True, sharey=True, layout='constrained')
    colors = ('#1e6390', '#a46431', '#417a66')
    titles = ('Current double delta', 'Straight leading edge', 'Single delta')
    for ax, (name, case), color, title in zip(axes, cases.items(), colors, titles):
        x, c = np.array(case['leading_x_m']), np.array(case['chord_m'])
        for side in (-1, 1):
            ax.fill_betweenx(side * y, x, x + c, facecolor=color, alpha=.17)
            ax.plot(x, side * y, color=color, linewidth=1.2)
            ax.plot(x + c, side * y, color=color, linewidth=1.2)
        focus = case['vlm'][-1]['wing_focus_m']
        ax.axvline(focus, color=color, linewidth=1.6, label=f'VLM {focus:.2f} m')
        center = case['area_centroid_m']
        ax.axvline(center, color='.35', linestyle='--', linewidth=1, label=f'Area centroid {center:.2f} m')
        ax.set_title(title)
        ax.set_aspect('equal')
        ax.grid(alpha=.24)
        ax.set_xlabel('Longitudinal station X (m)')
        ax.legend(loc='lower left', frameon=True, fontsize=8)
    axes[0].set_ylabel('Spanwise station Y (m)')
    fig.suptitle('Ma25 exposed-wing planform screen | Mach 3.5')
    fig.savefig(OUTPUT / 'planform-focus.png', dpi=170)
    plt.close(fig)


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    baseline = json.loads(SOURCE.read_text(encoding='utf-8'))['geometry']['wing']
    x, y, _ = np.array(baseline['leading']).T
    chord = np.array(baseline['chords'])
    props = planform_properties(y, x, chord)
    straight = np.interp(y, y[[0, -1]], x[[0, -1]])
    delta = props['area_m2'] / (y[-1] - y[0]) * (y[-1] - y) / (y[-1] - y[0])
    planforms = {
        'double_delta': (x, chord),
        'straight_leading_edge': (straight, chord),
        'single_delta': (straight, delta),
    }
    cases = {}
    with threadpool_limits(limits=1, user_api='blas'):
        for name, (leading, c) in planforms.items():
            p = planform_properties(y, leading, c)
            np.testing.assert_allclose(p['area_m2'], props['area_m2'], rtol=0, atol=1e-8)
            rows = [solve(y, leading, c, p, grid) for grid in GRIDS]
            case = dict(leading_x_m=leading.tolist(), chord_m=c.tolist(), area_m2=p['area_m2'],
                        mac_m=p['mac_m'], mac_le_m=p['mac_le_m'],
                        area_centroid_m=p['half_chord_center_m'], vlm=rows)
            for row in rows:
                row['wing_focus_own_mac_pct'] = 100 * (row['wing_focus_m'] - p['mac_le_m']) / p['mac_m']
            cases[name] = case
        check = solve(y, x, chord, props, GRIDS[1], moment_x=MOMENT_X + 5.)
        np.testing.assert_allclose(check['wing_focus_m'], cases['double_delta']['vlm'][1]['wing_focus_m'],
                                   rtol=0, atol=1e-5)
    base = cases['double_delta']
    for case in cases.values():
        for row, reference in zip(case['vlm'], base['vlm']):
            row['delta_focus_vs_double_m'] = row['wing_focus_m'] - reference['wing_focus_m']
            row['delta_if_area_centroids_matched_m'] = (
                row['delta_focus_vs_double_m'] - (case['area_centroid_m'] - base['area_centroid_m'])
            )
            wing_slope_ratio = row['cn_alpha_per_rad'] / reference['cn_alpha_per_rad']
            wing_delta = row['delta_focus_vs_double_m']
            other_moment = INSTALLED_AIRFRAME_X - INSTALLED_WING_CN_FRACTION * INSTALLED_WING_X
            new_wing_fraction = INSTALLED_WING_CN_FRACTION * wing_slope_ratio
            row['fixed_nonwing_estimate_m'] = (
                (other_moment + new_wing_fraction * (INSTALLED_WING_X + wing_delta))
                / (1. - INSTALLED_WING_CN_FRACTION + new_wing_fraction)
            )
    report = dict(mach=MACH, rcaide_version=RCAIDE.__version__, area_m2=props['area_m2'],
                  exposed_root_y_m=y[0], tip_y_m=y[-1], projected_tip_to_tip_m=2 * y[-1],
                  angle_difference_deg=1., moment_origin_x_m=MOMENT_X,
                  moment_reference_chord_m=REFERENCE_CHORD, spanwise_y_m=y.tolist(),
                  scope='Symmetric exposed flat wings with matched root leading edge and tip. '
                        'Linear near-zero-alpha VLM focus. Uniform-load strip model uses area centroid.',
                  fixed_nonwing_estimate=dict(installed_wing_focus_m=INSTALLED_WING_X,
                                               installed_wing_fraction=INSTALLED_WING_CN_FRACTION,
                                               baseline_airframe_focus_m=INSTALLED_AIRFRAME_X,
                                               scope='Historical non-wing normal-force and moment slopes frozen. '
                                                     'Wing focus and slope perturbed by the VLM difference and ratio. '
                                                     'Interference changes are outside this approximation.'),
                  planforms=cases)
    (OUTPUT / 'planform-focus.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    rows = [dict(planform=name, area_centroid_m=case['area_centroid_m'], **row)
            for name, case in cases.items() for row in case['vlm']]
    with (OUTPUT / 'planform-focus.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    plot_cases(y, cases)
    print(OUTPUT / 'planform-focus.csv')


if __name__ == '__main__':
    main()

