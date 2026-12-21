
import csv
import hashlib
import json
from pathlib import Path
from statistics import mean

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager, pyplot as plt

HERE = Path(__file__).resolve().parent
TAIL = HERE.parent / "ma25-vtail-aft-small-20261201"
FIXED = HERE.parent / "ma25-fixed-tail-20261201"
LAYOUT = HERE.parent / "ma25-cruise-cg-trim-20261201"
NAME = "area-165-aft-3"
MAC, XREF, CREF, QS, G = 34.79946436537119, 44.816, 34.8472212710228, 18462.7 * 1200, 9.80665
TANK_X = (28., 45., 52.5, 63.5)
CAPACITY = (110., 60., 25., 60.)
NOSE_AXLE, MAIN_AXLE = 12., 57.
NOSE_REFERENCE = .08
PAYLOAD, PROPULSION = 45., 46.4
BASE_PAYLOAD_X = 61.
sources = set()


def read_rows(path):
    sources.add(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, skipinitialspace=True))


def read_json(path):
    sources.add(path)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_csv(name, rows):
    with (HERE / name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def tank_moment(tank):
    return sum(m * x for m, x in zip(tank, TANK_X))


def load_fuel(fuel, aft, reserve=0.):
    load = [reserve, 0., 0., 0.]
    remaining = fuel - reserve
    for i in (reversed(range(4)) if aft else range(4)):
        fill = min(remaining, CAPACITY[i] - load[i])
        load[i] += fill
        remaining -= fill
    assert abs(remaining) < 1e-9
    return load


sizing = next(r for r in read_rows(TAIL / "pitch-sizing.csv") if r["case"] == NAME)
comparison = next(r for r in read_rows(TAIL / "station76-comparison.csv") if r["root_station_m"] == "76")
comparison_basis = read_json(TAIL / "station-compare.json")
fixed = read_json(FIXED / "results.json")["candidate"]["fuel"]
old_layout = read_json(LAYOUT / "evidence.json")
mass, cg0 = (float(sizing[key]) for key in ("mass_t", "cg_m"))
neutral = float(comparison["trim_neutral_point_m"])
cargo_translation = old_layout["cargo_full_box_sampled_max_shift_m"]
nacelle_cap = 90. - (max(old_layout["nacelle_current_le_m"]) + old_layout["nacelle_length_m"])
cruise_fuel = fixed["cruise"]["design"][-1]["fuel"]
dry_mass = mass - sum(cruise_fuel)
dry_moment = mass * cg0 - tank_moment(cruise_fuel)
states = {}
for state in ("rotation", "approach"):
    fuel = fixed[state]["fuel_t"]
    state_mass = dry_mass + fuel
    front, rear = load_fuel(fuel, False), load_fuel(fuel, True)
    states[state] = dict(mass_t=state_mass, front_fuel_t=front, rear_fuel_t=rear,
                         cg_front_m=(dry_moment + tank_moment(front))/state_mass,
                         cg_rear_m=(dry_moment + tank_moment(rear))/state_mass)


def margin(cg):
    return 100. * (neutral - cg) / MAC


def nose_fraction(cg):
    return (MAIN_AXLE - cg) / (MAIN_AXLE - NOSE_AXLE)


land = states["approach"]
ground_limit_cg = MAIN_AXLE - NOSE_REFERENCE * (MAIN_AXLE - NOSE_AXLE)
fixed_moment_for_reference = (ground_limit_cg - land["cg_front_m"]) * land["mass_t"]
fixed_moment_for_zero = (MAIN_AXLE - land["cg_front_m"]) * land["mass_t"]


def evaluate(label, cargo_x, move, moving_mass=PROPULSION):
    cargo_moment = PAYLOAD * (cargo_x - BASE_PAYLOAD_X)
    nacelle_moment = moving_mass * move
    dm = cargo_moment + nacelle_moment
    cg = cg0 + dm / mass
    out = dict(scenario=label, cargo_cg_m=cargo_x, nacelle_shift_m=move,
               moving_propulsion_t=moving_mass, cargo_moment_tm=cargo_moment,
               nacelle_moment_tm=nacelle_moment, added_moment_tm=dm, cruise_cg_m=cg,
               static_margin_pct=margin(cg),
               nacelle_tail_max_m=90. - nacelle_cap + move)
    for name, state in states.items():
        for end in ("front", "rear"):
            state_cg = state[f"cg_{end}_m"] + dm / state["mass_t"]
            out[f"{name}_{end}_cg_m"] = state_cg
            out[f"{name}_{end}_nose_load_pct"] = 100. * nose_fraction(state_cg)
    return out


layouts = [
    evaluate("现状", 61., 0.),
    evaluate("小幅组合", 63., 1.),
    evaluate("货位后置", 68., 0.),
    evaluate("短舱外廓站位上限", 61., nacelle_cap),
    evaluate("整舱平移极限与短舱外廓上限", 61. + cargo_translation, nacelle_cap),
    evaluate("舱内后置试算", 74., 0.),
    evaluate("舱内后置与短舱外廓上限", 74., nacelle_cap),
    evaluate("舱内后置与短舱外廓上限，85% 推进组随动", 74., nacelle_cap, .85 * PROPULSION),
    evaluate("货物质心压到舱末端，数学上界", 77., nacelle_cap),
    evaluate("仅货位小幅后移", 64., 0.),
]
targets = []
for sm in (5., 4., 3.):
    goal = neutral - MAC * sm / 100
    required = (goal - cg0) * mass
    row = evaluate(f"{sm:g}% MAC 目标", 74., (required - PAYLOAD * (74. - 61.))/PROPULSION)
    row["gap_from_cargo74_nacelle_cap_tm"] = required - layouts[6]["added_moment_tm"]
    row["extra_cruise_fuel_moment_at_8pct_landing_tm"] = required - fixed_moment_for_reference
    row["focus_needed_at_cargo74_nacelle_cap_m"] = layouts[6]["cruise_cg_m"] + sm/100*MAC
    targets.append(row)
write_csv("layout-screen.csv", layouts)
write_csv("target-screen.csv", targets)


def interpolate(a, b, fraction):
    return [x + fraction * (y - x) for x, y in zip(a, b)]


def pressure_points(target_cl):
    out = []
    for design in sorted(TAIL.glob(NAME + "*")):
        paths = sorted((design / "airframe" / "coarse").glob("M3.5-a*/result.json"))
        if len(paths) != 2:
            continue
        cases = [read_json(path) for path in paths]
        if not all(case["stable"] for case in cases):
            continue
        lift = [case["cl"] for case in cases]
        f = (target_cl - lift[0]) / (lift[1] - lift[0])
        if not 0 <= f <= 1:
            continue
        normals = []
        for path in paths:
            rows = read_rows(path.with_name("history.csv"))
            normals.append(mean(float(value) for row in rows[-30:] for key, value in row.items()
                                if key.strip() == "CFz"))
        a, cm, normal, cd = interpolate(
            [cases[0][k] for k in ("alpha_deg", "cm")] + [normals[0], cases[0]["cd_p"]],
            [cases[1][k] for k in ("alpha_deg", "cm")] + [normals[1], cases[1]["cd_p"]], f)
        focus = XREF - CREF * (cases[1]["cm"] - cases[0]["cm"]) / (normals[1] - normals[0])
        out.append((read_json(design / "design.json")["incidence"], a, cm, normal, cd, focus))
    return sorted(out)


def residual(point, cg):
    _, _, cm, normal, _, _ = point
    return QS / 1e6 * (cm*CREF + (cg-XREF)*normal) + .8


def trim(points, cg):
    for a, b in zip(points, points[1:]):
        ma, mb = residual(a, cg), residual(b, cg)
        if ma*mb <= 0 and ma != mb:
            inc, alpha, _, _, cd, focus = interpolate(a, b, -ma/(mb-ma))
            return dict(trim_incidence_deg=inc, trim_alpha_deg=alpha, trim_pressure_drag_kn=cd*QS/1000,
                        trim_neutral_m=focus, trim_sm_pct=100.*(focus-cg)/MAC, bracket=f"{a[0]} to {b[0]}")
    return dict(trim_incidence_deg=None, trim_alpha_deg=None, trim_pressure_drag_kn=None,
                trim_neutral_m=None, trim_sm_pct=None, bracket=None)


points = pressure_points(mass*1000*G/QS)
assert len(points) >= 3
replay = trim(pressure_points(comparison_basis["target_cl"]), comparison_basis["cg_m"])
assert abs(replay["trim_incidence_deg"] - float(comparison["trim_incidence_deg"])) < .04
assert abs(replay["trim_neutral_m"] - neutral) < .02
trim_rows = []
base_inc = trim(points, cg0)["trim_incidence_deg"]
base_a, base_b = next((a, b) for a, b in zip(points, points[1:]) if a[0] <= base_inc <= b[0])
base_point = interpolate(base_a, base_b, (base_inc-base_a[0])/(base_b[0]-base_a[0]))
for row in layouts + targets:
    cg = row["cruise_cg_m"]
    fixed_inc_residual = residual(base_point, cg)
    trim_rows.append(dict(scenario=row["scenario"], cruise_cg_m=cg, **trim(points, cg),
                          pitch_at_baseline_incidence_mnm=fixed_inc_residual,
                          residual_range_min_mnm=min(residual(p,cg) for p in points),
                          residual_range_max_mnm=max(residual(p,cg) for p in points)))
write_csv("cruise-trim-screen.csv", trim_rows)
assert abs(layouts[0]["approach_front_cg_m"] - land["cg_front_m"]) < 1e-10
assert all(row["static_margin_pct"] > 5 for row in layouts)
assert all(row["approach_front_nose_load_pct"] < 0. for row in targets)
summary = dict(mass_t=mass, cg_m=cg0, neutral_m=neutral, mac_m=MAC, dry_mass_t=dry_mass,
               dry_moment_tm=dry_moment, cruise_fuel_t=cruise_fuel, ground_states=states,
               landing_reference_nose_load_pct=100.*NOSE_REFERENCE,
               fixed_moment_at_landing_reference_tm=fixed_moment_for_reference,
               fixed_moment_at_zero_nose_load_tm=fixed_moment_for_zero,
               max_cruise_cg_at_landing_reference_m=cg0 + fixed_moment_for_reference/mass,
               min_cruise_margin_at_landing_reference_pct=margin(cg0 + fixed_moment_for_reference/mass),
               pressure_samples_incidence_deg=[point[0] for point in points], reference_trim_replay=replay,
               sources_sha256={str(file):hashlib.sha256(file.read_bytes()).hexdigest() for file in sorted(sources)})
(HERE / "inputs-and-checks.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

font_manager.fontManager.addfont(r"C:\Windows\Fonts\simhei.ttf")
plt.rcParams.update({"font.family": ["SimHei", "DejaVu Sans"], "axes.unicode_minus": False,
                     "axes.spines.top": False, "axes.spines.right": False, "font.size": 11})
fig, (ax, ground) = plt.subplots(2, 1, figsize=(10.6, 7.3), gridspec_kw={"height_ratios": [1.35, 1.]},
                                 layout="constrained")
fig.suptitle("Ma25  货位与短舱后移的重心筛选", fontsize=17, x=.06, ha="left")
ax.set_title("Ma 3.5 巡航  ·  165 m² V 尾，根部前缘站位 76 m", loc="left", fontsize=12)
ax.axvspan(targets[0]["cruise_cg_m"], targets[-1]["cruise_cg_m"], color="#27846f", alpha=.17)
ax.axvline(neutral, color="#27364d", ls="--")
ax.text(neutral-.03, 4.4, f"中立点 {neutral:.2f} m", ha="right", color="#27364d")
ax.text(targets[1]["cruise_cg_m"], 4.4, "3–5% MAC", ha="center", color="#185c4d")
picked = [0, 9, 2, 4, 6]
for y, i in enumerate(reversed(picked)):
    item = layouts[i]
    ax.scatter(item["cruise_cg_m"], y, s=51, color="#167d76" if i in (0, 9) else "#275883", zorder=3)
    ax.text(item["cruise_cg_m"]+.09, y, f"{item['cruise_cg_m']:.2f} m  /  {item['static_margin_pct']:.2f}%",
            va="center", fontsize=10)
ax.set_yticks(range(len(picked)), [layouts[i]["scenario"] for i in reversed(picked)])
ax.set_xlim(54.65, 60.38)
ax.set_ylim(-.6, 4.8)
ax.set_xlabel("重心与中立点站位 / m（机鼻为原点）")
ax.grid(alpha=.23, axis="x")
ground.set_title("着陆  ·  剩余燃油取容量允许的最前分配", loc="left", fontsize=12)
dm_max = targets[-1]["added_moment_tm"] + 55
xs = [0., dm_max]
ys = [100.*nose_fraction(land["cg_front_m"] + x/land["mass_t"]) for x in xs]
ground.plot(xs, ys, color="#275883", linewidth=1.9)
ground.axhline(8, color="#247d69", ls=":", label="报告中 8% 前轮静载参考")
ground.axhline(0, color="#a04a3b", ls="--", label="前轮静载降至零")
ground.axvspan(targets[0]["added_moment_tm"], targets[-1]["added_moment_tm"], color="#27846f", alpha=.17)
for i in (9, 2, 6):
    item = layouts[i]
    ground.scatter(item["added_moment_tm"], item["approach_front_nose_load_pct"], s=42, color="#275883", zorder=3)
    ground.annotate(f"{item['approach_front_nose_load_pct']:.2f}%", (item["added_moment_tm"], item["approach_front_nose_load_pct"]),
                    xytext=(5, 6), textcoords="offset points", fontsize=9)
ground.set(xlim=(0, dm_max), ylim=(-4, 11), xlabel="永久后移的质量矩 / (t·m)", ylabel="前轮静载 / 全机重力 (%)")
ground.legend(loc="upper right", frameon=False, fontsize=9)
ground.grid(alpha=.23, axis="y")
fig.savefig(HERE / "cg-layout.png", dpi=175)
plt.close(fig)
print(json.dumps({key: summary[key] for key in ("ground_states", "max_cruise_cg_at_landing_reference_m",
    "min_cruise_margin_at_landing_reference_pct", "pressure_samples_incidence_deg", "reference_trim_replay")}, indent=2))



