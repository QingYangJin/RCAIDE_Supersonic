# -*- coding: utf-8 -*-
"""A2/A3 出图：737-800 空中多段任务剖面（Issue #21 A 系列图）。"""
import os, sys, json, math
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import rcParams

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
FIG = os.path.join(OUT, 'fig')
CSV = os.path.join(OUT, 'csv')
S_REF = 124.6  # 737-800 机翼参考面积 m^2（公开值，用于 D=CD*q*S 换算）

rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
rcParams['axes.unicode_minus'] = False

def isa(h):
    h = np.asarray(h, float)
    T = np.where(h < 11000.0, 288.15 - 0.0065 * h, 216.65)
    p = np.where(h < 11000.0, 101325.0 * (1.0 - 2.2557e-5 * h) ** 5.2559,
                 22632.0 * np.exp(-(h - 11000.0) / 6341.6))
    rho = p / (287.05 * T)
    a = np.sqrt(1.4 * 287.05 * T)
    return T, p, rho, a

def cas_from(tas, mach, h):
    T, p, rho, a = isa(h)
    qc = p * ((1.0 + 0.2 * mach ** 2) ** 3.5 - 1.0)
    return a[0] * 0.0 + 340.294 * np.sqrt(5.0 * ((qc / 101325.0 + 1.0) ** (2.0 / 7.0) - 1.0))

def load(p):
    return json.load(open(p, encoding='utf-8'))

def cat(segs, key):
    xs, ys = [], []
    for s in segs:
        r = np.asarray(s['range'], float) / 1000.0
        y = np.asarray(s[key], float)
        xs.append(r); ys.append(y)
    return np.concatenate(xs), np.concatenate(ys)

def seg_bounds(segs):
    b = []
    for s in segs:
        b.append((s['tag'], s['range'][0] / 1000.0, s['range'][-1] / 1000.0))
    return b

def vlines(ax, segs, top):
    for i, (tag, r0, r1) in enumerate(seg_bounds(segs)):
        if i:
            ax.axvline(r0, color='0.75', lw=0.8, ls='--', zorder=0)

def main():
    ap = sys.argv[1] if len(sys.argv) > 1 else os.path.join(OUT, 'a2_results.json')
    pre = sys.argv[2] if len(sys.argv) > 2 else 'A2'
    os.makedirs(FIG, exist_ok=True); os.makedirs(CSV, exist_ok=True)
    d = load(ap); segs = d['segments']; sm = d['summary']
    R, H = cat(segs, 'altitude')
    _, TAS = cat(segs, 'true_airspeed')
    _, M = cat(segs, 'mach')
    _, MS = cat(segs, 'mass')
    _, FC = cat(segs, 'fuel_consumption_cum')
    _, TH = cat(segs, 'thrust')
    _, CL = cat(segs, 'cl')
    _, CD = cat(segs, 'cd')
    _, TL = cat(segs, 'throttle')
    _, T = cat(segs, 't')
    _, FX = cat(segs, 'res_force_x')
    _, FZ = cat(segs, 'res_force_z')
    _T_, _P_, RHO, _A_ = isa(H)
    Q = 0.5 * RHO * TAS ** 2
    D = CD * Q * S_REF
    CAS = cas_from(TAS, M, H)
    bounds = seg_bounds(segs)

    # --- 1 高度-航程 ---
    fig, ax = plt.subplots(figsize=(9, 4.2))
    ax.plot(R, H / 1000.0, '-', color='#1f77b4', lw=1.8)
    vlines(ax, segs, 11)
    ax.set_xlabel('航程 range (km)'); ax.set_ylabel('高度 altitude (km)')
    ax.set_title('%s 高度-航程剖面（含地面滑跑=0，空中段 7 段）' % pre)
    ax.grid(alpha=0.3)
    for tag, r0, r1 in bounds:
        ax.text((r0 + r1) / 2, H.max() / 1000.0 * 0.92, tag, ha='center', fontsize=7, color='0.35')
    fig.tight_layout(); fig.savefig(os.path.join(FIG, pre + '_altitude_range.png'), dpi=160)
    fig.savefig(os.path.join(FIG, pre + '_altitude_range.pdf')); plt.close(fig)

    # --- 2 速度/Mach-航程 ---
    fig, ax = plt.subplots(figsize=(9, 4.2))
    ax.plot(R, TAS, '-', color='#d62728', lw=1.8, label='TAS (m/s)')
    ax.plot(R, CAS, '--', color='#ff7f0e', lw=1.4, label='CAS (m/s)')
    vlines(ax, segs, 11); ax.set_xlabel('航程 range (km)'); ax.set_ylabel('空速 (m/s)')
    ax.grid(alpha=0.3); ax.legend(loc='lower right')
    ax2 = ax.twinx(); ax2.plot(R, M, '-', color='#2ca02c', lw=1.2, label='Mach')
    ax2.set_ylabel('Mach'); ax2.set_ylim(0, 0.9)
    ax.set_title('%s TAS / CAS / Mach-航程' % pre)
    fig.tight_layout(); fig.savefig(os.path.join(FIG, pre + '_speed_range.png'), dpi=160)
    fig.savefig(os.path.join(FIG, pre + '_speed_range.pdf')); plt.close(fig)

    # --- 3 质量-航程 ---
    fig, ax = plt.subplots(figsize=(9, 4.2))
    ax.plot(R, MS / 1000.0, '-', color='#2ca02c', lw=1.8)
    vlines(ax, segs, 11); ax.set_xlabel('航程 range (km)'); ax.set_ylabel('质量 mass (t)')
    ax.set_title('%s 质量-航程（%.3f → %.3f t，耗油 %.1f kg）' % (pre, MS[0] / 1000.0, MS[-1] / 1000.0, sm['fuel_total_kg']))
    ax.grid(alpha=0.3)
    fig.tight_layout(); fig.savefig(os.path.join(FIG, pre + '_mass_range.png'), dpi=160)
    fig.savefig(os.path.join(FIG, pre + '_mass_range.pdf')); plt.close(fig)

    # --- 4 累积油耗-航程 ---
    fig, ax = plt.subplots(figsize=(9, 4.2))
    ax.plot(R, FC, '-', color='#9467bd', lw=1.8)
    vlines(ax, segs, 11); ax.set_xlabel('航程 range (km)'); ax.set_ylabel('累积油耗 (kg)')
    ax.set_title('%s 累积油耗-航程（总 %.1f kg）' % (pre, FC[-1]))
    ax.grid(alpha=0.3)
    fig.tight_layout(); fig.savefig(os.path.join(FIG, pre + '_cumfuel_range.png'), dpi=160)
    fig.savefig(os.path.join(FIG, pre + '_cumfuel_range.pdf')); plt.close(fig)

    # --- 5 各段耗油柱状 ---
    tags = [s['tag'] for s in segs]
    dm = [float(s['mass'][0] - s['mass'][-1]) for s in segs]
    tseg = [float(s['t'][-1] - s['t'][0]) for s in segs]
    rseg = [(float(s['range'][-1]) - float(s['range'][0])) / 1000.0 for s in segs]
    fig, ax = plt.subplots(figsize=(9, 4.2))
    bars = ax.bar(range(len(tags)), dm, color='#1f77b4', alpha=0.85)
    ax.set_xticks(range(len(tags))); ax.set_xticklabels(tags, rotation=25, ha='right')
    ax.set_ylabel('本段耗油 (kg)'); ax.grid(alpha=0.3, axis='y')
    for b, v, ts, rs in zip(bars, dm, tseg, rseg):
        ax.text(b.get_x() + b.get_width() / 2, v, '%.0f\n%.0fs/%.0fkm' % (v, ts, rs), ha='center', va='bottom', fontsize=7)
    ax.set_ylim(0, max(dm) * 1.25)
    ax.set_title('%s 各段耗油与时长/航程' % pre)
    fig.tight_layout(); fig.savefig(os.path.join(FIG, pre + '_seg_fuel.png'), dpi=160)
    fig.savefig(os.path.join(FIG, pre + '_seg_fuel.pdf')); plt.close(fig)

    # --- 6 推力/阻力/油门 + 残差 ---
    fig, axes = plt.subplots(2, 2, figsize=(11, 6.4))
    ax = axes[0][0]
    ax.plot(R, TH / 1000.0, '-', color='#d62728', lw=1.6, label='推力 T (kN)')
    ax.plot(R, D / 1000.0, '--', color='#1f77b4', lw=1.4, label='阻力 D (kN)')
    vlines(ax, segs, 11); ax.set_ylabel('kN'); ax.legend(fontsize=8); ax.grid(alpha=0.3)
    ax.set_title('推力与阻力', fontsize=10)
    ax = axes[0][1]
    ax.plot(R, TL, '-', color='#ff7f0e', lw=1.6)
    ax.axhline(1.0, color='0.4', ls=':', lw=1); ax.axhline(0.0, color='0.4', ls=':', lw=1)
    vlines(ax, segs, 11); ax.set_ylabel('throttle [-]'); ax.grid(alpha=0.3)
    ax.set_title('油门（限 [0,1]）', fontsize=10)
    ax = axes[1][0]
    ax.plot(R, TH / np.maximum(D, 1e-9), '-', color='#2ca02c', lw=1.6)
    ax.axhline(1.0, color='0.4', ls=':', lw=1)
    vlines(ax, segs, 11); ax.set_ylabel('T/D [-]'); ax.grid(alpha=0.3)
    ax.set_title('推力/阻力比（>1 = 加速或爬升）', fontsize=10)
    ax = axes[1][1]
    ax.semilogy(R, np.abs(FX) + 1e-12, '-', color='#9467bd', lw=1.2, label='|res force_x|')
    ax.semilogy(R, np.abs(FZ) + 1e-12, '--', color='#8c564b', lw=1.2, label='|res force_z|')
    vlines(ax, segs, 11); ax.set_ylabel('残差 (N, log)'); ax.legend(fontsize=8); ax.grid(alpha=0.3)
    ax.set_title('求解残差（机器精度 = 收敛）', fontsize=10)
    for ax in axes[1]: ax.set_xlabel('航程 range (km)')
    fig.suptitle('%s 推进/阻力/油门/残差' % pre)
    fig.tight_layout(); fig.savefig(os.path.join(FIG, pre + '_thrust_throttle.png'), dpi=160)
    fig.savefig(os.path.join(FIG, pre + '_thrust_throttle.pdf')); plt.close(fig)

    # --- CSV ---
    import csv
    p = os.path.join(CSV, pre + '_profile.csv')
    with open(p, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(['range_km','t_s','altitude_m','tas_ms','cas_ms','mach','mass_kg','mass_rate_kgps','cum_fuel_kg','cl','cd','thrust_N','drag_N','throttle','res_fx_N','res_fz_N','pitch_rad'])
        _, MR = cat(segs, 'mass_rate')
        _, PT = cat(segs, 'pitch')
        for i in range(len(R)):
            w.writerow([round(float(R[i]),4), round(float(T[i]),3), round(float(H[i]),2), round(float(TAS[i]),4), round(float(CAS[i]),4), round(float(M[i]),6), round(float(MS[i]),4), round(float(MR[i]),6), round(float(FC[i]),4), round(float(CL[i]),6), round(float(CD[i]),6), round(float(TH[i]),2), round(float(D[i]),2), round(float(TL[i]),6), float('%.3e' % FX[i]), float('%.3e' % FZ[i]), round(float(PT[i]),6)])
    print('[fig]', pre, '->', FIG)
    print('[csv]', p)

    # --- 逐段汇总 CSV ---
    p2 = os.path.join(CSV, pre + '_segments.csv')
    with open(p2, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(['tag','n','t0','t1','dt','alt0','alt1','v0','v1','mach_max','mass0','mass1','dmass','range0','range1','drange_km','thrust_min','thrust_max','throttle_min','throttle_max','cl_min','cl_max','cd_min','cd_max','converged'])
        for s in segs:
            w.writerow([s['tag'], s['n_points'], s['t'][0], s['t'][-1], s['t'][-1]-s['t'][0], s['altitude'][0], s['altitude'][-1], s['true_airspeed'][0], s['true_airspeed'][-1], max(s['mach']), s['mass'][0], s['mass'][-1], s['mass'][0]-s['mass'][-1], s['range'][0], s['range'][-1], (s['range'][-1]-s['range'][0])/1000.0, min(s['thrust']), max(s['thrust']), min(s['throttle']), max(s['throttle']), min(s['cl']), max(s['cl']), min(s['cd']), max(s['cd']), s['converged']])
    print('[csv]', p2)

if __name__ == '__main__':
    main()