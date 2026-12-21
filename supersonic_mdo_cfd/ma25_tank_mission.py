"""Run the Ma25 continuous tank layout through a prescribed RCAIDE mission."""

import argparse
import csv
from dataclasses import dataclass
from hashlib import sha256
from math import exp, expm1, fsum, log, log1p
from pathlib import Path

import numpy as np
import RCAIDE
from RCAIDE.Framework.Core import Data
from RCAIDE.Framework.Mission import Sequential_Segments
from RCAIDE.Framework.Mission.Common import Conditions
from RCAIDE.Framework.Mission.Segments.Cruise import Constant_Mach_Constant_Altitude
from RCAIDE.Framework.Mission.Segments.Evaluate import Evaluate
from RCAIDE.Library.Mission.Common import Initialize, Update
from RCAIDE.Library.Mission.Segments.Cruise import Constant_Mach_Constant_Altitude as Cruise

from ma25_layout import CONTINUOUS_LAYOUT, build_packaged_vehicle, tank_cg, tank_collection
from ma25_vehicle import NOSE_LOAD_FRACTION, read_json


ROOT = Path(__file__).resolve().parent
REFERENCE = ROOT / 'outputs/ma25-mission-fuel-screen-20261207/results.json'
OUTPUT = ROOT / 'outputs/ma25-rcaide-tank-mission-20261210'
GRAVITY = 9.80665
TSFC_SI = 0.45359237 / 4.4482216152605 / 3600.
TOL_KG = 1e-5
TANK_TAGS = ('annular_trim', 'continuous_wing')


@dataclass(frozen=True)
class Phase:
    name: str
    distance_m: float
    exponent: float
    cruise: bool = False


def plan_segments(phases, dry, fuel):
    """Place a segment boundary at each feed switch and stop at total depletion."""
    plans = []
    remaining = fuel.copy()
    for phase in phases:
        fraction = 0.
        while fraction < 1. - 1e-11:
            # Keep the forward trim fuel until the wing group is depleted.
            tank_index = 1 if remaining[1] > TOL_KG else 0
            available = remaining[tank_index]
            if available <= TOL_KG:
                return plans
            mass = dry + remaining.sum()
            duration = 1. - fraction
            requested = -mass * expm1(-phase.exponent * duration)
            event = ''
            if available <= requested + TOL_KG:
                duration = min(duration, -log1p(-available / mass) / phase.exponent)
                requested = available
                event = 'wing_empty' if tank_index == 1 else 'fuel_exhausted'
            plans.append((phase, fraction, duration, tank_index, event))
            remaining[tank_index] -= requested
            fraction += duration
    return plans


def seed_component_state(segment, model):
    components = segment.state.conditions.weights.components
    entries = [('fixed_ledger', model.dry, [model.dry_moment / model.dry, 0., 0.])]
    entries.extend((tank.fuel.tag, tank.fuel.mass_properties.mass, tank_cg(tank))
                   for tank in model.tanks)
    for tag, mass, cg in entries:
        components.mass[tag] = np.array([[mass]])
        components.global_center_of_gravity[tag] = np.asarray(cg).reshape(1, 3)
        components.symmetry_flag[tag] = np.ones((1, 3))
    # The symmetric Integral_Tank already holds the combined left/right mass.
    tanks = Conditions()
    for tank in model.tanks:
        tanks[tank.tag] = Conditions(mass_flow_rate=np.zeros((1, 1)))
    segment.state.conditions.energy.fuel_lines[model.fuel_line_tag] = Conditions(fuel_tanks=tanks)


def integrate_prescribed_feed(segment):
    """Write prescribed rates to RCAIDE conditions and call its weight update."""
    state = segment.state
    Initialize.weights(segment)
    conditions = state.conditions
    fraction = state.numerics.dimensionless.control_points
    if segment.phase.cruise:
        Cruise.initialize_conditions(segment)
        Update.differentials_time(segment)
        elapsed = state.numerics.time.control_points
        span = elapsed[-1, 0]
    else:
        # An empirical leg has a mass ratio and distance, but no time model.
        # Use normalized progress as the independent variable in its integral.
        span = 1.
        state.numerics.time.integrate = state.numerics.dimensionless.integrate.copy()
    conditions.freestream.gravity[:, 0] = GRAVITY
    initial_mass = conditions.weights.vehicle.mass[0, 0]
    rate = segment.burn_exponent * initial_mass * np.exp(-segment.burn_exponent * fraction) / span
    conditions.weights.vehicle.mass_rate[:, :] = rate
    for tank in conditions.energy.fuel_lines[segment.fuel_line_tag].fuel_tanks.values():
        tank.mass_flow_rate[:] = 0.
    line = conditions.energy.fuel_lines[segment.fuel_line_tag]
    line.fuel_tanks[segment.feeding_tank].mass_flow_rate[:, :] = rate
    Update.weights(segment)
    # The case uses a prescribed feed with no flight equilibrium residuals.
    state.numerics.solver.converged = True


def setup_segment(model, plan, index, cruise, points):
    phase, start, span, tank_index, event = plan
    segment = Constant_Mach_Constant_Altitude() if phase.cruise else Evaluate()
    segment.tag = f'{phase.name}_{index + 1}'
    segment.phase = phase
    segment.phase_start = start
    segment.phase_span = span
    segment.event = event
    segment.fuel_line_tag = model.fuel_line_tag
    segment.feeding_tank = model.tanks[tank_index].tag
    segment.burn_exponent = phase.exponent * span
    segment.analyses.vehicle = model.vehicle
    segment.analyses.weights = Data(settings=Data(run_center_of_gravity_analysis=True,
                                                  run_moments_of_inertia_analysis=False))
    segment.state.numerics.number_of_control_points = points
    seed_component_state(segment, model)
    if phase.cruise:
        segment.analyses.atmosphere = cruise.atmosphere
        segment.altitude, segment.mach_number = cruise.altitude, cruise.mach
        segment.distance = phase.distance_m * span
    del segment.process.initialize.conditions
    segment.process.converge.solver = integrate_prescribed_feed
    del segment.process.iterate
    segment.process.post_process.clear()
    return segment


def ground_state(model, x_cg):
    return 100. * (model.main_x - x_cg) / (model.main_x - model.nose_x)


def case_analysis(model, fuel_total, variant, ld, cruise, params, points):
    tanks = model.tanks
    annular = min(fuel_total, tanks[0].capacity_kg)
    loads = np.array([annular, fuel_total - annular])
    capacities = np.array([tank.capacity_kg for tank in tanks])
    if np.any(loads < 0.) or np.any(loads > capacities):
        raise ValueError('Initial fuel load exceeds the packaged tank limits')
    for tank, fuel in zip(tanks, loads):
        tank.fuel.mass_properties.mass = float(fuel)
    arms = np.array([tank_cg(tank)[0] for tank in tanks])
    mass_initial = model.dry + fuel_total
    takeoff_cg = float((model.dry_moment + loads @ arms) / mass_initial)
    model.vehicle.mass_properties.takeoff = mass_initial
    model.vehicle.mass_properties.fuel = fuel_total
    model.vehicle.mass_properties.center_of_gravity = [[takeoff_cg, 0., 0.]]
    mission = Sequential_Segments()
    mission.tag = f'ma25_{variant}_{mass_initial / 1000:.3f}'
    # Keep the project's fixed mass ledger. Geometry sizing and the stock
    # propulsion/force preprocessors require models outside this screen.
    mission.process.initialize.clear()
    ratios = params['empirical_phase_ratios']
    distances = params['illustrative_noncruise_km']
    cruise_distance = 1000 * (params['illustrative_total_km'] - sum(distances.values()))
    plans = [
        Phase('takeoff', 0., -log(ratios['takeoff'])),
        Phase('climb_acceleration', distances['climb_acceleration'] * 1000.,
              -log(ratios['climb_acceleration'])),
        Phase('cruise', cruise_distance,
              cruise.tsfc * GRAVITY * cruise_distance / (cruise.speed * ld), True),
        Phase('descent', distances['descent'] * 1000., -log(ratios['descent'])),
        Phase('landing_shutdown', 0., -log(ratios['landing_shutdown'])),
    ]
    for index, plan in enumerate(plan_segments(plans, model.dry, loads)):
        mission.append_segment(setup_segment(model, plan, index, cruise, points))
    mission.evaluate()

    rows, pieces = [], []
    expected_previous = np.r_[mass_initial, loads, takeoff_cg]
    route_done = 0.
    for segment in mission.segments:
        c = segment.state.conditions
        s = segment.state.numerics.dimensionless.control_points[:, 0]
        mass = c.weights.vehicle.mass[:, 0]
        fuel = np.column_stack([c.weights.components.mass[tank.fuel.tag][:, 0] for tank in tanks])
        cg = c.weights.vehicle.global_center_of_gravity[:, 0]
        np.testing.assert_allclose(np.r_[mass[0], fuel[0], cg[0]], expected_previous,
                                   rtol=0, atol=TOL_KG)
        np.testing.assert_allclose(mass, model.dry + fuel.sum(axis=1), rtol=0, atol=TOL_KG)
        np.testing.assert_allclose(cg, (model.dry_moment + fuel @ arms) / mass, rtol=0, atol=1e-9)
        np.testing.assert_allclose(mass, mass[0] * np.exp(-segment.burn_exponent * s),
                                   rtol=0, atol=TOL_KG)
        if np.any(fuel < -TOL_KG) or np.any(fuel > capacities + TOL_KG):
            raise ValueError(f'{segment.tag}: invalid computed tank load')
        if segment.event:
            index = TANK_TAGS.index(segment.feeding_tank)
            np.testing.assert_allclose(fuel[-1, index], 0., rtol=0, atol=TOL_KG)
        expected_previous = np.r_[mass[-1], fuel[-1], cg[-1]]
        distance = route_done + segment.phase.distance_m * segment.phase_span * s
        route_done = distance[-1]
        fuel[np.abs(fuel) < TOL_KG] = 0.
        for i, progress in enumerate(s):
            rows.append(dict(
                phase=segment.phase.name, phase_fraction=segment.phase_start + segment.phase_span * progress,
                route_km=distance[i] / 1000., mass_t=mass[i] / 1000., fuel_t=fuel[i].sum() / 1000.,
                wing_left_t=fuel[i, 1] / 2000., wing_right_t=fuel[i, 1] / 2000.,
                annular_trim_t=fuel[i, 0] / 1000., cg_x_m=cg[i],
                thrust_required_kN=mass[i] * GRAVITY / ld / 1000. if segment.phase.cruise else '',
            ))
        pieces.append(dict(
            phase=segment.phase.name, feed=segment.feeding_tank, event=segment.event,
            phase_fraction=rows[-1]['phase_fraction'], route_km=rows[-1]['route_km'],
            burned_t=(mass[0] - mass[-1]) / 1000.,
            end_fuel_t=rows[-1]['fuel_t'], end_mass_t=rows[-1]['mass_t'],
            wing_left_t=rows[-1]['wing_left_t'], wing_right_t=rows[-1]['wing_right_t'],
            annular_trim_t=rows[-1]['annular_trim_t'], end_cg_x_m=cg[-1],
        ))
    nominal_burn = -mass_initial * expm1(-sum(p.exponent for p in plans)) / 1000.
    reserve = .1178 * nominal_burn
    return dict(
        variant=variant, ld=ld, takeoff_mass_t=mass_initial / 1000.,
        initial_annular_trim_t=loads[0] / 1000., initial_wings_t=loads[1] / 1000.,
        takeoff_cg_x_m=takeoff_cg, takeoff_nose_load_pct=ground_state(model, takeoff_cg),
        minimum_ring_for_takeoff_t=(model.dry_moment + fuel_total * arms[1] -
                                   mass_initial * model.aft_ground_cg) / (arms[1] - arms[0]) / 1000.,
        maximum_wing_fuel_cg_for_takeoff_m=(mass_initial * model.aft_ground_cg - model.dry_moment -
                                            annular * arms[0]) / loads[1],
        cruise_entry_thrust_kN=next(r['thrust_required_kN'] for r in rows if r['phase'] == 'cruise'),
        nominal_required_trip_t=nominal_burn, reserve_proxy_t=reserve,
        total_required_with_reserve_t=nominal_burn + reserve,
        shortfall_with_reserve_t=nominal_burn + reserve - fuel_total / 1000.,
        mission_end=rows[-1], touchdown=next(
            (p for p in pieces if p['phase'] == 'descent' and p['phase_fraction'] > 1. - 1e-11
             and p['event'] != 'fuel_exhausted'), None),
        pieces=pieces, controls=rows,
    )


def plot_results(output, cases, ground_band):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 1, figsize=(10, 6.6), sharex=True, layout='constrained')
    labels = ['Euler pressure', 'Pressure + estimated skin friction']
    colors = ['#246699', '#b75422']
    for case, label, color in zip(cases, labels, colors):
        rows = case['controls']
        # Advance along the ordered phases, including the zero-distance ground legs.
        order = ['takeoff', 'climb_acceleration', 'cruise', 'descent', 'landing_shutdown']
        x = [order.index(r['phase']) + r['phase_fraction'] for r in rows]
        axes[0].plot(x, [r['fuel_t'] for r in rows], color=color, label=label)
        axes[0].plot(x, [r['annular_trim_t'] for r in rows], color=color, linestyle='--')
        axes[1].plot(x, [r['cg_x_m'] for r in rows], color=color)
    axes[0].set_ylabel('Remaining fuel (t)')
    axes[0].plot([], [], color='0.35', linestyle='--', label='Forward trim tank')
    axes[0].legend(frameon=False, loc='upper right')
    axes[1].set_ylabel('Longitudinal CG, X (m)')
    for left, right in [(0, 1), (4, 5)]:
        axes[1].fill_between([left, right], *ground_band, color='#449977', alpha=.17,
                             label='Ground CG screening band' if left == 0 else None)
    axes[1].legend(frameon=False, loc='lower center')
    axes[1].set_xticks(np.arange(.5, 5.5), ['Takeoff', 'Climb / accel.', 'Cruise', 'Descent', 'Landing / taxi'])
    axes[1].set_xlim(0, 5)
    for ax in axes:
        ax.grid(axis='y', alpha=.23)
        for boundary in range(1, 5):
            ax.axvline(boundary, color='0.85', linewidth=.7)
    fig.suptitle('Ma25 | Prescribed mission with 162.744 t initial fuel')
    fig.savefig(output / 'fuel-and-cg.png', dpi=175)
    plt.close(fig)


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--points', type=int, default=16)
    args = parser.parse_args()
    if args.points < 8:
        parser.error('--points must be at least 8')
    args.output.mkdir(parents=True, exist_ok=True)
    reference = read_json(REFERENCE)
    params = reference['inputs']
    vehicle = build_packaged_vehicle(read_json(CONTINUOUS_LAYOUT), args.output)
    tanks = tuple(tank_collection(vehicle)[tag] for tag in TANK_TAGS)
    dry = fsum(float(r['质量 (t)']) * 1000. for r in vehicle.fixed_mass_ledger)
    dry_moment = fsum(float(r['质量矩 (t·m)']) * 1000. for r in vehicle.fixed_mass_ledger)
    np.testing.assert_allclose(dry / 1000., params['dry_plus_payload_t'], rtol=0, atol=1e-8)
    nose_x = vehicle.landing_gears.nose_gear.origin[0][0]
    main_stations = [gear.origin[0][0] for gear in vehicle.landing_gears if gear.tag.startswith('main_gear')]
    np.testing.assert_allclose(main_stations, main_stations[0], rtol=0, atol=1e-9)
    main_x = main_stations[0]
    band = tuple(main_x - f * (main_x - nose_x) for f in reversed(NOSE_LOAD_FRACTION))
    model = Data(vehicle=vehicle, tanks=tanks, dry=dry, dry_moment=dry_moment,
                 fuel_line_tag=vehicle.networks.fuel.fuel_lines.fuel_line.tag,
                 aft_ground_cg=band[1], main_x=main_x, nose_x=nose_x)
    atmosphere = RCAIDE.Framework.Analyses.Atmospheric.US_Standard_1976()
    altitude = params['altitude_km'] * 1000.
    mach = params['mach']
    speed = mach * atmosphere.compute_values(altitude).speed_of_sound.item()
    cruise = Data(atmosphere=atmosphere, altitude=altitude, mach=mach, speed=speed,
                  tsfc=params['TSFC_reference_lb_lbf_h'] * TSFC_SI)
    variants = [('pressure', params['euler_ld_pressure']), ('pressure_friction', params['ld_with_friction'])]
    loads = [('reference', params['takeoff_fuel_t'] * 1000.), ('mtow', vehicle.mass_properties.max_takeoff - dry)]
    report = dict(
        rcaide_version=RCAIDE.__version__, geometry_hash=vehicle.source_geometry_hash,
        inputs_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in (CONTINUOUS_LAYOUT, REFERENCE)},
        zero_fuel_mass_t=dry / 1000., zero_fuel_cg_x_m=dry_moment / dry,
        mtow_t=vehicle.mass_properties.max_takeoff / 1000., cruise_mach=mach, cruise_altitude_m=altitude,
        cruise_speed_m_s=speed, tsfc_lb_lbf_h=params['TSFC_reference_lb_lbf_h'],
        conceptual_reserve_fraction=.1178, ground_cg_band_m=band,
        minimum_ring_only_fuel_for_ground_aft_limit_t=(
            (dry_moment - dry * band[1]) / (band[1] - tank_cg(tanks[0])[0]) / 1000.
        ),
        tank_capacity_t={tank.tag: tank.capacity_kg / 1000. for tank in tanks},
        tank_cg_x_m={tank.tag: float(tank_cg(tank)[0]) for tank in tanks},
        old_local_cruise_entry_drag_kN=reference['local_pressure_and_friction']['entry_drag_kN'],
        assumed_thrust_reference_kN=reference['local_pressure_and_friction']['thrust_reference_kN'],
        scope=('RCAIDE mission sequence, cruise kinematics, tank/aircraft mass integration and CG. '
               'Prescribed non-cruise ratios, constant cruise L/D and TSFC, fixed tank CGs, '
               'symmetric wings first, then ideal access to annular trim fuel. '
               'Propulsion network, flight forces and trim are not solved.'),
        cases={},
    )
    history = []
    for loading, fuel in loads:
        for variant, ld in variants:
            key = f'{loading}_{variant}'
            case = case_analysis(model, fuel, variant, ld, cruise, params, args.points)
            report['cases'][key] = case
            history.extend(dict(case=key, **row) for row in case['controls'])
    plot_results(args.output, [report['cases'][f'reference_{variant}'] for variant, _ in variants], band)
    for case in report['cases'].values():
        del case['controls']
        if case['touchdown']:
            case['touchdown']['nose_load_at_touchdown_pct'] = ground_state(model, case['touchdown']['end_cg_x_m'])
    with (args.output / 'history.csv').open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(history[0]))
        writer.writeheader()
        writer.writerows(history)
    (args.output / 'mission.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(args.output / 'mission.json')


if __name__ == '__main__':
    main()

