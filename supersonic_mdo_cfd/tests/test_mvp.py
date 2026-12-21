"""Independent numerical and geometry checks for the MA25 demonstration."""

import math
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from ma25_mvp.aero import analyze_forebody, integrate_pressure, oblique_shock, panel_pressure_ratio
from ma25_mvp.__main__ import _attached_wing
from ma25_mvp.geometry import GeometryConfig, VerticalEnvelope, fuselage_transition, generate_forebody
from ma25_mvp.wing import (
    Flow, Reference, analyze_wing, build_demo_wing, build_v3_equivalent_wing,
    wing_polygons, wing_surface_grid,
)
from ma25_mvp.wing_cst import WingCST, chord_stations


class ShockTests(unittest.TestCase):
    def test_known_weak_oblique_shock(self):
        # Standard perfect-gas weak-shock benchmark: M1=2, theta=10 deg.
        beta, pressure_ratio = oblique_shock(2.0, math.radians(10.0))
        self.assertAlmostEqual(math.degrees(beta), 39.3139, delta=0.002)
        self.assertAlmostEqual(pressure_ratio, 1.7066, delta=0.001)

    def test_zero_turn_and_expansion(self):
        beta, pressure_ratio = oblique_shock(2.0, 0.0)
        self.assertAlmostEqual(beta, math.asin(0.5), places=8)
        self.assertAlmostEqual(pressure_ratio, 1.0, places=8)
        self.assertAlmostEqual(panel_pressure_ratio(2.0, 0.0), 1.0, places=8)
        self.assertLess(panel_pressure_ratio(2.0, math.radians(-5)), 1.0)
        self.assertGreater(panel_pressure_ratio(2.0, math.radians(5)), 1.0)

    def test_invalid_and_detached_shocks_are_rejected(self):
        for mach, angle in [(1.0, 0.1), (0.5, 0.1), (2.0, math.radians(40))]:
            with self.subTest(mach=mach, angle=angle):
                with self.assertRaises(ValueError):
                    oblique_shock(mach, angle)


class PressureIntegrationTests(unittest.TestCase):
    def test_single_panel_force_and_moment(self):
        mesh = SimpleNamespace(
            normals=np.array([[0.0, 0.0, 1.0]]),
            areas=np.array([2.0]),
            centroids=np.array([[1.0, 0.0, 0.0]]),
        )
        force, moment = integrate_pressure(mesh, np.array([3.0]), (0.0, 0.0, 0.0))
        np.testing.assert_allclose(force, [0.0, 0.0, -6.0], atol=1e-12)
        np.testing.assert_allclose(moment, [0.0, 6.0, 0.0], atol=1e-12)

    def test_uniform_pressure_on_closed_surface_cancels(self):
        mesh = SimpleNamespace(
            normals=np.array([
                [1.0, 0.0, 0.0], [-1.0, 0.0, 0.0],
                [0.0, 1.0, 0.0], [0.0, -1.0, 0.0],
                [0.0, 0.0, 1.0], [0.0, 0.0, -1.0],
            ]),
            areas=np.ones(6),
            centroids=np.array([
                [0.5, 0.0, 0.0], [-0.5, 0.0, 0.0],
                [0.0, 0.5, 0.0], [0.0, -0.5, 0.0],
                [0.0, 0.0, 0.5], [0.0, 0.0, -0.5],
            ]),
        )
        force, moment = integrate_pressure(mesh, np.full(6, 7.0), (0, 0, 0))
        np.testing.assert_allclose(force, np.zeros(3), atol=1e-12)
        np.testing.assert_allclose(moment, np.zeros(3), atol=1e-12)


class GeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = GeometryConfig(spanwise_points=11, streamwise_points=13)
        cls.mesh = generate_forebody(cls.config)

    def test_geometry_arrays_and_panel_orientation(self):
        mesh = self.mesh
        vertices = np.asarray(mesh.vertices)
        faces = np.asarray(mesh.faces)
        self.assertEqual(vertices.ndim, 2)
        self.assertEqual(vertices.shape[1], 3)
        self.assertEqual(faces.ndim, 2)
        self.assertEqual(faces.shape[1], 3)
        self.assertTrue(np.isfinite(vertices).all())
        self.assertTrue(np.issubdtype(faces.dtype, np.integer))
        self.assertGreaterEqual(faces.min(), 0)
        self.assertLess(faces.max(), len(vertices))
        triangles = vertices[faces]
        cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        area = np.linalg.norm(cross, axis=1) / 2
        self.assertTrue(np.all(area > 0), "degenerate faces must be removed")
        np.testing.assert_allclose(mesh.areas, area, rtol=1e-9, atol=1e-12)
        np.testing.assert_allclose(mesh.normals, cross / (2 * area[:, None]), atol=1e-9)
        np.testing.assert_allclose(mesh.centroids, triangles.mean(axis=1), atol=1e-9)
        self.assertEqual(len(mesh.regions), len(faces))
        self.assertGreater(mesh.wetted_area, 0)
        self.assertAlmostEqual(mesh.wetted_area, float(area.sum()), delta=1e-8)
        self.assertGreater(mesh.volume, 0)

    def test_geometry_is_deterministic(self):
        other = generate_forebody(self.config)
        self.assertEqual(self.mesh.geometry_hash, other.geometry_hash)
        np.testing.assert_allclose(self.mesh.vertices, other.vertices, rtol=0, atol=1e-12)
        np.testing.assert_array_equal(self.mesh.faces, other.faces)

    def test_closed_oriented_manifold_and_symmetry(self):
        vertices = np.asarray(self.mesh.vertices)
        faces = np.asarray(self.mesh.faces)
        edges = np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
        _, index, counts = np.unique(np.sort(edges, axis=1), axis=0,
                                     return_inverse=True, return_counts=True)
        np.testing.assert_array_equal(counts, np.full_like(counts, 2))
        direction = np.where(edges[:, 0] < edges[:, 1], 1, -1)
        np.testing.assert_array_equal(np.bincount(index, weights=direction), 0)
        reflected = vertices * np.array([1, -1, 1])
        # Sorting by x, |y| and z does not depend on triangulation vertex order.
        for point in reflected:
            self.assertLess(np.linalg.norm(vertices - point, axis=1).min(), 1e-8)

    def test_invalid_geometry_rejected(self):
        for config in (GeometryConfig(spanwise_points=4),
                       GeometryConfig(thickness=-1),
                       GeometryConfig(M_design=0.9)):
            with self.subTest(config=config):
                with self.assertRaises(ValueError):
                    generate_forebody(config)

    def test_thickness_parameter_rebuilds_upper_surface(self):
        thicker = generate_forebody(replace(self.config, thickness=1.3 * self.config.thickness))
        self.assertNotEqual(self.mesh.geometry_hash, thicker.geometry_hash)
        self.assertGreater(thicker.volume, self.mesh.volume)
        np.testing.assert_array_equal(thicker.leading_edge, self.mesh.leading_edge)

    def test_width_fit_and_tangent_matched_fuselage_transition(self):
        mesh = generate_forebody()
        self.assertAlmostEqual(np.ptp(mesh.vertices[:, 1]), 8.5)
        self.assertAlmostEqual(mesh.vertices[:, 0].max() - mesh.vertices[:, 0].min(), 24.0)
        np.testing.assert_array_equal(mesh.tail_section[0, [0, -1]], mesh.side_edges[:, -1])
        legacy = generate_forebody(GeometryConfig(half_arc_deg=65))
        self.assertAlmostEqual(np.ptp(legacy.vertices[:, 1]), 20.201348794224412)
        loft = fuselage_transition(mesh)
        np.testing.assert_array_equal(loft[0], mesh.tail_section)
        dx = loft[1, 0, 0, 0] - loft[0, 0, 0, 0]
        start_tangent = (-3 * loft[0] + 4 * loft[1] - loft[2]) / (2 * dx)
        end_tangent = (3 * loft[-1] - 4 * loft[-2] + loft[-3]) / (2 * dx)
        np.testing.assert_allclose(start_tangent, mesh.tail_tangents, rtol=0, atol=0.001)
        np.testing.assert_allclose(end_tangent[:, :, 1:], 0, rtol=0, atol=0.001)
        self.assertTrue(np.all(loft[:, 1, 1:-1, 2] > loft[:, 0, 1:-1, 2]))
        self.assertTrue(np.all(loft[1:, :, :, 2] < mesh.side_edges[1, -1, 2]))
        self.assertAlmostEqual(np.ptp(loft[-1, 0, :, 1]), 8.5)

    def test_invalid_reference_and_flow_do_not_produce_forebody_coefficients(self):
        reference = Reference(52.5, 4.2, (12.0, 0.0, 0.0))
        for flow, refs in ((Flow(3.0, 2.0, density_kg_m3=-1), reference),
                           (Flow(3.0, 2.0), replace(reference, area_m2=0))):
            result = analyze_forebody(self.mesh, flow, refs)
            self.assertEqual(result.status, "INVALID_INPUT")
            self.assertEqual((result.cl, result.cd, result.cm), (None, None, None))

    def test_vsp_height_envelope_covers_forebody_transition_and_wing_contacts(self):
        envelope = VerticalEnvelope(-3.25, 3.25, -0.5)
        config = GeometryConfig(shock_angle_deg=20.0, vertical_envelope=envelope)
        mesh = generate_forebody(config)
        loft = fuselage_transition(mesh)
        _, _, contacts = _attached_wing(mesh)
        np.testing.assert_allclose(contacts, [[27.0, -4.25, -0.5], [27.0, 4.25, -0.5]])
        for z in (mesh.vertices[:, 2], loft[..., 2]):
            self.assertGreaterEqual(z.min(), envelope.z_min_m)
            self.assertLessEqual(z.max(), envelope.z_max_m)
        with self.assertRaisesRegex(ValueError, "Forebody Z range"):
            generate_forebody(replace(config, shock_angle_deg=30.0))
        tight_envelope = replace(envelope, z_min_m=-2.75)
        tight_mesh = generate_forebody(replace(config, vertical_envelope=tight_envelope))
        with self.assertRaisesRegex(ValueError, "Fuselage transition Z range"):
            fuselage_transition(tight_mesh)

    def test_forebody_analysis_contract(self):
        result = analyze_forebody(self.mesh, Flow(3.0, 0.0), Reference(52.5, 4.2, (12, 0, 0)))
        self.assertTrue(result.status)
        self.assertTrue(result.reason)
        if result.status == "MODELED_PRESSURE_ONLY":
            self.assertTrue(all(math.isfinite(x) for x in (result.cl, result.cd, result.cm)))
        else:
            self.assertEqual((result.cl, result.cd, result.cm), (None, None, None))

    def test_forebody_full_scan_refinement(self):
        coarse_config = GeometryConfig()
        coarse = generate_forebody(coarse_config)
        fine = generate_forebody(replace(coarse_config, spanwise_points=61,
                                         streamwise_points=81))
        reference = Reference(52.5, 4.2, (12.0, 0.0, 0.0))
        for mach in (2.0, 3.0, 4.0, 5.0):
            for alpha in (1.0, 2.0, 4.0):
                with self.subTest(mach=mach, alpha=alpha):
                    first = analyze_forebody(coarse, Flow(mach, alpha), reference)
                    second = analyze_forebody(fine, Flow(mach, alpha), reference)
                    if mach == 2.0:
                        self.assertEqual(first.status, "INVALID_PANEL_FLOW")
                        self.assertEqual(second.status, "INVALID_PANEL_FLOW")
                        for result in (first, second):
                            self.assertEqual((result.cl, result.cd, result.cm), (None, None, None))
                        continue
                    self.assertEqual(first.status, "MODELED_PRESSURE_ONLY", first.reason)
                    self.assertEqual(second.status, "MODELED_PRESSURE_ONLY", second.reason)
                    for key in ("cl", "cd", "cm"):
                        value, refined = getattr(first, key), getattr(second, key)
                        self.assertTrue(math.isfinite(value) and math.isfinite(refined))
                        self.assertLessEqual(abs(value - refined), max(0.005, 0.05 * abs(refined)),
                                             f"{key}: coarse={value}, fine={refined}")

    def test_design_mach_reveals_detached_panel_flow_with_refinement(self):
        config = GeometryConfig()
        reference = Reference(728.4145, 32.3461, (12.0, 0.0, 0.0))
        for alpha, spanwise, streamwise, status in (
            (0.0, 31, 41, "MODELED_PRESSURE_ONLY"),
            (0.0, 61, 81, "MODELED_PRESSURE_ONLY"),
            (0.0, 121, 161, "INVALID_PANEL_FLOW"),
            (2.0, 121, 161, "MODELED_PRESSURE_ONLY"),
            (2.0, 121, 321, "INVALID_PANEL_FLOW"),
        ):
            with self.subTest(alpha=alpha, spanwise=spanwise, streamwise=streamwise):
                mesh = generate_forebody(replace(config, spanwise_points=spanwise,
                                                 streamwise_points=streamwise))
                result = analyze_forebody(mesh, Flow(config.M_design, alpha), reference)
                self.assertEqual(result.status, status, result.reason)
                if status == "INVALID_PANEL_FLOW":
                    self.assertIn("No weak attached oblique shock", result.reason)
                    self.assertEqual((result.cl, result.cd, result.cm), (None, None, None))


class WingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = build_demo_wing()
        cls.reference = Reference(52.5, 4.2, (12.0, 0.0, 0.0))

    def test_native_vehicle_and_invalid_flow(self):
        self.assertEqual(len(self.vehicle.wings), 1)
        for flow in (Flow(0.0, 0.0), Flow(float("nan"), 0.0),
                     Flow(2.0, 0.0, temperature_k=-1),
                     Flow(2.0, 0.0, density_kg_m3=0),
                     Flow(2.0, 9.0)):
            with self.subTest(flow=flow):
                result = analyze_wing(self.vehicle, flow, self.reference)
                self.assertEqual(result.status, "failed")
                self.assertFalse(result.receipts["solver_executed"])
                self.assertEqual((result.cl, result.cd, result.cm), (None, None, None))

    def test_flow_velocity_is_derived_from_mach(self):
        flow = Flow(3.0, 2.0)
        self.assertAlmostEqual(flow.speed_m_s, 3 * math.sqrt(1.4 * 287.05 * 216.65))
        self.assertAlmostEqual(flow.q_pa, 0.5 * flow.density_kg_m3 * flow.speed_m_s**2)
        with self.assertRaises(TypeError):
            Flow(3.0, 2.0, speed_m_s=123.0)

    def test_full_regime_routing_uses_observed_kernel(self):
        for mach in (0.3, 0.8, 0.9, 1.0, 1.1, 1.2, 2.0, 3.0, 4.0, 5.0):
            with self.subTest(mach=mach):
                result = analyze_wing(self.vehicle, Flow(mach, 2.0), self.reference)
                self.assertEqual((result.cl, result.cd, result.cm), (None, None, None))
                if 0.8 < mach < 1.2:
                    self.assertEqual(result.status, "UNSUPPORTED_TRANSONIC")
                    self.assertFalse(result.receipts["solver_executed"])
                    self.assertEqual(result.branch, "not_run")
                    continue
                branch = "subsonic_kernel" if mach <= 0.8 else "supersonic_kernel"
                status = "UNVALIDATED_SUBSONIC" if mach <= 0.8 else "UNVALIDATED_SUPERSONIC"
                self.assertEqual(result.branch, branch, result.reason)
                self.assertTrue(result.receipts.get("solver_executed"),
                                f"RCAIDE call did not complete: {result.reason}")
                self.assertEqual(result.status, status)
                self.assertTrue(result.receipts["kernel_calls"])
                self.assertEqual(set(result.receipts["kernel_calls"]), {branch})
                self.assertTrue(all(math.isfinite(result.receipts[key])
                                    for key in ("candidate_cl", "candidate_cd_induced", "candidate_cm")))

    def test_failed_supersonic_kernel_does_not_fall_back(self):
        calls = []

        def fail_supersonic(*args, **kwargs):
            calls.append("supersonic")
            raise ValueError("injected supersonic kernel failure")

        def fail_subsonic(*args, **kwargs):
            calls.append("subsonic")
            raise AssertionError("unexpected subsonic fallback")

        module = ("RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method."
                  "compute_wing_induced_velocity")
        with patch(module + ".supersonic", fail_supersonic), patch(module + ".subsonic", fail_subsonic):
            result = analyze_wing(self.vehicle, Flow(3.0, 2.0), self.reference)
        self.assertEqual(calls, ["supersonic"])
        self.assertEqual(result.status, "failed")
        self.assertIn("injected supersonic kernel failure", result.reason)
        self.assertTrue(result.receipts["solver_executed"])
        self.assertEqual(result.branch, "supersonic_kernel")
        self.assertEqual((result.cl, result.cd, result.cm), (None, None, None))

    def test_wing_uses_supplied_common_reference(self):
        flow = Flow(3.0, 2.0)
        baseline = analyze_wing(self.vehicle, flow, self.reference).receipts
        resized = analyze_wing(self.vehicle, flow, replace(
            self.reference, area_m2=2 * self.reference.area_m2,
            chord_m=2 * self.reference.chord_m)).receipts
        self.assertAlmostEqual(resized["candidate_cl"], baseline["candidate_cl"] / 2)
        self.assertAlmostEqual(resized["candidate_cd_induced"], baseline["candidate_cd_induced"] / 2)
        self.assertAlmostEqual(resized["candidate_cm"], baseline["candidate_cm"] / 4)
        aft = analyze_wing(self.vehicle, flow, replace(
            self.reference, cg_m=(13.0, 0.0, 0.0))).receipts
        self.assertGreater(aft["candidate_cm"], baseline["candidate_cm"])


class EquivalentWingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mesh = generate_forebody()
        cls.vehicle, cls.panels, cls.contacts = _attached_wing(cls.mesh)

    def test_lattice_is_trimmed_from_v3_planform(self):
        points = self.panels.reshape(-1, 3)
        semispan = 35.898275927714195 / 2
        root_x, inset, _ = self.contacts[1]
        inboard_span = 7.3 - inset
        fold_x = root_x + inboard_span * math.tan(math.radians(78.5))
        tip_x = fold_x + (semispan - 7.3) * math.tan(math.radians(45))
        wing = self.vehicle.wings.main_wing
        np.testing.assert_allclose(wing.segments.fold.origin[0],
                                   [fold_x - root_x, inboard_span, 0.0])
        span_stations = [inset, 7.3, semispan]
        self.assertAlmostEqual(float(np.abs(points[:, 1]).max()), semispan)
        root_chord = np.interp(inset, [0.0, 7.3], [57.0, 15.86])
        tip_chord = 2.5956252972813303
        for y in np.unique(np.round(points[:, 1], 10)):
            station = points[np.isclose(points[:, 1], y, atol=1e-9, rtol=0), 0]
            x = np.interp(abs(y), span_stations, [root_x, fold_x, tip_x])
            chord = np.interp(abs(y), span_stations, [root_chord, 15.86, tip_chord])
            self.assertGreater(chord, 0)
            self.assertAlmostEqual(station.min(), x)
            self.assertAlmostEqual(station.max(), x + chord)
        x, y = self.panels[:, :, :2].transpose(2, 0, 1)
        area = np.abs(np.sum(x * np.roll(y, -1, axis=1)
                             - y * np.roll(x, -1, axis=1), axis=1)).sum() / 2
        exposed_area = 728.4145 - inset * (57 + root_chord)
        self.assertAlmostEqual(wing.areas.reference, exposed_area)
        # The native cosine lattice may span the sweep break with one strip.
        self.assertAlmostEqual(area, exposed_area, delta=0.002 * exposed_area)
        self.assertAlmostEqual(self.vehicle.reference_area, 728.4145)
        self.assertAlmostEqual(self.vehicle.reference_chord, 32.346143663177635)

    def test_open_mirrored_lattice_touches_only_both_aft_corners_in_3d(self):
        y = self.panels[:, :, 1]
        right = self.panels[np.all(y >= 4.25 - 1e-9, axis=1)]
        left = self.panels[np.all(y <= -4.25 + 1e-9, axis=1)]
        self.assertGreater(len(right), 0)
        self.assertEqual(len(left) + len(right), len(self.panels))
        def points(panels):
            return np.unique(np.round(panels.reshape(-1, 3), 9), axis=0)
        np.testing.assert_array_equal(points(right * [1, -1, 1]), points(left))
        aft_x = self.mesh.vertices[:, 0].max()
        self.assertAlmostEqual(aft_x, 27.0)
        for edge, contact, panels in zip(self.mesh.side_edges, self.contacts, (left, right)):
            np.testing.assert_array_equal(contact, edge[-1])
            vertices = points(panels)
            self.assertGreaterEqual(vertices[:, 0].min(), aft_x - 1e-9)
            forward = vertices[np.isclose(vertices[:, 0], aft_x, rtol=0, atol=1e-9)]
            np.testing.assert_allclose(forward, [contact], atol=1e-9)

    def test_channel_rebuild_and_invalid_geometry(self):
        wider_mesh = generate_forebody(GeometryConfig(tail_width_m=9.0))
        _, _, wider = _attached_wing(wider_mesh, channel_width_m=9.0)
        np.testing.assert_allclose(wider[:, 1], [-4.5, 4.5])
        self.assertAlmostEqual(wider[1, 0], self.contacts[1, 0])
        self.assertGreater(wider[1, 2], self.contacts[1, 2])
        for width in (0, 5.2, 14.6, float("nan")):
            with self.subTest(width=width), self.assertRaisesRegex(ValueError, "channel width"):
                _attached_wing(self.mesh, channel_width_m=width)
        narrow = generate_forebody(replace(GeometryConfig(), half_arc_deg=15))
        with self.assertRaisesRegex(ValueError, "tail width"):
            _attached_wing(narrow)
        with self.assertRaisesRegex(ValueError, "aft streamline diameter"):
            generate_forebody(GeometryConfig(tail_width_m=30))

    def test_split_wing_remains_unqualified_and_induced_drag_is_withheld(self):
        ref = Reference(self.vehicle.reference_area, self.vehicle.reference_chord, (12.0, 0.0, 0.0))
        result = analyze_wing(self.vehicle, Flow(3.5, 2.0), ref)
        self.assertEqual(result.status, "UNVALIDATED_SUPERSONIC", result.reason)
        self.assertEqual(result.branch, "supersonic_kernel")
        types = [item["leading_edge_branch"] for item in result.receipts["segment_leading_edges"]]
        self.assertEqual(types, ["subsonic", "supersonic"])
        self.assertEqual((result.cl, result.cd, result.cm), (None, None, None))
        self.assertIsNone(result.receipts["candidate_cd_induced"])
        self.assertIn("root vortices", result.receipts["induced_drag_note"])


class WingCSTTests(unittest.TestCase):
    def test_section_edges_thickness_and_invalid_inputs(self):
        section = WingCST()
        x = chord_stations(401)
        upper, lower = section.ordinates(x)
        np.testing.assert_array_equal(upper, -lower)
        np.testing.assert_array_equal(upper[[0, -1]], [0, 0])
        self.assertTrue(np.all(upper[1:-1] > lower[1:-1]))
        self.assertAlmostEqual(float(np.max(upper - lower)), 0.04, delta=0.0001)
        blunt = replace(section, trailing_edge_gap=0.002).ordinates([0.0, 1.0])
        np.testing.assert_allclose(blunt, [[0, 0.001], [0, -0.001]])
        for kwargs in ({"upper": (1.0,)}, {"lower": (float("nan"),) * 6},
                       {"upper": (0.05, -0.5, -0.5, -0.5, -0.5, 0.05), "lower": (0.,) * 6},
                       {"trailing_edge_gap": -0.01}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                WingCST(**kwargs)

    def test_shared_section_changes_both_skins_but_preserves_contact(self):
        origin = (27.0, 4.25, -0.5)
        baseline = WingCST()
        thicker = WingCST(tuple(value * 1.25 for value in baseline.upper),
                          tuple(value * 1.25 for value in baseline.lower))
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            vehicle = build_v3_equivalent_wing(origin, baseline, airfoil_directory=directory)
            variant = build_v3_equivalent_wing(origin, thicker, airfoil_directory=directory)
            wing, variant_wing = vehicle.wings.main_wing, variant.wings.main_wing
            self.assertNotEqual(baseline.coordinate_file(directory), thicker.coordinate_file(directory))
            for segment in wing.segments.values():
                self.assertEqual(Path(segment.airfoil.coordinate_file), baseline.coordinate_file(directory))
                self.assertAlmostEqual(segment.thickness_to_chord, 0.04, delta=0.0001)
            surface, modified = wing_surface_grid(wing), wing_surface_grid(variant_wing)
            np.testing.assert_array_equal(surface[0] * [1, -1, 1], surface[1])
            np.testing.assert_array_equal(surface[..., :2], modified[..., :2])
            np.testing.assert_allclose(surface[0, :, 0, 0, :], [origin, origin])
            self.assertTrue(np.all(surface[:, 0, :, 1:-1, 2] > surface[:, 1, :, 1:-1, 2]))
            self.assertTrue(np.all(modified[:, 0, :, 1:-1, 2] > surface[:, 0, :, 1:-1, 2]))
            np.testing.assert_allclose(wing_polygons(vehicle), wing_polygons(variant), atol=1e-12)
            rebuilt = build_v3_equivalent_wing(origin, baseline, airfoil_directory=directory)
            np.testing.assert_array_equal(surface, wing_surface_grid(rebuilt.wings.main_wing))

    def test_camber_reaches_native_vlm_and_preserves_regime_routing(self):
        origin = (27.0, 4.25, -0.5)
        baseline = WingCST()
        cambered = WingCST(tuple(value + 0.025 for value in baseline.upper),
                           tuple(value + 0.025 for value in baseline.lower))
        vehicle = build_v3_equivalent_wing(origin, baseline)
        variant = build_v3_equivalent_wing(origin, cambered)
        self.assertGreater(np.max(wing_polygons(variant)[..., 2] - wing_polygons(vehicle)[..., 2]), 0.1)
        reference = Reference(vehicle.reference_area, vehicle.reference_chord, (12., 0., 0.))
        for mach, branch, status in (
                (0.3, "subsonic_kernel", "UNVALIDATED_SUBSONIC"),
                (1.0, "not_run", "UNSUPPORTED_TRANSONIC"),
                (3.5, "supersonic_kernel", "UNVALIDATED_SUPERSONIC")):
            with self.subTest(mach=mach):
                result = analyze_wing(variant, Flow(mach, 2.0), reference)
                self.assertEqual(result.status, status, result.reason)
                self.assertEqual(result.branch, branch)
                self.assertEqual((result.cl, result.cd, result.cm), (None, None, None))
                if mach == 1.0:
                    self.assertFalse(result.receipts["kernel_calls"])
                else:
                    self.assertEqual(set(result.receipts["kernel_calls"]), {branch})
                    initial = analyze_wing(vehicle, Flow(mach, 2.0), reference)
                    self.assertGreater(abs(result.receipts["candidate_cl"]
                                           - initial.receipts["candidate_cl"]), 1e-5)


if __name__ == "__main__":
    unittest.main()
