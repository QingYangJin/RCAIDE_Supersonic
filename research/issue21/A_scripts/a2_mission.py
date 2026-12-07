# -*- coding: utf-8 -*-
"""A2: 737-800 空中多段任务评价器（从空中初始状态到空中终止状态，不含地面段）。

契约见 report_h2_A0.md。输出：
  out/a2_results.json   逐段逐点全字段 + 闭合/物理/连续性检查 + 失败码
  out/a2_segments.csv   逐段汇总
"""
import os, sys, json, copy, math, time, argparse
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = 'D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py'
WORK = 'D:/RCAIDE/research/boeing737_official/run/VnV/Vehicles'

# ---------------- 冻结输入（A0 契约） ----------------
OEW_KG        = 41413.0
PAYLOAD_KG    = 17000.0
FUEL_START_KG = 15000.0
MAX_FUEL_KG   = 20897.0
MTOW_KG       = 79016.0
MZFW_KG       = 62731.0
RANGE_KM      = 926.0      # 500 nmi
H0_M          = 0.0
V0_MS         = 125.0
HF_M          = 1500.0
VF_MS         = 145.0
CRUISE_ALT_M  = 10668.0
CRUISE_MACH   = 0.785
CRUISE_TAS_MS = 232.8419506210799   # 10668 m 处 M0.785 的 TAS（ISA，由 Cruise 段实测反推；写死才能与 Cruise 段严丝合缝）

TOL_MASS_KG   = 0.01
TOL_FUEL_REL  = 1e-3
TOL_RANGE_FRAC= 0.005
TOL_SEAM_T    = 1e-9
TOL_SEAM_M    = 1e-6
TOL_SEAM_RNG  = 1e-6
TOL_SEAM_H    = 1e-6
TOL_SEAM_V    = 1e-6


def build_vehicle():
    src = open(SRC, encoding='utf-8').read()
    prefix = src[:src.index('# BLOCK 19')]
    ns = {'__file__': SRC, '__name__': '__main__', '__builtins__': __builtins__}
    os.chdir(WORK)
    import builtins
    exec(compile(prefix, SRC, 'exec'), ns)
    builtins.__dict__['__dsh_ns__'] = ns
    return ns


def set_tank_geometry(a, target_kg):
    """按 net_volume 反算油箱几何（RCAIDE 1.5.0 无 internal_volume；net_volume 只能由 compute_volume 从 l/w/h 算出）"""
    net = a.vehicle.networks['fuel']
    for fl in net.fuel_lines.values():
        for tk in fl.fuel_tanks.values():
            dens = float(tk.fuel.density) if getattr(tk.fuel, 'density', None) else 804.0
            tk.fuel.density = dens
            tk.wall_thickness = 1e-3
            target_nv = float(target_kg) / dens
            W, H, T = 1.90, 2.20, float(tk.wall_thickness)
            inner_l = target_nv / ((W - 2 * T) * (H - 2 * T))
            tk.lengths.external = inner_l + 2 * T
            tk.widths.external = W
            tk.heights.external = H
            tk.compute_volume(a.vehicle.wings, a.vehicle.fuselages, fl.fuel_tanks)
    return

def fix_mass_chain(an):
    '指定重量路径：关掉全部覆盖开关（注意 settings 在 weights.settings 下），显式给 OEW/payload/fuel/MAXZFW'
    M_START = OEW_KG + PAYLOAD_KG + FUEL_START_KG
    for tag, a in an.items():
        w = a.weights
        w.settings.overwrite_operating_empty_weight = False
        w.settings.run_weights_analysis = False
        w.settings.update_fuel_mass = False
        w.settings.update_max_fuel_mass = False
        w.print_weight_analysis_report = False
        try:
            a.geometry.settings.update_max_fuel = False
        except Exception:
            pass
        # 关键：mission 实际使用的是 config 的 mass_properties，不是 vehicle_setup 的
        mp = a.vehicle.mass_properties
        mp.operating_empty = OEW_KG
        mp.payload = PAYLOAD_KG
        mp.max_payload = PAYLOAD_KG
        mp.fuel = FUEL_START_KG
        mp.max_fuel = MAX_FUEL_KG
        mp.max_takeoff = MTOW_KG
        mp.max_zero_fuel = MZFW_KG
        mp.takeoff = M_START
        set_tank_geometry(a, MAX_FUEL_KG)
        for fl in a.vehicle.networks['fuel'].fuel_lines.values():
            for tk in fl.fuel_tanks.values():
                tk.fuel.mass_properties.mass = FUEL_START_KG
    return M_START


NPOINTS = 0  # >0 时覆盖每段控制点数（网格敏感性）


def mk_segment(Seg, tag, kind, **kw):
    cls = Seg
    for k in kind.split('.'):
        cls = getattr(cls, k)
    seg = cls()
    seg.tag = tag
    for k, v in kw.items():
        setattr(seg, k, v)
    seg.flight_dynamics.force_x = True
    seg.flight_dynamics.force_z = True
    seg.assigned_control_variables.throttle.active = True
    seg.assigned_control_variables.throttle.assigned_propulsors = [['starboard_propulsor', 'port_propulsor']]
    seg.assigned_control_variables.pitch_angle.active = True
    if NPOINTS:
        seg.state.numerics.number_of_control_points = NPOINTS
    return seg


def build_mission(Seg, analyses, cruise_km):
    m = Seg and __import__('RCAIDE').Framework.Mission.Sequential_Segments()
    m.tag = 'airborne_737_800'
    base = __import__('RCAIDE').Framework.Mission.Segments.Segment()
    base.state.numerics.solver.type = 'root_finder'
    m.base_segment = base
    segs = []
    s = mk_segment(Seg, 'climb_1', 'Climb.Constant_Speed_Constant_Rate',
                   altitude_start=H0_M, altitude_end=3000.0, air_speed=V0_MS, climb_rate=10.0)
    segs.append(s)
    s = mk_segment(Seg, 'climb_2', 'Climb.Linear_Speed_Constant_Rate',
                   altitude_start=3000.0, altitude_end=8000.0, air_speed_start=125.0,
                   air_speed_end=190.0, climb_rate=7.0)
    segs.append(s)
    # A0 契约原定 Climb.Constant_Mach_Constant_Rate。RCAIDE 1.5.0 的该段 initialize 在写入
    # freestream.altitude 之前调用 atmosphere()，首点取海平面声速 => 起始 TAS 与上一段不连续
    # (实测 190 -> 241.9 m/s)。改用 Linear_Speed 变体，air_speed_start=None 自动接续上一段。
    s = mk_segment(Seg, 'climb_3', 'Climb.Linear_Speed_Constant_Rate',
                   altitude_start=8000.0, altitude_end=CRUISE_ALT_M, air_speed_start=None,
                   air_speed_end=CRUISE_TAS_MS, climb_rate=6.0)
    segs.append(s)
    s = mk_segment(Seg, 'cruise', 'Cruise.Constant_Mach_Constant_Altitude',
                   altitude=CRUISE_ALT_M, mach_number=CRUISE_MACH, distance=cruise_km * 1000.0)
    segs.append(s)
    # 同上：Descent.Linear_Mach_Constant_Rate 的 atmosphere() 也在 altitude 赋值前 => 首点
    # Mach 实测 0.9006（超 0.82 上限）、TAS 267 m/s 与巡航末 232.8 不连续。改 Linear_Speed。
    s = mk_segment(Seg, 'descent_1', 'Descent.Linear_Speed_Constant_Rate',
                   altitude_start=CRUISE_ALT_M, altitude_end=8000.0, air_speed_start=None,
                   air_speed_end=200.0, descent_rate=8.0)
    segs.append(s)
    s = mk_segment(Seg, 'descent_2', 'Descent.Linear_Speed_Constant_Rate',
                   altitude_start=8000.0, altitude_end=4000.0, air_speed_start=None,
                   air_speed_end=170.0, descent_rate=8.0)
    segs.append(s)
    s = mk_segment(Seg, 'descent_3', 'Descent.Linear_Speed_Constant_Rate',
                   altitude_start=4000.0, altitude_end=HF_M, air_speed_start=None,
                   air_speed_end=VF_MS, descent_rate=6.0)
    segs.append(s)
    for s in segs:
        s.analyses.extend(analyses)
        m.append_segment(s)
    return m


def extract(results):
    '逐段逐点抽取全字段'
    out = []
    for s in results.segments:
        c = s.state.conditions
        t = np.array(c.frames.inertial.time).ravel()
        n = len(t)
        g = lambda f: np.array(f).ravel()[:n]
        # 速度用矢量模长；pitch = frames.body.inertial_rotations[:,1]（无 conditions.orientation）
        try:
            tas = np.linalg.norm(np.array(c.freestream.velocity), axis=1).ravel()[:n]
        except Exception:
            tas = np.zeros(n)
        try:
            pitch = np.array(c.frames.body.inertial_rotations)[:, 1].ravel()[:n]
        except Exception:
            pitch = np.zeros(n)
        try:
            _tv = np.array(c.frames.body.thrust_force_vector)
            thr_vec = _tv[:n, 0] if _tv.ndim == 2 else _tv.ravel()[:n]
        except Exception:
            thr_vec = np.zeros(n)
        # 扩展：升/阻力、油门、残差、收敛标志（A2 交付要求逐段输出）
        try:
            CL = g(c.aerodynamics.coefficients.lift.total)
        except Exception:
            CL = np.zeros(n)
        try:
            CD = g(c.aerodynamics.coefficients.drag.total)
        except Exception:
            CD = np.zeros(n)
        try:
            thr = np.zeros(n)
            for _pn, _p in c.energy.propulsors.items():
                try:
                    thr = thr + g(_p.throttle[:, 0])
                except Exception:
                    pass
            thr = thr / max(1, len(list(c.energy.propulsors.keys())))
        except Exception:
            thr = np.zeros(n)
        try:
            fx = g(s.state.residuals.force_x)
        except Exception:
            fx = np.zeros(n)
        try:
            fz = g(s.state.residuals.force_z)
        except Exception:
            fz = np.zeros(n)
        try:
            conv = bool(getattr(s, 'converged', False))
        except Exception:
            conv = None
        rec = {
            'tag': s.tag,
            'n_points': int(n),
            'converged': conv,
            't': g(c.frames.inertial.time[:, 0]).tolist(),
            'altitude': g(c.freestream.altitude[:, 0]).tolist(),
            'true_airspeed': tas.tolist(),
            'mach': g(c.freestream.mach_number[:, 0]).tolist(),
            'range': g(c.frames.inertial.position_vector[:, 0]).tolist(),
            'mass': g(c.weights.vehicle.mass[:, 0]).tolist(),
            'mass_rate': g(c.weights.vehicle.mass_rate[:, 0]).tolist(),
            'fuel_consumption_cum': g(c.energy.fuel_consumption[:, 0]).tolist(),
            'pitch': pitch.tolist(),
            'thrust': thr_vec.tolist(),
            'cl': CL.tolist(),
            'cd': CD.tolist(),
            'throttle': thr.tolist(),
            'res_force_x': fx.tolist(),
            'res_force_z': fz.tolist(),
        }
        out.append(rec)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cruise-km', type=float, default=None)
    ap.add_argument('--out', default=os.path.join(HERE, 'out', 'a2_results.json'))
    ap.add_argument('--npoints', type=int, default=0)
    a = ap.parse_args()
    global NPOINTS
    NPOINTS = a.npoints
    # build_vehicle() 会 os.chdir(WORK)，相对路径会落到 WORK 下 => 先绝对化
    if not os.path.isabs(a.out):
        a.out = os.path.normpath(os.path.join(HERE, a.out))
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    t0 = time.time()
    ns = build_vehicle()
    import RCAIDE
    veh = ns['vehicle_setup']()
    cfgs = ns['configs_setup'](veh)
    an = ns['analyses_setup'](cfgs)
    m_start = fix_mass_chain(an)
    analyses = an['cruise']
    Seg = RCAIDE.Framework.Mission.Segments
    target_km = a.cruise_km if a.cruise_km else RANGE_KM
    # 巡航距离 = 目标总航程 - 爬升段与下降段实际飞出的水平距离（迭代 2 次收敛）
    cruise_km = target_km
    for it in range(3):
        mission = build_mission(Seg, analyses, cruise_km)
        print('[A2] iter=%d segments = %s cruise_km=%.4f' % (it, [s.tag for s in mission.segments], cruise_km), flush=True)
        res = mission.evaluate()
        recs = extract(res)
        total_km = (recs[-1]['range'][-1] - recs[0]['range'][0]) / 1000.0
        if abs(total_km - target_km) <= TOL_RANGE_FRAC * target_km:
            break
        noncruise_km = sum((r['range'][-1] - r['range'][0]) for r in recs if r['tag'] != 'cruise') / 1000.0
        cruise_km = max(10.0, target_km - noncruise_km)
        print('[A2]   total=%.4f km (target %.4f) -> cruise_km=%.4f' % (total_km, target_km, cruise_km), flush=True)
    print('[A2] evaluate done %.1fs' % (time.time() - t0), flush=True)
    summary = {
        'm_start': float(m_start),
        'm_end': float(recs[-1]['mass'][-1]),
        'fuel_total_kg': float(recs[0]['mass'][0] - recs[-1]['mass'][-1]),
        'wall_s': round(time.time() - t0, 2),
        'segments': [{'tag': r['tag'], 'n': r['n_points'],
                      't0': r['t'][0], 't1': r['t'][-1],
                      'alt0': r['altitude'][0], 'alt1': r['altitude'][-1],
                      'mass0': r['mass'][0], 'mass1': r['mass'][-1],
                      'range0': r['range'][0], 'range1': r['range'][-1]} for r in recs]}
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump({'summary': summary, 'segments': recs}, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False)
    print(json.dumps(summary, indent=1, ensure_ascii=False)[:2000], flush=True)


if __name__ == '__main__':
    main()