from __future__ import annotations
import csv
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT.parent
cruise = json.loads((OUTPUT / 'ma25-su2-cruise-check-20261207/summary.json').read_text(encoding='utf-8'))
mass = json.loads((OUTPUT / 'ma25-cg-static-recheck-20261207/复算结果.json').read_text(encoding='utf-8'))
sweep = OUTPUT / 'ma25-tail-trim-drag-20261207/tail-plus-1deg-outer-washout/airframe/coarse'
p38 = json.loads((sweep / 'M3.5-a+3.80/result.json').read_text(encoding='utf-8'))
p50 = json.loads((sweep / 'M3.5-a+5.00/result.json').read_text(encoding='utf-8'))
point = cruise['euler'][0]
g = 9.80665
mach = 3.5
temperature = cruise['target_temperature_k']
speed = mach * math.sqrt(1.4 * 287.05287 * temperature)
q = cruise['dynamic_pressure_kPa'] * 1000
sref = cruise['reference_area_m2']
m0 = mass['dry_mass_t'] * 1000 + 162744
dry = mass['dry_mass_t'] * 1000
fuel = m0-dry
reserve_factor = 1.1178
takeoff, climb, descent, landing = .995, .92, .985, .992
c_unit = .45359237/4.4482216152605/3600
ld_pressure = point['lift_to_pressure_drag']
ld_total = point['lift_to_pressure_plus_legacy_skin_drag']
mcr_start = m0*takeoff*climb
target_reserve = (dry+(reserve_factor-1)*m0)/reserve_factor

def scenario(label, cruise_km, ld, tsfc):
    c = tsfc*c_unit
    b = math.exp(-g*c*cruise_km*1000/(speed*ld))
    segments = []
    current = m0
    for name, ratio in [('起飞',takeoff),('爬升加速',climb),('巡航',b),('下降',descent),('着陆滑行关车',landing)]:
        after = current*ratio
        segments.append(dict(case=label, phase=name, start_t=current/1000, end_t=after/1000,
                             fuel_t=(current-after)/1000, ratio=ratio))
        current=after
    burn=m0-current
    required=burn*reserve_factor
    range_no_reserve = speed*ld/(g*c)*math.log(mcr_start/(dry/(descent*landing)))/1000
    range_with_reserve = speed*ld/(g*c)*math.log(mcr_start/(target_reserve/(descent*landing)))/1000
    required_m0=dry/(1-reserve_factor*(1-takeoff*climb*b*descent*landing))
    return dict(label=label,cruise_km=cruise_km,ld=ld,tsfc_lb_lbf_h=tsfc,
                nominal_trip_burn_t=burn/1000,nominal_final_mass_t=current/1000,
                negative_fuel_at_end_t=max(0,(dry-current)/1000),
                reserve_addition_t=(required-burn)/1000,require_with_reserve_t=required/1000,
                current_fuel_t=fuel/1000,shortfall_with_reserve_t=(required-fuel)/1000,
                required_takeoff_mass_t=required_m0/1000,
                max_cruise_km_no_reserve=range_no_reserve,
                max_cruise_km_reserve_proxy=range_with_reserve), segments

# Fixed reference cruise 7,400 km, and a route example with 800+300 km
# non-cruise distance; both retain the report's empirical stage fractions.
cases = []
phases = []
for distance, dist_label in [(7400,'原报告巡航7400 km'),(6300,'示例全程7400 km')]:
    for kind, ld in [('Euler压力',ld_pressure),('压力加估算摩擦',ld_total)]:
        for tsfc in (.94,1.12,1.30):
            label=f'{dist_label}/{kind}/TSFC {tsfc:.2f}'
            result, parts=scenario(label,distance,ld,tsfc)
            cases.append(result)
            phases.extend(parts)

# A local pressure polar secant, shifted to pass the independently rerun point.
cl_anchor = point['average_last_30']['CL']
cd_anchor = point['average_last_30']['CD']
slope=(p50['cd_p']-p38['cd_p'])/(p50['cl']-p38['cl'])
mass_low=p38['cl']*q*sref/g
mass_high=p50['cl']*q*sref/g
c = 1.12*c_unit

def local_drag(weight_kg, cf):
    cl=weight_kg*g/(q*sref)
    cd=cd_anchor+slope*(cl-cl_anchor)+cf
    return q*sref*cd

def integrate_local(cf, limit_thrust=776016.0):
    if not mass_low <= mcr_start <= mass_high:
        raise ValueError('Cruise entry is outside local aerodynamic range')
    # The pressure drag is A+B*m and d(m)/dx = -c*D/V.
    b=slope*g
    a=q*sref*(cd_anchor-slope*cl_anchor+cf)
    local_range=speed/(c*b)*math.log((a+b*mcr_start)/(a+b*mass_low))
    d0=local_drag(mcr_start,cf)
    d1=local_drag(mass_low,cf)
    crossing=(limit_thrust-a)/b
    crossing_range=None
    if mass_low <= crossing <= mcr_start:
        crossing_range=speed/(c*b)*math.log((a+b*mcr_start)/(a+b*crossing))/1000
    return dict(valid_mass_t=[mass_low/1000,mass_high/1000],entry_mass_t=mcr_start/1000,
                exit_mass_t=mass_low/1000,cruise_km_until_lower_cl=local_range/1000,
                fuel_t=(mcr_start-mass_low)/1000,entry_drag_kN=d0/1000,
                exit_drag_kN=d1/1000,thrust_reference_kN=limit_thrust/1000,
                mass_at_crossing_t=crossing/1000 if crossing_range is not None else None,
                distance_until_thrust_crossing_km=crossing_range)

inputs=dict(mass_takeoff_t=m0/1000,dry_plus_payload_t=dry/1000,takeoff_fuel_t=fuel/1000,
    payload_t=45,altitude_km=24.3,mach=mach,temperature_K=temperature,cruise_speed_m_s=speed,
    q_kPa=q/1000,ref_area_m2=sref,TSFC_reference_lb_lbf_h=1.12,
    reservation_policy='1.1178 * nominal total trip burn, project conceptual allowance',
    empirical_phase_ratios={'takeoff':takeoff,'climb_acceleration':climb,'descent':descent,'landing_shutdown':landing},
    nominal_total_route_km=7400,reference_cruise_km=7400,
    illustrative_total_km=7400,illustrative_noncruise_km={'climb_acceleration':800,'descent':300},
    noncruise_distance_note='800+300 km is a sensitivity assumption, not a solved flight trajectory',
    euler_cl=cl_anchor,euler_cd_pressure=cd_anchor,euler_ld_pressure=ld_pressure,
    friction_cd=cruise['friction']['legacy_cd'],ld_with_friction=ld_total,
    local_slope_dCD_dCL=slope,pressure_points=[p38['cl'],p50['cl']])
result=dict(inputs=inputs,scenarios=cases,
            local_pressure=integrate_local(0),local_pressure_and_friction=integrate_local(cruise['friction']['legacy_cd']))
(ROOT/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
for filename,data in [('scenarios.csv',cases),('phases.csv',phases)]:
    with (ROOT/filename).open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)
for kind in ['Euler压力','压力加估算摩擦']:
    for tag in ['原报告巡航7400 km','示例全程7400 km']:
        r=next(x for x in cases if x['label']==f'{tag}/{kind}/TSFC 1.12')
        print(r['label'], 'burn=',round(r['nominal_trip_burn_t'],2),
              'reserve=',round(r['reserve_addition_t'],2),
              'short=',round(r['shortfall_with_reserve_t'],2),
              'maxcruise=',round(r['max_cruise_km_reserve_proxy']),
              'massreq=',round(r['required_takeoff_mass_t'],2))
print('local pressure plus friction:',result['local_pressure_and_friction'])
