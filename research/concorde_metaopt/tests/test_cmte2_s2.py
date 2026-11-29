"""Tests for the CMTE2 sealed-query stage (S2)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest

from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte1 import tasks as task_mod
from research.concorde_metaopt.cmte2 import contract, ledger as ledger_mod, s2 as s2_mod, split as split_mod


class _FakeEvaluator(object):
    """Minimal stand-in for FixedAlphaEvaluator used by the runner tests."""

    def __init__(self, value=0.3, ledger=None):
        self.value = float(value)
        self.calls = 0
        self.ledger = ledger

    def evaluate(self, design, **kwargs):
        self.calls += 1
        if self.ledger is not None:
            self.ledger.reserve(str(kwargs.get("stage") or "S2"), n=1, note="fake")
        key = s2_mod._design_key(design)
        return {
            "status": contract.STATUS_VALID,
            "cl": self.value,
            "objective": -self.value,
            "design": dict(design),
            "design_key": key,
            "cached": False,
        }


class _FixedLedger(object):
    """Ledger stub that just counts what the runner charges."""

    def __init__(self, caps=None, total_cap=contract.TOTAL_BUDGET):
        self.stage_caps = dict(caps or contract.STAGE_BUDGETS)
        self.per_stage_charged = {name: 0 for name in self.stage_caps}
        self.total_cap = int(total_cap)

    def remaining(self, stage=None):
        if stage is None:
            return self.total_cap - sum(self.per_stage_charged.values())
        return self.stage_caps[stage] - self.per_stage_charged[stage]

    def reserve(self, stage, *, n=1, note=""):
        self.per_stage_charged[stage] += int(n)
        return sum(self.per_stage_charged.values())

    def assert_consistent(self):
        return {"problems": [], "charged": sum(self.per_stage_charged.values())}



def _scratch(prefix="cmte2_s2_"):
    return tempfile.mkdtemp(prefix=prefix)


def _split_with(n_test=24):
    """Build a split whose test tasks are the real frozen tst2_* conditions."""
    split = split_mod.build_split()
    split = dict(split)
    split["test"] = list(split["test"])[: int(n_test)]
    return split


class SealedQueryDesignsTest(unittest.TestCase):
    def test_lattice_is_deterministic_and_unique(self):
        task = _split_with(1)["test"][0]
        first = s2_mod.sealed_query_designs(task)
        second = s2_mod.sealed_query_designs(task)
        self.assertEqual(len(first), contract.TEST_QUERIES_PER_TASK)
        self.assertEqual(
            [s2_mod._design_key(row) for row in first],
            [s2_mod._design_key(row) for row in second],
        )
        self.assertEqual(len({s2_mod._design_key(row) for row in first}), len(first))

    def test_lattice_depends_on_task_identity(self):
        tasks = _split_with(2)["test"]
        a = s2_mod.sealed_query_designs(tasks[0])
        b = s2_mod.sealed_query_designs(tasks[1])
        self.assertNotEqual(
            [s2_mod._design_key(row) for row in a][:5],
            [s2_mod._design_key(row) for row in b][:5],
        )

    def test_lattice_uses_every_active_variable_inside_its_bounds(self):
        task = _split_with(1)["test"][0]
        rows = s2_mod.sealed_query_designs(task, count=32)
        for name in contract.ACTIVE_DESIGN_VARIABLES:
            values = [row[name] for row in rows]
            lower, upper = contract.DESIGN_BOUNDS[name][:2]
            self.assertGreaterEqual(min(values), lower)
            self.assertLessEqual(max(values), upper)
            self.assertGreater(max(values), min(values))

    def test_new_lattice_differs_from_cmte1_lattice(self):
        from research.concorde_metaopt.cmte1 import stages as stages1

        old_task = task_mod.build_split(seed=contract.CMTE1_SPLIT_SEED)["test"][0]
        old_keys = {
            task_mod.design_feature(row).tobytes() for row in stages1.sealed_query_designs(old_task)
        }
        new_task = _split_with(1)["test"][0]
        new_rows = s2_mod.sealed_query_designs(new_task)
        new_keys = {task_mod.design_feature(row).tobytes() for row in new_rows}
        self.assertEqual(len(old_keys & new_keys), 0)


class RunS2Test(unittest.TestCase):
    def setUp(self):
        self.root = _scratch()
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))

    def test_full_cap_run_writes_every_task_file(self):
        split = _split_with(24)
        ledger = _FixedLedger()
        evaluator = _FakeEvaluator(ledger=ledger)
        summary = s2_mod.run_s2(split, ledger, self.root, evaluator)
        self.assertEqual(summary["charged"], 3072)
        self.assertEqual(ledger.per_stage_charged["S2"], 3072)
        self.assertEqual(summary["rows_total"], 3072)
        self.assertEqual(summary["n_tasks"], 24)
        self.assertEqual(summary["n_valid"], 3072)
        self.assertEqual(evaluator.calls, 3072)
        self.assertEqual(summary["n_reused_design_keys"], 0)
        for task_id in [task.task_id for task in split["test"]]:
            path = os.path.join(self.root, "tasks", "%s.json" % task_id)
            self.assertTrue(os.path.exists(path))
            payload = json.loads(open(path, encoding="utf-8").read())
            self.assertEqual(payload["stage"], "S2")
            self.assertEqual(payload["count"], 128)
            self.assertEqual(len(payload["rows"]), 128)
            self.assertEqual(len(payload["task_fingerprint"]), 16)
            self.assertIn(payload["stratum"], ["in_domain", "near_offset", "far_offset"])
        self.assertTrue(os.path.exists(os.path.join(self.root, "s2_summary.json")))

    def test_partial_split_is_rejected_when_full_cap_is_required(self):
        ledger = _FixedLedger()
        with self.assertRaises(s2_mod.S2Error):
            s2_mod.run_s2(_split_with(2), ledger, self.root, _FakeEvaluator())

    def test_partial_split_runs_when_full_cap_is_not_required(self):
        split = _split_with(1)
        ledger = _FixedLedger()
        summary = s2_mod.run_s2(
            split, ledger, self.root, _FakeEvaluator(ledger=ledger), count=8, require_full_cap=False
        )
        self.assertEqual(summary["rows_total"], 8)
        self.assertEqual(summary["charged"], 8)

    def test_reused_test_id_is_rejected(self):
        split = _split_with(1)
        bad = dict(split)
        old = task_mod.build_split(seed=contract.CMTE1_SPLIT_SEED)["test"][0]
        bad["test"] = [old]
        with self.assertRaises(s2_mod.S2Error):
            s2_mod.run_s2(bad, _FixedLedger(), self.root, _FakeEvaluator(), require_full_cap=False)

    def test_stage_cap_mismatch_is_rejected(self):
        caps = dict(contract.STAGE_BUDGETS)
        caps["S2"] = 100
        with self.assertRaises(s2_mod.S2Error):
            s2_mod.run_s2(_split_with(24), _FixedLedger(caps=caps), self.root, _FakeEvaluator())

    def test_failed_rows_are_counted_but_not_valid(self):
        class _Failing(_FakeEvaluator):
            def evaluate(self, design, **kwargs):
                record = super().evaluate(design, **kwargs)
                if self.calls % 7 == 0:
                    record["status"] = contract.STATUS_SOLVER_FAILED
                    record["cl"] = None
                    record["objective"] = None
                return record

        ledger = _FixedLedger()
        evaluator = _Failing(ledger=ledger)
        split = _split_with(1)
        summary = s2_mod.run_s2(
            split, ledger, self.root, evaluator, count=16, require_full_cap=False
        )
        self.assertEqual(summary["rows_total"], 16)
        self.assertGreater(summary["n_failed"], 0)
        self.assertEqual(summary["n_valid"] + summary["n_failed"], summary["rows_total"])
        self.assertEqual(summary["charged"], 16)

    def test_summary_is_deterministic_for_the_same_lattice(self):
        split = _split_with(1)
        ledger_a = _FixedLedger()
        first = s2_mod.run_s2(
            split, ledger_a, os.path.join(self.root, "a"), _FakeEvaluator(ledger=ledger_a), count=8,
            require_full_cap=False,
        )
        ledger_b = _FixedLedger()
        second = s2_mod.run_s2(
            split, ledger_b, os.path.join(self.root, "b"), _FakeEvaluator(ledger=ledger_b), count=8,
            require_full_cap=False,
        )
        self.assertEqual(first["summary_sha256"], second["summary_sha256"])


if __name__ == "__main__":
    unittest.main()
