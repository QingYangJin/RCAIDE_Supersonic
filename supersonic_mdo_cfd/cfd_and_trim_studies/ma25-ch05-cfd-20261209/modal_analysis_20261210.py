"""Conditional fixed-control modes at Ma 3.5 / 24.3 km. Requires NumPy/SciPy."""
import csv
import json
import math
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation
from scipy.linalg import expm

from reduce import ROOT, SOURCE, config, read_case, write_csv
from reduce_motion import histories, study
from reduce_cruise_balance import loads, MOMENT_LENGTH_M as LENGTH, X_REF_M

OUT = ROOT / "modal-analysis-20261210"
BASE = "cruise-h24.3-direct"
KINDS = ("pitch", "heave", "roll", "yaw")
BODY = np.array([-1., 1., -1.])
CHANNELS = ("lift", "drag", "side", "roll", "pitch", "yaw")
G = 9.80665
AREA = 1200.
SPAN = 53.9602565


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def fit_harmonic(a, sincos):
    return np.linalg.lstsq(np.column_stack([np.ones(len(a)), sincos]), a, rcond=None)[0][1:]


def motion_harmonics(path, kind, cycle, speed, alpha, cg):
    cfg = config(path / "case.cfg")
    key = "PLUNGING" if kind == "heave" else "PITCHING"
    omega = np.fromstring(cfg[key + "_OMEGA"], sep=" ")
    amplitudes = np.fromstring(cfg[key + "_AMPL"], sep=" ")
    step_phase = np.max(abs(omega)) * float(cfg["TIME_STEP"])
    n = round(2 * np.pi / step_phase)
    sample = histories(path / "history.csv")
    steps = np.arange(n * (cycle - 1), n * cycle)
    data = [sample[int(i)] for i in steps]
    sincos = np.c_[np.sin(steps * step_phase), np.cos(steps * step_phase)]
    if kind == "heave":
        rotation = Rotation.identity(len(steps))
        angular_body = np.zeros((len(steps), 3))
        grid_velocity = -sincos[:, 1, None] * omega * amplitudes
    else:
        rotation = Rotation.from_rotvec(-sincos[:, 0, None] * np.radians(amplitudes))
        angular_body = -sincos[:, 1, None] * omega * np.radians(amplitudes) * BODY
        grid_velocity = np.zeros_like(angular_body)

    flow_grid = speed * np.array([np.cos(alpha), 0., np.sin(alpha)])
    vehicle_velocity = rotation.inv().apply(grid_velocity - flow_grid) * BODY
    vmag = np.linalg.norm(vehicle_velocity, axis=1)
    alpha_inst = np.arctan2(vehicle_velocity[:, 2], vehicle_velocity[:, 0])
    beta_inst = np.arcsin(vehicle_velocity[:, 1] / vmag)
    cf_grid = np.array([[d[f"CF{k}"] for k in "xyz"] for d in data])
    cm_grid = np.array([[d[f"CM{k}"] for k in "xyz"] for d in data])
    # Loads use SU2's constant freestream q; moments are shifted in rotating body axes.
    force = rotation.inv().apply(cf_grid) * BODY
    moment = rotation.inv().apply(cm_grid) * BODY
    arm = np.array([cg - float(cfg["REF_ORIGIN_MOMENT_X"]), 0., 0.])
    moment += np.cross(arm, force) / LENGTH
    ca, sa = np.cos(alpha_inst), np.sin(alpha_inst)
    cb, sb = np.cos(beta_inst), np.sin(beta_inst)
    lift = sa * force[:, 0] - ca * force[:, 2]
    drag = -(ca * cb * force[:, 0] + sb * force[:, 1] + sa * cb * force[:, 2])
    qratio = (vmag / speed)**2
    response = np.c_[lift, drag, force[:, 1], moment] / qratio[:, None]
    angles = fit_harmonic(np.c_[alpha_inst, beta_inst, angular_body], sincos)
    alpha_dot = np.array([-angles[1, 0], angles[0, 0]]) * np.max(abs(omega))
    return angles, alpha_dot, fit_harmonic(response, sincos)


def static_at_cg(cg, alpha, fine_beta=False):
    rows = {r["axis"]: r for r in csv_rows(ROOT/"steady-derivatives.csv") if r["case"] == BASE}
    def vec(axis):
        r = rows[axis]
        side_body_grid = float(r["CSF"])
        if axis == "beta":
            side_body_grid += read_case(ROOT/BASE)["CD"]
        cf = np.array([0., side_body_grid, float(r["CFz"])]) * BODY
        mom = BODY * np.array([float(r[f"CM{k}"]) for k in "xyz"])
        mom += np.cross([cg - X_REF_M, 0., 0.], cf) / LENGTH
        result = np.r_[float(r["CL"]), float(r["CD"]), cf[1], mom]
        return -result if axis == "beta" else result
    data = {axis: vec(axis) for axis in ("alpha", "beta", "mach")}
    # Optional grid comparison uses only completed, accepted pairs.
    if fine_beta:
        left, right = (read_case(ROOT/f"modal24-fine-beta-{s}") for s in ("neg", "pos"))
        if left["state"] == right["state"] == "PASSED_WINDOW":
            c = {k: (right[k]-left[k])/math.radians(2) for k in ("CSF","CMx","CMz")}
            side = c["CSF"] + read_case(ROOT/(BASE+"-refined"))["CD"]
            data["beta"][[2, 3, 5]] = [-side, c["CMx"], c["CMz"] -
                                        (cg-X_REF_M)*side/LENGTH]
        else:
            raise ValueError("Fine-grid sideslip pair has not passed")
    return data


def derivatives(cg, alpha, speed, stat, cycle, yaw_override=None):
    fit = {}
    for kind in KINDS:
        chosen = yaw_override if kind == "yaw" and yaw_override else ROOT/f"{BASE}-{kind}-unsteady"
        fit[kind] = motion_harmonics(chosen, kind, cycle, speed, alpha, cg)
    def solve_rates(kinds, columns, axis):
        design, outputs, discrepancy = [], [], {}
        for kind in kinds:
            angles, adot, response = fit[kind]
            angle = angles[:, axis]
            perp = np.array([-angle[1], angle[0]]) / np.linalg.norm(angle)
            predictors = np.column_stack([angles, adot])[:, columns]
            design.append(perp @ predictors)
            outputs.append(perp @ response)
            along = angle/np.linalg.norm(angle)
            discrepancy[kind] = dict(static_harmonic_per_rad=(along@response/np.linalg.norm(angle)).tolist(),
                                     input_harmonics=angles.tolist(), response_harmonics=response.tolist())
        a, b = np.array(design), np.array(outputs)
        return np.linalg.solve(a, b), np.linalg.cond(a), discrepancy
    longitudinal, cond_a, diag_a = solve_rates(("pitch", "heave"), [3, 5], 0)
    lateral, cond_b, diag_b = solve_rates(("roll", "yaw"), [2, 4], 1)
    return dict(q=longitudinal[0], alpha_dot=longitudinal[1], p=lateral[0], r=lateral[1]), \
        {"long_condition": cond_a, "lateral_condition": cond_b, **diag_a, **diag_b}


def inertia_estimate(cg, fuel):
    # Internal component distributions are still unknown. Width and length here are
    # equivalent uniform boxes for sensitivity, not final substantiated mass properties.
    # Values from report ch. 3 where listed, otherwise conceptual distribution assumptions.
    dimensions = [(35, 36, 2, 0), (64, 8.47, 6.5, 0), (7, 7, 4, 0),
                  (0, 0, 2, -3), (12, 0, 1.98, -1.22), (24, 6, 4, 0),
                  (4, 3, 3, 0), (26, 5.2, 4.4, 0), (10, 0, 7, 4),
                  (7, 0, 2, -2), (0, 0, 0, 0), (14, 6, 4, 0),
                  (12, 6, 4, 0), (9, 9, 3, 0), (12, 15, 3, 0)]
    symmetric_offsets = {4: (4.05,6.30,8.55), 8:(5.5,), 9:(3.75,)}
    records = csv_rows(SOURCE.parent / "巡航配平质量明细.csv")[:-1]
    assert len(records) == len(dimensions)
    parts = []
    for i, (r, (length, width, height, z)) in enumerate(zip(records, dimensions, strict=True)):
        amt = float(r["质量 (t)"]) if i < 11 else fuel[i-11]
        moment = float(r["质量矩 (t·m)"])
        x = float(r["站位 (m)"]) if r["站位 (m)"] else moment/amt
        if i < 11:
            x = moment / amt
        if i == 3:
            y2 = .5 * (0.**2 + .5*(4.**2 + 6.5**2))
        else:
            y2 = np.mean(np.square(symmetric_offsets.get(i, (0.,))))
        parts.append(dict(part=r["部件或载荷"], mass_kg=amt*1000, x=x, z=z, y2=y2,
                          dx2=length**2/12, dy2=width**2/12, dz2=height**2/12))
    total = sum(p["mass_kg"] for p in parts)
    zcg = sum(p["mass_kg"]*p["z"] for p in parts)/total
    assert abs(sum(p["mass_kg"]*p["x"] for p in parts)/total-cg) < 1e-8
    I = np.zeros((3, 3))
    for p in parts:
        x, z = p["x"]-cg, p["z"]-zcg
        xx, yy, zz = x*x+p["dx2"], p["y2"]+p["dy2"], z*z+p["dz2"]
        I += p["mass_kg"]*np.array([[yy+zz,0,-x*z],[0,xx+zz,0],[-x*z,0,xx+yy]])
    assert np.min(np.linalg.eigvalsh(I)) > 0
    return total, zcg, I, parts


def matrices(Sq, speed, mach, alpha, mass, I, stat, dyn, base, thrust_slope):
    # Flight axes for longitudinal forces and body axes for moment / lateral states.
    # Thrust aligned with the trim flight path, fixed direction relative to airframe.
    CL, CD = base["CL"], base["CD"]
    thrust = Sq*CD
    dw = np.array([Sq*(2*CD+mach*stat["mach"][1])/speed-thrust_slope,
                   Sq*stat["alpha"][1], Sq*dyn["q"][1], 0.])
    lw = np.array([Sq*(2*CL+mach*stat["mach"][0])/speed,
                   Sq*stat["alpha"][0]+thrust, Sq*dyn["q"][0], 0.])
    mw = np.array([mach*stat["mach"][4]/speed, stat["alpha"][4],dyn["q"][4],0.])
    mw *= Sq*LENGTH
    da, la, ma = Sq*dyn["alpha_dot"][[1,0,4]]
    # Fixed external mean propulsion moment cancels the trim aero moment.
    mw[0] += 2 * Sq * LENGTH * base["Cm"] / speed
    E = np.array([[mass,da,0,0],[0,1+la/(mass*speed),0,0],
                  [0,-LENGTH*ma,I[1,1],0],[0,-la,0,mass*speed]])
    F = np.array([-dw, -lw/(mass*speed), mw, lw])
    F[0,3] -= mass*G
    F[1,2] += 1
    long = np.linalg.solve(E,F)
    side, roll, yaw = np.array([[stat["beta"][i], dyn["p"][i], dyn["r"][i],0.]
                                for i in (2,3,5)]) * Sq
    side /= mass*speed
    side[1] += math.sin(alpha)
    side[2] -= math.cos(alpha)
    side[3] = G*math.cos(alpha)/speed
    rp = np.linalg.solve(I[np.ix_([0,2],[0,2])], LENGTH*np.array([roll,yaw]))
    lat = np.array([side, rp[0], rp[1], [0,1,math.tan(alpha),0]])
    return long, lat, lw[1]/(mass*G)


def mode_metrics(A, plane):
    values, vectors = np.linalg.eig(A)
    res = []
    if plane == "long":
        roots = sorted([j for j,v in enumerate(values) if v.imag>1e-8], key=lambda j: abs(values[j]))
        names = ["long_period","short_period"]
    else:
        osc = [j for j,v in enumerate(values) if v.imag>1e-8]
        real = sorted([j for j,v in enumerate(values) if abs(v.imag)<1e-8], key=lambda j: abs(values[j]))
        roots = osc+real
        names = ["dutch_roll","spiral","roll"] if len(osc)==1 and len(real)==2 else []
    if len(roots)!=len(names):
        roots=list(range(len(values)))
        names=[f"{plane}_root_{j}" for j in roots]
    for j,name in zip(roots,names,strict=True):
        v=values[j]
        mode=vectors[:,j]
        # Check sampled real response against the corresponding eigen-solution.
        dt=min(1., .2/max(abs(v),1e-8))
        if not np.allclose(expm(A*dt) @ mode, np.exp(v*dt)*mode, rtol=1e-8, atol=1e-10):
            raise RuntimeError(f"time-response check failed: {name}")
        res.append(dict(mode=name, real_per_s=v.real, imag_per_s=v.imag, omega_n_rad_s=abs(v),
                        damping_ratio=-v.real/max(abs(v),1e-12) if v.imag>1e-8 else None,
                        zeta_omega=-v.real if v.imag>1e-8 else None,
                        time_constant_s=1/abs(v.real) if v.real else None,
                        doubling_time_s=math.log(2)/v.real if v.real>0 else None,
                        phi_beta_abs=abs(mode[3]/mode[0]) if name=="dutch_roll" and abs(mode[0])>1e-12 else None))
    return res


def main():
    OUT.mkdir(exist_ok=True)
    m=json.loads(SOURCE.read_text(encoding="utf-8-sig"))
    cfg=config(ROOT/BASE/"case.cfg")
    mach=float(cfg["MACH_NUMBER"])
    alpha=math.radians(float(cfg["AOA"]))
    speed=mach*math.sqrt(1.4*287.05*float(cfg["FREESTREAM_TEMPERATURE"]))
    Sq=m["q_kpa"]*1000*AREA
    coarse=read_case(ROOT/BASE)
    trim=loads(coarse,m["q_kpa"],24.3,m)
    trim_fine=loads(read_case(ROOT/(BASE+"-refined")),m["q_kpa"],24.3,m)
    cg=trim["pitch_balance_cg_m"]
    fuel=[trim[f"capacity_example_t{k}_t"] for k in (1,2,3,4)]
    mass,z,I,parts=inertia_estimate(cg,fuel)
    stat=static_at_cg(cg,alpha)
    # Mirror-symmetric nominal coefficient model. Retain measured residuals in trim record.
    base=dict(CL=coarse["CL"],CD=coarse["CD"]+130500./Sq,Cm=-.8e6/(Sq*LENGTH))
    raw_runs={}
    result=[]
    for cycle in (3,4):
        d, diagnostic=derivatives(cg,alpha,speed,stat,cycle)
        raw_runs[str(cycle)]=dict(coefficients_per_rad_s={k:v.tolist() for k,v in d.items()},diagnostics=diagnostic)
        scenarios=[("nominal",I,0.), ("inertia_low",.75*I,0.), ("inertia_high",1.25*I,0.),
                   ("thrust_slope_minus",I,-.5*Sq*base["CD"]/speed),
                   ("thrust_slope_plus",I,.5*Sq*base["CD"]/speed),
                   ("dynamic_rates_low",I,0.), ("dynamic_rates_high",I,0.)]
        for scenario, inertia, slope in scenarios:
            factor={"dynamic_rates_low":.7,"dynamic_rates_high":1.3}.get(scenario,1.)
            long,lat,nalpha=matrices(Sq,speed,mach,alpha,mass,inertia,stat,
                                   {k:v*factor for k,v in d.items()},base,slope)
            if cycle==4 and scenario=="nominal":
                nominal=dict(long_states=["delta_V_m_s","alpha_rad","q_rad_s","gamma_rad"],
                             lat_states=["beta_rad","p_rad_s","r_rad_s","phi_rad"],
                             long_matrix=long.tolist(),lat_matrix=lat.tolist(),n_alpha_per_rad=nalpha)
            for plane,A in (("long",long),("lat",lat)):
                result.extend(dict(cycle=cycle,scenario=scenario,n_alpha_per_rad=nalpha,**r)
                              for r in mode_metrics(A,plane))
    trim["total_required_thrust_kn"]=base["CD"]*Sq/1000
    trim["model_symmetry_projection"]=True
    trim["forward_cg_body_z_m"]=z
    trim["inertia_z_origin_mismatch_m"]=z
    info=dict(trim=trim, fine_mesh_diagnostic=trim_fine, geometry_hash=m["geometry_hash"],
              mass_kg=mass, speed_m_s=speed, force_coefficient_reference_area_m2=AREA,
              moment_coefficient_reference_length_m=LENGTH, nominal=nominal,
              inertia_tensor_body_kg_m2=I.tolist(), distribution_parts=parts,
              static_coefficients={k:v.tolist() for k,v in stat.items()}, motion=raw_runs)
    (OUT/"model.json").write_text(json.dumps(info, indent=2, ensure_ascii=False)+"\n",encoding="utf-8")
    write_csv(OUT/"modal-metrics.csv",result)
    for r in result:
        if r["cycle"]==4 and r["scenario"]=="nominal":
            print(r)
    print("Inertia", I.tolist())
    print("Fit", raw_runs["4"]["coefficients_per_rad_s"])

if __name__ == "__main__":
    main()
