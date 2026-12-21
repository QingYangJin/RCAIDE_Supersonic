from pathlib import Path
from statistics import mean
import csv
import json
import math

output = Path(__file__).resolve().parent
candidate = output.parent / 'ma25-tail-trim-drag-20261207/tail-plus-1deg-outer-washout'
geometry = json.loads((candidate / 'geometry.json').read_text())
wet_area = geometry['wetted_m2']
altitude_km, mach, area, cref = 24.30, 3.5, 1200., 34.8472212710228
temperature = 222.65 + (altitude_km - 26.)
gas_constant, gamma, gravity = 287.05287, 1.4, 9.80665
q_kpa = 18.4627 * (temperature / 222.65)**(-gravity / (gas_constant * .001))
pressure_pa = 1000 * q_kpa / (.5 * gamma * mach**2)
density = pressure_pa / (gas_constant * temperature)
speed = mach * math.sqrt(gamma * gas_constant * temperature)
viscosity = 1.716e-5 * (temperature / 273.15)**1.5 * (273.15 + 110.4)/(temperature + 110.4)
reynolds = density * speed * cref / viscosity
recovery = 1 + .71**(1/3)*.2*mach**2
cf_plate = .455/recovery * (math.log10(reynolds)-2.80*math.log10(recovery))**(-2.58)

def reduce_history(label):
    case = output / label
    log = (case / 'solver.log').read_text(encoding='utf-8', errors='replace')
    if 'Exit Success (SU2_CFD)' not in log:
        raise ValueError(f'Solver did not finish successfully in {label}')
    with (case / 'history.csv').open(newline='') as source:
        reader = csv.reader(source, skipinitialspace=True)
        headers = tuple(value.strip() for value in next(reader))
        history = [dict(zip(headers, map(float, row))) for row in reader]
    sample = history[-30:]
    average = {key: mean(row[key] for row in sample) for key in ('CL', 'CD', 'CMy')}
    span = {key: max(row[key] for row in sample) - min(row[key] for row in sample) for key in average}
    lift = q_kpa * area * average['CL']
    pressure_drag = q_kpa * area * average['CD']
    skin_drag = q_kpa * wet_area * .00115
    return dict(case=label, iterations=len(history), average_last_30=average, span_last_30=span,
                density_residual_log10_first=history[0]['rms[Rho]'],
                density_residual_log10_last=history[-1]['rms[Rho]'],
                passes_last_30_force_span_1e_4=max(span.values())<=1e-4,
                lift_kN=lift, pressure_drag_kN=pressure_drag, lift_to_pressure_drag=lift/pressure_drag,
                pressure_plus_legacy_skin_drag_kN=pressure_drag+skin_drag,
                lift_to_pressure_plus_legacy_skin_drag=lift/(pressure_drag+skin_drag),
                pressure_plus_plate_drag_kN=pressure_drag+q_kpa*wet_area*cf_plate,
                lift_to_pressure_plus_plate_drag=lift/(pressure_drag+q_kpa*wet_area*cf_plate))

result = dict(
    candidate=str(candidate.relative_to(output.parent)),
    mach=mach, alpha_deg=4.6342543, dimensionalization_altitude_km=altitude_km,
    dynamic_pressure_kPa=q_kpa, target_pressure_pa=pressure_pa, target_temperature_k=temperature,
    reference_area_m2=area, wetted_area_m2=wet_area,
    friction=dict(legacy_cf=.00115, legacy_cd=.00115*wet_area/area,
                  legacy_drag_kN=q_kpa*wet_area*.00115, reynolds= reynolds,
                  torenbeek_plate_cf=cf_plate, torenbeek_plate_drag_kN=q_kpa*wet_area*cf_plate,
                  torenbeek_plate_drag_times_1p08_kN=q_kpa*wet_area*cf_plate*1.08),
    euler=[reduce_history(label) for label in ('euler', 'euler-m2')
           if (output / label / 'solver.log').exists()
           and 'Exit Success (SU2_CFD)' in (output / label / 'solver.log').read_text(encoding='utf-8', errors='replace')])
summary = json.dumps(result, indent=2, allow_nan=False)
(output / 'summary.json').write_text(summary+'\n', encoding='utf-8')
print(summary)
