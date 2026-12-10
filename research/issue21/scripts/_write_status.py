# -*- coding: utf-8 -*-
import os, io, json, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')


def ok_of(p):
    try:
        return bool(json.load(io.open(p, encoding='utf-8')).get('ok'))
    except Exception:
        return False


def main():
    full = {}
    for nm in ('_b2r_x_gp.json', '_b2r_x_bb.json', '_b2r_e_gp.json', '_b2r_e_bb.json'):
        p = os.path.join(OUT, nm)
        if not os.path.exists(p):
            continue
        for j in json.load(io.open(p, encoding='utf-8')):
            full[j['name']] = j
    infeas = set()
    p = os.path.join(OUT, '_b2_infeasible_all.json')
    if os.path.exists(p):
        infeas = set(json.load(io.open(p, encoding='utf-8')))
    okL, badL, missL = [], [], []
    for n, j in full.items():
        fp = j['out'] if os.path.isabs(j['out']) else os.path.join(HERE, j['out'])
        if not os.path.exists(fp):
            missL.append(n)
        elif ok_of(fp):
            okL.append(n)
        else:
            badL.append(n)
    fig = os.path.join(BASE_FIG := r'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig')
    st = {'original': 0, 'extended': 0, 'equal_cost': 0}
    for f in os.listdir(fig):
        for m in st:
            if f.endswith('_' + m + '.png') and f.startswith('B'):
                st[m] += 1
    L = ['# B2 全量重跑状态', '',
         '更新 %s' % time.strftime('%Y-%m-%d %H:%M:%S'), '',
         '| 项 | 数 |', '|---|---|',
         '| 计划作业 | %d |' % len(full),
         '| 成功 ok=True | %d |' % len(okL),
         '| 失败 ok=False | %d |' % len(badL),
         '| 未运行 | %d |' % len(missL),
         '| 其中物理不可行 | %d |' % len(infeas), '',
         '| 图 | 数 |', '|---|---|',
         '| 原协议 | %d/13 |' % st['original'],
         '| 扩展 horizon | %d/13 |' % st['extended'],
         '| 等总预算 | %d/13 |' % st['equal_cost'], '',
         '## 未完成（非不可行）', '']
    for b in badL:
        if b not in infeas:
            L.append('- [失败] ' + b)
    for m in missL:
        if m not in infeas:
            L.append('- [未跑] ' + m)
    L += ['', '## 物理不可行', '']
    for x in sorted(infeas):
        L.append('- ' + x)
    io.open(os.path.join(OUT, 'B2_status_final.md'), 'w', encoding='utf-8').write(chr(10).join(L) + chr(10))
    print('ok=%d bad=%d miss=%d infeasible=%d figs=%s' % (len(okL), len(badL), len(missL), len(infeas), st))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
