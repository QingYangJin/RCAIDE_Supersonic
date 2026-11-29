'''CLI: secondary factor analyses for P5, P6 and P7.

The report layer plots the frozen stages; this module answers the questions a
reader asks next, and writes them to one JSON artefact so the receipt can quote
exact numbers instead of prose:

* P5 - does a learned warm start survive a change of optimiser?  Every contrast
  is paired inside one backend; DE and PSO results are never pooled into one
  absolute number.
* P6 - factorial decomposition of route B: warm start A, policy meta objective
  B, their interaction, and the two named ablations against the full group.
* P7 - numeric resolution: 20x10 against 28x14 lattice, ranking agreement,
  determinism, and how the arm bests compare with the random and boundary
  controls that cost the same budget.

Nothing here spends aerodynamic budget: every number is recomputed from the
stage artefacts the frozen matrices already wrote.

Usage:
    python research/concorde_metaopt/cmte1/scripts/analyse_factors.py
'''

from __future__ import annotations

import glob
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..', '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import p5_backends
from research.concorde_metaopt.cmte1 import stats as stats_mod

RESULTS = os.path.join(REPO_ROOT, 'results', 'cmte1')
SCHEMA = 'cmte1.factor_analysis.v1'
P5_CONTROL = 'SOBOL'
P6_CONTROL = 'A0_B0'
P6_FULL = 'A1_B1'
P5_CHECKPOINTS = tuple(int(value) for value in p5_backends.ANYTIME_MARKS)
RANDOM_KEY = 'RANDOM'
BOUNDARY_KEY = 'BOUNDARY'


class FactorError(RuntimeError):
    '''Raised when an artefact the analysis needs is missing or malformed.'''


def _read_json(path):
    with open(path, 'r', encoding='utf-8') as handle:
        return json.load(handle)


def _mean(values):
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return None
    return float(np.mean(clean))


def _paired_entry(comparison, arm):
    payload = comparison['comparisons'].get(arm)
    if payload is None:
        return None
    return {
        'mean_difference': payload['mean_difference'],
        'ci_lower': payload['bootstrap']['lower'],
        'ci_upper': payload['bootstrap']['upper'],
        'n_positive': payload['n_positive'],
        'n_negative': payload['n_negative'],
        'p_value_holm': payload['p_value_holm'],
        'n_tasks': payload['n_tasks'],
    }


def _contrast(differences):
    '''Summarise one per-task contrast dict the way the paired tables do.'''
    summary = stats_mod.paired_summary(differences)
    summary['bootstrap'] = stats_mod.bootstrap_interval(differences, resamples=4000)
    summary['p_value_raw'] = stats_mod.paired_permutation_p_value(differences, resamples=4000)
    return summary


def _task_means(rows, value_key):
    '''Average repeats inside a task, keyed by (task_id, arm).'''
    buckets = {}
    for row in rows:
        value = row.get(value_key)
        if value is None:
            continue
        buckets.setdefault((str(row['task_id']), str(row['arm'])), []).append(float(value))
    return {key: float(np.mean(values)) for key, values in buckets.items()}


def p5_analysis(payload):
    '''Within-backend paired contrasts of the three initialisers.'''
    rows = payload.get('rows') or []
    if not rows:
        raise FactorError('P5 summary carries no rows')
    budget = int(payload.get('budget') or p5_backends.BUDGET)
    flat = []
    for row in rows:
        area = stats_mod.anytime_area(
            row.get('anytime_best_cl') or {},
            int(row.get('budget') or budget),
            checkpoints=P5_CHECKPOINTS,
        )
        flat.append(
            {
                'task_id': row['task_id'],
                'backend': row.get('backend'),
                'arm': row['method'],
                'seed': row.get('seed'),
                'best_cl': row.get('best_cl'),
                'anytime_area': area,
            }
        )
    backends = {}
    for backend in contract.P5_BACKENDS:
        subset = [row for row in rows if str(row.get('backend')) == backend]
        if not subset:
            continue
        local = [row for row in flat if str(row.get('backend')) == backend]
        best = stats_mod.compare_arms(
            local, value_key='best_cl', control=P5_CONTROL, resamples=4000
        )
        area = stats_mod.compare_arms(
            local, value_key='anytime_area', control=P5_CONTROL, resamples=4000
        )
        methods = {}
        for method in contract.P5_METHODS:
            bucket = [row for row in local if row['arm'] == method]
            if not bucket:
                continue
            methods[method] = {
                'n_cells': len(bucket),
                'best_cl_mean': _mean([row['best_cl'] for row in bucket]),
                'anytime_area_mean': _mean([row['anytime_area'] for row in bucket]),
            }
        backends[backend] = {
            'n_cells': len(subset),
            'methods': methods,
            'paired_best_cl_vs_sobol': {
                arm: _paired_entry(best, arm) for arm in best['comparisons']
            },
            'paired_anytime_area_vs_sobol': {
                arm: _paired_entry(area, arm) for arm in area['comparisons']
            },
        }
    # Sign agreement across optimisers: does CMTE - SOBOL keep the same sign?
    # Each backend is summarised on its own cells, then the two signs are compared.
    consistency = {'contrasts': {}, 'n_tasks': 0}
    for treatment in (contract.ARM_CMTE, contract.ARM_COND_JT):
        entries = []
        for task_id in sorted({row['task_id'] for row in flat}):
            record = {'task_id': task_id}
            complete = True
            for backend in contract.P5_BACKENDS:
                subset = [row for row in rows if str(row.get('backend')) == backend]
                tasks_here = {row['task_id'] for row in subset}
                if task_id not in tasks_here:
                    complete = False
                    break
                cell = [
                    row for row in flat
                    if row['task_id'] == task_id
                    and row['arm'] == treatment
                    and str(row.get('backend')) == backend
                ]
                control = [
                    row for row in flat
                    if row['task_id'] == task_id
                    and row['arm'] == P5_CONTROL
                    and str(row.get('backend')) == backend
                ]
                if not cell or not control:
                    complete = False
                    break
                record[backend] = _mean([row['best_cl'] for row in cell]) - _mean(
                    [row['best_cl'] for row in control]
                )
            if not complete:
                continue
            values = [record[backend] for backend in contract.P5_BACKENDS]
            # A backend that lands on exactly the control value carries no sign;
            # it is recorded as a tie instead of being folded into agreement.
            signs = [0 if abs(value) <= 1e-12 else (1 if value > 0 else -1) for value in values]
            non_zero = [sign for sign in signs if sign != 0]
            # Agreement means every backend shows the same non-zero direction.  A
            # backend pinned exactly on the control is a tie, neither agreement nor
            # disagreement, so it never counts as survival of the ranking.
            record['same_sign'] = len(non_zero) == len(values) and len(set(non_zero)) == 1
            record['all_tied'] = not non_zero
            entries.append(record)
        if entries:
            consistency['contrasts']['%s_MINUS_%s' % (treatment, P5_CONTROL)] = {
                'n_tasks': len(entries),
                'n_same_sign': int(sum(1 for entry in entries if entry['same_sign'])),
                'n_all_tied': int(sum(1 for entry in entries if entry['all_tied'])),
                'mean_by_backend': {
                    backend: _mean([entry[backend] for entry in entries])
                    for backend in contract.P5_BACKENDS
                },
                'rows': entries,
            }
            consistency['n_tasks'] = len(entries)
    return {
        'budget': budget,
        'repeats': payload.get('repeats'),
        'n_cells': len(rows),
        'backends': backends,
        'optimizer_consistency': consistency,
    }

def _p6_cells(root):
    '''Read the frozen P6 cell files, one per (task, group, seed).'''
    paths = sorted(glob.glob(os.path.join(root, 'cells', '*.json')))
    if not paths:
        raise FactorError('no P6 cells under %s' % (root,))
    cells = []
    for path in paths:
        payload = _read_json(path)
        anytime = payload.get('anytime_best_cl') or {}
        area = stats_mod.anytime_area(
            anytime,
            int(payload.get('budget') or contract.ROUTE_B_BUDGET),
            checkpoints=tuple(int(p) for p in contract.ROUTE_A_CHECKPOINTS),
        )
        cells.append(
            {
                'task_id': str(payload['task_id']),
                'group': str(payload['group']),
                'seed': int(payload.get('seed') or 0),
                'best_cl': payload.get('best_cl'),
                'suffix_return': payload.get('suffix_return'),
                'prefix_return': payload.get('prefix_return'),
                'anytime_area': area,
            }
        )
    return cells


def _p6_task_means(cells, value_key):
    buckets = {}
    for cell in cells:
        value = cell.get(value_key)
        if value is None:
            continue
        buckets.setdefault((cell['task_id'], cell['group']), []).append(float(value))
    return {key: float(np.mean(values)) for key, values in buckets.items()}


def p6_analysis(summary, root):
    '''A/B factorial and the two named ablations, paired on tasks.'''
    cells = _p6_cells(root)
    groups = list(contract.ROUTE_B_GROUPS)
    best = _p6_task_means(cells, 'best_cl')
    area = _p6_task_means(cells, 'anytime_area')
    suffix = _p6_task_means(cells, 'suffix_return')
    tasks = sorted({cell['task_id'] for cell in cells})

    def _paired(left, right, store, task_ids):
        out = {}
        for task_id in task_ids:
            a = store.get((task_id, left))
            b = store.get((task_id, right))
            if a is None or b is None:
                continue
            out[task_id] = float(a) - float(b)
        return out

    def _block(left, right, metric='best_cl'):
        store = {'best_cl': best, 'anytime_area': area, 'suffix_return': suffix}[metric]
        differences = _paired(left, right, store, tasks)
        if not differences:
            return None
        return _contrast(differences)

    factor = {
        'A_warm_start_vs_none': _block(groups[1], groups[0]),
        'B_policy_meta_vs_none': _block(groups[2], groups[0]),
        'AB_full_vs_base': _block(groups[3], groups[0]),
        'AB_full_vs_A_only': _block(groups[3], groups[1]),
        'AB_full_vs_B_only': _block(groups[3], groups[2]),
        'AB_full_vs_no_target_adaptation': _block(groups[3], groups[4]),
        'AB_full_vs_supervised_policy': _block(groups[3], groups[5]),
    }
    interaction = {}
    for metric, store in (('best_cl', best), ('anytime_area', area), ('suffix_return', suffix)):
        values = {}
        for task_id in tasks:
            base = store.get((task_id, groups[0]))
            a_only = store.get((task_id, groups[1]))
            b_only = store.get((task_id, groups[2]))
            full = store.get((task_id, groups[3]))
            if None in (base, a_only, b_only, full):
                continue
            values[task_id] = (float(full) - float(a_only)) - (float(b_only) - float(base))
        interaction[metric] = _contrast(values) if values else None
    per_group = {}
    for group in groups:
        bucket = [cell for cell in cells if cell['group'] == group]
        per_group[group] = {
            'n_cells': len(bucket),
            'n_tasks': len({cell['task_id'] for cell in bucket}),
            'best_cl_mean': _mean([cell['best_cl'] for cell in bucket]),
            'anytime_area_mean': _mean([cell['anytime_area'] for cell in bucket]),
            'suffix_return_mean': _mean([cell['suffix_return'] for cell in bucket]),
            'prefix_return_mean': _mean([cell['prefix_return'] for cell in bucket]),
        }
    def _factor_block(metric):
        store = {'best_cl': best, 'anytime_area': area, 'suffix_return': suffix}[metric]
        return {
            'A_warm_start_vs_none': _block(groups[1], groups[0], metric),
            'B_policy_meta_vs_none': _block(groups[2], groups[0], metric),
            'AB_full_vs_base': _block(groups[3], groups[0], metric),
            'AB_full_vs_A_only': _block(groups[3], groups[1], metric),
            'AB_full_vs_B_only': _block(groups[3], groups[2], metric),
            'AB_full_vs_no_target_adaptation': _block(groups[3], groups[4], metric),
            'AB_full_vs_supervised_policy': _block(groups[3], groups[5], metric),
        }

    area_factor = _factor_block('anytime_area')
    suffix_factor = _factor_block('suffix_return')
    for block_map in (factor, area_factor):
        holm_names = [name for name, block in block_map.items() if block is not None]
        if holm_names:
            adjusted = stats_mod.holm_adjust([block_map[name]['p_value_raw'] for name in holm_names])
            for name, p_holm in zip(holm_names, adjusted['adjusted']):
                block_map[name]['p_value_holm'] = float(p_holm)
    return {
        'n_cells': len(cells),
        'n_tasks': len(tasks),
        'groups': groups,
        'per_group': per_group,
        'paired_contrasts': factor,
        'paired_contrasts_anytime_area': area_factor,
        'paired_contrasts_suffix_return': suffix_factor,
        'interaction': interaction,
        'training': (summary or {}).get('training'),
    }

def _p7_tables(root):
    paths = sorted(glob.glob(os.path.join(root, 'tasks', '*.json')))
    if not paths:
        raise FactorError('no P7 task tables under %s' % (root,))
    tables = {}
    for path in paths:
        task_id = os.path.splitext(os.path.basename(path))[0]
        tables[task_id] = _read_json(path)
    return tables


def _p7_control_rows(root):
    '''Rebuild the per-task RANDOM and BOUNDARY best CL from the recorded summary rows.'''
    path = os.path.join(root, 'p7_stage_summary.json')
    if not os.path.exists(path):
        return []
    payload = _read_json(path)
    rows = []
    for row in payload.get('rows') or []:
        kind = str(row.get('control_kind'))
        if kind not in (RANDOM_KEY, BOUNDARY_KEY):
            continue
        value = row.get('cl')
        if value is None or str(row.get('status')) != contract.STATUS_VALID:
            continue
        rows.append({'task_id': str(row['task_id']), 'arm': kind, 'cl': float(value), 'design': row.get('design')})
    return rows


def p7_analysis(root):
    '''Lattice resolution, ranking agreement and the equal-budget controls.'''
    tables = _p7_tables(root)
    first = '%dx%d' % (20, 10)
    second = '%dx%d' % (28, 14)
    arms = list(contract.ROUTE_A_ARMS)
    tasks = sorted(tables)
    paired = []
    per_arm = {}
    ranking = {
        'n_tasks': 0,
        'n_same_order': 0,
        'n_kendall_undefined': 0,
        'n_spearman_undefined': 0,
        'kendall_tau_mean': None,
        'spearman_mean': None,
    }
    taus = []
    rhos = []
    determinism = {'n_checked': 0, 'n_identical': 0, 'worst_abs_gap': None}
    gap = 0.0
    for task_id in tasks:
        table = tables[task_id]
        configs = [arm for arm in arms if arm in table]
        for arm in configs:
            entry = table[arm]
            values = entry.get('cl_by_lattice') or {}
            a = values.get(first)
            b = values.get(second)
            if a is not None and b is not None:
                paired.append({'task_id': task_id, 'arm': arm, 'production': float(a), 'verification': float(b)})
                per_arm.setdefault(arm, {'production': [], 'verification': [], 'delta': []})
                per_arm[arm]['production'].append(float(a))
                per_arm[arm]['verification'].append(float(b))
                per_arm[arm]['delta'].append(float(b) - float(a))
            repeat = values.get('repeat')
            deterministic = entry.get('deterministic')
            if repeat is not None and a is not None:
                determinism['n_checked'] += 1
                current = abs(float(repeat) - float(a))
                gap = max(gap, current)
                if current <= 1e-12:
                    determinism['n_identical'] += 1
        production_order = sorted(configs, key=lambda arm: -(table[arm]['cl_by_lattice'].get(first) or -1e9))
        verification_order = sorted(configs, key=lambda arm: -(table[arm]['cl_by_lattice'].get(second) or -1e9))
        if production_order == verification_order:
            ranking['n_same_order'] += 1
        ranking['n_tasks'] += 1
        if len(configs) >= 3:
            ranks_a = _ranks([table[arm]['cl_by_lattice'].get(first) for arm in configs])
            ranks_b = _ranks([table[arm]['cl_by_lattice'].get(second) for arm in configs])
            tau = _kendall(ranks_a, ranks_b)
            if tau is None:
                ranking['n_kendall_undefined'] += 1
            else:
                taus.append(tau)
            if np.std(ranks_a) > 0.0 and np.std(ranks_b) > 0.0:
                rhos.append(float(np.corrcoef(ranks_a, ranks_b)[0, 1]))
            else:
                # all arms tie on one of the two lattices: the rank correlation is
                # mathematically undefined, so it must not become a NaN in the JSON.
                ranking['n_spearman_undefined'] += 1
    determinism['worst_abs_gap'] = gap
    if taus:
        ranking['kendall_tau_mean'] = float(np.mean(taus))
    if rhos:
        ranking['spearman_mean'] = float(np.mean(rhos))
    per_arm_out = {
        arm: {
            'n_tasks': len(bucket['production']),
            'production_mean': _mean(bucket['production']),
            'verification_mean': _mean(bucket['verification']),
            'delta_mean': _mean(bucket['delta']),
            'delta_abs_max': float(np.max(np.abs(bucket['delta']))) if bucket['delta'] else None,
        }
        for arm, bucket in per_arm.items()
    }
    resolution = None
    if paired:
        deltas = {'%s|%s' % (row['task_id'], row['arm']): row['verification'] - row['production'] for row in paired}
        resolution = _contrast(deltas)
    controls = {}
    control_rows = _p7_control_rows(root)
    if control_rows:
        by_kind = {}
        for row in control_rows:
            by_kind.setdefault(row['task_id'], {}).setdefault(row['arm'], []).append(row['cl'])
        for task_id, kinds in by_kind.items():
            for kind, values in kinds.items():
                controls.setdefault(kind, []).append(max(values))
        arm_bests = {}
        for task_id in tasks:
            table = tables[task_id]
            values = [
                table[arm]['cl_by_lattice'].get(first)
                for arm in arms
                if arm in table and table[arm]['cl_by_lattice'].get(first) is not None
            ]
            if values:
                arm_bests[task_id] = max(float(value) for value in values)
        if arm_bests:
            controls['ARM_BEST_OVER_ARMS'] = list(arm_bests.values())
        control_out = {}
        for kind, values in controls.items():
            control_out[kind] = {
                'n_tasks': len(values),
                'mean_best_cl': _mean(values),
                'max_best_cl': float(np.max(values)),
                'min_best_cl': float(np.min(values)),
            }
        controls = control_out
    return {
        'n_tasks': len(tasks),
        'lattices': {'production': first, 'verification': second},
        'paired_lattice_delta': resolution,
        'per_arm': per_arm_out,
        'ranking_agreement': ranking,
        'determinism': determinism,
        'controls': controls,
    }


def _ranks(values):
    '''Average ranks, so ties never silently invent an order.'''
    clean = np.asarray([float(value) for value in values], dtype=float)
    order = np.argsort(clean)
    ranks = np.empty(clean.size, dtype=float)
    index = 0
    while index < order.size:
        stop = index
        while stop + 1 < order.size and clean[order[stop + 1]] == clean[order[index]]:
            stop += 1
        average = 0.5 * (index + stop) + 1.0
        for position in range(index, stop + 1):
            ranks[order[position]] = average
        index = stop + 1
    return ranks


def _kendall(ranks_a, ranks_b):
    '''Kendall tau from rank vectors, with ties counted as half concordance.'''
    a = np.asarray(ranks_a, dtype=float)
    b = np.asarray(ranks_b, dtype=float)
    concordant = discordant = 0.0
    for i in range(a.size):
        for j in range(i + 1, a.size):
            product = (a[i] - a[j]) * (b[i] - b[j])
            if product > 0:
                concordant += 1.0
            elif product < 0:
                discordant += 1.0
    total = concordant + discordant
    if total == 0:
        # every pair is tied on at least one lattice: tau is undefined here, so it
        # must not be silently reported as a perfect 1.0 agreement.
        return None
    return float((concordant - discordant) / total)


def analyse(results_root):
    payload = {'schema': SCHEMA}
    p5_summary = os.path.join(results_root, 'p5', 'p5_summary.json')
    if os.path.exists(p5_summary):
        payload['P5'] = p5_analysis(_read_json(p5_summary))
    p6_summary = os.path.join(results_root, 'p6', 'p6_stage_summary.json')
    if os.path.exists(p6_summary):
        payload['P6'] = p6_analysis(_read_json(p6_summary), os.path.join(results_root, 'p6'))
    p7_root = os.path.join(results_root, 'p7')
    if os.path.isdir(os.path.join(p7_root, 'tasks')):
        payload['P7'] = p7_analysis(p7_root)
    if len(payload) == 1:
        raise FactorError('no P5, P6 or P7 artefacts under %s' % (results_root,))
    return payload


def main(argv):
    payload = analyse(RESULTS)
    out_dir = os.path.join(RESULTS, 'report')
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, 'factor_analysis.json')
    with open(path, 'w', encoding='utf-8', newline='\n') as handle:
        handle.write(json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False))
        handle.write('\n')
    print('[factors] wrote %s' % path)
    for stage in ('P5', 'P6', 'P7'):
        section = payload.get(stage)
        if section is None:
            print('[factors] %s skipped (artefact missing)' % stage)
            continue
        print('[factors] %s analysed' % stage)
    return path


if __name__ == '__main__':
    main(sys.argv)
