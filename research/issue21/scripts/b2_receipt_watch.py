# -*- coding: utf-8 -*-
"""守候 .b2v2_done / .b_after_b2_done，生成并发布 B2 回执（不侵入既有流水线）。"""
import io, json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
PYTHONIO = dict(os.environ, PYTHONIOENCODING='utf-8')

def log(m):
    print('[%s] %s' % (time.strftime('%H:%M:%S'), m), flush=True)

def wait_mark(name, max_hours):
    p = os.path.join(OUT, name)
    t0 = time.time()
    while time.time() - t0 < max_hours * 3600:
        if os.path.exists(p):
            return True
        if int(time.time() - t0) % 1800 < 180:
            log('waiting for %s (%.1f h elapsed)' % (name, (time.time() - t0) / 3600.0))
        time.sleep(120)
    return False

def run(args, tag):
    lg = os.path.join(HERE, '_b2rcpt_%s.log' % tag)
    with io.open(lg, 'w', encoding='utf-8') as f:
        r = subprocess.call([PY, '-u'] + args, cwd=HERE, stdout=f, stderr=subprocess.STDOUT, env=PYTHONIO)
    log('step %s rc=%d -> %s' % (tag, r, lg))
    return r

def main():
    if not wait_mark('.b_after_b2_done', 72):
        log('[timeout] .b_after_b2_done never appeared')
        return 1
    log('post-process done marker found')
    time.sleep(60)
    steps = [
        (['b1_paper_cmp.py'], 'papercmp'),
        (['b3_index.py'], 'b3index'),
        (['b_status.py'], 'status'),
        (['b_report.py'], 'report'),
    ]
    for args, tag in steps:
        if run(args, tag) != 0:
            log('[warn] %s failed, continue' % tag)
    # 生成回执
    rc = run(['mk_b2_receipt.py'], 'mkrcpt')
    if rc != 0:
        log('[FAIL] receipt generation failed')
        return 1
    body = 'D:/RCAIDE/research/_issue21_b2_final.md'
    if not os.path.exists(body):
        log('[FAIL] body missing')
        return 1
    gh = 'D:/RCAIDE/research/_ghpost21.py'
    r = subprocess.call([PY, '-u', gh, body], cwd='D:/RCAIDE/research', env=PYTHONIO)
    log('post rc=%d' % r)
    if r == 0:
        io.open(os.path.join(OUT, '.b2_receipt_published'), 'w').write(time.strftime('%Y-%m-%d %H:%M:%S'))
    return 0 if r == 0 else 1

if __name__ == '__main__':
    sys.exit(main())