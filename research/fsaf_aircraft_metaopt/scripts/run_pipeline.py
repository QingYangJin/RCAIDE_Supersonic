# -*- coding: utf-8 -*-
"""P1/P2 串行总控（Issue #24 §2 冻结分批方案）。

顺序：
  1. P1-D01  六臂 B=64  1 seed
  2. P1-D02  六臂 B=64  1 seed
  3. P2-A    T01, T05   六臂 B=256 1 seed
  4. P2-B    T02,T03,T04,T06 六臂 B=256 1 seed

每批次：
  a) 预热 48 个共享点（32 init + 16 support），只算一次
  b) 并行启动六臂
  c) 生成图表与报告

用法：
  python run_pipeline.py --start-from P1D02 --workers-preheat 8 --workers-arms 6
"""
import os, io, sys, json, time, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
LOG = os.path.join(RES, 'tmp', 'pipeline.log')
PY = sys.executable
SEED = 20261213

BATCHES = [
    ('P1D01', 'D01', 64),
    ('P1D02', 'D02', 64),
    ('P2A_T01', 'T01', 256),
    ('P2A_T05', 'T05', 256),
    ('P2B_T02', 'T02', 256),
    ('P2B_T03', 'T03', 256),
    ('P2B_T04', 'T04', 256),
    ('P2B_T06', 'T06', 256),
]


def log(msg):
    line = '[%s] %s' % (time.strftime('%Y-%m-%dT%H:%M:%S'), msg)
    print(line, flush=True)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with io.open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + chr(10))


def run(cmd, tag):
    log('START %s: %s' % (tag, ' '.join(cmd)))
    t0 = time.time()
    env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
               MKL_NUM_THREADS='1', PYTHONIOENCODING='utf-8')
    p = subprocess.Popen(cmd, cwd=ROOT, env=env)
    rc = p.wait()
    el = time.time() - t0
    log('END   %s rc=%d %.1f min' % (tag, rc, el / 60))
    return rc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start-from', default='P1D01')
    ap.add_argument('--workers-preheat', type=int, default=8)
    ap.add_argument('--workers-arms', type=int, default=6)
    ap.add_argument('--skip-existing', action='store_true')
    args = ap.parse_args()

    names = [b[0] for b in BATCHES]
    idx = names.index(args.start_from) if args.start_from in names else 0
    log('=== 流水线启动，从 %s 开始 ===' % names[idx])

    for name, task, B in BATCHES[idx:]:
        log('')
        log('########## %s  task=%s  B=%d ##########' % (name, task, B))
        # a) 预热
        rc = run([PY, os.path.join(HERE, 'warm_shared_points.py'),
                  '--task', task, '--seed', str(SEED),
                  '--workers', str(args.workers_preheat)], '%s/warm' % name)
        if rc != 0:
            log('!! %s 预热失败 rc=%d，跳过该批次' % (name, rc))
            continue
        # b) 六臂
        rc = run([PY, os.path.join(HERE, 'run_parallel_arms.py'),
                  '--task', task, '--B', str(B), '--seed', str(SEED),
                  '--workers', str(args.workers_arms)], '%s/arms' % name)
        if rc != 0:
            log('!! %s 六臂失败 rc=%d' % (name, rc))
            continue
        # c) 图表 + 报告
        run([PY, os.path.join(HERE, 'plot_arms.py'),
             '--task', task, '--B', str(B), '--seed', str(SEED)], '%s/plot' % name)
        run([PY, os.path.join(HERE, 'arms_report.py'),
             '--task', task, '--B', str(B), '--seed', str(SEED)], '%s/report' % name)
        log('########## %s 完成 ##########' % name)

    log('')
    log('=== 流水线结束 ===')


if __name__ == '__main__':
    main()
