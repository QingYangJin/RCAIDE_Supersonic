
"""Audit the Chapter 5 cruise point; rerun after modal24 cases finish."""
import csv
import hashlib
import itertools
import json
import math
from datetime import datetime, timezone, timedelta

import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import brentq

import modal_analysis_20261210 as m
from reduce import ROOT, SOURCE, config, read_case, write_csv
from reduce_motion import histories, study

BASE = ROOT / m.BASE
FINE = ROOT / (m.BASE + "-refined")
OUT = m.OUT
def modal_cases():
    return sorted(p for p in ROOT.glob("modal24-*") if (p/"case.cfg").is_file())
LABELS = {"short_period": "短周期", "long_period": "长周期", "dutch_roll": "荷兰滚",
          "roll": "滚转收敛", "spiral": "螺旋"}


def mean_coeff(path):
    with (path / "history.csv").open(newline="") as h:
        data = list(csv.DictReader(h, skipinitialspace=True))[-30:]
    return {k.strip().strip('"'): np.mean([float(r[k]) for r in data]) for k in data[0]}


def force(row):
    return np.array([row[f"CF{k}"] for k in "xyz"]) * m.BODY


def moment(row, cg, z):
    return np.array([row[f"CM{k}"] for k in "xyz"]) * m.BODY + \
        np.cross([cg - m.X_REF_M, 0, -z], force(row)) / m.LENGTH


def symmetric_derivatives(cg, z, fine_pair=False, fine_alpha=False):
    cases = {r["axis"]: r for r in m.csv_rows(ROOT / "steady-derivatives.csv") if r["case"] == m.BASE}
    result = {}
    for axis, r in cases.items():
        if axis == "beta" and fine_pair:
            neg, pos = [ROOT / f"modal24-fine-beta-{suffix}" for suffix in ("neg", "pos")]
        elif axis == "alpha" and fine_alpha:
            neg, pos = [ROOT / f"modal24-fine-alpha-{suffix}" for suffix in ("neg", "pos")]
        else:
            neg, pos = ROOT / r["negative_case"], ROOT / r["positive_case"]
        cneg, cpos = config(neg / "case.cfg"), config(pos / "case.cfg")
        key = {"alpha": "AOA", "beta": "SIDESLIP_ANGLE", "mach": "MACH_NUMBER"}[axis]
        step = float(cpos[key]) - float(cneg[key])
        if axis != "mach":
            step = math.radians(step)
        # SU2 prescribed freestream sideslip is opposite to body airspeed sideslip.
        if axis == "beta":
            step *= -1
        left, right = mean_coeff(neg), mean_coeff(pos)
        d = {k: (right[k] - left[k]) / step for k in left}
        if axis == "beta":
            result[axis] = np.array([0, 0, d["CFy"], moment(d, cg, z)[0], 0, moment(d, cg, z)[2]])
        else:
            result[axis] = np.array([d["CL"], d["CD"], 0, 0, moment(d, cg, z)[1], 0])
    return result


def solve_conditional_trim(folder, source, propulsion_mnm, honor_z=True, fine_alpha=False):
    raw = mean_coeff(folder)
    sq = source["q_kpa"] * 1000 * m.AREA
    mass = source["cruise_mass_t"] * 1000
    d = symmetric_derivatives(m.X_REF_M, 0, fine_alpha=fine_alpha)["alpha"]
    alpha0 = math.radians(float(config(folder / "case.cfg")["AOA"]))
    alpha_change = (mass * m.G / sq - raw["CL"]) / d[0]
    pair = ([ROOT/f"modal24-fine-alpha-{s}" for s in ("neg", "pos")] if fine_alpha else
            [ROOT/f"{m.BASE}-alpha{s}" for s in ("-1", "+1")])
    neg, pos = [mean_coeff(f) for f in pair]
    a0, a1 = [float(config(f/"case.cfg")["AOA"]) for f in pair]
    for k in ("CL", "CD", "CFx", "CFz", "CMy"):
        raw[k] += alpha_change * (pos[k] - neg[k]) / math.radians(a1-a0)
    prescribed_propulsion = propulsion_mnm * 1e6
    raw_case = read_case(folder)
    conventional = m.loads(raw_case, source["q_kpa"], 24.3, source)
    aft = source["cg_aft_m"]

    def state(cg):
        shift = (aft - cg) * source["cruise_mass_t"] / 18.5
        from_t4_to_t2 = min(34.1, shift)
        from_t4_to_t1 = (shift - from_t4_to_t2) * 18.5 / 35.5
        fuel = [3 + from_t4_to_t1, 25.9 + from_t4_to_t2, 25.,
                60 - from_t4_to_t2 - from_t4_to_t1]
        if not all(0 <= amount <= cap for amount, cap in zip(fuel, [110, 60, 25, 60], strict=True)):
            raise ValueError(f"Fuel capacity at CG {cg}: {fuel}")
        return fuel, m.inertia_estimate(cg, fuel)

    def balance(cg):
        _, (_, z, _, _) = state(cg)
        return sq * m.LENGTH * moment(raw, cg, -z if honor_z else 0)[1] + prescribed_propulsion

    cg = brentq(balance, aft - (34.1 * 18.5 + 25.9 * 35.5) / source["cruise_mass_t"] + 1e-8, aft)
    fuel, (_, z, inertia, parts) = state(cg)
    # The component station model uses x aft and z up.
    z = -z if honor_z else 0.
    cd = raw["CD"] + 130500. / sq
    state = dict(cg_m=cg, cg_body_z_m=z, alpha_deg=math.degrees(alpha0 + alpha_change),
                 alpha_change_deg=math.degrees(alpha_change), fuel_t=fuel,
                 thrust_kN=cd * sq / 1000, assumed_propulsion_pitch_mnm=propulsion_mnm,
                 lift_residual_after_linear_correction_kN=(sq * raw["CL"] - mass * m.G)/1000,
                 pitch_residual_after_linear_correction_Nm=balance(cg),
                 direct_cfd_residuals=conventional, measured_CFy=float(raw["CFy"]),
                 roll_residual_before_symmetry_projection_MNm=sq*m.LENGTH*moment(raw,cg,z)[0]/1e6,
                 yaw_residual_before_symmetry_projection_MNm=sq*m.LENGTH*moment(raw,cg,z)[2]/1e6)
    return state, inertia, parts, dict(CL=raw["CL"], CD=cd, Cm=-prescribed_propulsion/(sq*m.LENGTH))


def motion_fit(path, kind, cycle, speed, alpha, cg, z, target_speed, phase_samples=None):
    from scipy.spatial.transform import Rotation
    cfg = config(path / "case.cfg")
    key = "PLUNGING" if kind in ("heave", "sway") else "PITCHING"
    omega = np.fromstring(cfg[key + "_OMEGA"], sep=" ")
    amplitudes = np.fromstring(cfg[key + "_AMPL"], sep=" ")
    phase = np.fromstring(cfg.get(key + "_PHASE", "0 0 0"), sep=" ") * np.pi / 180
    step_phase = np.max(abs(omega)) * float(cfg["TIME_STEP"])
    n = round(2 * np.pi / step_phase)
    if phase_samples is None:
        sample = histories(path / "history.csv")
        steps = np.arange(n * (cycle - 1), n * cycle)
        data = [sample[int(i)] for i in steps]
        t = steps * float(cfg["TIME_STEP"])
    else:
        n = len(phase_samples)
        step_phase = 2*np.pi/n
        steps = np.arange(n)
        data = phase_samples
        t = steps*step_phase/np.max(abs(omega))
    harmonic = np.c_[np.sin(steps*step_phase), np.cos(steps*step_phase)]
    signal = t[:, None] * omega + phase
    origin = np.fromstring(cfg["MOTION_ORIGIN"], sep=" ")
    if kind in ("heave", "sway"):
        rotation = Rotation.identity(n)
        angular_body = np.zeros((n, 3))
        translation = -np.cos(signal) * omega * amplitudes
    else:
        rotation = Rotation.from_rotvec(-np.sin(signal)*np.radians(amplitudes))
        angular_body = -np.cos(signal)*omega*np.radians(amplitudes)*m.BODY
        translation = np.zeros_like(angular_body)
    air = speed * np.array([np.cos(alpha), 0., np.sin(alpha)])
    # Translational perturbations at the physical CG in body axes.
    v = rotation.inv().apply(translation - air) * m.BODY + np.cross(
        angular_body, [origin[0] - cg, origin[1], z + origin[2]])
    vmag = np.linalg.norm(v, axis=1)
    alphai = np.arctan2(v[:, 2], v[:, 0])
    betai = np.arcsin(v[:, 1] / vmag)
    f = rotation.inv().apply([[(d[f"CF{k}"]) for k in "xyz"] for d in data]) * m.BODY
    cm_grid = np.array([[d[f"CM{k}"] for k in "xyz"] for d in data])
    if phase_samples is not None and kind in ("heave", "sway"):
        # The phase-history moments are about the nominal grid origin for
        # rigid translations. Move that origin with the airframe first.
        # In sway the observed raw lever term is -A*CFz/c, as verified
        # from the three phase loads and the configured displacement.
        displacement = -np.sin(signal)*amplitudes
        grid_force = np.array([[d[f"CF{k}"] for k in "xyz"] for d in data])
        cm_grid -= np.cross(displacement,grid_force) / m.LENGTH
    mom = rotation.inv().apply(cm_grid) * m.BODY
    ref = np.array([float(cfg[f"REF_ORIGIN_MOMENT_{k}"]) for k in "XYZ"])
    # Moment origin coincides with rigid motion origin in all four source cases.
    assert np.allclose(origin, ref)
    mom += np.cross([cg - ref[0], ref[1], -z - ref[2]], f) / m.LENGTH
    ca, sa = np.cos(alphai), np.sin(alphai)
    cb, sb = np.cos(betai), np.sin(betai)
    cl = sa*f[:, 0] - ca*f[:, 2]
    cd = -(ca*cb*f[:, 0] + sb*f[:, 1] + sa*cb*f[:, 2])
    response = np.c_[cl, cd, f[:, 1], mom] / ((vmag/speed)**2)[:, None]
    # Equal reduced frequency in Euler similarity. Dimensional rates scale as V.
    scale = target_speed / speed
    x = m.fit_harmonic(np.c_[alphai, betai, angular_body*scale], harmonic)
    adot = np.array([-x[1, 0], x[0, 0]]) * np.max(abs(omega)) * scale
    bdot = np.array([-x[1, 1], x[0, 1]]) * np.max(abs(omega)) * scale
    return x, adot, bdot, m.fit_harmonic(response, harmonic)


def motion_derivatives(cycle, cg, z, speed, solver_speed, yaw_path=None, sway_path=None,
                       spectral_pair=None):
    inputs = {}
    for kind in m.KINDS:
        path = yaw_path if kind == "yaw" and yaw_path else ROOT / f"{m.BASE}-{kind}-unsteady"
        samples = None
        if spectral_pair and kind in spectral_pair:
            path, samples = spectral_pair[kind]
        alpha = math.radians(float(config(path / "case.cfg")["AOA"]))
        inputs[kind] = motion_fit(path, kind, cycle, solver_speed, alpha, cg, z, speed,samples)
    sway_samples = None
    if spectral_pair and "sway" in spectral_pair:
        sway_path, sway_samples = spectral_pair["sway"]
    if sway_path:
        alpha = math.radians(float(config(sway_path / "case.cfg")["AOA"]))
        inputs["sway"] = motion_fit(sway_path, "sway", cycle, solver_speed, alpha, cg,z,speed,sway_samples)

    def identify(kinds, columns, axis):
        a, b, beta_rate = [], [], []
        for kind in kinds:
            x, adot, bdot, y = inputs[kind]
            primary = x[:, axis]
            normal = np.array([-primary[1], primary[0]]) / np.linalg.norm(primary)
            a.append(normal @ np.column_stack([x, adot])[:, columns])
            b.append(normal @ y)
            beta_rate.append(normal @ bdot)
        return np.linalg.solve(a, b), np.linalg.cond(a), np.linalg.solve(a,beta_rate)

    lon, lon_cond, _ = identify(("pitch", "heave"), [3, 5], 0)
    lat, lat_cond, beta_rate_factor = identify(("roll", "yaw"), [2, 4], 1)
    derivatives = dict(q=lon[0], alpha_dot=lon[1], p=lat[0], r=lat[1])
    if sway_path:
        x, _, bdot, y = inputs["sway"]
        angle = x[:,1]
        normal = np.array([-angle[1],angle[0]]) / np.linalg.norm(angle)
        independent_beta_dot = (normal @ y) / (normal @ bdot)
        derivatives.update(beta_dot=independent_beta_dot, p=lat[0]-beta_rate_factor[0]*independent_beta_dot,
                           r=lat[1]-beta_rate_factor[1]*independent_beta_dot)
    return derivatives, dict(long_condition=lon_cond, lateral_condition=lat_cond,
        beta_dot_in_motion=beta_rate_factor.tolist(),
        fits={k: {"input": x.tolist(), "alpha_dot": adot.tolist(), "beta_dot": bdot.tolist(), "output": y.tolist()}
              for k, (x, adot, bdot, y) in inputs.items()})


def levels(row, nalpha):
    mode = row["mode"]
    sig, wn, zeta = row["real_per_s"], row["omega_n_rad_s"], row["damping_ratio"]
    if mode == "short_period":
        cap = wn * wn / nalpha
        row["cap"] = cap
        row["frequency_reference_level"] = next(
            (l for l,lo,hi in [(1,.085,3.6),(2,.038,10),(3,.038,math.inf)] if lo <= cap <= hi), 4)
        damping = next((l for l,lo,hi in [(1,.3,2),(2,.2,2),(3,.15,math.inf)]
                        if lo <= zeta <= hi), 4)
        row["damping_reference_level"] = damping
        return max(damping, row["frequency_reference_level"])
    if mode == "long_period":
        return 1 if zeta >= .04 else 2 if zeta >= 0 else 3 if math.log(2)/sig >= 55 else 4
    if mode == "dutch_roll":
        product = wn*wn*row["phi_beta_abs"]
        row["dutch_roll_frequency_bank_ratio"] = product
        for l, min_z, min_zwn, slope in [(1,.08,.15,.014),(2,.02,.05,.009),(3,0,0,.005)]:
            required = min_zwn + slope*max(product-20,0)
            if wn >= .4 and zeta >= min(.7,max(min_z,required/wn)):
                return l
        return 4
    if mode == "roll":
        return next((l for l,t in [(1,1.4),(2,3),(3,10)] if sig<0 and -1/sig <= t), 4)
    if mode == "spiral":
        return next((l for l,t in [(1,20),(2,8),(3,4)] if sig <= 0 or math.log(2)/sig > t), 4)
    return None


def integrate_modes(A, is_long):
    vals, vecs = np.linalg.eig(A)
    osc = sorted([j for j, v in enumerate(vals) if v.imag > 1e-8], key=lambda j: abs(vals[j]))
    real = sorted([j for j, v in enumerate(vals) if abs(v.imag) <= 1e-8], key=lambda j: abs(vals[j]))
    names = ["long_period", "short_period"] if is_long else ["dutch_roll", "spiral", "roll"]
    rows = []
    for mode, j in zip(names, osc+real, strict=True):
        sigma, omega = vals[j].real, vals[j].imag
        vector = vecs[:, j]
        idx = np.argmax(abs(vector))
        vector = vector / vector[idx]
        duration = 2 * math.pi / omega if omega else 1 / abs(sigma)
        solution = solve_ivp(lambda t,x: A@x, (0,duration), vector.real, method="DOP853",
                             t_eval=np.linspace(0,duration,101), rtol=1e-10, atol=1e-12,
                             max_step=min(duration/60, 1./max(abs(vals))))
        expected = np.real(vector[:, None] * np.exp(vals[j] * solution.t))
        if not solution.success or not np.allclose(solution.y, expected, rtol=2e-6, atol=3e-9):
            raise RuntimeError(f"Time response mismatch: {mode}")
        rows.append(dict(mode=mode, interval_s=duration, initial_state=vector.real.tolist(),
                         observed_amplitude_ratio=solution.y[idx, -1],
                         expected_amplitude_ratio=math.exp(sigma*duration),
                         max_abs_error=float(np.max(abs(solution.y-expected)))))
    return rows


def harmonic_balance_cases():
    inspections, data = [], {}
    windows = {"first15": {}, "last15": {}}
    for path in sorted(ROOT.glob("modalhb24-*")):
        history, receipt = path/"history.csv",path/"solver-exit.json"
        if not (path/"case.cfg").exists():
            continue
        cfg = config(path/"case.cfg")
        n = int(cfg["TIME_INSTANCES"])
        groups = {}
        if history.exists():
            with history.open(newline="") as h:
                for raw in csv.DictReader(h,skipinitialspace=True):
                    try:
                        row = {k.strip().strip('"'):float(v) for k,v in raw.items()}
                    except (ValueError,TypeError,AttributeError):
                        continue
                    if all(math.isfinite(v) for v in row.values()):
                        groups.setdefault(int(row["Inner_Iter"]),[]).append(row)
        full = [r for r in groups.values() if len(r)==n][-30:]
        exited = receipt.exists() and json.loads(receipt.read_text())["returncode"] == 0
        result = dict(case=path.name, state="RUNNING", iterations=sum(len(r)==n for r in groups.values()),
                      target_steps=int(cfg["INNER_ITER"]), phases=n)
        if receipt.exists():
            result["state"] = "EXIT_WITHOUT_WINDOW" if exited else "SOLVER_FAILED"
        if len(full)==30:
            keys = ("CFx","CFy","CFz","CMx","CMy","CMz","CL","CD")
            def mean_at_phases(samples):
                return [{k:float(np.mean([r[i][k] for r in samples])) for k in keys} for i in range(n)]

            span = max(np.ptp([r[i][k] for r in full]) for i in range(n) for k in keys)
            result["last30_max_span"] = float(span)
            if exited:
                result["state"] = "PASSED_WINDOW" if span <= 1e-4 else "FAILED_WINDOW"
                data[path.name] = (path, mean_at_phases(full))
                if result["state"] == "PASSED_WINDOW":
                    windows["first15"][path.name] = (path, mean_at_phases(full[:15]))
                    windows["last15"][path.name] = (path, mean_at_phases(full[15:]))
        inspections.append(result)
    return inspections,data,windows


def cycle_diagnostics():
    statuses, changes = [], []
    for path in [ROOT / f"{m.BASE}-{k}-unsteady" for k in m.KINDS] + modal_cases():
        cfg = config(path / "case.cfg")
        if cfg.get("TIME_DOMAIN") != "YES":
            statuses.append(dict(**read_case(path),target_iterations=int(cfg["ITER"])))
            continue
        coeffs, state = study(path)
        receipt = path / "solver-exit.json"
        if receipt.is_file():
            code = json.loads(receipt.read_text())["returncode"]
            state["returncode"] = code
            state["exited"] &= code == 0
            if code != 0:
                state["state"] = "SOLVER_FAILED"
        history_files = sorted(path.glob("history*.csv"))
        hist = histories(history_files[-1]) if history_files else {}
        if path.name.startswith("modal24-probe-"):
            state["samples"] = len(hist)
        count = int(cfg["INNER_ITER"])
        state["sample_inner_limit_fraction"] = sum(v["Inner_Iter"] >= count-1
                                                   for v in hist.values())/len(hist) if hist else None
        state.update(target_steps=int(cfg["TIME_ITER"]), inner_limit=int(cfg["INNER_ITER"]),
                     final_rms_rho=hist[max(hist)]["rms[Rho]"] if hist else None)
        statuses.append(state)
        lookup = {(r["cycle"],r["coefficient"]):r for r in coeffs}
        c = state["complete_cycles"]
        if c >= 2:
            for k in ("CL","CD","CMx","CMy","CMz","CSF"):
                c0,c1=(lookup[(i,k)] for i in (c-1,c))
                z0,z1=(complex(r["sin"],r["cos"]) for r in (c0,c1))
                changes.append(dict(case=path.name, cycle=c, coefficient=k, amplitude_prev=abs(z0),
                    amplitude_last=abs(z1), phase_last_deg=math.degrees(np.angle(z1)),
                    phase_shift_deg=math.degrees(np.angle(z1/z0)) if z0 else None,
                    complex_change_pct=100*abs(z1-z0)/abs(z0) if z0 else None))
    return statuses, changes


def yaw_setup_comparisons():
    """Compare like phase and cycle between inner-loop and timestep settings."""
    pairs = [("inner", ROOT/f"{m.BASE}-yaw-unsteady", ROOT/"modal24-yaw-64steps-90inner"),
             ("physical_step", ROOT/"modal24-yaw-64steps-90inner", ROOT/"modal24-yaw-128steps-90inner")]
    results = []
    for scope, old, new in pairs:
        if not all((p/"case.cfg").exists() for p in (old,new)):
            continue
        previous, sp = study(old)
        current, sc = study(new)
        cycle = min(sp["complete_cycles"],sc["complete_cycles"])
        if cycle < 1:
            continue
        if cycle == sp["complete_cycles"] == sc["complete_cycles"]:
            fractions = [s["last_cycle_inner_limit_fraction"] for s in (sp, sc)]
        else:
            fractions = []
            for path, status in ((old, sp), (new, sc)):
                count = status["steps_per_cycle"]
                cycle_steps = range((cycle - 1) * count, cycle * count)
                cap = int(config(path / "case.cfg")["INNER_ITER"]) - 1
                history = histories(path / "history.csv")
                fractions.append(sum(history[t]["Inner_Iter"] >= cap for t in cycle_steps) / count)
        prev = {v["coefficient"]:v for v in previous if v["cycle"]==cycle}
        curr = {v["coefficient"]:v for v in current if v["cycle"]==cycle}
        for k in ("CSF","CMx","CMz"):
            c0,c1 = [complex(item[k]["sin"],item[k]["cos"]) for item in (prev,curr)]
            results.append(dict(setting=scope,cycle=cycle,finished_pair=bool(sp["exited"] and sc["exited"]),
                                coefficient=k, amplitude_previous=abs(c0),amplitude_current=abs(c1),
                                complex_change_pct=float(100*abs(c1-c0)/abs(c0)) if c0 else None,
                                phase_change_deg=float(np.degrees(np.angle(c1/c0))) if c0 else None,
                                inner_limit_previous=fractions[0], inner_limit_current=fractions[1]))
    return results


def main():
    OUT.mkdir(exist_ok=True)
    source = json.loads(SOURCE.read_text(encoding="utf-8-sig"))
    cfg = config(BASE / "case.cfg")
    fixture_temperature = float(cfg["FREESTREAM_TEMPERATURE"])
    target_temperature = fixture_temperature + (source["altitude_km"] - 26.)
    mach = float(cfg["MACH_NUMBER"])
    speed, solver_speed = [mach * math.sqrt(1.4 * 287.05287 * T)
                           for T in (target_temperature, fixture_temperature)]
    sq = source["q_kpa"] * 1000 * m.AREA
    mass = source["cruise_mass_t"] * 1000
    runs, periodic = cycle_diagnostics()
    lookup = {r["case"]:r for r in runs}
    fine_beta = all(lookup.get(f"modal24-fine-beta-{suffix}",{}).get("state") == "PASSED_WINDOW"
                    for suffix in ("neg","pos"))
    fine_alpha = all(lookup.get(f"modal24-fine-alpha-{suffix}",{}).get("state") == "PASSED_WINDOW"
                     for suffix in ("neg","pos"))
    yaw = [p for p in modal_cases() if p.name.startswith("modal24-yaw-") and lookup[p.name]["exited"]
           and lookup[p.name]["complete_cycles"] >= 4]
    sway = next((p for p in modal_cases() if "-sway-" in p.name and lookup[p.name]["exited"]
                 and lookup[p.name]["complete_cycles"] >= 4),None)
    rows, nominal, variants = [], {}, {}

    def evaluate(name, cycle, trim, inertia, sta, rates, base, slope=0., integrations=False,
                 beta_dot=None, beta_rate_factor=None):
        if beta_dot is not None:
            rates = {k:v.copy() for k,v in rates.items()}
            for k,factor in zip(("p","r"),beta_rate_factor,strict=True):
                rates[k] -= beta_dot * factor
        long, lat, nalpha = m.matrices(sq,speed,mach,math.radians(trim["alpha_deg"]),mass,inertia,
                                      sta,rates,base,slope)
        if beta_dot is not None:
            E = np.eye(4)
            E[0,0] -= sq * beta_dot[2] / (mass * speed)
            E[1:3,0] -= np.linalg.solve(inertia[np.ix_([0,2],[0,2])],
                                         sq * m.LENGTH * beta_dot[[3,5]])
            lat = np.linalg.solve(E,lat)
        for plane,A in (("long",long),("lat",lat)):
            for r in m.mode_metrics(A,plane):
                rows.append(dict(scenario=name, cycle=cycle, n_alpha_per_rad=nalpha,
                                 reference_level=levels(r,nalpha), **r))
        if integrations:
            return dict(long_states=["delta_V_m_s","alpha_rad","q_rad_s","gamma_rad"],
                        lateral_states=["beta_rad","p_rad_s","r_rad_s","phi_rad"],
                        long_matrix=long.tolist(), lateral_matrix=lat.tolist(), n_alpha_per_rad=nalpha,
                        time_response=integrate_modes(long,True)+integrate_modes(lat,False))

    for folder, prop, honor_z in [(BASE,.8,True),(FINE,.8,True),(BASE,0.,True),(BASE,1.6,True),
                                  (BASE,.8,False)]:
        case_name = f"{folder.name}/{prop}/{int(honor_z)}"
        trim, inertia, parts, base = solve_conditional_trim(folder,source,prop,honor_z,
                                                              fine_alpha=folder == FINE and fine_alpha)
        cg, z = trim["cg_m"], trim["cg_body_z_m"]
        sta = symmetric_derivatives(cg,z,fine_pair=folder == FINE and fine_beta,
                                    fine_alpha=folder == FINE and fine_alpha)
        variants[case_name] = dict(trim=trim, inertia=inertia.tolist(), component_model=parts, base=base,
                                   stat={k:v.tolist() for k,v in sta.items()})
        for cycle in (3,4):
            rates, fits = motion_derivatives(cycle,cg,z,speed,solver_speed)
            is_nominal = folder == BASE and prop == .8 and honor_z
            note = "nominal" if is_nominal else case_name
            mat = evaluate(note,cycle,trim,inertia,sta,rates,base,integrations=is_nominal and cycle==4)
            if mat:
                nominal = dict(**variants[case_name], **mat, fits=fits,
                               rates={k:v.tolist() for k,v in rates.items()})
                if fine_beta:
                    fine_sta = symmetric_derivatives(cg,z,True)
                    evaluate("fine_beta",cycle,trim,inertia,fine_sta,rates,base)
                    nominal["fine_beta_static"] = {k:v.tolist() for k,v in fine_sta.items()}
                if fine_alpha:
                    fine_sta = symmetric_derivatives(cg,z,fine_alpha=True)
                    evaluate("fine_alpha",cycle,trim,inertia,fine_sta,rates,base)
                    nominal["fine_alpha_static"] = {k:v.tolist() for k,v in fine_sta.items()}
                for repeat in yaw:
                    rate_override,fit_repeat = motion_derivatives(cycle,cg,z,speed,solver_speed,repeat)
                    evaluate(repeat.name,cycle,trim,inertia,sta,rate_override,base)
                    variants[repeat.name] = dict(rates={k:v.tolist() for k,v in rate_override.items()},
                                                 fits=fit_repeat)
            if is_nominal and sway:
                for repeat in [None,*yaw]:
                    label = "sway_and_" + (repeat.name if repeat else "original_yaw")
                    vis, dfit = motion_derivatives(cycle,cg,z,speed,solver_speed,repeat,sway)
                    evaluate(label,cycle,trim,inertia,sta,vis,base,beta_dot=vis["beta_dot"],
                             beta_rate_factor=(0.,0.))
                    if cycle == 4:
                        variants[label] = dict(rates={k:v.tolist() for k,v in vis.items()},fits=dfit)
            if is_nominal:
                for label, (ix,iy,iz,lon,lat,th) in enumerate(itertools.product(
                        (.75,1.25),(.75,1.25),(.75,1.25),(.7,1.3),(.7,1.3),(-.5,.5))):
                    scale = np.sqrt([ix,iy,iz])
                    new_I = inertia*scale[None,:]*scale[:,None]
                    scaled = {k:v*(lon if k in ("q","alpha_dot") else lat) for k,v in rates.items()}
                    evaluate(f"bound_{label:02d}",cycle,trim,new_I,sta,scaled,base,th*sq*base["CD"]/speed)
                # Beta-dot and p/r contributions are aliased by prescribed
                # single-frequency rigid rotation. Perturb beta-dot while
                # preserving the experimentally identifiable combination.
                for sy,sl,sn in itertools.product((-1,1),repeat=3):
                    beta_dot = np.zeros(6)
                    beta_dot[[2,3,5]] = abs(rates["r"][[2,3,5]]) * (sy,sl,sn)
                    evaluate(f"beta_dot_{sy}_{sl}_{sn}",cycle,trim,inertia,sta,rates,base,
                             beta_dot=beta_dot,beta_rate_factor=fits["beta_dot_in_motion"])
                # Isolate the weak cross derivatives, since a common multiplier
                # can hide cancellation in the spiral root.
                for factor_l, factor_n in itertools.product((0,1,2), repeat=2):
                    scaled = {k:v.copy() for k,v in rates.items()}
                    scaled["r"][3] *= factor_l
                    scaled["p"][5] *= factor_n
                    evaluate(f"cross_{factor_l}_{factor_n}",cycle,trim,inertia,sta,scaled,base)
    # Independent check on the frozen-atmosphere phugoid assumption.
    atmosphere_tests = []
    steady = nominal["stat"]["mach"]
    coefs = np.array([nominal["base"][k] for k in ("CL","CD","Cm")])
    la, da, ma = sq * np.array(nominal["rates"]["alpha_dot"])[[0,1,4]]
    inertia = np.array(nominal["inertia"])
    E = np.array([[mass,da,0,0],[0,1+la/(mass*speed),0,0],
                  [0,-m.LENGTH*ma,inertia[1,1],0],[0,-la,0,mass*speed]])
    for lapse in (0.,.001):
        q_gradient = -m.G/(287.05287*target_temperature) - lapse/target_temperature
        mach_gradient = -.5*mach*lapse/target_temperature
        L_h,D_h,M_h = sq * (q_gradient*coefs + mach_gradient * np.array(steady)[[0,1,4]])
        A = np.zeros((5,5))
        A[:4,:4] = nominal["long_matrix"]
        A[:4,4] = np.linalg.solve(E,[-D_h,-L_h/(mass*speed),m.LENGTH*M_h,L_h])
        A[4,3] = speed
        roots = np.linalg.eigvals(A)
        modes = [r for r in m.mode_metrics(A,"long")]
        height_root = next(float(x.real) for x in roots if abs(x.imag)<1e-9)
        atmosphere_tests.append(dict(lapse_K_per_m=lapse, matrix=A.tolist(),
            height_real_per_s=height_root, height_doubling_time_s=math.log(2)/height_root,
            modes=modes))
    hb_status, hb_data, hb_windows = harmonic_balance_cases()
    hb_comparison = []
    matched_pitch = "modalhb24-pitch-3phase-amp1.0"
    for label,pitch_name,heave_name in [
            ("full_matched_initialization",matched_pitch,"modalhb24-heave-3phase-amp1.0"),
            ("full_3phase_refined","modalhb24-pitch-3phase-refined","modalhb24-heave-3phase-refined"),
            ("full_5phase","modalhb24-pitch-5phase","modalhb24-heave-5phase"),
            ("full","modalhb24-pitch-3phase-continued","modalhb24-heave-3phase-amp1.0"),
            ("half","modalhb24-pitch-3phase-amp0.5","modalhb24-heave-3phase-amp0.5")]:
        if all(k in hb_data for k in (pitch_name,heave_name)):
            pair = {"pitch":hb_data[pitch_name],"heave":hb_data[heave_name]}
            tr = nominal["trim"]
            dyn,fit = motion_derivatives(4,tr["cg_m"],tr["cg_body_z_m"],speed,solver_speed,
                                         spectral_pair=pair)
            A,_,na=m.matrices(sq,speed,mach,math.radians(tr["alpha_deg"]),mass,np.array(nominal["inertia"]),
                {k:np.array(v) for k,v in nominal["stat"].items()},dyn,nominal["base"],0.)
            metrics=m.mode_metrics(A,"long")
            for row in metrics:
                row["reference_level"]=levels(row,na)
            hb_comparison.append(dict(amplitude=label, source=[pitch_name,heave_name], modes=metrics,
                rates={k:v.tolist() for k,v in dyn.items()}, fits=fit))
    for nphase in (3,5):
        spectral_lateral = [f"modalhb24-{kind}-{nphase}phase" for kind in ("roll","yaw","sway")]
        if all(k in hb_data for k in spectral_lateral):
            pair = {kind:hb_data[label] for kind,label in zip(("roll","yaw","sway"),spectral_lateral,strict=True)}
            tr = nominal["trim"]
            dyn, fit = motion_derivatives(4,tr["cg_m"],tr["cg_body_z_m"],speed,solver_speed,
                                          spectral_pair=pair)
            case = f"spectral_lateral_{nphase}phase"
            first = len(rows)
            evaluate(case,4,tr,np.array(nominal["inertia"]),
                     {k:np.array(v) for k,v in nominal["stat"].items()},dyn,nominal["base"],
                     beta_dot=dyn["beta_dot"],beta_rate_factor=(0.,0.))
            relevant = [r for r in rows[first:] if r["mode"] not in ("short_period","long_period")]
            hb_comparison.append(dict(amplitude=f"lateral_{nphase}phase",source=spectral_lateral,modes=relevant,
                      rates={k:v.tolist() for k,v in dyn.items()},fits=fit))
            if not all(any(r["case"]==name and r["state"]=="PASSED_WINDOW" for r in hb_status)
                       for name in spectral_lateral):
                del rows[first:]
    hb_window_checks = []
    tr = nominal["trim"]
    for comparison in hb_comparison:
        source_cases = comparison["source"]
        if not all(name in hb_windows["first15"] for name in source_cases):
            continue
        lateral = comparison["amplitude"].startswith("lateral_")
        kinds = ("roll", "yaw", "sway") if lateral else ("pitch", "heave")
        modes = ("dutch_roll", "roll", "spiral") if lateral else ("short_period",)
        for window, data in hb_windows.items():
            pair = {kind: data[name] for kind, name in zip(kinds, source_cases, strict=True)}
            dyn, _ = motion_derivatives(4,tr["cg_m"],tr["cg_body_z_m"],speed,solver_speed,
                                        spectral_pair=pair)
            first = len(rows)
            evaluate(comparison["amplitude"],4,tr,np.array(nominal["inertia"]),
                     {k:np.array(v) for k,v in nominal["stat"].items()},dyn,nominal["base"],
                     beta_dot=dyn.get("beta_dot"),beta_rate_factor=(0.,0.))
            hb_window_checks.extend(dict(window=window, **r) for r in rows[first:] if r["mode"] in modes)
            del rows[first:]
    paths = [SOURCE,SOURCE.parent / "巡航配平质量明细.csv", BASE / "fluid.su2",FINE / "fluid.su2",
             ROOT / "CVolumetricMovement-v8.5.0.cpp",ROOT / "steady-derivatives.csv",
             ROOT / "modal_analysis_20261210.py",ROOT / "modal_audit_20261210.py"]
    folders = [BASE,FINE] + [ROOT / f"{m.BASE}-{k}-unsteady" for k in m.KINDS]
    for r in m.csv_rows(ROOT / "steady-derivatives.csv"):
        if r["case"] == m.BASE:
            folders.extend(ROOT/r[k] for k in ("negative_case","positive_case"))
    folders.extend(ROOT / r["case"] for r in runs if r.get("exited") or r["state"] == "PASSED_WINDOW")
    for folder in dict.fromkeys(folders):
        paths.extend([folder / "case.cfg", *sorted(folder.glob("history*.csv"))])
        if folder.name.startswith("modal24-probe-"):
            paths.extend((folder / "solver.log", folder / "solver-exit.json"))
    paths.extend(path/f for path in [p for p,_ in hb_data.values()] for f in ("case.cfg","history.csv","solver-exit.json"))
    provenance = {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    write_csv(OUT / "audited-modes.csv", rows)
    write_csv(OUT / "solver-checks.csv", runs)
    write_csv(OUT / "periodic-checks.csv",periodic)
    yaw_comparisons = yaw_setup_comparisons()
    write_csv(OUT / "yaw-setting-comparison.csv",yaw_comparisons)
    payload = dict(timestamp=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
                   mass_kg=mass, q_Pa=sq/m.AREA, speed_m_s=speed, solver_speed_m_s=solver_speed,
                   target_temperature_K=target_temperature, c_ref_m=m.LENGTH, S_ref_m2=m.AREA,
                   geometry_hash=source["geometry_hash"], nominal=nominal, variants=variants,
                   atmosphere_tests=atmosphere_tests,
                   harmonic_balance_status=hb_status,harmonic_balance_comparison=hb_comparison,
                   harmonic_balance_window_checks=hb_window_checks,
                   yaw_comparisons=yaw_comparisons,solver_status=runs, sha256=provenance)
    (OUT/"audited-model.json").write_text(json.dumps(payload,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    for mode in LABELS:
        a = [r for r in rows if r["mode"] == mode]
        trial = next(r for r in a if r["scenario"] == "nominal" and r["cycle"] == 4)
        print(trial)
        print("range", min(r["real_per_s"] for r in a),max(r["real_per_s"] for r in a),
              sorted({r["reference_level"] for r in a}))
    print("TRIM",nominal["trim"])
    print("V",speed)
    print("I",nominal["inertia"])


if __name__ == "__main__":
    main()
