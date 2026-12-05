# -*- coding: utf-8 -*-
"""710 出数后的收尾守候器：等 FSAF 适配评测作业跑完，自动刷新报告并重新生成第四轮回执正文。"""
import glob, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
OUT = os.path.join(HERE, 'out')
RES = os.path.join(OUT, 'a3res')
LOG = os.path.join(HERE, '_finalize.log')
MARK = os.path.join(OUT, '.finalize_done')
JOBS = os.path.join(OUT, '_a3jobs_fsaf710_adapt_all.json')

ENV = dict(os.environ)
ENV['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
ENV['MPLBACKEND'] = 'Agg'
ENV['PYTHONIOENCODING'] = 'utf-8'


def log(msg):
    line = '[fin] %s %s' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg)
    print(line, flush=True)
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def n_done():
    with open(JOBS, encoding='utf-8') as f:
        jobs = json.load(f)
    ok = 0
    for j in jobs:
        p = os.path.join(HERE, j['out'])
        if not os.path.exists(p):
            continue
        try:
            d = json.load(open(p, encoding='utf-8'))
        except Exception:
            continue
        if d.get('ok'):
            ok += 1
    return ok, len(jobs)


def archive_stale():
    """把 710 轮前占位失败的黑盒 FSAF 结果移到 out/a3res_stale/，避免污染覆盖统计。"""
    dst = os.path.join(OUT, 'a3res_stale')
    moved = []
    for p in glob.glob(os.path.join(RES, '*.json')):
        try:
            d = json.load(open(p, encoding='utf-8'))
        except Exception:
            continue
        if d.get('ok'):
            continue
        if 'params_710' not in str(d.get('error', '')):
            continue
        if not os.path.isdir(dst):
            os.makedirs(dst)
        import shutil
        shutil.move(p, os.path.join(dst, os.path.basename(p)))
        moved.append(os.path.basename(p))
    log('archived stale: %s' % (moved or 'none'))


def run(args, tag):
    t0 = time.time()
    p = subprocess.run([PY] + args, cwd=HERE, env=ENV, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    tail = (p.stdout or b'').decode('utf-8', 'replace').strip().splitlines()
    log('%s rc=%d %.0fs | %s' % (tag, p.returncode, time.time() - t0,
                                 tail[-1][:140] if tail else ''))
    return p.returncode


def main():
    if os.path.exists(MARK):
        log('already done')
        return 0
    log('start pid=%d' % os.getpid())
    last = -1
    t_start = time.time()
    while True:
        ok, tot = n_done()
        if ok != last:
            log('adapt eval %d/%d' % (ok, tot))
            last = ok
        if ok >= tot:
            break
        if time.time() - t_start > 6 * 3600:
            log('TIMEOUT waiting for adapt eval (%d/%d), finalize anyway' % (ok, tot))
            break
        time.sleep(60)
    time.sleep(120)   # 让 a3_watch710_hb.py 的收尾 refresh_all 先跑完，避免并发写同一批报告
    archive_stale()
    run(['a3_author_metric.py'], 'author_metric')
    run(['refresh_all.py'], 'refresh_all')
    run(['write_h2_report3.py', '第四轮'], 'report3')
    open(MARK, 'w', encoding='utf-8').write(time.strftime('%Y-%m-%d %H:%M:%S'))
    log('DONE')
    return 0


if __name__ == '__main__':
    sys.exit(main())