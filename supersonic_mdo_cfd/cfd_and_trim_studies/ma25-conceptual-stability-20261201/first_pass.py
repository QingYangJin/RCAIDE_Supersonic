
from pathlib import Path
import csv
import json
from math import cos, radians, sin, sqrt
import numpy as np

here = Path(__file__).resolve().parent
outputs = here.parent
baseline = outputs / "ma25-ch04-sec02-uniform3-20261130"
previous = outputs / "ma25-cruise-cg-trim-20261201"
geometry = json.loads((baseline / "geometry.json").read_text())["geometry"]
case = json.loads((previous / "evidence.json").read_text(encoding="utf-8"))
with (previous / "elevon-loads.csv").open(encoding="utf-8-sig", newline="") as f:
    cfd = [r for r in csv.DictReader(f) if r["kind"] == "equal_lift"]
S, mac, q = (case[k] for k in ("reference_area_m2", "mac_m", "q_pa"))
b = 53.9602565
mass = case["mass_t"] * 1000
weight = mass * 9.80665
mach = case["mach"]
speed = mach * sqrt(1.4 * 287.05 * 222.65)
thin_slope = 4 / sqrt(mach**2 - 1)
x_nominal = case["xcg_m"]
x_layout = case["goals"]["second_4"]
x_cgs = (x_nominal, x_layout)

with np.load(baseline / "tagged-source-surface.npz") as shell:
    tags = shell["regions"]
    faces = shell["points"][shell["triangles"]]
area_vec = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])/2
z_proj = abs(area_vec[:, 2])
xm = faces[:, :, 0].mean(axis=1)

def footprint(tags_to_use):
    mask = np.isin(tags, tags_to_use)
    # Average the two shell projections from the sum of the upper and lower faces.
    return z_proj[mask].sum()/2, float(np.average(xm[mask],weights=z_proj[mask]))

# Control patch is the last 20% of local chord with the same span and blend as the trial.
wing = geometry["wing"]
le = np.array(wing["leading"])
ys = np.linspace(6.25,10.107,4001)
c = np.interp(ys,le[:,1],wing["chords"])
xle = np.interp(ys,le[:,1],le[:,0])
blend = np.sin(np.pi/2*np.clip(np.minimum(ys-ys[0],ys[-1]-ys)/.4,0,1))**2
cproj = c*cos(radians(3))
flap_x = xle+.25*(c-cproj)+.90*cproj
flap_dS = 2*.20*cproj
flap_area = float(np.trapezoid(flap_dS, ys))
flap_effective_area = float(np.trapezoid(flap_dS*blend, ys))
flap_x_eff = float(np.trapezoid(flap_x*flap_dS*blend, ys)/flap_effective_area)
flap_squared_area = float(np.trapezoid(flap_dS*blend**2, ys))

# The installed aft-body aerodynamic derivatives are unavailable in this model.
# Treat the forward lifting footprint as a flat plate, use the two current wing
# footprints, and add the horizontal contribution of the current canted tails.
fore_area, fore_x = footprint(("forebody_upper","forebody_lower","forebody_transition"))
wing_area, wing_x = footprint(("main_wing",))
fairing_area, fairing_x = footprint(("wing_body_fairing",))
tail_mask = np.isin(tags, ("vertical_tail_left", "vertical_tail_right"))
tail_normals = area_vec[tail_mask]
tail_areas = np.linalg.norm(tail_normals, axis=1)
valid = tail_areas > 1e-12
tail_normals, tail_areas = tail_normals[valid], tail_areas[valid]
tail_centroids = faces[tail_mask][valid].mean(axis=1)
tail_projection = tail_normals**2/(2*tail_areas[:, None])
tail_horizontal = float(tail_projection[:, 2].sum())
tail_side = float(tail_projection[:, 1].sum())
tail_x = float(np.average(tail_centroids[:, 0], weights=tail_projection[:, 2]))
tail_side_x = float(np.average(tail_centroids[:, 0], weights=tail_projection[:, 1]))
tail_clbeta = thin_slope/(S*b)*np.sum(
    (tail_centroids[:, 1]*tail_normals[:, 1]*tail_normals[:, 2]
     - tail_centroids[:, 2]*tail_normals[:, 1]**2)/(2*tail_areas)
)
fin_area, fin_x = 36.914, 76.280  # Two deployed fins, nominal Chapter 3 geometry.
fin_z = -1.-3.281*(7.031+2*4.219)/(3*(7.031+4.219))
fin_clbeta = -thin_slope*fin_area*fin_z/(S*b)
components = {
    "forebody": (fore_area, fore_x, radians(-.5)),
    "wing": (wing_area, wing_x, radians(3.)),
    "fairing": (fairing_area, fairing_x, 0.),
    "v_tail": (tail_horizontal, tail_x, 0.)
}

def model(fore_factor):
    slopes = {name: thin_slope*part[0]/S for name, part in components.items()}
    slopes["forebody"] *= fore_factor
    a = sum(slopes.values())
    xnp = sum(value*components[name][1] for name, value in slopes.items())/a
    return slopes, a, xnp

def numbers(xcg, fore_factor):
    slopes, a, xnp = model(fore_factor)
    alpha0 = (weight/(q*S)-sum(slope*components[name][2] for name,slope in slopes.items()))/a
    zero_m = -q*S*sum(slope*(alpha0+components[name][2])*(components[name][1]-xcg)
                       for name,slope in slopes.items())
    flap_slope = thin_slope*flap_effective_area/S
    m_per_rad = q*S*flap_slope*(flap_x_eff-xnp)
    pressure_only_trim_deg = zero_m / -m_per_rad * 180/np.pi
    return dict(xcg_m=xcg, forebody_factor=fore_factor, cl_alpha_rad=a,
                x_neutral_m=xnp, sm_percent=100*(xnp-xcg)/mac,
                cm_alpha_rad=-a*(xnp-xcg)/mac, alpha_zero_elevon_deg=np.degrees(alpha0),
                zero_moment_mnm=zero_m/1e6, theory_m_per_deg_mnm=m_per_rad*np.pi/180/1e6,
                theory_cl_per_deg_fixed_alpha=-flap_slope*np.pi/180,
                theoretical_pressure_only_trim_up_deg=pressure_only_trim_deg,
                vt_cnbeta=thin_slope*tail_side/S*(tail_side_x-xcg)/b,
                fins_cnbeta=thin_slope*fin_area/S*(fin_x-xcg)/b,
                tail_only_clbeta=float(tail_clbeta), fins_only_clbeta=fin_clbeta)

def pressure_drag_increment(deg, xcg):
    slopes, a, xnp = model(1.)
    base = numbers(xcg,1.)
    clean_alpha = radians(base["alpha_zero_elevon_deg"])
    delta = radians(deg)
    alpha = clean_alpha+thin_slope*flap_effective_area/S/a*delta
    dcd = sum(slope*((alpha+components[name][2])**2-(clean_alpha+components[name][2])**2)
              for name,slope in slopes.items())
    dcd += thin_slope/S*(-2*(alpha+radians(3.))*delta*flap_effective_area+delta**2*flap_squared_area)
    return dcd*q*S/1000

def short_period(xcg, factor):
    # Quasi-steady angle and pitch-rate two-state model. Keep the legacy MTOW Iyy
    # as a sensitivity input, since a current cruise inertia estimate is absent.
    slopes,a,xnp = model(factor)
    Iyy = 1.42e8
    first_moment = a*(xnp-xcg)
    second_moment = sum(slope*(components[name][1]-xcg)**2 for name,slope in slopes.items())
    damping = -2*second_moment/(mac*mac)
    mat = np.array([[-q*S*a/(mass*speed),1-q*S*first_moment/(mass*speed**2)],
                    [-q*S*first_moment/Iyy, -q*S*second_moment/(speed*Iyy)]])
    roots = np.linalg.eigvals(mat)
    root = complex(roots[0])
    return dict(forebody_factor=factor, xcg=xcg, cm_q=damping,
                eigenvalues=[[float(r.real),float(r.imag)] for r in roots],
                omega=float(abs(root)), zeta=float(-root.real/abs(root)) if root.imag else None)

layouts = [numbers(x,factor) for x in x_cgs for factor in (.75,1.,1.25)]
comparisons = []
for row in cfd:
    delta = float(row["elevon_up_deg"])
    comparisons.append(dict(up_deg=delta,
                            cl_target=case["target_cl"],
                            theory_alpha_deg=numbers(x_nominal,1.)["alpha_zero_elevon_deg"]
                              + thin_slope*flap_effective_area/(S*model(1.)[1])*delta,
                            theory_drag_increment_kn=pressure_drag_increment(delta,x_nominal),
                            theory_m_cg_increment_mnm=numbers(x_nominal,1.)["theory_m_per_deg_mnm"]*delta,
                            cfd_drag_increment_kn=float(row["drag_kN"])-float(cfd[0]["drag_kN"]),
                            cfd_m_cg_increment_mnm=float(row["moment_current_MNm"])-float(cfd[0]["moment_current_MNm"]),
                            cfd_m_layout_increment_mnm=float(row["moment_candidate_MNm"])-float(cfd[0]["moment_candidate_MNm"])))
base_press = [float(cfd[0][key]) for key in ("moment_current_MNm","moment_candidate_MNm")]
authority = [dict(xcg=x, cfd_zero_moment_mnm=moment,
                  need_per_deg_mnm=-moment/25,
                  need_after_prop_per_deg_mnm=(-moment-.8)/25,
                  remaining_after_25_and_prop_mnm=-float(cfd[-1][key])-.8)
             for x,moment,key in zip(x_cgs,base_press,("moment_current_MNm","moment_candidate_MNm"))]
result = dict(cruise=dict(mach=mach,q_pa=q,sref_m2=S,chord_m=mac,span_m=b,
                         altitude_km=case["altitude_km"],mass_kg=mass,required_lift_n=weight),
              ackeret_slope_per_rad=thin_slope,
              pitch_components=components, tail_side_effective_area_m2=tail_side, tail_side_x_m=tail_side_x,
              fin_design_area_m2=fin_area, fin_side_x_m=fin_x, flap_projected_area_m2=flap_area,
              flap_effective_projected_area_m2=flap_effective_area,flap_centroid_m=flap_x_eff,
              layouts=layouts, equal_lift_comparison=comparisons,
              authority_with_cfd_anchor=authority,
              short_period_legacy_Iyy=[short_period(x,f) for x in x_cgs for f in (.75,1.,1.25)])
assert abs(numbers(x_nominal,1.)["sm_percent"]-100*(model(1.)[2]-x_nominal)/mac)<1e-10
assert abs(pressure_drag_increment(0,x_nominal))<1e-8
assert 0<flap_effective_area<flap_area
assert comparisons[-1]["cfd_m_cg_increment_mnm"]<comparisons[-1]["theory_m_cg_increment_mnm"]
(here / "first-pass.json").write_text(json.dumps(result,indent=2,allow_nan=False),encoding="utf-8")
print(json.dumps(result,indent=2))

