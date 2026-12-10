# -*- coding: utf-8 -*-
"""每次回执生成时写一次代码/权重/数据指纹，保证 C 节「每轮注明实际代码提交 SHA、原始数据」有据可查。"""
import io, json, os, hashlib, glob, subprocess, time

HERE = os.path.dirname(os.path.abspath(__file__))
FS = os.path.join(HERE, 'fsaf_src')
OUT = os.path.join(HERE, 'out')

def sha(p, cap=None):
    if not os.path.exists(p):
        return None
    h = hashlib.sha256()
    n = 0
    with io.open(p, 'rb') as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
            n += len(b)
    return {'sha256': h.hexdigest(), 'bytes': n}

def head():
    p = os.path.join(OUT, '.remote_head')
    if os.path.exists(p):
        return io.open(p, encoding='utf-8').read().strip()
    return None

def git_head():
    try:
        o = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=r'D:/RCAIDE', stderr=subprocess.DEVNULL)
        return o.decode().strip()
    except Exception:
        return None

def main():
    arts = {}
    for rel in ['fsaf_src/fsaf/RL/DQN.py', 'fsaf_src/fsaf/RL/batchrecorder.py', 'fsaf_src/MetaBO_transfer.py',
                'fsaf_src/evaluate_fsaf_gps.py', 'fsaf_src/evaluate_fsaf_blackbox.py', 'fsaf_src/fsaf/environment/function_gym.py',
                'run_train_fsaf_parallel.py', 'a3_eval_all.py', 'a3_adapt.py', 'b1_plot.py', 'mk_b2_receipt.py', 'b2_ledger.py']:
        p = os.path.join(HERE, rel)
        s = sha(p)
        if s:
            arts[rel] = s
    run = 'fsaf_src/fsaf/log/FSAF-GP-v0/2026-12-05-15-09-43'
    w = {}
    for k in ['weights_710', 'weights_999']:
        s = sha(os.path.join(HERE, run, k))
        if s:
            w[k] = s
    s = sha(os.path.join(HERE, run, 'shota3_gp0_Matern323', 'theta_4'))
    if s:
        w['theta_4 (shota3_gp0_* 5-shot 适配末步)'] = s
    import re as _re
    n_b1 = len([p for p in glob.glob(os.path.join(OUT, 'b1', '*.json'))
                if _re.match(r'^b1_(gp|bb)_\d+_.+\.json$', os.path.basename(p))])
    n_b2x = len([p for p in glob.glob(os.path.join(OUT, 'b2', 'b2x_*.json')) if not p.endswith('_paired.json')])
    n_b2e = len([p for p in glob.glob(os.path.join(OUT, 'b2', 'b2e_*.json')) if not p.endswith('_paired.json')])
    j = {'generated': time.strftime('%Y-%m-%dT%H:%M:%S'), 'repo_git_head_local': git_head(),
         'delivery_branch_head': head(), 'branch': 'research/airborne-mission-fsaf-benchmark',
         'upstream': 'pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae',
         'training_run': run, 'weights': w, 'code_hashes': arts,
         'result_counts': {'b1': n_b1, 'b2_extended': n_b2x, 'b2_equal_cost': n_b2e}}
    io.open(os.path.join(OUT, 'B2_provenance.json'), 'w', encoding='utf-8', newline='').write(json.dumps(j, ensure_ascii=False, indent=1))
    L = ['# 本轮代码 / 权重 / 数据指纹', '', '生成时间 %s；上游 %s。' % (j['generated'], j['upstream']), '',
         '本地仓库 HEAD `%s`；交付分支 `%s` @ `%s`。' % (j['repo_git_head_local'] or '?', j['branch'], j['delivery_branch_head'] or '(未记录)'), '',
         '## 权重（训练 run `%s`）' % run, '', '| 文件 | 字节 | sha256 |', '|---|---|---|']
    for k in sorted(w):
        v = w[k]
        L.append('| `%s` | %d | `%s` |' % (k, v['bytes'], v['sha256']))
    L += ['', '## 代码指纹', '', '| 文件 | 字节 | sha256 |', '|---|---|---|']
    for k in sorted(arts):
        L.append('| `%s` | %d | `%s` |' % (k, arts[k]['bytes'], arts[k]['sha256']))
    L += ['', '## 结果计数', '', '| 类别 | 结果数 |', '|---|---|',
          '| B1 原协议 | %d |' % n_b1, '| B2 扩展 horizon | %d |' % n_b2x, '| B2 等总成本 | %d |' % n_b2e, '']
    body = chr(10).join(L)
    io.open(os.path.join(OUT, 'B2_provenance.md'), 'w', encoding='utf-8', newline='').write(body)
    print('[ok] B2_provenance.md %d chars | code=%d weights=%d b1=%d b2x=%d b2e=%d' % (len(body), len(arts), len(w), n_b1, n_b2x, n_b2e))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())