# -*- coding: utf-8 -*-
"""MSCA-1 Stage 3: Online Continuous 17D Real RCAIDE Benchmark on Blind Unseen Tasks
(I4_01..I4_04 in-domain + O4_01 low-Mach & O4_05 high-altitude OOD).

Protocol:
  - 6 arms strictly paired per (task, seed) on identical n_0=6 LHS initial prefix, B=48 total budget:
      1. Random_Sobol
      2. Constrained_EI
      3. TuRBO
      4. PSO
      5. MSCA_Frozen
      6. MSCA_Adapted (winning Stage 2 frozen checkpoint + LOO/holdout rollback + weight trace)
  - 3 fixed seeds per task: [401, 402, 403] (smoke mode runs I4_01 x seed 401 first).
  - Exact process-isolated v0.3 RCAIDE worker (D:\\Anaconda\\envs\\RCAIDE\\python.exe),
    cross-arm persistent disk cache (0 duplicate simulations), append-only ledger,
    per-step atomic episode checkpoints (100% crash-resumable), BLAS=1, and RAM reserve guard.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'
os.environ['MPLBACKEND'] = 'Agg'

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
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

from msca_data import VAL_DIR, normalize_task, now_iso, read_tasks_table, sha_file
from hier_gp_env import CandidateMenu, safe_sobol_random
from msca_model import MSCAModule
from baselines import (
    ConstrainedEIPolicy,
    MSCAPolicy,
    PSORunner,
    RandomPolicy,
    TuRBOPolicy,
    make_initial_lhs,
)

RCAIDE_PYTHON = Path(r'D:\Anaconda\envs\RCAIDE\python.exe')
WORKER_SCRIPT = HERE / 'stage3_rcaide_worker.py'
RUNS_DIR = HERE / 'runs' / 'stage3'
CACHE_DIR = RUNS_DIR / 'cache'
EP_DIR = RUNS_DIR / 'episodes'
WORK_DIR = RUNS_DIR / 'work'
LEDGER_PATH = RUNS_DIR / 'stage3_ledger.jsonl'
FROZEN_CKPT = HERE / 'runs' / 'frozen_stage3' / 'msca_frozen_winner.pt'
RUNTIME_CFG_PATH = HERE / 'stage3_runtime_config.json'

I4_TASKS = ['I4_01', 'I4_02', 'I4_03', 'I4_04']
O4_TASKS = ['O4_01', 'O4_05']
ALL_STAGE3_TASKS = I4_TASKS + O4_TASKS
STAGE3_SEEDS = [401, 402, 403]
N_INIT = 6
BUDGET = 48
ARMS_6 = ['Random_Sobol', 'Constrained_EI', 'TuRBO', 'PSO', 'MSCA_Frozen', 'MSCA_Adapted']

_LEDGER_LOCK = threading.Lock()
_CACHE_INFLIGHT = {}
_CACHE_COND = threading.Condition()
_WORKER_POOL = None
_DEFAULT_TIMEOUT_S = 900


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


_PROTO_PREFIX = '__MSCA_PROTO__:'


def _read_proto_with_timeout(stream, timeout_s: float):
    """Windows-safe framed protocol reader with overall deadline."""
    box = [None, None]  # [payload_str, exc]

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
        return True, None, None  # timed_out=True
    return False, box[0], box[1]


class _PersistentWorkerPool:
    """Pool of persistent single-threaded v0.3 RCAIDE subprocess workers.

    Eliminates ~6s Python/RCAIDE/Boeing_737_800 cold-start per evaluation while keeping
    each worker 100% process-isolated and sequential (verified bitwise identical to one-shot).
    """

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
        self._lock = threading.Lock()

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
        cmd = [
            str(RCAIDE_PYTHON),
            str(WORKER_SCRIPT),
            '--persistent',
            '--work-dir', str(slot_dir),
        ]
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=ef,
            text=True, bufsize=1, env=self.env,
        )
        timed_out, line, exc = _read_proto_with_timeout(proc.stdout, 120.0)
        if timed_out or exc is not None or not line:
            self._procs[slot_id] = proc
            self._kill_slot(slot_id)
            raise RuntimeError(f'Persistent worker slot {slot_id} failed handshake (timed_out={timed_out}, exc={exc})')
        info = json.loads(line)
        if not info.get('ready'):
            self._procs[slot_id] = proc
            self._kill_slot(slot_id)
            raise RuntimeError(f'Persistent worker slot {slot_id} bad handshake: {info}')
        self._procs[slot_id] = proc
        return proc

    def _tail_stderr(self, slot_id: int) -> str:
        p = self._err_paths[slot_id]
        if not p.exists():
            return ''
        try:
            data = p.read_bytes()
            return data[-400:].decode('utf-8', errors='replace')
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
                return False, -1, f'bad worker json ({jexc}): {line[:200]}'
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


def wait_for_ram(min_headroom_gb: float = 1.1):
    """Block politely if available RAM drops below max(4 GiB, 20% total) + headroom."""
    while True:
        mi = meminfo()
        reserve = max(4.0, 0.20 * mi['total_gb'])
        if mi['avail_gb'] >= reserve + min_headroom_gb:
            return mi
        time.sleep(3.0)


def canonical_cache_key(task_id: str, u: np.ndarray) -> str:
    u_c = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
    sig = f'transport-tutorial-v0.3|{task_id}|' + ','.join(f'{v:.10f}' for v in u_c)
    return hashlib.sha256(sig.encode('utf-8')).hexdigest()


def _append_ledger(entry: dict):
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LEDGER_LOCK:
        with LEDGER_PATH.open('a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')


def evaluate_rcaide_cached(task_id: str, u: np.ndarray, caller_tag: str = '', timeout_s: int = 900) -> dict:
    """Thread-safe cached single-point evaluation using isolated v0.3 RCAIDE subprocess."""
    u_c = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0)
    ckey = canonical_cache_key(task_id, u_c)
    out_json = CACHE_DIR / task_id / f'{ckey}.json'

    # Fast cache hit check & single-flight deduplication across threads
    with _CACHE_COND:
        while ckey in _CACHE_INFLIGHT:
            _CACHE_COND.wait(timeout=2.0)
        if out_json.exists():
            doc = json.loads(out_json.read_text(encoding='utf-8'))
            _append_ledger(dict(
                ts=now_iso(), caller=caller_tag, task_id=task_id, cache_key=ckey,
                cache_hit=True, billable_new=False, outcome=doc['outcome'],
                feasible=doc['feasible'], fuel_kg=doc['fuel_kg'], violation=doc['violation'],
                n_mission_calls=0, vlm_calls=0, wall_s=0.0,
            ))
            res = dict(doc)
            res['cache_hit'] = True
            return res
        _CACHE_INFLIGHT[ckey] = caller_tag

    try:
        wait_for_ram(min_headroom_gb=1.1)
        eff_timeout = timeout_s if timeout_s is not None else _DEFAULT_TIMEOUT_S
        t0 = time.perf_counter()
        if _WORKER_POOL is not None:
            timed_out, rc, stderr_tail = _WORKER_POOL.run_eval(task_id, u_c, out_json, ckey, eff_timeout)
        else:
            wdir = WORK_DIR / f'{task_id}_{ckey[:12]}_{int(time.time() * 1000) % 100000}'
            cmd = [
                str(RCAIDE_PYTHON),
                str(WORKER_SCRIPT),
                '--task-id', task_id,
                '--u-json', json.dumps([float(v) for v in u_c]),
                '--work-dir', str(wdir),
                '--out-json', str(out_json),
                '--cache-key', ckey,
            ]
            env = _make_worker_env()
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=eff_timeout)
                timed_out = False
                rc = proc.returncode
                stderr_tail = (proc.stderr or '')[-400:]
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                rc = -9
                stderr_tail = f'TimeoutExpired({eff_timeout}s): ' + str(exc)[-300:]
        dt = time.perf_counter() - t0

        if timed_out or rc != 0 or not out_json.exists():
            # Record explicit numerical/subprocess failure without fabricating physical labels
            doc = dict(
                schema='msca1_stage3_eval_v1',
                generated_at=now_iso(),
                task_id=task_id,
                cache_key=ckey,
                u=[float(v) for v in u_c],
                outcome=('SUBPROCESS_TIMEOUT' if timed_out else 'SUBPROCESS_ERROR'),
                numerical_failure=True,
                feasible=False,
                fuel_kg=None,
                margins7=None,
                g4=[None, None, None, None],
                violation=None,
                failure_codes=[('SUBPROCESS_TIMEOUT' if timed_out else f'SUBPROCESS_RC_{rc}')],
                stderr_tail=stderr_tail,
                n_mission_calls=0,
                vlm_calls=0,
                wall_s=round(dt, 3),
            )
            out_json.parent.mkdir(parents=True, exist_ok=True)
            out_json.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        else:
            doc = json.loads(out_json.read_text(encoding='utf-8'))

        _append_ledger(dict(
            ts=now_iso(), caller=caller_tag, task_id=task_id, cache_key=ckey,
            cache_hit=False, billable_new=True, outcome=doc['outcome'],
            numerical_failure=doc.get('numerical_failure', False),
            feasible=doc['feasible'], fuel_kg=doc['fuel_kg'], violation=doc['violation'],
            n_mission_calls=int(doc.get('n_mission_calls', 0)),
            vlm_calls=int(doc.get('vlm_calls', 0)),
            wall_s=float(doc.get('wall_s', dt)),
        ))
        res = dict(doc)
        res['cache_hit'] = False
        return res
    finally:
        with _CACHE_COND:
            _CACHE_INFLIGHT.pop(ckey, None)
            _CACHE_COND.notify_all()


def _parse_eval_to_arrays(doc: dict):
    """Convert cached RCAIDE JSON into (y, g4[4], v, feasible) preserving NaN for missing/numerical failures."""
    if doc.get('numerical_failure') or doc.get('outcome') != 'SOLVED':
        return math.nan, np.full(4, np.nan, dtype=np.float64), math.nan, False
    feas = bool(doc['feasible'])
    y = float(doc['fuel_kg']) if (feas and doc['fuel_kg'] is not None) else math.nan
    g4 = np.array([math.nan if x is None else float(x) for x in doc['g4']], dtype=np.float64)
    v = math.nan if doc['violation'] is None else float(doc['violation'])
    return y, g4, v, feas


def _load_frozen_msca():
    ck = torch.load(FROZEN_CKPT, map_location='cpu', weights_only=False)
    cfg = ck['config']
    model = MSCAModule(
        task_mode=cfg['task_mode'],
        constraint_mode=cfg['constraint_mode'],
        use_residual=True,
        lambda_res=0.15,
    )
    model.load_state_dict(ck['model'])
    model.eval()
    return model, cfg, sha_file(FROZEN_CKPT)


def pre_evaluate_initial_prefixes(tasks: list, seeds: list, workers: int):
    """Pre-evaluate all shared n_0=6 initial LHS designs in parallel so all 6 arms get 100% cache hits."""
    jobs = []
    for task_id in tasks:
        t_idx = ALL_STAGE3_TASKS.index(task_id) if task_id in ALL_STAGE3_TASKS else abs(hash(task_id)) % 100
        for seed in seeds:
            init_U = make_initial_lhs(N_INIT, 17, seed + 1000 * t_idx)
            for i in range(N_INIT):
                jobs.append((task_id, init_U[i], f'init_{task_id}_s{seed}_{i}'))
    print(f'[INIT] Pre-evaluating {len(jobs)} shared initial points across {workers} workers...', flush=True)
    t0 = time.perf_counter()
    new_cnt = hit_cnt = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(evaluate_rcaide_cached, tid, u, tag) for tid, u, tag in jobs]
        for f in as_completed(futs):
            r = f.result()
            if r.get('cache_hit'):
                hit_cnt += 1
            else:
                new_cnt += 1
    print(f'[INIT] Done in {time.perf_counter()-t0:.1f}s (new={new_cnt}, cache_hits={hit_cnt})', flush=True)


def run_single_episode(task_id: str, seed: int, arm: str, tasks_table: dict, msca_bundle: tuple, budget: int = BUDGET):
    """Run (or seamlessly resume) one (task_id, seed, arm) online continuous RCAIDE episode up to `budget`."""
    torch.set_num_threads(1)
    EP_DIR.mkdir(parents=True, exist_ok=True)
    ep_path = EP_DIR / f'{task_id}_s{seed}_{arm}.json'
    t_idx = ALL_STAGE3_TASKS.index(task_id) if task_id in ALL_STAGE3_TASKS else abs(hash(task_id)) % 100
    tau_raw = tasks_table[task_id]['tau_vec']
    tau_norm = normalize_task(tau_raw)

    # Check if already completed
    if ep_path.exists():
        ep = json.loads(ep_path.read_text(encoding='utf-8'))
        if ep.get('completed') and len(ep.get('steps', [])) >= budget:
            return ep
    else:
        ep = None

    init_U = make_initial_lhs(N_INIT, 17, seed + 1000 * t_idx)
    steps_log = list(ep['steps']) if ep is not None else []

    def save_ep(completed=False, weight_trace=None):
        doc = dict(
            schema='msca1_stage3_episode_v1',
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
            weight_trace=(weight_trace if weight_trace is not None else (ep.get('weight_trace', []) if ep else [])),
        )
        tmp = ep_path.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        for _attempt in range(5):
            try:
                tmp.replace(ep_path)
                break
            except PermissionError:
                time.sleep(0.15)
        else:
            tmp.replace(ep_path)
        return doc

    # Ensure first N_INIT steps are loaded/evaluated identically
    for i in range(len(steps_log), N_INIT):
        res = evaluate_rcaide_cached(task_id, init_U[i], caller_tag=f'{task_id}_s{seed}_{arm}_init{i}')
        steps_log.append(dict(
            step=i + 1, phase='init', u=res['u'], cache_key=res['cache_key'],
            cache_hit=bool(res.get('cache_hit', False)), outcome=res['outcome'],
            numerical_failure=bool(res.get('numerical_failure', False)),
            feasible=bool(res['feasible']), fuel_kg=res['fuel_kg'],
            g4=res['g4'], violation=res['violation'],
            n_mission_calls=int(res.get('n_mission_calls', 0)),
            vlm_calls=int(res.get('vlm_calls', 0)), wall_s=float(res.get('wall_s', 0.0)),
            info={},
        ))
        save_ep(completed=False)

    # Reconstruct observation arrays from steps_log
    def to_obs():
        U = np.array([s['u'] for s in steps_log], dtype=np.float64)
        Y = np.array([math.nan if (not s['feasible'] or s['fuel_kg'] is None) else float(s['fuel_kg']) for s in steps_log], dtype=np.float64)
        G4 = np.array([[math.nan if x is None else float(x) for x in s['g4']] for s in steps_log], dtype=np.float64)
        V = np.array([math.nan if s['violation'] is None else float(s['violation']) for s in steps_log], dtype=np.float64)
        # For menu anchor fallback if any numerical failure gave NaN violation, replace NaN with inf ONLY for argmin anchor
        V_safe = np.where(np.isfinite(V), V, 1e9)
        return U, Y, G4, V, V_safe

    weight_trace = list(ep.get('weight_trace', [])) if ep else []

    if arm == 'PSO':
        # Deterministic replay of PSO state from initial prefix (using cache for already-evaluated steps!)
        pso = PSORunner(dim=17, swarm_size=6, seed=seed + 1000 * t_idx)
        U0, Y0, G40, V0, V0_safe = to_obs()
        # Re-run PSO using cache; only appends beyond len(steps_log)
        step_counter = [0]
        def eval_fn(u_cand):
            step_counter[0] += 1
            idx_1based = N_INIT + step_counter[0]
            res = evaluate_rcaide_cached(task_id, u_cand, caller_tag=f'{task_id}_s{seed}_PSO_st{idx_1based}')
            if idx_1based > len(steps_log):
                steps_log.append(dict(
                    step=idx_1based, phase='opt', u=res['u'], cache_key=res['cache_key'],
                    cache_hit=bool(res.get('cache_hit', False)), outcome=res['outcome'],
                    numerical_failure=bool(res.get('numerical_failure', False)),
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
        return save_ep(completed=True, weight_trace=weight_trace)

    # Menu-based sequential policies (replay menu RNG deterministically up to current step on resume)
    menu_gen = CandidateMenu(dim=17, n_global=128, n_local=128, seed=seed + 1000 * t_idx)
    model_base, msca_cfg, _ = msca_bundle
    if arm == 'Random_Sobol':
        pol = RandomPolicy(seed=seed + 1000 * t_idx)
    elif arm == 'Constrained_EI':
        pol = ConstrainedEIPolicy(fit_hypers=True)
    elif arm == 'TuRBO':
        pol = TuRBOPolicy(dim=17, seed=seed + 1000 * t_idx, fit_hypers=True)
    elif arm == 'MSCA_Frozen':
        pol = MSCAPolicy(
            model=model_base, adapt_steps=0, inner_lr=msca_cfg.get('inner_lr', 0.06),
            anil=False, use_rollback=False, min_obs_adapt=6, fit_hypers=True,
            seed=seed + 1000 * t_idx, log_weights=True,
        )
    elif arm == 'MSCA_Adapted':
        pol = MSCAPolicy(
            model=model_base,
            adapt_steps=msca_cfg.get('winning_adapt_steps', 3),
            inner_lr=msca_cfg.get('inner_lr', 0.06),
            anil=bool(msca_cfg.get('winning_anil', False)),
            use_rollback=True, min_obs_adapt=6, fit_hypers=True,
            seed=seed + 1000 * t_idx, log_weights=True,
        )
    else:
        raise ValueError(f'Unknown arm: {arm}')

    # Fast-forward menu RNG / TR state cleanly if resuming mid-episode
    for past_step in range(N_INIT, len(steps_log)):
        U_p = np.array([s['u'] for s in steps_log[:past_step]], dtype=np.float64)
        Y_p = np.array([math.nan if (not s['feasible'] or s['fuel_kg'] is None) else float(s['fuel_kg']) for s in steps_log[:past_step]], dtype=np.float64)
        V_p = np.array([1e9 if s['violation'] is None else float(s['violation']) for s in steps_log[:past_step]], dtype=np.float64)
        _ = menu_gen.generate(U_p, Y_p, V_p, step=past_step, budget=budget)
        if arm == 'TuRBO':
            pol._update_tr(Y_p, V_p)

    for step in range(len(steps_log), budget):
        U_obs, Y_obs, G4_obs, V_obs, V_safe = to_obs()
        menu = menu_gen.generate(U_obs, Y_obs, V_safe, step=step, budget=budget)
        u_next, info = pol.select(U_obs, Y_obs, G4_obs, V_obs, menu, tau_norm, step=step, budget=budget)
        res = evaluate_rcaide_cached(task_id, u_next, caller_tag=f'{task_id}_s{seed}_{arm}_st{step+1}')
        if hasattr(pol, 'weight_trace') and pol.weight_trace:
            weight_trace.append(pol.weight_trace[-1])
        steps_log.append(dict(
            step=step + 1, phase='opt', u=res['u'], cache_key=res['cache_key'],
            cache_hit=bool(res.get('cache_hit', False)), outcome=res['outcome'],
            numerical_failure=bool(res.get('numerical_failure', False)),
            feasible=bool(res['feasible']), fuel_kg=res['fuel_kg'],
            g4=res['g4'], violation=res['violation'],
            n_mission_calls=int(res.get('n_mission_calls', 0)),
            vlm_calls=int(res.get('vlm_calls', 0)), wall_s=float(res.get('wall_s', 0.0)),
            info=info,
        ))
        save_ep(completed=(len(steps_log) >= budget), weight_trace=weight_trace)

    return save_ep(completed=True, weight_trace=weight_trace)


def summarize_stage3_batch(tasks: list, seeds: list, budget: int = BUDGET) -> dict:
    """Summarize all completed Stage 3 episodes + exact ledger billing totals."""
    nodes_b = [12, 20, 32, 48]
    episodes = {}
    for t in tasks:
        episodes[t] = {}
        for arm in ARMS_6:
            arm_eps = []
            for s in seeds:
                p = EP_DIR / f'{t}_s{s}_{arm}.json'
                if p.exists():
                    ep = json.loads(p.read_text(encoding='utf-8'))
                    if ep.get('completed'):
                        arm_eps.append(ep)
            episodes[t][arm] = arm_eps

    # Exact billing totals from append-only ledger
    ledger_stats = dict(total_requests=0, new_evals=0, cache_hits=0, numerical_failures=0, missions=0, vlm=0, wall_s=0.0)
    if LEDGER_PATH.exists():
        for line in LEDGER_PATH.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            ledger_stats['total_requests'] += 1
            if r.get('cache_hit'):
                ledger_stats['cache_hits'] += 1
            else:
                ledger_stats['new_evals'] += 1
                ledger_stats['missions'] += int(r.get('n_mission_calls', 0))
                ledger_stats['vlm'] += int(r.get('vlm_calls', 0))
                ledger_stats['wall_s'] += float(r.get('wall_s', 0.0))
                if r.get('numerical_failure'):
                    ledger_stats['numerical_failures'] += 1
    ledger_stats['wall_s'] = round(ledger_stats['wall_s'], 2)

    per_task_summary = {}
    for t in tasks:
        per_task_summary[t] = {}
        for arm in ARMS_6:
            eps = episodes[t][arm]
            if not eps:
                continue
            ff_pen, fr_all, mv_all = [], [], []
            by_node = {str(b): dict(hits=0, bests=[], gains_vs_6=[]) for b in nodes_b if b <= budget}
            for ep in eps:
                st = ep['steps'][:budget]
                feas = [x['feasible'] for x in st]
                fuels = [x['fuel_kg'] for x in st]
                viols = [x['violation'] for x in st if x['violation'] is not None]
                good = [i for i, f in enumerate(feas) if f]
                ff_pen.append((good[0] + 1) if good else (budget + 1))
                fr_all.append(float(np.mean(feas)))
                mv_all.append(min(viols) if viols else math.nan)
                f6 = [fuels[i] for i in range(min(6, len(st))) if feas[i] and fuels[i] is not None]
                b6 = min(f6) if f6 else None
                for b in nodes_b:
                    if b > budget:
                        continue
                    fb = [fuels[i] for i in range(min(b, len(st))) if feas[i] and fuels[i] is not None]
                    if fb:
                        bb = min(fb)
                        by_node[str(b)]['hits'] += 1
                        by_node[str(b)]['bests'].append(bb)
                        if b6 is not None:
                            by_node[str(b)]['gains_vs_6'].append((b6 - bb) / b6 * 100.0)
            node_out = {}
            for bk, nv in by_node.items():
                node_out[bk] = dict(
                    hits=nv['hits'],
                    n_eps=len(eps),
                    mean_best_fuel=(float(np.mean(nv['bests'])) if nv['bests'] else None),
                    mean_gain_vs_6_pct=(float(np.mean(nv['gains_vs_6'])) if nv['gains_vs_6'] else None),
                )
            per_task_summary[t][arm] = dict(
                n_eps=len(eps),
                first_feas_pen_mean=float(np.mean(ff_pen)),
                feas_rate_mean=float(np.mean(fr_all)),
                min_viol_mean=(float(np.nanmean(mv_all)) if any(math.isfinite(x) for x in mv_all) else None),
                nodes=node_out,
            )

    return dict(
        schema='msca1_stage3_summary_v1',
        generated_at=now_iso(),
        tasks=tasks,
        seeds=seeds,
        budget=budget,
        ledger_stats=ledger_stats,
        per_task=per_task_summary,
    )


def _load_runtime_config() -> dict:
    if RUNTIME_CFG_PATH.exists():
        try:
            return json.loads(RUNTIME_CFG_PATH.read_text(encoding='utf-8'))
        except Exception:
            pass
    return {}


def main():
    global _WORKER_POOL, _DEFAULT_TIMEOUT_S
    rcfg = _load_runtime_config()
    ap = argparse.ArgumentParser()
    ap.add_argument('--tasks', required=True, help='Comma-separated task IDs, e.g. I4_01 or I4_01,I4_02')
    ap.add_argument('--seeds', default='401,402,403', help='Comma-separated seeds')
    ap.add_argument('--workers', type=int, default=int(rcfg.get('default_workers', 14)), help='Concurrent RCAIDE workers (<=24)')
    ap.add_argument('--budget', type=int, default=BUDGET)
    ap.add_argument('--no-persistent', action='store_true', help='Disable persistent RCAIDE worker pool')
    ap.add_argument('--ignore-runtime-config', action='store_true', help='Ignore stage3_runtime_config.json overrides')
    ap.add_argument('--out-summary', type=Path, default=VAL_DIR / 'stage3_progress_summary.json')
    args = ap.parse_args()

    cli_workers = int(args.workers)
    use_persistent = (not args.no_persistent)
    use_lpt = True
    if rcfg and not args.ignore_runtime_config:
        if 'max_workers' in rcfg:
            args.workers = min(cli_workers, int(rcfg['max_workers']))
        if 'persistent_workers' in rcfg and not args.no_persistent:
            use_persistent = bool(rcfg['persistent_workers'])
        if 'timeout_s' in rcfg:
            _DEFAULT_TIMEOUT_S = int(rcfg['timeout_s'])
        if 'lpt_schedule' in rcfg:
            use_lpt = bool(rcfg['lpt_schedule'])

    assert 1 <= args.workers <= 24, 'Cap concurrent RCAIDE workers at 24 for CPU/RAM headroom'
    # Pre-warm SciPy Sobol Cython direction numbers on the main thread before spawning worker threads
    _ = safe_sobol_random(17, 2, 0)
    tasks = [x.strip() for x in args.tasks.split(',') if x.strip()]
    seeds = [int(x.strip()) for x in args.seeds.split(',') if x.strip()]

    tasks_table = read_tasks_table()
    # Attach winning Stage 2 adapt_steps & anil settings from stage2_ablations.json
    model, cfg, sha = _load_frozen_msca()
    s2_doc = json.loads((VAL_DIR / 'stage2_ablations.json').read_text(encoding='utf-8'))
    wspec = s2_doc['winning_spec']
    cfg['winning_adapt_steps'] = int(wspec.get('adapt_steps', 3))
    cfg['winning_anil'] = bool(wspec.get('anil', False))
    msca_bundle = (model, cfg, sha)

    t0 = time.perf_counter()
    mem_before = meminfo()
    min_avail_gb = mem_before['avail_gb']
    print(f'[STAGE3] tasks={tasks} seeds={seeds} B={args.budget} workers={args.workers} (cli={cli_workers}) '
          f'persistent={use_persistent} lpt={use_lpt} timeout_s={_DEFAULT_TIMEOUT_S} '
          f'frozen_sha={sha[:12]} adapt_K={cfg["winning_adapt_steps"]} anil={cfg["winning_anil"]} '
          f'ram_avail={min_avail_gb:.2f}GiB/{mem_before["total_gb"]:.2f}GiB', flush=True)

    _WORKER_POOL = _PersistentWorkerPool(args.workers) if use_persistent else None
    try:
        # Step 1: shared initial prefixes in parallel
        pre_evaluate_initial_prefixes(tasks, seeds, workers=args.workers)
        min_avail_gb = min(min_avail_gb, meminfo()['avail_gb'])

        # Step 2: run all (task, seed, arm) episodes across worker pool
        # LPT scheduling: dispatch incomplete episodes with fewest completed steps (most remaining work) first
        # to eliminate long-tail stragglers, while grouping ties by (task, seed) for cross-arm cache hits.
        ep_jobs = [(t, s, arm) for t in tasks for s in seeds for arm in ARMS_6]
        if use_lpt:
            def _lpt_key(job):
                t, s, arm = job
                p = EP_DIR / f'{t}_s{s}_{arm}.json'
                t_ord = tasks.index(t)
                a_ord = ARMS_6.index(arm)
                if p.exists():
                    try:
                        d = json.loads(p.read_text(encoding='utf-8'))
                        if d.get('completed') and len(d.get('steps', [])) >= args.budget:
                            return (0, 0, t_ord, s, a_ord)  # instant completion accounting
                        return (1, int(len(d.get('steps', []))), t_ord, s, a_ord)
                    except Exception:
                        pass
                return (1, 0, t_ord, s, a_ord)
            ep_jobs.sort(key=_lpt_key)

        done = 0
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {
                ex.submit(run_single_episode, t, s, arm, tasks_table, msca_bundle, args.budget): (t, s, arm)
                for t, s, arm in ep_jobs
            }
            for f in as_completed(futs):
                t, s, arm = futs[f]
                ep = f.result()
                done += 1
                mi = meminfo()
                min_avail_gb = min(min_avail_gb, mi['avail_gb'])
                f_cnt = sum(1 for x in ep['steps'] if x['feasible'])
                b_fuel = min([x['fuel_kg'] for x in ep['steps'] if x['feasible'] and x['fuel_kg'] is not None], default=None)
                print(
                    f'[EP DONE {done}/{len(ep_jobs)}] {t} s{s} {arm:15s} | feas={f_cnt}/{args.budget} '
                    f'best_fuel={b_fuel if b_fuel is not None else "NONE"} | ram_avail={mi["avail_gb"]:.2f}GiB '
                    f'| elapsed={time.perf_counter()-t0:.1f}s',
                    flush=True,
                )
    finally:
        if _WORKER_POOL is not None:
            _WORKER_POOL.close_all()
            _WORKER_POOL = None

    summary = summarize_stage3_batch(tasks, seeds, budget=args.budget)
    summary['batch_wall_s'] = round(time.perf_counter() - t0, 2)
    summary['frozen_ckpt_sha256'] = sha
    summary['resources'] = dict(
        total_ram_gb=round(mem_before['total_gb'], 2),
        avail_ram_before_gb=round(mem_before['avail_gb'], 2),
        min_avail_ram_gb=round(min_avail_gb, 2),
        peak_used_ram_gb=round(mem_before['total_gb'] - min_avail_gb, 2),
        workers=args.workers,
        persistent_workers=use_persistent,
        lpt_schedule=use_lpt,
    )
    args.out_summary.parent.mkdir(parents=True, exist_ok=True)
    args.out_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'[STAGE3 BATCH COMPLETE] wall={summary["batch_wall_s"]:.1f}s | ledger={summary["ledger_stats"]}', flush=True)


if __name__ == '__main__':
    main()
