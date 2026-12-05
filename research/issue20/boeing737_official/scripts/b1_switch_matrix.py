# -*- coding: utf-8 -*-
"""B1 核心：Weights 覆盖开关 2x2 对照矩阵。
只做质量预处理（mass_properties(mission)），不求解任务段，秒级完成。
"""
import os, json, copy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

from RCAIDE.Library.Mission.Common.Pre_Process.mass_properties import mass_properties

def build():
    v = ns['vehicle_setup']()
    c = ns['configs_setup'](v)
    a = ns['analyses_setup'](c)
    m = ns['mission_setup'](a)
    m = ns['missions_setup'](m)
    return a, m

rows = []
for ow in (True, False):
    for uf in (True, False):
        a, m = build()
        # 找到 weights 分析对象，改设置
        seg0 = m.base_mission.segments[0]
        w = seg0.analyses.weights
        w.settings.overwrite_operating_empty_weight = ow
        w.settings.update_fuel_mass = uf
        w.print_weight_analysis_report = False
        # 传播到所有段（每段有自己的 analyses 副本？先看）
        n_set = 0
        for seg in m.base_mission.segments:
            if seg.analyses.weights is not None:
                seg.analyses.weights.settings.overwrite_operating_empty_weight = ow
                seg.analyses.weights.settings.update_fuel_mass = uf
                seg.analyses.weights.print_weight_analysis_report = False
                n_set += 1
        try:
            mass_properties(m.base_mission)
            mp = m.base_mission.segments[0].analyses.vehicle.mass_properties
            rows.append(dict(overwrite_oew=ow, update_fuel=uf, n_seg_set=n_set,
                             operating_empty=float(mp.operating_empty),
                             payload=float(mp.payload), fuel=float(mp.fuel),
                             takeoff=float(mp.takeoff), max_takeoff=float(mp.max_takeoff),
                             max_fuel=float(mp.max_fuel), max_zero_fuel=float(mp.max_zero_fuel),
                             closure=float(mp.operating_empty+mp.payload+mp.fuel-mp.takeoff)))
        except Exception as e:
            rows.append(dict(overwrite_oew=ow, update_fuel=uf, error=repr(e)[:300]))

print('=== 2x2 开关矩阵（预处理后 segment0 的 vehicle.mass_properties）===')
for r in rows:
    print(json.dumps(r, ensure_ascii=False))
json.dump(rows, open(os.path.join(HERE, 'b1_switch_matrix.json'), 'w'), indent=1)

# 附带：fuel_tank 相关属性在预处理前后的值
a, m = build()
seg = m.base_mission.segments[0]
ft = seg.analyses.vehicle.networks[0].fuel_lines[0].fuel_tanks[0]
print()
print('=== fuel_tank 属性（预处理前）===')
print('  internal_volume (脚本设的扁平属性) =', ft.get('internal_volume'))
print('  volume_properties.net_volume        =', ft.volume_properties.get('net_volume'))
print('  fuel.mass_properties.mass           =', ft.fuel.mass_properties.get('mass'))
print('  lengths/widths/heights              =', ft.lengths.get('external'), ft.widths.get('external'), ft.heights.get('external'))
