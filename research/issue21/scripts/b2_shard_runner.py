# -*- coding: utf-8 -*-
"""B2 分片执行器：跑一个子队列，完成后出对应模式的图。"""
import os, sys, time, io, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
OUT = os.path.join(HERE, 'out')
EXT = os.path.dirname(HERE)
PLOT = os.path.join(EXT, 'fsaf_benchmark_extended', 'b2_plot.py')
ENV = dict(os.environ)
ENV['MPLBACKEND'] = 'Agg'
ENV['MPLCONFIGDIR'] = 'D:/RCAIDE/research/fsaf_reproduction/_mplcfg'
ENV['PYTHONIOENCODING'] = 'utf-8'
ENV['OMP_NUM_THREADS'] = '1'
CELLS = ['B%02d' % i for i in range(1, 14)]
def log(m):
    print('[%s] %s' % (time.strftime('%H:%M:%S'), m), flush=True)
def main():
    a = sys.argv[1:]
    jobs = a[a.index('--jobs') + 1]
    tag = a[a.index('--tag') + 1]
    mode = a[a.index('--mode') + 1]
    conc = int(a[a.index('--conc') + 1]) if '--conc' in a else 4
    maxh = float(a[a.index('--max-hours') + 1]) if '--max-hours' in a else 30.0
    minfree = a[a.index('--min-free') + 1] if '--min-free' in a else '2.0'
    resume = a[a.index('--resume') + 1] if '--resume' in a else '3.5'
    cmd = [PY, '-u', os.path.join(HERE, 'a3_run_jobs.py'), '--jobs', os.path.join(OUT, jobs),
           '--concurrency', str(conc), '--retries', '2', '--max-hours', str(maxh),
           '--min-free-gb', minfree, '--resume-gb', resume]
    lg = os.path.join(HERE, '_b2r_%s.log' % tag)
    log('start shard %s conc=%d' % (tag, conc))
    with io.open(lg, 'w', encoding='utf-8') as f:
        rc = subprocess.call(cmd, cwd=HERE, env=ENV, stdout=f, stderr=subprocess.STDOUT)
    log('shard %s rc=%d' % (tag, rc))
    # 出图（幂等）
    for c in CELLS:
        p = os.path.join(EXT, 'out', 'fig', '%s_%s.png' % (c, mode))
        if os.path.exists(p): continue
        r = subprocess.run([PY, '-u', PLOT, '--mode', mode, '--cell', c], cwd=os.path.dirname(PLOT),
                           env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        log('fig %s %s rc=%d' % (mode, c, r.returncode))
    log('shard %s ALL DONE' % tag)
    return 0
if __name__ == '__main__':
    sys.exit(main())