from pathlib import Path
import csv
import hashlib
import json
from statistics import mean

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
import matplotlib.pyplot as plt
import numpy as np
from scipy.optimize import brentq
import trimesh

OUT = Path(__file__).resolve().parent
SRC = OUT.parent / "ma25-ch04-sec02-uniform3-20261130"
OLD = OUT.parent / "ma35-wing-incidence-cap3-20261130/cases/fore-0.5_wing+3.0/with-v-tail/coarse"
LEDGER = Path("C:/Users/pc/.codex/visualizations/2026/11/30/01a22c3b-8d98-7ea2-b666-f8938633747a/ma25-cruise-cg-ledger.csv")
CFG = json.loads((SRC / "cg-focus-evidence.json").read_text())
with LEDGER.open(encoding="utf-8-sig", newline="") as stream:
    ledger = next(row for row in csv.reader(stream) if row[0] == "全机巡航")
mass = float(ledger[1])
xcg = float(ledger[5])/mass
q, area, chord, xref, mac = [CFG[key] for key in ("q_pa", "solver_area_m2", "cfd_moment_length_m",
                                                    "cfd_moment_reference_x_m", "mac_m")]
weight = mass * 1000 * 9.80665
target_cl = weight/(q*area)
nacelle_le = np.array([68.10, 70.35, 70.35])
nacelle_y = np.array([4.05, 6.30, 8.55])
nacelle_length = 12.0
wing = json.loads((SRC / "geometry.json").read_text())["geometry"]["wing"]
wing_sections = np.array(wing["leading"])
wing_chord = np.asarray(wing["chords"])
wing_te = wing_sections[:, 0] + (.25 + .75*np.cos(np.deg2rad(3.))) * wing_chord
# The inner nacelle lies inboard of the exposed-wing root. Apply the same projection
# to the two outboard stations only.
te_at_nacelle = np.r_[np.nan, np.interp(nacelle_y[1:], wing_sections[:, 1], wing_te)]


def read_history(directory, alpha):
    path = directory / "history.csv"
    with path.open(newline="") as stream:
        rows = list(csv.DictReader(stream, skipinitialspace=True))[-30:]
    result = {}
    for name, out_key in zip(("CL", "CD", "CFz", "CMy"), ("cl", "cd", "cfz", "cm")):
        key = next(k for k in rows[0] if k.strip().strip('"') == name)
        result[out_key] = mean(float(row[key]) for row in rows)
    return {"alpha": alpha, **result}


def read_cases(directory, angles, suffix=""):
    return [read_history(directory / f"M3.5-a{alpha:+05.2f}{suffix}", alpha) for alpha in angles]


def equal_lift(rows):
    cl = [row["cl"] for row in rows]
    if not cl[0] <= target_cl <= cl[-1]:
        raise ValueError(f"Lift target {target_cl} is outside {cl}")
    return {key: float(np.interp(target_cl, cl, [row[key] for row in rows])) for key in rows[0]}


def moment(row, station):
    return q * area * (chord * row["cm"] + (station-xref)*row["cfz"]) / 1e6


def neutral_point(rows):
    radians = np.radians([row["alpha"] for row in rows])
    cm, cfz = [float(np.polyfit(radians, [row[key] for row in rows], 1)[0]) for key in ("cm", "cfz")]
    return xref - chord*cm/cfz


refined = SRC / "with-v-tail/refined"
focus = [neutral_point(read_cases(refined, (4,4.5,5), suffix)) for suffix in ("", "-m2-limited")]
bands = [(point-.05*mac, point-.03*mac) for point in focus]
fine_zero = equal_lift(read_cases(refined, (4,4.5)))
coarse = {0.: read_cases(OLD, (4,4.5,5)),
          25.: read_cases(SRC / "elevon-25.0/with-v-tail/coarse", (4.5,5.5,6.5))}
mid_directory = OUT / "control-input/elevon-12.5/with-v-tail/coarse"
mid_angles = sorted(float(p.parent.name.split("-a")[1]) for p in mid_directory.glob("M*/result.json")
                    if json.loads(p.read_text())["stable"])
if 4.5 in mid_angles:
    coarse[12.5] = read_cases(mid_directory, mid_angles)
    coarse = dict(sorted(coarse.items()))
equal = {angle: equal_lift(rows) for angle, rows in coarse.items()
         if rows[0]["cl"] <= target_cl <= rows[-1]["cl"]}


def cg(payload, nacelle_move, moving_propulsion=46.4):
    return xcg + (45.*(payload-61.) + moving_propulsion*nacelle_move)/mass


def required_move(goal, payload, moving_propulsion=46.4):
    return (mass*(goal-xcg)-45.*(payload-61.))/moving_propulsion


def surface(path):
    with np.load(path) as shell:
        return trimesh.Trimesh(vertices=shell["points"], faces=shell["triangles"], process=False)


def section(mesh, axis, value):
    return trimesh.intersections.mesh_plane(mesh, np.eye(3)[axis], np.eye(3)[axis]*value)


def z_intersections(lines, x):
    a, b = lines[:,0,:], lines[:,1,:]
    keep = (np.minimum(a[:,0], b[:,0]) <= x) & (np.maximum(a[:,0], b[:,0]) > x)
    a, b = a[keep], b[keep]
    return a[:,2]+(x-a[:,0])/(b[:,0]-a[:,0])*(b[:,2]-a[:,2])


mesh = surface(SRC / "tagged-source-surface.npz")
cargo_y = np.linspace(-2.7,2.7,19)
cargo_sections = [section(mesh, 1, y) for y in cargo_y]
x_sweep = np.linspace(44.9,84.1,1961)
cargo_profile = []
for station in x_sweep:
    clearance = []
    for lines in cargo_sections:
        zz = z_intersections(lines, station)
        lower = np.max(zz[zz < 0], initial=-np.inf)
        upper = np.min(zz[zz > 0], initial=np.inf)
        clearance.append(min(upper - 2.3, -2.3-lower) if np.isfinite([lower,upper]).all() else np.nan)
    cargo_profile.append(min(clearance))
cargo_profile = np.asarray(cargo_profile)


def cargo_clearance(move):
    start, end = 44.9+move, 77.1+move
    values = cargo_profile[(x_sweep >= start) & (x_sweep <= end)]
    return float(min(*np.interp([start,end], x_sweep, cargo_profile), np.min(values)))


max_cargo_move = brentq(cargo_clearance,0,5)
goals = {"first_4": focus[0]-.04*mac, "second_4": focus[1]-.04*mac,
         "same_error_4": mean(focus)-.04*mac, "second_3": bands[1][1]}
payload = 74.0
candidate_x = goals["second_4"]
candidate_move = required_move(candidate_x,payload)
candidates = [
    ("现状", 61., 0.),
    ("原舱内后置货位试算", 68., 0.),
    ("货位 68 m，短舱后移 6 m", 68., 6.),
    ("仅平移整舱和短舱的站位上限", 61.+max_cargo_move, 7.65),
    ("二阶 4% 条件算例", payload, candidate_move),
    ("二阶 3% 边界", payload, required_move(goals["second_3"],payload)),
    ("一二阶相对 4% 等偏差", payload, required_move(goals["same_error_4"],payload)),
    ("一阶 4% 条件算例", payload, required_move(goals["first_4"],payload)),
]
finpath = OUT.parent / "ma35-cst-exposed-wing-20261129/ventral-fin-recalculation/comparison.json"
fin = json.loads(finpath.read_text())
yaw = fin["refined_at_equal_lift"]
yaw_x = yaw["x_zero_Cn_beta_m"]
yaw_at = lambda x: (x-yaw_x)*yaw["CY_beta"]/fin["reference"]["span_m"]

if not np.allclose([focus[0], focus[1]], [58.56878291578908,57.418295729910234], atol=1e-6):
    raise ValueError(f"Unexpected source focus {focus}")
assert np.isclose(equal[25]["alpha"],4.817600629219363) and bands[1][1] < bands[0][0]
assert np.isclose(cg(payload,candidate_move),candidate_x)

layouts = []
for label, xpl, move in candidates:
    station = cg(xpl,move)
    layouts.append({"scenario":label, "payload_x_m":xpl,"nacelle_shift_m":move,"cg_m":station,
                    "first_order_static_margin_percent":100*(focus[0]-station)/mac,
                    "second_order_static_margin_percent":100*(focus[1]-station)/mac,
                    "fine_zero_elevon_pressure_moment_MNm":moment(fine_zero,station),
                    "old_geometry_yaw_cnb_per_rad":yaw_at(station),
                    "nacelle_aft_outboard_m":float(nacelle_le[-1]+nacelle_length+move)})

loads = []
for angle, points in coarse.items():
    targets = [("fixed_alpha",next(row for row in points if row["alpha"] == 4.5))]
    if angle in equal:
        targets.append(("equal_lift",equal[angle]))
    for kind,row in targets:
        loads.append({"kind":kind,"elevon_up_deg":angle, **row,"drag_kN":q*area*row["cd"]/1000.,
                      "moment_current_MNm":moment(row,xcg),"moment_candidate_MNm":moment(row,candidate_x)})


def save_csv(name, rows):
    with (OUT / name).open("w",newline="",encoding="utf-8-sig") as stream:
        w = csv.DictWriter(stream,fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


save_csv("layout-trade.csv", layouts)
save_csv("elevon-loads.csv", loads)
save_csv("cargo-screen.csv", [dict(aft_shift_m=move, min_vertical_clearance_m=cargo_clearance(move))
                              for move in (0.,.5,1.,1.5,2.,3.,max_cargo_move)])
result = dict(mach=3.5, altitude_km=26., mass_t=mass, xcg_m=xcg, mac_m=mac,
              q_pa=q, reference_area_m2=area, reference_chord_m=chord, target_cl=target_cl,
              focus_m=focus, target_bands_m=bands, goals=goals, fine_zero_equal_lift=fine_zero,
              cargo_full_box_sampled_max_shift_m=max_cargo_move,
              cargo_unshifted_sampled_clearance_m=cargo_clearance(0.),
              nacelle_current_le_m=nacelle_le.tolist(), nacelle_length_m=nacelle_length,
              candidate_nacelle_le_m=(nacelle_le+candidate_move).tolist(),
              outboard_wing_te_m=te_at_nacelle[1:].tolist(),
              candidate_existing_wing_projection_overlap_m=(te_at_nacelle[1:]-(nacelle_le[1:]+candidate_move)).tolist(),
              candidate_required_focus_m=[candidate_x+.03*mac,candidate_x+.05*mac],
              shift_if_85percent_propulsion_moves_m=required_move(candidate_x,payload,.85*46.4),
              shifts_by_payload={str(goal):{str(xpl):required_move(x, xpl) for xpl in (61,68,74,77)}
                                 for goal,x in goals.items()},
              sources_sha256={str(path):hashlib.sha256(path.read_bytes()).hexdigest()
                             for path in (SRC/"geometry.json", SRC/"tagged-source-surface.npz",LEDGER,finpath)},
              layouts=layouts, loads=loads)
(OUT/"evidence.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
print(f"cargo shift {max_cargo_move:.3f} m; cargo base clearance {cargo_clearance(0):.3f} m; mid points {mid_angles}")
print("layouts:", *(str(layout) for layout in layouts),sep="\n")
print("loads:", *(str(load) for load in loads),sep="\n")

font_path=Path("C:/Windows/Fonts/msyh.ttc")
font_manager.fontManager.addfont(font_path)
plt.rcParams.update({"font.family":font_manager.FontProperties(fname=font_path).get_name(),
                     "axes.unicode_minus":False,"pdf.fonttype":42,"font.size":10})
navy, blue, amber, grey = "#133046","#137B9C","#B05C22","#647583"


def style(ax):
    ax.spines[["right","top"]].set_visible(False)
    ax.grid(alpha=.18)


def save(fig, name):
    for ext in ("png","pdf"):
        fig.savefig(OUT / f"{name}.{ext}",dpi=170,facecolor="white")
    plt.close(fig)


figure,(ax1,ax2)=plt.subplots(1,2,figsize=(12,5.3),layout="constrained")
figure.suptitle("巡航重心与货位、短舱站位的关系",fontsize=17,color=navy)
x=np.linspace(53.7,58.4,150)
ax1.axhspan(3,5,color="#C9E6DC",alpha=.65,label="静裕度目标")
for j,color,label in ((0,blue,"一阶焦点"),(1,amber,"二阶焦点")):
    ax1.plot(x,100*(focus[j]-x)/mac,label=label,color=color,lw=2)
ax1.axvline(xcg,color=grey,ls=":",label="当前重心")
ax1.axvline(candidate_x,color=navy,ls="--",label="二阶 4% 条件算例")
ax1.set(xlabel="重心站位 x（m）",ylabel="固定舵面静裕度（% MAC）")
ax1.legend(fontsize=8.5)
xpl=np.linspace(61,77,150)
for j,col,label in ((0,blue,"一阶 3%–5%"),(1,amber,"二阶 3%–5%")):
    lo,hi=bands[j]
    ax2.fill_between(xpl,required_move(lo,xpl),required_move(hi,xpl),color=col,alpha=.25,label=label)
ax2.axhline(7.65,color=grey,ls=":",label="短舱尾端不超过 x=90 m")
ax2.scatter([payload],[candidate_move],color=navy,s=35,zorder=5)
ax2.annotate(f"条件算例\n货物 x={payload:.1f} m，短舱后移 {candidate_move:.2f} m",
             (payload,candidate_move),xytext=(66,1.3),arrowprops={"arrowstyle":"-","color":navy},fontsize=9)
ax2.set(xlabel="45 t 货物质心 x（m）",ylabel="六舱共同后移量（m）",
        xlim=(61,77),ylim=(0,27))
ax2.legend(fontsize=8.5)
for ax in (ax1,ax2):
    style(ax)
save(figure,"cg-layout")

figure,axes=plt.subplots(2,2,figsize=(12,7.7),layout="constrained")
figure.suptitle("内翼升降副翼上偏与巡航压力载荷",fontsize=17,color=navy)
foil_ax,lift_ax,moment_ax,drag_ax=axes.flat
colours={0.:grey,12.5:blue,25.:amber}
profiles={0.:mesh,25.:surface(SRC/"elevon-25.0/tagged-source-surface.npz")}
mid_surface=OUT/"control-input/elevon-12.5/tagged-source-surface.npz"
if mid_surface.is_file():
    profiles[12.5]=surface(mid_surface)
y_foil=8.2
lift_ax.axhline(target_cl,color=navy,ls=":",label="等升力目标")
for angle, prof in sorted(profiles.items()):
    lines=section(prof,1,y_foil)
    # Display only the aft main-wing chord, using the undeflected wing as reference.
    x0=float(np.interp(y_foil,wing_sections[:,1],wing_sections[:,0]))
    cr=float(np.interp(y_foil,wing_sections[:,1],wing_chord))
    lines=lines[(lines[:,:,0].min(axis=1)>x0+.62*cr) & (lines[:,:,0].max(axis=1)<x0+1.01*cr)
                & (np.abs(lines[:,:,2]).max(axis=1)<4.5)]
    for k,line in enumerate(lines):
        foil_ax.plot((line[:,0]-x0)/cr,line[:,2],color=colours[angle],label=f"上偏 {angle:g}°" if k==0 else None)
foil_ax.axvline(.8,color=navy,ls=":",lw=1)
foil_ax.set(xlim=(.69,1.013),xlabel="局部弦向位置 x/c",ylabel="截面高度 z（m）",
            title="右半翼 y=8.2 m 的后段几何")
foil_ax.legend(fontsize=8)
for angle,points in coarse.items():
    points = [point for point in points if point["alpha"] <= 5.5]
    lift_ax.plot([p["alpha"] for p in points],[p["cl"] for p in points],"o-",lw=1.5,ms=4,
                 color=colours[angle],label=f"上偏 {angle:g}°")
    if angle in equal:
        row=equal[angle]
        lift_ax.scatter(row["alpha"],row["cl"],s=45,facecolor="white",edgecolor=colours[angle],zorder=5)
lift_ax.set(xlim=(3.95,5.56),ylim=(.141,.177),xlabel="迎角（°）",ylabel="升力系数",
            title="固定舵偏后，沿迎角插值至相同升力")
lift_ax.legend(fontsize=8,loc="upper left")
angles=list(equal)
moment_ax.plot(angles,[moment(row,xcg) for row in equal.values()],"o-",color=grey,label="当前重心")
moment_ax.plot(angles,[moment(row,candidate_x) for row in equal.values()],"o--",color=blue,label="条件重心")
moment_ax.axhline(0,color=navy,ls=":",lw=1)
moment_ax.set(xlabel="升降副翼上偏角（°）",ylabel="绕重心压力力矩（MN·m）",
              title="等升力俯仰力矩（抬头为正）",xticks=angles)
moment_ax.legend(fontsize=8)
drag_ax.plot(angles,[q*area*row["cd"]/1000 for row in equal.values()],"o-",color=amber)
drag_ax.set(xlabel="升降副翼上偏角（°）",ylabel="压力阻力（kN）",
            title="等升力压力阻力",xticks=angles)
for ax in axes.flat:
    style(ax)
save(figure,"elevon-trim")

