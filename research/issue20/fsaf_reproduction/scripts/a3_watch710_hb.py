# -*- coding: utf-8 -*-
"""710 主守候器：心跳 + 到点自动启动 5-shot 适配与 46 个评测作业（带原子抢占）。

为什么需要它：a3_watch_710.py 无日志、进程存活无法核实（本机 tasklist/ps 均被沙箱拒绝）。
本脚本每 30 s 写心跳，用户可随时从 _a3watch710_hb.log 判断守候是否活着；
710 四件套齐备时用 O_CREAT|O_EXCL 抢占 out/.fsaf710_launch_lock，抢到者负责跑完整流程，
抢不到（说明另一个守候器已动手）立即退出，不会重复启动。
"""
import os, sys, time, shutil, subprocess, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
LOG = os.path.join(HERE, 'fsaf_src', 'fsaf', 'log', 'FSAF-GP-v0', '2026-12-05-15-09-43')
HB = os.path.join(HERE, '_a3watch710_hb.log')
LOCK = os.path.join(HERE, 'out', '.fsaf710_launch_lock')
READY = os.path.join(HERE, 'out', '.fsaf710_ready')
OLD = os.path.join(HERE, 'out', '.fsaf710_adapt_launched')
CKPT = os.path.join(HERE, 'checkpoints', 'iter_0710')
EXTS = ('stats', 'weights', 'theta', 'params')
ENV = dict(os.environ)
ENV['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
ENV['MPLBACKEND'] = 'Agg'
ENV['PYTHONIOENCODING'] = 'utf-8'


def ts():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def have(it):
    return all(os.path.exists(os.path.join(LOG, '%s_%d' % (e, it))) for e in EXTS)


def latest():
    n = -1
    for f in os.listdir(LOG):
        if f.startswith('stats_'):
            try: n = max(n, int(f.split('_')[1]))
            except Exception: pass
    return n


def snap(it):
    os.makedirs(CKPT, exist_ok=True)
    for e in EXTS:
        s = os.path.join(LOG, '%s_%d' % (e, it))
        d = os.path.join(CKPT, '%s_%d' % (e, it))
        if os.path.exists(s) and not os.path.exists(d):
            shutil.copy2(s, d)


def claim():
    """原子抢占：返回 True 表示本进程负责启动。"""
    if os.path.exists(OLD):
        return False
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, ('%s pid=%d\n' % (ts(), os.getpid())).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False


def run(cmd, logname):
    lp = os.path.join(HERE, logname)
    with open(lp, 'ab') as f:
        f.write(('\n[%s] $ %s\n' % (ts(), ' '.join(cmd))).encode('utf-8'))
        f.flush()
        return subprocess.call(cmd, cwd=HERE, env=ENV, stdout=f, stderr=subprocess.STDOUT)


def main():
    # 单实例锁：防止误启动第二个守候器（本机无法枚举进程，只能靠文件锁）
    wl = os.path.join(HERE, 'out', '.a3watch710_hb.lock')
    try:
        fd = os.open(wl, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, ('%s pid=%d\n' % (ts(), os.getpid())).encode())
        os.close(fd)
    except FileExistsError:
        print('another a3_watch710_hb is running (lock exists), exit')
        return
    f = open(HB, 'a', encoding='utf-8', buffering=1)
    f.write('[hb start] %s pid=%d (v2 main watcher)\n' % (ts(), os.getpid()))
    last = -1
    while True:
        it = latest()
        if have(710):
            snap(710)
            open(READY, 'w', encoding='utf-8').write(ts() + '\n')
            f.write('[hb] %s *** 710 READY *** max_stat=%d\n' % (ts(), it))
            break
        if it != last:
            f.write('[hb] %s max_stat=%d\n' % (ts(), it))
            last = it
        time.sleep(30)
    # 到点：先给上一个守候器（a3_watch_710.py）90 s 的先手时间，避免两路同时启动同一批作业
    f.write('[hb] %s waiting 90s for legacy watcher first-move\n' % ts())
    time.sleep(90)
    if os.path.exists(OLD):
        f.write('[hb] %s legacy watcher already launched (.fsaf710_adapt_launched), exit\n' % ts())
        return
    if not claim():
        f.write('[hb] %s another watcher owns the launch, exit\n' % ts())
        return
    f.write('[hb] %s claimed launch, start adapt\n' % ts())
    rc1 = run([PY, os.path.join(HERE, 'a3_adapt_all.py'), '--kinds', 'gp,bb',
               '--best-iter', '710', '--shot-step', '5'], '_a3adapt.log')
    f.write('[hb] %s adapt rc=%d\n' % (ts(), rc1))
    if rc1 != 0:
        f.write('[hb] %s adapt FAILED, still try eval\n' % ts())
    rc2 = run([PY, os.path.join(HERE, 'a3_run_jobs.py'),
               '--jobs', os.path.join(HERE, 'out', '_a3jobs_fsaf710_adapt_all.json'),
               '--concurrency', '3', '--retries', '1', '--max-hours', '8'], '_a3fsaf710_adapt_eval.log')
    f.write('[hb] %s eval rc=%d\n' % (ts(), rc2))
    f.write('[hb] %s ALL DONE, run refresh_all.py\n' % ts())
    rc3 = run([PY, os.path.join(HERE, 'refresh_all.py')], '_a3refresh.log')
    f.write('[hb] %s refresh rc=%d\n' % (ts(), rc3))


if __name__ == '__main__':
    main()