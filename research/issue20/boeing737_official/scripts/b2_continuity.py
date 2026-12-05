# -*- coding: utf-8 -*-
"""B2：逐段状态连续性 / 单位 / 速度关系核查（两版对照）。
不跑求解器，只分析已落盘的 official_segments.json 与 baseline_segments.json。"""
import json, os, math
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
OFFI = os.path.join(HERE, 'official_segments.json')
REPO = os.path.join(HERE, '..', 'boeing737_check', 'out', 'baseline_segments.json')

out = {}

def load_offi():
    d = json.load(open(OFFI, encoding='utf-8'))
    segs = []
    for s in d['segments']:
        segs.append(dict(tag=s['tag'], t=np.array(s['time'], float),
                         alt=np.array(s['altitude'], float), tas=np.array(s['true_airspeed'], float),
                         mach=np.array(s['mach'], float), rng=np.array(s['range_km'], float),
                         mass=np.array(s['mass'], float)))
    return segs

def load_repo():
    d = json.load(open(REPO, encoding='utf-8'))
    segs = []
    for s in d['segments']:
        segs.append(dict(tag=s['tag'], t=np.array(s['t'], float),
                         alt=np.array(s['altitude'], float), tas=np.array(s['true_airspeed'], float),
                         mach=np.array(s['mach'], float), rng=np.array(s['range'], float)/1000.0,
                         mass=np.array(s['mass'], float)))
    return segs

def isa(alt_m):
    """ISA 标准大气：返回 (T[K], p[Pa], rho)"""
    a = np.asarray(alt_m, float)
    T0, p0, L, R, g = 288.15, 101325.0, 0.0065, 287.05287, 9.80665
    T = np.where(a < 11000, T0 - L*a, 216.65)
    p = np.where(a < 11000, p0*(1 - L*a/T0)**(g/(R*L)),
                 p0*(1 - L*11000/T0)**(g/(R*L))*np.exp(-g*(a-11000)/(R*216.65)))
    rho = p/(R*T)
    return T, p, rho

def audio_speed(T):
    return np.sqrt(1.4*287.05287*T)

def analyse(segs, name):
    r = dict(name=name, per_seg=[], continuity=[])
    for s in segs:
        T, p, rho = isa(s['alt'])
        a = audio_speed(T)
        mach_isa = s['tas']/a
        macherr = None
        if np.all(np.isfinite(s['mach'])) and len(s['mach']) == len(mach_isa):
            macherr = float(np.nanmax(np.abs(s['mach'] - mach_isa)))
        # CAS: 由 TAS/Mach 反推 qc 再换算 (简化：用等熵关系)
        # qc = p*((1+0.2*M^2)^3.5 - 1)
        M = s['mach']
        qc = p*((1 + 0.2*M**2)**3.5 - 1)
        # CAS from qc: p0=101325
        cas = np.sqrt(5*(101325.0/rho*0 + 1)*( (qc/101325.0 + 1)**(1/3.5) - 1)/0.2) * np.sqrt(101325.0/(1.225*287.05287*288.15)) if False else None
        r['per_seg'].append(dict(
            tag=s['tag'], n=len(s['t']),
            alt0=float(s['alt'][0]), alt1=float(s['alt'][-1]),
            tas0=float(s['tas'][0]), tas1=float(s['tas'][-1]),
            mach0=float(s['mach'][0]) if np.isfinite(s['mach'][0]) else None,
            mach1=float(s['mach'][-1]) if np.isfinite(s['mach'][-1]) else None,
            tas_min=float(np.nanmin(s['tas'])), tas_max=float(np.nanmax(s['tas'])),
            mach_isa_maxerr=macherr,
            tas_nonmono=int(np.sum(np.diff(s['tas']) < -1e-9)),
        ))
    # 段间连续性（用时间与状态）
    for i in range(1, len(segs)):
        p, c = segs[i-1], segs[i]
        r['continuity'].append(dict(
            prev=p['tag'], cur=c['tag'],
            dt_gap=float(c['t'][0] - p['t'][-1]),
            d_alt=float(c['alt'][0] - p['alt'][-1]),
            d_tas=float(c['tas'][0] - p['tas'][-1]),
            d_mass=float(c['mass'][0] - p['mass'][-1]),
            d_rng=float(c['rng'][0] - p['rng'][-1]),
        ))
    return r

rep = analyse(load_repo(), 'repo')
off = analyse(load_offi(), 'official')
out['repo'] = rep
out['official'] = off
json.dump(out, open(os.path.join(HERE, 'b2_continuity.json'), 'w'), indent=1, ensure_ascii=False)

for ds in (rep, off):
    print('='*70)
    print(ds['name'])
    print(f"{'tag':24s} {'alt0':>8s} {'alt1':>8s} {'tas0':>8s} {'tas1':>8s} {'mach_isa_err':>12s} {'tas_nonmono':>11s}")
    for s in ds['per_seg']:
        print(f"{s['tag']:24s} {s['alt0']:8.1f} {s['alt1']:8.1f} {s['tas0']:8.2f} {s['tas1']:8.2f} "
              f"{(s['mach_isa_maxerr'] if s['mach_isa_maxerr'] is not None else float('nan')):12.3e} {s['tas_nonmono']:11d}")
    print('--- 段间连续性（应为 0 或极小）---')
    for c in ds['continuity']:
        print(f"{c['prev']:22s} -> {c['cur']:16s} dt={c['dt_gap']:9.4f} dalt={c['d_alt']:9.3f} dtas={c['d_tas']:8.3f} dmass={c['d_mass']:9.3f} drng={c['d_rng']:9.6f}")
printf = None
