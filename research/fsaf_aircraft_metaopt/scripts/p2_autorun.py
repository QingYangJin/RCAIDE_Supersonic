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
from arms_fixed import ALGO_VERSION, RESULT_NAMESPACE
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
ADIR = os.path.join(RES, 'arms_%s' % RESULT_NAMESPACE)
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


def validate_arm_file(task, arm):
    """严格校验单臂结果文件（Issue #25 §3）。

    必须同时满足：
      - 文件存在且可解析
      - algo_version / model_version 匹配当前冻结版本
      - task / B / seed 匹配
      - charged == B（预算跑满）
      - records 数量 == charged（记录完整）
      - 无 error / skipped 状态
      - M05/M06 必须有有效 decision_log；M06 必须有 status=OK 的 adapt_log
    返回 (ok: bool, reason: str)
    """
    import json as _json
    from arms_fixed import ALGO_VERSION as _AV
    import g2_evaluator as _G
    path = os.path.join(ADIR, '%s_%s_B%d_s%d.json' % (task, arm, B, SEED))
    if not os.path.exists(path):
        return False, 'missing'
    try:
        j = _json.load(io.open(path, encoding='utf-8'))
    except Exception as e:
        return False, 'unparsable: %s' % str(e)[:60]
    if j.get('error'):
        return False, 'error field'
    if j.get('algo_version') != _AV:
        return False, 'algo_version %s != %s' % (j.get('algo_version'), _AV)
    if j.get('model_version') != _G.MODEL_VERSION:
        return False, 'model_version %s != %s' % (j.get('model_version'), _G.MODEL_VERSION)
    if j.get('task') != task:
        return False, 'task %s != %s' % (j.get('task'), task)
    if j.get('B') != B:
        return False, 'B %s != %s' % (j.get('B'), B)
    if j.get('seed') != SEED:
        return False, 'seed %s != %s' % (j.get('seed'), SEED)
    if j.get('charged') != B:
        return False, 'charged %s != %s' % (j.get('charged'), B)
    recs = j.get('records') or []
    if len(recs) != B:
        return False, 'records %d != %d' % (len(recs), B)
    if arm in ('M05', 'M06'):
        dl = j.get('decision_log') or []
        if not dl:
            return False, 'M05/M06 缺 decision_log'
        if not all(z.get('method', '').startswith('FSAF-Q-NET') for z in dl):
            return False, 'decision method 非 FSAF'
    if arm == 'M06':
        al = j.get('adapt_log') or []
        if not al or al[0].get('status') != 'OK':
            return False, 'M06 adapt_log status != OK'
        if not al[0].get('n_transitions'):
            return False, 'M06 无因果转移'
    return True, 'ok'


def arms_done(task):
    """返回 (完成数, 是否全部完成, 失败原因列表)。"""
    n, fails = 0, []
    for a in ARMS:
        ok, reason = validate_arm_file(task, a)
        if ok:
            n += 1
        else:
            fails.append('%s:%s' % (a, reason))
    return n, (n == len(ARMS)), fails


def ledger_lines():
    """分片账本总行数，作为心跳。"""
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


def wait_arms(task, poll=120, stall_limit=1800):
    """基于真实进展的等待（Issue #26 §0.2）。

    不用固定总时长：只要账本/文件在增长就继续等。
    只有在 stall_limit 秒内**毫无进展**时才判定失败。
    """
    t0 = time.time()
    last_progress = time.time()
    last_sig = None
    while True:
        n, ok, fails = arms_done(task)
        if ok:
            log('%s 六臂齐备且校验通过 (%d/%d)' % (task, n, len(ARMS)))
            return True
        # 进展签名：完成臂数 + 账本行数 + 各臂 ckpt 大小
        sig = (n, ledger_lines())
        now = time.time()
        if sig != last_sig:
            last_sig = sig
            last_progress = now
            log('%s 进展 %d/%d  账本=%d  未通过: %s' % (
                task, n, len(ARMS), sig[1], '; '.join(fails[:4])))
        else:
            stalled = now - last_progress
            if stalled > stall_limit:
                log('%s 无进展 %.0f 秒（> %d），判定失败: %s' % (
                    task, stalled, stall_limit, '; '.join(fails)))
                return False
            log('%s 等待中 %d/%d  无变化 %.0fs' % (task, n, len(ARMS), stalled))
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
        n, ok, fails = arms_done(task)
        if not ok:
            if fails:
                log('%s 现有文件校验失败，将重跑: %s' % (task, '; '.join(fails[:4])))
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