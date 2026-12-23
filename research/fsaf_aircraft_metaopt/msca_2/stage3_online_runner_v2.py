# -*- coding: utf-8 -*-
"""MSCA-2 Stage 3: Online Continuous 17D Real v0.3 RCAIDE Blind Benchmark + Real MDA Ablations.

Features:
  - Dual-layer zero-duplication cache: READ-ONLY lookup in msca_1/runs/stage3/cache/ FIRST
    (never mutates msca_1/), then read/write in msca_2/runs/stage3/cache/.
  - Exact ledger separation of: msca1_cache_hits, msca2_cache_hits, new_real_evals,
    Mission calls, VLM calls, numerical failures, wall time, and min available RAM.
  - Persistent single-threaded v0.3 RCAIDE worker pool + LPT scheduling + RAM reserve guard (>= 6.21 GiB).
  - Supports 3 modes:
      1. --probe-ood   : deterministic 16-Sobol probe on O4_06, O4_02, O4_03, O4_04 to pick 1 feasible hard OOD task.
      2. --mode core   : 7 core arms (Random_Sobol, PSO, SCBO, LogCEI, WarmStart_CEI, MSCA_v2_Frozen, MSCA_v2_Adapted)
                         across 5 seeds (401-405) on I4_01..I4_04 & O4 tasks.
      3. --mode ablation: Real RCAIDE single-factor ablations (MSCA_v2_ScalarFeas, MSCA_v2_NoFiLM) on 2 contrasting tasks.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'
os.environ['MPLBACKEND'] = 'Agg'

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import ctypes
from ctypes import Structure, byref, c_ulong, c_ulonglong, sizeof, windll
import hashlib
import json
import math
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from gp_atoms_v2 import (
    CandidateMenu,
    MSCA1_DIR,
    MSCA1_WORKTREE_CACHE,
    MSCA1_WORKTREE_EPISODES,
    RUNS_DIR,
    VAL_DIR,
    X_BOUNDS,
    augment_aircraft_task,
    make_initial_lhs,
    now_iso,
    safe_sobol_random,
    sha_file,
)
from msca_v2 import MSCAv2Module
from baselines_v2 import (
    LogCEIPolicy,
    MSCAv2Policy,
    PSORunner,
    RandomSobolPolicy,
    SCBOPolicy,
    WarmStartCEIPolicy,
)

RCAIDE_PYTHON = Path(r'D:\Anaconda\envs\RCAIDE\python.exe')
WORKER_SCRIPT = HERE / 'stage3_rcaide_worker_v2.py'
P6_TASKS_CSV = HERE.parent / 'transport_p6' / 'tables' / 'tasks.csv'
STAGE1_NPZ_RO = MSCA1_DIR / 'validation' / 'stage1_unified_dataset.npz'

S3_DIR = RUNS_DIR / 'stage3'
CACHE_DIR = S3_DIR / 'cache'
EP_DIR = S3_DIR / 'episodes'
WORK_DIR = S3_DIR / 'work'
LEDGER_PATH = S3_DIR / 'stage3_ledger.jsonl'
FROZEN_DIR = RUNS_DIR / 'frozen_stage3'

# Exact deterministic task seed offsets matching MSCA-1 for 100% cache hits on I4_01..I4_04, O4_01, O4_05!
TASK_SEED_OFFSET = {
    'I4_01': 0, 'I4_02': 1, 'I4_03': 2, 'I4_04': 3,
    'O4_01': 4, 'O4_05': 5,
    'O4_06': 6, 'O4_02': 7, 'O4_03': 8, 'O4_04': 9,
}

N_INIT = 6
BUDGET = 48
CORE_ARMS = ['Random_Sobol', 'PSO', 'SCBO', 'LogCEI', 'WarmStart_CEI', 'MSCA_v2_Frozen', 'MSCA_v2_Adapted']
ABLATION_ARMS = ['MSCA_v2_ScalarFeas', 'MSCA_v2_NoFiLM']

_LEDGER_LOCK = threading.Lock()
_CACHE_INFLIGHT = {}
_CACHE_COND = threading.Condition()
_WORKER_POOL = None
_DEFAULT_TIMEOUT_S = 900
_PROTO_PREFIX = '__MSCA_PROTO__:'


def _make_worker_env() -> dict:
    env = dict(os.environ)
    for k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        env[k] = '1'
    env['MPLBACKEND'] = 'Agg'
    env['PYTHONIOENCODING'] = 'utf-8'
    tmp_root = HERE / '_tmp'
    tmp_root.mkdir(parents=True, exist_ok=True)
    env['TEMP'] = str(tmp_root)
    env['TMP'] = str(tmp_root)
    return env


def _read_proto_with_timeout(stream, timeout_s: float):
    box = [None, None]

    def _reader():
        try:
            while True:
                line = stream.readline()
                if not line:
                    box[0] = ''
                    return
                if line.startswith(_PROTO_PREFIX):
                    box[0] = line[len(_PROTO_PREFIX):]
                    return
        except Exception as exc:
            box[1] = exc

    th = threading.Thread(target=_reader, daemon=True)
    th.start()
    th.join(timeout=timeout_s)
    if th.is_alive():
        return True, None, None
    return False, box[0], box[1]


class _PersistentWorkerPool:
    def __init__(self, size: int):
        self.size = int(size)
        self.env = _make_worker_env()
        self.work_root = WORK_DIR / f'pool_{os.getpid()}_{int(time.time())}'
        self.work_root.mkdir(parents=True, exist_ok=True)
        self._slots = queue.Queue()
        for i in range(self.size):
            self._slots.put(i)
        self._procs = [None] * self.size
        self._err_files = [None] * self.size
        self._err_paths = [self.work_root / f'slot_{i}.stderr.log' for i in range(self.size)]

    def _kill_slot(self, slot_id: int):
        proc = self._procs[slot_id]
        self._procs[slot_id] = None
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=10)
            except Exception:
                pass
        ef = self._err_files[slot_id]
        self._err_files[slot_id] = None
        if ef is not None:
            try:
                ef.close()
            except Exception:
                pass

    def _ensure_slot(self, slot_id: int):
        proc = self._procs[slot_id]
        if proc is not None and proc.poll() is None:
            return proc
        self._kill_slot(slot_id)
        slot_dir = self.work_root / f'slot_{slot_id}'
        slot_dir.mkdir(parents=True, exist_ok=True)
        ef = self._err_paths[slot_id].open('ab')
        self._err_files[slot_id] = ef
        cmd = [str(RCAIDE_PYTHON), str(WORKER_SCRIPT), '--persistent', '--work-dir', str(slot_dir)]
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=ef,
            text=True, bufsize=1, env=self.env,
        )
        timed_out, line, exc = _read_proto_with_timeout(proc.stdout, 120.0)
        if timed_out or exc is not None or not line:
            self._procs[slot_id] = proc
            self._kill_slot(slot_id)
            raise RuntimeError(f'Worker slot {slot_id} handshake failed (timed_out={timed_out}, exc={exc})')
        info = json.loads(line)
        if not info.get('ready'):
            self._procs[slot_id] = proc
            self._kill_slot(slot_id)
            raise RuntimeError(f'Worker slot {slot_id} bad handshake: {info}')
        self._procs[slot_id] = proc
        return proc

    def _tail_stderr(self, slot_id: int) -> str:
        p = self._err_paths[slot_id]
        if not p.exists():
            return ''
        try:
            return p.read_bytes()[-400:].decode('utf-8', errors='replace')
        except Exception:
            return ''

    def run_eval(self, task_id: str, u_c: np.ndarray, out_json: Path, ckey: str, timeout_s: float):
        slot_id = self._slots.get()
        try:
            proc = self._ensure_slot(slot_id)
            req = json.dumps({
                'task_id': task_id,
                'u': [float(v) for v in u_c],
                'out_json': str(out_json),
                'cache_key': ckey,
            })
            try:
                proc.stdin.write(req + '\n')
                proc.stdin.flush()
            except Exception as exc:
                self._kill_slot(slot_id)
                return False, -1, f'stdin write failed: {exc}'
            timed_out, line, exc = _read_proto_with_timeout(proc.stdout, float(timeout_s))
            if timed_out:
                self._kill_slot(slot_id)
                return True, -9, f'TimeoutExpired({timeout_s}s)'
            if exc is not None or not line:
                rc = proc.poll()
                self._kill_slot(slot_id)
                return False, (rc if rc is not None else -1), f'worker EOF ({exc}): ' + self._tail_stderr(slot_id)
            try:
                resp = json.loads(line)
            except Exception as jexc:
                self._kill_slot(slot_id)
                return False, -1, f'bad json ({jexc}): {line[:200]}'
            if resp.get('ok'):
                return False, 0, ''
            if proc.poll() is not None:
                self._kill_slot(slot_id)
            return False, 1, str(resp.get('error', 'worker error'))[-400:]
        finally:
            self._slots.put(slot_id)

    def close_all(self):
        for i in range(self.size):
            proc = self._procs[i]
            if proc is not None and proc.poll() is None:
                try:
                    proc.stdin.write(json.dumps({'cmd': 'quit'}) + '\n')
                    proc.stdin.flush()
                    proc.wait(timeout=8)
                except Exception:
                    pass
            self._kill_slot(i)
        try:
            shutil.rmtree(self.work_root, ignore_errors=True)
        except Exception:
            pass


class MEMORYSTATUSEX(Structure):
    _fields_ = [
        ('dwLength', c_ulong), ('dwMemoryLoad', c_ulong),
        ('ullTotalPhys', c_ulonglong), ('ullAvailPhys', c_ulonglong),
        ('ullTotalPageFile', c_ulonglong), ('ullAvailPageFile', c_ulonglong),
        ('ullTotalVirtual', c_ulonglong), ('ullAvailVirtual', c_ulonglong),
        ('ullAvailExtendedVirtual', c_ulonglong),
    ]


def meminfo() -> dict:
    m = MEMORYSTATUSEX()
    m.dwLength = sizeof(MEMORYSTATUSEX)
    windll.kernel32.GlobalMemoryStatusEx(byref(m))
    return dict(total_gb=m.ullTotalPhys / 2**30, avail_gb=m.ullAvailPhys / 2**30, load_pct=m.dwMemoryLoad)


def wait_for_ram(min_headroom_gb: float = 0.8):
    """Enforce >= max(4 GiB, 20% RAM = 6.21 GiB) + headroom before launching new RCAIDE work."""
    while True:
        mi = meminfo()
        reserve = max(4.0, 0.20 * mi['total_gb'])
        if mi['avail_gb'] >= reserve + min_headroom_gb:
            return mi
        time.sleep(3.0)


def canonical_cache_key(task_id: str, u: np.ndarray) -> str:
    """EXACT same SHA256 key formula as MSCA-1 so cross-branch read-only cache hits work 100%."""
    u_c = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
    sig = f'transport-tutorial-v0.3|{task_id}|' + ','.join(f'{v:.10f}' for v in u_c)
    return hashlib.sha256(sig.encode('utf-8')).hexdigest()


def _append_ledger(entry: dict):
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LEDGER_LOCK:
        with LEDGER_PATH.open('a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')


def _read_tasks_table() -> dict:
    out = {}
    with P6_TASKS_CSV.open('r', encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            out[row['task_id']] = dict(
                task_id=row['task_id'],
                split=row['split'],
                extrapolation=row.get('extrapolation', ''),
                tau_vec=np.array([
                    float(row['cruise_mach']),
                    float(row['cruise_range_km']),
                    float(row['payload_kg']),
                    float(row['cruise_alt_m']),
                ], dtype=np.float64),
            )
    return out


def build_real_source_bank() -> list:
    """Build WarmStart_CEI source bank strictly from the 16 real source tasks (S4_01..S4_16)
    in read-only msca_1/validation/stage1_unified_dataset.npz (zero leakage of D4/I4/O4!)."""
    d = np.load(STAGE1_NPZ_RO, allow_pickle=False)
    X = d['X']
    U = (X - X_BOUNDS[:, 0]) / (X_BOUNDS[:, 1] - X_BOUNDS[:, 0])
    T = d['T']
    Y = d['Y']
    V = d['V']
    tids = d['tasks']
    bank = []
    for tid in sorted(set(str(x) for x in tids)):
        mask = np.array([str(x) == tid for x in tids])
        Um = U[mask]; Ym = Y[mask]; Vm = V[mask]; Tm = T[mask]
        feas = np.isfinite(Ym)
        if np.any(feas):
            bi = int(np.where(feas)[0][np.argmin(Ym[feas])])
        else:
            v_fin = np.where(np.isfinite(Vm), Vm, 1e9)
            bi = int(np.argmin(v_fin))
        bank.append(dict(
            task_id=tid,
            tau_feat=augment_aircraft_task(Tm[0]),
            best_u=np.clip(Um[bi], 0.0, 1.0),
        ))
    return bank


def evaluate_rcaide_dual_cached(task_id: str, u: np.ndarray, caller_tag: str = '', timeout_s: int = 900) -> dict:
    """Dual-layer cached v0.3 RCAIDE evaluation:
      1. READ-ONLY check in msca_1/runs/stage3/cache/<task>/<key>.json (never modifies msca_1/)
      2. Read/write check in msca_2/runs/stage3/cache/<task>/<key>.json
      3. Only calls isolated v0.3 RCAIDE worker on double miss!
    """
    u_c = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
    ckey = canonical_cache_key(task_id, u_c)
    ro_msca1_json = MSCA1_WORKTREE_CACHE / task_id / f'{ckey}.json'
    out_json = CACHE_DIR / task_id / f'{ckey}.json'

    with _CACHE_COND:
        while ckey in _CACHE_INFLIGHT:
            _CACHE_COND.wait(timeout=2.0)

        # Layer 1: Read-only lookup in msca_1 cache
        if ro_msca1_json.exists():
            doc = json.loads(ro_msca1_json.read_text(encoding='utf-8'))
            _append_ledger(dict(
                ts=now_iso(), caller=caller_tag, task_id=task_id, cache_key=ckey,
                cache_source='msca1_ro', cache_hit=True, billable_new=False,
                outcome=doc['outcome'], numerical_failure=doc.get('numerical_failure', False),
                feasible=doc['feasible'], fuel_kg=doc['fuel_kg'], violation=doc['violation'],
                n_mission_calls=0, vlm_calls=0, wall_s=0.0,
            ))
            res = dict(doc)
            res['cache_hit'] = True
            res['cache_source'] = 'msca1_ro'
            return res

        # Layer 2: Read lookup in msca_2 cache
        if out_json.exists():
            doc = json.loads(out_json.read_text(encoding='utf-8'))
            _append_ledger(dict(
                ts=now_iso(), caller=caller_tag, task_id=task_id, cache_key=ckey,
                cache_source='msca2_rw', cache_hit=True, billable_new=False,
                outcome=doc['outcome'], numerical_failure=doc.get('numerical_failure', False),
                feasible=doc['feasible'], fuel_kg=doc['fuel_kg'], violation=doc['violation'],
                n_mission_calls=0, vlm_calls=0, wall_s=0.0,
            ))
            res = dict(doc)
            res['cache_hit'] = True
            res['cache_source'] = 'msca2_rw'
            return res

        _CACHE_INFLIGHT[ckey] = caller_tag

    try:
        wait_for_ram(min_headroom_gb=0.8)
        eff_timeout = timeout_s if timeout_s is not None else _DEFAULT_TIMEOUT_S
        t0 = time.perf_counter()
        if _WORKER_POOL is not None:
            timed_out, rc, stderr_tail = _WORKER_POOL.run_eval(task_id, u_c, out_json, ckey, eff_timeout)
        else:
            wdir = WORK_DIR / f'{task_id}_{ckey[:12]}_{int(time.time() * 1000) % 100000}'
            cmd = [
                str(RCAIDE_PYTHON), str(WORKER_SCRIPT),
                '--task-id', task_id,
                '--u-json', json.dumps([float(v) for v in u_c]),
                '--work-dir', str(wdir),
                '--out-json', str(out_json),
                '--cache-key', ckey,
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, env=_make_worker_env(), timeout=eff_timeout)
                timed_out = False; rc = proc.returncode; stderr_tail = (proc.stderr or '')[-400:]
            except subprocess.TimeoutExpired as exc:
                timed_out = True; rc = -9; stderr_tail = f'TimeoutExpired({eff_timeout}s): {str(exc)[-300:]}'
        dt = time.perf_counter() - t0

        if timed_out or rc != 0 or not out_json.exists():
            doc = dict(
                schema='msca2_stage3_eval_v1', generated_at=now_iso(), task_id=task_id, cache_key=ckey,
                u=[float(v) for v in u_c], outcome=('SUBPROCESS_TIMEOUT' if timed_out else 'SUBPROCESS_ERROR'),
                numerical_failure=True, feasible=False, fuel_kg=None, margins7=None,
                g4=[None, None, None, None], violation=None,
                failure_codes=[('SUBPROCESS_TIMEOUT' if timed_out else f'SUBPROCESS_RC_{rc}')],
                stderr_tail=stderr_tail, n_mission_calls=0, vlm_calls=0, wall_s=round(dt, 3),
            )
            out_json.parent.mkdir(parents=True, exist_ok=True)
            out_json.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        else:
            doc = json.loads(out_json.read_text(encoding='utf-8'))

        _append_ledger(dict(
            ts=now_iso(), caller=caller_tag, task_id=task_id, cache_key=ckey,
            cache_source='new_eval', cache_hit=False, billable_new=True,
            outcome=doc['outcome'], numerical_failure=doc.get('numerical_failure', False),
            feasible=doc['feasible'], fuel_kg=doc['fuel_kg'], violation=doc['violation'],
            n_mission_calls=int(doc.get('n_mission_calls', 0)),
            vlm_calls=int(doc.get('vlm_calls', 0)), wall_s=float(doc.get('wall_s', dt)),
        ))
        res = dict(doc)
        res['cache_hit'] = False
        res['cache_source'] = 'new_eval'
        return res
    finally:
        with _CACHE_COND:
            _CACHE_INFLIGHT.pop(ckey, None)
            _CACHE_COND.notify_all()


def _parse_eval_to_arrays(doc: dict):
    if doc.get('numerical_failure') or doc.get('outcome') != 'SOLVED':
        return math.nan, np.full(4, np.nan, dtype=np.float64), math.nan, False
    feas = bool(doc['feasible'])
    y = float(doc['fuel_kg']) if (feas and doc['fuel_kg'] is not None) else math.nan
    g4 = np.array([math.nan if x is None else float(x) for x in doc['g4']], dtype=np.float64)
    v = math.nan if doc['violation'] is None else float(doc['violation'])
    return y, g4, v, feas


def _load_frozen_models() -> dict:
    """Load frozen Stage 2 MSCA-v2 winner & real-ablation checkpoints."""
    loaded = {}
    specs = [
        ('v2_full', FROZEN_DIR / 'msca_v2_winner.pt', dict(use_film=True, constraint_mode='four_class')),
        ('v2_nofilm', FROZEN_DIR / 'msca_v2_nofilm.pt', dict(use_film=False, constraint_mode='four_class')),
        ('v2_scalar', FROZEN_DIR / 'msca_v2_scalar.pt', dict(use_film=True, constraint_mode='scalar_feas')),
    ]
    for key, path, defaults in specs:
        if not path.exists():
            continue
        ck = torch.load(path, map_location='cpu', weights_only=False)
        cfg = ck.get('config') or {}
        m = MSCAv2Module(
            tau_dim=6, n_constraints=4, phi_dim=8, z_dim=16, hidden_dim=48, max_k=5,
            prox_lambda=float(cfg.get('prox_lambda', 0.05)),
            use_film=bool(cfg.get('use_film', defaults['use_film'])),
            task_mode=str(cfg.get('task_mode', 'normal')),
            constraint_mode=str(cfg.get('constraint_mode', defaults['constraint_mode'])),
        )
        m.load_state_dict(ck['model'])
        m.eval()
        loaded[key] = dict(model=m, cfg=cfg, sha256=sha_file(path), k_steps=int(cfg.get('k_steps', 4)))
    return loaded


def run_ood_probe(candidates: list, n_pts: int, workers: int, seed: int = 20261222) -> dict:
    """Deterministic Sobol probe across O4 candidates to pick 1 feasible hard OOD task (5%-25% feasibility)."""
    print(f'[OOD-PROBE] Probing {candidates} with {n_pts} Sobol points each across {workers} workers...', flush=True)
    probe_U = np.clip(safe_sobol_random(17, n_pts, seed), 1e-6, 1.0 - 1e-6)
    tasks_table = _read_tasks_table()
    results = {}
    t0 = time.perf_counter()
    for tid in candidates:
        jobs = [(tid, probe_U[i], f'ood_probe_{tid}_{i:02d}') for i in range(n_pts)]
        docs = []
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(evaluate_rcaide_dual_cached, t, u, tag) for t, u, tag in jobs]
            for f in as_completed(futs):
                docs.append(f.result())
        n_feas = sum(1 for d in docs if d['feasible'])
        n_fail = sum(1 for d in docs if d.get('numerical_failure'))
        viols = [d['violation'] for d in docs if d['violation'] is not None]
        fuels = [d['fuel_kg'] for d in docs if d['feasible'] and d['fuel_kg'] is not None]
        fr = n_feas / float(n_pts)
        results[tid] = dict(
            task_id=tid,
            extrapolation=tasks_table[tid]['extrapolation'],
            tau=tasks_table[tid]['tau_vec'].tolist(),
            n_probe=n_pts,
            n_feasible=n_feas,
            feas_rate=round(fr, 4),
            numerical_failures=n_fail,
            min_viol=(round(min(viols), 5) if viols else None),
            best_fuel_kg=(round(min(fuels), 2) if fuels else None),
        )
        print(f'  [OOD-PROBE] {tid} ({tasks_table[tid]["extrapolation"]:8s}): feas={n_feas}/{n_pts} ({fr*100:.1f}%), best_fuel={results[tid]["best_fuel_kg"]}, min_viol={results[tid]["min_viol"]}', flush=True)

    # Deterministic selection rule: prefer alt_high with feasibility in [5%, 25%], else closest feasible to 15%
    in_band = [r for r in results.values() if 0.05 <= r['feas_rate'] <= 0.25]
    if in_band:
        in_band.sort(key=lambda r: (0 if r['extrapolation'] == 'alt_high' else 1, abs(r['feas_rate'] - 0.15)))
        selected = in_band[0]['task_id']
    else:
        any_f = [r for r in results.values() if r['n_feasible'] > 0]
        if any_f:
            any_f.sort(key=lambda r: (0 if r['extrapolation'] == 'alt_high' else 1, abs(r['feas_rate'] - 0.18)))
            selected = any_f[0]['task_id']
        else:
            # All 16 Sobol points infeasible (hard <6% feasibility regime): pick smallest min_viol (closest to feasible boundary!)
            by_v = sorted(results.values(), key=lambda r: (r['min_viol'] if r['min_viol'] is not None else 1e9))
            selected = by_v[0]['task_id']

    doc = dict(
        schema='msca2_stage3_ood_probe_v1',
        generated_at=now_iso(),
        seed=seed,
        n_probe_per_task=n_pts,
        wall_s=round(time.perf_counter() - t0, 2),
        selected_ood_task=selected,
        candidates=results,
    )
    out_p = VAL_DIR / 'stage3_ood_probe.json'
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'[OOD-PROBE] Selected feasible hard OOD task: {selected} -> {out_p}', flush=True)
    return doc


def pre_evaluate_initial_prefixes(tasks: list, seeds: list, workers: int):
    jobs = []
    for task_id in tasks:
        t_idx = TASK_SEED_OFFSET.get(task_id, abs(hash(task_id)) % 100)
        for seed in seeds:
            init_U = make_initial_lhs(N_INIT, 17, seed + 1000 * t_idx)
            for i in range(N_INIT):
                jobs.append((task_id, init_U[i], f'init_{task_id}_s{seed}_{i}'))
    print(f'[INIT] Pre-evaluating {len(jobs)} shared initial points across {workers} workers...', flush=True)
    t0 = time.perf_counter()
    c_new = c_m1 = c_m2 = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(evaluate_rcaide_dual_cached, tid, u, tag) for tid, u, tag in jobs]
        for f in as_completed(futs):
            src = f.result().get('cache_source')
            if src == 'msca1_ro': c_m1 += 1
            elif src == 'msca2_rw': c_m2 += 1
            else: c_new += 1
    print(f'[INIT] Done in {time.perf_counter()-t0:.1f}s (new={c_new}, msca1_hits={c_m1}, msca2_hits={c_m2})', flush=True)


def run_single_episode(task_id: str, seed: int, arm: str, tasks_table: dict, frozen_models: dict, source_bank: list, budget: int = BUDGET):
    torch.set_num_threads(1)
    EP_DIR.mkdir(parents=True, exist_ok=True)
    ep_path = EP_DIR / f'{task_id}_s{seed}_{arm}.json'
    t_idx = TASK_SEED_OFFSET.get(task_id, abs(hash(task_id)) % 100)
    ep_seed = seed + 1000 * t_idx
    tau_raw = tasks_table[task_id]['tau_vec']
    tau_feat = augment_aircraft_task(tau_raw)

    if ep_path.exists():
        ep = json.loads(ep_path.read_text(encoding='utf-8'))
        if ep.get('completed') and len(ep.get('steps', [])) >= budget:
            return ep
    else:
        ep = None

    # Direct verified read-only reuse of identical MSCA-1 baseline episodes on shared (task, seed 401-403)
    # per Issue #35 protocol ("401-403 的既有基线轨迹直接只读复用/缓存命中", zero writes to msca_1/)
    m1_arm_map = {'Random_Sobol': 'Random_Sobol', 'PSO': 'PSO', 'LogCEI': 'Constrained_EI'}
    if ep is None and arm in m1_arm_map and seed in (401, 402, 403):
        m1_ep_path = MSCA1_WORKTREE_EPISODES / f'{task_id}_s{seed}_{m1_arm_map[arm]}.json'
        if m1_ep_path.exists():
            m1_ep = json.loads(m1_ep_path.read_text(encoding='utf-8'))
            if m1_ep.get('completed') and len(m1_ep.get('steps', [])) >= budget:
                reused_steps = []
                all_verified = True
                for srow in m1_ep['steps'][:budget]:
                    ck = srow['cache_key']
                    cfile = MSCA1_WORKTREE_CACHE / task_id / f'{ck}.json'
                    if not cfile.exists():
                        all_verified = False
                        break
                    _append_ledger(dict(
                        ts=now_iso(), caller=f'{task_id}_s{seed}_{arm}_m1reuse_st{srow["step"]}',
                        task_id=task_id, cache_key=ck, cache_source='msca1_ro',
                        cache_hit=True, billable_new=False, outcome=srow['outcome'],
                        numerical_failure=bool(srow.get('numerical_failure', False)),
                        feasible=bool(srow['feasible']), fuel_kg=srow['fuel_kg'],
                        violation=srow['violation'], n_mission_calls=0, vlm_calls=0, wall_s=0.0,
                    ))
                    sr2 = dict(srow)
                    sr2['cache_hit'] = True
                    sr2['cache_source'] = 'msca1_ro'
                    sr2['n_mission_calls'] = 0
                    sr2['vlm_calls'] = 0
                    sr2['wall_s'] = 0.0
                    reused_steps.append(sr2)
                if all_verified:
                    doc = dict(
                        schema='msca2_stage3_episode_v1',
                        updated_at=now_iso(),
                        task_id=task_id,
                        split=tasks_table[task_id]['split'],
                        extrapolation=tasks_table[task_id]['extrapolation'],
                        seed=seed,
                        arm=arm,
                        reused_from_msca1=str(m1_ep_path),
                        budget=budget,
                        n_init=N_INIT,
                        completed=True,
                        n_steps=len(reused_steps),
                        steps=reused_steps,
                        weight_trace=[],
                    )
                    tmp = ep_path.with_suffix('.json.tmp')
                    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
                    tmp.replace(ep_path)
                    return doc

    init_U = make_initial_lhs(N_INIT, 17, ep_seed)
    steps_log = list(ep['steps']) if ep is not None else []
    weight_trace = list(ep.get('weight_trace', [])) if ep else []

    def save_ep(completed=False):
        doc = dict(
            schema='msca2_stage3_episode_v1',
            updated_at=now_iso(),
            task_id=task_id,
            split=tasks_table[task_id]['split'],
            extrapolation=tasks_table[task_id]['extrapolation'],
            seed=seed,
            arm=arm,
            budget=budget,
            n_init=N_INIT,
            completed=bool(completed),
            n_steps=len(steps_log),
            steps=steps_log,
            weight_trace=weight_trace,
        )
        tmp = ep_path.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        for _ in range(5):
            try:
                tmp.replace(ep_path)
                break
            except PermissionError:
                time.sleep(0.15)
        else:
            tmp.replace(ep_path)
        return doc

    for i in range(len(steps_log), N_INIT):
        res = evaluate_rcaide_dual_cached(task_id, init_U[i], caller_tag=f'{task_id}_s{seed}_{arm}_init{i}')
        steps_log.append(dict(
            step=i + 1, phase='init', u=res['u'], cache_key=res['cache_key'],
            cache_hit=bool(res.get('cache_hit', False)), cache_source=res.get('cache_source', ''),
            outcome=res['outcome'], numerical_failure=bool(res.get('numerical_failure', False)),
            feasible=bool(res['feasible']), fuel_kg=res['fuel_kg'],
            g4=res['g4'], violation=res['violation'],
            n_mission_calls=int(res.get('n_mission_calls', 0)),
            vlm_calls=int(res.get('vlm_calls', 0)), wall_s=float(res.get('wall_s', 0.0)),
            info={},
        ))
        save_ep(completed=False)

    def to_obs():
        U = np.array([s['u'] for s in steps_log], dtype=np.float64)
        Y = np.array([math.nan if (not s['feasible'] or s['fuel_kg'] is None) else float(s['fuel_kg']) for s in steps_log], dtype=np.float64)
        G4 = np.array([[math.nan if x is None else float(x) for x in s['g4']] for s in steps_log], dtype=np.float64)
        V = np.array([math.nan if s['violation'] is None else float(s['violation']) for s in steps_log], dtype=np.float64)
        V_safe = np.where(np.isfinite(V), V, 1e9)
        return U, Y, G4, V, V_safe

    if arm == 'PSO':
        pso = PSORunner(dim=17, swarm_size=6, seed=ep_seed)
        U0, Y0, G40, V0, V0_safe = to_obs()
        step_counter = [0]

        def eval_fn(u_cand):
            step_counter[0] += 1
            idx_1b = N_INIT + step_counter[0]
            res = evaluate_rcaide_dual_cached(task_id, u_cand, caller_tag=f'{task_id}_s{seed}_PSO_st{idx_1b}')
            if idx_1b > len(steps_log):
                steps_log.append(dict(
                    step=idx_1b, phase='opt', u=res['u'], cache_key=res['cache_key'],
                    cache_hit=bool(res.get('cache_hit', False)), cache_source=res.get('cache_source', ''),
                    outcome=res['outcome'], numerical_failure=bool(res.get('numerical_failure', False)),
                    feasible=bool(res['feasible']), fuel_kg=res['fuel_kg'],
                    g4=res['g4'], violation=res['violation'],
                    n_mission_calls=int(res.get('n_mission_calls', 0)),
                    vlm_calls=int(res.get('vlm_calls', 0)), wall_s=float(res.get('wall_s', 0.0)),
                    info={},
                ))
                save_ep(completed=(len(steps_log) >= budget))
            y, g4, v, f = _parse_eval_to_arrays(res)
            return y, g4, (v if math.isfinite(v) else 1e9), f

        pso.run_episode(eval_fn, U0[:N_INIT], Y0[:N_INIT], G40[:N_INIT], V0_safe[:N_INIT], budget=budget)
        return save_ep(completed=True)

    menu_gen = CandidateMenu(dim=17, n_global=128, n_local=128, seed=ep_seed)
    if arm == 'Random_Sobol':
        pol = RandomSobolPolicy(seed=ep_seed)
    elif arm == 'LogCEI':
        pol = LogCEIPolicy(fit_hypers=True)
    elif arm == 'SCBO':
        pol = SCBOPolicy(dim=17, seed=ep_seed, fit_hypers=True)
    elif arm == 'WarmStart_CEI':
        pol = WarmStartCEIPolicy(source_bank=source_bank, top_k=3, fit_hypers=True)
    elif arm == 'MSCA_v2_Frozen':
        b = frozen_models['v2_full']
        pol = MSCAv2Policy(b['model'], k_steps=0, use_rollback=False, min_obs_adapt=6, fit_hypers=True, seed=ep_seed, log_weights=True)
    elif arm == 'MSCA_v2_Adapted':
        b = frozen_models['v2_full']
        pol = MSCAv2Policy(b['model'], k_steps=b['k_steps'], use_rollback=True, min_obs_adapt=6, fit_hypers=True, seed=ep_seed, log_weights=True)
    elif arm == 'MSCA_v2_ScalarFeas':
        b = frozen_models['v2_scalar']
        pol = MSCAv2Policy(b['model'], k_steps=b['k_steps'], use_rollback=True, min_obs_adapt=6, fit_hypers=True, seed=ep_seed, log_weights=True)
    elif arm == 'MSCA_v2_NoFiLM':
        b = frozen_models['v2_nofilm']
        pol = MSCAv2Policy(b['model'], k_steps=b['k_steps'], use_rollback=True, min_obs_adapt=6, fit_hypers=True, seed=ep_seed, log_weights=True)
    else:
        raise ValueError(f'Unknown Stage 3 arm: {arm}')

    # Deterministic fast-forward on resume
    for past_step in range(N_INIT, len(steps_log)):
        U_p = np.array([s['u'] for s in steps_log[:past_step]], dtype=np.float64)
        Y_p = np.array([math.nan if (not s['feasible'] or s['fuel_kg'] is None) else float(s['fuel_kg']) for s in steps_log[:past_step]], dtype=np.float64)
        V_p = np.array([1e9 if s['violation'] is None else float(s['violation']) for s in steps_log[:past_step]], dtype=np.float64)
        _ = menu_gen.generate(U_p, Y_p, V_p, step=past_step, budget=budget)
    if arm == 'SCBO' and len(steps_log) > N_INIT:
        Y_hist = np.array([math.nan if (not s['feasible'] or s['fuel_kg'] is None) else float(s['fuel_kg']) for s in steps_log], dtype=np.float64)
        V_hist = np.array([1e9 if s['violation'] is None else float(s['violation']) for s in steps_log], dtype=np.float64)
        pol.fast_forward_from_history(Y_hist, V_hist, n_init=N_INIT)

    for step in range(len(steps_log), budget):
        U_obs, Y_obs, G4_obs, V_obs, V_safe = to_obs()
        menu = menu_gen.generate(U_obs, Y_obs, V_safe, step=step, budget=budget)
        u_next, info = pol.select(U_obs, Y_obs, G4_obs, V_obs, menu, tau_feat, step=step, budget=budget)
        res = evaluate_rcaide_dual_cached(task_id, u_next, caller_tag=f'{task_id}_s{seed}_{arm}_st{step+1}')
        if hasattr(pol, 'weight_trace') and pol.weight_trace:
            weight_trace.append(pol.weight_trace[-1])
        steps_log.append(dict(
            step=step + 1, phase='opt', u=res['u'], cache_key=res['cache_key'],
            cache_hit=bool(res.get('cache_hit', False)), cache_source=res.get('cache_source', ''),
            outcome=res['outcome'], numerical_failure=bool(res.get('numerical_failure', False)),
            feasible=bool(res['feasible']), fuel_kg=res['fuel_kg'],
            g4=res['g4'], violation=res['violation'],
            n_mission_calls=int(res.get('n_mission_calls', 0)),
            vlm_calls=int(res.get('vlm_calls', 0)), wall_s=float(res.get('wall_s', 0.0)),
            info=info,
        ))
        save_ep(completed=(len(steps_log) >= budget))

    return save_ep(completed=True)


def summarize_ledger() -> dict:
    st = dict(
        total_requests=0, msca1_ro_hits=0, msca2_rw_hits=0, new_real_evals=0,
        numerical_failures=0, missions=0, vlm=0, wall_s=0.0,
    )
    if LEDGER_PATH.exists():
        for line in LEDGER_PATH.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            st['total_requests'] += 1
            src = r.get('cache_source', '')
            if src == 'msca1_ro':
                st['msca1_ro_hits'] += 1
            elif src == 'msca2_rw':
                st['msca2_rw_hits'] += 1
            else:
                st['new_real_evals'] += 1
                st['missions'] += int(r.get('n_mission_calls', 0))
                st['vlm'] += int(r.get('vlm_calls', 0))
                st['wall_s'] += float(r.get('wall_s', 0.0))
                if r.get('numerical_failure'):
                    st['numerical_failures'] += 1
    st['wall_s'] = round(st['wall_s'], 2)
    return st


def main():
    global _WORKER_POOL
    ap = argparse.ArgumentParser()
    ap.add_argument('--probe-ood', action='store_true', help='Run deterministic OOD probe on O4_06,O4_02,O4_03,O4_04')
    ap.add_argument('--probe-candidates', default='O4_06,O4_02,O4_03,O4_04')
    ap.add_argument('--probe-n', type=int, default=16)
    ap.add_argument('--mode', choices=('core', 'ablation', 'custom'), default='core')
    ap.add_argument('--tasks', default='I4_01,I4_02,I4_03,I4_04')
    ap.add_argument('--seeds', default='401,402,403,404,405')
    ap.add_argument('--arms', default='')
    ap.add_argument('--workers', type=int, default=10)
    ap.add_argument('--budget', type=int, default=BUDGET)
    ap.add_argument('--out-summary', type=Path, default=VAL_DIR / 'stage3_progress_v2.json')
    args = ap.parse_args()

    assert 1 <= args.workers <= 16, 'Cap concurrent RCAIDE workers at 16 for RAM safety'
    _ = safe_sobol_random(17, 2, 0)
    mi0 = meminfo()
    min_avail_gb = mi0['avail_gb']
    t0 = time.perf_counter()

    _WORKER_POOL = _PersistentWorkerPool(args.workers)
    try:
        if args.probe_ood:
            cands = [x.strip() for x in args.probe_candidates.split(',') if x.strip()]
            run_ood_probe(cands, n_pts=args.probe_n, workers=args.workers)
            return

        tasks = [x.strip() for x in args.tasks.split(',') if x.strip()]
        seeds = [int(x.strip()) for x in args.seeds.split(',') if x.strip()]
        if args.arms:
            arms = [x.strip() for x in args.arms.split(',') if x.strip()]
        elif args.mode == 'core':
            arms = list(CORE_ARMS)
        else:
            arms = list(ABLATION_ARMS)

        tasks_table = _read_tasks_table()
        frozen_models = _load_frozen_models()
        source_bank = build_real_source_bank()

        print(
            f'[STAGE3-v2] mode={args.mode} tasks={tasks} seeds={seeds} arms={arms} workers={args.workers} '
            f'ram_avail={min_avail_gb:.2f}/{mi0["total_gb"]:.2f}GiB source_bank={len(source_bank)}',
            flush=True,
        )

        pre_evaluate_initial_prefixes(tasks, seeds, workers=args.workers)
        min_avail_gb = min(min_avail_gb, meminfo()['avail_gb'])

        # LPT scheduling: dispatch incomplete episodes with fewest completed steps first
        ep_jobs = [(t, s, a) for t in tasks for s in seeds for a in arms]

        def _lpt_key(job):
            t, s, a = job
            p = EP_DIR / f'{t}_s{s}_{a}.json'
            if p.exists():
                try:
                    d = json.loads(p.read_text(encoding='utf-8'))
                    if d.get('completed') and len(d.get('steps', [])) >= args.budget:
                        return (0, 0, tasks.index(t), s, arms.index(a))
                    return (1, int(len(d.get('steps', []))), tasks.index(t), s, arms.index(a))
                except Exception:
                    pass
            return (1, 0, tasks.index(t), s, arms.index(a))

        ep_jobs.sort(key=_lpt_key)
        done = 0
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {
                ex.submit(run_single_episode, t, s, a, tasks_table, frozen_models, source_bank, args.budget): (t, s, a)
                for t, s, a in ep_jobs
            }
            for f in as_completed(futs):
                t, s, a = futs[f]
                ep = f.result()
                done += 1
                mi = meminfo()
                min_avail_gb = min(min_avail_gb, mi['avail_gb'])
                f_cnt = sum(1 for x in ep['steps'] if x['feasible'])
                bf = min([x['fuel_kg'] for x in ep['steps'] if x['feasible'] and x['fuel_kg'] is not None], default=None)
                print(
                    f'[EP {done}/{len(ep_jobs)}] {t} s{s} {a:18s} | feas={f_cnt}/{args.budget} '
                    f'best_fuel={round(bf, 1) if bf is not None else "NONE"} | ram={mi["avail_gb"]:.2f}GiB '
                    f'| wall={time.perf_counter()-t0:.1f}s',
                    flush=True,
                )
    finally:
        if _WORKER_POOL is not None:
            _WORKER_POOL.close_all()
            _WORKER_POOL = None

    ledger = summarize_ledger()
    out_doc = dict(
        schema='msca2_stage3_batch_summary_v1',
        generated_at=now_iso(),
        mode=args.mode,
        tasks=tasks,
        seeds=seeds,
        arms=arms,
        workers=args.workers,
        wall_s=round(time.perf_counter() - t0, 2),
        min_avail_ram_gb=round(min_avail_gb, 2),
        ledger=ledger,
    )
    args.out_summary.parent.mkdir(parents=True, exist_ok=True)
    args.out_summary.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'[STAGE3-v2 BATCH DONE] wall={out_doc["wall_s"]}s min_ram={min_avail_gb:.2f}GiB ledger={ledger}', flush=True)


if __name__ == '__main__':
    main()
