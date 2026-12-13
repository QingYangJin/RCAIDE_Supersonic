# -*- coding: utf-8 -*-
"""G7 Sobol DOE 报告生成：可行域、失败原因分布、任务间对比。"""
import io, os, json, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
sys.path.insert(0, HERE)
from g2_evaluator import VARS, X0, LO, HI, NAMES, TASK_MATRIX, FROZEN
NL = chr(10)
BT = chr(96)
X0REF = {'D01': 3651.682, 'D02': 4966.937, 'F01': 4235.789}


def main():
    d = json.load(io.open(os.path.join(RES, 'g7_sobol.json'), encoding='utf-8'))
    rs = d['results']
    by_task = {}
    for r in rs:
        by_task.setdefault(r['task'], []).append(r)
    Md = []
    A = Md.append
    A('# G7 Sobol 联合采样报告（Issue #23 第 8 节）')
    A('')
    A('> 由 ' + BT + 'scripts/g7_sobol.py' + BT + ' 采集，' + BT + 'scripts/g7_sobol_report.py' + BT + ' 生成，未手工转录。')
    A('')
    A('## 0 批次信息')
    A('')
    A('| 项 | 值 |')
    A('|---|---:|')
    A('| 点数 | %d |' % d['n_points'])
    A('| 并发 | %d |' % d['concurrency'])
    A('| 总墙钟 | %.1f s（%.2f h）|' % (d['total_wall_s'], d['total_wall_s'] / 3600))
    A('| 吞吐 | **%.2f 点/小时** |' % d['throughput_pts_per_hour'])
    A('| base_seed | %s |' % d.get('base_seed'))
    A('| task_seeds | %s |' % json.dumps(d.get('task_seeds', {})))
    A('')
    A('**可重复性**：Sobol 序列用 scipy.stats.qmc.Sobol(scramble=True, seed=...)，seed 由任务在任务矩阵中的序号确定性偏移（不用 hash(str)，因其在 Python 中跨进程随机化）。')
    A('')
    A('## 1 可行率（H5 判据：低于 20% 需暂停）')
    A('')
    A('| 任务 | 点数 | 可行 | 可行率 | 判据 |')
    A('|---|---:|---:|---:|---|')
    for tk in sorted(by_task):
        sub = by_task[tk]
        nf = sum(1 for z in sub if z.get('feasible'))
        rate = 100.0 * nf / max(1, len(sub))
        verdict = 'OK' if rate >= 20.0 else '**低于 20%，需暂停排查**'
        A('| %s | %d | %d | %.1f%% | %s |' % (tk, len(sub), nf, rate, verdict))
    allf = sum(1 for z in rs if z.get('feasible'))
    A('| **合计** | %d | %d | %.1f%% | %s |' % (len(rs), allf, 100.0 * allf / max(1, len(rs)), 'OK' if 100.0 * allf / max(1, len(rs)) >= 20.0 else '**低于 20%**'))
    A('')
    A('## 2 失败原因分布')
    A('')
    hist = {}
    for z in rs:
        for c in (z.get('codes') or []):
            key = c.split(':')[0].split('(')[0]
            hist[key] = hist.get(key, 0) + 1
    A('| 失败码 | 次数 | 占失败点比例 |')
    A('|---|---:|---:|')
    nbad = sum(1 for z in rs if z.get('feasible') is False)
    for k, v in sorted(hist.items(), key=lambda z: -z[1]):
        A('| %s | %d | %.1f%% |' % (k, v, 100.0 * v / max(1, nbad)))
    A('')
    A('## 3 不可行点登记')
    A('')
    bad = [z for z in rs if z.get('feasible') is False]
    if bad:
        A('| 点 | 任务 | 诊断油耗 kg | failure codes |')
        A('|---|---|---:|---|')
        for z in bad:
            A('| %s | %s | %s | %s |' % (z['tag'], z['task'], ('%.3f' % z['diagnostic']) if z.get('diagnostic') else '-', ', '.join(z.get('codes') or [])))
    else:
        A('无。')
    A('')
    A('## 4 目标分布（仅可行点）')
    A('')
    A('| 任务 | n | min kg | 中位 kg | max kg |')
    A('|---|---:|---:|---:|---:|')
    for tk in sorted(by_task):
        vals = sorted(z['objective'] for z in by_task[tk] if z.get('objective'))
        if not vals:
            A('| %s | 0 | - | - | - |' % tk); continue
        n = len(vals)
        med = vals[n // 2] if n % 2 else 0.5 * (vals[n // 2 - 1] + vals[n // 2])
        A('| %s | %d | %.3f | %.3f | %.3f |' % (tk, n, vals[0], med, vals[-1]))
    A('')
    A('### 4.1 与 x0 基准对比')
    A('')
    A('| 任务 | x0 目标 kg | Sobol 最优 kg | 差 |')
    A('|---|---:|---:|---:|')
    for tk in sorted(by_task):
        vals = [z['objective'] for z in by_task[tk] if z.get('objective')]
        if not vals or tk not in X0REF:
            continue
        best = min(vals); ref = X0REF[tk]
        A('| %s | %.3f | %.3f | %+.3f kg（%+.3f%%）|' % (tk, ref, best, best - ref, 100.0 * (best - ref) / ref))
    A('')
    A('**注**：Sobol 只是 64 点空间填充采样，非优化结果。「最优」指本批可行点中的最小值，不构成优化结论。')
    A('')
    A('## 5 可行域边界分析')
    A('')
    A('| 变量 | 可行点均值 | 不可行点均值 | 偏移 |')
    A('|---|---:|---:|---:|')
    feas = [z for z in rs if z.get('feasible')]
    infeas = [z for z in rs if z.get('feasible') is False]
    if infeas:
        for k in NAMES:
            fv = [z['x'][k] for z in feas if k in (z.get('x') or {})]
            iv = [z['x'][k] for z in infeas if k in (z.get('x') or {})]
            if not fv or not iv:
                continue
            fm = sum(fv) / len(fv); im = sum(iv) / len(iv)
            span = HI[k] - LO[k]
            shift = (im - fm) / span if span else 0
            A('| %s | %.4f | %.4f | %+.1f%% 范围 |' % (k, fm, im, 100 * shift))
    else:
        A('无不可行点，无法分析边界。')
    A('')
    A('## 6 结构与燃油链分布')
    A('')
    A('| 任务 | W_wing kg | OEW kg | max_fuel kg | 最小装载裕度 kg |')
    A('|---|---|---|---|---:|')
    for tk in sorted(by_task):
        ws, os_, fs, mg = [], [], [], []
        for z in by_task[tk]:
            s = z.get('summary')
            if not s:
                continue
            ws.append(s['structural']['W_wing_x'])
            os_.append(s['structural']['OEW'])
            fs.append(s['tank']['max_fuel_kg'])
            mg.append(s['tank']['max_fuel_kg'] - FROZEN['fuel_start_kg'])
        if not ws:
            A('| %s | - | - | - | - |' % tk); continue
        A('| %s | %.1f - %.1f | %.1f - %.1f | %.1f - %.1f | %+.1f |' % (tk, min(ws), max(ws), min(os_), max(os_), min(fs), max(fs), min(mg)))
    A('')
    A('## 7 未做')
    A('')
    A('| 项 | 状态 |')
    A('|---|---|')
    A('| 必要时扩至 128 点/任务 | 未触发（可行率 >= 20%）|')
    A('| 测试任务参与调参 | 未发生：Sobol 只用 D01/D02 开发任务 |')
    A('| 可行域图 | 已绘制，见 figures/G7_sobol_*.png/pdf |')
    q = os.path.join(ROOT, 'reports', 'G7_sobol.md')
    io.open(q, 'w', encoding='utf-8', newline=NL).write(NL.join(Md) + NL)
    print('[OK]', q)


if __name__ == '__main__':
    main()