# -*- coding: utf-8 -*-
"""P2 自动续跑：T01 已完成六臂后，自动接 T05 -> T02 -> T03 -> T04 -> T06。

每任务流程：
  1) 检查六臂是否已全部完成；未完成则等待
  2) 生成图表 + 报告
  3) 下一任务：预热 48 共享点 -> 六臂 B=256 -> 图表 + 报告

用法：
  python p2_autorun.py --start T05 --workers-arms 6 --workers-preheat 8
"""
import os, io, sys, json, time, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
from arms_fixed import ALGO_VERSION
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
ADIR = os.path.join(RES, 'arms_%s' % ALGO_VERSION)
LOG = os.path.join(RES, 'tmp', 'p2_autorun.log')
PY = sys.executable
from run_gate import require_go

SEED = 20261213
B = 256
ARMS = ['M01', 'M02', 'M03', 'M04', 'M05', 'M06']

# 执行顺序（T01 已完成，从 T05 开始）
ORDER = ['T05', 'T02', 'T03', 'T04', 'T06']


def log(msg):
    line = '[%s] %s' % (time.strftime('%Y-%m-%dT%H:%M:%S'), msg)
    print(line, flush=True)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with io.open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + chr(10))


def run(cmd, tag, timeout=None):
    log('START %s' % tag)
    t0 = time.time()
    env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
               MKL_NUM_THREADS='1', PYTHONIOENCODING='utf-8')
    p = subprocess.Popen(cmd, cwd=ROOT, env=env)
    rc = p.wait()
    log('END   %s rc=%d %.1f min' % (tag, rc, (time.time() - t0) / 60))
    return rc


def arms_done(task):
    n = sum(1 for a in ARMS
            if os.path.exists(os.path.join(ADIR, '%s_%s_B%d_s%d.json' % (task, a, B, SEED))))
    return n, n == len(ARMS)


def wait_arms(task, poll=120):
    while True:
        n, ok = arms_done(task)
        if ok:
            log('%s 六臂齐备 (%d/%d)' % (task, n, len(ARMS)))
            return True
        log('%s 进行中 %d/%d' % (task, n, len(ARMS)))
        time.sleep(poll)


def finish_task(task):
    """生成图表与报告。"""
    run([PY, os.path.join(HERE, 'plot_arms.py'),
         '--task', task, '--B', str(B), '--seed', str(SEED)], '%s/plot' % task)
    run([PY, os.path.join(HERE, 'arms_report.py'),
         '--task', task, '--B', str(B), '--seed', str(SEED)], '%s/report' % task)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='T05')
    ap.add_argument('--workers-arms', type=int, default=6)
    ap.add_argument('--workers-preheat', type=int, default=8)
    ap.add_argument('--wait-current', default='T01',
                    help='先等待该任务当前正在跑的六臂完成')
    args = ap.parse_args()

    require_go('p2_autorun')
    log('=== P2 自动续跑启动 ===')
    log('B=%d seed=%d 顺序=%s' % (B, SEED, ORDER))

    # 先等当前任务
    if args.wait_current:
        log('等待当前任务 %s 完成' % args.wait_current)
        wait_arms(args.wait_current)
        finish_task(args.wait_current)
        log('%s 完成并出图出报告' % args.wait_current)

    names = ORDER
    if args.start in names:
        idx = names.index(args.start)
    else:
        idx = 0

    for task in names[idx:]:
        log('')
        log('########## %s B=%d ##########' % (task, B))
        n, ok = arms_done(task)
        if not ok:
            # 预热（幂等：已算过的点命中缓存）
            rc = run([PY, os.path.join(HERE, 'warm_shared_points.py'),
                      '--task', task, '--seed', str(SEED),
                      '--workers', str(args.workers_preheat)], '%s/warm' % task)
            if rc != 0:
                log('!! %s 预热失败，跳过' % task)
                continue
            rc = run([PY, os.path.join(HERE, 'run_parallel_arms.py'),
                      '--task', task, '--B', str(B), '--seed', str(SEED),
                      '--workers', str(args.workers_arms)], '%s/arms' % task)
            if rc != 0:
                log('!! %s 六臂失败' % task)
                continue
        else:
            log('%s 六臂已齐备，跳过执行' % task)
        finish_task(task)
        log('########## %s 完成 ##########' % task)

    log('')
    log('=== P2 自动续跑结束 ===')


if __name__ == '__main__':
    main()