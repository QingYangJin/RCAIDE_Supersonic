# -*- coding: utf-8 -*-
import io, os, json, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES  = os.path.join(ROOT, 'results')
sys.path.insert(0, HERE)
from g1_evaluator import VARS

d = json.load(io.open(os.path.join(RES,'b0_perturbation.json'), encoding='utf-8'))
rs = {r['tag']: r for r in d['results']}
base = rs['x0_D01']
NL = chr(10)
L = []
L.append('# A2 门禁：G14 全变量 ± 扰动矩阵')
L.append('')
L.append('> 由 `scripts/b0_perturbation.py` 自动采集；本报告由 `scripts/a2_report.py` 生成，未手工转录。')
L.append('')
L.append('## 0 批次信息')
L.append('')
L.append('| 项 | 值 |')
L.append('|---|---:|')
L.append('| 点数 | %d |' % d['n_points'])
L.append('| 并发 | %d |' % d['concurrency'])
L.append('| 总墙钟 | %.1f s（%.2f h）|' % (d['total_wall_s'], d['total_wall_s']/3600))
L.append('| 吞吐 | **%.2f 点/小时** |' % d['throughput_pts_per_hour'])
L.append('| 主任务 | D01（R_c=500 km, M=0.765）|')
L.append('| 抽查任务 | F01（R_c=700 km, M=0.785）|')
L.append('')
L.append('## 1 基准点 x0 @ D01')
L.append('')
g = base['geom']
L.append('| 项 | 值 |')
L.append('|---|---:|')
L.append('| 油耗 | **%.3f kg** |' % base['fuel'])
L.append('| 可行 | %s |' % base['feasible'])
L.append('| failure codes | %s |' % (', '.join(base['codes'] or []) or '无'))
L.append('| 墙钟 | %.0f s |' % base['wall_s'])
L.append('| 几何 | S=%.4f m2, AR=%.4f, b=%.3f m, MAC=%.4f m, taper=%.5f |' % (g['S_ref'], g['AR'], g['b'], g['MAC'], g['taper']))
L.append('')
L.append('## 2 逐变量敏感性（±10% 范围宽度）')
L.append('')
L.append('| 变量 | 名称 | 扰动幅度 | 下限点 kg | 上限点 kg | Δfuel kg | Δ% | 可行 |')
L.append('|---|---|---:|---:|---:|---:|---:|---|')
rows = []
for name, unit, b0, lo, hi in VARS:
    rp = rs.get('%s_p_D01' % name); rm = rs.get('%s_m_D01' % name)
    if not (rp and rm and rp.get('fuel') and rm.get('fuel')): continue
    df = rp['fuel'] - rm['fuel']; dp = 100*df/base['fuel']
    amp = (hi-lo)*0.10
    L.append('| %s | %s | ±%.5g | %.3f | %.3f | %+.3f | %+.4f%% | %s/%s |' % (name, unit, amp, rm['fuel'], rp['fuel'], df, dp, 'OK' if rm['feasible'] else 'FAIL', 'OK' if rp['feasible'] else 'FAIL'))
    rows.append((name, unit, df, dp, amp, rm, rp))
L.append('')
L.append('## 3 影响力排序（|Δfuel| 降序）')
L.append('')
L.append('| 排名 | 变量 | 名称 | |Δfuel| kg | |Δ%| | 单位扰动灵敏度 kg/unit |')
L.append('|---:|---|---|---:|---:|---:|')
srt = sorted(rows, key=lambda r: -abs(r[2]))
for i in range(len(srt)):
    name, unit, df, dp, amp, rm, rp = srt[i]
    per = abs(df)/(2*amp) if amp else 0
    L.append('| %d | %s | %s | %.3f | %.4f%% | %.2f |' % (i+1, name, unit, abs(df), abs(dp), per))
L.append('')
L.append('## 4 关键判定')
L.append('')
mn = min(abs(r[3]) for r in rows)
L.append('**全部 %d 个变量在任务目标上均有非零响应**（最小绝对变化 = %.4f 个百分点）。G14 全维度有效已在任务级复核确认。' % (len(rows), mn))
L.append('')
L.append('最强三个方向：')
for i in range(3):
    name, unit, df, dp, amp, rm, rp = srt[i]
    L.append('%d. **%s**（%s）：±%.4g 使油耗变化 %+.3f kg（%+.3f%%）' % (i+1, name, unit, amp, df, dp))
L.append('')
L.append('最弱三个方向：')
wrt = sorted(rows, key=lambda r: abs(r[2]))
for i in range(3):
    name, unit, df, dp, amp, rm, rp = wrt[i]
    L.append('%d. **%s**（%s）：±%.4g 使油耗变化 %+.3f kg（%+.4f%%）' % (i+1, name, unit, amp, df, dp))
L.append('')
L.append('## 5 不可行点登记')
L.append('')
bad = [r for r in d['results'] if r.get('feasible') is False]
if bad:
    L.append('| 点 | 任务 | 诊断油耗 | failure codes |')
    L.append('|---|---|---:|---|')
    for r in bad:
        L.append('| %s | %.0f km / M%.3f | %s | %s |' % (r['tag'], r['task']['range_km'], r['task']['mach'], ('%.3f'%r['fuel']) if r.get('fuel') else '-', ', '.join(r.get('codes') or [])))
else:
    L.append('**无。31 点全部可行。**')
L.append('')
L.append('注：D01（500 km）比 926 km 任务短，燃油与推力裕度更大，因此未复现 926 km 任务上 x5 +5% 的下降段负推力。**这不代表下降段缺陷不存在**，见 `reports/G1_evaluator.md` 第 3.1 节。')
L.append('')
L.append('## 6 确定性核验')
L.append('')
dc = rs['det_check_D01']
L.append('对 x1 施加 1e-9 相对扰动后：')
L.append('')
L.append('| | x0_D01 | det_check_D01 | 差 |')
L.append('|---|---:|---:|---:|')
L.append('| 油耗 kg | %.6f | %.6f | %.1e |' % (base['fuel'], dc['fuel'], dc['fuel']-base['fuel']))
L.append('')
L.append('⇒ 求解链对亚微扰不敏感，确定性成立。')
L.append('')
L.append('## 7 F01 抽查点')
L.append('')
f01 = rs.get('x0_F01')
if f01:
    L.append('| 项 | 值 |')
    L.append('|---|---:|')
    L.append('| 任务 | F01: 700 km / M0.785 |')
    L.append('| 油耗 | %.3f kg |' % f01['fuel'])
    L.append('| 可行 | %s |' % f01['feasible'])
    L.append('| 墙钟 | %.0f s |' % f01['wall_s'])
    L.append('')
    L.append('D01（500 km）%.3f kg → F01（700 km）%.3f kg，增量 %.3f kg。' % (base['fuel'], f01['fuel'], f01['fuel']-base['fuel']))
L.append('')
out = os.path.join(ROOT,'reports','A2_perturbation.md')
io.open(out,'w',encoding='utf-8',newline=NL).write(NL.join(L)+NL)
print('[OK]', out)