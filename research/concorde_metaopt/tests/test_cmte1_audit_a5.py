"""Tests for the A5 second-opinion audit CLI (scripts/audit_a5.py)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

from research.concorde_metaopt.cmte1 import contract

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
SCRIPT = os.path.join(REPO_ROOT, 'research', 'concorde_metaopt', 'cmte1', 'scripts', 'audit_a5.py')
sys.path.insert(0, os.path.dirname(SCRIPT))

import audit_a5  # noqa: E402


@pytest.fixture()
def scratch():
    path = tempfile.mkdtemp(prefix='cmte1_a5_')
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _ledger_row(payload, prev):
    import hashlib
    body = dict(payload)
    body['_prev'] = prev
    blob = json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False)
    body['_hash'] = hashlib.sha256(blob.encode('utf-8')).hexdigest()
    return body, body['_hash']


def _write_ledger(path, reserves):
    prev = '0' * 64
    rows = []
    for stage, n in reserves:
        row, prev = _ledger_row({'kind': 'reserve', '_kind': 'reserve', 'stage': stage, 'n': n}, prev)
        rows.append(row)
    with open(path, 'w', encoding='utf-8') as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n')
    return prev


def test_audit_ledger_replays_a_clean_chain(scratch):
    path = os.path.join(scratch, 'ledger.jsonl')
    head = _write_ledger(path, [('P0', 32), ('P1', 100)]);
    result = audit_a5.audit_ledger(path)
    assert result['n_problems'] == 0
    assert result['chain_head'] == head
    assert result['charged_by_stage'] == {'P0': 32, 'P1': 100}
    assert result['charged_total'] == 132


def test_audit_ledger_flags_a_tampered_row(scratch):
    path = os.path.join(scratch, 'ledger.jsonl')
    _write_ledger(path, [('P0', 32), ('P1', 100)]);
    with open(path, 'r', encoding='utf-8') as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    rows[0]['n'] = 999
    with open(path, 'w', encoding='utf-8') as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n')
    result = audit_a5.audit_ledger(path)
    assert result['n_problems'] >= 1
    assert result['problems'][0]['kind'] == 'hash'


def test_audit_budget_reports_over_cap(monkeypatch):
    caps = dict(contract.STAGE_BUDGETS)
    monkeypatch.setitem(caps, 'P0', 10)
    monkeypatch.setattr(contract, 'STAGE_BUDGETS', caps)
    ledger = {'charged_by_stage': {'P0': 32}, 'charged_total': 32}
    result = audit_a5.audit_budget(ledger)
    assert result['over_cap'] == {'P0': 32}
    assert result['remaining'] == contract.TOTAL_BUDGET - 32


def test_audit_trajectories_detects_a_rebought_design(scratch):
    payload = {
        'budget': 2,
        'best_cl': 0.3,
        'history': [
            {'design_key': 'a', 'cl': 0.3},
            {'design_key': 'a', 'cl': 0.2},
        ],
        'anytime_best_cl': {'2': 0.3},
    }
    with open(os.path.join(scratch, 't.json'), 'w', encoding='utf-8') as handle:
        json.dump(payload, handle)
    result = audit_a5.audit_trajectories(scratch, 'X', (2,))
    kinds = {item['kind'] for item in result['sample']}
    assert 'rebuy' in kinds
    assert result['n_problems'] >= 1


def test_audit_trajectories_accepts_a_clean_file(scratch):
    payload = {
        'budget': 2,
        'best_cl': 0.3,
        'history': [
            {'design_key': 'a', 'cl': 0.2},
            {'design_key': 'b', 'cl': 0.3},
        ],
        'anytime_best_cl': {'2': 0.3},
    }
    with open(os.path.join(scratch, 't.json'), 'w', encoding='utf-8') as handle:
        json.dump(payload, handle)
    result = audit_a5.audit_trajectories(scratch, 'X', (2,))
    assert result['n_problems'] == 0


def test_run_audit_refuses_a_missing_ledger(scratch):
    with pytest.raises(audit_a5.AuditError):
        audit_a5.run_audit(scratch)


def test_cli_writes_the_report(scratch):
    results = os.path.join(scratch, 'results')
    for relative in ('ledger', 'p1/tasks', 'p0_smoke', 'p2/tasks', 'p3/trajectories',
                     'p4/trajectories', 'p6/cells', 'geometry'):
        os.makedirs(os.path.join(results, relative))
    head = _write_ledger(os.path.join(results, 'ledger', 'ledger.jsonl'), [('P0', 32)]);
    with open(os.path.join(results, 'p0_smoke', 'p0_smoke_rows.json'), 'w', encoding='utf-8') as handle:
        json.dump([{'cl': 0.2, 'lift_n': 0.2 * 2837.1 * 358.25, 'dynamic_pressure_pa': 2837.1,
                    'sref_m2': 358.25, 'alpha_solver_used': False, 'objective': 'CL'}], handle)
    with open(os.path.join(results, 'geometry', 'geometry_index.json'), 'w', encoding='utf-8') as handle:
        json.dump({'entries': [], 'n_entries': 0, 'n_failures': 0, 'all_checks_passed': True,
                   'components_exported': []}, handle)
    with open(os.path.join(results, 'ledger', 'ledger_summary.json'), 'w', encoding='utf-8') as handle:
        json.dump({'rows': 1, 'total_charged': 32, 'n_shards': 0, 'chain_head_sha256': head}, handle)
    output = os.path.join(scratch, 'a5.json')
    code = audit_a5.main(['--results', results, '--output', output])
    assert code == 0
    with open(output, 'r', encoding='utf-8') as handle:
        payload = json.load(handle)
    assert payload['schema'] == audit_a5.SCHEMA
    assert payload['ledger']['charged_total'] == 32
    assert payload['ledger_export']['head_matches_live_chain'] is True