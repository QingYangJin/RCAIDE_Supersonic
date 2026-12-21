from pathlib import Path
import csv,json,math
from scipy.integrate import solve_ivp
p=Path(__file__).resolve().parent
r=json.loads((p/'results.json').read_text(encoding='utf-8'))
i=r['inputs']
qS=i['q_kPa']*1000*i['ref_area_m2']
g=9.80665
speed=i['cruise_speed_m_s']
tsfc=1.12*.45359237/4.4482216152605/3600
b=i['local_slope_dCD_dCL']
cf=i['friction_cd']
cl0=i['euler_cl']
cd0=i['euler_cd_pressure']
m0=r['local_pressure_and_friction']['entry_mass_t']*1000
mlow=r['local_pressure_and_friction']['exit_mass_t']*1000
distance=r['local_pressure_and_friction']['cruise_km_until_lower_cl']*1000
def f(x,y):
    cd=cd0+b*(y[0]*g/qS-cl0)+cf
    return [-tsfc*qS*cd/speed]
mend=solve_ivp(f,(0,distance),[m0],rtol=1e-11,atol=1e-7).y[0,-1]
assert abs(mend-mlow)<.01, (mend,mlow)
for c in r['scenarios']:
    assert abs(c['require_with_reserve_t'] - c['nominal_trip_burn_t']*1.1178)<1e-8
    assert abs(c['nominal_final_mass_t']+c['nominal_trip_burn_t']-i['mass_takeoff_t'])<1e-8
print('PASS: independent numerical integration and mission mass-reserve identities')
