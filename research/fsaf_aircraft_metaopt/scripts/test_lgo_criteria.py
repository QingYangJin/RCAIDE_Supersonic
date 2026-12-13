# -*- coding: utf-8 -*-
"""L-GO 判据测试（Issue #24 §1.4）：重复性、异常输入、缓存账本。

不占用正式任务预算（用 D01 单点）。
"""
import os, io, sys, json, time
import numpy as np
HERE = r'D:/RCAIDE/research/fsaf_aircraft_metaopt/scripts'
sys.path.insert(0, HERE)
import g2_evaluator as G
os.chdir(G.WORK)
LOG = io.open(r'D:/RCAIDE/_lgo_criteria.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()

PASS, FAIL = [], []
def check(name, ok, detail=''):
    (PASS if ok else FAIL).append(name)
    log('  [%s] %-50s %s' % ('PASS' if ok else 'FAIL', name, detail))

log('=== C1 独立重复相同输入（确定性）===')
t0 = time.time()
r1 = G.evaluate_aircraft(G.X0, G.TASK_MATRIX['D01'], use_cache=False, verbose=False)
r2 = G.evaluate_aircraft(G.X0, G.TASK_MATRIX['D01'], use_cache=False, verbose=False)
d = abs(r1['objective_fuel_kg'] - r2['objective_fuel_kg']) if (r1.get('objective_fuel_kg') and r2.get('objective_fuel_kg')) else None
check('两次独立求解目标一致', d is not None and d < 1e-6, 'delta=%.3e kg' % (d or -1))
check('两次都可行', r1['feasible'] and r2['feasible'], '%s / %s' % (r1['feasible'], r2['feasible']))
check('request_id 不同', r1['request_id'] != r2['request_id'], '')
log('  wall: %.1f / %.1f s' % (r1['wall_s'], r2['wall_s']))

log('')
log('=== C2 异常输入（全部应被拒绝且记账）===')
cases = [
    ('越界 x5', dict(G.X0, x5=99.0), G.TASK_MATRIX['D01']),
    ('缺维', {k: v for k, v in G.X0.items() if k != 'x3'}, G.TASK_MATRIX['D01']),
    ('多余维', dict(G.X0, x99=1.0), G.TASK_MATRIX['D01']),
    ('NaN', dict(G.X0, x1=float('nan')), G.TASK_MATRIX['D01']),
    ('Inf', dict(G.X0, x1=float('inf')), G.TASK_MATRIX['D01']),
    ('字符串', dict(G.X0, x1='abc'), G.TASK_MATRIX['D01']),
    ('bool', dict(G.X0, x1=True), G.TASK_MATRIX['D01']),
    ('legacy range_km', G.X0, {'range_km': 500.0, 'mach': 0.765}),
    ('缺 cruise_mach', G.X0, {'cruise_range_km': 500.0}),
    ('Mach 超包线', G.X0, {'cruise_range_km': 500.0, 'cruise_mach': 0.95}),
    ('负航程', G.X0, {'cruise_range_km': -100.0, 'cruise_mach': 0.785}),
]
n_rejected = 0
for nm, xx, tt in cases:
    r = G.evaluate_aircraft(xx, tt, use_cache=True, verbose=False)
    ok = (r.get('valid') is False and r.get('outcome') == 'PRECHECK_REJECTED'
          and r.get('failure_codes'))
    if ok:
        n_rejected += 1
    check('%-16s 被拒绝' % nm, ok, str(r.get('failure_codes'))[:60])
check('全部 %d 个异常输入被拒绝' % len(cases), n_rejected == len(cases),
      '%d/%d' % (n_rejected, len(cases)))

log('')
log('=== C3 缓存账本（重复请求仍计费）===')
# 清账本计数基线
def ledger_count():
    if not os.path.exists(G.LEDGER):
        return 0
    return sum(1 for l in io.open(G.LEDGER, encoding='utf-8') if l.strip())

# 用一个此前未评价过的构型，保证第一次是真实求解
X_FRESH = dict(G.X0, x14=G.LO['x14'] + 0.0071)
n0 = ledger_count()
r_a = G.evaluate_aircraft(X_FRESH, G.TASK_MATRIX['D02'], use_cache=True, verbose=False)
n1 = ledger_count()
r_b = G.evaluate_aircraft(X_FRESH, G.TASK_MATRIX['D02'], use_cache=True, verbose=False)
n2 = ledger_count()
r_c = G.evaluate_aircraft(X_FRESH, G.TASK_MATRIX['D02'], use_cache=True, verbose=False)
n3 = ledger_count()
check('首次求解记账', n1 == n0 + 1, '%d -> %d' % (n0, n1))
check('首次为真实求解', r_a.get('cache_hit') is False and r_a.get('solver_executed') is True, '')
check('第二次（缓存命中）也记账', n2 == n1 + 1, '%d -> %d' % (n1, n2))
check('第三次（缓存命中）也记账', n3 == n2 + 1, '%d -> %d' % (n2, n3))
check('缓存命中 solver_executed=False', r_b.get('solver_executed') is False, '')
check('缓存命中 n_mission_calls=0', r_b.get('n_mission_calls') == 0, str(r_b.get('n_mission_calls')))
check('缓存命中仍 billable', r_b.get('billable') is True, '')

log('')
log('=== C4 账本字段完整性 ===')
all_rows = [json.loads(l) for l in io.open(G.LEDGER, encoding='utf-8') if l.strip()]
# 只看当前 model_version 的行：旧版本（g2.1.0 及之前）遗留行格式不同，不参与本契约判定
rows = [r for r in all_rows if r.get('model_version') == G.MODEL_VERSION]
log('  账本总行 %d，其中当前版本 %d' % (len(all_rows), len(rows)))
req_fields = ('request_id', 'outcome', 'billable', 'solver_executed',
              'cache_hit', 'n_mission_calls', 'ts', 'pid')
missing = []
for r in rows[-20:]:
    for f in req_fields:
        if f not in r:
            missing.append(f)
check('最近 20 行包含全部必需字段', not missing, str(set(missing)) if missing else '')
rids = [r.get('request_id') for r in rows]
check('request_id 全部唯一', len(set(rids)) == len(rids), '%d 行 / %d 唯一' % (len(rids), len(set(rids))))
check('全部 billable=True', all(r.get('billable') for r in rows), '')

log('')
log('=== C5 并发写不产生半行 ===')
import threading
BAD = []
def worker(k):
    for i in range(20):
        G._append_ledger({'request_id': 'conc-%d-%d' % (k, i), 'outcome': 'TEST',
                          'billable': True, 'solver_executed': False,
                          'cache_hit': False, 'n_mission_calls': 0})
ths = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
for t in ths:
    t.start()
for t in ths:
    t.join()
rows2 = []
bad_lines = 0
for l in io.open(G.LEDGER, encoding='utf-8'):
    if not l.strip():
        continue
    try:
        rows2.append(json.loads(l))
    except Exception:
        bad_lines += 1
check('8 线程 x 20 条并发写无半行', bad_lines == 0, '%d 坏行' % bad_lines)
check('并发写入行数正确', len(rows2) == len(rows) + 160, '%d vs %d' % (len(rows2), len(rows) + 160))

log('')
log('=== 结果 ===')
log('PASS = %d   FAIL = %d' % (len(PASS), len(FAIL)))
if FAIL:
    log('失败项: %s' % FAIL)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))