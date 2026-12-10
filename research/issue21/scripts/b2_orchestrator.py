# -*- coding: utf-8 -*-
"""B2 最终收尾总控：跑完剩余可行作业 -> 出图 -> 收尾链 -> 状态报告。

设计为自包含后台流程，可无人值守跑完。
"""
import os, sys, io, json, time, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
OUT = os.path.join(HERE, 'out')
BENCH = r'D:/RCAIDE/research/fsaf_benchmark_extended'
LOG = os.path.join(HERE, '_b2_orchestrator.log')

ENV = dict(os.environ, PYTHONIOENCODING='utf-8', MPLBACKEND='Agg',
           MPLCONFIGDIR=os.path.join(HERE, '_mplcfg'), OMP_NUM_THREADS='1')


def log(m):
    line = '[%s] %s' % (time.strftime('%Y-%m-%d %H:%M:%S'), m)
    print(line, flush=True)
    with io.open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + chr(10))


def ok_of(p):
    try:
        return bool(json.load(io.open(p, encoding='utf-8')).get('ok'))
    except Exception:
        return False


def pending_count(qname):
    q = json.load(io.open(os.path.join(OUT, qname), encoding='utf-8'))
    n = 0
    for j in q:
        p = j['out'] if os.path.isabs(j['out']) else os.path.join(HERE, j['out'])
        if not ok_of(p):
            n += 1
    return n, len(q)


def run(args, tag, timeout=None):
    lg = os.path.join(HERE, '_orch_%s.log' % tag)
    with io.open(lg, 'w', encoding='utf-8') as f:
        rc = subprocess.call([PY, '-u'] + args, cwd=HERE, env=ENV,
                             stdout=f, stderr=subprocess.STDOUT)
    log('step %-18s rc=%d' % (tag, rc))
    return rc


def main():
    log('===== orchestrator start =====')

    # 1) 跑完剩余可行作业（并发 4，commit 门槛 3.0GB）
    n0, tot = pending_count('_b2q_final_feasible.json')
    log('queue: %d pending / %d total' % (n0, tot))
    if n0 > 0:
        run([os.path.join(HERE, 'b2_dispatch_fixed.py'),
             '--jobs', os.path.join(OUT, '_b2q_final_feasible.json'),
             '--concurrency', '4', '--retries', '1', '--max-hours', '600',
             '--min-free-gb', '2.5', '--resume-gb', '99'],
            'dispatch')
        n1, _ = pending_count('_b2q_final_feasible.json')
        log('dispatch done: %d -> %d pending' % (n0, n1))
    else:
        log('nothing to run')

    # 2) 出全部图（无论臂数是否齐）
    run([os.path.join(HERE, 'b2_plot_all.py')], 'plot')

    # 3) 收尾链
    run([os.path.join(HERE, 'b2_finalize_chain.py')], 'chain')

    # 4) 写状态
    run([os.path.join(HERE, '_write_status.py')], 'status')
    log('===== orchestrator done =====')
    return 0


if __name__ == '__main__':
    sys.exit(main())
