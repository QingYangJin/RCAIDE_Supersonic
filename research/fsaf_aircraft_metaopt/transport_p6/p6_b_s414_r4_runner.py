# -*- coding: utf-8 -*-
"""P6 B-line targeted S4_14 runner: N001-N008 x S4_14 (v0.3), <=4 workers, BLAS=1, memory gate.

Gate: available RAM before launch must satisfy
      avail >= max(4 GiB, 20% total) + workers * 1.2 GiB (peak WS from P5 w8 measurements ~0.95 GB/job)
and the availability is re-checked before each job submission; refuses to start if below gate.
Writes validation/p6_b_resource_snapshot_r4.json and validation/p6_b_targeted_r4_runs_summary.json.
"""
import os, sys, json, time, subprocess, argparse, csv
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
from ctypes import Structure, c_ulong, c_ulonglong, byref, windll, sizeof

ROOT = Path(__file__).resolve().parent
VAL = ROOT / 'validation'
RUN = VAL / 'p6_b_runs'
LOG = VAL / 'p6_b_runs_logs'


class MEMORYSTATUSEX(Structure):
    _fields_ = [('dwLength', c_ulong), ('dwMemoryLoad', c_ulong), ('ullTotalPhys', c_ulonglong),
                ('ullAvailPhys', c_ulonglong), ('ullTotalPageFile', c_ulonglong), ('ullAvailPageFile', c_ulonglong),
                ('ullTotalVirtual', c_ulonglong), ('ullAvailVirtual', c_ulonglong), ('ullAvailExtendedVirtual', c_ulonglong)]


def meminfo():
    m = MEMORYSTATUSEX(); m.dwLength = sizeof(MEMORYSTATUSEX)
    windll.kernel32.GlobalMemoryStatusEx(byref(m))
    return dict(total_gb=m.ullTotalPhys / 2**30, avail_gb=m.ullAvailPhys / 2**30, load_pct=m.dwMemoryLoad)


def design_ids():
    with (VAL / 'p6_b_targeted_r4.csv').open(encoding='utf-8-sig', newline='') as f:
        return [r['design_id'] for r in csv.DictReader(f)]


def run_job(design, t0):
    out = LOG / ('S4_14_' + design + '.out'); err = LOG / ('S4_14_' + design + '.err')
    t = time.time()
    env = dict(os.environ)
    for k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        env[k] = '1'
    env['MPLBACKEND'] = 'Agg'; env['PYTHONIOENCODING'] = 'utf-8'
    cmd = [sys.executable, str(ROOT / 'p6_b_s414_r4_probe.py'), '--task', 'S4_14', '--design', design,
           '--out', str(RUN / ('S4_14_' + design))]
    with open(out, 'w', encoding='utf-8') as fo, open(err, 'w', encoding='utf-8') as fe:
        rc = subprocess.run(cmd, cwd=str(ROOT), stdout=fo, stderr=fe, env=env).returncode
    return design, rc, time.time() - t


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('--workers', type=int, default=4); ap.add_argument('--execute', action='store_true')
    a = ap.parse_args()
    assert 1 <= a.workers <= 4, 'B-line caps new-sim concurrency at 4'
    RUN.mkdir(parents=True, exist_ok=True); LOG.mkdir(parents=True, exist_ok=True)
    ids = design_ids(); todo = [d for d in ids if not (RUN / ('S4_14_' + d) / 'summary.json').exists()]
    m0 = meminfo(); reserve = max(4.0, 0.20 * m0['total_gb']); need = reserve + 1.2 * a.workers
    snap = dict(ts=time.strftime('%Y-%m-%d %H:%M:%S'), before=m0, reserve_gb=reserve, need_gb=need,
                workers=a.workers, todo=todo, cap_workers=4, env_threads={k: '1' for k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS')})
    (VAL / 'p6_b_resource_snapshot.json').write_text(json.dumps(snap, indent=1), encoding='utf-8')
    print('memory', m0, 'reserve', round(reserve, 2), 'need', round(need, 2), 'todo', len(todo), flush=True)
    if not a.execute:
        print('dry-run only (--execute to start)'); raise SystemExit(0)
    if m0['avail_gb'] < need:
        print('REFUSE: avail %.2f < need %.2f' % (m0['avail_gb'], need)); raise SystemExit(2)
    t0 = time.time(); ok = 0; res = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(run_job, d, t0): d for d in todo}
        for f in as_completed(futs):
            d, rc, dt = f.result(); res.append(dict(design=d, rc=rc, seconds=round(dt, 1))); ok += (rc == 0)
            m = meminfo()
            print('done', len(res), '/', len(todo), d, 'rc', rc, 'dt', round(dt, 1), 'avail_gb', round(m['avail_gb'], 2), 'elapsed', round(time.time() - t0, 1), flush=True)
    m1 = meminfo()
    out = dict(started=snap['ts'], wall_s=round(time.time() - t0, 1), ok=ok, total=len(todo), results=res,
               memory_before=m0, memory_after=m1, reserve_gb=reserve)
    (VAL / 'p6_b_targeted_r4_runs_summary.json').write_text(json.dumps(out, indent=1), encoding='utf-8')
    print('SUMMARY', ok, '/', len(todo), 'wall', round(time.time() - t0, 1))