# -*- coding: utf-8 -*-
"""Issue #26 六臂结果严格校验（B 可变；不改结果文件）。"""
import os, io, sys, json, math
HERE = r'D:/RCAIDE/research/fsaf_aircraft_metaopt'
RES = os.path.join(HERE, 'results')
sys.path.insert(0, os.path.join(HERE, 'scripts'))
import g2_evaluator as _G
from arms_fixed import ALGO_VERSION as ALGO, RESULT_NAMESPACE
MODEL = _G.MODEL_VERSION
SEED = 20261213
ADIR = os.path.join(RES, 'arms_%s' % RESULT_NAMESPACE)
ARMS = ['M01','M02','M03','M04','M05','M06']

def load(task, arm, B):
    p = os.path.join(ADIR, '%s_%s_B%d_s%d.json' % (task, arm, B, SEED))
    return json.load(io.open(p, encoding='utf-8')), p

def validate(task, B, verbose=True):
    fails = []; recs = {}; js = {}
    for arm in ARMS:
        try:
            j, p = load(task, arm, B); js[arm] = j
        except Exception as e:
            fails.append('%s load: %s' % (arm, e)); continue
        r = j.get('records') or []
        recs[arm] = r
        def ck(name, ok, d=''):
            if not ok: fails.append('%s %s %s' % (arm, name, d))
        ck('error', not j.get('error'), str(j.get('error'))[:100])
        ck('algo', j.get('algo_version') == ALGO, str(j.get('algo_version')))
        ck('model', j.get('model_version') == MODEL, str(j.get('model_version')))
        ck('task', j.get('task') == task, str(j.get('task')))
        ck('B', j.get('B') == B, str(j.get('B')))
        ck('seed', j.get('seed') == SEED, str(j.get('seed')))
        ck('charged', j.get('charged') == B, str(j.get('charged')))
        ck('len', len(r) == B, str(len(r)))
        ck('idx', [z.get('charged_index') for z in r] == list(range(1, B + 1)), '')
        ck('new+cache', (j.get('new_points', -1) + j.get('cache_hits', -1)) == B, '')
        nf = sum(1 for z in r if z.get('objective') is not None)
        ck('n_feasible', nf == j.get('n_feasible'), '%s vs %s' % (nf, j.get('n_feasible')))
        objs = [z['objective'] for z in r if z.get('objective') is not None]
        ck('best', (min(objs) if objs else None) == j.get('best_objective'), '')
        ck('conv', len(j.get('convergence') or []) == B, '')
        plan = j.get('plan') or {}
        ck('plan_total', plan.get('total_charged') == B and plan.get('n_init') == 32, str(plan))
        ph = {}
        for z in r: ph[z.get('phase')] = ph.get(z.get('phase'), 0) + 1
        ck('init_phase', ph.get('init', 0) == 32, str(ph))
        if arm in ('M04', 'M05', 'M06'):
            ck('support_phase', ph.get('support', 0) == 16, str(ph))
        ck('self_phase', ph.get('self', 0) == plan.get('n_self'), str(ph))
        if arm in ('M05', 'M06'):
            dl = j.get('decision_log') or []
            ck('dl_len', len(dl) == plan.get('n_self'), str(len(dl)))
            ck('dl_method', all(str(z.get('method','')).startswith('FSAF-Q-NET') for z in dl), '')
            ck('st_len', len(j.get('support_trace') or []) == 16, '')
        if arm == 'M06':
            al = j.get('adapt_log') or []
            ck('adapt', len(al) >= 1 and al[0].get('status') == 'OK', str(al[:1])[:200])
            ck('adapt_ntrans', len(al) >= 1 and al[0].get('n_transitions') == 16, '')
    # 共享初始化跨臂一致
    if len(recs) == 6:
        base = recs['M01'][:32]
        bx = [z.get('x') for z in base]
        for arm in ARMS[1:]:
            ax = [z.get('x') for z in recs[arm][:32]]
            if ax != bx: fails.append('init_x %s != M01' % arm)
        sx = [z.get('x') for z in recs['M04'][32:48]]
        for arm in ('M05', 'M06'):
            if [z.get('x') for z in recs[arm][32:48]] != sx: fails.append('support_x %s != M04' % arm)
    # summary 与并行汇总
    sp = os.path.join(ADIR, '%s_B%d_s%d_parallel_summary.json' % (task, B, SEED))
    if os.path.exists(sp):
        s = json.load(io.open(sp, encoding='utf-8'))
        for arm in ARMS:
            if arm not in (s.get('arms') or {}): fails.append('summary missing %s' % arm)
    else: fails.append('parallel summary missing')
    if verbose:
        print('== %s B=%d: %s ==' % (task, B, 'PASS' if not fails else 'FAIL(%d)' % len(fails)))
        for f in fails[:40]: print('  ', f)
    return fails

if __name__ == '__main__':
    tasks = sys.argv[1:] or ['D01', 'D02']
    B = int(tasks[-1]) if tasks[-1].isdigit() else 64
    ts = [t for t in tasks if not t.isdigit()]
    allf = 0
    for t in ts: allf += len(validate(t, B))
    print('TOTAL FAIL=%d' % allf)