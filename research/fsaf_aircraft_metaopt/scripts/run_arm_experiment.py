# -*- coding: utf-8 -*-
"""P1/P2 六臂正式实验驱动（Issue #24 §2）。

用法：
  python run_arm_experiment.py --task D01 --B 64 --seed 20261213 --arms all --workers 8
  python run_arm_experiment.py --task D01 --B 64 --seed 20261213 --arms M01,M02

输出：
  results/arms/<task>/<arm>_B<B>_s<seed>.json   单臂完整轨迹与汇总
  results/arms/<task>/<task>_B<B>_s<seed>_summary.json  六臂汇总

计费口径（Issue #24 §2）：所有算法各自计费；真实新点与计费次数分开。
"""
import os, io, sys, json, time, argparse, traceback
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
sys.path.insert(0, HERE)
import g2_evaluator as G
from arms_core import ARMS, budget_plan
from arms_impl import build_driver

OUTDIR = os.path.join(RES, 'arms')


def load_meta():
    p = os.path.join(RES, 'fsaf_meta.json')
    if os.path.exists(p):
        return json.load(io.open(p, encoding='utf-8'))
    return {}


def make_evaluator(task_name):
    """真实物理评价器包装：每次调用返回完整 rec（含 request_id / cache_hit）。"""
    task = G.TASK_MATRIX[task_name]

    def ev(x, _t):
        return G.evaluate_aircraft(x, task, use_cache=True, verbose=False)
    return ev


def bounds():
    return {'names': G.NAMES,
            'lo': {k: G.LO[k] for k in G.NAMES},
            'hi': {k: G.HI[k] for k in G.NAMES}}


def run_one(arm, task_name, B, seed, meta):
    bd = bounds()
    ev = make_evaluator(task_name)
    d = build_driver(arm, task_name, B, seed, G.X0, bd, ev, meta=meta)
    t0 = time.time()
    s = d.run()
    s['wall_s'] = round(time.time() - t0, 1)
    s['arm_name'] = ARMS[arm]['name']
    s['model_version'] = G.MODEL_VERSION
    s['descent_rates'] = list(G.FROZEN['descent_rates'])
    if getattr(d, 'adapt_log', None):
        s['adapt_log'] = d.adapt_log
    if getattr(d, 'support_trace', None):
        s['support_trace'] = d.support_trace[:32]
    # 收敛曲线：累计最佳可行目标
    best = None
    curve = []
    feas_n = 0
    for r in s['records']:
        y = r.get('objective')
        if y is not None:
            feas_n += 1
            best = y if best is None else min(best, y)
        curve.append({'i': r['charged_index'], 'best': best, 'feasible_n': feas_n,
                      'y': y, 'cache_hit': r.get('cache_hit')})
    s['convergence'] = curve
    s['best_objective'] = best
    os.makedirs(OUTDIR, exist_ok=True)
    p = os.path.join(OUTDIR, '%s_%s_B%d_s%d.json' % (task_name, arm, B, seed))
    io.open(p, 'w', encoding='utf-8').write(
        json.dumps(s, ensure_ascii=False, indent=1, default=str))
    return s, p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--task', required=True)
    ap.add_argument('--B', type=int, default=64)
    ap.add_argument('--seed', type=int, default=20261213)
    ap.add_argument('--arms', default='all')
    ap.add_argument('--skip-existing', action='store_true')
    args = ap.parse_args()

    arms = sorted(ARMS) if args.arms == 'all' else [a.strip() for a in args.arms.split(',')]
    meta = load_meta()
    os.makedirs(OUTDIR, exist_ok=True)

    print('=== 六臂实验 task=%s B=%d seed=%d arms=%s ===' % (
        args.task, args.B, args.seed, ','.join(arms)), flush=True)
    print('model_version=%s descent_rates=%s' % (G.MODEL_VERSION, G.FROZEN['descent_rates']), flush=True)

    results = {}
    for arm in arms:
        p = os.path.join(OUTDIR, '%s_%s_B%d_s%d.json' % (args.task, arm, args.B, args.seed))
        if args.skip_existing and os.path.exists(p):
            results[arm] = json.load(io.open(p, encoding='utf-8'))
            print('[%s] SKIP (已存在) best=%s' % (arm, results[arm].get('best_objective')), flush=True)
            continue
        try:
            s, path = run_one(arm, args.task, args.B, args.seed, meta)
            results[arm] = s
            print('[%s] %-16s charged=%d new=%d cache=%d feas=%d best=%s wall=%.0fs' % (
                arm, ARMS[arm]['name'], s['charged'], s['new_points'], s['cache_hits'],
                s['n_feasible'],
                ('%.3f' % s['best_objective']) if s['best_objective'] else 'None',
                s['wall_s']), flush=True)
        except Exception:
            print('[%s] FAIL %s' % (arm, traceback.format_exc()[-1200:]), flush=True)
            results[arm] = {'arm': arm, 'task': args.task, 'error': traceback.format_exc()[-2000:]}

    # 汇总
    x0ref = None
    xr = os.path.join(RES, 'x0_reference.json')
    if os.path.exists(xr):
        x0ref = json.load(io.open(xr, encoding='utf-8')).get('x0_reference', {}).get(args.task)

    summary = {
        'task': args.task, 'B': args.B, 'seed': args.seed,
        'model_version': G.MODEL_VERSION,
        'descent_rates': list(G.FROZEN['descent_rates']),
        'x0_reference_kg': x0ref,
        'arms': {},
    }
    for arm, s in results.items():
        if s.get('error'):
            summary['arms'][arm] = {'error': s['error'][:500]}
            continue
        best = s.get('best_objective')
        summary['arms'][arm] = {
            'name': ARMS[arm]['name'],
            'charged': s['charged'], 'new_points': s['new_points'],
            'cache_hits': s['cache_hits'],
            'internal_mission_calls': s['internal_mission_calls'],
            'n_feasible': s['n_feasible'],
            'feasible_rate': s['feasible_rate'],
            'best_objective': best,
            'saving_vs_x0_pct': (100.0 * (x0ref - best) / x0ref) if (best and x0ref) else None,
            'wall_s': s['wall_s'],
            'adapt_log': s.get('adapt_log'),
        }
    sp = os.path.join(OUTDIR, '%s_B%d_s%d_summary.json' % (args.task, args.B, args.seed))
    io.open(sp, 'w', encoding='utf-8').write(
        json.dumps(summary, ensure_ascii=False, indent=1, default=str))
    print('', flush=True)
    print('=== 汇总（x0=%.3f kg）===' % (x0ref or -1), flush=True)
    print('%-5s %-16s %8s %8s %8s %12s' % ('arm', 'name', 'charged', 'feas', 'best', 'save%'), flush=True)
    for arm in arms:
        a = summary['arms'].get(arm, {})
        if a.get('error'):
            print('%-5s ERROR %s' % (arm, a['error'][:60]), flush=True)
            continue
        print('%-5s %-16s %8d %8d %8s %12s' % (
            arm, a['name'], a['charged'], a['n_feasible'],
            ('%.2f' % a['best_objective']) if a['best_objective'] else 'None',
            ('%+.3f' % a['saving_vs_x0_pct']) if a.get('saving_vs_x0_pct') is not None else '-'), flush=True)
    print('[OK] %s' % sp, flush=True)


if __name__ == '__main__':
    main()
