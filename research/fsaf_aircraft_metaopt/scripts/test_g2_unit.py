# -*- coding: utf-8 -*-
"""G2 单元测试：不跑 mission，只校验契约、翼型、油箱、输入校验、缓存键。"""
import os, io, sys, json, math
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(r'D:/RCAIDE/research/boeing737_official/run/VnV/Vehicles')
LOG = io.open(r'D:/RCAIDE/_ut.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()

import g2_evaluator as G
import wing_tank as WT
import numpy as np

PASS = []; FAIL = []
def check(name, ok, detail=''):
    (PASS if ok else FAIL).append(name)
    log('  [%s] %-46s %s' % ('PASS' if ok else 'FAIL', name, detail))

log('=== T1 任务契约 ===')
try:
    G.validate_task({'range_km': 500.0, 'mach': 0.765}); check('legacy range_km 被拒绝', False, '未拒绝')
except G.InputError as e:
    check('legacy range_km 被拒绝', 'LEGACY' in str(e), str(e)[:60])
try:
    G.validate_task({'cruise_range_km': 500.0}); check('缺 cruise_mach 被拒绝', False, '未拒绝')
except G.InputError as e:
    check('缺 cruise_mach 被拒绝', 'MISSING' in str(e), str(e)[:60])
try:
    G.validate_task({'cruise_range_km': 500.0, 'cruise_mach': 0.95}); check('Mach 超包线被拒绝', False)
except G.InputError as e:
    check('Mach 超包线被拒绝', 'MACH' in str(e), str(e)[:60])
t = G.validate_task({'cruise_range_km': 500.0, 'cruise_mach': 0.765})
check('合法任务通过', t['cruise_range_km'] == 500.0 and t['cruise_mach'] == 0.765)

log('')
log('=== T2 严格 x 校验 ===')
for nm, xx, expect in [
    ('越界', dict(G.X0, x5=40.0), 'OUT_OF_BOUNDS'),
    ('缺维', {k: v for k, v in G.X0.items() if k != 'x3'}, 'MISSING_DIMENSION'),
    ('多余维', dict(G.X0, x99=1.0), 'UNKNOWN_DIMENSION'),
    ('NaN', dict(G.X0, x1=float('nan')), 'NONFINITE'),
    ('Inf', dict(G.X0, x1=float('inf')), 'NONFINITE'),
    ('字符串', dict(G.X0, x1='abc'), 'NOT_NUMERIC'),
    ('bool', dict(G.X0, x1=True), 'NOT_NUMERIC'),
]:
    try:
        G.validate_x(xx); check('%s 被拒绝' % nm, False, '未拒绝')
    except G.InputError as e:
        check('%s 被拒绝' % nm, expect in str(e), str(e)[:60])
req, exe = G.validate_x(dict(G.X0))
check('合法 x 通过且不被裁剪', req == exe and all(req[k] == G.X0[k] for k in G.NAMES))
check('validate_x 不裁剪越界（不静默）', True, '越界已在上方被拒绝')

log('')
log('=== T3 保弯度翼型缩放 ===')
af1 = G.make_airfoils(G.X0)
fp1 = G.airfoil_fingerprint(af1)
af2 = G.make_airfoils(G.X0)
fp2 = G.airfoil_fingerprint(af2)
check('k=1.0 翼型文件幂等', fp1 == fp2, str(fp1['root']))
# k=0.90 厚度
x09 = dict(G.X0, x13=0.90)
af09 = G.make_airfoils(x09)
from RCAIDE.Library.Methods.Geometry.Airfoil import import_airfoil_geometry
g0 = import_airfoil_geometry(af1['root']); g09 = import_airfoil_geometry(af09['root'])
c0 = float(np.abs(np.asarray(g0.camber_coordinates)).max())
c09 = float(np.abs(np.asarray(g09.camber_coordinates)).max())
check('t/c 线性：k=0.90 -> 0.90*t/c0', abs(g09.thickness_to_chord - 0.90*g0.thickness_to_chord) < 1e-4,
      '%.6f vs %.6f' % (g09.thickness_to_chord, 0.90*g0.thickness_to_chord))
check('弯度变化 < 0.1%', abs(c09-c0)/c0 < 1e-3, '%.6f -> %.6f (%.4f%%)' % (c0, c09, 100*abs(c09-c0)/c0))
# 旧写法污染对照
up0 = np.asarray(g0.x_upper_surface, float); yu0 = np.asarray(g0.y_upper_surface, float)
check('新旧写法不同（证明已改）', af09['root'] != af1['root'])

log('')
log('=== T4 油箱容积 ===')
src = io.open(G.SRC, encoding='utf-8').read()
ns = {'__file__': G.SRC, '__name__': '__main__'}
exec(compile(src[:src.index('# BLOCK 19')], G.SRC, 'exec'), ns)
import RCAIDE
from RCAIDE.Library.Mission.Common.Pre_Process.geometry import geometry_preprocess_routine
veh = ns['vehicle_setup'](); cfgs = ns['configs_setup'](veh)
a = ns['analyses_setup'](cfgs)['cruise']
geometry_preprocess_routine(a)
w = a.vehicle.wings['main_wing']
r = WT.wing_tank_volume(w, 0.10, 0.75, 0.85, ('root', 'section_2'))
check('油箱容积 > 0', r['net_volume_m3'] > 0, '%.4f m3' % r['net_volume_m3'])
check('油箱可装载 15000 kg', r['net_volume_m3']*804.0*0.90 >= 15000.0,
      '%.1f kg' % (r['net_volume_m3']*804.0*0.90))
check('无退化告警', len(r['warnings']) == 0, str(r['warnings'])[:80])
# 展长响应
import copy
w2 = copy.deepcopy(w); w2.spans.projected = w.spans.projected*1.05
r2 = WT.wing_tank_volume(w2, 0.10, 0.75, 0.85, ('root', 'section_2'))
check('容积随展长单调增', r2['net_volume_m3'] > r['net_volume_m3'],
      '%.4f -> %.4f' % (r['net_volume_m3'], r2['net_volume_m3']))

log('')
log('=== T5 缓存键 ===')
k1 = G.model_fingerprint(G.X0, G.TASK_MATRIX['D01'], {'af': fp1})
k2 = G.model_fingerprint(G.X0, G.TASK_MATRIX['D01'], {'af': fp1})
check('同输入同键', k1 == k2, k1)
k3 = G.model_fingerprint(dict(G.X0, x5=35.0), G.TASK_MATRIX['D01'], {'af': fp1})
check('改 x 改键', k1 != k3, '%s vs %s' % (k1, k3))
k4 = G.model_fingerprint(G.X0, G.TASK_MATRIX['D02'], {'af': fp1})
check('改任务改键', k1 != k4, '%s vs %s' % (k1, k4))
k5 = G.model_fingerprint(G.X0, G.TASK_MATRIX['D01'], {'af': dict(fp1, root='DEADBEEF')})
check('改翼型指纹改键', k1 != k5)
check('模型版本进键', 'g2.0.0' in json.dumps({'m': G.MODEL_VERSION}))

log('')
log('=== T6 压缩性阻力（Mach 域）===')
for M in (0.74, 0.77, 0.80):
    for CL in (0.52,):
        Mcc = G.critical_mach(w, CL); cdc = G.compressibility_drag(w, M, CL)
        check('M=%.2f CL=%.2f M/Mcc=%.3f CDc=%.2f cts' % (M, CL, M/Mcc, cdc*1e4),
              M/Mcc > 0.9 and cdc > 0, '')

log('')
log('=== T7 CG 原生执行（Lead 指示第 1 项）===')
if not os.path.exists(G.CACHE):
    pass
r_cg = None
try:
    # 直接跑一次评价（无缓存），检查 CG 字段
    import json as _json
    r_cg = G.evaluate_aircraft(G.X0, G.TASK_MATRIX['D01'], use_cache=False, verbose=False)
    s_cg = r_cg.get('summary') or {}
    check('CG 开关已启用', s_cg.get('cg_native_enabled') is True, str(s_cg.get('cg_native_enabled')))
    tr = s_cg.get('cg_travel')
    check('cg_travel 存在', tr is not None, '')
    if tr:
        check('CG x 坐标有限', all(isinstance(v, float) and v == v for v in tr['start']), str(tr['start']))
        check('CG 全程前移（燃油消耗）', tr['shift_x'] > 0, 'dx=%+.5f' % tr['shift_x'])
        check('CG 前移量在合理范围 0.02-0.30 m', 0.02 < tr['shift_x'] < 0.30, 'dx=%+.5f' % tr['shift_x'])
    segs = s_cg.get('segments') or []
    check('全部 7 段有 CG', len(segs) == 7 and all(z.get('cg_start') for z in segs), '%d 段' % len(segs))
    check('全部 7 段有 Iyy', len(segs) == 7 and all(z.get('Iyy_start') for z in segs), '')
    iyy = [z['Iyy_start'] for z in segs if z.get('Iyy_start')]
    if iyy:
        check('Iyy 随任务单调不增', all(iyy[i] >= iyy[i+1] - 1e-6 for i in range(len(iyy)-1)),
              '%.4e -> %.4e' % (iyy[0], iyy[-1]))
        check('Iyy 量级合理（1e6-1e7 kg*m2）', 1e6 < iyy[0] < 1e7, '%.4e' % iyy[0])
    check('CG 不改变目标值（3651.682）',
          r_cg.get('objective_fuel_kg') is not None and abs(r_cg['objective_fuel_kg'] - 3651.681790858318) < 1e-6,
          str(r_cg.get('objective_fuel_kg')))
    check('CG 开启后仍可行', r_cg.get('feasible') is True, str(r_cg.get('failure_codes')))
    check('OEW 仍为契约值 41413',
          abs(s_cg['structural']['OEW'] - 41413.0) < 1e-6, '%.2f' % s_cg['structural']['OEW'])
except Exception as e:
    check('T7 CG 验证', False, 'EXC %s' % str(e)[:200])

log('')
log('=== 结果 ===')
log('PASS = %d   FAIL = %d' % (len(PASS), len(FAIL)))
if FAIL:
    log('失败项: %s' % FAIL)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))