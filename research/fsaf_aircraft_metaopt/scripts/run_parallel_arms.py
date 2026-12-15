# -*- coding: utf-8 -*-
"""六臂跨臂并行启动器（Issue #24 §2「资源允许可跨臂/跨任务并行，不破坏序贯决策」）。

每个臂在独立子进程中序贯运行（ask->evaluate->tell 严格序贯），
跨臂并行。缓存文件原子追加，六臂共享初始化点会命中缓存。

用法：
  python run_parallel_arms.py --task D01 --B 64 --seed 20261213 --workers 6
"""
import os, io, sys, json, time, argparse, subprocess, shutil
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
TMP = os.path.join(RES, 'tmp', 'arms')
from arms_fixed import ALGO_VERSION, RESULT_NAMESPACE
OUTDIR = os.path.join(RES, 'arms_%s' % RESULT_NAMESPACE)
PY = sys.executable
sys.path.insert(0, HERE)
from arms_core import ARMS
from run_gate import require_go

ALL = sorted(ARMS)


def ledger_lines():
    """分片账本总行数，作为监控心跳（Issue #26 §3.2）。"""
    import g2_evaluator as _G
    shard = os.path.dirname(_G._shard_path(_G.LEDGER))
    if not os.path.isdir(shard):
        return 0
    n = 0
    for f in os.listdir(shard):
        if f.endswith('.jsonl'):
            try:
                with io.open(os.path.join(shard, f), encoding='utf-8', errors='replace') as fh:
                    n += sum(1 for _ in fh)
            except Exception:
                pass
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--task', required=True)
    ap.add_argument('--B', type=int, default=64)
    ap.add_argument('--seed', type=int, default=20261213)
    ap.add_argument('--arms', default='all')
    ap.add_argument('--workers', type=int, default=0, help='0=adaptive')
    ap.add_argument('--skip-existing', action='store_true')
    ap.add_argument('--per-worker-gb', type=float, default=1.5)
    args = ap.parse_args()

    arms = ALL if args.arms == 'all' else [a.strip() for a in args.arms.split(',')]

    # Issue #25 R4：P2 全局门禁 CLOSED；仅 F8 白名单可放行
    from run_gate import GateClosed
    try:
        require_go('run_parallel_arms.py')
    except GateClosed:
        from f8_whitelist import require_f8
        require_f8(args.task, args.B, arms)
        sys.stderr.write('[RUN GATE] P2 全局 CLOSED，本次通过 F8 白名单放行\n')

    os.makedirs(TMP, exist_ok=True)
    os.makedirs(OUTDIR, exist_ok=True)
    tag = '%s_B%d_s%d' % (args.task, args.B, args.seed)

    from adaptive_sched import AdaptiveScheduler
    sched = AdaptiveScheduler(TMP, per_worker_gb=args.per_worker_gb, min_conc=1, max_conc=(args.workers if args.workers > 0 else 8))
    init_conc, pause, reason = sched.evaluate()
    if pause:
        print('[SCHED] 资源不足，拒绝启动: %s' % reason, flush=True)
        sys.stderr.write('[SCHED] refuse: %s' % reason + chr(10))
        return 2
    print('=== 并行六臂 %s arms=%s 起始并发=%d 上限=%d ===' % (
        tag, ','.join(arms), init_conc, sched.max_conc), flush=True)
    t_start = time.time()
    procs = {}
    pending = list(arms)
    running = []
    done = []

    paused = False
    while pending or running:
        cur_conc, pause, reason = sched.evaluate()
        if pause:
            if not paused:
                print('[SCHED] 暂停新增（在跑臂自然结束，不杀）: %s' % reason, flush=True)
            paused = True
            pending = []
            limit = 0
        else:
            limit = cur_conc
        while pending and len(running) < limit:
            arm = pending.pop(0)
            outp = os.path.join(OUTDIR, '%s_%s_B%d_s%d.json' % (args.task, arm, args.B, args.seed))
            if args.skip_existing and os.path.exists(outp):
                print('[%s] SKIP' % arm, flush=True)
                done.append(arm)
                continue
            logp = os.path.join(TMP, '%s_%s.log' % (tag, arm))
            errp = os.path.join(TMP, '%s_%s.err' % (tag, arm))
            cmd = [PY, os.path.join(HERE, 'run_arm_experiment.py'),
                   '--task', args.task, '--B', str(args.B), '--seed', str(args.seed),
                   '--arms', arm]
            fo = io.open(logp, 'w', encoding='utf-8')
            fe = io.open(errp, 'w', encoding='utf-8')
            env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
                       MKL_NUM_THREADS='1', PYTHONIOENCODING='utf-8')
            p = subprocess.Popen(cmd, stdout=fo, stderr=fe, cwd=ROOT, env=env)
            running.append({'arm': arm, 'p': p, 'out': logp, 'err': errp, 'fo': fo, 'fe': fe})
            print('[%s] 启动 pid=%d' % (arm, p.pid), flush=True)

        sched.sample(n_active=len(running), ledger_lines=ledger_lines(), done=len(done))
        time.sleep(30)
        still = []
        for r in running:
            rc = r['p'].poll()
            if rc is None:
                still.append(r)
                continue
            r['fo'].close(); r['fe'].close()
            el = time.time() - t_start
            if rc == 0:
                print('[%s] 完成 rc=0 累计 %.0fs' % (r['arm'], el), flush=True)
                done.append(r['arm'])
            else:
                print('[%s] 失败 rc=%d 见 %s' % (r['arm'], rc, r['err']), flush=True)
                try:
                    tail = io.open(r['err'], encoding='utf-8', errors='replace').read()[-800:]
                    print(tail, flush=True)
                except Exception:
                    pass
        running = still

    if paused:
        print('', flush=True)
        print('[SCHED] 已暂停；完成 %d/%d 臂，checkpoint 保留可恢复' % (
            len(done), len(arms)), flush=True)
        return 3

    print('', flush=True)
    print('=== 全部完成，用时 %.1f 分钟 ===' % ((time.time() - t_start) / 60), flush=True)

    # 合并汇总
    x0ref = None
    xr = os.path.join(RES, 'x0_reference.json')
    if os.path.exists(xr):
        x0ref = json.load(io.open(xr, encoding='utf-8')).get('x0_reference', {}).get(args.task)

    summary = {'task': args.task, 'B': args.B, 'seed': args.seed,
               'x0_reference_kg': x0ref, 'parallel': True, 'arms': {}}
    for arm in ALL:
        p = os.path.join(OUTDIR, '%s_%s_B%d_s%d.json' % (args.task, arm, args.B, args.seed))
        if not os.path.exists(p):
            summary['arms'][arm] = {'missing': True}
            continue
        s = json.load(io.open(p, encoding='utf-8'))
        best = s.get('best_objective')
        summary['arms'][arm] = {
            'name': ARMS[arm]['name'], 'charged': s.get('charged'),
            'new_points': s.get('new_points'), 'cache_hits': s.get('cache_hits'),
            'internal_mission_calls': s.get('internal_mission_calls'),
            'n_feasible': s.get('n_feasible'), 'feasible_rate': s.get('feasible_rate'),
            'best_objective': best,
            'saving_vs_x0_pct': (100.0 * (x0ref - best) / x0ref) if (best and x0ref) else None,
            'wall_s': s.get('wall_s'), 'adapt_log': s.get('adapt_log'),
        }
    sp = os.path.join(OUTDIR, '%s_parallel_summary.json' % tag)
    io.open(sp, 'w', encoding='utf-8').write(json.dumps(summary, ensure_ascii=False, indent=1, default=str))

    print('=== 六臂汇总（x0=%s kg）===' % (x0ref if x0ref else '-'), flush=True)
    print('%-5s %-16s %8s %8s %10s %9s' % ('arm', 'name', 'charged', 'feas', 'best', 'save%'), flush=True)
    for arm in sorted(summary['arms']):
        a = summary['arms'][arm]
        if a.get('missing'):
            print('%-5s MISSING' % arm, flush=True); continue
        print('%-5s %-16s %8s %8s %10s %9s' % (
            arm, a['name'], a.get('charged'), a.get('n_feasible'),
            ('%.2f' % a['best_objective']) if a.get('best_objective') else 'None',
            ('%+.3f' % a['saving_vs_x0_pct']) if a.get('saving_vs_x0_pct') is not None else '-'), flush=True)
    print('[OK] %s' % sp, flush=True)


if __name__ == '__main__':
    main()
