"""Tests for the offline K-shot diagnostic (no physics, no solver)."""

from __future__ import annotations

import json
import os
import sys

import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod
from research.concorde_metaopt.cmte1 import kshot
from research.concorde_metaopt.cmte1 import tasks as task_mod


class _Row:
    def __init__(self, task_id, support_k, target, jt, maml):
        self.task_id = task_id
        self.support_k = support_k
        self.target = target
        self.jt_prediction = jt
        self.maml_prediction = maml
        self.fused_prediction = 0.5 * (jt + maml)


def _rows(k, task_id, targets, jt, maml):
    return [_Row(task_id, k, t, j, m) for t, j, m in zip(targets, jt, maml)]


def test_summary_groups_by_support_size_and_counts_wins():
    rows = _rows(1, "src_01", [1.0, 2.0], [0.9, 1.9], [3.0, 4.0])
    rows += _rows(5, "src_01", [1.0, 2.0], [0.9, 1.9], [4.0, 5.0])
    table = kshot.summarise_predictions(rows)
    assert set(table) == {"1", "5"}
    assert table["1"]["n_tasks"] == 1
    assert table["1"]["maml_wins"] == 0
    assert table["5"]["maml_wins"] == 0
    assert table["1"]["best_expert"] == "JT"
    assert table["1"]["jt_mse"] < table["1"]["maml_mse"]


def test_summary_reports_maml_win_when_it_is_better():
    rows = _rows(3, "src_02", [1.0, 2.0], [5.0, 6.0], [1.0, 2.0])
    table = kshot.summarise_predictions(rows)
    assert table["3"]["maml_wins"] == 1
    assert table["3"]["best_expert"] == "MAML"
    assert table["3"]["maml_mse"] < table["3"]["jt_mse"]


def test_fused_win_requires_beating_both_experts():
    # Two experts that err in opposite directions: their neutral average lands
    # exactly on the target, so the fusion does beat both of them.
    rows = _rows(5, "src_03", [1.0, 2.0], [1.2, 2.2], [0.8, 1.8])
    table = kshot.summarise_predictions(rows)
    assert table["5"]["fused_wins"] == 1
    assert table["5"]["fused_mse"] == 0.0
    assert table["5"]["fused_mse"] < min(table["5"]["jt_mse"], table["5"]["maml_mse"])


def test_unknown_support_size_has_no_table_entry():
    rows = _rows(7, "src_04", [1.0], [1.0], [1.0])
    table = kshot.summarise_predictions(rows)
    assert "7" in table and "5" not in table


def test_run_kshot_rejects_a_corpus_without_source_tasks():

    class _EmptyCorpus:
        task_designs = {}
        task_labels = {}
        tasks = {}

    with pytest.raises(kshot.KShotError):
        kshot.run_kshot(_EmptyCorpus())


def test_run_kshot_rejects_a_corpus_too_small_for_the_support_sizes():

    class _TinyCorpus:
        task_designs = {"src_01": [dict(zip(("a", "b", "c", "d"), (0.5,) * 4))] * 3}
        task_labels = {"src_01": [0.1, 0.2, 0.3]}
        tasks = {}

    with pytest.raises(kshot.KShotError):
        kshot.run_kshot(_TinyCorpus(), support_sizes=(5,), query_size=32)


def test_write_report_is_deterministic_and_labelled(tmp_path=None):
    payload = {"schema": kshot.SCHEMA, "table": {"5": {"support_k": 5}}}
    root = os.environ.get("CMTE1_TEST_TMP") or os.path.join(REPO_ROOT, "_pytmp", "cmte1_tests")
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, "kshot_write_report.json")
    digest = kshot.write_report(payload, path)
    assert len(digest) == 64
    with open(path, "r", encoding="utf-8") as handle:
        again = json.load(handle)
    assert again["schema"] == kshot.SCHEMA
    assert kshot.write_report(payload, path) == digest


def test_default_support_sizes_match_the_frozen_diagnostics():
    assert kshot.DEFAULT_SUPPORT_SIZES == (1, 3, 5, 10, 20)
