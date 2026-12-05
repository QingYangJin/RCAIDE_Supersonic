# -*- coding: utf-8 -*-
"""B2 Landing 单段修复对照实验。

思路：完整 build 官方 mission，然后只保留 Landing 段（把前面的段从容器里删掉），
用 descent_5 末状态（质量/位置/时间）作为 Landing 的初值，再用不同"修复"重跑单段。
每个单段求解应该几十秒内完成，只有 Landing。

对照档位：
  base        : 原样（应复现 3108 s 病态）
  fix_vel     : velocity_start 改为上一段末速度模长 144.969 m/s（原来 145 基本相同，预期无变化，作为对照噪声）
  fix_rev     : 启用 fuel network reverse_thrust=True（反推）
  fix_t0      : elapsed_time 初值 20 s（原 30 s）
  fix_nclamp  : monkeypatch ground_forces 使 N = max(N, 0)（地面法向力不允许为负）
  fix_rev_nclamp : 反推 + 钳位
输出 b2_landing_fix.json
"""
import os, json, pickle, importlib, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

# 上一段末状态（从已跑结果取）
res_full = pickle.load(open(os.path.join(HERE, 'official_results.pkl'), 'rb'))
segs_full = list(res_full.segments)
descent5 = segs_full[-2]
land_full = segs_full[-1]
m_end_prev = float(np.squeeze(descent5.state.conditions.weights.vehicle.mass[-1, 0]))
t_end_prev = float(np.squeeze(descent5.state.conditions.frames.inertial.time[-1, 0]))
v_end_prev = float(np.linalg.norm(np.array(descent5.state.conditions.frames.inertial.velocity_vector[-1, :])))
rng_end_prev = float(np.squeeze(descent5.state.conditions.frames.inertial.position_vector[-1, 0])) if 'position_vector' in descent5.state.conditions.frames.inertial else 0.0
print('descent_5 末: mass=%.3f t=%.3f v=%.4f range=%.1f' % (m_end_prev, t_end_prev, v_end_prev, rng_end_prev))

def build_landing_only():
    v = ns['vehicle_setup']()
    c = ns['configs_setup'](v)
    a = ns['analyses_setup'](c)
    m = ns['mission_setup'](a)
    m = ns['missions_setup'](m)
    bm = m.base_mission
    keys = list(bm.segments.keys())
    print('  build segment keys:', keys)
    # 删除除 Landing 外所有段（容器键是 tag 的小写形式）
    for k in keys[:-1]:
        del bm.segments[k]
    print('  kept:', [s.tag for s in list(bm.segments)])
    land = list(bm.segments)[0]
    return m, bm, land

def summarize(land):
    cond = land.state.conditions
    t = np.array(cond.frames.inertial.time).ravel()
    vx = np.array(cond.frames.inertial.velocity_vector)[:, 0]
    mass = np.array(cond.weights.vehicle.mass).ravel()
    rng = np.array(cond.frames.inertial.position_vector)[:, 0]
    d = {'t0': float(t[0]), 't1': float(t[-1]), 'dt': float(t[-1]-t[0]),
         'v0': float(vx[0]), 'v1': float(vx[-1]), 'vmin': float(vx.min()), 'vmax': float(vx.max()),
         'n_reversals': int(np.sum(np.diff(np.sign(np.diff(vx))) != 0)),
         'mass0': float(mass[0]), 'mass1': float(mass[-1]), 'fuel_kg': float(mass[0]-mass[1]) if False else float(mass[0]-mass[-1]),
         'range0': float(rng[0]), 'range1': float(rng[-1]), 'dist_km': float(rng[-1]-rng[0]),
         'elapsed_unknown': None}
    try:
        d['elapsed_unknown'] = float(np.squeeze(land.state.unknowns.elapsed_time))
    except Exception:
        pass
    d['vx'] = vx.tolist()
    d['t'] = t.tolist()
    return d

def run_case(label, setup=None):
    print('\n=== case:', label)
    m, bm, land = build_landing_only()
    # 保留用户设定质量：关闭 weights 覆盖与燃油重算
    for s in list(bm.segments):
        s.analyses.weights.settings.print_weight_analysis_report = False
    if setup is not None:
        setup(m, bm, land)
    # 把 Landing 的初始质量设为上一段末质量
    land.analyses.vehicle.mass_properties.mass = m_end_prev
    try:
        bm.evaluate()
    except Exception as e:
        print('  EVAL FAILED:', repr(e)[:400])
        return {'case': label, 'error': repr(e)[:400]}
    d = summarize(land)
    d['case'] = label
    print('  dt=%.3f s  v %.3f->%.3f (min %.3f max %.3f)  rev=%d  fuel=%.1f kg  dist=%.1f km' %
          (d['dt'], d['v0'], d['v1'], d['vmin'], d['vmax'], d['n_reversals'], d['fuel_kg'], d['dist_km']))
    return d

rows = []

rows.append(run_case('base'))

def fix_rev(m, bm, land):
    land.analyses.networks.fuel.reverse_thrust = True
rows.append(run_case('fix_rev', fix_rev))

def fix_t0(m, bm, land):
    land.state.unknowns.elapsed_time = np.array([[20.0]])
rows.append(run_case('fix_t0', fix_t0))

# 钳位：monkeypatch Update.ground_forces
import RCAIDE.Library.Mission.Common.Update.ground_forces as gf_mod
orig_gf = gf_mod.ground_forces
def clamped_ground_forces(segment):
    conditions = segment.state.conditions
    W = conditions.frames.inertial.gravity_force_vector[:, 2, None]
    fc = conditions.ground.friction_coefficient
    from RCAIDE.Framework.Core import orientation_product
    from RCAIDE.Library.Mission.Common.Update.forces import forces
    T = conditions.frames.wind.transform_to_inertial
    L = orientation_product(T, conditions.frames.wind.force_vector)[:, 2, None]
    N = -(W + L)
    N = np.maximum(N, 0.0)
    Ff = N * fc
    conditions.frames.inertial.ground_force_vector[:, 2] = N[:, 0]
    conditions.frames.inertial.ground_force_vector[:, 0] = Ff[:, 0]
    forces(segment)
    total = conditions.frames.inertial.total_force_vector
    gnd = conditions.frames.inertial.ground_force_vector
    conditions.frames.inertial.total_force_vector[:, :] = total + gnd
gf_mod.ground_forces = clamped_ground_forces
rows.append(run_case('fix_nclamp'))
gf_mod.ground_forces = orig_gf

json.dump(rows, open(os.path.join(HERE, 'b2_landing_fix.json'), 'w'), indent=1, ensure_ascii=False)
print('\nsaved b2_landing_fix.json')
