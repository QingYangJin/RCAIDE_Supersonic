# -*- coding: utf-8 -*-
"""B2 修复实验前置探测：
1) 燃油网络 propulsor 结构与 reverse_thrust 标志位置
2) Landing 段气动量（CL/CD/lift/drag）逐点，判断气动代理是否在低速大襟翼工况失真
3) Landing 与上一段(descent_5)末速度衔接关系
只读，不重跑 mission（用 official_results.pkl）。
"""
import os, json, pickle
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

out = {}

# ---- 1) 网络结构 ----
v = ns['vehicle_setup']()
c = ns['configs_setup'](v)
print('=== networks ===')
def walk(obj, path, depth=0):
    return
net = v.networks
print('networks keys:', list(net.keys()))
fuel = net['fuel']
print('fuel net attrs:', [k for k in fuel.keys()][:30])
print('fuel propulsors:', list(fuel.propulsors.keys()) if hasattr(fuel,'propulsors') else 'NA')
for name in (list(fuel.propulsors.keys()) if hasattr(fuel,'propulsors') else []):
    p = fuel.propulsors[name]
    print('  propulsor[%s] type=%s' % (name, type(p).__name__))
    print('    has reverse_thrust attr:', 'reverse_thrust' in p, getattr(p,'reverse_thrust','NA'))
    print('    keys sample:', [k for k in p.keys()][:25])
out['propulsor_names'] = list(fuel.propulsors.keys()) if hasattr(fuel,'propulsors') else []
out['propulsors'] = {}
for name in out['propulsor_names']:
    p = fuel.propulsors[name]
    out['propulsors'][name] = {'type': type(p).__name__,
                               'reverse_thrust': bool(getattr(p,'reverse_thrust', False)),
                               'keys': [str(k) for k in p.keys()]}
print('configs:', list(c.keys()))
out['configs'] = list(c.keys())
for tag in out['configs']:
    cfg = c[tag]
    fn = getattr(cfg, 'networks', None)
    rev = None
    if fn is not None and hasattr(fn,'fuel') and hasattr(fn.fuel,'propulsors'):
        rev = {n: bool(getattr(fn.fuel.propulsors[n],'reverse_thrust',False)) for n in fn.fuel.propulsors.keys()}
    out.setdefault('config_reverse', {})[tag] = rev
    print('  config[%s] reverse_thrust per propulsor: %s' % (tag, rev))

# ---- 2) Landing 气动量 ----
res = pickle.load(open(os.path.join(HERE,'official_results.pkl'),'rb'))
segs = list(res.segments)
print('\n=== segments ===')
for i,s in enumerate(segs):
    print(i, s.tag)

land = segs[-1]
cond = land.state.conditions
print('\nLanding conditions top keys:', list(cond.keys()))
aero = cond['aerodynamics']
print('aerodynamics keys:', list(aero.keys()))
for k in aero.keys():
    vv = aero[k]
    try:
        arr = np.squeeze(np.array(vv))
        print('  aero.%s shape=%s sample=%s' % (k, np.array(vv).shape, np.round(arr.ravel()[:4],5).tolist()))
    except Exception as e:
        print('  aero.%s -> %r' % (k, e))

# freestream
fs = cond['freestream']
print('\nfreestream keys:', list(fs.keys()))
out['landing'] = {}
for k in ('altitude','velocity','mach_number','dynamic_pressure','density','speed_of_sound'):
    if k in fs:
        out['landing'][k] = np.array(fs[k]).ravel().tolist()
        print('  fs.%s = %s' % (k, np.round(np.array(fs[k]).ravel(),5).tolist()))

# 上一段
prev = segs[-2]
print('\nprev seg tag:', prev.tag)
pv = np.array(prev.state.conditions.frames.inertial.velocity_vector)
pt = np.array(prev.state.conditions.frames.inertial.time)
print('  prev末速度 =', np.round(pv[-1,:],4).tolist(), ' prev末时刻 =', float(pt[-1,0]))
print('  Landing air_speed_start =', land.air_speed_start, ' air_speed_end =', land.air_speed_end)
out['prev'] = {'tag': prev.tag, 'v_end': pv[-1,:].tolist(), 't_end': float(pt[-1,0]),
               'landing_v_start': float(land.air_speed_start), 'landing_v_end': float(land.air_speed_end)}

json.dump(out, open(os.path.join(HERE,'b2_fix_probe.json'),'w'), indent=1, ensure_ascii=False, default=str)
print('\nsaved b2_fix_probe.json')
