# -*- coding: utf-8 -*-
'''B2 失败/未运行逐项登记（Issue #21 C 节：成功/失败/未运行数及开销）。'''
import io, json, os, re, glob, time
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
B2 = os.path.join(OUT, 'b2')
LOGD = os.path.join(OUT, '_a3logs')
CELLS = {'B01':('gp',0),'B02':('gp',1),'B03':('gp',2),'B04':('gp',3),'B05':('gp',6),'B06':('gp',7),
         'B07':('gp',4),'B08':('gp',5),'B09':('bb',0),'B10':('bb',1),'B11':('bb',2),'B12':('bb',3),'B13':('bb',4)}
REV = {v: k for k, v in CELLS.items()}
def planned():
    jobs = []
    for nm in ('_b2r_x_gp.json','_b2r_x_bb.json','_b2r_e_gp.json','_b2r_e_bb.json'):
        p = os.path.join(OUT, nm)
        if os.path.exists(p):
            for j in json.load(io.open(p, encoding='utf-8')):
                j['_list'] = nm
                jobs.append(j)
    return jobs
def err_of(name):
    p = os.path.join(LOGD, name + '.log')
    if not os.path.exists(p):
        return '(no log)'
    t = io.open(p, encoding='utf-8', errors='ignore').read()
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    for l in reversed(lines):
        if ('Error' in l) or ('error' in l) or ('Exception' in l):
            return l[:220]
    return lines[-1][:220] if lines else '(empty)'
def tag_of(j):
    nm = j['name']
    m = re.match(r'b2[ex]_((?:gp|bb)_\d+)_(.+)$', nm)
    if not m:
        return ('?', '?')
    kind_idx, arm = m.group(1), m.group(2)
    kind, idx = kind_idx.split('_')
    code = REV.get((kind, int(idx)), kind + idx)
    mode = 'equal_cost' if nm.startswith('b2e_') else 'extended'
    return (code, mode + '/' + arm)
def main():
    jobs = planned()
    ok = []; failed = []; missing = []
    for j in jobs:
        p = os.path.join(HERE, j['out'])
        if not os.path.exists(p):
            missing.append(j); continue
        try:
            d = json.load(io.open(p, encoding='utf-8'))
        except Exception:
            failed.append((j, '(unparsable json)')); continue
        if d.get('ok'):
            ok.append((j, d));
        else:
            failed.append((j, err_of(j['name'])))
    L = []
    L.append('# B2 失败与未运行登记');
    L.append('');
    L.append('> 生成 %s；由 b2_failures.py 扫描 out/b2 与四份计划清单自动生成，错误摘要取自 out/_a3logs/<作业名>.log 末条异常。' % time.strftime('%Y-%m-%d %H:%M:%S'))
    L.append('');
    L.append('## 1 计数');
    L.append('');
    L.append('| 状态 | 作业数 |');
    L.append('|---|---|');
    L.append('| 计划合计 | %d |' % len(jobs))
    L.append('| 成功 ok=True | %d |' % len(ok))
    L.append('| 失败 ok=False | %d |' % len(failed))
    L.append('| 未运行（无结果文件） | %d |' % len(missing))
    L.append('');
    L.append('## 2 失败清单（ok=False）');
    L.append('');
    if failed:
        L.append('| 图号 | 模式/臂 | T | 作业名 | 错误摘要 |')
        L.append('|---|---|---|---|---|')
        for j, e in failed:
            code, md = tag_of(j)
            args = j.get('args') or []
            T = args[args.index('--T') + 1] if '--T' in args else '?'
            e = e.replace('|', '/')
            L.append('| %s | %s | %s | %s | %s |' % (code, md, T, j['name'], e))
    else:
        L.append('（无）')
    L.append('');
    L.append('## 3 未运行清单（无结果文件）');
    L.append('');
    if missing:
        from collections import Counter
        c = Counter()
        for j in missing:
            code, md = tag_of(j)
            c[md.split('/')[0]] += 1
        L.append('| 模式 | 未运行作业数 |')
        L.append('|---|---|')
        for k in sorted(c):
            L.append('| %s | %d |' % (k, c[k]))
        L.append('')
        L.append('逐项：' + '、'.join(sorted('%s %s' % (tag_of(j)[0], tag_of(j)[1]) for j in missing)))
    else:
        L.append('（无）')
    L.append('');
    L.append('## 4 失败原因归类');
    L.append('');
    mem = [j for j, e in failed if 'MemoryError' in e or 'Unable to allocate' in e]
    other = [j for j, e in failed if j not in mem]
    L.append('- 内存不足（numpy/GPy 分配失败）：%d 项%s' % (len(mem), ('，均为 ' + '、'.join(sorted(j['name'] for j in mem))) if mem else ''))
    L.append('- 其它：%d 项' % len(other))
    L.append('');
    L.append('内存不足类已由 `b2_tafme_rescue.py` 守候补跑（等待 avail>=7GB 时以 concurrency=1 串行重跑），不改变协议参数。')
    txt = chr(10).join(L) + chr(10)
    io.open(os.path.join(OUT, 'B2_failures.md'), 'w', encoding='utf-8').write(txt)
    js = {'planned': len(jobs), 'ok': len(ok), 'failed': len(failed), 'missing': len(missing),
          'failed_names': [j['name'] for j, e in failed], 'memory_failed': [j['name'] for j in mem]}
    json.dump(js, io.open(os.path.join(OUT, 'B2_failures.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[ok] out/B2_failures.md %d chars | planned=%d ok=%d failed=%d missing=%d' % (len(txt), len(jobs), len(ok), len(failed), len(missing)))
if __name__ == '__main__':
    main()