"""Geometry regressions for the continuous forebody, fuselage and wing assembly."""

from dataclasses import replace
from importlib.util import find_spec
import unittest

import numpy as np

from ma25_mvp.airframe import (AIRFRAME_FOREBODY, BodyCST, CargoBox, Junction,
                               _body_section, _tail_joins, generate_airframe)
from ma25_mvp.area_rule import mach_plane_areas
from ma25_mvp.geometry import VerticalEnvelope, generate_forebody
from ma25_mvp.tail_attachment import TailPlacement, union_tail_shells
from ma25_mvp.tail_surfaces import TailFoil, TailSurface
from ma25_mvp.vsp_baseline import VspWing
from ma25_mvp.wing import WingPlanform
from ma25_mvp.wing_cst import WingCST


class AirframeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = replace(AIRFRAME_FOREBODY,
                             vertical_envelope=VerticalEnvelope(-3.25, 3.25, -0.5))
        cls.cargo = CargoBox(35.0, -2.6, -2.2, 26.0, 5.2, 4.4)
        cls.model, cls.vehicle = generate_airframe(cls.config, cls.cargo)

    def test_assembly_is_closed_with_outward_orientation(self):
        model = self.model
        edges = model.faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
        _, inv, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True,
                                   return_inverse=True)
        self.assertTrue(np.all(counts == 2))
        directions = np.where(edges[:, 0] < edges[:, 1], 1, -1)
        self.assertTrue(np.all(np.bincount(inv, weights=directions) == 0))
        self.assertEqual(len(model.vertices) - len(counts) + len(model.faces), 2)
        self.assertGreater(model.volume_m3, 0)
        self.assertNotIn("forebody_base", model.regions)
        for region in ("forebody_lower", "fuselage", "wing_body_fairing", "main_wing"):
            self.assertIn(region, model.regions)
        self.assertEqual(self.vehicle.wings.main_wing.origin[0], list(model.wing_root_le_m))

    def test_root_position_and_planform_rebuild_the_blend(self):
        moved = replace(Junction(), wing_root_x_m=38.0)
        model, _ = generate_airframe(self.config, self.cargo, junction=moved,
                                     wing_planform=WingPlanform(outer_sweep_deg=44.0))
        self.assertNotEqual(model.geometry_hash, self.model.geometry_hash)
        self.assertEqual(model.forebody_tail_x_m, self.model.forebody_tail_x_m)
        self.assertEqual(model.wing_root_le_m[0] - model.forebody_tail_x_m, 11)
        base = self.model.vertices[self.model.faces[self.model.regions == "wing_body_fairing"]]
        changed = model.vertices[model.faces[model.regions == "wing_body_fairing"]]
        self.assertGreater(changed[..., 0].max(), base[..., 0].max() - 1e-6)
        self.assertFalse(np.array_equal(base, changed))

    def test_cargo_clearance_is_required(self):
        self.assertGreater(self.model.cargo_vertical_margin_m, 0)
        self.assertGreater(self.model.cargo_lateral_margin_m, 0)
        with self.assertRaisesRegex(ValueError, "height at the cargo box"):
            generate_airframe(self.config, self.cargo, body=BodyCST(half_width_m=3.5))

    def test_tail_surfaces_are_mirrored_closed_shells(self):
        wedge = TailFoil((0.025,), (-0.025,), 0.4)
        sections = WingCST()
        fin = TailFoil(sections.upper, sections.lower)
        surfaces = (TailSurface("vertical_tail", (65., 3.1, 1.5), 55., (0., 4., 9.),
                                (0., 2., 5.), (12., 7., 2.), (wedge,) * 3),
                    TailSurface("ventral_fin", (65., 3.75, -1.), -90., (0., 3.),
                                (0., 3.), (7., 4.), (fin,) * 2))
        model, _ = generate_airframe(self.config, self.cargo, tail_surfaces=surfaces)
        np.testing.assert_array_equal(model.vertices[:len(self.model.vertices)], self.model.vertices)
        np.testing.assert_array_equal(model.faces[:len(self.model.faces)], self.model.faces)
        for surface in surfaces:
            right, left = (model.faces[model.regions == f"{surface.name}_{side}"]
                           for side in ("right", "left"))
            right_points, left_points = (model.vertices[np.unique(faces)] for faces in (right, left))
            right_points = right_points * [1, -1, 1]
            np.testing.assert_array_equal(right_points[np.lexsort(right_points.T)],
                                          left_points[np.lexsort(left_points.T)])
            for faces in (right, left):
                edges = faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
                _, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
                self.assertTrue(np.all(counts == 2))
                p, q, r = model.vertices[faces].transpose(1, 0, 2)
                self.assertGreater(np.einsum("ij,ij->", p, np.cross(q, r)), 0.)
        self.assertGreater(surfaces[0].leading_edges()[-1, 2], 1.5)
        self.assertAlmostEqual(surfaces[1].leading_edges()[-1, 2], -4.)

    @unittest.skipUnless(find_spec("manifold3d"), "Tail union requires manifold3d")
    def test_tail_root_union_bridges_a_gap_and_rejects_an_out_of_range_root(self):
        section = TailFoil((0.025,), (-0.025,), 0.4)
        fin = TailSurface("ventral_fin", (56., 4.8, -1.), -90., (0., 3.),
                          (0., 3.), (6., 4.), (section,) * 2)
        base = self.model.vertices, self.model.faces, self.model.regions
        with self.assertRaisesRegex(ValueError, "must attach only to the fuselage"):
            union_tail_shells(*base, (fin,), BodyCST().mid_z_m)
        aft_fin = replace(fin, origin_m=(66.5, 4.8, -1.), leading_x_m=(0., 2.),
                          chords_m=(4., 2.))
        moved = TailPlacement(axial_shift_m=0.2, span_scale=0.9).apply(aft_fin)
        self.assertAlmostEqual(moved.leading_edges()[-1, 2], -3.7)
        vertices, faces, regions, volume, _, checks = union_tail_shells(
            *base, (moved,), BodyCST().mid_z_m)
        self.assertGreater(volume, self.model.volume_m3)
        self.assertGreater(checks["ventral_fin"]["right_overlap_volume_m3"], 0.)
        self.assertAlmostEqual(checks["ventral_fin"]["left_overlap_volume_m3"],
                               checks["ventral_fin"]["right_overlap_volume_m3"])
        self.assertGreater(checks["ventral_fin"]["right_fuselage_seam_edges"], 0)
        self.assertGreater(checks["ventral_fin"]["left_fuselage_seam_edges"], 0)
        self.assertIn("ventral_fin_right", regions)
        edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
        _, counts = np.unique(edges, axis=0, return_counts=True)
        self.assertTrue(np.all(counts == 2))
        self.assertEqual(len(vertices) - len(counts) + len(faces), 2)
        beyond_tail = TailPlacement(axial_shift_m=50.).apply(fin)
        with self.assertRaisesRegex(ValueError, "no enclosing primary cross-section"):
            union_tail_shells(*base, (beyond_tail,), BodyCST().mid_z_m)

    def test_wrapped_leading_guide_matches_both_edge_tangents(self):
        forebody = replace(self.config, axial_offset_m=-3, tail_width_m=8.37)
        wing = VspWing(((14.5, 2.5, -0.5), (53.82, 10.5, -0.5),
                        (68.32, 24.98, -1.26), (70.63, 26.98, -4.72)),
                       (72., 25., 5., 0.), 800., 53.96, 30., (45., 0., 0.), {})
        wing_root = wing.section(6.035)
        body = BodyCST(cabin_start_m=28.5, full_section_x_m=43.2, entry_scale=0.9,
                       taper_start_m=76.5, tail_x_m=90, half_width_m=4.235,
                       mid_z_m=0., upper_height_m=3.25, lower_height_m=3.25)
        junction = Junction(wing_root_x_m=wing_root[0], wing_root_y_m=wing_root[1],
                            wing_root_z_m=wing_root[2], body_start_m=24., body_end_m=85.5,
                            max_opening_deg=28., wrap_forebody=True)
        cargo = replace(self.cargo, x_min_m=50.)
        model, _ = generate_airframe(forebody, cargo, body, junction, vsp_wing=wing,
                                     chordwise_points=121, fairing_spanwise_points=65)
        source = generate_forebody(forebody)
        guide = model.leading_guide_m
        np.testing.assert_allclose(guide[0], source.tail_section[0, -1], atol=1e-10)
        np.testing.assert_allclose(guide[-1], wing_root, atol=1e-10)
        self.assertTrue(np.all(np.diff(guide[:, :2], axis=0) > 0))
        x = guide[:, 0] - guide[0, 0]
        polynomial = np.polynomial.polynomial.polyfit(x, guide[:, 1:], 3)
        derivative = np.polynomial.polynomial.polyder(polynomial)
        wing_direction = np.subtract(wing.leading[1], wing.leading[0])
        for station, tangent in ((0., source.tail_tangents[0, -1]), (x[-1], wing_direction)):
            np.testing.assert_allclose(np.polynomial.polynomial.polyval(station, derivative),
                                       tangent[1:] / tangent[0], atol=1e-9)
        self.assertGreater(model.cargo_vertical_margin_m, 0)

    def test_upper_crown_reduces_transition_grade_and_keeps_streamline_vertices(self):
        initial = replace(self.config, upper_crown_controls_m=(0., 0., 0.))
        baseline, _ = generate_airframe(initial, self.cargo)

        def max_rise_angle(model):
            x, roof = model.centerline_roof("forebody_transition").T
            return np.rad2deg(np.arctan(np.max(np.diff(roof) / np.diff(x))))

        def lower_surface_points(model):
            lower = model.faces[model.regions == "forebody_lower"]
            return np.unique(model.vertices[lower], axis=0)

        self.assertGreater(max_rise_angle(baseline), 50.)
        self.assertLess(max_rise_angle(self.model), 10.)
        np.testing.assert_array_equal(lower_surface_points(baseline), lower_surface_points(self.model))
        new = self.model.centerline_roof("forebody_transition")
        upper = self.model.centerline_roof("forebody_upper")
        self.assertGreater(new[0, 1], 2.)
        np.testing.assert_array_equal(upper[-1], new[0])
        left_slope = (upper[-1, 1] - upper[-2, 1]) / (upper[-1, 0] - upper[-2, 0])
        right_slope = (new[1, 1] - new[0, 1]) / (new[1, 0] - new[0, 0])
        self.assertAlmostEqual(left_slope, right_slope, delta=0.025)
        self.assertEqual(self.model.cargo_vertical_margin_m, baseline.cargo_vertical_margin_m)

    def test_finite_trailing_edge_and_fairing_weights(self):
        weights = ((0.0,) * 3, (0.04,) * 3, (0.0,) * 3)
        junction = replace(Junction(), upper_weights_m=weights)
        foil = replace(WingCST(), trailing_edge_gap=0.002)
        model, _ = generate_airframe(self.config, self.cargo, junction=junction, wing_cst=foil)
        replay, _ = generate_airframe(self.config, self.cargo, junction=junction, wing_cst=foil)
        self.assertIn("wing_trailing_edge", model.regions)
        self.assertIn("fairing_trailing_edge", model.regions)
        self.assertEqual(model.geometry_hash, replay.geometry_hash)
        self.assertNotEqual(model.geometry_hash, self.model.geometry_hash)

    def test_rounded_tail_joins_tangent_to_the_cone(self):
        body = BodyCST(tail_cap_radius_m=0.4)
        _, join, _ = _tail_joins(body)
        step = 1e-5
        x = np.array([join - step, join, join + step])
        radius = _body_section(body, x, 0.0)[0, :, 1]
        np.testing.assert_allclose(np.diff(radius) / step, -np.tan(np.deg2rad(18)), atol=3e-5)
        model, _ = generate_airframe(self.config, self.cargo, body)
        self.assertGreater(model.cargo_vertical_margin_m, 0)
        self.assertGreater(model.volume_m3, 0)
        aft = model.vertices[model.vertices[:, 0] > body.tail_x_m - 0.2]
        center = np.array([body.tail_x_m - body.tail_cap_radius_m, 0, body.mid_z_m])
        np.testing.assert_allclose(np.linalg.norm(aft - center, axis=1), body.tail_cap_radius_m)

    def test_mach_plane_projected_area_for_oblique_cut_through_box(self):
        vertices = np.array([[x, y, z] for x in (0., 20.) for y in (-1., 1.) for z in (-2., 2.)])
        faces = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5],
                          [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6],
                          [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
        result = mach_plane_areas(vertices, faces, [-20., 10., 40.], 3.5, [0, 45, 90])
        np.testing.assert_allclose(result, [[0., 8., 0.]] * 3)
