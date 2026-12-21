"""Mach 3 RCAIDE drag audit for a synthetic isolated delta wing."""

import csv
from importlib.metadata import version
from pathlib import Path
import sys

import numpy as np
import RCAIDE
from RCAIDE.Framework.Analyses.Aerodynamics.Vortex_Lattice_Method import Vortex_Lattice_Method
from RCAIDE.Framework.Core import Data
from RCAIDE.Framework.Mission.Common import Results, State
from RCAIDE.Library.Components.Wings import Main_Wing
from RCAIDE.Library.Components.Wings.Segments import Segment
from RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.VLM import VLM
from RCAIDE.Library.Methods.Geometry.Planform.wing_planform import wing_planform

MACH = 3.0
ALTITUDE = 21500.0
BASE_REF_AREA = 57.0
TARGET_CL = 0.092
GRIDS = ((18, 9), (30, 15), (48, 24), (60, 30))


def vehicle_for(fold, area_scale):
    vehicle = RCAIDE.Vehicle()
    wing = Main_Wing()
    wing.tag = "main_wing"
    wing.xz_plane_symmetric = True
    wing.chords.root = 11.0
    wing.transition_x_upper = wing.transition_x_lower = 0.0
    # Preserve chord and x locations while rotating outer-panel stations about
    # their streamwise hinge. The semispan is 5 m in the unfolded geometry.
    developed_y = np.array([0.0, 3.5, 5.0])
    projected_y = developed_y.copy()
    projected_y[-1] = 3.5 + 1.5 * np.cos(np.radians(fold))
    wing.spans.projected = 2 * projected_y[-1]
    chords = np.array([11.0, 3.58, 0.4])
    quarter_chord_x = 11 - 0.75 * chords
    sweeps = np.arctan(np.diff(quarter_chord_x) / np.diff(projected_y))
    for index, tag in enumerate(("root", "hinge", "tip")):
        segment = Segment()
        segment.tag = tag
        segment.percent_span_location = projected_y[index] / projected_y[-1]
        segment.root_chord_percent = chords[index] / chords[0]
        segment.thickness_to_chord = 0.025
        segment.twist = 0.0
        segment.dihedral_outboard = np.radians(fold if tag == "hinge" else 0)
        if index < len(sweeps):
            segment.sweeps.quarter_chord = sweeps[index]
        wing.append_segment(segment)
    wing_planform(wing)
    vehicle.append_component(wing)
    vehicle.reference_area = BASE_REF_AREA * area_scale
    vehicle.reference_chord = wing.chords.mean_aerodynamic
    vehicle.reference_span = 10.0
    vehicle.length = 11.0
    vehicle.mass_properties.center_of_gravity = [[0.27 * 11, 0.0, 0.0]]
    return vehicle


def run(fold, grid, alpha, area_scale=1.0, suction=1.0):
    v = vehicle_for(fold, area_scale)
    analysis = Vortex_Lattice_Method()
    s = analysis.settings
    s.use_surrogate = False
    s.number_of_spanwise_vortices, s.number_of_chordwise_vortices = grid
    s.floating_point_precision = np.float64
    s.leading_edge_suction_multiplier = suction
    s.fuselage_lift_correction = 1.0
    s.trim_drag_correction_factor = 1.0
    analysis.initialize(v)

    state = State()
    state.conditions = c = Results()
    state.analyses = Data(aerodynamics=analysis)
    c.aerodynamics.angles.alpha[:] = np.radians(alpha)
    atmosphere = RCAIDE.Framework.Analyses.Atmospheric.US_Standard_1976().compute_values(ALTITUDE)
    freestream = c.freestream
    for key in ("density", "temperature", "pressure", "dynamic_viscosity", "speed_of_sound"):
        freestream[key] = atmosphere[key]
    freestream.gravity[:] = 9.80665
    freestream.altitude[:] = ALTITUDE
    freestream.mach_number[:] = MACH
    freestream.velocity[:] = MACH * freestream.speed_of_sound
    freestream.reynolds_number[:] = freestream.density * freestream.velocity / freestream.dynamic_viscosity
    freestream.dynamic_pressure[:] = 0.5 * freestream.density * freestream.velocity**2

    first_call = {}

    def capture(frame, event, returned):
        if event == "return" and frame.f_code is VLM.__code__ and not first_call and returned is not None:
            local = frame.f_locals
            first_call["cd_local_force"] = float(np.sum(local["CDC"] * local["ES"]) / local["S_ref"])
            first_call["cd_trefftz"] = returned.CDrag_induced.item()
            first_call["cl_vlm"] = returned.CLift.item()

    previous_profile = sys.getprofile()
    sys.setprofile(capture)
    try:
        analysis.evaluate(state, v)
    finally:
        sys.setprofile(previous_profile)

    drag = c.aerodynamics.coefficients.drag
    cl = c.aerodynamics.coefficients.lift.total.item()
    row = dict(
        mach=MACH, altitude_m=ALTITUDE, fold_deg=fold, nspan=grid[0], nchord=grid[1],
        alpha_deg=alpha, ref_area=v.reference_area, wing_ref_area=v.wings.main_wing.areas.reference,
        wing_wetted_area=v.wings.main_wing.areas.wetted, suction_multiplier=suction, cl=cl, **first_call,
        cd_parasite=drag.parasite.total.item(), cd_induced=drag.induced.total.item(),
        cd_wave_lift=drag.compressible.wave.lift.item(), cd_wave_volume=drag.compressible.wave.volume.item(),
        cd_misc=drag.miscellaneous.total.item(), cd_cooling=drag.cooling.total.item(),
        cd_form=drag.form.total.item(), cd_trim=drag.trim.total.item(), cd_total=drag.total.item(),
    )
    row["ld_trefftz"] = cl / row["cd_trefftz"]
    row["ld_total"] = cl / row["cd_total"]
    breakdown = sum(row[key] for key in ("cd_parasite", "cd_induced", "cd_wave_lift", "cd_wave_volume",
                                        "cd_misc", "cd_cooling", "cd_form", "cd_trim"))
    if not np.isclose(breakdown, row["cd_total"], rtol=1e-9, atol=1e-12):
        raise RuntimeError(f"Drag buildup does not close: {row}")
    return row


def matched_cl(fold, grid, lower, upper):
    if not lower["cl"] <= TARGET_CL <= upper["cl"]:
        raise RuntimeError(f"CL target is outside the angle bracket for {fold=}, {grid=}")
    alpha = float(np.interp(TARGET_CL, [lower["cl"], upper["cl"]], [lower["alpha_deg"], upper["alpha_deg"]]))
    result = run(fold, grid, alpha)
    if abs(result["cl"] - TARGET_CL) > 0.00005:
        slope = (result["cl"] - lower["cl"]) / (alpha - lower["alpha_deg"])
        result = run(fold, grid, alpha + (TARGET_CL - result["cl"]) / slope)
    if abs(result["cl"] - TARGET_CL) > 0.00005:
        raise RuntimeError(f"CL interpolation missed target: {result}")
    return result


def main():
    print("RCAIDE", version("rcaide-leads"), RCAIDE.__file__, flush=True)
    rows = []
    for fold in (0, -60):
        for grid in GRIDS:
            low, high = (run(fold, grid, alpha) for alpha in (3.0, 6.0))
            rows.extend((dict(case="angle", **low), dict(case="angle", **high)))
            match = matched_cl(fold, grid, low, high)
            rows.append(dict(case="matched_cl", **match))
            print(f"fold {fold:+d}, grid {grid}, alpha {match['alpha_deg']:.3f}, "
                  f"CL {match['cl']:.5f}, CD {match['cd_total']:.6f}, L/D {match['ld_total']:.3f}", flush=True)
        rows.append(dict(case="double_ref", **run(fold, GRIDS[1], 3.0, area_scale=2.0)))
        rows.append(dict(case="no_suction", **run(fold, GRIDS[1], 3.0, suction=0.0)))
    with Path(__file__).with_name("mach3_delta.csv").open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
