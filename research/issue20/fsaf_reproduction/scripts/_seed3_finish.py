# -*- coding: utf-8 -*-
"""守候 seed3 训练完成 -> 补快照 -> 汇总 -> 刷新 -> 生成第六轮增量回执草稿。"""
import io, os, subprocess, sys, time, datetime
HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
LOGD = os.path.join(HERE, 'fsaf_src', 'fsaf', 'log', 'FSAF-GP-v0', '2026-12-06-03-25-15')
MARK = os.path.join(HERE, 'out', '.seed3_done')
ENV = dict(os.environ)
ENV['MPLBACKEND'] = 'Agg'
ENV['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
ENV['PYTHONIOENCODING'] = 'utf-8'
LOG = os.path.join(HERE, '_seed3_finish.log')
def log(m):
    line = '[s3f] %s %s' % (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), m)
    print(line, flush=True)
    with io.open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + chr(10))
def run(args, tag):
    t0 = time.time()
    with io.open(os.path.join(HERE, tag + '.log'), 'w', encoding='utf-8') as f:
        rc = subprocess.call(args, cwd=HERE, env=ENV, stdout=f, stderr=subprocess.STDOUT)
    log('%s rc=%d (%.0fs)' % (tag, rc, time.time() - t0))
    return rc
if os.path.exists(MARK):
    log('already done, exit')
    sys.exit(0)
log('start pid=%d' % os.getpid())
while True:
    ok = all(os.path.exists(os.path.join(LOGD, n)) for n in ['stats_99', 'weights_99', 'theta_99', 'params_99'])
    if ok:
        break
    mx = 0
    try:
        for n in os.listdir(LOGD):
            if n.startswith('stats_'):
                try: mx = max(mx, int(n.split('_')[1]))
                except Exception: pass
    except Exception: pass
    log('waiting max_stat=%d' % mx)
    time.sleep(60)
log('seed3 complete, sleep 45 for sweep json')
time.sleep(45)
run([PY, '_repair_seed.py'], 's3f_repair')
run([PY, 'a1_seed_summary.py', '--iters', '100'], 's3f_summary')
run([PY, 'refresh_all.py'], 's3f_refresh')
run([PY, 'write_h2_report3.py', '第六轮'], 's3f_report3')
with io.open(MARK, 'w', encoding='utf-8') as f:
    f.write(datetime.datetime.now().isoformat())
log('DONE')