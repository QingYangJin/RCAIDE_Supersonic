# -*- coding: utf-8 -*-
"""真实入口可恢复性 mock 验收（Issue #26 §0.2）。"""
import os, sys, io, json, shutil, subprocess, argparse
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_resume.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
PASS, FAIL = [], []
def check(n, ok, d=''):
    (PASS if ok else FAIL).append(n)
    log('  [%s] %-56s %s' % ('PASS' if ok else 'FAIL', n, d))

import resume_runner as RR
from arms_fixed import build_driver, ALGO_VERSION
import g2_evaluator as G

OUT = os.path.join(G.ROOT, 'results', 'tmp', 'resume_test')
if os.path.isdir(OUT):
    shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(OUT, exist_ok=True)

BD = {'names':['x1','x2'],'lo':{'x1':0.0,'x2':0.0},'hi':{'x1':1.0,'x2':1.0},
      'x0':{'x1':0.5,'x2':0.5}}
TASK, B, SEED = 'MOCK', 64, 42


class ToyEval(object):
    def __init__(self): self.calls = 0
    def __call__(self, x, task):
        self.calls += 1
        v = np.array([x['x1'], x['x2']], float)
        f = float(np.sum((v-0.5)**2))
        return {'key':'k%d'%self.calls,'cache_hit':False,'n_mission_calls':1,
                'feasible':True,'objective_fuel_kg':f,'diagnostic_fuel_kg':f,
                'failure_codes':[],'request_id':'r%d'%self.calls,'x':dict(x)}


def run_until(arm, stop_at, outdir):
    """跑到 stop_at。支持阶段用与 run_support() 完全相同的路径，保证可恢复。"""
    d = build_driver(arm, TASK, B, SEED, BD['x0'], BD, ToyEval())
    d.run_init()
    RR.save_checkpoint(d, outdir, TASK, arm, B, SEED, ALGO_VERSION, G.MODEL_VERSION)
    if stop_at <= 32:
        return d, []
    if d.info['support'] and not d._support_done:
        if stop_at < 32 + 16:
            # 停在支持阶段内部：用与 run_support 相同的点序列，逐点跑
            pts = d.propose_support()
            for x in pts:
                if d.ledger.charged >= stop_at:
                    break
                d.evaluate(x, 'support')
            RR.save_checkpoint(d, outdir, TASK, arm, B, SEED, ALGO_VERSION, G.MODEL_VERSION)
            return d, []
        else:
            d.run_support()
            RR.save_checkpoint(d, outdir, TASK, arm, B, SEED, ALGO_VERSION, G.MODEL_VERSION)
    acts = []
    while d.ledger.charged < stop_at and d.ledger.charged < B:
        xs = d.ask(1); x = xs[0]
        acts.append((round(x['x1'],10), round(x['x2'],10)))
        r = d.evaluate(x, 'self')
        d.tell(x, r)
        RR.save_checkpoint(d, outdir, TASK, arm, B, SEED, ALGO_VERSION, G.MODEL_VERSION)
    return d, acts


def resume_and_finish(arm, outdir):
    d = build_driver(arm, TASK, B, SEED, BD['x0'], BD, ToyEval())
    ok = RR.load_checkpoint(d, outdir, TASK, arm, B, SEED, ALGO_VERSION, G.MODEL_VERSION)
    acts = []
    if not d._init_done:
        d.run_init()
    if d.info['support'] and not d._support_done:
        n_done = max(0, len(d.X) - 32)
        if n_done == 0:
            d.run_support()
        else:
            pts = d.propose_support()
            for x in pts[n_done:]:
                d.evaluate(x, 'support')
            d._support_done = True
            d.after_support()
    while d.ledger.charged < B:
        xs = d.ask(1); x = xs[0]
        acts.append((round(x['x1'],10), round(x['x2'],10)))
        r = d.evaluate(x, 'self')
        d.tell(x, r)
    return d, acts, ok


log('=' * 72)
log('真实入口可恢复性 mock 验收')
log('=' * 72)

for arm in ('M05', 'M06'):
    log('=== %s ===' % arm)
    for stop in (40, 56):
        sub = os.path.join(OUT, '%s_%d' % (arm, stop))
        os.makedirs(sub, exist_ok=True)
        dA, actsA = run_until(arm, stop, sub)
        pk, mk = RR.ckpt_paths(sub, TASK, arm, B, SEED)
        check('%s stop=%d checkpoint 存在' % (arm, stop), os.path.exists(pk) and os.path.exists(mk),
              '%d B' % (os.path.getsize(pk) if os.path.exists(pk) else 0))
        check('%s stop=%d charged=%d' % (arm, stop, stop), dA.ledger.charged == stop,
              str(dA.ledger.charged))
        meta = json.load(io.open(mk, encoding='utf-8'))
        check('%s stop=%d meta 指纹完整' % (arm, stop),
              meta.get('fingerprint') and meta.get('algo_version') == ALGO_VERSION,
              '%s' % meta.get('fingerprint'))
        # 恢复并跑完
        dB, actsB, ok = resume_and_finish(arm, sub)
        check('%s stop=%d 恢复成功' % (arm, stop), ok, '')
        check('%s stop=%d 恢复后 charged=64' % (arm, stop), dB.ledger.charged == B,
              str(dB.ledger.charged))
        # 与不中断完整运行对比
        sub2 = os.path.join(OUT, '%s_%d_full' % (arm, stop))
        os.makedirs(sub2, exist_ok=True)
        dC, actsC = run_until(arm, B, sub2)
        check('%s stop=%d 最终 y 序列一致' % (arm, stop),
              np.allclose(np.nan_to_num(np.array(dB.y)), np.nan_to_num(np.array(dC.y))),
              'n=%d' % len(dB.y))
        if hasattr(dB, '_particle_hash'):
            check('%s stop=%d 粒子哈希一致' % (arm, stop),
                  dB._particle_hash() == dC._particle_hash(),
                  '%s vs %s' % (dB._particle_hash()[:12], dC._particle_hash()[:12]))
        check('%s stop=%d 计费未重复（ledger 长度=64）' % (arm, stop),
              len(dB.ledger.records) == B, str(len(dB.ledger.records)))
        log('')

# Issue #26 §0.2：传统种群状态恢复（DE/PSO）
for arm in ('M02', 'M03'):
    log('=== %s（传统种群状态恢复）===' % arm)
    for stop in (40, 56):
        sub = os.path.join(OUT, '%s_%d' % (arm, stop))
        os.makedirs(sub, exist_ok=True)
        dA, actsA = run_until(arm, stop, sub)
        pk, mk = RR.ckpt_paths(sub, TASK, arm, B, SEED)
        check('%s stop=%d checkpoint 存在' % (arm, stop), os.path.exists(pk) and os.path.exists(mk),
              '%d B' % (os.path.getsize(pk) if os.path.exists(pk) else 0))
        check('%s stop=%d charged=%d' % (arm, stop, stop), dA.ledger.charged == stop,
              str(dA.ledger.charged))
        meta = json.load(io.open(mk, encoding='utf-8'))
        check('%s stop=%d meta 指纹完整' % (arm, stop),
              meta.get('fingerprint') and meta.get('algo_version') == ALGO_VERSION,
              '%s' % meta.get('fingerprint'))
        dB, actsB, ok = resume_and_finish(arm, sub)
        check('%s stop=%d 恢复成功' % (arm, stop), ok, '')
        check('%s stop=%d 恢复后 charged=64' % (arm, stop), dB.ledger.charged == B,
              str(dB.ledger.charged))
        sub2 = os.path.join(OUT, '%s_%d_full' % (arm, stop))
        os.makedirs(sub2, exist_ok=True)
        dC, actsC = run_until(arm, B, sub2)
        check('%s stop=%d 最终 y 序列一致' % (arm, stop),
              np.allclose(np.nan_to_num(np.array(dB.y)), np.nan_to_num(np.array(dC.y))),
              'n=%d' % len(dB.y))
        st_keys = ['pop', 'cost', 'feasflag', 'pos', 'vel', 'pbest', 'pbest_cost',
                   'pbest_feas', 'gbest', 'gbest_cost', 'gbest_feas']
        st_ok = True
        for k in st_keys:
            if hasattr(dB, k) or hasattr(dC, k):
                try:
                    st_ok = st_ok and np.allclose(np.asarray(getattr(dB, k, None), float),
                                                  np.asarray(getattr(dC, k, None), float),
                                                  equal_nan=True)
                except Exception:
                    st_ok = False
        check('%s stop=%d 种群/速度/pbest/gbest 状态一致' % (arm, stop), st_ok, '')
        check('%s stop=%d 恢复后决策序列一致' % (arm, stop),
              actsB == actsC[-(B - stop):], 'n=%d' % len(actsB))
        check('%s stop=%d 计费未重复（ledger 长度=64）' % (arm, stop),
              len(dB.ledger.records) == B, str(len(dB.ledger.records)))
        log('')

# Issue #26 §0.2 生产入口逐笔 checkpoint：初始化中 (16)、支持中 (40) 的 mock 中断
import run_arm_experiment as RAE

class _Stop(Exception):
    pass

def prod_until(arm, stop, outdir):
    d = build_driver(arm, TASK, B, SEED, BD['x0'], BD, ToyEval())
    def ck():
        RR.save_checkpoint(d, outdir, TASK, arm, B, SEED, ALGO_VERSION, G.MODEL_VERSION)
        if d.ledger.charged >= stop:
            raise _Stop()
    try:
        RAE.continue_run(d, ck)
    except _Stop:
        pass
    return d

def prod_resume(arm, outdir):
    d = build_driver(arm, TASK, B, SEED, BD['x0'], BD, ToyEval())
    ok = RR.load_checkpoint(d, outdir, TASK, arm, B, SEED, ALGO_VERSION, G.MODEL_VERSION)
    RAE.continue_run(d, lambda: None)
    return d, ok

for arm, stop in [('M01', 16), ('M06', 16), ('M06', 40), ('M05', 40), ('M02', 16), ('M03', 40)]:
    sub = os.path.join(OUT, 'prod_%s_%d' % (arm, stop))
    os.makedirs(sub, exist_ok=True)
    dA = prod_until(arm, stop, sub)
    pk, mk = RR.ckpt_paths(sub, TASK, arm, B, SEED)
    check('%s prod stop=%d checkpoint 存在 (逐笔)' % (arm, stop),
          os.path.exists(pk) and os.path.exists(mk),
          '%d B' % (os.path.getsize(pk) if os.path.exists(pk) else 0))
    check('%s prod stop=%d charged=%d' % (arm, stop, stop), dA.ledger.charged == stop,
          str(dA.ledger.charged))
    meta = json.load(io.open(mk, encoding='utf-8'))
    check('%s prod stop=%d meta charged=%d' % (arm, stop, stop), meta.get('charged') == stop,
          str(meta.get('charged')))
    dB, ok = prod_resume(arm, sub)
    check('%s prod stop=%d 恢复成功' % (arm, stop), ok, '')
    check('%s prod stop=%d 恢复后 charged=64' % (arm, stop), dB.ledger.charged == B,
          str(dB.ledger.charged))
    sub2 = os.path.join(OUT, 'prod_%s_%d_full' % (arm, stop))
    os.makedirs(sub2, exist_ok=True)
    dC = build_driver(arm, TASK, B, SEED, BD['x0'], BD, ToyEval())
    RAE.continue_run(dC, lambda: None)
    check('%s prod stop=%d 最终 y 序列一致' % (arm, stop),
          np.allclose(np.nan_to_num(np.array(dB.y)), np.nan_to_num(np.array(dC.y))),
          'n=%d' % len(dB.y))
    check('%s prod stop=%d 计费未重复' % (arm, stop), len(dB.ledger.records) == B,
          str(len(dB.ledger.records)))
    log('')

log('=' * 72)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 72)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))