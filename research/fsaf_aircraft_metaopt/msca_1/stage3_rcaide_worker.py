# -*- coding: utf-8 -*-
"""MSCA-1 Stage 3: Dedicated single-evaluation isolated v0.3 RCAIDE worker.

Must be invoked in its own subprocess (using D:\\Anaconda\\envs\\RCAIDE\\python.exe)
because g2_evaluator's VLM hook is process-global. Strictly read-only on transport_p6/.
Writes an atomic JSON summary with exact 7 raw margins, 4-class physical constraints g4,
exact Mission/VLM counts, wall time, and strict separation of numerical failures vs physical infeasibility.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'
os.environ['MPLBACKEND'] = 'Agg'
os.environ['PYTHONIOENCODING'] = 'utf-8'

import argparse
import contextlib
import gc
import hashlib
import json
import math
import shutil
import sys
import time
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
P6_DIR = HERE.parent / 'transport_p6'
TMP_ROOT = HERE / '_tmp'
TMP_ROOT.mkdir(parents=True, exist_ok=True)
os.environ['TEMP'] = str(TMP_ROOT)
os.environ['TMP'] = str(TMP_ROOT)

sys.path.insert(0, str(HERE))
sys.path.insert(0, str(P6_DIR))

from msca_data import X_COLS, denormalize_x, now_iso, raw7_to_g4
from design import DATA as P6_TABLES_DIR, T, X, read, values
from backend import setup
from collect import clean, metadata
from evaluate import evaluate


def _verify_committed_tables():
    """Verify committed tasks.csv, variables.csv, wings.csv (canonical LF SHA256) without requiring gitignored source_jobs.csv."""
    expected = json.loads((P6_TABLES_DIR / 'sha256.json').read_text(encoding='utf-8'))
    for fn in ('tasks.csv', 'variables.csv', 'wings.csv'):
        actual = hashlib.sha256((P6_TABLES_DIR / fn).read_bytes().replace(b'\r\n', b'\n')).hexdigest()
        if actual != expected[fn]:
            raise ValueError(f'Committed table hash mismatch for {fn}: {actual} vs {expected[fn]}')


def _evaluate_with_setup(g, row: dict, task_id: str, u_vec: np.ndarray, out_json: Path, cache_key: str) -> dict:
    t_dict = values(row, T)
    u_clipped = np.clip(np.asarray(u_vec, dtype=np.float64), 0.0, 1.0)
    x_phys = denormalize_x(u_clipped)
    x_dict = {k: float(x_phys[i]) for i, k in enumerate(X_COLS)}

    t0 = time.perf_counter()
    rec = evaluate(g, t_dict, x_dict)
    wall_s = time.perf_counter() - t0

    outcome = rec.get('outcome', 'ERROR')
    feasible = bool(rec.get('feasible', False))
    fuel_kg = rec.get('objective_fuel_kg', None)
    margins7 = None
    g4 = [None, None, None, None]
    violation = None
    numerical_failure = (outcome != 'SOLVED')

    if outcome == 'SOLVED' and rec.get('history'):
        h = rec['history'][-1]
        try:
            margins7 = [
                float(h['throttle_margin']),
                float(h['throttle_min']),
                float(h['stall_margin']) / 1.3,
                float(h['tank_margin_kg']) / float(h['design']['fuel_kg']),
                float(h['mtow_margin_kg']) / float(h['mtow_limit_kg']),
                float(h['mzfw_margin_kg']) / float(h['mzfw_limit_kg']),
                float(h['min_thrust_N']) / float(h['design']['static_N']),
            ]
            if all(math.isfinite(m) for m in margins7):
                g4_arr = raw7_to_g4(margins7)
                g4 = [float(v) for v in g4_arr]
                violation = max(0.0, float(np.max(g4_arr)))
                if (float(np.max(g4_arr)) <= 0.0) != feasible:
                    numerical_failure = True
            else:
                numerical_failure = True
        except Exception:
            numerical_failure = True

    payload = dict(
        schema='msca1_stage3_eval_v1',
        generated_at=now_iso(),
        task_id=task_id,
        split=row['split'],
        extrapolation=row.get('extrapolation', ''),
        cache_key=cache_key,
        u=[float(v) for v in u_clipped],
        x=x_dict,
        metadata=metadata(),
        outcome=outcome,
        numerical_failure=bool(numerical_failure),
        feasible=bool(feasible and not numerical_failure),
        fuel_kg=(float(fuel_kg) if (feasible and not numerical_failure and fuel_kg is not None) else None),
        margins7=margins7,
        g4=g4,
        violation=violation,
        failure_codes=list(rec.get('failure_codes') or []),
        termination=rec.get('termination', ''),
        error_type=rec.get('error_type', ''),
        request_id=rec.get('request_id', ''),
        n_mission_calls=int(rec.get('n_mission_calls', 0)),
        vlm_calls=int(rec.get('vlm_calls', 0)),
        wall_s=round(float(wall_s), 3),
    )

    out_json.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_json.with_suffix(f'.{os.getpid()}.json.tmp')
    tmp.write_text(json.dumps(clean(payload), ensure_ascii=False, allow_nan=False, indent=1) + '\n', encoding='utf-8')
    tmp.replace(out_json)
    return payload


def run_single_eval(task_id: str, u_vec: np.ndarray, work_dir: Path, out_json: Path, cache_key: str):
    _verify_committed_tables()
    row = next((r for r in read('tasks') if r['task_id'] == task_id), None)
    if row is None:
        raise ValueError(f'Unknown task_id in tables/tasks.csv: {task_id}')
    work_dir.mkdir(parents=True, exist_ok=True)
    g = setup(work_dir)
    payload = _evaluate_with_setup(g, row, task_id, u_vec, out_json, cache_key)

    # Clean up ephemeral airfoil/scratch directory to keep disk lean
    try:
        shutil.rmtree(work_dir, ignore_errors=True)
    except Exception:
        pass

    print(
        f"[RCAIDE] {task_id} key={cache_key[:10]} outcome={payload['outcome']} feas={payload['feasible']} "
        f"fuel={payload['fuel_kg']} viol={payload['violation']} M={payload['n_mission_calls']} "
        f"VLM={payload['vlm_calls']} wall={payload['wall_s']:.1f}s",
        flush=True,
    )


def run_persistent_loop(work_dir: Path):
    """Persistent single-threaded v0.3 RCAIDE worker loop over stdin/stdout JSONL.

    Duplicates OS FD 1 to a private protocol stream and redirects FD 1 -> FD 2 so no
    C/Fortran/RCAIDE stdout writes can ever interfere with the framed JSONL protocol.
    """
    sys.stdout.flush()
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    proto_out = os.fdopen(proto_fd, 'w', encoding='utf-8', buffering=1)
    PROTO_PREFIX = '__MSCA_PROTO__:'

    def send_proto(obj: dict):
        proto_out.write(PROTO_PREFIX + json.dumps(obj, ensure_ascii=False) + '\n')
        proto_out.flush()

    with contextlib.redirect_stdout(sys.stderr):
        _verify_committed_tables()
        tasks_by_id = {r['task_id']: r for r in read('tasks')}
        work_dir.mkdir(parents=True, exist_ok=True)
        g = setup(work_dir)
    send_proto({'ready': True, 'pid': os.getpid()})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            if req.get('cmd') == 'quit':
                break
            task_id = req['task_id']
            row = tasks_by_id.get(task_id)
            if row is None:
                raise ValueError(f'Unknown task_id in tables/tasks.csv: {task_id}')
            u = np.asarray(req['u'], dtype=np.float64)
            if u.shape != (17,):
                raise ValueError(f'Expected 17D u, got {u.shape}')
            out_json = Path(req['out_json'])
            cache_key = str(req['cache_key'])
            with contextlib.redirect_stdout(sys.stderr):
                payload = _evaluate_with_setup(g, row, task_id, u, out_json, cache_key)
                gc.collect()
            send_proto({
                'ok': True,
                'cache_key': cache_key,
                'outcome': payload['outcome'],
                'wall_s': payload['wall_s'],
            })
        except Exception as exc:
            send_proto({'ok': False, 'error': f'{type(exc).__name__}: {exc}'})

    try:
        shutil.rmtree(work_dir, ignore_errors=True)
    except Exception:
        pass
    try:
        proto_out.close()
    except Exception:
        pass


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--persistent', action='store_true', help='Run as persistent JSONL stdin/stdout worker')
    ap.add_argument('--task-id')
    ap.add_argument('--u-json', help='JSON list of 17 floats in [0,1]')
    ap.add_argument('--work-dir', required=True, type=Path)
    ap.add_argument('--out-json', type=Path)
    ap.add_argument('--cache-key')
    args = ap.parse_args()
    if args.persistent:
        run_persistent_loop(args.work_dir)
    else:
        if not (args.task_id and args.u_json and args.out_json and args.cache_key):
            raise SystemExit('Single-eval mode requires --task-id, --u-json, --out-json, --cache-key')
        u = np.array(json.loads(args.u_json), dtype=np.float64)
        if u.shape != (17,):
            raise ValueError(f'Expected 17D u, got {u.shape}')
        run_single_eval(args.task_id, u, args.work_dir, args.out_json, args.cache_key)
