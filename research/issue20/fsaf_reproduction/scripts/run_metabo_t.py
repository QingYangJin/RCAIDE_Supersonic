# -*- coding: utf-8 -*-
"""MetaBO-T（PPO 域迁移）驱动：13 格 × 100 轮，产物写入 fsaf_src/iclr2020_weight/<env_id>/。

上游 evaluate_fsaf_gps.py:100-101 / evaluate_fsaf_blackbox.py:91-92 都做：
    env_spec_ppo = deepcopy(env_spec); features += ['timestep','budget']
    MetaBO_transfer(env_spec=env_spec_ppo, iter=100)
本脚本复刻其逻辑，但把 BatchRecorder 换成 socket 并行版（mp.Queue 沙箱不可用）。

用法：
  python run_metabo_t.py --kind gp --idx 2              # 单格
  python run_metabo_t.py --kinds gp,bb                  # 13 格全量
  python run_metabo_t.py --kind gp --idx 2 --iters 2    # 冒烟
"""
import os, sys, time, json, argparse, shutil, copy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault('MPLBACKEND', 'Agg')
os.environ.setdefault('OMP_NUM_THREADS', '1')
os.environ.setdefault('PYTHONIOENCODING', 'utf-8')

import torch
torch.cuda.set_device = lambda *a, **k: None
torch.cuda.manual_seed_all = lambda s: None
if not hasattr(np, 'asscalar'): np.asscalar = lambda a: a.item()
if not hasattr(np, 'int'): np.int = int
if not hasattr(np, 'float'): np.float = float
if not hasattr(np, 'bool'): np.bool = bool

import run_eval_blackbox_trim as BB
import run_eval_gps_trim as RG
import run_metabo_transfer_parallel as MP
SRC = MP.SRC
MP.patch_ppo()

import gym
from gym.envs.registration import register, registry
from fsaf.RL.ppo import PPO
from fsaf.policies.policies import iclr2020_NeuralAF
from fsaf.RL.util import get_best_iter_idx_reward


WEIGHT_ROOT = os.path.join(SRC, 'iclr2020_weight')

PPO_OPTIONS = {
    'activations': 'relu',
    'arch_spec': 4 * [200],
    'exclude_t_from_policy': True,
    'exclude_T_from_policy': True,
    'use_value_network': True,
    't_idx': -2,
    'T_idx': -1,
    'arch_spec_value': 4 * [200],
}


FEATS_BASE = ['posterior_mean', 'posterior_std', 'incumbent', 'timestep_perc']


def build_env_spec_ppo(kind, idx):
    """严格照上游 **训练** 用的 env_spec（不是评测那份）：
    GP: evaluate_fsaf_gps.py:66-92 (T=50, local_af_opt=False, cardinality_domain=2000,
        reward='neg_log10', min_regret=1e-20, f_opts.metaTrainShot=5)
    BB: evaluate_fsaf_blackbox.py:55-81 (T=50, local_af_opt=True, reward='neg_log10',
        min_regret=1e-20, bound_translation/scaling=0.1, metaTrainShot=5)
    再按官方做法 deepcopy 后只把 features 换成 6 项。"""
    if kind == 'gp':
        spec = {
            'env_id': RG.env_id_of(idx),
            'D': RG.DIMS[idx],
            'f_type': 'GP',
            'f_opts': {
                'kernel': RG.KERNELS[idx],
                'periods': RG.PERIODS[idx],
                'lengthscale_low': RG.LS_LOW,
                'lengthscale_high': RG.LS_HIGH,
                'noise_var_low': 0.1,
                'noise_var_high': 0.1,
                'signal_var_low': 1.0,
                'signal_var_high': 1.0,
                'min_regret': 1e-20,
                'mix_kernel': False,
                'metaTrainShot': 5,
            },
            'features': list(FEATS_BASE),
            'T': 50,
            'n_init_samples': RG.N_INIT,
            'pass_X_to_pi': False,
            'kernel': RG.KERNELS[idx],
            'kernel_lengthscale': None,
            'kernel_variance': None,
            'noise_variance': None,
            'use_prior_mean_function': False,
            'local_af_opt': False,
            'cardinality_domain': 2000,
            'reward_transformation': 'neg_log10',
        }
    else:
        spec = {
            'env_id': 'FSAF-{}D{}-v0'.format(BB.DIMS[idx], BB.F_TYPES[idx]),
            'D': BB.DIMS[idx],
            'f_type': BB.F_TYPES[idx],
            'f_opts': {
                'bound_translation': 0.1,
                'bound_scaling': 0.1,
                'kernel': 'RBF',
                'min_regret': 1e-20,
                'mix_kernel': False,
                'metaTrainShot': 5,
            },
            'features': list(FEATS_BASE),
            'T': 50,
            'n_init_samples': BB.N_INITS[idx],
            'pass_X_to_pi': False,
            'kernel': 'RBF',
            'kernel_lengthscale': BB.LENGTH_SCALES[idx],
            'kernel_variance': 1,
            'noise_variance': 8.9e-16,
            'use_prior_mean_function': False,
            'local_af_opt': True,
            'N_MS': 10000,
            'N_S': 2000,
            'N_LS': 1000,
            'k': 10,
            'reward_transformation': 'neg_log10',
        }
    spec = copy.deepcopy(spec)
    spec['features'] = list(FEATS_BASE) + ['timestep', 'budget']
    return spec


def shot_dir_of(kind, idx, env_spec):
    """上游 env_id 不含 SM 的 periods ⇒ idx4/6、idx5/7 共用同一目录会互相覆盖。
    这里给 SM 格加 periods 后缀，保持评测 env_id 不变而权重目录独立。"""
    eid = env_spec['env_id']
    if kind == 'gp' and RG.KERNELS[idx] == 'SM':
        per = RG.PERIODS[idx]
        sfx = '_p' + ''.join(str(int(round(v * 10))) for v in per)
        return os.path.join(WEIGHT_ROOT, eid + sfx), eid + sfx
    return os.path.join(WEIGHT_ROOT, eid), eid


def run_one(kind, idx, iters, force=False):
    env_spec = build_env_spec_ppo(kind, idx)
    eid = env_spec['env_id']
    shot_path, tag = shot_dir_of(kind, idx, env_spec)
    os.makedirs(shot_path, exist_ok=True)
    for k in ('weights_1200', 'stats_1200', 'params_1200'):
        s = os.path.join(WEIGHT_ROOT, k); d = os.path.join(shot_path, k)
        if not os.path.exists(d):
            shutil.copy(s, d)

    tgt = os.path.join(shot_path, 'weights_%d' % (iters - 1))
    if os.path.exists(tgt) and not force:
        print('[skip] %s already has %s' % (tag, os.path.basename(tgt)))
        return {'env_id': eid, 'tag': tag, 'skipped': True}

    batch_size = 300
    n_workers = 2
    ppo_spec = {
        'batch_size': batch_size,
        'max_steps': iters * batch_size,
        'minibatch_size': batch_size // 20,
        'n_epochs': 4,
        'lr': 1e-4,
        'epsilon': 0.15,
        'value_coeff': 1.0,
        'ent_coeff': 0.01,
        'gamma': 0.98,
        'lambda': 0.98,
        'loss_type': 'GAElam',
        'normalize_advs': True,
        'n_workers': n_workers,
        'env_id': eid,
        'seed': 0,
        'env_seeds': list(range(n_workers)),
        'policy_options': dict(PPO_OPTIONS),
        'load': True,
        'load_path': shot_path,
        'param_iter': 1200,
    }

    if eid in registry.env_specs:
        del registry.env_specs[eid]
    register(id=eid, entry_point='fsaf.environment.function_gym:FSAF',
             max_episode_steps=env_spec['T'], reward_threshold=None,
             kwargs=env_spec)

    def policy_fn(observation_space, action_space, deterministic):
        return iclr2020_NeuralAF(observation_space=observation_space,
                                 action_space=action_space,
                                 deterministic=deterministic,
                                 options=ppo_spec['policy_options'])

    MP.set_cfg(env_spec, ppo_spec['policy_options'])
    print('[run] %s iters=%d batch=%d nw=%d -> %s' % (tag, iters, batch_size, n_workers, shot_path))
    t0 = time.time()
    ppo = PPO(policy_fn=policy_fn, params=ppo_spec, logpath=shot_path, save_interval=1)
    ppo.train()
    wall = time.time() - t0
    best = None
    try:
        best = get_best_iter_idx_reward(shot_path, iters - 1, init_iter=1)
    except Exception as e:
        print('[warn] best_iter failed: %s' % e)
    print('[done] %s wall=%.1fs best_iter=%s' % (tag, wall, best))
    return {'env_id': eid, 'tag': tag, 'wall_s': round(wall, 1), 'best_iter': best, 'iters': iters}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--kind', default=None, choices=['gp', 'bb'])
    ap.add_argument('--idx', type=int, default=None)
    ap.add_argument('--kinds', default=None, help='gp,bb 全量')
    ap.add_argument('--iters', type=int, default=100)
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--out', default=None)
    a = ap.parse_args()
    if a.out and not os.path.isabs(a.out):
        a.out = os.path.normpath(os.path.join(HERE, a.out))
    if a.out:
        os.makedirs(os.path.dirname(a.out) or HERE, exist_ok=True)

    jobs = []
    if a.kinds:
        for k in a.kinds.split(','):
            k = k.strip()
            if k == 'gp':
                jobs += [('gp', i) for i in range(len(RG.DIMS))]
            elif k == 'bb':
                jobs += [('bb', i) for i in range(len(BB.F_TYPES))]
    else:
        jobs = [(a.kind, a.idx)]

    results = []
    t_all = time.time()
    for n, (k, i) in enumerate(jobs):
        print('=== [%d/%d] %s idx=%d ===' % (n + 1, len(jobs), k, i))
        try:
            results.append(run_one(k, i, a.iters, a.force))
        except Exception as e:
            import traceback; traceback.print_exc()
            results.append({'kind': k, 'idx': i, 'error': '%s: %s' % (type(e).__name__, e)})
        if a.out:
            with open(a.out, 'w', encoding='utf-8') as f:
                json.dump({'iters': a.iters, 'results': results,
                           'elapsed_s': round(time.time() - t_all, 1)}, f, indent=2, ensure_ascii=False)
    print('=== ALL DONE elapsed=%.1fs ===' % (time.time() - t_all))
    for r in results:
        print(json.dumps(r, ensure_ascii=False))


if __name__ == '__main__':
    main()