# -*- coding: utf-8 -*-
"""B1 守候器：轮询 out/b1/，某格齐臂后自动跑 b1_plot.py 出该格图与表。
每格完成后写 out/.b1_done_<code> 标记，全部 13 格齐后写 out/.b1_all_done。
"""
import os, sys, json, io, glob, time, subprocess

HERE = r'D:/RCAIDE/research/fsaf_reproduction'
BENCH = r'D:/RCAIDE/research/fsaf_benchmark_extended'
RES = os.path.join(HERE, 'out', 'b1')
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')

CELLS = [('B01','gp',0,7),('B02','gp',1,7),('B03','gp',2,7),('B04','gp',3,7),
         ('B05','gp',6,7),('B06','gp',7,7),('B07','gp',4,7),('B08','gp',5,7),
         ('B09','bb',0,8),('B10','bb',1,8),('B11','bb',2,8),('B12','bb',3,8),('B13','bb',4,8)]
GP_ARMS = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES']
BB_ARMS = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES','TAF-ME']

def have(kind, idx, arms):
    got = []
    for a in arms:
        p = os.path.join(RES, 'b1_%s_%d_%s.json' % (kind, idx, a))
        if not os.path.exists(p):
            continue
        try:
            if json.load(io.open(p, encoding='utf-8')).get('ok'):
                got.append(a)
        except Exception:
            pass
    return got

def run_plot(code):
    env = dict(os.environ)
    env['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
    env['MPLBACKEND'] = 'Agg'
    env['PYTHONIOENCODING'] = 'utf-8'
    r = subprocess.run([PY, '-u', os.path.join(BENCH, 'b1_plot.py'), '--cell', code],
                       cwd=BENCH, env=env, capture_output=True, text=True,
                       encoding='utf-8', errors='replace')
    tail = (r.stdout or '')[-600:] + (r.stderr or '')[-400:]
    return r.returncode, tail

print('[start] watching b1 cells ...', flush=True)
t0 = time.time()
MAXH = float(os.environ.get('B1WATCH_HOURS', '16'))
while True:
    all_done = True
    for code, kind, idx, need in CELLS:
        mark = os.path.join(HERE, 'out', '.b1_done_%s' % code)
        arms = GP_ARMS if kind == 'gp' else BB_ARMS
        got = have(kind, idx, arms)
        if not os.path.exists(mark):
            if len(got) >= need:
                rc, tail = run_plot(code)
                if rc == 0:
                    io.open(mark, 'w', encoding='utf-8').write('ok %s\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
                    print('[fig] %s OK  %s' % (code, tail.replace('\n', ' | ')[-300:]), flush=True)
                else:
                    print('[fig-fail] %s rc=%d %s' % (code, rc, tail[-600:]), flush=True)
                all_done = False
            else:
                all_done = False
    if all_done:
        print('[ALL DONE] 13/13 cells plotted', flush=True)
        io.open(os.path.join(HERE, 'out', '.b1_all_done'), 'w', encoding='utf-8').write('ok\n')
        break
    if (time.time() - t0) > MAXH * 3600:
        print('[timeout] %.1f h' % MAXH, flush=True)
        break
    time.sleep(180)