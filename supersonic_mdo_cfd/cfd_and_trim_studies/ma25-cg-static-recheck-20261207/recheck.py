from pathlib import Path
import csv
import json
import math

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parent
ROOT = OUT.parent
CASE = ROOT / "ma25-tail-trim-drag-20261207" / "tail-plus-1deg-outer-washout"
LAYOUT = ROOT / "ma25-cg-layout-station76-20261202"
TAIL = ROOT / "ma25-vtail-aft-small-20261201"
FIXED = ROOT / "ma25-fixed-tail-20261201"
VIZ = Path("C:/Users/pc/.codex/visualizations/2026/11/30/01a22c3b-8d98-7ea2-b666-f8938633747a")

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))

def write_table(path, header, values):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(values)

config = read(CASE / "geometry.json")
reference = read(ROOT / "ma25-ch04-sec02-uniform3-20261130" / "cg-focus-evidence.json")
mac, le = reference["mac_m"], reference["mac_le_m"]
xref, c_moment, area = (reference[key] for key in
                       ("cfd_moment_reference_x_m", "cfd_moment_length_m", "solver_area_m2"))
tank_x = (28.0, 45.0, 52.5, 63.5)
capacity = (110.0, 60.0, 25.0, 60.0)
aft_fuel = (3.0, 25.9, 25.0, 60.0)
fore_fuel = (110.0, 3.9, 0.0, 0.0)
propulsion_moment = 0.8

ledger_file = VIZ / "ma25-cruise-cg-ledger.csv"
ledger = rows(ledger_file)
old_tail = read(FIXED / "results.json")["candidate"]["surfaces"]
old_geo = read(FIXED / "recommended" / "geometry.json")["installed_surfaces"]["vertical_tail"]
mass_geo = read(TAIL / "area-165-aft-3" / "geometry.json")["installed_surfaces"]["vertical_tail"]
assert config["tail"]["x_v"] == 76 and config["tail"]["area_m2"] == 165
# Reconstruct the inherited mass model, including the rounded intermediate V-tail
# mass used in the original replacement calculation. The two rows sum to the actual
# retained correction; their difference from one modeled part is 0.00224 t.
nominal_reference_vtail = 0.039 * old_tail["area"]
removed_reference_vtail = 9.93
tail_mass = removed_reference_vtail * mass_geo["wetted_m2"] / old_geo["wetted_m2"]
fixed_mass_rows = [(name, float(mass), float(x), float(mom), "继承部件台账")
                   for name, mass, _, x, _, mom, *_ in ledger[1:9]]
fixed_mass_rows[2] = ("原尾部质量组保留部分", 2.4, 64.8, 2.4*64.8, "原组 6.4 t 减替换的 4.0 t")
fixed_mass_rows[7] = ("商载", 45.0, 64.0, 45.0*64.0, "沿用选定货位")
fin_mass = 0.045 * old_tail["f_area"]
fixed_mass_rows.extend([
    ("双 V 尾", tail_mass, mass_geo["lift_x_m"], tail_mass * mass_geo["lift_x_m"], "站位 76 m 质量模型的湿面积估重"),
    ("固定双腹鳍", fin_mass, old_tail["x_f"], fin_mass * old_tail["x_f"], "继承等效面积估重"),
    ("尾部质量台账口径修正", nominal_reference_vtail-removed_reference_vtail, None,
     nominal_reference_vtail*old_tail["x"]-removed_reference_vtail*old_geo["lift_x_m"],
     "原概念尾质量与替换模型的舍入及站位口径差")])
dry_mass = math.fsum(row[1] for row in fixed_mass_rows)
dry_moment = math.fsum(row[3] for row in fixed_mass_rows)

def mass_and_cg(fuel):
    m = dry_mass + math.fsum(fuel)
    moment = dry_moment + math.fsum(mi * xi for mi, xi in zip(fuel, tank_x))
    return m, moment, moment/m

mass, aft_moment, aft_cg = mass_and_cg(aft_fuel)
_, _, fore_cg = mass_and_cg(fore_fuel)
stored = read(LAYOUT / "performance-76-summary.json")["cruise"]
assert abs(mass-stored["mass_t"]) < 1e-8
assert abs(aft_cg-stored["cg_m"]) < 1e-7

def latest_samples():
    files = sorted(CASE.glob("airframe/coarse/M3.5-a*/result.json"))
    data = sorted((read(path) for path in files), key=lambda a: a["alpha_deg"])
    assert len(data) == 2
    for sample in data:
        assert sample["exit_code"] == 0 and sample["stable"] and sample["order"] == 1
        assert sample["residual_drop"] >= 2
        assert max(sample[key] for key in ("cl_span", "cm_span", "cd_span")) <= 0.0003
    return data

lo, hi = latest_samples()
temp_26, lapse, gas_constant, g = 222.65, 0.001, 287.05287, 9.80665
alt_km = 24.30
q_kpa = 18.4627 * ((temp_26+1000*lapse*(alt_km-26))/temp_26)**(-g/(gas_constant*lapse))
required_cl = mass*g/(q_kpa*area)
fraction = (required_cl-lo["cl"])/(hi["cl"]-lo["cl"])
assert 0 <= fraction <= 1
interp = lambda key: lo[key]+fraction*(hi[key]-lo[key])
alpha = interp("alpha_deg")
a_interval = math.radians(hi["alpha_deg"]-lo["alpha_deg"])
d_cfz = (hi["cfz"]-lo["cfz"])/a_interval
d_cm = (hi["cm"]-lo["cm"])/a_interval
neutral = xref-c_moment*d_cm/d_cfz
normal_kn = q_kpa*area*interp("cfz")
pitch_ref = q_kpa*area*c_moment*interp("cm")/1000 + propulsion_moment
trim_cg = xref-1000*pitch_ref/normal_kn
transfer = (aft_cg-trim_cg)*mass/(tank_x[3]-tank_x[1])
trim_fuel = (aft_fuel[0], aft_fuel[1]+transfer, aft_fuel[2], aft_fuel[3]-transfer)
for value, cap in zip(trim_fuel, capacity):
    assert 0 <= value <= cap
trim_mass, trim_moment, closure_cg = mass_and_cg(trim_fuel)
assert math.isclose(trim_mass,mass,abs_tol=1e-9)
assert math.isclose(closure_cg,trim_cg,abs_tol=1e-9)

pct_mac = lambda x: 100*(x-le)/mac
margin = lambda x: 100*(neutral-x)/mac
cma_trim = d_cm+(trim_cg-xref)*d_cfz/c_moment
def output_state(label, fuel, calc_margin):
    m, mom, cg = mass_and_cg(fuel)
    return [label, *fuel, m, mom, cg, pct_mac(cg), margin(cg) if calc_margin else None]

fixed = read(FIXED / "results.json")["candidate"]["fuel"]
takeoff = fixed["rotation"]["fuel_t"]
landing = fixed["approach"]["fuel_t"]
states = [
    output_state("使用空机（含机组，无商载、无燃油）", (0,0,0,0), False),
    output_state("零油（含45 t商载）", (0,0,0,0), False),
    output_state("起飞容量前界", (110,takeoff-110,0,0), False),
    output_state("起飞容量后界", (takeoff-145,60,25,60), False),
    output_state("巡航容量前界", fore_fuel, False),
    output_state("巡航容量后界（T1保留3 t）", aft_fuel, True),
    output_state("巡航零舵配平", trim_fuel, True),
    output_state("进近容量前界", (landing,0,0,0), False),
    output_state("进近容量后界", (0,0,0,landing), False),
]
oew_mass, oew_moment = dry_mass-45, dry_moment-45*64
states[0][5:9] = [oew_mass,oew_moment,oew_moment/oew_mass,pct_mac(oew_moment/oew_mass)]
write_table(OUT/"重心工况.csv", ["工况","T1 (t)","T2 (t)","T3 (t)","T4 (t)","质量 (t)",
            "质量矩 (t·m)","重心 (m)","重心 (% MAC)","巡航定舵静裕度 (% MAC)"], states)
entries = fixed_mass_rows + [(f"T{i} 燃油", m, x, m*x, "零舵配平的容量内调油试算")
                             for i,(m,x) in enumerate(zip(trim_fuel,tank_x),1)]
write_table(OUT/"巡航配平质量明细.csv", ["部件或载荷","质量 (t)","占总质量 (%)","站位 (m)",
            "质量矩 (t·m)","取法"],
            [[n,m,100*m/mass,x,mom,src] for n,m,x,mom,src in entries] +
            [["合计",trim_mass,100,closure_cg,trim_moment,"质量矩求和"]])

target_cg = [neutral-.05*mac, neutral-.03*mac]
summary = dict(geometry_hash=config["geometry_hash"], mach=3.5, altitude_km=alt_km, q_kpa=q_kpa,
               alpha_deg=alpha, required_cl=required_cl, dry_mass_t=dry_mass, dry_moment_tm=dry_moment,
               cruise_mass_t=mass, trim_moment_tm=trim_moment, cg_trim_m=trim_cg,
               cg_trim_pct_mac=pct_mac(trim_cg), cg_fore_m=fore_cg, cg_aft_m=aft_cg,
               mac_m=mac, mac_le_m=le, neutral_m=neutral, neutral_pct_mac=pct_mac(neutral),
               static_margin_trim_pct=margin(trim_cg), static_margin_aft_pct=margin(aft_cg),
               cm_alpha_trim_per_rad=cma_trim, delta_neutral_cg_m=neutral-trim_cg,
               transfer_t4_to_t2_t=transfer, trim_fuel_t=trim_fuel,
               target_cg_for_3_to_5_pct_m=target_cg, minimum_target_gap_m=target_cg[0]-aft_cg,
               moment_at_aft_mnm=pitch_ref+(aft_cg-xref)*normal_kn/1000,
               thrust_moment_assumed_mnm=propulsion_moment, sample_alpha_deg=[lo["alpha_deg"],hi["alpha_deg"]])
(OUT/"复算结果.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps(summary,ensure_ascii=True,indent=2))

plt.rcParams.update({"font.sans-serif":["Microsoft YaHei"],"axes.unicode_minus":False})
fig,(full,detail) = plt.subplots(2,1,figsize=(10,5.4),layout="constrained",
                                gridspec_kw={"height_ratios":[1,2]})
fig.suptitle("Ma25 优化构型的巡航重心与纵向静稳定性",fontsize=16,weight="bold")
for ax in (full,detail):
    ax.set_yticks([])
    ax.spines[["left","right","top"]].set_visible(False)
    ax.grid(axis="x",alpha=.2)
full.hlines(0,le,le+mac,lw=6,color="#7394b7")
full.scatter([le, le+mac],[0,0],color="#385472",zorder=3)
full.text(le,.2,f"MAC 前缘  {le:.3f} m",ha="left")
full.text(le+mac,.2,f"MAC 后缘  {le+mac:.3f} m",ha="right")
full.axvspan(52.5,62,alpha=.13,color="#7394b7")
full.set(xlim=(44,82),ylim=(-.4,.6))
detail.axvspan(*target_cg,color="#e5aa45",alpha=.27)
detail.text(sum(target_cg)/2,.36,"3–5% MAC\n所需重心区间",ha="center",va="bottom",fontsize=9)
detail.axvline(trim_cg,ymin=.20,ymax=.77,color="#176c65",lw=2)
detail.axvline(aft_cg,ymin=.12,ymax=.42,color="#6d7d8c",lw=1,ls="--")
detail.axvline(neutral,ymin=.20,ymax=.77,color="#9c493f",lw=2)
detail.text(trim_cg-.09,1.12,f"零舵配平重心\n{trim_cg:.3f} m · {pct_mac(trim_cg):.2f}% MAC",
            ha="right",va="center",color="#176c65",fontsize=10)
detail.text(neutral+.10,1.12,f"中立点\n{neutral:.3f} m",va="center",color="#9c493f",fontsize=10)
detail.text(aft_cg+.10,.24,f"油量后界 {aft_cg:.3f} m",va="center",color="#4c5d6d",fontsize=9)
detail.annotate("",xy=(neutral,.83),xytext=(trim_cg,.83),arrowprops={"arrowstyle":"<->","color":"#2f4560"})
detail.text((trim_cg+neutral)/2,.87,f"{neutral-trim_cg:.2f} m · 静裕度 {margin(trim_cg):.2f}% MAC",
            ha="center",va="bottom",fontsize=10,color="#2f4560")
detail.set(xlim=(52.5,62.4),ylim=(0,1.44),xlabel="机体纵向站位 x（m）")
fig.savefig(OUT/"重心与静裕度.png",dpi=170)
fig.savefig(OUT/"重心与静裕度.pdf")
