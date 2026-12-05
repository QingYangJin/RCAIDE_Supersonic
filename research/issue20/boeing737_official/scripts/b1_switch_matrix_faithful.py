# -*- coding: utf-8 -*-
"""B1 忠实复现质量预处理：先 geometry() 再 mass_properties()，与任务求解顺序一致。
输出 2x2 开关矩阵 + 关键中间量（全精度），并计算质量闭合。
"""
import os, json
import numpy as np
import importlib

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

GEO = importlib.import_module('RCAIDE.Library.Mission.Common.Pre_Process.geometry').geometry
MPM = importlib.import_module('RCAIDE.Library.Mission.Common.Pre_Process.mass_properties').mass_properties

def build():
    v = ns['vehicle_setup']()
    c = ns['configs_setup'](v)
    a = ns['analyses_setup'](c)
    m = ns['mission_setup'](a)
    m = ns['missions_setup'](m)
    return m

def snap(mp):
    d = {}
    for k in ('max_takeoff','takeoff','operating_empty','payload','fuel','max_fuel',
              'max_zero_fuel','max_payload','min_payload'):
        v = mp.get(k, None)
        try: d[k] = float(np.squeeze(v)) if v is not None else None
        except Exception: d[k] = str(v)
    wb = mp.get('weight_breakdown')
    if wb is not None:
        try:
            d['wb_empty_total'] = float(wb['empty']['total'])
            d['wb_op_items'] = float(wb['operational_items']['total']) if 'operational_items' in wb else None
            d['wb_payload_total'] = float(wb['payload']['total']) if 'payload' in wb else None
        except Exception as e:
            d['wb_err'] = repr(e)[:150]
    return d

# 先看默认值（未做任何修改）
rows = []
for label, ow, uf, urw in [('default(official)', None, None, None),
                           ('ow=False', False, None, None),
                           ('uf=False', None, False, None),
                           ('ow=F,uf=F', False, False, None),
                           ('run_weights=False', True, True, False)]:
    m = build()
    if ow is not None:
        for seg in m.base_mission.segments.values():
            seg.analyses.weights.settings.overwrite_operating_empty_weight = ow
            seg.analyses.weights.settings.update_fuel_mass = uf if uf is not None else seg.analyses.weights.settings.update_fuel_mass
            seg.analyses.weights.print_weight_analysis_report = False
            if urw is not None:
                seg.analyses.weights.settings.run_weights_analysis = urw
    _segs = list(m.base_mission.segments)
    before = snap(_segs[0].analyses.vehicle.mass_properties)
    GEO(m.base_mission)          # 与求解顺序一致
    MPM(m.base_mission)
    after = snap(_segs[0].analyses.vehicle.mass_properties)
    r = {'case': label, 'before': before, 'after': after}
    a = after
    if None not in (a['operating_empty'], a['payload'], a['fuel'], a['takeoff']):
        r['closure_oew_payload_fuel_minus_takeoff'] = a['operating_empty'] + a['payload'] + a['fuel'] - a['takeoff']
    rows.append(r)
    print('---', label)
    print('  before:', json.dumps(before, ensure_ascii=False))
    print('  after :', json.dumps(after, ensure_ascii=False))
    print('  closure:', r.get('closure_oew_payload_fuel_minus_takeoff'))

json.dump(rows, open(os.path.join(HERE, 'b1_switch_matrix_faithful.json'), 'w'), indent=1, ensure_ascii=False)
print()
print('=== 输入自洽性（vehicle_setup 后）===')
m = build()
mp = list(m.base_mission.segments)[0].analyses.vehicle.mass_properties
oew0, mf0, mtow0 = float(mp.operating_empty), float(mp.max_fuel), float(mp.max_takeoff)
print('  OEW=%.2f  max_fuel=%.2f  MTOW=%.2f' % (oew0, mf0, mtow0))
print('  OEW + max_fuel = %.2f  vs MTOW = %.2f  ⇒ 超出 %.2f kg' % (oew0+mf0, mtow0, oew0+mf0-mtow0))
# 油箱几何
_v0 = list(m.base_mission.segments)[0].analyses.vehicle
net = _v0.networks['fuel'].fuel_lines['fuel_line'].fuel_tanks['fuel_tank']
print('  fuel_tank.lengths.external=%.4f widths=%.4f heights=%.4f' % (net.lengths.external, net.widths.external, net.heights.external))
print('  fuel_tank.volume_properties.net_volume=%.6e' % net.volume_properties.net_volume)
print('  fuel_tank.fuel.mass_properties.mass=%.6e' % net.fuel.mass_properties.mass)
print('  fuel_tank 是否有 internal_volume 属性:', 'internal_volume' in net)
print('  net.keys 中 internal_volume:', [k for k in net.keys() if 'volume' in k.lower()])
