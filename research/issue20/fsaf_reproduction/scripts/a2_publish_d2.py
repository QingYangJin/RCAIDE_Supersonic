# -*- coding: utf-8 -*-
"""D2 publish watcher: wait for out/.d2_done, then rebuild push list, push, verify, post receipt."""
import os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.dirname(HERE)          # D:/RCAIDE/research
OUT = os.path.join(HERE, 'out')
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
MARK_IN = os.path.join(OUT, '.d2_done')
MARK = os.path.join(OUT, '.d2_published')


def log(m):
    print('[%s] %s' % (time.strftime('%H:%M:%S'), m), flush=True)


def run(py, args, cwd, logfile, env_extra=None):
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    if env_extra:
        env.update(env_extra)
    with open(os.path.join(HERE, logfile), 'ab') as f:
        rc = subprocess.call([py] + args, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT)
    return rc


def main():
    if os.path.exists(MARK):
        log('[skip] published marker exists')
        return 0
    log('[start] waiting for out/.d2_done')
    t0 = time.time()
    while not os.path.exists(MARK_IN):
        if time.time() - t0 > 14 * 3600:
            log('[abort] timeout')
            return 1
        time.sleep(120)
    time.sleep(20)
    # 1) rebuild push list
    rc1 = run(PY, ['_mkpush14.py'], RES, '_mkpush14_d2.log')
    log('mkpush rc=%d' % rc1)
    # 2) push
    rc2 = run(PY, ['_push_issue20.py', '_push_list14.json'], RES, '_push14_d2.log')
    log('push rc=%d' % rc2)
    # 3) verify
    rc3 = run(PY, ['_ghverify.py'], RES, '_ghverify_d2.log')
    log('verify rc=%d' % rc3)
    # 4) post receipt
    rc4 = run(PY, ['_ghpost.py', 'D:/RCAIDE/research/_h2_report3.md'], RES, '_ghpost_d2.log')
    log('post rc=%d' % rc4)
    if rc1 == 0 and rc2 == 0 and rc4 == 0:
        open(MARK, 'w').write(time.strftime('%Y-%m-%d %H:%M:%S'))
        log('[done] published')
        return 0
    log('[partial] rc=%d/%d/%d/%d' % (rc1, rc2, rc3, rc4))
    return 1


if __name__ == '__main__':
    sys.exit(main())
