# -*- coding: utf-8 -*-
"""守候器：等 1000 轮档评测 (.fsaf1000_done) 与 3-seed 短程 (a1_seed_sweep.json) 都完成后，
自动刷新 A1/A3 报告并重生成第五轮回执正文。心跳写 _finalize2.log。"""
import os, sys, time, json, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
LOG = os.path.join(HERE, '_finalize2.log')
MARK = os.path.join(OUT, '.r5_ready')
LOCK = os.path.join(OUT, '.finalize2.lock')
ENV = dict(os.environ)
ENV['MPLBACKEND'] = 'Agg'
ENV['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
ENV['PYTHONIOENCODING'] = 'utf-8'
ENV['PREV_COMMENT'] = '7441878552'

def log(msg):
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write('[fin2] %s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))

def run(args, tag, timeout=3600):
    t0 = time.time()
    with open(os.path.join(HERE, tag), 'w', encoding='utf-8') as f:
        p = subprocess.run(args, cwd=HERE, env=ENV, stdout=f, stderr=subprocess.STDOUT, timeout=timeout)
    log('%s rc=%d %.0fs' % (tag, p.returncode, time.time()-t0))
    return p.returncode

def main():
    if os.path.exists(MARK):
        print('already done'); return
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        print('another instance'); return
    log('start pid=%d' % os.getpid())
    t0 = time.time()
    while True:
        d1k = os.path.exists(os.path.join(OUT, '.fsaf1000_done'))
        seed = os.path.exists(os.path.join(OUT, 'a1_seed_sweep.json'))
        if d1k and seed:
            break
        if time.time() - t0 > 8 * 3600:
            log('timeout d1k=%s seed=%s' % (d1k, seed)); break
        time.sleep(120)
    log('proceed d1k=%s seed=%s' % (d1k, seed))
    time.sleep(30)
    rc1 = run([PY, os.path.join(HERE, 'a3_trainbudget.py')], '_fin2_trainbudget.log', 600)
    rc2 = run([PY, os.path.join(HERE, 'refresh_all.py')], '_fin2_refresh.log', 900)
    rc3 = run([PY, os.path.join(HERE, 'write_h2_report3.py'), '第五轮'], '_fin2_report3.log', 600)
    log('DONE rc=%d/%d/%d' % (rc1, rc2, rc3))
    open(MARK, 'w').write('ok\n')

main()