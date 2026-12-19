"""P6 verification checks: pool audit, rollout contract, future-label invariance, resume equivalence."""
import copy, json, os, tempfile, unittest
from pathlib import Path
import numpy as np
import torch
from design import T, X, XB, values, read, manifest, verify
from policy import Ensemble
from p6_data import load_pool, TASKS, DESIGN_IDS, EXPECTED_INDEX_SHA, HERE
from p6_train import rollout80, one_task, VARIANTS, pool_audit, cfg_for
from p6_eval import evaluate_policy


class P6Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.manual_seed(42)
        torch.set_num_threads(1)
        verify()
        cls.data = load_pool()
        cls.net = Ensemble(8, 16, features=5)
        cls.target = copy.deepcopy(cls.net).requires_grad_(False)

    def test_pool_audit(self):
        a = pool_audit()
        self.assertEqual(a["n_requests"], 640)
        self.assertEqual(a["n_feasible"], 438)
        self.assertEqual(a["n_infeasible"], 202)
        self.assertEqual(a["actual_index_sha"], EXPECTED_INDEX_SHA)
        feas = [int(np.isfinite(v[2]).sum()) for v in self.data.values()]
        self.assertEqual(feas, [66, 60, 60, 54, 66, 37, 34, 61])
        self.assertTrue(all(len(v[1]) == 80 for v in self.data.values()))
        # unknown fuel must be NaN, feasible fuel > 0 finite
        for t, (_, raw, y, v) in self.data.items():
            self.assertTrue(np.all(np.isfinite(y[np.isfinite(y)])))
            self.assertTrue(np.all(y[np.isfinite(y)] > 0))
            self.assertTrue(np.all(v[np.isfinite(y)] == 0))
            self.assertTrue(np.all(v[~np.isfinite(y)] > 0))

    def test_rollout_contract(self):
        for t in ("S4_05", "S4_07"):
            item = self.data[t]
            s, q, fast, seq = rollout80(self.net, self.target, item, 113, 5, adapted=True)
            self.assertEqual((len(seq), len(set(seq)), len(s), len(q)), (64, 64, 16, 16))
            self.assertEqual(s[0][0].shape[-1], 5)
            self.assertEqual(q[0][0].shape[-1], 5)
            self.assertTrue(all(len(z) == 5 for z in s + q))
            self.assertTrue(q[-1][4] is True)

    def test_four_features(self):
        net4 = Ensemble(0, features=4)
        net4.initialize_710(Path("D:/RCAIDE/research/fsaf_reproduction/checkpoints/iter_0710/theta_710"))
        s, q, fast, seq = rollout80(net4, copy.deepcopy(net4).requires_grad_(False), self.data["S4_05"], 113, 2)
        self.assertEqual(s[0][0].shape[-1], 4)
        self.assertEqual(q[0][0].shape[-1], 4)
        self.assertEqual((len(seq), len(set(seq)), len(q)), (64, 64, 16))

    def test_no_future_labels(self):
        item = self.data["S4_05"]
        t, raw, y, v = item
        s, q, fast, seq = rollout80(self.net, self.target, item, 113, 5)
        y2, v2 = y.copy(), v.copy()
        unseen = list(set(range(len(raw))) - set(seq[:48]))
        y2[unseen] = np.nan
        v2[unseen] = 0.5
        s2, q2, fast2, seq2 = rollout80(self.net, self.target, (t, raw, y2, v2), 113, 5)
        self.assertEqual(seq[:49], seq2[:49])
        np.testing.assert_array_equal(q[0][0], q2[0][0])
        self.assertEqual(int(self.net.scores(q[0][0], t, fast).argmax()),
                         int(self.net.scores(q2[0][0], t, fast2).argmax()))

    def test_task_swap_changes_scores(self):
        s, q, fast, seq = rollout80(self.net, self.target, self.data["S4_05"], 113, 5)
        st = q[0][0]
        a = self.net.scores(st, self.data["S4_05"][0], fast)
        b = self.net.scores(st, self.data["S4_01"][0], fast)
        self.assertFalse(np.array_equal(a, b))

    def test_gradient_finite_sparse(self):
        for t in ("S4_06", "S4_07"):
            self.net.zero_grad()
            loss, info = one_task(self.net, self.target, self.data[t], 12, 5)
            loss.backward()
            self.assertEqual(info["unique"], 64)
            for p in self.net.parameters():
                self.assertTrue(torch.isfinite(p.grad).all())
            self.assertGreaterEqual(info["min_violation"], 0)

    def test_resume_equivalence(self):
        theta = Path("D:/RCAIDE/research/fsaf_reproduction/checkpoints/iter_0710/theta_710")
        td = HERE / "runs" / ("test_resume_%d" % os.getpid())
        td.mkdir(parents=True, exist_ok=False)
        # fresh 2 steps vs 1 step then resume to 2
        a = td / "a"; b = td / "b"
        from p4_train import train as p4train
        cfgt = cfg_for("tc", theta, self.data)
        n1, _ = p4train(self.data, cfgt, a, 1, theta, task_fn=one_task, features=5)
        n2, _ = p4train(self.data, cfgt, a, 2, theta, task_fn=one_task, features=5)
        n3, _ = p4train(self.data, cfgt, b, 2, theta, task_fn=one_task, features=5)
        x = torch.load(a / "latest.pt", weights_only=True)
        y = torch.load(b / "latest.pt", weights_only=True)
        for k in ("model", "target", "optimizer"):
            for ka in x[k]:
                if torch.is_tensor(x[k][ka]): torch.testing.assert_close(x[k][ka], y[k][ka], atol=0, rtol=0)
        self.assertEqual(x["step"], 2)
        # config drift should raise
        with self.assertRaises(ValueError):
            bad = dict(cfgt); bad["inner"] = 4
            p4train(self.data, bad, a, 3, theta, task_fn=one_task, features=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
