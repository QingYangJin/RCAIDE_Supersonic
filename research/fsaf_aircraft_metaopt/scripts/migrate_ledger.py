# -*- coding: utf-8 -*-
"""账本与缓存迁移：把旧版单文件迁移为 PID 分片格式。

背景：Windows 下 os.write + O_APPEND 对同一文件的多进程并发写不保证原子，
实测在 1466 行账本中产生 1 个 4 字节半行（'80}\n'）。
Issue #24 §1.1 要求「避免半行及丢计数」，故改为按 PID 分片（单写者）。

本脚本把旧单文件的有效行拆到分片目录，坏行单独存档。
"""
import os, io, sys, json
HERE = r'D:/RCAIDE/research/fsaf_aircraft_metaopt/scripts'
sys.path.insert(0, HERE)
import g2_evaluator as G

LOG = io.open(r'D:/RCAIDE/_migrate.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()


def migrate(path, name):
    if not os.path.exists(path):
        log('%s: 不存在，跳过' % name)
        return
    shard_dir = os.path.dirname(G._shard_path(path))
    os.makedirs(shard_dir, exist_ok=True)
    out = os.path.join(shard_dir, 'pid_legacy.jsonl')
    badp = os.path.join(shard_dir, '_bad_lines.jsonl')

    good, bad = [], []
    for i, l in enumerate(io.open(path, encoding='utf-8', errors='replace'), 1):
        if not l.strip():
            continue
        try:
            json.loads(l)
            good.append(l if l.endswith(chr(10)) else l + chr(10))
        except Exception:
            bad.append({'source': os.path.basename(path), 'line': i, 'raw': l[:200]})

    with io.open(out, 'w', encoding='utf-8') as f:
        for l in good:
            f.write(l)
    if bad:
        with io.open(badp, 'w', encoding='utf-8') as f:
            for b in bad:
                f.write(json.dumps(b, ensure_ascii=False) + chr(10))
    log('%s: 有效 %d 行 -> %s ; 坏行 %d -> %s' % (
        name, len(good), os.path.basename(out), len(bad),
        os.path.basename(badp) if bad else '无'))


def main():
    log('=== 迁移前 ===')
    log('LEDGER = %s' % G.LEDGER)
    log('CACHE  = %s' % G.CACHE)
    log('ledger 分片目录存在 = %s' % os.path.isdir(os.path.dirname(G._shard_path(G.LEDGER))))
    log('')
    migrate(G.LEDGER, 'LEDGER')
    migrate(G.CACHE, 'CACHE')
    log('')
    log('=== 迁移后读回验证 ===')
    rows, bad = G.read_ledger(model_version=G.MODEL_VERSION)
    log('read_ledger: 有效 %d 行，坏行 %d' % (len(rows), len(bad)))
    sol = [r for r in rows if r.get('outcome') == 'SOLVED']
    keys = set(r.get('key') for r in sol if r.get('key'))
    log('真实求解 %d 次，唯一物理点 %d' % (len(sol), len(keys)))
    from collections import Counter
    c = Counter()
    for r in sol:
        t = r.get('task')
        nm = ('%.0fkm/M%.3f' % (t['cruise_range_km'], t['cruise_mach'])) if isinstance(t, dict) else str(t)
        c[nm] += 1
    log('')
    log('按任务：')
    for k, v in sorted(c.items()):
        log('  %-16s %d' % (k, v))
    LOG.close(); print('done')


if __name__ == '__main__':
    main()
