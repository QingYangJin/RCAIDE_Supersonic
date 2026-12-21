"""Reduce the matched SU2 cruise polars with fixed geometry and actual tail deflection."""
import csv
import json
import math
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
PREV = HERE.parent / "ma25-cg-layout-station76-20261202"
BASE = json.loads((PREV / "performance-76-summary.json").read_text())["cruise"]
OLD = next(row for row in csv.DictReader((PREV / "cruise-trim-screen.csv").open(encoding="utf-8-sig"))
           if abs(float(row["cruise_cg_m"]) - BASE["cg_m"]) < 1e-8)
S, C, XREF, MAC = 1200.0, 34.8472212710228, 44.816, 34.79946436537119
XCG, W = BASE["cg_m"], BASE["lift_required_kn"]
MREF, QREF, TREF, THRUST_REF = 0.8, 18.4627, 222.65, 1724.48
GRADIENT, R, G = 0.001, 287.05287, 9.80665
ANGLES = (4.65, 5.6)
DEFLECTIONS = (-5.0, 0.0, 5.0)

def folder(delta):
    return HERE / f"elevator{delta:+05.2f}"

def temp(h):
    return TREF + GRADIENT * (h - 26.0) * 1000

def q_at(h):
    return QREF * (temp(h) / TREF) ** (-G / (R * GRADIENT))

def lerp(a, b, t):
    return tuple(x + (y-x)*t for x, y in zip(a, b))

def sample(delta, alpha, root_dir=HERE):
    p = root_dir / folder(delta).name / f"airframe/coarse/M3.5-a{alpha:+05.2f}"
    src = json.loads((p / 'result.json').read_text())
    if (not src["stable"] or src.get("cm_span",1)>3e-4):
        raise RuntimeError(f"Unusable polar sample {p}")
    with (p / "history.csv").open(newline="") as f:
        reader = csv.reader(f, skipinitialspace=True)
        cols = [x.strip() for x in next(reader)]
        normal = mean(float(row[cols.index("CFz")]) for row in list(reader)[-30:])
    return src["cl"], src["cd_p"], src["cm"], normal

def write_csv(dest, rows):
    with (HERE / dest).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

def root(fn, lo, hi):
    flo, fhi = fn(lo), fn(hi)
    if flo * fhi > 0:
        raise ValueError(f"Root not bracketed: endpoints {(lo,hi)}, residuals {(flo,fhi)}")
    for _ in range(46):
        mid = (lo+hi)/2.
        fm = fn(mid)
        if flo*fm <= 0:
            hi = mid
        else:
            lo, flo = mid, fm
    return (lo+hi)/2.

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--positive-side-only", action="store_true")
    ap.add_argument("--mesh-check", action="store_true")
    ap.add_argument("--mesh-check-3-controls", action="store_true")
    options = ap.parse_args()
    if options.mesh_check or options.mesh_check_3_controls:
        deflections = DEFLECTIONS if options.mesh_check_3_controls else (0.,5.)
        angles, prefix, sample_root = (4.95,5.25), "verification-", HERE/"verification"
    else:
        deflections = (0.,5.) if options.positive_side_only else DEFLECTIONS
        angles, prefix, sample_root = ANGLES, "partial-" if options.positive_side_only else "", HERE
    db = {d: [sample(d, a, sample_root) for a in angles] for d in deflections}
    def polar(delta):
        lo, hi = (-5.,0.) if delta < 0 else (0.,5.)
        return [lerp(a,b,(delta-lo)/(hi-lo)) for a,b in zip(db[lo],db[hi])]
    def evaluate(h, delta, mp=MREF):
        q = q_at(h)
        required = W/(q*S)
        p = polar(delta)
        f = (required-p[0][0])/(p[1][0]-p[0][0])
        alpha = angles[0] + f*(angles[1]-angles[0])
        cl, cd, cm, cn = lerp(*p,f)
        m = (cm*C+cn*(XCG-XREF))*q*S/1000+mp
        xn = XREF-C*(p[1][2]-p[0][2])/(p[1][3]-p[0][3])
        drag = cd*q*S
        cf = .00115
        skin = q*cf*BASE["wet_area_m2"]
        return dict(h_km=h, alpha_deg=alpha, tail_te_up_deg=delta, elevon_deg=0.0, q_kpa=q,
                    cl=cl, cd_pressure=cd, lift_kN=cl*q*S, raw_lift_residual_kN=cl*q*S-W,
                    pitch_residual_MNm=m, neutral_m=xn, static_margin_percent=100*(xn-XCG)/MAC,
                    cl_alpha_per_deg=(p[1][0]-p[0][0])/(angles[1]-angles[0]),
                    drag_pressure_kN=drag, drag_skin_kN=skin, minimum_net_thrust_kN=drag+skin,
                    minimum_net_thrust_per_engine_kN=(drag+skin)/6,
                    net_thrust_shortfall_if_45pct_kN=drag+skin-.45*THRUST_REF,
                    max_tsfc_ratio_for_equal_specific_range_vs_old_26km=(math.sqrt(temp(h)/TREF)*BASE["sum_pressure_skin_kn"]/(drag+skin)),
                    required_static_fraction=(drag+skin)/THRUST_REF,
                    inside_angle_bracket=0 <= f <= 1)
    def trim(h, power=MREF):
        def residual(d):
            return evaluate(h,d,power)["pitch_residual_MNm"]
        before = evaluate(h,0.,power)
        brackets = [(a,b) for a,b in zip(deflections,deflections[1:]) if residual(a)*residual(b) <= 0]
        roots = [root(residual,a,b) for a,b in brackets]
        d = min(roots,key=abs) if roots else min(deflections,key=lambda d:abs(residual(d)))
        val = evaluate(h,d,power)
        val["pitch_root_bracketed"] = bool(brackets)
        val["accepted_interpolation"] = bool(brackets) and val["inside_angle_bracket"]
        val["fixed_control_pitch_residual_MNm"] = before["pitch_residual_MNm"]
        val["fixed_control_alpha_deg"] = before["alpha_deg"]
        slopes = [(residual(b)-residual(a))/(b-a) for a,b in zip(deflections,deflections[1:])]
        val["dM_dTail_te_up_negative_side_MNm_per_deg"] = slopes[0] if len(slopes) == 2 else ""
        val["dM_dTail_te_up_positive_side_MNm_per_deg"] = slopes[-1]
        return val
    heights = (26.,25.8,25.6,25.4,25.2,25.0,24.8)
    rows = [trim(h) for h in heights]
    write_csv(prefix+"altitude-trim.csv", rows)
    sampled = [dict(control_sample_deg=d,**evaluate(h,d)) for h in heights for d in deflections]
    write_csv(prefix+"control-residuals.csv", sampled)
    sensitivity = [dict(propulsive_pitch_moment_MNm=m,**trim(h,m))
                   for h in heights for m in (0.4,0.8,1.2)]
    write_csv(prefix+"propulsive-moment-sensitivity.csv", sensitivity)
    verification = dict(old_base_alpha_deg=BASE["alpha_deg"], new_base_trim=rows[0],
                        old_base_pressure_drag_kN=BASE["pressure_drag_kn"],
                        old_base_neutral_m=float(OLD["trim_neutral_m"]),
                        mesh_results=[dict(tail_te_up_deg=d,alpha_deg=a,cl=x[0],cd=x[1],cm=x[2],cn=x[3])
                                      for d,series in db.items() for a,x in zip(angles,series)])
    def fixed_target(d):
        p = polar(d)
        cl, cd, cm, cn = lerp(*p,(5.0-angles[0])/(angles[1]-angles[0]))
        q = W/(S*cl)
        h = 26. + (TREF*((q/QREF)**(-R*GRADIENT/G))-TREF)/(GRADIENT*1000)
        return evaluate(h,d)
    target_slices = [fixed_target(d) for d in deflections]
    possible = [(a,b) for a,b,ra,rb in zip(deflections,deflections[1:],target_slices,target_slices[1:])
                if ra["pitch_residual_MNm"]*rb["pitch_residual_MNm"] <= 0]
    if possible and angles[0] <= 5 <= angles[1]:
        d = min((root(lambda d:fixed_target(d)["pitch_residual_MNm"],*bracket)
                 for bracket in possible),key=abs)
        verification["five_deg_solution"] = fixed_target(d)
    verification["fixed_5deg_by_deflection"] = target_slices
    if "five_deg_solution" in verification:
        unpowered = verification["five_deg_solution"]
        verification["equal_lift_zero_tail_control_at_five_deg_candidate_altitude"] = evaluate(unpowered["h_km"],0.)
        verification["five_deg_0p4_to_1p2_prop_pitch"] = [
            dict(prop_moment=m,**trim(unpowered["h_km"],m)) for m in (0.4,0.8,1.2)]
    direct = HERE / "elevator+3.70/airframe/coarse/M3.5-a+5.00/result.json"
    if direct.is_file() and json.loads(direct.read_text())["stable"]:
        cl,cd,cm,cn = sample(3.70,5.00)
        q = W/(S*cl)
        h = 26. + TREF*((q/QREF)**(-R*GRADIENT/G)-1)
        verification["direct_five_deg_3p7_test"] = dict(
            h_km=h,tail_te_up_deg=3.70,cl=cl,cd_pressure=cd, q_kpa=q,
            pitch_residual_MNm=(cm*C+cn*(XCG-XREF))*q*S/1000+MREF,
            minimum_net_thrust_kN=(cd*S+.00115*BASE["wet_area_m2"])*q)
    verification["closure_context"] = dict(
        mach=3.5,reference_area_m2=S, mac_m=MAC, cg_m=XCG,
        cruise_weight_kN=W, assumed_propulsive_moment_MNm=MREF, assumed_vertical_thrust_kN=0.,
        assumed_static_reference_thrust_kN=THRUST_REF, skin_friction_coefficient=.00115,
        pressure_model="first-order steady Euler; no nacelles or jets",
        altitude_model="same standard-atmosphere layer anchored at the prior 26 km cruise state",
        pressure_coefficients_scaled_by_dynamic_pressure=True)

    # Sensitivity: a hypothetical thrust vector parallel to the modeled body axis.
    # T*cos(alpha)=D and L+T*sin(alpha)=W; keep the same assumed pitching moment.
    def aligned(d, power=MREF):
        p = polar(d)
        cl, cd, cm, cn = lerp(*p,(5.0-angles[0])/(angles[1]-angles[0]))
        angle = math.radians(5)
        skin_cd = .00115*BASE["wet_area_m2"]/S
        drag_cd = cd+skin_cd
        q = W/(S*(cl+drag_cd*math.tan(angle)))
        h = 26. + (TREF*((q/QREF)**(-R*GRADIENT/G))-TREF)/(GRADIENT*1000)
        return dict(h_km=h,alpha_deg=5.,tail_te_up_deg=d,
                    lift_kN=cl*q*S,thrust_vertical_kN=drag_cd*q*S*math.tan(angle),
                    required_thrust_kN=drag_cd*q*S/math.cos(angle),
                    pitch_residual_MNm=(cm*C+cn*(XCG-XREF))*q*S/1000+power)
    aligned_samples = [aligned(d) for d in deflections]
    aligned_brackets = [(a,b) for a,b,ra,rb in zip(deflections,deflections[1:],aligned_samples,aligned_samples[1:])
                        if ra["pitch_residual_MNm"]*rb["pitch_residual_MNm"] <= 0]
    if aligned_brackets and angles[0] <= 5 <= angles[1]:
        d = min((root(lambda d:aligned(d)["pitch_residual_MNm"],*pair) for pair in aligned_brackets),key=abs)
        verification["five_deg_body_axis_thrust_sensitivity"] = aligned(d)
    (HERE/(prefix+"results.json")).write_text(json.dumps(verification,indent=2,allow_nan=False))
    plot(rows,prefix)
    for a in rows:
        print(a)
    print("5deg", verification.get("five_deg_solution"))

def plot(rows,prefix):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    font_manager.fontManager.addfont(r"C:\Windows\Fonts\simhei.ttf")
    plt.rcParams.update({"font.family":["SimHei","DejaVu Sans"],"axes.unicode_minus":False,
                         "axes.spines.right":False,"axes.spines.top":False})
    rs = list(reversed(rows))
    h = [r["h_km"] for r in rs]
    fig, ax = plt.subplots(2, 2, figsize=(10,6), layout="constrained")
    ax[0,0].plot(h,[r["alpha_deg"] for r in rs],"o-",color="#006b73")
    ax[0,0].axhline(5,color="#8b531b",ls="--",label="迎角上限")
    ax[0,0].set_ylabel("机身迎角 / °")
    ax[0,0].legend(frameon=False)
    ax[0,1].plot(h,[r["tail_te_up_deg"] for r in rs],"s-",color="#006b73")
    ax[0,1].axhline(0,color="#718096",lw=.8)
    ax[0,1].set_ylabel("V 尾对称舵偏 / °（后缘向上为正）")
    ax[1,0].plot(h,[r["minimum_net_thrust_kN"] for r in rs],"o-",color="#006b73",label="压力＋摩擦")
    ax[1,0].axhline(.45*THRUST_REF,color="#8b531b",ls="--",label="原假定推力")
    ax[1,0].set_ylim(735, max(925,max(r["minimum_net_thrust_kN"] for r in rows)+20))
    ax[1,0].set_ylabel("六发净推力门槛 / kN")
    ax[1,0].legend(frameon=False)
    ax[1,1].plot(h,[r["static_margin_percent"] for r in rs],"o-",color="#006b73")
    ax[1,1].axhspan(3,5,alpha=.13,color="#8b531b",label="3%–5% 设计目标")
    ax[1,1].set_ylim(0,18)
    ax[1,1].set_ylabel("定舵静稳定裕度 / % MAC")
    ax[1,1].legend(frameon=False)
    for a in ax.flat:
        a.set_xticks(h)
        a.grid(alpha=.2)
        a.set_xlabel("标准大气高度 / km")
    for j,r in enumerate(rs):
        if not r["pitch_root_bracketed"] or not r["inside_angle_bracket"]:
            for a,y in zip(ax.flat, (r["alpha_deg"],r["tail_te_up_deg"],r["minimum_net_thrust_kN"],r["static_margin_percent"])):
                a.plot(h[j],y,marker="x",markersize=10,color="#af432f")
    suffix = "｜红叉：未夹住配平根或迎角外推" if any(not r["pitch_root_bracketed"] or not r["inside_angle_bracket"] for r in rows) else ""
    fig.suptitle("Ma25 巡航高度筛选｜Mach 3.5，主翼升降副翼零偏"+suffix)
    fig.savefig(HERE/(prefix+"altitude-trim.png"),dpi=170)
    fig.savefig(HERE/(prefix+"altitude-trim.pdf"))

if __name__=="__main__":
    main()
