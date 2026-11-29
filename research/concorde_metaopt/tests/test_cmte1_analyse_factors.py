"""Tests for the P5/P6/P7 secondary factor analysis CLI.

Uses tempfile.mkdtemp rather than pytest's tmp_path for the reason recorded in
test_cmte1_analyse_route_a.py: the per-user pytest temp root is unreadable here.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile

import pytest

from research.concorde_metaopt.cmte1 import contract

analyse = pytest.importorskip(
    'research.concorde_metaopt.cmte1.scripts.analyse_factors'
)


@pytest.fixture()
def scratch():
    path = tempfile.mkdtemp(prefix='cmte1_factors_')
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _write(path, payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(payload, handle)


def _curve(best):
    # Monotone best-so-far curve, so anytime_area is well defined.
    points = {}
    running = -10.0
    for step in analyse.P5_CHECKPOINTS:
        running = max(running, best - 0.01 * (128 - step) / 128.0)
        points[str(step)] = running
    return points


def _p5_row(task_id, backend, method, *, best, seed=7):
    return {
        'task_id': task_id,
        'backend': backend,
        'method': method,
        'seed': seed,
        'budget': 128,
        'best_cl': best,
        'anytime_best_cl': _curve(best),
        'status': 'VALID',
    }


def test_p5_analysis_keeps_backends_separate():
    rows = []
    for task_id, base in (('tst_01', 0.30), ('tst_02', 0.40)):
        for backend, offset in (('DE', 0.0), ('PSO', 0.10)):
            rows.append(_p5_row(task_id, backend, 'SOBOL', best=base + offset))
            rows.append(_p5_row(task_id, backend, 'COND_JT', best=base + offset + 0.001))
            rows.append(_p5_row(task_id, backend, 'CMTE', best=base + offset + 0.002))
    payload = {'budget': 128, 'repeats': 1, 'rows': rows, 'n_cells': len(rows)}
    out = analyse.p5_analysis(payload)
    assert set(out['backends']) == {'DE', 'PSO'}
    # The DE warm start must not leak into the PSO means.
    assert out['backends']['DE']['methods']['SOBOL']['best_cl_mean'] == pytest.approx(0.35)
    assert out['backends']['PSO']['methods']['SOBOL']['best_cl_mean'] == pytest.approx(0.45)
    contrast = out['optimizer_consistency']['contrasts']['CMTE_MINUS_SOBOL']
    assert contrast['n_tasks'] == 2
    assert contrast['n_same_sign'] == 2
    assert contrast['mean_by_backend']['DE'] == pytest.approx(0.002)
    assert contrast['mean_by_backend']['PSO'] == pytest.approx(0.002)


def test_p5_analysis_treats_an_exact_tie_as_no_sign():
    rows = []
    for task_id in ('tst_01', 'tst_02'):
        for backend, delta in (('DE', 0.002), ('PSO', 0.0)):
            rows.append(_p5_row(task_id, backend, 'SOBOL', best=0.30))
            rows.append(_p5_row(task_id, backend, 'CMTE', best=0.30 + delta))
            rows.append(_p5_row(task_id, backend, 'COND_JT', best=0.30 + delta))
    out = analyse.p5_analysis({'budget': 128, 'repeats': 1, 'rows': rows})
    contrast = out['optimizer_consistency']['contrasts']['CMTE_MINUS_SOBOL']
    assert contrast['n_same_sign'] == 0
    assert contrast['n_all_tied'] == 0


def test_p5_analysis_rejects_an_empty_summary():
    with pytest.raises(analyse.FactorError):
        analyse.p5_analysis({'rows': []})


def _p6_cell(root, task_id, group, *, best, seed=7):
    payload = {
        'task_id': task_id,
        'group': group,
        'seed': seed,
        'budget': 96,
        'best_cl': best,
        'suffix_return': best - 0.05,
        'prefix_return': best - 0.10,
        'anytime_best_cl': {
            '5': best - 0.05,
            '8': best - 0.04,
            '16': best - 0.03,
            '32': best - 0.02,
            '64': best - 0.01,
            '96': best,
        },
    }
    _write(os.path.join(root, 'cells', '%s__%s__%d.json' % (task_id, group, seed)), payload)


def test_p6_analysis_reports_factors_and_interaction(scratch):
    groups = list(contract.ROUTE_B_GROUPS)
    base, a_only, b_only, full = groups[0], groups[1], groups[2], groups[3]
    for task_id in ('tst_01', 'tst_02'):
        _p6_cell(scratch, task_id, base, best=0.30)
        _p6_cell(scratch, task_id, a_only, best=0.32)
        _p6_cell(scratch, task_id, b_only, best=0.31)
        _p6_cell(scratch, task_id, full, best=0.34)
        _p6_cell(scratch, task_id, groups[4], best=0.33)
        _p6_cell(scratch, task_id, groups[5], best=0.29)
    out = analyse.p6_analysis({}, scratch)
    assert out['n_cells'] == 12
    assert out['n_tasks'] == 2
    assert out['paired_contrasts']['A_warm_start_vs_none']['mean_difference'] == pytest.approx(0.02)
    assert out['paired_contrasts']['B_policy_meta_vs_none']['mean_difference'] == pytest.approx(0.01)
    assert out['paired_contrasts']['AB_full_vs_base']['mean_difference'] == pytest.approx(0.04)
    assert out['paired_contrasts']['AB_full_vs_supervised_policy']['mean_difference'] == pytest.approx(
        0.05
    )
    # (full - a_only) - (b_only - base) = (0.02) - (0.01) = 0.01
    assert out['interaction']['best_cl']['mean_difference'] == pytest.approx(0.01)
    for block in out['paired_contrasts'].values():
        assert 'p_value_holm' in block
    # the same factorial is repeated on the anytime area and the suffix return,
    # because the primary endpoint of route B is the anytime area, not best CL.
    assert set(out['paired_contrasts_anytime_area']) == set(out['paired_contrasts'])
    assert set(out['paired_contrasts_suffix_return']) == set(out['paired_contrasts'])
    for block in out['paired_contrasts_anytime_area'].values():
        assert 'mean_difference' in block


def test_p6_analysis_needs_cells(scratch):
    with pytest.raises(analyse.FactorError):
        analyse.p6_analysis({}, scratch)


def _p7_task(root, task_id, values):
    table = {}
    for arm, cl in values.items():
        table[arm] = {
            'cl_by_lattice': {'20x10': cl, '28x14': cl + 0.001, 'repeat': cl},
            'deterministic': True,
        }
    _write(os.path.join(root, 'tasks', '%s.json' % task_id), table)


def test_p7_analysis_measures_resolution_and_determinism(scratch):
    arms = list(contract.ROUTE_A_ARMS)
    values = {arm: 0.30 + 0.001 * index for index, arm in enumerate(arms)}
    _p7_task(scratch, 'tst_01', values)
    _p7_task(scratch, 'tst_02', values)
    out = analyse.p7_analysis(scratch)
    assert out['n_tasks'] == 2
    assert out['determinism']['n_checked'] == 2 * len(arms)
    assert out['determinism']['n_identical'] == 2 * len(arms)
    assert out['determinism']['worst_abs_gap'] == pytest.approx(0.0)
    assert out['paired_lattice_delta']['mean_difference'] == pytest.approx(0.001)
    assert out['ranking_agreement']['n_same_order'] == 2
    assert out['ranking_agreement']['kendall_tau_mean'] == pytest.approx(1.0)
    assert set(out['per_arm']) == set(arms)


def test_p7_analysis_reports_tied_rank_correlation_as_undefined(scratch):
    arms = list(contract.ROUTE_A_ARMS)
    # every arm ties on the production lattice: the rank correlation is undefined
    # and must be counted rather than leaking a NaN into the JSON artefact.
    values = {arm: 0.30 for arm in arms}
    _p7_task(scratch, 'tst_01', values)
    out = analyse.p7_analysis(scratch)
    assert out['ranking_agreement']['n_spearman_undefined'] == 1
    assert out['ranking_agreement']['n_kendall_undefined'] == 1
    assert out['ranking_agreement']['spearman_mean'] is None
    assert out['ranking_agreement']['kendall_tau_mean'] is None

def test_p7_analysis_needs_task_tables():
    path = tempfile.mkdtemp(prefix='cmte1_factors_empty_')
    try:
        with pytest.raises(analyse.FactorError):
            analyse.p7_analysis(path)
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_main_writes_the_factor_artefact(scratch, monkeypatch):
    payload = {'schema': 'cmte1.factor_analysis.v1', 'P5': {'n_cells': 1}}
    monkeypatch.setattr(analyse, 'RESULTS', scratch)
    monkeypatch.setattr(analyse, 'analyse', lambda root: payload)
    path = analyse.main(['analyse_factors.py'])
    assert os.path.exists(path)
    with open(path, 'r', encoding='utf-8') as handle:
        written = json.load(handle)
    assert written['schema'] == 'cmte1.factor_analysis.v1'
