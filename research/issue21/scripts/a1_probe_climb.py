# -*- coding: utf-8 -*-
# A1 最小探针：修复质量链后跑单个 Climb 段，验证闭合
import sys, os, json, copy
import numpy as np
SRC='D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py'
src=open(SRC,encoding='utf-8').read()
prefix=src[:src.index('# BLOCK 19')]
ns={'__file__':SRC,'__name__':'__main__','__builtins__':__builtins__}
WORK='D:/RCAIDE/research/boeing737_official/run/VnV/Vehicles'
os.chdir(WORK)
exec(compile(prefix,SRC,'exec'),ns)
import RCAIDE

OEW=41413.0; PAYLOAD=17000.0; FUEL=15000.0
veh=ns['vehicle_setup']()
cfgs=ns['configs_setup'](veh)
an=ns['analyses_setup'](cfgs)

# ---- 质量链修复：指定重量路径 ----
for tag,a in an.items():
    w=a.weights
    w.overwrite_operating_empty_weight=False
    w.run_weights_analysis=False
    w.update_fuel_mass=False
    w.update_max_fuel_mass=False
    w.print_weight_analysis_report=False
    a.geometry.settings.update_max_fuel=False
mp=veh.mass_properties
mp.operating_empty=OEW
mp.payload=PAYLOAD
mp.max_payload=PAYLOAD
mp.fuel=FUEL
mp.max_fuel=max(mp.max_fuel or 0.0, FUEL)
mp.takeoff=None   # 允许重算 = OEW+payload+fuel
mp.max_zero_fuel=None

# 油箱：显式给燃油质量（不靠 net_volume）
net=veh.networks['fuel']
fl=list(net.fuel_lines.values())[0]
tk=list(fl.fuel_tanks.values())[0]
tk.fuel.mass_properties.mass=FUEL

analyses=an['cruise']
mission=RCAIDE.Framework.Mission.Sequential_Segments()
mission.tag='a1_probe'
Seg=RCAIDE.Framework.Mission.Segments
base=Seg.Segment(); base.state.numerics.solver.type='root_finder'
seg=Seg.Climb.Constant_Speed_Constant_Rate()
seg.tag='climb_1'
seg.altitude_start=0.0; seg.altitude_end=3000.0; seg.air_speed=125.0; seg.climb_rate=6.0
seg.flight_dynamics.force_x=True; seg.flight_dynamics.force_z=True
seg.assigned_control_variables.throttle.active=True
seg.assigned_control_variables.throttle.assigned_propulsors=[['starboard_propulsor','port_propulsor']]
seg.assigned_control_variables.pitch_angle.active=True
seg.analyses.extend(analyses)
mission.append_segment(seg)
mission.base_segment=base

r=mission.evaluate()
out={}
for s in r.segments:
    c=s.state.conditions
    t=np.array(c.frames.inertial.time[:,0]) if hasattr(c.frames,'inertial') else None
    m=np.array(c.weights.vehicle.mass[:,0])
    out['seg']=s.tag
    out['t0']=float(t[0]); out['t1']=float(t[-1])
    out['m0']=float(m[0]); out['m1']=float(m[-1])
    out['dm']=float(m[0]-m[-1])
    out['alt0']=float(np.array(c.freestream.altitude[:,0])[0]); out['alt1']=float(np.array(c.freestream.altitude[:,0])[-1])
    d=np.array(c.frames.inertial.position_vector[:,0])
    out['range']=float(np.hypot(d[-1,0]-d[0,0], d[-1,1]-d[0,1]))
    try: out['fuel_field']=float(np.array(c.energy.fuel_consumption[:,0])[-1])
    except Exception: out['fuel_field']=None
    try:
        mr=np.array(c.weights.vehicle.mass_rate[:,0])
        out['integ_mdot']=float(np.trapezoid(-mr,t))
    except Exception as e: out['integ_mdot']='ERR '+str(e)[:80]
print(json.dumps(out,indent=1,ensure_ascii=False,default=str))
print('VEH takeoff=',float(veh.mass_properties.takeoff),'OEW=',float(veh.mass_properties.operating_empty),'fuel=',float(veh.mass_properties.fuel),'MZFW=',float(veh.mass_properties.max_zero_fuel))