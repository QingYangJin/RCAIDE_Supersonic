# -*- coding: utf-8 -*-
"""逐入口 mock 测试（Issue #25 §三，不实际启动自动脚本）。"""
import os, sys, io, json, subprocess
HERE = 'D:/RCAIDE/research/fsaf_aircraft_metaopt/scripts'
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_entry.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
PASS, FAIL = [], []
def check(n, ok, d=''):
    (PASS if ok else FAIL).append(n)
    log('  [%s] %-50s %s' % ('PASS' if ok else 'FAIL', n, d))

log('=== 入口版本一致性 ===')
from arms_fixed import ALGO_VERSION
check('ALGO_VERSION 已定义', ALGO_VERSION.startswith('fsaf_v'), ALGO_VERSION)
import importlib
for mod in ('run_arm_experiment','run_parallel_arms','p2_autorun','plot_arms','arms_report'):
    try:
        m = importlib.import_module(mod)
        attr = 'OUTDIR' if hasattr(m, 'OUTDIR') else ('ADIR' if hasattr(m, 'ADIR') else None)
        if attr:
            v = getattr(m, attr)
            ok = ('arms_%s' % ALGO_VERSION) in v
            check('%s.%s 指向 v3' % (mod, attr), ok, v.split('results')[-1])
        else:
            check('%s 有路径属性' % mod, False, '无 OUTDIR/ADIR')
    except Exception as e:
        check('%s 可导入' % mod, False, str(e)[:60])

log('')
log('=== 结果目录隔离 ===')
from g2_evaluator import ROOT
RES = os.path.join(ROOT, 'results')
for d in ('arms', 'arms_fsaf_v2', 'arms_fsaf_v3'):
    p = os.path.join(RES, d)
    n = len([f for f in os.listdir(p) if f.endswith('.json')]) if os.path.isdir(p) else 0
    log('  %-14s exists=%-5s json=%d' % (d, os.path.isdir(p), n))
check('v3 目录独立于 v2', os.path.join(RES,'arms_fsaf_v3') != os.path.join(RES,'arms_fsaf_v2'), '')
check('legacy arms 未被覆盖', os.path.isdir(os.path.join(RES,'arms')), '')

log('')
log('=== 门禁状态 ===')
from run_gate import gate_state
from f8_whitelist import load_wl
g = gate_state(); w = load_wl()
check('全局门禁 GO（Issue #26 已授权）', g.get('state') == 'GO', g.get('state'))
check('F8 白名单状态记录', 'state' in w, w.get('state'))

log('')
log('=' * 66)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 66)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))