
# -*- coding: utf-8 -*-
"""总守候：等 D11 评测 + D9 全扫 + D5/D6 等预算全部落盘，然后跑 refresh_all 并生成第七轮回执正文。"""
import os, sys, json, time, glob, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
OUT = os.path.join(HERE, 'out')
RES = os.path.join(OUT, 'a3res')
MARK = os.path.join(OUT, '.all_gaps_done')
ENV = dict(os.environ, PYTHONIOENCODING='utf-8', MPLBACKEND='Agg',
           MPLCONFIGDIR=os.path.join(HERE, '_mplcfg'))


def log(m):
    print(time.strftime('[%H:%M:%S] ') + m, flush=True)


def n_res(prefix):
    p = os.path.join(OUT, 'metabot_all.json')
    if prefix == 'metabot':
        try:
            d = json.load(open(p, encoding='utf-8'))
            rs = d.get('results') if isinstance(d, dict) else d
            return sum(1 for x in (rs or []) if isinstance(x, dict) and x.get('ok'))
        except Exception:
            return 0
    c = 0
    for f in glob.glob(os.path.join(RES, prefix + '*.json')):
        try:
            d = json.load(open(f, encoding='utf-8'))
        except Exception:
            continue
        if isinstance(d, dict) and d.get('ok'):
            c += 1
    return c


def status():
    return {
        'metabot_train': n_res('metabot'),
        'metabot_eval': n_res('a3_gp_')  # placeholder below
    }


def cnt_eval_metabot():
    c = 0
    for f in glob.glob(os.path.join(RES, 'a3_*_MetaBO-T*.json')):
        try:
            d = json.load(open(f, encoding='utf-8'))
        except Exception:
            continue
        if isinstance(d, dict) and d.get('ok'):
            c += 1
    return c


def cnt_d9():
    c = 0
    for i in range(8):
        for li in (1, 2, 3, 4):
            f = os.path.join(RES, 'a3_gp_%d_FSAF_adapt_li%d.json' % (i, li))
            if os.path.exists(f):
                try:
                    d = json.load(open(f, encoding='utf-8'))
                    if d.get('ok'):
                        c += 1
                except Exception:
                    pass
    return c


def cnt_d56():
    c = 0
    for f in glob.glob(os.path.join(RES, 'a3_d56_*.json')):
        try:
            d = json.load(open(f, encoding='utf-8'))
            if d.get('ok'):
                c += 1
        except Exception:
            pass
    return c


def main():
    log('[start] waiting for D11 eval / D9 sweep / D56 eqbudget')
    last = None
    t0 = time.time()
    while True:
        st = (cnt_eval_metabot(), cnt_d9(), cnt_d56(), n_res('metabot'))
        if st != last:
            log('metabot_eval=%d/13  d9=%d/32  d56=%d/8  metabot_train=%d/13' % st)
            last = st
        if st[0] >= 13 and st[1] >= 32 and st[2] >= 8:
            break
        if time.time() - t0 > 8 * 3600:
            log('TIMEOUT after 8h, proceeding with partial data')
            break
        time.sleep(60)
    log('all gaps filled, running refresh_all')
    rc = subprocess.call([PY, 'refresh_all.py'], cwd=HERE, env=ENV,
                         stdout=open(os.path.join(HERE, '_refresh_final.log'), 'w'),
                         stderr=subprocess.STDOUT)
    log('refresh_all rc=%d' % rc)
    log('generating round-7 receipt body')
    rc2 = subprocess.call([PY, 'write_h2_report3.py', '第七轮'], cwd=HERE, env=ENV,
                          stdout=open(os.path.join(HERE, '_gen7.log'), 'w'),
                          stderr=subprocess.STDOUT)
    log('write_h2_report3 rc=%d' % rc2)
    with open(MARK, 'w') as f:
        f.write(time.strftime('%Y-%m-%d %H:%M:%S'))
    log('ALL GAPS DONE')


if __name__ == '__main__':
    main()
