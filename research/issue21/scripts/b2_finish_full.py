# -*- coding: utf-8 -*-
"""B2 全量队列收尾：等 out/_b2q_full.json 所有作业 ok，补齐 13 格 x 2 模式图，写 .b2v2_done。"""
import os, io, json, time, subprocess

HERE = r'D:/RCAIDE/research/fsaf_reproduction'
BENCH = r'D:/RCAIDE/research/fsaf_benchmark_extended'
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
OUT = os.path.join(HERE, 'out')
FIGD = os.path.join(BENCH, 'out', 'fig')
QUEUE = os.path.join(OUT, '_b2q_done_only.json')
LOG = os.path.join(HERE, '_b2full_finish.log')
CELLS = ['B%02d' % i for i in range(1, 14)]
MODES = ['extended', 'equal_cost']
CELLMAP = [('B01','gp',0),('B02','gp',1),('B03','gp',2),('B04','gp',3),
           ('B05','gp',6),('B06','gp',7),('B07','gp',4),('B08','gp',5),
           ('B09','bb',0),('B10','bb',1),('B11','bb',2),('B12','bb',3),('B13','bb',4)]
KIND = dict((c, k) for c, k, _ in CELLMAP)
IDX = dict((c, i) for c, _, i in CELLMAP)
EXT_ARMS = {'gp': 7, 'bb': 8}  # GP 臂集为 B1.TABLE2_ARMS 七臂；黑盒为 FIG2_ARMS 八臂
EQ_ARMS = 7
MAXH = float(os.environ.get('BFIN_H', '300'))


def log(m):
    line = '[%s] %s' % (time.strftime('%H:%M:%S'), m)
    print(line, flush=True)
    with io.open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + chr(10))


def ok_of(p):
    try:
        return bool(json.load(io.open(p, encoding='utf-8')).get('ok'))
    except Exception:
        return False


def queue_pending():
    q = json.load(io.open(QUEUE, encoding='utf-8'))
    bad = []
    for j in q:
        op = j['out'] if os.path.isabs(j['out']) else os.path.join(HERE, j['out'])
        if not ok_of(op):
            bad.append(j['name'])
    return bad


def n_arms(code, mode):
    kind, idx = KIND[code], IDX[code]
    pre = ('b2x' if mode == 'extended' else 'b2e') + '_' + kind + '_' + str(idx) + '_'
    d = os.path.join(HERE, 'out', 'b2')
    n = 0
    if not os.path.isdir(d):
        return 0
    for fn in os.listdir(d):
        if not fn.startswith(pre) or not fn.endswith('.json') or fn.endswith('_paired.json') or '_summary' in fn:
            continue
        if ok_of(os.path.join(d, fn)):
            n += 1
    return n


def need_arms(code, mode):
    return EQ_ARMS if mode == 'equal_cost' else EXT_ARMS[KIND[code]]


def fig_missing():
    miss = []
    for m in MODES:
        for c in CELLS:
            png = os.path.join(FIGD, '%s_%s.png' % (c, m))
            if (not os.path.exists(png)) or n_arms(c, m) < need_arms(c, m):
                miss.append((m, c))
    return miss


def plot(mode, code):
    env = dict(os.environ)
    env['MPLBACKEND'] = 'Agg'
    env['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
    env['PYTHONIOENCODING'] = 'utf-8'
    env['OMP_NUM_THREADS'] = '1'
    lg = os.path.join(HERE, '_b2fig_%s_%s.log' % (mode, code))
    with io.open(lg, 'ab') as fo:
        fo.write(('\n==== %s finish ====\n' % time.strftime('%Y-%m-%d %H:%M:%S')).encode('utf-8'))
        fo.flush()
        return subprocess.call([PY, '-u', os.path.join(BENCH, 'b2_plot.py'), '--mode', mode, '--cell', code],
                               cwd=BENCH, env=env, stdout=fo, stderr=subprocess.STDOUT)


def write_leftover(bad):
    L = ['# B2 未完成作业（全量队列结束后仍 pending）', '', '共 %d 项。' % len(bad), '']
    for n in bad:
        L.append('- %s' % n)
    with io.open(os.path.join(OUT, 'B2_leftover.md'), 'w', encoding='utf-8') as f:
        f.write(chr(10).join(L) + chr(10))
    with io.open(os.path.join(OUT, 'B2_leftover.json'), 'w', encoding='utf-8') as f:
        json.dump(bad, f, ensure_ascii=False, indent=1)


def finish(reason):
    miss = fig_missing()
    log('finalize(%s): %d figs to (re)draw' % (reason, len(miss)))
    for m, c in miss:
        rc = plot(m, c)
        png = os.path.join(FIGD, '%s_%s.png' % (c, m))
        log('fig %s %s rc=%d png=%s arms=%d/%d' % (m, c, rc, 'Y' if os.path.exists(png) else 'N',
                                                   n_arms(c, m), need_arms(c, m)))
    left = fig_missing()
    log('final fig_missing=%d %s' % (len(left), [('%s/%s' % x) for x in left]))
    with io.open(os.path.join(OUT, '.b2v2_done'), 'w', encoding='utf-8') as f:
        f.write(time.strftime('%Y-%m-%d %H:%M:%S') + ' ' + reason + chr(10))
    log('[done] wrote .b2v2_done (%s)' % reason)
    return 0


def main():
    t0 = time.time()
    log('[start] b2 full finish watcher, maxh=%g' % MAXH)
    last_n = None
    last_change = time.time()
    while True:
        bad = queue_pending()
        log('pending=%d' % len(bad))
        if not bad:
            return finish('complete')
        if last_n is not None and len(bad) == last_n:
            if (time.time() - last_change) > 8 * 3600:
                log('[stall] unchanged >8h -> partial finalize')
                write_leftover(bad)
                return finish('stall')
        else:
            last_n = len(bad)
            last_change = time.time()
        if time.time() - t0 > MAXH * 3600:
            log('[timeout]')
            write_leftover(bad)
            return finish('timeout')
        time.sleep(240)


if __name__ == '__main__':
    raise SystemExit(main())
