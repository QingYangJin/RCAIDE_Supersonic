# -*- coding: utf-8 -*-
"""B1 真实质量账：只在 segment 0 求解前抓取 vehicle.mass_properties 与 weight_breakdown。
做法：monkeypatch mass_properties_preprocess_routine，在它执行前后各拍一次快照，然后只跑前 2 段。
"""
import os, json
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

import importlib
MPmod = importlib.import_module('RCAIDE.Library.Mission.Common.Pre_Process.mass_properties')

SNAP = []
_orig = MPmod.mass_properties_preprocess_routine

KEYS = ('max_takeoff','takeoff','operating_empty','payload','fuel','max_fuel','max_zero_fuel',
        'max_payload','min_payload','center_of_gravity')

def snap(mp, label):
    d = {'label': label}
    for k in KEYS:
        v = mp.get(k, '<absent>')
        try: v = float(np.squeeze(v))
        except Exception: v = str(type(v).__name__)
        d[k] = v
    return d

def patched(segment, i=0):
    pre = snap(segment.analyses.vehicle.mass_properties, 'pre_i%d' % i)
    _orig(segment, i)
    post = snap(segment.analyses.vehicle.mass_properties, 'post_i%d' % i)
    wb = segment.analyses.vehicle.mass_properties.get('weight_breakdown')
    if wb is not None:
        try:
            post['wb_empty_total'] = float(wb['empty']['total'])
            post['wb_payload'] = float(wb['payload']['total']) if 'payload' in wb else None
            try:
                post['wb_fuel'] = float(wb['fuel']['total'])
            except Exception:
                post['wb_fuel'] = '<no fuel key>'
            post['wb_keys'] = list(wb.keys())
        except Exception as e:
            post['wb_err'] = repr(e)[:200]
    SNAP.append(pre); SNAP.append(post)

MPmod.mass_properties_preprocess_routine = patched
# 引用它的地方也要换（同模块内全局名查找，OK）

veh = ns['vehicle_setup']()
configs = ns['configs_setup'](veh)
analyses = ns['analyses_setup'](configs)
mission = ns['mission_setup'](analyses)
mission = ns['missions_setup'](mission)

# 只跑前 2 段，节省时间
segs = mission.base_mission.segments
print('total segments:', len(segs), [s.tag for s in segs])
mission.base_mission.segments = segs[:2]

import io, contextlib
buf = io.StringIO()
try:
    with contextlib.redirect_stdout(buf):
        res = mission.base_mission.evaluate()
    out = buf.getvalue()
except Exception as e:
    out = buf.getvalue()
    print('EVAL ERROR:', repr(e)[:400])

# 关键日志行
for line in out.splitlines():
    if any(t in line for t in ('Warning', 'OEW', 'Payload', 'Fuel', 'Takeoff', 'ZFW', 'MTOW', 'Solving')):
        print('LOG|', line[:160])

print()
print('=== 快照 ===')
for d in SNAP:
    print(json.dumps(d, ensure_ascii=False, default=str))
json.dump(SNAP, open(os.path.join(HERE, 'b1_mass_snapshots.json'), 'w'), indent=1, default=str)
print()
print('=== 求解后实际机队质量链 ===')
try:
    for s in res.segments:
        c = s.conditions
        w = c['weights']['vehicle']
        print('  %-10s mass=%.3f mass_rate=%s' % (s.tag, float(np.squeeze(w['mass'])), np.shape(w.get('mass_rate'))))
except Exception as e:
    print('  err', repr(e)[:300])
