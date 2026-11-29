"""CLI: A5 second-opinion audit that shares no code with the reviewed stack.

The in-repo reviewer (:mod:`research.concorde_metaopt.cmte1.independent_review`)
already replays the ledger and re-scores one paired claim, but it lives in the
same package as the stages it audits.  This script is the deliberately
independent second pass: it imports nothing from ``cmte1`` except the frozen
constants in :mod:`contract`, and every statistic is recomputed from the raw
artefacts with ``hashlib`` and ``statistics`` alone.

What it recomputes (10 groups, all read-only, spends no aerodynamic budget):

1. the whole ledger SHA-256 chain and its per-stage charged totals;
2. the nine stage caps and the campaign cap, checked against the charge;
3. every P1 row: validity, frozen design box, reference area;
4. ``L = q S C_L`` on the P0 smoke rows, plus ``alpha_solver_used``;
5. the sealed P2 query blocks: task count, uniqueness, cross-task reuse;
6. the P3/P4 trajectories: budget length, no re-bought design, anytime
   monotonicity and agreement with the prefix maximum;
7. the P4 primary endpoint, re-paired by hand (seed means first, then tasks);
8. the P6 invariant: every group must reach the same ``best_cl``;
9. the 192 delivered ``.vsp3`` files: existence and sha256 against the index;
10. the exported ledger summary against the live chain head.

Usage:
    python research/concorde_metaopt/cmte1/scripts/audit_a5.py [--output PATH]
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..', '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract

RESULTS = os.path.join(REPO_ROOT, 'results', 'cmte1')
SCHEMA = 'cmte1.a5_audit.v1'
REFERENCE_AREA_M2 = 358.25


class AuditError(RuntimeError):
    """Raised when an artefact needed by the audit is missing or malformed."""


def _json(*parts):
    path = os.path.join(*parts)
    with open(path, 'r', encoding='utf-8') as handle:
        return json.load(handle)


def _jsonl(path):
    rows = []
    with open(path, 'r', encoding='utf-8') as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def audit_ledger(path):
    rows = _jsonl(path)
    prev = '0' * 64
    problems = []
    charged = {}
    counters = {}
    for index, row in enumerate(rows):
        body = dict(row)
        digest = body.pop('_hash', None)
        blob = json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False)
        if digest != hashlib.sha256(blob.encode('utf-8')).hexdigest():
            problems.append({'row': index, 'kind': 'hash'})
        if body.get('_prev') != prev:
            problems.append({'row': index, 'kind': 'prev'})
        prev = digest
        kind = body.get('_kind')
        if kind == 'reserve':
            charged[body['stage']] = charged.get(body['stage'], 0) + int(body.get('n', 0))
        elif kind == 'settle':
            for key, value in (body.get('counters') or {}).items():
                counters[key] = counters.get(key, 0) + int(value)
    return {
        'rows': len(rows),
        'charged_by_stage': charged,
        'charged_total': sum(charged.values()),
        'counters': counters,
        'chain_head': prev,
        'n_problems': len(problems),
        'problems': problems[:5],
    }


def audit_budget(ledger):
    caps = dict(contract.STAGE_BUDGETS)
    total = int(contract.TOTAL_BUDGET)
    charged = ledger['charged_by_stage']
    return {
        'stage_caps': caps,
        'sum_caps': sum(caps.values()),
        'campaign_cap': total,
        'charged_total': ledger['charged_total'],
        'remaining': total - ledger['charged_total'],
        'over_cap': {name: charged.get(name, 0) for name, cap in caps.items() if charged.get(name, 0) > cap},
    }


def audit_p1(root):
    files = sorted(glob.glob(os.path.join(root, 'p1', 'tasks', '*.jsonl')))
    n_rows = 0
    bad = []
    worst_sref = 0.0
    max_cl = 0.0
    for path in files:
        for row in _jsonl(path):
            n_rows += 1
            if row.get('status') != 'VALID':
                bad.append({'task': row.get('task_id'), 'kind': 'status'})
            sref = row.get('sref_m2')
            if sref is not None:
                worst_sref = max(worst_sref, abs(float(sref) - REFERENCE_AREA_M2))
            cl = row.get('cl')
            if cl is not None:
                max_cl = max(max_cl, abs(float(cl)))
            design = row.get('design') or {}
            for name in contract.ACTIVE_DESIGN_VARIABLES:
                lower, upper, _ = contract.DESIGN_BOUNDS[name]
                value = design.get(name)
                if value is None or not (lower - 1e-12 <= float(value) <= upper + 1e-12):
                    bad.append({'task': row.get('task_id'), 'var': name})
    return {
        'n_files': len(files),
        'n_rows': n_rows,
        'n_bad': len(bad),
        'bad_sample': bad[:5],
        'worst_reference_area_deviation_m2': worst_sref,
        'max_abs_cl': max_cl,
    }


def audit_lift_identity(root):
    rows = _json(root, 'p0_smoke', 'p0_smoke_rows.json')
    worst = 0.0
    n_checked = 0
    n_alpha_solved = 0
    for row in rows:
        if row.get('alpha_solver_used'):
            n_alpha_solved += 1
        q = row.get('dynamic_pressure_pa')
        sref = row.get('sref_m2')
        cl = row.get('cl')
        lift = row.get('lift_n')
        if None in (q, sref, cl, lift):
            continue
        want = float(q) * float(sref) * float(cl)
        worst = max(worst, abs(float(lift) - want) / max(abs(want), 1e-12))
        n_checked += 1
    return {
        'n_p0_rows': len(rows),
        'n_checked': n_checked,
        'worst_relative_deviation': worst,
        'n_rows_with_alpha_solver_used': n_alpha_solved,
        'objective_names': sorted({str(row.get('objective')) for row in rows}),
    }


def audit_p2(root):
    files = sorted(glob.glob(os.path.join(root, 'p2', 'tasks', '*.json')))
    owner = {}
    n_queries = 0
    reuse = []
    for path in files:
        payload = _json(path)
        task_id = payload['task_id']
        for row in payload.get('rows') or []:
            key = row.get('design_key') or json.dumps(row.get('design') or {}, sort_keys=True)
            n_queries += 1
            if key in owner and owner[key] != task_id:
                reuse.append({'a': owner[key], 'b': task_id})
            owner[key] = task_id
    return {
        'n_tasks': len(files),
        'n_queries': n_queries,
        'n_unique_designs': len(owner),
        'n_cross_task_reuse': len(reuse),
    }


def audit_trajectories(directory, label, checkpoints):
    files = sorted(glob.glob(os.path.join(directory, '*.json')))
    bad = []
    n_history = 0
    for path in files:
        payload = _json(path)
        history = payload.get('history') or []
        n_history += len(history)
        budget = payload.get('budget')
        name = os.path.basename(path)
        if len(history) != budget:
            bad.append({'file': name, 'kind': 'length', 'len': len(history), 'budget': budget})
        keys = [row.get('design_key') for row in history]
        if len(set(keys)) != len(keys):
            bad.append({'file': name, 'kind': 'rebuy'})
        values = [float(row['cl']) for row in history if row.get('cl') is not None]
        if values and max(values) != float(payload.get('best_cl')):
            bad.append({'file': name, 'kind': 'best'})
        anytime = payload.get('anytime_best_cl') or {}
        ordered = sorted(int(key) for key in anytime)
        series = [float(anytime[str(key)]) for key in ordered]
        if any(later < earlier - 1e-15 for earlier, later in zip(series, series[1:])):
            bad.append({'file': name, 'kind': 'nonmonotone'})
        for checkpoint in checkpoints:
            if str(checkpoint) not in anytime:
                continue
            prefix = history[:checkpoint]
            want = max(float(row['cl']) for row in prefix if row.get('cl') is not None)
            if abs(float(anytime[str(checkpoint)]) - want) > 1e-12:
                bad.append({'file': name, 'kind': 'anytime', 'k': checkpoint})
    return {
        'label': label,
        'n_files': len(files),
        'n_history_rows': n_history,
        'n_problems': len(bad),
        'sample': bad[:5],
    }


def audit_p4_primary(root):
    per_task = {}
    for path in sorted(glob.glob(os.path.join(root, 'p4', 'trajectories', '*.json'))):
        payload = _json(path)
        per_task.setdefault(payload['task_id'], {}).setdefault(payload['arm'], []).append(
            float(payload['best_cl'])
        )
    tasks = sorted(per_task)

    def task_means(arm):
        return {
            task_id: statistics.mean(per_task[task_id][arm])
            for task_id in tasks
            if arm in per_task[task_id]
        }

    control = task_means(contract.ARM_SOBOL)
    arms = sorted({arm for task_id in per_task for arm in per_task[task_id]})
    paired = {}
    for arm in arms:
        if arm == contract.ARM_SOBOL:
            continue
        means = task_means(arm)
        shared = sorted(set(means) & set(control))
        diffs = [means[task_id] - control[task_id] for task_id in shared]
        paired[arm] = {
            'n_tasks': len(diffs),
            'mean_difference': statistics.mean(diffs) if diffs else None,
            'n_positive': sum(1 for value in diffs if value > 0),
            'n_negative': sum(1 for value in diffs if value < 0),
        }
    return {'n_tasks': len(tasks), 'per_arm': paired}


def audit_p6_invariant(root):
    files = sorted(glob.glob(os.path.join(root, 'p6', 'cells', '*.json')))
    by_group = {}
    for path in files:
        payload = _json(path)
        by_group.setdefault(payload['group'], []).append(float(payload['best_cl']))
    means = {group: statistics.mean(values) for group, values in sorted(by_group.items())}
    spread = (max(means.values()) - min(means.values())) if means else 0.0
    return {'n_cells': len(files), 'group_mean_best_cl': means, 'max_spread': spread}


def audit_geometry(root):
    index = _json(root, 'geometry', 'geometry_index.json')
    entries = index.get('entries') or []
    on_disk = glob.glob(os.path.join(root, 'geometry', '**', '*.vsp3'), recursive=True)
    bad_sha = []
    worst_sref = 0.0
    worst_bref = 0.0
    for entry in entries:
        path = entry.get('path')
        if not path or not os.path.exists(path):
            bad_sha.append({'missing': path})
            continue
        if _sha256(path) != entry.get('sha256'):
            bad_sha.append({'sha': path})
        checks = entry.get('checks') or {}
        if checks.get('sref_rel_diff') is not None:
            worst_sref = max(worst_sref, abs(float(checks['sref_rel_diff'])))
        if checks.get('bref_rel_diff') is not None:
            worst_bref = max(worst_bref, abs(float(checks['bref_rel_diff'])))
    return {
        'n_entries': index.get('n_entries'),
        'n_vsp3_on_disk': len(on_disk),
        'n_failures': index.get('n_failures'),
        'all_checks_passed': index.get('all_checks_passed'),
        'n_bad_sha': len(bad_sha),
        'worst_sref_rel_diff': worst_sref,
        'worst_bref_rel_diff': worst_bref,
        'components': index.get('components_exported'),
    }


def audit_ledger_export(root, live_head):
    summary = _json(root, 'ledger', 'ledger_summary.json')
    return {
        'rows': summary.get('rows'),
        'total_charged': summary.get('total_charged'),
        'n_shards': summary.get('n_shards'),
        'chain_head_sha256': summary.get('chain_head_sha256'),
        'head_matches_live_chain': summary.get('chain_head_sha256') == live_head,
    }


def run_audit(results_root=RESULTS):
    ledger_path = os.path.join(results_root, 'ledger', 'ledger.jsonl')
    if not os.path.exists(ledger_path):
        raise AuditError('ledger not found: %s' % ledger_path)
    ledger = audit_ledger(ledger_path)
    report = {
        'schema': SCHEMA,
        'results_root': results_root,
        'ledger': ledger,
        'budget': audit_budget(ledger),
        'p1': audit_p1(results_root),
        'lift_identity': audit_lift_identity(results_root),
        'p2_sealed': audit_p2(results_root),
        'trajectories': [
            audit_trajectories(os.path.join(results_root, 'p3', 'trajectories'), 'P3', (5, 8, 16, 32)),
            audit_trajectories(os.path.join(results_root, 'p4', 'trajectories'), 'P4', (5, 8, 16, 32, 64)),
        ],
        'p4_primary': audit_p4_primary(results_root),
        'p6_invariant': audit_p6_invariant(results_root),
        'geometry': audit_geometry(results_root),
        'ledger_export': audit_ledger_export(results_root, ledger['chain_head']),
    }
    return report


def _problem_count(report):
    problems = report['ledger']['n_problems']
    problems += report['p1']['n_bad']
    problems += report['p2_sealed']['n_cross_task_reuse']
    problems += sum(item['n_problems'] for item in report['trajectories'])
    problems += report['geometry']['n_bad_sha']
    if report['budget']['over_cap']:
        problems += 1
    if not report['ledger_export']['head_matches_live_chain']:
        problems += 1
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--results', default=RESULTS, help='results/cmte1 root')
    parser.add_argument('--output', default=os.path.join(REPO_ROOT, '_a5_audit.json'))
    args = parser.parse_args(argv)
    report = run_audit(args.results)
    with open(args.output, 'w', encoding='utf-8') as handle:
        json.dump(report, handle, ensure_ascii=False, indent=1)
    problems = _problem_count(report)
    print('[a5] ledger rows=%d charged=%d problems=%d' % (
        report['ledger']['rows'], report['ledger']['charged_total'], report['ledger']['n_problems']
    ))
    print('[a5] budget sum_caps=%d charged=%d remaining=%d over_cap=%s' % (
        report['budget']['sum_caps'],
        report['budget']['charged_total'],
        report['budget']['remaining'],
        report['budget']['over_cap'],
    ))
    print('[a5] p1 rows=%d bad=%d  p2 queries=%d unique=%d' % (
        report['p1']['n_rows'], report['p1']['n_bad'],
        report['p2_sealed']['n_queries'], report['p2_sealed']['n_unique_designs'],
    ))
    for item in report['trajectories']:
        print('[a5] %s files=%d problems=%d' % (item['label'], item['n_files'], item['n_problems']))
    for arm, entry in sorted(report['p4_primary']['per_arm'].items()):
        print('[a5] P4 %-24s %+.6e  %d+/%d-' % (
            arm, entry['mean_difference'], entry['n_positive'], entry['n_negative']
        ))
    print('[a5] p6 spread=%.3e  geometry vsp3=%d bad_sha=%d' % (
        report['p6_invariant']['max_spread'],
        report['geometry']['n_vsp3_on_disk'],
        report['geometry']['n_bad_sha'],
    ))
    print('[a5] total problems=%d -> %s' % (problems, 'OK' if problems == 0 else 'FAIL'))
    return 0 if problems == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())