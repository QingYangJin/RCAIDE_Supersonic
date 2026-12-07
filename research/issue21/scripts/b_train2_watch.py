# -*- coding: utf-8 -*-
"""B1 附加项：再跑 2 套独立完整 1000 轮训练（共 3 套）。
策略 v2（2026-12-08）：B2 是当前主任务，训练与 B2 并行会触发调度器降并发并抢内存，
因此改为等 .b2v2_done 后串行跑 seed4、seed5；两套都完成写 out/.train_2extra_done。
"""
import os, sys, time, io, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
OUT = os.path.join(HERE, 'out')
SWEEP = os.path.join(HERE, 'a1_seed_sweep_par.py')
LOG = os.path.join(HERE, '_b_train2.log')


def log(m):
    s = '[%s] %s' % (time.strftime('%H:%M:%S'), m)
    print(s, flush=True)
    with io.open(LOG, 'a', encoding='utf-8') as f:
        f.write(s + chr(10))


def wait_mark(name, max_hours):
    p = os.path.join(OUT, name)
    t0 = time.time()
    while not os.path.exists(p):
        if time.time() - t0 > max_hours * 3600:
            log('[warn] timeout waiting %s' % name)
            return False
        time.sleep(180)
    log('marker found: %s' % name)
    return True


def run_seed(seed):
    env = dict(os.environ)
    env['MPLBACKEND'] = 'Agg'
    env['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
    env['PYTHONIOENCODING'] = 'utf-8'
    lg = os.path.join(HERE, '_b_train_seed%d.log' % seed)
    log('start seed %d -> %s' % (seed, lg))
    cmd = [PY, '-u', SWEEP, '--iters', '1000', '--seeds', str(seed),
           '--concurrency', '1']
    with io.open(lg, 'a', encoding='utf-8') as f:
        rc = subprocess.call(cmd, cwd=HERE, env=env, stdout=f,
                             stderr=subprocess.STDOUT)
    log('seed %d rc=%d' % (seed, rc))
    return rc


def main():
    log('watcher v2 start pid=%d' % os.getpid())
    if not wait_mark('.b2v2_done', 120):
        log('[warn] B2 timeout; start training anyway')
    r1 = run_seed(4)
    r2 = run_seed(5)
    if r1 == 0 and r2 == 0:
        io.open(os.path.join(OUT, '.train_2extra_done'), 'w').write(
            time.strftime('%Y-%m-%dT%H:%M:%S'))
        log('[done] both extra seeds complete')
    else:
        log('[partial] r1=%d r2=%d' % (r1, r2))
    return 0


if __name__ == '__main__':
    sys.exit(main())