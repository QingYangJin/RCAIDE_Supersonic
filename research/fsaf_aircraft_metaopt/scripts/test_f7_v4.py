# -*- coding: utf-8 -*-
"""F7 v4：独立进程中断恢复（Issue #25 §3）。"""
import os, sys, io, json, pickle, copy, argparse
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

CKPT = r'D:/RCAIDE/_f7v4_state.pkl'


class ToyEval(object):
    def __init__(self, tag=''): self.calls = 0; self.tag = tag
    def __call__(self, x, task):
        self.calls += 1
        v = np.array([x['x1'], x['x2']], float)
        f = float(np.sum((v-0.5)**2))
        return {'key':'%s%d'%(self.tag,self.calls),'cache_hit':False,'n_mission_calls':1,
                'feasible':True,'objective_fuel_kg':f,'diagnostic_fuel_kg':f,
                'failure_codes':[],'request_id':'r%d'%self.calls,'x':dict(x)}

BD = {'names':['x1','x2'],'lo':{'x1':0.0,'x2':0.0},'hi':{'x1':1.0,'x2':1.0},
      'x0':{'x1':0.5,'x2':0.5}}


def save_state(d, path):
    from arms_fixed import FSAFDriver
    s = {'charged': d.ledger.charged,
         'X': [list(map(float,v)) for v in d.X],
         'y': [float(v) if np.isfinite(v) else None for v in d.y],
         'feas': [bool(v) for v in d.feas],
         'tt': d.tt.to_dict() if d.tt else None,
         'phase_init': d._init_done, 'phase_supp': d._support_done,
         'records': list(d.ledger.records),
         'adapt_log': d.adapt_log}
    if isinstance(d, FSAFDriver) and d._svgd is not None:
        s['theta'] = d._svgd.theta.detach().clone()
        s['particle_hash'] = d._particle_hash()
        s['net_hash'] = d._net_hash()
    io.open(path,'wb').write(pickle.dumps(s))
    return len(pickle.dumps(s))


def restore_state(d, path):
    from arms_fixed import FSAFDriver
    s = pickle.loads(io.open(path,'rb').read())
    d.ledger.charged = s['charged']
    d.X = [np.array(v,float) for v in s['X']]
    d.y = [v if v is not None else np.nan for v in s['y']]
    d.feas = list(s['feas'])
    d.ledger.records = list(s['records'])
    d.ledger.new_points = sum(1 for r in s['records'] if not r.get('cache_hit'))
    d.ledger.cache_hits = sum(1 for r in s['records'] if r.get('cache_hit'))
    d.ledger.internal_calls = sum(int(r.get('internal_mission_calls') or 0) for r in s['records'])
    d._init_done = s['phase_init']; d._support_done = s['phase_supp']
    d._refit()
    if s.get('tt') is not None:
        from target_transform import TargetTransform
        d.tt = TargetTransform(s['tt']['j_ref'], s['tt']['s'])
    if isinstance(d, FSAFDriver) and s.get('theta') is not None:
        d._ensure_fsaf()
        d._svgd.theta = s['theta'].clone()
        d._svgd.particles_to_net(None)
    return d


def run_segment(arm, B, seed, upto, resume=None):
    """跑到 charged==upto 或 B。resume 给定时从 checkpoint 恢复。"""
    from arms_fixed import build_driver
    e = ToyEval('x')
    d = build_driver(arm, 'T', B, seed, BD['x0'], BD, e)
    if resume:
        restore_state(d, resume)
    acts = []
    while d.ledger.charged < upto:
        if not d._init_done:
            d.run_init(); continue
        if d.info['support'] and not d._support_done:
            d.run_support(); continue
        xs = d.ask(1); x = xs[0]
        acts.append((round(x['x1'],10), round(x['x2'],10)))
        r = d.evaluate(x, 'self')
        d.tell(x, r)
    return d, acts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', required=True)
    args = ap.parse_args()
    LOG = io.open(r'D:/RCAIDE/_f7v4_%s.log' % args.mode, 'w', encoding='utf-8')
    def log(*a):
        LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
    if args.mode == 'run':
        # 阶段 1：跑到支持阶段内中断（B=64: init 32 + support 8 = 40）
        for arm in ('M05','M06'):
            d, _ = run_segment(arm, 64, 42, 40)
            n = save_state(d, CKPT + '.' + arm + '.supp')
            log('%s 支持阶段中断: charged=%d  bytes=%d  particle=%s' % (
                arm, d.ledger.charged, n, (d._particle_hash()[:16] if hasattr(d,'_particle_hash') else '')))
        # 阶段 2：跑到适配后自主阶段中断（charged=56）
        for arm in ('M05','M06'):
            d, _ = run_segment(arm, 64, 42, 56)
            n = save_state(d, CKPT + '.' + arm + '.post')
            log('%s 自主阶段中断: charged=%d  bytes=%d  particle=%s' % (
                arm, d.ledger.charged, n, (d._particle_hash()[:16] if hasattr(d,'_particle_hash') else '')))
        log('SAVED')
    elif args.mode == 'resume':
        # 独立进程恢复，跑到 B=64，与不中断运行对比
        for arm in ('M05','M06'):
            d_full, acts_full = run_segment(arm, 64, 42, 64)
            d_r, acts_r = run_segment(arm, 64, 42, 64, resume=CKPT + '.' + arm + '.post')
            log('%s: 完整 charged=%d 恢复 charged=%d' % (
                arm, d_full.ledger.charged, d_r.ledger.charged))
            log('  粒子 hash: full=%s resume=%s  same=%s' % (
                d_full._particle_hash()[:16], d_r._particle_hash()[:16],
                d_full._particle_hash()==d_r._particle_hash()))
            log('  网络 hash: full=%s resume=%s  same=%s' % (
                d_full._net_hash()[:16], d_r._net_hash()[:16],
                d_full._net_hash()==d_r._net_hash()))
            log('  y 序列一致 = %s' % np.allclose(
                np.array([v if np.isfinite(v) else 0 for v in d_full.y]),
                np.array([v if np.isfinite(v) else 0 for v in d_r.y])))
            log('  恢复后动作数 = %d' % len(acts_r))
        log('RESUMED')
    LOG.close(); print('done')

if __name__ == '__main__':
    main()