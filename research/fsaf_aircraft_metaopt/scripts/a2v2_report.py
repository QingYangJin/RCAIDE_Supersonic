# -*- coding: utf-8 -*-
"""A2/G7 诊断报告生成（Issue #23 §8）。"""
import io, os, json, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
sys.path.insert(0, HERE)
from g2_evaluator import VARS, X0, LO, HI, NAMES, TASK_MATRIX, FROZEN, MODEL_VERSION

NL = chr(10)
BT = chr(96)


def main():
    d = json.load(io.open(os.path.join(RES, 'a2v2_perturbation.json'), encoding='utf-8'))
    rs = {r['tag']: r for r in d['results']}
    L = []
    L.append('# A2/G7 诊断验证报告（Issue #23 · 修复后评价器）')
    L.append('')
    L.append('> 由 ' + BT + 'scripts/a2v2_batch.py' + BT + ' 采集、' + BT + 'scripts/a2v2_report.py' + BT + ' 生成，未手工转录。')
    L.append('> 评价器：' + BT + 'scripts/g2_evaluator.py' + BT + '（model_version = %s）' % MODEL_VERSION)
    L.append('')
    L.append('## 0 批次信息')
    L.append('')
    L.append('| 项 | 值 |')
    L.append('|---|---:|')
    L.append('| 点数 | %d |' % d['n_points'])
    L.append('| 并发 | %d |' % d['concurrency'])
    L.append('| 总墙钟 | %.1f s（%.2f h）|' % (d['total_wall_s'], d['total_wall_s'] / 3600))
    L.append('| 吞吐 | **%.2f 点/小时** |' % d['throughput_pts_per_hour'])
    nfeas = sum(1 for r in d['results'] if r.get('feasible'))
    ncache = sum(1 for r in d['results'] if r.get('cache_hit'))
    L.append('| 可行 | %d / %d |' % (nfeas, d['n_points']))
    L.append('| 缓存命中 | %d |' % ncache)
    L.append('')

    L.append('## 1 G0 任务契约：巡航航程语义核验')
    L.append('')
    L.append('| 任务 | cruise_range_km | cruise_mach | 巡航段实飞 km | 误差 | 总空中航程 km | 目标 kg | 可行 |')
    L.append('|---|---:|---:|---:|---:|---:|---:|---|')
    for nm in ('D01', 'D02', 'F01'):
        r = rs.get('x0_' + nm)
        if not r or not r.get('summary'):
            L.append('| %s | - | - | - | - | - | - | 缺失 |' % nm); continue
        s = r['summary']; tk = TASK_MATRIX[nm]
        L.append('| %s | %.1f | %.3f | %.4f | %.2e | %.4f | %s | %s |' % (
            nm, tk['cruise_range_km'], tk['cruise_mach'], s['cruise_range_km'],
            s['cruise_range_km'] - tk['cruise_range_km'], s['total_air_range_km'],
            ('%.3f' % r['objective']) if r.get('objective') else '-',
            'YES' if r.get('feasible') else 'NO'))
    L.append('')
    L.append('**关键**：巡航段 distance 直接等于任务给定值（无总航程配平循环），总空中航程作为求解输出另行报告。')
    L.append('')

    L.append('## 2 G3/G4 结构与燃油链（x0 三任务）')
    L.append('')
    L.append('| 任务 | W_wing kg | dW kg | OEW kg | 油箱净容积 m3 | max_fuel kg | 装载裕度 kg | m_start kg |')
    L.append('|---|---:|---:|---:|---:|---:|---:|---:|')
    for nm in ('D01', 'D02', 'F01'):
        r = rs.get('x0_' + nm)
        if not r or not r.get('summary'):
            continue
        s = r['summary']
        L.append('| %s | %.2f | %+.2f | %.1f | %.4f | %.1f | %+.1f | %.1f |' % (
            nm, s['structural']['W_wing_x'], s['structural']['delta_W_wing'],
            s['structural']['OEW'], s['tank']['net_volume_m3'], s['tank']['max_fuel_kg'],
            s['tank']['max_fuel_kg'] - FROZEN['fuel_start_kg'], s['m_start']))
    L.append('')

    L.append('## 3 G14 全变量敏感性（D01）')
    L.append('')
    base = rs.get('x0_D01')
    L.append('| 变量 | 名称 | 幅度 | 下限点 kg | 上限点 kg | d kg | d% | 可行(下/上) |')
    L.append('|---|---|---:|---:|---:|---:|---:|---|')
    rows = []
    for name, unit, b0, lo, hi in VARS:
        rp = rs.get('%s_p_D01' % name); rm = rs.get('%s_m_D01' % name)
        if not (rp and rm and rp.get('diagnostic') and rm.get('diagnostic')):
            L.append('| %s | %s | - | - | - | - | - | 缺失 |' % (name, unit)); continue
        df = rp['diagnostic'] - rm['diagnostic']
        dp = 100 * df / base['diagnostic'] if base and base.get('diagnostic') else 0
        L.append('| %s | %s | %.5g | %.3f | %.3f | %+.3f | %+.4f%% | %s/%s |' % (
            name, unit, (hi - lo) * 0.10, rm['diagnostic'], rp['diagnostic'], df, dp,
            'OK' if rm.get('feasible') else 'FAIL', 'OK' if rp.get('feasible') else 'FAIL'))
        rows.append((name, unit, df, dp, rp, rm))
    L.append('')
    L.append('### 3.1 影响力排序')
    L.append('')
    L.append('| 排名 | 变量 | 名称 | abs d kg | abs d% | 灵敏度 kg/unit |')
    L.append('|---:|---|---|---:|---:|---:|')
    srt = sorted(rows, key=lambda z: -abs(z[2]))
    for i, (name, unit, df, dp, rp, rm) in enumerate(srt, 1):
        amp = (HI[name] - LO[name]) * 0.10
        L.append('| %d | %s | %s | %.3f | %.4f%% | %.2f |' % (
            i, name, unit, abs(df), abs(dp), abs(df) / (2 * amp) if amp else 0))
    L.append('')

    L.append('## 4 强敏感变量跨任务复核（D02）')
    L.append('')
    L.append('| 变量 | D01 d% | D02 d% | 方向一致 |')
    L.append('|---|---:|---:|---|')
    b2 = rs.get('x0_D02')
    for nm in ('x5', 'x9', 'x10', 'x13'):
        r1 = next((z for z in rows if z[0] == nm), None)
        rp = rs.get('%s_p_D02' % nm); rm = rs.get('%s_m_D02' % nm)
        if not (r1 and rp and rm and rp.get('diagnostic') and rm.get('diagnostic') and b2):
            L.append('| %s | - | - | 缺失 |' % nm); continue
        d2 = 100 * (rp['diagnostic'] - rm['diagnostic']) / b2['diagnostic']
        same = 'YES' if (d2 > 0) == (r1[3] > 0) else 'NO'
        L.append('| %s | %+.4f%% | %+.4f%% | %s |' % (nm, r1[3], d2, same))
    L.append('')

    L.append('## 5 边界角点（下降段稳健性）')
    L.append('')
    L.append('| 点 | 目标 kg | 可行 | failure codes | 最小推力 N | 油门下限 |')
    L.append('|---|---:|---|---|---:|---:|')
    for r in d['results']:
        if not r['tag'].startswith('corner_'):
            continue
        m = r.get('margins') or {}
        L.append('| %s | %s | %s | %s | %s | %s |' % (
            r['tag'], ('%.3f' % r['objective']) if r.get('objective') else '-',
            'YES' if r.get('feasible') else 'NO',
            ','.join(r.get('codes') or [])[:60] or '-',
            ('%.0f' % m['thrust_min_n']) if m.get('thrust_min_n') is not None else '-',
            ('%.4f' % m['throttle_min']) if m.get('throttle_min') is not None else '-'))
    L.append('')

    L.append('## 6 不可行点登记')
    L.append('')
    bad = [r for r in d['results'] if r.get('feasible') is False]
    if bad:
        L.append('| 点 | 任务 | 诊断油耗 kg | failure codes |')
        L.append('|---|---|---:|---|')
        for r in bad:
            L.append('| %s | %s | %s | %s |' % (
                r['tag'], r['task'],
                ('%.3f' % r['diagnostic']) if r.get('diagnostic') else '-',
                ', '.join(r.get('codes') or [])))
    else:
        L.append('**无。%d 点全部可行。**' % d['n_points'])
    L.append('')

    L.append('## 7 解析失败点')
    L.append('')
    perr = [r for r in d['results'] if r.get('parse_error')]
    if perr:
        L.append('| 点 | 错误 |')
        L.append('|---|---|')
        for r in perr:
            L.append('| %s | %s |' % (r['tag'], r['parse_error'][:120]))
    else:
        L.append('无。')
    L.append('')

    out = os.path.join(ROOT, 'reports', 'A2v2_perturbation.md')
    io.open(out, 'w', encoding='utf-8', newline=NL).write(NL.join(L) + NL)
    print('[OK]', out)


if __name__ == '__main__':
    main()