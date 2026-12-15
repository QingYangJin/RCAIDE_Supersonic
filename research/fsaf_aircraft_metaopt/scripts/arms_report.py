# -*- coding: utf-8 -*-
"""六臂实验报告生成（Issue #24 §4）。

输出 reports/arms_<task>_B<B>_s<seed>.md
"""
import os, io, sys, json, argparse
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
from arms_fixed import ALGO_VERSION, RESULT_NAMESPACE
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
REP = os.path.join(ROOT, 'reports')
ADIR = os.path.join(RES, 'arms_%s' % RESULT_NAMESPACE)
FIG = os.path.join(ROOT, 'figures')
sys.path.insert(0, HERE)
from arms_core import ARMS, budget_plan
import g2_evaluator as G

NL = chr(10)
BT = chr(96)


def load(task, B, seed):
    out = {}
    for arm in sorted(ARMS):
        p = os.path.join(ADIR, '%s_%s_B%d_s%d.json' % (task, arm, B, seed))
        if os.path.exists(p):
            out[arm] = json.load(io.open(p, encoding='utf-8'))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--task', required=True)
    ap.add_argument('--B', type=int, default=64)
    ap.add_argument('--seed', type=int, default=20261213)
    args = ap.parse_args()
    data = load(args.task, args.B, args.seed)
    if not data:
        print('无数据'); return

    x0ref = None
    xr = os.path.join(RES, 'x0_reference.json')
    if os.path.exists(xr):
        x0ref = json.load(io.open(xr, encoding='utf-8')).get('x0_reference', {}).get(args.task)

    L = []
    def w(s=''):
        L.append(s)

    w('# 六臂对照实验报告：%s（B=%d, seed=%d）' % (args.task, args.B, args.seed))
    w()
    w('> 由 ' + BT + 'scripts/arms_report.py' + BT + ' 从原始轨迹 JSON 生成，未手工转录。')
    w('> 评价器 ' + BT + 'scripts/g2_evaluator.py' + BT + '（model_version = %s），下降率 %.1f/%.1f/%.1f m/s。' % (
        G.MODEL_VERSION, *G.FROZEN['descent_rates']))
    w()

    w('## 0 实验协议')
    w()
    w('| 项 | 值 |')
    w('|---|---|')
    w('| 任务 | %s（%.0f km / M%.3f）|' % (
        args.task, G.TASK_MATRIX[args.task]['cruise_range_km'], G.TASK_MATRIX[args.task]['cruise_mach']))
    w('| 预算 B | %d 付费评价 / 臂 |' % args.B)
    w('| 共同 seed | %d |' % args.seed)
    w('| 共同初始化 | 32 点（含 x0）|')
    w('| 共享支持轨迹 | 16 点（M04/M05/M06）|')
    w('| 目标 | 七段空中总油耗 kg（越小越好）|')
    w('| 不可行 | objective=null，单独诊断；请求照样计费 |')
    w('| x0 基准 | %.3f kg |' % (x0ref or -1))
    w()

    w('## 1 六臂总表')
    w()
    w('| 臂 | 名称 | 计费 | 真实新点 | 缓存命中 | 内部Mission | 可行 | 可行率 | 最佳 kg | 相对 x0 |')
    w('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|')
    for arm in sorted(data):
        s = data[arm]
        best = s.get('best_objective')
        save = (100.0 * (x0ref - best) / x0ref) if (best and x0ref) else None
        w('| %s | %s | %d | %d | %d | %d | %d | %.1f%% | %s | %s |' % (
            arm, s.get('arm_name', ARMS[arm]['name']),
            s.get('charged', 0), s.get('new_points', 0), s.get('cache_hits', 0),
            s.get('internal_mission_calls', 0), s.get('n_feasible', 0),
            100.0 * (s.get('feasible_rate') or 0),
            ('**%.3f**' % best) if best else 'None',
            ('%+.2f%%' % save) if save is not None else '-'))
    w()

    # 排名
    ranked = sorted([(a, data[a].get('best_objective')) for a in data
                     if data[a].get('best_objective')], key=lambda z: z[1])
    if ranked:
        w('### 1.1 排名（按最佳可行油耗）')
        w()
        w('| 排名 | 臂 | 名称 | 最佳 kg | 相对 x0 |')
        w('|---:|---|---|---:|---:|')
        for i, (a, b) in enumerate(ranked, 1):
            save = (100.0 * (x0ref - b) / x0ref) if x0ref else None
            w('| %d | %s | %s | %.3f | %s |' % (
                i, a, data[a].get('arm_name', ARMS[a]['name']), b,
                ('%+.2f%%' % save) if save is not None else '-'))
        w()
        if x0ref:
            n_better = sum(1 for _, b in ranked if b < x0ref)
            w('**%d / %d 臂优于 x0**（%.3f kg）。' % (n_better, len(ranked), x0ref))
            w()

    w('## 2 计费口径核验')
    w()
    w('| 臂 | 计划 init/support/self | 实际计费 | 一致 |')
    w('|---|---|---:|---|')
    for arm in sorted(data):
        s = data[arm]
        p = budget_plan(args.B, arm)
        plan = '%d/%d/%d' % (p['n_init'], p['n_support'], p['n_self'])
        got = s.get('charged', 0)
        w('| %s | %s | %d | %s |' % (arm, plan, got, 'YES' if got == args.B else 'NO'))
    w()
    tot_charged = sum(data[a].get('charged', 0) for a in data)
    tot_new = sum(data[a].get('new_points', 0) for a in data)
    tot_cache = sum(data[a].get('cache_hits', 0) for a in data)
    w('**六臂合计**：计费 %d，真实新点 %d，缓存命中 %d。' % (tot_charged, tot_new, tot_cache))
    w()
    w('每任务真实新点上界（#24 §3）= 32 + 16 + 3x(self_无支持) + 3x(self_有支持)')
    p_ns = budget_plan(args.B, 'M01')
    p_ws = budget_plan(args.B, 'M04')
    ub = 32 + 16 + 3 * p_ns['n_self'] + 3 * p_ws['n_self']
    w()
    w('B=%d 时理论 = 32 + 16 + 3x%d + 3x%d = **%d**；实测新点 **%d**。' % (
        args.B, p_ns['n_self'], p_ws['n_self'], ub, tot_new))
    w()

    w('## 3 收敛曲线')
    w()
    for ext in ('png', 'pdf'):
        p = os.path.join(FIG, 'arms_%s_B%d_s%d_%s_convergence.%s' % (args.task, args.B, args.seed, G.MODEL_TAG, ext))
        if os.path.exists(p):
            w('- ' + BT + os.path.relpath(p, ROOT).replace(os.sep, '/') + BT)
    for ext in ('png', 'pdf'):
        p = os.path.join(FIG, 'arms_%s_B%d_s%d_%s_bars.%s' % (args.task, args.B, args.seed, G.MODEL_TAG, ext))
        if os.path.exists(p):
            w('- ' + BT + os.path.relpath(p, ROOT).replace(os.sep, '/') + BT)
    w()
    w('![收敛](figures/arms_%s_B%d_s%d_%s_convergence.png)' % (args.task, args.B, args.seed, G.MODEL_TAG))
    w()
    w('![对比](figures/arms_%s_B%d_s%d_%s_bars.png)' % (args.task, args.B, args.seed, G.MODEL_TAG))
    w()

    w('## 4 FSAF 适配审计（M06）')
    w()
    m6 = data.get('M06') or {}
    al = m6.get('adapt_log') or []
    if al:
        a0 = al[0]
        w('| 项 | 值 |')
        w('|---|---|')
        w('| 支持轨迹条数 | %d |' % (len(m6.get('support_trace') or [])))
        w('| 适配次数 | %d |' % len(al))
        if a0.get('kind'):  # v4: 1-step TD-SVGD 五粒子适配
            td = a0.get('td_diag') or {}
            w('| 适配类型 | %s |' % a0.get('kind'))
            w('| 转移数 | %s |' % a0.get('n_transitions'))
            w('| td_error_mean | %.4f |' % td.get('td_error_mean', 0))
            w('| huber | %.4f |' % td.get('huber', 0))
            w('| gamma / fail_penalty | %s / %s |' % (a0.get('gamma'), a0.get('fail_penalty')))
            steps = a0.get('steps') or []
            if steps:
                s0 = steps[0]
                w('| 粒子 delta 范数 | %s |' % str([round(float(v), 4) for v in (s0.get('delta_theta_norm_per_particle') or [])]))
            w('| 粒子哈希 before -> after | %s -> %s |' % (a0.get('particle_hash_before'), a0.get('particle_hash_after')))
            w('| theta 粒子间标准差均值 | %.6f |' % a0.get('theta_particle_std_mean', 0))
        else:
            w('| 长度尺度更新范数 | %.6f |' % a0.get('update_norm', 0))
            w('| ls_before | %s |' % str([round(v, 4) for v in a0.get('ls_before', [])]))
            w('| ls_after | %s |' % str([round(v, 4) for v in a0.get('ls_after', [])]))
        w()
        w('**M06 只使用已付费的 16 次支持评价做适配，未使用全局最优值。**')
        w('**这是航空短轨迹改造版，不是原版 5-shot。**')
    else:
        w('**M06 无适配日志** —— 需检查。')
    w()

    w('## 5 最优可行构型')
    w()
    for arm in sorted(data):
        s = data[arm]
        best = s.get('best_objective')
        if not best:
            continue
        recs = [r for r in (s.get('records') or []) if r.get('objective') == best]
        if not recs:
            continue
        x = recs[0].get('x') or {}
        w('### %s %s（%.3f kg）' % (arm, s.get('arm_name', ARMS[arm]['name']), best))
        w()
        w('| 变量 | 值 | 基准 |')
        w('|---|---:|---:|')
        for k in G.NAMES:
            v = x.get(k)
            if v is None:
                continue
            w('| %s | %.5f | %.5f |' % (k, v, G.X0[k]))
        w()

    w('## 6 结论')
    w()
    if ranked:
        best_arm, best_val = ranked[0]
        w('- 最佳臂：**%s %s**，%.3f kg（相对 x0 %+.2f%%）' % (
            best_arm, data[best_arm].get('arm_name', ARMS[best_arm]['name']), best_val,
            100.0 * (x0ref - best_val) / x0ref if x0ref else 0))
        w('- 六臂全部完成 B=%d 计费，共 %d 计费 / %d 真实新点。' % (args.B, tot_charged, tot_new))
        if args.B <= 64:
            w('- **B=64 仅为闭环验证**：DE/PSO 只有一代更新，不能据此判断算法普遍优劣。')
        w('- 单 seed，不能做统计推断。')
    w()

    os.makedirs(REP, exist_ok=True)
    p = os.path.join(REP, 'arms_%s_B%d_s%d_%s.md' % (args.task, args.B, args.seed, G.MODEL_TAG))
    io.open(p, 'w', encoding='utf-8').write(NL.join(L))
    print('[OK] %s (%d lines)' % (p, len(L)))


if __name__ == '__main__':
    main()