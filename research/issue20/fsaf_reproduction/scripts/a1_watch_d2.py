# -*- coding: utf-8 -*-
"""D2 watcher: wait for 3x300 seed sweep, then refresh reports and regenerate receipt."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
MARK = os.path.join(OUT, '.d2_done')


def log(msg):
    print('[%s] %s' % (time.strftime('%H:%M:%S'), msg), flush=True)


def ready():
    p = os.path.join(OUT, 'a1_seed_sweep_300.json')
    if not os.path.exists(p):
        return 0
    try:
        d = json.load(open(p, encoding='utf-8'))
    except Exception:
        return -1
    return sum(1 for r in d if isinstance(r, dict) and r.get('ok') and int(r.get('iters') or 0) >= 300)


def run(script, args, logfile):
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    env['MPLBACKEND'] = 'Agg'
    env['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
    with open(os.path.join(HERE, logfile), 'ab') as f:
        rc = subprocess.call([PY, script] + args, cwd=HERE, env=env, stdout=f, stderr=subprocess.STDOUT)
    return rc


def main():
    if os.path.exists(MARK):
        log('[skip] marker exists')
        return 0
    log('[start] waiting for 3 x 300-iter seeds')
    t0 = time.time()
    while True:
        n = ready()
        log('300-seed ok=%s/3' % n)
        if n >= 3:
            break
        if time.time() - t0 > 12 * 3600:
            log('[abort] timeout 12h')
            return 1
        time.sleep(120)
    time.sleep(30)
    rc1 = run('a1_seed_summary_300.py', [], '_d2_summary.log')
    log('summary rc=%d' % rc1)
    rc2 = run('refresh_all.py', [], '_refresh_final_d2.log')
    log('refresh rc=%d' % rc2)
    rc3 = run('write_h2_report3.py', ['第八轮'], '_gen7_d2.log')
    rc4 = run('a1_readme_d2.py', [], '_readme_d2.log')
    log('receipt rc=%d' % rc3)
    log('readme rc=%d' % rc4)
    if rc1 == 0 and rc2 == 0 and rc3 == 0 and rc4 == 0:
        open(MARK, 'w').write(time.strftime('%Y-%m-%d %H:%M:%S'))
        log('[done] marker written')
        return 0
    log('[partial] rc=%d/%d/%d/%d' % (rc1, rc2, rc3, rc4))
    return 1


if __name__ == '__main__':
    sys.exit(main())