"""P5 B-line concurrent diagnostic runner: ThreadPoolExecutor + one p5_probe.py subprocess per job."""
import argparse, ctypes, json, os, subprocess, sys, time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime
from pathlib import Path

ROOT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
JOBS = ROOT / 'validation' / 'p5_b_joblist.json'
OUTROOT = ROOT / 'runs' / 'p5_b'
LOGROOT = OUTROOT / '_logs'
PY = r'D:\Anaconda\envs\RCAIDE\python.exe'


def now_iso():
    return datetime.now().astimezone().isoformat(timespec='seconds')


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]


def mem_info():
    m = _MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return dict(total_mb=round(m.ullTotalPhys / 1048576.0, 1),
                avail_mb=round(m.ullAvailPhys / 1048576.0, 1), load_pct=int(m.dwMemoryLoad))


def append_jsonl(path, obj):
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(obj, ensure_ascii=False) + '\n')


def write_state(path, state):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, path)


def run_one(job, logdir, timeout):
    key = job['key']
    out = ROOT / job['out_dir']
    so, se = logdir / (key + '.out'), logdir / (key + '.err')
    env = os.environ.copy()
    for k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
        env[k] = '1'
    env['MPLBACKEND'] = 'Agg'
    env['PYTHONIOENCODING'] = 'utf-8'
    cmd = [PY, '-X', 'utf8', str(ROOT / 'p5_probe.py'), '--task', job['task'],
           '--design', job['design'], '--out', str(out)]
    t0 = time.time(); started = now_iso()
    timed_out = False; rc = None
    try:
        with so.open('w', encoding='utf-8') as fo, se.open('w', encoding='utf-8') as fe:
            rc = subprocess.run(cmd, cwd=str(ROOT), env=env, stdout=fo, stderr=fe,
                                timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        timed_out = True
    dt = round(time.time() - t0, 2)
    finished = now_iso()
    summary = out / 'summary.json'
    outcome = 'MISSING_SUMMARY'; feasible = None; codes = None
    if summary.exists():
        try:
            data = json.loads(summary.read_text(encoding='utf-8'))
            rec = data['record']
            outcome = rec.get('outcome', 'UNKNOWN')
            feasible = bool(rec.get('feasible'))
            codes = rec.get('failure_codes')
            wall = rec.get('wall_s')
        except Exception as exc:
            outcome = 'BAD_SUMMARY: ' + repr(exc)
        else:
            pass
    ev = dict(key=key, task=job['task'], design=job['design'], stratum=job['stratum'],
              seq=job['seq'], started_at=started, finished_at=finished, rc=rc,
              timed_out=timed_out, dt_s=dt, outcome=outcome, feasible=feasible,
              codes=codes, summary_exists=summary.exists())
    return ev


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--batch', required=True, choices=['B1', 'B2', 'B3'])
    p.add_argument('--workers', type=int, default=8)
    p.add_argument('--limit', type=int, default=0)
    p.add_argument('--timeout', type=int, default=900)
    p.add_argument('--tag', default=None)
    p.add_argument('--note', default='')
    a = p.parse_args()
    tag = a.tag or a.batch
    logdir = LOGROOT / tag
    logdir.mkdir(parents=True, exist_ok=True)
    events = logdir / 'events.jsonl'
    memlog = logdir / 'memory.jsonl'
    statepath = logdir / 'state.json'

    jl = json.loads(JOBS.read_text(encoding='utf-8'))
    jobs = jl['batches'][a.batch]['jobs']
    done_before = [j for j in jobs if (ROOT / j['out_dir'] / 'summary.json').exists()]
    pending = deque(j for j in jobs if not (ROOT / j['out_dir'] / 'summary.json').exists())
    skipped = len(done_before)
    if a.limit:
        pending = deque(list(pending)[:a.limit])
    mi0 = mem_info()
    state = dict(batch=a.batch, tag=tag, note=a.note, started_at=now_iso(),
                 requested_workers=a.workers, limit=a.limit or None,
                 jobs_in_batch=len(jobs), already_done_at_start=skipped,
                 pending_at_start=len(pending), memory_at_start_mb=mi0['avail_mb'],
                 total_memory_mb=mi0['total_mb'], timeout_s=a.timeout)
    write_state(statepath, state)
    append_jsonl(memlog, dict(ts=now_iso(), phase='start', avail_mb=mi0['avail_mb'],
                              total_mb=mi0['total_mb'], load_pct=mi0['load_pct'],
                              running=0, effective_workers=a.workers))
    print('START', a.batch, tag, 'pending', len(pending), 'skipped', skipped, 'workers', a.workers,
          'avail_mb', mi0['avail_mb'], flush=True)

    attempts = {}
    counts = dict(completed=0, feasible=0, outcomes={}, missing=0, timeouts=0, retries=0)
    mem_samples = [mi0['avail_mb']]
    t0 = time.time(); last_mem_log = time.time(); low_since = None; stop_reason = 'complete'
    ex = ThreadPoolExecutor(max_workers=a.workers)
    inflight = {}
    cur_eff = a.workers
    try:
        while pending or inflight:
            mi = mem_info(); nowt = time.time()
            mem_samples.append(mi['avail_mb'])
            if nowt - last_mem_log >= 10:
                append_jsonl(memlog, dict(ts=now_iso(), phase='sample', avail_mb=mi['avail_mb'],
                                          total_mb=mi['total_mb'], load_pct=mi['load_pct'],
                                          running=len(inflight), effective_workers=cur_eff,
                                          completed=counts['completed']))
                last_mem_log = nowt
            if mi['avail_mb'] < 4000:
                cur_eff = 0
            elif mi['avail_mb'] < 7000:
                cur_eff = max(1, a.workers // 2)
            else:
                cur_eff = a.workers
            while pending and len(inflight) < cur_eff:
                job = pending.popleft()
                attempts[job['key']] = attempts.get(job['key'], 0) + 1
                inflight[ex.submit(run_one, job, logdir, a.timeout)] = job
            if not inflight:
                if not pending:
                    break
                if low_since is None:
                    low_since = nowt
                if nowt - low_since > 600:
                    stop_reason = 'low_memory_stop'
                    break
                time.sleep(3)
                continue
            low_since = None
            done, _ = wait(list(inflight), timeout=15, return_when=FIRST_COMPLETED)
            for fut in done:
                job = inflight.pop(fut)
                try:
                    ev = fut.result()
                except Exception as exc:
                    ev = dict(key=job['key'], task=job['task'], design=job['design'],
                              stratum=job['stratum'], seq=job['seq'], error=repr(exc),
                              outcome='RUNNER_EXCEPTION', feasible=None, codes=None,
                              summary_exists=False, started_at=None, finished_at=now_iso(),
                              rc=None, timed_out=False, dt_s=None)
                ev['attempt'] = attempts[job['key']]
                append_jsonl(events, ev)
                counts['completed'] += 1
                oc = ev.get('outcome', 'UNKNOWN')
                counts['outcomes'][oc] = counts['outcomes'].get(oc, 0) + 1
                if ev.get('feasible'):
                    counts['feasible'] += 1
                if ev.get('timed_out'):
                    counts['timeouts'] += 1
                if ev.get('outcome') == 'MISSING_SUMMARY' and attempts[job['key']] < 2:
                    out = ROOT / job['out_dir']
                    if out.exists():
                        faildir = logdir / 'failed_attempts'
                        faildir.mkdir(exist_ok=True)
                        dest = faildir / (job['key'] + '_' + str(int(t0)))
                        if not dest.exists():
                            out.rename(dest)
                    pending.append(job)
                    counts['retries'] += 1
                elif ev.get('outcome') == 'MISSING_SUMMARY':
                    counts['missing'] += 1
                state.update(completed_new=counts['completed'], feasible_new=counts['feasible'],
                             outcomes=dict(counts['outcomes']), retries=counts['retries'],
                             last_event_at=now_iso(), elapsed_s=round(time.time() - t0, 1),
                             pending_left=len(pending), inflight=len(inflight))
                write_state(statepath, state)
                print('done', counts['completed'], '/', len(pending) + counts['completed'],
                      job['key'], 'rc', ev.get('rc'), 'dt', ev.get('dt_s'), 'outcome', oc,
                      'feasible', ev.get('feasible'), 'elapsed', round(time.time() - t0, 1), flush=True)
    finally:
        ex.shutdown(wait=True, cancel_futures=True)

    wall = round(time.time() - t0, 1)
    mem_sorted = sorted(mem_samples)
    state.update(finished_at=now_iso(), wall_s=wall, stop_reason=stop_reason,
                 completed_new=counts['completed'], feasible_new=counts['feasible'],
                 outcomes=dict(counts['outcomes']), retries=counts['retries'],
                 timeouts=counts['timeouts'], missing=counts['missing'],
                 memory_min_mb=min(mem_samples), memory_max_mb=max(mem_samples),
                 memory_median_mb=round(mem_sorted[len(mem_sorted)//2], 1),
                 memory_samples=len(mem_samples), pending_left=len(pending),
                 inflight_left=len(inflight))
    write_state(statepath, state)
    append_jsonl(memlog, dict(ts=now_iso(), phase='end', avail_mb=mem_info()['avail_mb'],
                              total_mb=mem_info()['total_mb'], running=0,
                              effective_workers=0, completed=counts['completed']))
    print('END', a.batch, tag, 'wall_s', wall, 'completed', counts['completed'],
          'feasible', counts['feasible'], 'outcomes', counts['outcomes'],
          'stop', stop_reason, 'pending_left', len(pending), flush=True)
    if stop_reason != 'complete':
        raise SystemExit(3)


if __name__ == '__main__':
    main()
