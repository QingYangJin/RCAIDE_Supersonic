# -*- coding: utf-8 -*-
"""真实启动器的可恢复执行（Issue #26 §0.2）。

设计：
  - 每次付费评价后原子写 state checkpoint（.pkl + .json 元数据）
  - checkpoint 含：charged、X/y/feas、tt、阶段、records、adapt_log、粒子 theta
  - 恢复时校验协议指纹（task/B/seed/algo/model），不匹配则拒绝
  - 恢复不重复计费、不重复更新：直接恢复 ledger 与观测
  - TD 目标网络与因果转移由付费历史确定性重建（不额外求解）
"""
import os, io, json, pickle, hashlib, time
import numpy as np


class ResumeError(Exception):
    pass


_DRIVER_STATE_ATTRS = ('pop', 'cost', 'feasflag', 'pos', 'vel', 'pbest',
                       'pbest_cost', 'pbest_feas', 'gbest', 'gbest_cost',
                       'gbest_feas', '_pending')


def _driver_state(d):
    """DE/PSO 传统种群状态（Issue #26 §0.2「传统种群状态验证恢复」）。"""
    return {k: getattr(d, k) for k in _DRIVER_STATE_ATTRS if hasattr(d, k)}


def protocol_fingerprint(task, B, seed, algo_version, model_version):
    blob = json.dumps({'task': task, 'B': int(B), 'seed': int(seed),
                       'algo': algo_version, 'model': model_version},
                      sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def ckpt_paths(outdir, task, arm, B, seed):
    base = os.path.join(outdir, '_ckpt_%s_%s_B%d_s%d' % (task, arm, B, seed))
    return base + '.pkl', base + '.meta.json'


def save_checkpoint(d, outdir, task, arm, B, seed, algo_version, model_version):
    """原子写 checkpoint：先写 tmp 再 os.replace。"""
    from arms_fixed import FSAFDriver
    pk, mk = ckpt_paths(outdir, task, arm, B, seed)
    os.makedirs(os.path.dirname(pk), exist_ok=True)
    fp = protocol_fingerprint(task, B, seed, algo_version, model_version)
    s = {
        'fingerprint': fp,
        'task': task, 'arm': arm, 'B': int(B), 'seed': int(seed),
        'algo_version': algo_version, 'model_version': model_version,
        'charged': int(d.ledger.charged),
        'X': [list(map(float, v)) for v in d.X],
        'y': [float(v) if np.isfinite(v) else None for v in d.y],
        'feas': [bool(v) for v in d.feas],
        'tt': (getattr(d, 'tt', None).to_dict()
               if getattr(d, 'tt', None) is not None else None),
        'init_done': bool(d._init_done),
        'support_done': bool(d._support_done),
        'records': list(d.ledger.records),
        'adapt_log': list(getattr(d, 'adapt_log', []) or []),
        'decision_log': list(getattr(d, 'decision_log', []) or []),
        'support_trace': list(getattr(d, 'support_trace', []) or []),
        'driver_state': _driver_state(d),
        'saved_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
    }
    if isinstance(d, FSAFDriver) and d._svgd is not None and d._svgd.theta is not None:
        s['theta'] = d._svgd.theta.detach().clone()
        s['particle_hash'] = d._particle_hash()
        s['net_hash'] = d._net_hash()
        # 网络权重必须一起存：恢复后不能只靠 particles_to_net 推断
        s['policy_state'] = {k: v.detach().clone()
                             for k, v in d.fsaf.policy_net.state_dict().items()}
        s['value_state'] = {k: v.detach().clone()
                            for k, v in d.fsaf.value_net.state_dict().items()}
    tmp = pk + '.tmp.%d' % os.getpid()
    io.open(tmp, 'wb').write(pickle.dumps(s))
    os.replace(tmp, pk)
    meta = {k: s[k] for k in ('fingerprint','task','arm','B','seed',
                              'algo_version','model_version','charged',
                              'init_done','support_done','saved_at')}
    meta['n_records'] = len(s['records'])
    meta['particle_hash'] = s.get('particle_hash')
    meta['net_hash'] = s.get('net_hash')
    tmp2 = mk + '.tmp.%d' % os.getpid()
    io.open(tmp2, 'w', encoding='utf-8').write(json.dumps(meta, ensure_ascii=False, indent=1))
    os.replace(tmp2, mk)
    return pk


def load_checkpoint(d, outdir, task, arm, B, seed, algo_version, model_version):
    """恢复 checkpoint。指纹不符则抛错，不静默复用。"""
    from arms_fixed import FSAFDriver
    pk, mk = ckpt_paths(outdir, task, arm, B, seed)
    if not os.path.exists(pk):
        return False
    s = pickle.loads(io.open(pk, 'rb').read())
    fp = protocol_fingerprint(task, B, seed, algo_version, model_version)
    if s.get('fingerprint') != fp:
        raise ResumeError('checkpoint 指纹不符: %s != %s' % (s.get('fingerprint'), fp))
    d.ledger.charged = int(s['charged'])
    d.X = [np.array(v, float) for v in s['X']]
    d.y = [v if v is not None else np.nan for v in s['y']]
    d.feas = list(s['feas'])
    d.ledger.records = list(s['records'])
    d.ledger.new_points = sum(1 for r in s['records'] if not r.get('cache_hit'))
    d.ledger.cache_hits = sum(1 for r in s['records'] if r.get('cache_hit'))
    d.ledger.internal_calls = sum(int(r.get('internal_mission_calls') or 0)
                                  for r in s['records'])
    d._init_done = bool(s['init_done'])
    d._support_done = bool(s['support_done'])
    if getattr(d, 'adapt_log', None) is not None:
        d.adapt_log = list(s.get('adapt_log') or [])
    if getattr(d, 'decision_log', None) is not None:
        d.decision_log = list(s.get('decision_log') or [])
    if getattr(d, 'support_trace', None) is not None:
        d.support_trace = list(s.get('support_trace') or [])
    # 初始化中（未 init_done）加载时不能提前 _refit：那会用部分 y 提前定 tt
    # （M06 prod stop=16 的 y 序列分歧即此），等 after_init 统一拟合。
    if d._init_done and hasattr(d, '_refit'):
        d._refit()
    # 恢复 DE/PSO 的种群/速度/pbest/gbest 状态（缺失则保持新建对象默认值）
    for k, v in (s.get('driver_state') or {}).items():
        setattr(d, k, v)
    if s.get('tt') is not None:
        from target_transform import TargetTransform
        d.tt = TargetTransform(s['tt']['j_ref'], s['tt']['s'])
    if isinstance(d, FSAFDriver) and s.get('theta') is not None:
        d._ensure_fsaf()
        d._svgd.theta = s['theta'].clone()
        # 先按粒子均值写回，再用保存的 state_dict 精确覆盖
        d._svgd.particles_to_net(None)
        if s.get('policy_state') is not None:
            d.fsaf.policy_net.load_state_dict(s['policy_state'], strict=True)
        if s.get('value_state') is not None:
            d.fsaf.value_net.load_state_dict(s['value_state'], strict=True)
        d.fsaf.policy_net.eval()
        d.fsaf.value_net.eval()
    return True


def rebuild_td_state(d):
    """由付费历史确定性重建 TD 目标网络与因果转移（不额外求解）。"""
    import copy
    trans = d._build_transitions()
    tgt_p = copy.deepcopy(d.fsaf.policy_net)
    tgt_v = copy.deepcopy(d.fsaf.value_net)
    for q in tgt_p.parameters(): q.requires_grad_(False)
    for q in tgt_v.parameters(): q.requires_grad_(False)
    return trans, tgt_p, tgt_v


if __name__ == '__main__':
    print('resume_runner module loaded')
