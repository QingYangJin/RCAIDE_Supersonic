# -*- coding: utf-8 -*-
"""一键刷新 A1 + A3 全部报告与图表（幂等，可在 710 轮 checkpoint 到位后反复重跑）。

顺序: a1 曲线/诊断 -> a1_eta -> a1_report
      -> a3_tables -> a3_trainbudget -> a3_claims -> a3_author_metric
      -> a3_plot_fig2 -> sec3 -> sec4 -> sec5 -> sec7 -> _mdnorm
"""
import os, sys, subprocess, time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
LOG = os.path.join(HERE, 'fsaf_src', 'fsaf', 'log', 'FSAF-GP-v0', '2026-12-05-15-09-43')
ENV = dict(os.environ)
ENV['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
ENV['MPLBACKEND'] = 'Agg'
ENV['PYTHONIOENCODING'] = 'utf-8'

STEPS = [
    ('a1_train_curve.py', ['--logdir', LOG]),
    ('a1_train_diag.py', []),
    ('a1_eta.py', []),
    ('a1_seed_summary.py', ['--iters', '100']),
    ('a1_seed_summary_300.py', []),
    ('a1_report.py', []),
    ('a3_tables.py', []),
    ('a3_trainbudget.py', []),
    ('a3_claims.py', []),
    ('a3_author_metric.py', []),
    ('a3_li_sweep.py', []),
    ('a3_d56.py', []),
    ('a3_plot_fig2.py', []),
    ('a3_report_sec3.py', []),
    ('a3_report_sec35.py', []),
    ('a3_report_sec35b.py', []),
    ('a3_report_sec4.py', []),
    ('a3_report_sec5.py', []),
    ('a3_report_sec7.py', []),
    ('_mdnorm.py', ['report_h2_A1.md', 'report_h2_A3.md']),
]


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else None
    fails = 0
    t0 = time.time()
    for script, args in STEPS:
        if only and only not in script:
            continue
        p = os.path.join(HERE, script)
        if not os.path.exists(p):
            print('[skip] %s (missing)' % script); continue
        t = time.time()
        r = subprocess.run([PY, p] + args, cwd=HERE, env=ENV,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = (r.stdout or b'').decode('utf-8', 'replace').strip().splitlines()
        tail = out[-1] if out else ''
        flag = 'ok  ' if r.returncode == 0 else 'FAIL'
        print('[%s] %-22s %5.1fs  %s' % (flag, script, time.time() - t, tail[:110]))
        if r.returncode != 0:
            fails += 1
            for ln in out[-12:]:
                print('       | ' + ln)
    print('=== %s: fails=%d elapsed=%.0fs ===' % ('ALL DONE' if not fails else 'PARTIAL', fails, time.time() - t0))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())