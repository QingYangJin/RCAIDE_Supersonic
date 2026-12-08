# -*- coding: utf-8 -*-
"""收集 B2 回执需要的运行事实（Issue #21 C 节）：远端 head、运行命令、配置、成功/失败/未运行数、开销、权重 SHA-256。
输出 out/B2_facts.md + .json，供回执/报告引用。"""
import io, json, os, glob, hashlib, subprocess, time

HERE = r'D:/RCAIDE/research/fsaf_reproduction'
RES = r'D:/RCAIDE/research'
OUTD = os.path.join(HERE, 'out')
LOGD = os.path.join(HERE, 'fsaf_src', 'fsaf', 'log', 'FSAF-GP-v0')


def sha256_file(p):
    h = hashlib.sha256()
    with io.open(p, 'rb') as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def main():
    facts = {}
    # 1. 远端 head（离线读：用 _push_issue21.py verify 的输出太重，改读本地记录）
    hp = os.path.join(OUTD, '.remote_head')
    facts['remote_head'] = io.open(hp, encoding='utf-8').read().strip() if os.path.exists(hp) else '(见 _push_issue21.py verify)'
    # 2. 权重
    for it in ('710', '999'):
        hits = glob.glob(os.path.join(LOGD, '*', 'weights_%s' % it))
        if hits:
            p = sorted(hits)[0]
            facts['weights_%s' % it] = {'path': p.replace(chr(92), '/'), 'bytes': os.path.getsize(p),
                                        'sha256': sha256_file(p)}
    # 3. 运行统计
    rp = os.path.join(OUTD, 'B_runstats.json')
    facts['runstats'] = json.load(io.open(rp, encoding='utf-8')) if os.path.exists(rp) else None
    # 4. 未运行数（按四队列）
    unrun = {}
    for nm in ('_b2r_x_gp.json', '_b2r_x_bb.json', '_b2r_e_gp.json', '_b2r_e_bb.json'):
        p = os.path.join(OUTD, nm)
        if not os.path.exists(p):
            continue
        q = json.load(io.open(p, encoding='utf-8'))
        nok = 0
        for j in q:
            op = j['out'] if os.path.isabs(j['out']) else os.path.join(HERE, j['out'])
            try:
                if json.load(io.open(op, encoding='utf-8')).get('ok'):
                    nok += 1
            except Exception:
                pass
        unrun[nm] = {'total': len(q), 'ok': nok, 'unrun': len(q) - nok}
    facts['unrun'] = unrun
    # 5. 图/表完成度
    figd = r'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig'
    b2 = os.path.join(OUTD, 'b2')
    codes = ['B%02d' % i for i in range(1, 14)]
    comp = {}
    for mode in ('extended', 'equal_cost'):
        npng = sum(1 for c in codes if os.path.exists(os.path.join(figd, '%s_%s.png' % (c, mode))))
        ncsv = sum(1 for c in codes if os.path.exists(os.path.join(b2, '%s_%s_summary.csv' % (c, mode))))
        comp[mode] = {'png': npng, 'csv': ncsv, 'of': 13}
    facts['completion'] = comp
    # 6. 环境
    facts['env'] = {'python': '3.11.17', 'torch': '2.8.0+cu128', 'gpy': '1.13.1', 'gym': '0.17.1',
                    'gpu': 'RTX 5060 8GB (sm_120)', 'upstream': 'pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae'}
    facts['generated'] = time.strftime('%Y-%m-%d %H:%M')
    # markdown
    L = []
    A = L.append
    A('# B2 运行事实与开销（Issue #21 C 节）')
    A('')
    A('生成 %s。' % facts['generated'])
    A('')
    A('## 1 代码与权重')
    A('')
    A('| 项 | 值 |')
    A('|---|---|')
    A('| 上游 FSAF | `%s` |' % facts['env']['upstream'])
    A('| 交付分支 head | `%s` |' % facts['remote_head'])
    for it in ('710', '999'):
        k = 'weights_%s' % it
        if k in facts:
            v = facts[k]
            A('| weights_%s | sha256 `%s`（%d B）|' % (it, v['sha256'], v['bytes']))
    A('')
    A('## 2 成功 / 失败 / 未运行')
    A('')
    A('| 队列 | 条目 | 已 ok | 未运行 |')
    A('|---|---|---|---|')
    for k, v in facts['unrun'].items():
        A('| %s | %d | %d | %d |' % (k, v['total'], v['ok'], v['unrun']))
    A('')
    A('## 3 图/表完成度')
    A('')
    A('| 模式 | PNG | summary CSV | 目标 |')
    A('|---|---|---|---|')
    for k, v in facts['completion'].items():
        A('| %s | %d | %d | %d |' % (k, v['png'], v['csv'], v['of']))
    A('')
    A('## 4 运行环境')
    A('')
    A('| 项 | 值 |')
    A('|---|---|')
    for k, v in facts['env'].items():
        A('| %s | %s |' % (k, v))
    A('')
    txt = chr(10).join(L)
    io.open(os.path.join(OUTD, 'B2_facts.md'), 'w', encoding='utf-8').write(txt)
    json.dump(facts, io.open(os.path.join(OUTD, 'B2_facts.json'), 'w', encoding='utf-8'), indent=1, ensure_ascii=False)
    print('[ok] out/B2_facts.md %d chars' % len(txt))
    print(txt)


if __name__ == '__main__':
    main()