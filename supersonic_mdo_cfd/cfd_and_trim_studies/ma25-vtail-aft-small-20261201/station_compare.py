"""Compare V-tail stations at one cruise weight and center of gravity."""
import json
import math

from analyse import (
    CG, C_REF, G, PROP_MOMENT, Q, ROOT, S, X_REF,
    evidence, read_csv, read_json, wall_loads, write_csv,
)

BASE_SMALL = "area-165-aft-0"
AFT_SMALL = "area-165-aft-5"
BASE_LARGE = "area-271-aft-0"
AFT_LARGE = "area-271-aft-1"
FRONT_TRIM = "area-165-aft-0-inc-23"
AFT_TRIM = "area-165-aft-5-inc-18"
AFT_TRIM_EXTRA = "area-165-aft-5-inc-16"
CASES = (BASE_SMALL, AFT_SMALL, BASE_LARGE, AFT_LARGE, FRONT_TRIM, AFT_TRIM, AFT_TRIM_EXTRA)
TRIM_SERIES = {BASE_SMALL: (FRONT_TRIM, BASE_SMALL), AFT_SMALL: (AFT_SMALL, AFT_TRIM, AFT_TRIM_EXTRA)}
SMALL = read_json(ROOT / "results.json")[AFT_SMALL]["sizing"]
MASS, XCG = SMALL["mass_t"], SMALL["cg_m"]
TARGET_CL = MASS * G * 1000 / (Q * S)
WALL_GROUPS = {
    "forebody": ("forebody_",),
    "wing": ("main_wing", "wing_body_fairing"),
    "fuselage": ("fuselage",),
    "fins": ("ventral_fin",),
    "vtail": ("vertical_tail",),
}
wall_loads.HERE = ROOT
wall_loads.REF.update(area=S, chord=C_REF)


def pressure_state(name, result_path, cg):
    result = read_json(result_path)
    if not result["stable"]:
        raise ValueError(f"Unsteady solution: {result_path}")
    alpha = result["alpha_deg"]
    radians = math.radians(alpha)
    inputs = dict(mach=3.5, cg=cg, alpha=alpha, beta=0.0, variant=name,
                  state="cruise", level="coarse", order=1)
    pressure = wall_loads.integrate(result_path.parent, inputs)
    total, *parts = pressure
    unmatched = [row["region"] for row in parts
                 if sum(row["region"].startswith(tags) for tags in WALL_GROUPS.values()) != 1]
    if unmatched:
        raise ValueError(f"Unmapped surfaces: {unmatched}")
    out = dict(alpha_deg=alpha, cl=result["cl"], cd_pressure=result["cd_p"])
    for group, tags in {**WALL_GROUPS, "total": ("total",)}.items():
        rows = [row for row in pressure if row["region"].startswith(tags)]
        normal = sum(row["CFz_up"] for row in rows)
        axial = sum(row["CFx"] for row in rows)
        out[f"{group}_lift_kn"] = (normal * math.cos(radians) - axial * math.sin(radians)) * Q * S / 1000
        out[f"{group}_moment_mnm"] = sum(row["Cm"] for row in rows) * Q * S * C_REF / 1e6
    out["non_vtail_moment_mnm"] = sum(out[f"{group}_moment_mnm"] for group in WALL_GROUPS if group != "vtail")
    out["vtail_required_mnm"] = -out["non_vtail_moment_mnm"] - PROP_MOMENT
    out["residual_mnm"] = out["total_moment_mnm"] + PROP_MOMENT
    normal_history = read_csv(result_path.with_name("history.csv"))[-30:]
    solver_normal = sum(float(value) for row in normal_history
                        for key, value in row.items() if key.strip() == "CFz") / len(normal_history)
    solver_moment = (result["cm"] * C_REF + solver_normal * (cg - X_REF)) * Q * S / 1e6
    if abs(out["total_lift_kn"] * 1000 / (Q * S) - result["cl"]) > 3e-4:
        raise ValueError(f"Surface lift closure failed: {result_path}")
    if abs(out["total_moment_mnm"] - solver_moment) > 0.05:
        raise ValueError(f"Surface moment closure failed: {result_path}")
    if abs(out["non_vtail_moment_mnm"] + out["vtail_moment_mnm"] - out["total_moment_mnm"]) > 1e-8:
        raise ValueError(f"Surface partition closure failed: {result_path}")
    out["solver_pressure_moment_mnm"] = solver_moment
    return out


def interpolate(first, second, key, target):
    fraction = (target - first[key]) / (second[key] - first[key])
    if not 0 <= fraction <= 1:
        return None
    return {key: value + fraction * (second[key] - value) for key, value in first.items()}


def case_states(name, cg):
    paths = sorted((ROOT / name / "airframe" / "coarse").glob("M3.5-a*/result.json"))
    paths = [path for path in paths if read_json(path)["stable"]]
    if len(paths) < 2:
        return []
    incidence = read_json(ROOT / name / "design.json")["incidence"]
    return [dict(incidence_deg=incidence, **pressure_state(name, path, cg)) for path in paths]


def at_value(states, key, target):
    for first, second in zip(states, states[1:]):
        point = interpolate(first, second, key, target)
        if point is not None:
            return point
    return None


def independent_load_estimate():
    wing = evidence["cfd"]["naked_metrics"]
    baseline_cl = evidence["cfd"]["target_cl"]
    delta_alpha = (TARGET_CL - baseline_cl) / wing["cl_alpha"]
    moment_at_weight = (
        wing["moment_mnm"]
        + wing["cm_alpha"] * delta_alpha * C_REF * Q * S / 1e6
        + (XCG - CG) * TARGET_CL * Q * S / 1e6
    )
    # The wing and body carry the added load needed to offset tail downforce.
    wing_lever = (-wing["cm_alpha"] * C_REF / wing["cl_alpha"]
                  - (XCG - CG) * wing["cx_force_ref_alpha"] / wing["cl_alpha"])
    results = {}
    for name in (BASE_SMALL, AFT_SMALL, BASE_LARGE, AFT_LARGE):
        tail = read_json(ROOT / name / "geometry.json")["installed_surfaces"]["vertical_tail"]
        lever = tail["lift_x_m"] - XCG
        downforce = (-moment_at_weight - PROP_MOMENT) * 1000 / (lever - wing_lever)
        results[name] = dict(lever_m=lever, tail_downforce_kn=downforce,
                             vtail_moment_mnm=downforce * lever / 1000,
                             alpha_deg=wing["alpha"] + math.degrees(
                                 delta_alpha + downforce * 1000 / (Q * S * wing["cl_alpha"])))
    return dict(wing_lever_m=wing_lever, moment_at_weight_mnm=moment_at_weight, cases=results)


def run():
    data = {name: case_states(name, XCG) for name in CASES}
    equal_lift = {name: at_value(states, "cl", TARGET_CL) for name, states in data.items()}
    common_alpha = {name: at_value(states, "alpha_deg", 5.5) for name, states in data.items()}
    trim = {}
    trim_brackets = {}
    for base, series in TRIM_SERIES.items():
        for left, right in zip(series, series[1:]):
            a, b = equal_lift[left], equal_lift[right]
            if a is None or b is None:
                continue
            point = interpolate(a, b, "residual_mnm", 0.0)
            if point is not None:
                trim[base] = point
                trim_brackets[base] = [left, right]
                break
    large_intended = at_value(case_states(BASE_LARGE, CG), "cl", evidence["cfd"]["target_cl"])
    output = dict(mach=3.5, mass_t=MASS, cg_m=XCG, target_cl=TARGET_CL, prop_mnm=PROP_MOMENT,
                  equal_lift=equal_lift, common_alpha=common_alpha, trim=trim, trim_brackets=trim_brackets,
                  large_original_mass_cg=large_intended, independent=independent_load_estimate())
    (ROOT / "station-compare.json").write_text(
        json.dumps(output, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    table = []
    for condition, points in (("equal_lift", equal_lift), ("alpha_5.5", common_alpha), ("trim", trim)):
        table.extend(dict(condition=condition, case=name, **point)
                     for name, point in points.items() if point is not None)
    if table:
        write_csv(ROOT / "station-compare.csv", table)
    print(json.dumps(output["independent"], indent=2))


if __name__ == "__main__":
    run()
