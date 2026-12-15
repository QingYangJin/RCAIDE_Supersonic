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
from arms_core import ARMS, budget_plan, N_INIT, N_SUPPORT
from run_gate import require_go
from arms_fixed import build_driver, ALGO_VERSION, RESULT_NAMESPACE
import resume_runner as RR
from fsaf_policy import FSAFPolicy

# R1.2：新算法独立结果命名空间，旧 JSON 不会被 --skip-existing 当作已完成
OUTDIR = os.path.join(RES, 'arms_%s' % RESULT_NAMESPACE)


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


def assert_fsaf_identity(arm, d):
    """R1.2：M05/M06 启动前必须断言真实 FSAF 身份。"""
    if arm not in ('M05', 'M06'):
        return
    from arms_fixed import FSAFDriver as _F
    if not isinstance(d, _F):
        raise AssertionError('%s 驱动类不是 FSAFDriver，实际 %s' % (arm, type(d).__name__))
    # 断言不是 EI 驱动
    from arms_fixed import GPEIDriver as _G
    if isinstance(d, _G):
        raise AssertionError('%s 是 GPEIDriver，禁止启动' % arm)
    fp = d.fsaf
    if fp.load_info.get('policy', '').find('All keys matched') < 0:
        raise AssertionError('%s policy_net 未完整载入' % arm)
    if fp.load_info.get('value', '').find('All keys matched') < 0:
        raise AssertionError('%s value_net 未完整载入' % arm)
    if fp.load_info.get('n_policy_params') != 121801:
        raise AssertionError('%s policy 参数数异常' % arm)
    if fp.load_info.get('n_value_params') != 121401:
        raise AssertionError('%s value 参数数异常' % arm)
    for fn, v in fp.fingerprint.items():
        if not v.get('ok'):
            raise AssertionError('%s checkpoint 指纹不符: %s' % (arm, fn))
    if d._svgd is None or d._svgd.theta is None:
        raise AssertionError('%s 未载入 theta_710 五粒子' % arm)
    if tuple(d._svgd.theta.shape) != (5, 243202):
        raise AssertionError('%s theta 形状异常 %s' % (arm, tuple(d._svgd.theta.shape)))


def continue_run(d, ckpt):
    """从当前 driver 状态继续跑到预算；每笔付费评价后调用 ckpt()（Issue #26 §0.2）。

    初始化与支持阶段同样逐点落盘：中断在 charged=16（初始化中）或 40（支持中）
    也能从已付费点续跑，不重复计费。after_init / after_support 完成后各再落盘一次。
    """
    if not d._init_done:
        pts = d.propose_init()
        n_done = min(len(d.X), len(pts))
        for x in pts[n_done:]:
            d.evaluate(x, 'init')
            ckpt()
        d._init_done = True
        d.after_init()
        ckpt()
    if d.info['support'] and not d._support_done:
        pts = d.propose_support()
        n_done = max(0, len(d.X) - N_INIT)
        for x in pts[n_done:]:
            d.evaluate(x, 'support')
            ckpt()
        d._support_done = True
        d.after_support()
        ckpt()
    while d.ledger.charged < d.B:
        xs = d.ask(1)
        if not xs:
            break
        x = xs[0]
        rec = d.evaluate(x, 'self')
        d.tell(x, rec)
        ckpt()


def run_one(arm, task_name, B, seed, meta):
    bd = bounds()
    ev = make_evaluator(task_name)
    d = build_driver(arm, task_name, B, seed, G.X0, bd, ev, meta=meta)
    assert_fsaf_identity(arm, d)
    t0 = time.time()

    # Issue #26 §0.2：从 checkpoint 恢复（指纹不符会抛错）
    resumed = False
    try:
        resumed = RR.load_checkpoint(d, OUTDIR, task_name, arm, B, seed,
                                     ALGO_VERSION, G.MODEL_VERSION)
    except RR.ResumeError as e:
        sys.stderr.write('[RESUME] %s %s 指纹不符，从头开始: %s\n' % (task_name, arm, e))
        resumed = False

    def _ckpt():
        try:
            RR.save_checkpoint(d, OUTDIR, task_name, arm, B, seed,
                               ALGO_VERSION, G.MODEL_VERSION)
        except Exception as e:
            sys.stderr.write('[CKPT] 保存失败: %s\n' % str(e)[:120])

    if resumed:
        print('[%s] 从 checkpoint 恢复 charged=%d' % (arm, d.ledger.charged), flush=True)

    # 初始化 → 支持 → 自主：逐笔评价落盘（Issue #26 §0.2 逐点可恢复）
    continue_run(d, _ckpt)

    s = d.ledger.summary()
    s['wall_s'] = round(time.time() - t0, 1)
    s['arm_name'] = ARMS[arm]['name']
    s['algo_version'] = ALGO_VERSION
    s['driver_class'] = type(d).__name__
    s['model_version'] = G.MODEL_VERSION
    s['descent_rates'] = list(G.FROZEN['descent_rates'])
    s['resumed'] = resumed
    if getattr(d, 'adapt_log', None):
        s['adapt_log'] = d.adapt_log
    if getattr(d, 'decision_log', None):
        s['decision_log'] = d.decision_log
    if getattr(d, 'support_trace', None):
        s['support_trace'] = d.support_trace
    if hasattr(d, '_particle_hash'):
        try:
            s['particle_hash_final'] = d._particle_hash()
        except Exception:
            pass
    if hasattr(d, '_net_hash'):
        try:
            s['net_hash_final'] = d._net_hash()
        except Exception:
            pass
    # 收敛曲线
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
    outp = os.path.join(OUTDIR, '%s_%s_B%d_s%d.json' % (task_name, arm, B, seed))
    tmp = outp + '.tmp.%d' % os.getpid()
    io.open(tmp, 'w', encoding='utf-8').write(
        json.dumps(s, ensure_ascii=False, indent=1, default=str))
    os.replace(tmp, outp)
    return s, outp

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--task', required=True)
    ap.add_argument('--B', type=int, default=64)
    ap.add_argument('--seed', type=int, default=20261213)
    ap.add_argument('--arms', default='all')
    ap.add_argument('--skip-existing', action='store_true')
    args = ap.parse_args()

    arms = sorted(ARMS) if args.arms == 'all' else [a.strip() for a in args.arms.split(',')]

    # Issue #25 R4：P2 全局门禁 CLOSED；仅 F8 白名单可放行
    from run_gate import GateClosed
    try:
        require_go('run_arm_experiment.py')
    except GateClosed:
        from f8_whitelist import require_f8
        require_f8(args.task, args.B, arms)
        sys.stderr.write('[RUN GATE] P2 全局 CLOSED，本次通过 F8 白名单放行\n')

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