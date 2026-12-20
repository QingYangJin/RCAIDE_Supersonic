# -*- coding: utf-8 -*-
"""MSCA-1 Stage 1.1: Read-only unified data loader and 4-class physical constraint auditor.

Strictly read-only access to P5 (transport/) and P6 (transport_p6/) ledgers and
raw summaries. Never modifies upstream files, never zero-fills missing margins,
and separates numerical failures from physical infeasibility.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import csv
import hashlib
import json
import math
from datetime import datetime
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
METAOPT_ROOT = HERE.parent
P6_DIR = METAOPT_ROOT / 'transport_p6'
P5_DIR = METAOPT_ROOT / 'transport'
MAIN_RCAIDE_METAOPT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt')
P6_LOCAL_RUNS = MAIN_RCAIDE_METAOPT / 'transport_p6' / 'runs'
P6_LOCAL_B_RUNS = MAIN_RCAIDE_METAOPT / 'transport_p6' / 'validation' / 'p6_b_runs'

VAL_DIR = HERE / 'validation'
EXPECTED_P6_INDEX_SHA = '12c3dd27045f1e291710eade77d2e30dd3830203a0c042e37cd3c7582e91f264'
TASKS_8 = [f'S4_{i:02d}' for i in range(1, 9)]
TASKS_16 = [f'S4_{i:02d}' for i in range(1, 17)]
C80_DESIGNS = (
    [f'H{i:03d}' for i in range(1, 33)]
    + [f'G{i:03d}' for i in range(1, 17)]
    + [f'K{i:03d}' for i in range(1, 33)]
)
CONSTRAINT_NAMES = ('throttle', 'mass', 'tank', 'stall_thrust')
RAW_MARGIN_NAMES = (
    'throttle_margin',
    'throttle_min',
    'stall_margin_norm',
    'tank_margin_norm',
    'mtow_margin_norm',
    'mzfw_margin_norm',
    'min_thrust_norm',
)
X_COLS = [f'x{i}' for i in range(1, 18)]
T_COLS = ['cruise_mach', 'cruise_range_km', 'payload_kg', 'cruise_alt_m']

# Main-domain normalization bounds (matching transport_p6/design.py BOUNDS)
TASK_MAIN_BOUNDS = np.array(
    [[0.60, 0.85], [350.0, 6500.0], [7000.0, 55000.0], [8000.0, 13000.0]],
    dtype=np.float64,
)
TASK_ENVELOPE = np.array(
    [[0.50, 0.85], [350.0, 6500.0], [7000.0, 55000.0], [8000.0, 16500.0]],
    dtype=np.float64,
)
X_BOUNDS = np.array(
    [
        [400.0, 850.0],
        [6.5, 12.0],
        [0.35, 0.70],
        [0.30, 0.70],
        [0.25, 0.75],
        [15.0, 40.0],
        [10.0, 40.0],
        [0.20, 0.50],
        [-3.0, 3.0],
        [-4.0, 2.0],
        [0.0, 6.0],
        [0.0, 9.0],
        [0.85, 1.20],
        [0.85, 1.20],
        [0.22, 0.40],
        [7.0, 13.0],
        [0.65, 1.15],
    ],
    dtype=np.float64,
)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(p: Path) -> str:
    return sha_bytes(Path(p).read_bytes())


def normalize_x(x_raw: np.ndarray) -> np.ndarray:
    """Normalize 17D design vectors to [0, 1]^17."""
    x_raw = np.asarray(x_raw, dtype=np.float64)
    return (x_raw - X_BOUNDS[:, 0]) / (X_BOUNDS[:, 1] - X_BOUNDS[:, 0])


def denormalize_x(u: np.ndarray) -> np.ndarray:
    """Map [0, 1]^17 design vectors back to physical 17D bounds."""
    u = np.asarray(u, dtype=np.float64)
    return X_BOUNDS[:, 0] + u * (X_BOUNDS[:, 1] - X_BOUNDS[:, 0])


def normalize_task(tau_raw: np.ndarray) -> np.ndarray:
    """Normalize 4D task vector to [-1, 1] using main-domain BOUNDS, preserving OOD extrapolation."""
    tau_raw = np.asarray(tau_raw, dtype=np.float64)
    lo = TASK_MAIN_BOUNDS[:, 0]
    span = TASK_MAIN_BOUNDS[:, 1] - TASK_MAIN_BOUNDS[:, 0]
    return 2.0 * (tau_raw - lo) / span - 1.0


def raw7_to_g4(margins7) -> np.ndarray:
    """Aggregate 7 P5/P6 normalized margins (>=0 feasible) into 4 physical classes g_k <= 0 feasible.

    m[0]=throttle_margin, m[1]=throttle_min, m[2]=stall_margin/1.3,
    m[3]=tank_margin_kg/fuel_kg, m[4]=mtow_margin_kg/mtow_limit_kg,
    m[5]=mzfw_margin_kg/mzfw_limit_kg, m[6]=min_thrust_N/static_N.

    Classes:
      0 throttle     : max(-m[0], -m[1])
      1 mass         : max(-m[4], -m[5])
      2 tank         : -m[3]
      3 stall_thrust : max(-m[2], -m[6])
    """
    m = np.asarray(margins7, dtype=np.float64)
    if m.shape != (7,) or not np.isfinite(m).all():
        raise ValueError(f'Expected 7 finite margins, got {margins7}')
    g_throttle = max(-m[0], -m[1])
    g_mass = max(-m[4], -m[5])
    g_tank = -m[3]
    g_stall = max(-m[2], -m[6])
    return np.array([g_throttle, g_mass, g_tank, g_stall], dtype=np.float64)


def read_tasks_table() -> dict:
    """Read committed tables/tasks.csv from P6 read-only."""
    out = {}
    with (P6_DIR / 'tables' / 'tasks.csv').open(encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            tid = r['task_id']
            out[tid] = dict(
                task_id=tid,
                split=r['split'],
                batch=int(r['batch']),
                extrapolation=r.get('extrapolation', ''),
                tau={k: float(r[k]) for k in T_COLS},
                tau_vec=np.array([float(r[k]) for k in T_COLS], dtype=np.float64),
                total_plan_km=float(r['total_plan_km']),
            )
    return out


def _read_design_tables() -> dict:
    """Read all committed P5/P6 design coordinate tables (read-only)."""
    designs = {}
    p5_val = P5_DIR / 'validation'
    csv_files = [
        p5_val / 'p5_designs.csv',
        p5_val / 'p5_designs_r2.csv',
        p5_val / 'p5_designs_common33.csv',
        p5_val / 'p5_designs_gap50.csv',
        p5_val / 'p5_designs_s414.csv',
        p5_val / 'p5_designs_s414_r2.csv',
        P6_DIR / 'validation' / 'p6_b_targeted.csv',
        P6_DIR / 'validation' / 'p6_b_targeted_r2.csv',
        P6_DIR / 'validation' / 'p6_b_targeted_r3.csv',
        P6_DIR / 'validation' / 'p6_b_targeted_r4.csv',
    ]
    for p in csv_files:
        if not p.exists():
            continue
        with p.open(encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f):
                did = r['design_id']
                vec = np.array([float(r[k]) for k in X_COLS], dtype=np.float64)
                if did in designs:
                    if np.max(np.abs(designs[did]['x'] - vec)) > 1e-10:
                        raise ValueError(f'Design coordinate conflict for {did} in {p}')
                else:
                    designs[did] = dict(
                        design_id=did,
                        x=vec,
                        stratum=r.get('stratum', ''),
                        source_file=p.name,
                    )
    return designs


def _extract_margins7_from_summary(summary_path: Path):
    """Extract exact 7 normalized margins and 17D x from a raw v0.3 summary.json."""
    doc = json.loads(summary_path.read_text(encoding='utf-8'))
    rec = doc['record']
    if rec.get('model_version') != 'transport-tutorial-v0.3':
        raise ValueError(f'Unexpected model_version in {summary_path}: {rec.get("model_version")}')
    h = (rec.get('history') or [{}])[-1]
    margins7 = [
        float(h['throttle_margin']),
        float(h['throttle_min']),
        float(h['stall_margin']) / 1.3,
        float(h['tank_margin_kg']) / float(h['design']['fuel_kg']),
        float(h['mtow_margin_kg']) / float(h['mtow_limit_kg']),
        float(h['mzfw_margin_kg']) / float(h['mzfw_limit_kg']),
        float(h['min_thrust_N']) / float(h['design']['static_N']),
    ]
    x_vec = np.array([float(rec['x'][k]) for k in X_COLS], dtype=np.float64)
    return rec, margins7, x_vec


def build_unified_audit(save: bool = True):
    """Audit all existing v0.3 real RCAIDE assets (8x80 + 16-task B-line) and return unified structures."""
    VAL_DIR.mkdir(parents=True, exist_ok=True)
    tasks_table = read_tasks_table()
    designs = _read_design_tables()

    # 1. Verify P6 8x80 pool (S4_01..S4_08)
    npz_path = P6_DIR / 'p6_v03_pool.npz'
    p6_recs_path = P6_DIR / 'validation' / 'p6_data_records.json'
    p6_audit_path = P6_DIR / 'validation' / 'p6_data_audit.json'
    p6_b_audit_path = P6_DIR / 'validation' / 'p6_b_audit.json'
    p6_b_new_path = P6_DIR / 'validation' / 'p6_b_new_runs_audit.json'

    npz = np.load(npz_path, allow_pickle=False)
    p6_recs = json.loads(p6_recs_path.read_text(encoding='utf-8'))
    p6_audit = json.loads(p6_audit_path.read_text(encoding='utf-8'))
    p6_b_audit = json.loads(p6_b_audit_path.read_text(encoding='utf-8'))
    p6_b_new = json.loads(p6_b_new_path.read_text(encoding='utf-8'))

    errors = []
    # Verify exact index SHA256
    idx_lines = [f"{r['task']},{r['design']},{r['request_id']}" for r in p6_recs]
    actual_index_sha = sha_bytes(('\n'.join(sorted(idx_lines)) + '\n').encode('utf-8'))
    if actual_index_sha != EXPECTED_P6_INDEX_SHA:
        errors.append(f'P6 index SHA mismatch: {actual_index_sha}')
    if len(p6_recs) != 640:
        errors.append(f'Expected 640 P6 C-line records, got {len(p6_recs)}')

    records = []
    seen_task_design = set()
    seen_request_ids = set()

    # Process S4_01..S4_08 (640 records)
    X8 = np.zeros((8, 80, 17), dtype=np.float64)
    Y8 = np.full((8, 80), np.nan, dtype=np.float64)
    V8 = np.zeros((8, 80), dtype=np.float64)
    G8 = np.full((8, 80, 4), np.nan, dtype=np.float64)
    t8_idx = {t: i for i, t in enumerate(TASKS_8)}
    d80_idx = {d: j for j, d in enumerate(C80_DESIGNS)}

    numerical_failures = []
    partial_margin_records = []

    for r in p6_recs:
        t, d = r['task'], r['design']
        rid = r['request_id']
        if (t, d) in seen_task_design:
            errors.append(f'Duplicate (task, design) in P6 C-line: {t}/{d}')
        seen_task_design.add((t, d))
        if rid in seen_request_ids:
            errors.append(f'Duplicate request_id in P6 C-line: {rid}')
        seen_request_ids.add(rid)

        outcome = r.get('outcome')
        if outcome != 'SOLVED':
            numerical_failures.append(dict(task=t, design=d, request_id=rid, outcome=outcome, source='p6_c80'))
            continue

        x_vec = designs[d]['x']
        feas = bool(r['feasible'])
        fuel = float(r['fuel_kg']) if (feas and r['fuel_kg'] is not None) else math.nan
        viol = float(r['violation'])
        if feas != math.isfinite(fuel):
            errors.append(f'Feasible/fuel mismatch for {t}/{d}')

        if r.get('margins') is not None:
            g4 = raw7_to_g4(r['margins'])
            v_chk = max(0.0, float(np.max(g4)))
            if abs(v_chk - viol) > 1e-10:
                errors.append(f'g4 violation mismatch {t}/{d}: {v_chk} vs {viol}')
            if (float(np.max(g4)) <= 0.0) != feas:
                errors.append(f'g4 sign vs feasible mismatch {t}/{d}')
            margin_status = 'full_4class'
        else:
            # S4_07/H001 and S4_07/H002: p5_engine.json citation only.
            # NEVER zero-fill unknown constraints!
            g4 = np.full(4, np.nan, dtype=np.float64)
            er = r.get('engine_record') or {}
            if not feas and r.get('codes') == ['throttle_margin'] and r.get('throttle_max') is not None:
                # Exact throttle violation: throttle_margin = 1 - throttle_max < 0 => g_throttle = throttle_max - 1 > 0
                g4[0] = float(r['throttle_max']) - 1.0
                if abs(g4[0] - viol) > 1e-10:
                    errors.append(f'Cited throttle violation mismatch {t}/{d}')
                margin_status = 'partial_throttle_only_cited'
            else:
                # Feasible H002: throttle_max is known (<1), but throttle_min and other 5 raw margins are absent.
                # Keep all 4 classes NaN (strict zero-imputation policy); record throttle_max separately.
                margin_status = 'missing_margins_cited_feasible'
            partial_margin_records.append(dict(
                task=t, design=d, feasible=feas, fuel_kg=r.get('fuel_kg'),
                throttle_max=r.get('throttle_max'), codes=r.get('codes'),
                g4=[None if np.isnan(val) else float(val) for val in g4],
                margin_status=margin_status,
            ))

        ti, dj = t8_idx[t], d80_idx[d]
        X8[ti, dj] = x_vec
        Y8[ti, dj] = fuel
        V8[ti, dj] = viol
        G8[ti, dj] = g4

        # Cross-check against p6_v03_pool.npz
        if np.max(np.abs(npz['x'][ti, dj] - x_vec)) > 1e-10:
            errors.append(f'npz x mismatch {t}/{d}')
        if feas and abs(float(npz['y'][ti, dj]) - fuel) > 1e-9:
            errors.append(f'npz y mismatch {t}/{d}')
        if (not feas) and np.isfinite(npz['y'][ti, dj]):
            errors.append(f'npz infeasible has finite y {t}/{d}')
        if abs(float(npz['v'][ti, dj]) - viol) > 1e-10:
            errors.append(f'npz v mismatch {t}/{d}')

        records.append(dict(
            task=t, design=d, pool='c80_s1_8', stratum=r['stratum'],
            request_id=rid, outcome=outcome, feasible=feas,
            fuel_kg=None if math.isnan(fuel) else fuel,
            violation=viol, codes=list(r.get('codes') or []),
            g4=[None if np.isnan(val) else float(val) for val in g4],
            margin_status=margin_status, x=x_vec,
        ))

    # Process S4_09..S4_16 existing 428 records from p6_b_audit.json
    b_count = 0
    for r in p6_b_audit['records']:
        t, d = r['task'], r['design']
        rid = r['request_id']
        if (t, d) in seen_task_design:
            errors.append(f'Duplicate (task, design) in p6_b_audit: {t}/{d}')
            continue
        seen_task_design.add((t, d))
        if rid in seen_request_ids:
            errors.append(f'Duplicate request_id in p6_b_audit: {rid}')
        seen_request_ids.add(rid)
        if r.get('margins') is None:
            errors.append(f'Missing margins in p6_b_audit {t}/{d}')
            continue
        x_vec = designs[d]['x']
        feas = bool(r['feasible'])
        fuel = float(r['fuel_kg']) if (feas and r['fuel_kg'] is not None) else math.nan
        viol = float(r['violation'])
        g4 = raw7_to_g4(r['margins'])
        if abs(max(0.0, float(np.max(g4))) - viol) > 1e-10:
            errors.append(f'p6_b_audit g4 violation mismatch {t}/{d}')
        if (float(np.max(g4)) <= 0.0) != feas:
            errors.append(f'p6_b_audit g4 sign mismatch {t}/{d}')
        b_count += 1
        records.append(dict(
            task=t, design=d, pool='b_ext_428', stratum=r.get('round', r.get('stratum', '')),
            request_id=rid, outcome='SOLVED', feasible=feas,
            fuel_kg=None if math.isnan(fuel) else fuel,
            violation=viol, codes=list(r.get('codes') or []),
            g4=[float(val) for val in g4],
            margin_status='full_4class', x=x_vec,
        ))

    # Process S4_14 N001..N032 (32 records from p6_b_new_runs_audit.json + raw summary.json)
    b_new_count = 0
    for r in p6_b_new['records']:
        t, d = r['task'], r['design']
        rid = r['request_id']
        if (t, d) in seen_task_design:
            errors.append(f'Duplicate (task, design) in p6_b_new: {t}/{d}')
            continue
        seen_task_design.add((t, d))
        if rid in seen_request_ids:
            errors.append(f'Duplicate request_id in p6_b_new: {rid}')
        seen_request_ids.add(rid)

        raw_sp = P6_LOCAL_B_RUNS / f'{t}_{d}' / 'summary.json'
        if raw_sp.exists():
            rec, margins7, x_vec = _extract_margins7_from_summary(raw_sp)
            if rec['request_id'] != rid:
                errors.append(f'N-run request_id mismatch {t}/{d}')
            if bool(rec['feasible']) != bool(r['feasible']):
                errors.append(f'N-run feasible mismatch {t}/{d}')
            g4 = raw7_to_g4(margins7)
            margin_status = 'full_4class'
        else:
            errors.append(f'Missing raw summary for {t}/{d} at {raw_sp}')
            continue

        feas = bool(r['feasible'])
        fuel = float(r['fuel_kg']) if (feas and r['fuel_kg'] is not None) else math.nan
        viol = float(r['violation'])
        if abs(max(0.0, float(np.max(g4))) - viol) > 1e-10:
            errors.append(f'p6_b_new g4 violation mismatch {t}/{d}: {max(0.0, float(np.max(g4)))} vs {viol}')
        if (float(np.max(g4)) <= 0.0) != feas:
            errors.append(f'p6_b_new g4 sign mismatch {t}/{d}')
        b_new_count += 1
        records.append(dict(
            task=t, design=d, pool='b_s414_n32', stratum=r.get('round', 'p6_b_targeted'),
            request_id=rid, outcome='SOLVED', feasible=feas,
            fuel_kg=None if math.isnan(fuel) else fuel,
            violation=viol, codes=list(r.get('codes') or []),
            g4=[float(val) for val in g4],
            margin_status=margin_status, x=x_vec,
        ))

    # Build unified flat arrays across all 1,100 records (16 source tasks)
    n_all = len(records)
    all_tasks = np.array([r['task'] for r in records])
    all_designs = np.array([r['design'] for r in records])
    all_pools = np.array([r['pool'] for r in records])
    all_strata = np.array([r['stratum'] for r in records])
    all_rids = np.array([r['request_id'] for r in records])
    all_X = np.stack([r['x'] for r in records], axis=0)
    all_T = np.stack([tasks_table[r['task']]['tau_vec'] for r in records], axis=0)
    all_feas = np.array([r['feasible'] for r in records], dtype=bool)
    all_Y = np.array([math.nan if r['fuel_kg'] is None else float(r['fuel_kg']) for r in records], dtype=np.float64)
    all_V = np.array([float(r['violation']) for r in records], dtype=np.float64)
    all_G4 = np.array(
        [[math.nan if v is None else float(v) for v in r['g4']] for r in records],
        dtype=np.float64,
    )

    # Per-task 4-class constraint audit table
    per_task_audit = {}
    for t in TASKS_16:
        mask = all_tasks == t
        sub_f = all_feas[mask]
        sub_y = all_Y[mask]
        sub_g4 = all_G4[mask]
        sub_v = all_V[mask]
        c_stats = {}
        for ci, cname in enumerate(CONSTRAINT_NAMES):
            col = sub_g4[:, ci]
            fin = np.isfinite(col)
            n_fin = int(fin.sum())
            n_miss = int((~fin).sum())
            n_viol = int((col[fin] > 0.0).sum()) if n_fin else 0
            # Dominant (strictly worst violated class among infeasible points)
            c_stats[cname] = dict(
                n_finite=n_fin,
                n_missing=n_miss,
                n_violated=n_viol,
                viol_rate=(n_viol / n_fin) if n_fin else None,
                min_g=float(np.min(col[fin])) if n_fin else None,
                median_g=float(np.median(col[fin])) if n_fin else None,
                max_g=float(np.max(col[fin])) if n_fin else None,
            )
        # Active dominant constraint on infeasible records
        dom_counts = {cn: 0 for cn in CONSTRAINT_NAMES}
        multi_viol = 0
        for row_f, row_g in zip(sub_f, sub_g4):
            if row_f:
                continue
            fin_idx = [ci for ci in range(4) if np.isfinite(row_g[ci])]
            if not fin_idx:
                continue
            viol_classes = [ci for ci in fin_idx if row_g[ci] > 0.0]
            if len(viol_classes) > 1:
                multi_viol += 1
            worst = max(fin_idx, key=lambda ci: row_g[ci])
            dom_counts[CONSTRAINT_NAMES[worst]] += 1

        per_task_audit[t] = dict(
            n_valid=int(mask.sum()),
            n_feasible=int(sub_f.sum()),
            n_infeasible=int((~sub_f).sum()),
            feasible_rate=float(sub_f.mean()) if mask.any() else None,
            best_fuel_kg=float(np.nanmin(sub_y)) if np.isfinite(sub_y).any() else None,
            median_fuel_kg=float(np.nanmedian(sub_y)) if np.isfinite(sub_y).any() else None,
            min_infeasible_violation=float(np.min(sub_v[~sub_f])) if (~sub_f).any() else None,
            constraints=c_stats,
            dominant_infeasible_constraint=dom_counts,
            multi_constraint_infeasible_count=multi_viol,
        )

    npz_out = VAL_DIR / 'stage1_unified_dataset.npz'
    if save:
        np.savez_compressed(
            npz_out,
            # 8x80 structured grid
            X8=X8, Y8=Y8, V8=V8, G8=G8,
            tasks8=np.array(TASKS_8), designs80=np.array(C80_DESIGNS),
            # 16-task unified flat dataset (1,100 records)
            tasks=all_tasks, designs=all_designs, pools=all_pools,
            strata=all_strata, request_ids=all_rids,
            X=all_X, T=all_T, feasible=all_feas, Y=all_Y, V=all_V, G4=all_G4,
            constraint_names=np.array(CONSTRAINT_NAMES),
        )

    audit = dict(
        schema='msca1_stage1_data_audit_v1',
        generated_at=now_iso(),
        p6_expected_index_sha=EXPECTED_P6_INDEX_SHA,
        p6_actual_index_sha=actual_index_sha,
        inputs_sha256={
            'p6_v03_pool.npz': sha_file(npz_path),
            'p6_data_records.json': sha_file(p6_recs_path),
            'p6_b_audit.json': sha_file(p6_b_audit_path),
            'p6_b_new_runs_audit.json': sha_file(p6_b_new_path),
            'tasks.csv': sha_file(P6_DIR / 'tables' / 'tasks.csv'),
        },
        totals=dict(
            n_total_valid=n_all,
            n_total_feasible=int(all_feas.sum()),
            n_total_infeasible=int((~all_feas).sum()),
            n_c80_s1_8=640,
            n_c80_feasible=int(np.isfinite(Y8).sum()),
            n_b_ext_428=b_count,
            n_b_s414_n32=b_new_count,
            n_b_total=b_count + b_new_count,
            n_b_feasible=int(all_feas[all_pools != 'c80_s1_8'].sum()),
            n_numerical_failures=len(numerical_failures),
            n_full_4class=int(np.isfinite(all_G4).all(axis=1).sum()),
            n_partial_or_missing_margins=len(partial_margin_records),
        ),
        partial_margin_records=partial_margin_records,
        numerical_failures=numerical_failures,
        per_task=per_task_audit,
        unified_npz_sha256=sha_file(npz_out) if save else None,
        errors=errors,
    )
    if save:
        (VAL_DIR / 'stage1_data_audit.json').write_text(
            json.dumps(audit, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
        )
    if errors:
        raise RuntimeError(f'Data audit failed with {len(errors)} errors: {errors[:5]}')
    return audit


if __name__ == '__main__':
    aud = build_unified_audit(save=True)
    print(json.dumps({
        'index_sha_match': aud['p6_actual_index_sha'] == aud['p6_expected_index_sha'],
        'totals': aud['totals'],
        'partial_margin_records': aud['partial_margin_records'],
        'errors': aud['errors'],
    }, ensure_ascii=False, indent=2))
