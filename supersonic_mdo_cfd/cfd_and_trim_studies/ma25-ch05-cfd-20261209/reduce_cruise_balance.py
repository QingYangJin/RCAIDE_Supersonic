"""Reduce the cruise CFD checks at the specified height, mass and moment origin."""
import json

from reduce import ROOT, SOURCE, read_case, write_csv

AREA_M2 = 1200.
X_REF_M = 44.816
MOMENT_LENGTH_M = 34.8472212710228
TANK1_X_M, TANK2_X_M, TANK4_X_M = 28., 45., 63.5


def loads(row, q_kpa, altitude_km, mass):
    q_area_kn = q_kpa * AREA_M2
    q_area_mn = q_area_kn/1000
    lift_kn = q_area_kn * row["CL"]
    side_kn = q_area_kn * row["CSF"]
    pitch_ref = q_area_mn * MOMENT_LENGTH_M * row["CMy"]
    cg = X_REF_M - (pitch_ref + mass["thrust_moment_assumed_mnm"]) / (q_area_mn * row["CFz"])
    aft = mass["cg_aft_m"]
    transfer = (aft - cg)*mass["cruise_mass_t"]/(TANK4_X_M-TANK2_X_M)
    fuel2 = 25.9 + transfer
    fuel4 = 60. - transfer
    t4_to_t2 = min(34.1, transfer)
    t4_to_t1 = (transfer - t4_to_t2) * (TANK4_X_M-TANK2_X_M)/(TANK4_X_M-TANK1_X_M)
    distributed_t1 = 3. + t4_to_t1
    distributed_t2 = 25.9 + t4_to_t2
    distributed_t4 = 60. - t4_to_t2 - t4_to_t1
    return dict(case=row["case"], altitude_km=altitude_km, source_state=row["state"],
                alpha_deg=row["alpha_deg"], pressure_drag_kn=q_area_kn * row["CD"],
                lift_residual_kn=lift_kn-mass["cruise_mass_t"]*9.80665,
                assumed_propulsion_pitch_mnm=mass["thrust_moment_assumed_mnm"],
                pitch_residual_at_old_cg_mnm=pitch_ref+mass["thrust_moment_assumed_mnm"]+
                    q_area_mn*(mass["cg_trim_m"]-X_REF_M)*row["CFz"],
                pitch_balance_cg_m=cg, t4_to_t2_t=transfer, t2_t=fuel2, t4_t=fuel4,
                tank_pair_capacity_ok=(0 <= fuel2 <= 60 and 0 <= fuel4 <= 60),
                capacity_example_t1_t=distributed_t1,
                capacity_example_t2_t=distributed_t2,
                capacity_example_t3_t=25.,
                capacity_example_t4_t=distributed_t4,
                capacity_example_ok=(0 <= distributed_t1 <= 110 and
                                     0 <= distributed_t2 <= 60 and 0 <= distributed_t4 <= 60),
                side_force_in_solver_axes_kn=side_kn,
                roll_moment_in_solver_axes_mnm=q_area_mn*MOMENT_LENGTH_M*row["CMx"],
                yaw_moment_at_pitch_balance_cg_in_solver_axes_mnm=q_area_mn*(
                    MOMENT_LENGTH_M*row["CMz"]-(cg-X_REF_M)*row["CSF"]))


if __name__ == "__main__":
    mass = json.loads(SOURCE.read_text(encoding="utf-8-sig"))
    targets = {"cruise-h24.3-direct": (mass["q_kpa"], 24.3),
               "cruise-h26-direct": (18.4627, 26.)}
    results = []
    for name, (q, h) in targets.items():
        row = read_case(ROOT / name)
        if row["state"] == "PASSED_WINDOW":
            results.append(loads(row, q, h, mass))
    write_csv(ROOT / "cruise-direct-load-balance.csv", results)

    coarse = read_case(ROOT / "m350-a463")
    refined = read_case(ROOT / "m350-a463-refined")
    if "CL" in refined:
        q, h = targets["cruise-h24.3-direct"]
        write_csv(ROOT / "cruise-mesh-comparison.csv",
                  [loads(coarse, q, h, mass), loads(refined, q, h, mass)])

