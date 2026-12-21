import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from nsga2 import optimize
from nsga2.evaluate import evaluate_into, grid_check
from nsga2.high_speed import _csv_rows, sandwich_deck, wing_sections
from nsga2.model import CONTROL, GRIDS, ROOT, design_at


def _synthetic_worker(job):
    key, point, _, _ = job
    x = np.array(point)
    return {"key": key, "point": point, "status": "FEASIBLE", "constraints": [0.] * 6,
            "objectives": [float(x[0]), float(np.sum(x[:3]) - 2. * x[0])]}


class InlinePool:
    @staticmethod
    def map(function, items):
        return map(function, items)


class OptimizerTests(unittest.TestCase):
    def test_fixed_format_negative_surface_and_csv(self):
        sections = (np.array([[0., 0., 0.], [0., 1., 0.]]), np.ones(2),
                    np.linspace(0, 1, 5), np.array([0., .02, .04, .02, 0.]),
                    np.array([0., -.02, -.04, -.02, 0.]), np.zeros(2))
        deck = sandwich_deck(sections, (2., 1., 2., (0., 0., 0.)), GRIDS["search"]["high"], (2,))
        self.assertEqual(tuple(map(float, deck.splitlines()[1].split()[:3])), (0., 0., 1.))
        self.assertEqual(tuple(map(float, deck.splitlines()[8].split()[:2])),
                         GRIDS["search"]["high"])
        line = next(row for row in deck.splitlines() if row[20:22] == "-1")
        self.assertTrue(line[19].isspace())
        header = "*MACH,ALFA,CL,CD,CPM"
        self.assertEqual(_csv_rows(f"{header}\r\r\n3.5,2,0.04,0.009,-0.07\r\r\n", 3.5, (2,))[0],
                         {"alpha": 2, "cl": .04, "cd_pressure": .009, "cm": -.07})

    def test_geometry_variables_preserve_fixed_stations_and_wing_thickness(self):
        base = design_at(CONTROL)
        candidate = design_at([.17, 1.21, .81, 1.95, .03, -.02, 7., 1.25])
        self.assertEqual(base.wing.leading[:2], candidate.wing.leading[:2])
        self.assertEqual(candidate.wing.chords[-1], 0.)
        self.assertAlmostEqual(candidate.wing.chords[-2], 1.25 * base.wing.chords[-2])
        x = np.linspace(.01, .99, 20)
        np.testing.assert_allclose(np.diff(base.airfoil.ordinates(x), axis=0),
                                   np.diff(candidate.airfoil.ordinates(x), axis=0))

    def test_vorlax_rejects_chordwise_counts_with_corrupted_slopes(self):
        sections = wing_sections(design_at(CONTROL))
        reference = (1231., 22., 54., (0., 0., 0.))
        sandwich_deck(sections, reference, (24, 64), (2,))
        with self.assertRaisesRegex(ValueError, "corrupts section slopes"):
            sandwich_deck(sections, reference, (24, 65), (2,))

    def test_generation_record_and_checkpoint_restart(self):
        with TemporaryDirectory(dir=ROOT / "runs") as temp:
            path = Path(temp)
            full, resumed = path / "full", path / "resumed"
            full.mkdir()
            resumed.mkdir()
            with patch.object(optimize, "evaluate_worker", _synthetic_worker):
                self.assertEqual(optimize._search_seed(35124, full, {}, "test", InlinePool(), 8, 4), 32)
                cache = {}
                real = optimize._checkpoint

                def interrupt_after_first(*args):
                    real(*args)
                    raise InterruptedError("after saved generation")

                with patch.object(optimize, "_checkpoint", interrupt_after_first):
                    with self.assertRaises(InterruptedError):
                        optimize._search_seed(35124, resumed, cache, "test", InlinePool(), 8, 4)
                self.assertEqual(optimize._search_seed(35124, resumed, cache, "test", InlinePool(), 8, 4), 32)
                self.assertEqual((full / "evaluations.jsonl").read_text(),
                                 (resumed / "evaluations.jsonl").read_text())

    def test_failed_gate_does_not_enter_search(self):
        with TemporaryDirectory(dir=ROOT / "runs") as temp:
            path = Path(temp)
            report = {"status": "GATE_FAILED", "checks": {"nasa_tunnel": False}}
            with patch.object(optimize, "gate", return_value=report), \
                    patch.object(optimize, "_search_seed", side_effect=AssertionError("search started")):
                self.assertEqual(optimize.run(path, 1, False), 2)
            self.assertEqual(json.loads((path / "summary.json").read_text())["formal_evaluations"], 0)

    def test_pending_tunnel_search_requires_other_checks_and_missing_reference(self):
        for allow, baseline_pass, tunnel_status, expected in (
            (False, True, "REFERENCE_DATA_MISSING", 2),
            (True, True, "REFERENCE_DATA_MISSING", 0),
            (True, False, "REFERENCE_DATA_MISSING", 2),
            (True, True, "COMPARED", 2),
        ):
            report = {
                "status": "GATE_FAILED",
                "checks": {"diamond": True, "nasa_tunnel": False,
                           "baseline_control": baseline_pass, "baseline_283": True},
                "wind_tunnel": {"status": tunnel_status},
                "baselines": {"control": {}},
            }
            with self.subTest(allow=allow, baseline=baseline_pass, tunnel=tunnel_status), \
                    TemporaryDirectory(dir=ROOT / "runs") as temp, \
                    patch.object(optimize, "gate", return_value=report), \
                    patch.object(optimize, "ProcessPoolExecutor"), \
                    patch.object(optimize, "_search_seed", return_value=64) as search, \
                    patch.object(optimize, "_write_pareto") as pareto:
                path = Path(temp)
                self.assertEqual(optimize.run(path, 1, False, allow), expected)
                self.assertEqual(search.call_count, len(optimize.SEEDS) if expected == 0 else 0)
                if expected == 0:
                    pareto.assert_called_once_with(path, {}, {}, 64 * len(optimize.SEEDS), True)
                    summary = json.loads((path / "summary.json").read_text())
                    self.assertFalse(summary["wind_tunnel_qualified"])
                else:
                    pareto.assert_not_called()

    def test_lift_and_drag_grid_floors(self):
        self.assertFalse(grid_check({"cd": .008344}, {"cd": .008984}, "cd")["pass"])
        self.assertTrue(grid_check({"cl": .131638}, {"cl": .130974}, "cl")["pass"])

    def test_off_design_shock_violation_rejected_before_search_solves(self):
        for refine in (False, True):
            with self.subTest(refine=refine), \
                    patch("nsga2.evaluate.assembly", return_value=(None, None, {}, [-1.] * 4)), \
                    patch("nsga2.evaluate.forebody_grid"), \
                    patch("nsga2.evaluate.shock_margin", side_effect=(-1.5, 0.5, 2.5)), \
                    patch("nsga2.evaluate.low_speed") as low_speed, \
                    patch("nsga2.evaluate.high_speed") as high_speed:
                row = evaluate_into(CONTROL, ROOT, refine=refine)
                self.assertEqual(row["status"], "OFF_DESIGN_SHOCK_LIMIT")
                self.assertAlmostEqual(row["constraints"][4], 1.5 / 30.)
                low_speed.assert_not_called()
                high_speed.assert_not_called()


if __name__ == "__main__":
    unittest.main()
