# -*- coding: utf-8 -*-
"""等 MetaBO-T 忠实版（上游训练 env_spec）13 格重训完 → 重跑 13 格评测 → refresh_all → 生成第七轮回执。"""
import os, sys, time, json, glob, shutil, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'fsaf_src')
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
OUT = os.path.join(HERE, 'out')
LOG = os.path.join(HERE, '_a3watch_v2.log')
MARK = os.path.join(OUT, '.metabot_v2_done')

sys.path.insert(0, HERE)
T0 = time.time()
# 重启守候器时，fresh 判据要沿用首轮启动时刻（否则重启后已训完的格不再被判为「新」）
FRESH0 = float(os.environ.get('FRESH_REF') or T0)
STAMP = time.strftime('%Y-%m-%d %H:%M:%S')


def log(msg):
    line = '[%s] %s' % (time.strftime('%H:%M:%S'), msg)
    print(line, flush=True)
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


DIRS = [
    ('gp0', 'FSAF-3DMatern32_055-05-v0'), ('gp1', 'FSAF-5DMatern32_055-05-v0'),
    ('gp2', 'FSAF-3DRBF_055-05-v0'), ('gp3', 'FSAF-5DRBF_055-05-v0'),
    ('gp4', 'FSAF-3DSM_055-05-v0_p369'), ('gp5', 'FSAF-5DSM_055-05-v0_p369'),
    ('gp6', 'FSAF-3DSM_055-05-v0_p248'), ('gp7', 'FSAF-5DSM_055-05-v0_p248'),
    ('bb0', 'FSAF-2DSTYBLINSKI_TANG-v0'), ('bb1', 'FSAF-2Degg-v0'),
    ('bb2', 'FSAF-2Dackley-v0'), ('bb3', 'FSAF-7DDIXON_PRICE-v0'),
    ('bb4', 'FSAF-10DPOWELL-v0'),
]


def fresh_weights(tag, path):
    """weights_99 存在且 mtime 晚于本守候器启动时间 ⇒ 本轮重训产物。"""
    p = os.path.join(path, 'weights_99')
    if not os.path.exists(p):
        return False
    return os.path.getmtime(p) >= FRESH0 - 60


def count_ready():
    n = 0
    for tag, d in DIRS:
        if fresh_weights(tag, os.path.join(SRC, 'iclr2020_weight', d)):
            n += 1
    return n


def run(cmd, logpath, cwd=HERE):
    log('EXEC %s' % ' '.join(cmd))
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    env['MPLBACKEND'] = 'Agg'
    env['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
    with open(logpath, 'w', encoding='utf-8', errors='replace') as f:
        p = subprocess.run(cmd, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT)
    log('  -> rc=%d log=%s' % (p.returncode, logpath))
    return p.returncode


def main():
    os.makedirs(OUT, exist_ok=True)
    log('[start] waiting MetaBO-T v2 retrain (13 dirs, weights_99 mtime >= %s)' % time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(FRESH0)))
    while True:
        n = count_ready()
        log('metaT_v2=%d/13' % n)
        if n >= 13:
            break
        if time.time() - T0 > 5 * 3600:
            log('[timeout] 5h')
            return
        time.sleep(60)

    log('all 13 retrained -> backup old eval results')
    bk = os.path.join(OUT, 'metaboT_v1_eval_bak')
    os.makedirs(bk, exist_ok=True)
    for p in glob.glob(os.path.join(OUT, 'a3res', 'a3_*_MetaBO-T.json')):
        shutil.copy(p, os.path.join(bk, os.path.basename(p)))
        # 关键：必须把 v1 的结果移出 out/a3res，否则 a3_run_jobs.py 会因 ok=True 全部 [skip]
        os.remove(p)
    log('  backed up %d files, removed from a3res' % len(glob.glob(os.path.join(bk, '*.json'))))

    log('step1: re-eval 13 cells with MetaBO-T')
    rc1 = run([PY, os.path.join(HERE, 'a3_run_jobs.py'),
               '--jobs', os.path.join(OUT, '_a3jobs_metaboT_eval.json'),
               '--concurrency', '3', '--retries', '1', '--max-hours', '4'],
              os.path.join(HERE, '_a3metaboT_eval_v2.log'))
    log('step1 rc=%d' % rc1)

    log('step2: refresh_all')
    rc2 = run([PY, os.path.join(HERE, 'refresh_all.py')],
              os.path.join(HERE, '_refresh_final_v2.log'))
    log('step2 rc=%d' % rc2)

    log('step3: write h2 report round 7')
    rc3 = run([PY, os.path.join(HERE, 'write_h2_report3.py'), '第七轮'],
              os.path.join(HERE, '_gen7_v2.log'))
    log('step3 rc=%d' % rc3)

    with open(MARK, 'w', encoding='utf-8') as f:
        json.dump({'ts': time.time(), 'rc1': rc1, 'rc2': rc2, 'rc3': rc3}, f)
    log('[DONE] all steps finished')


if __name__ == '__main__':
    main()
