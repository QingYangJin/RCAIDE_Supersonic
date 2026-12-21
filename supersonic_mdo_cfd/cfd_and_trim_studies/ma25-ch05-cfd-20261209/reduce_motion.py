"""Fit periodic load harmonics for the SU2 forced-motion records.

Phases refer to configured omega * dimensional time. This reduction retains
SU2 force/moment axes and does not equate the quadrature with an isolated
stability derivative.
"""
import csv
import math

import numpy as np

from reduce import COEFFICIENTS, ROOT, config, write_csv


def histories(path):
    rows = {}
    with path.open(newline="") as handle:
        for raw in csv.DictReader(handle, skipinitialspace=True):
            try:
                row = {key.strip().strip('"'): float(value)
                       for key, value in raw.items()}
            except (ValueError, TypeError):
                continue
            if all(math.isfinite(value) for value in row.values()):
                rows[int(row["Time_Iter"])] = row
    return rows


def harmonics(samples, omega_dt):
    steps = np.array(sorted(samples))
    phase = steps*omega_dt
    design = np.column_stack((np.ones_like(phase), np.sin(phase), np.cos(phase)))
    for coefficient in COEFFICIENTS:
        values = np.array([samples[step][coefficient] for step in steps])
        fit = np.linalg.lstsq(design, values, rcond=None)[0]
        error = np.sqrt(np.mean((values-design@fit)**2))
        yield coefficient, *fit, error


def study(folder):
    settings = config(folder / "case.cfg")
    if settings.get("TIME_DOMAIN") != "YES":
        return [], None
    history = folder / "history.csv"
    samples = histories(history) if history.exists() else {}
    log = folder / "solver.log"
    exited = log.exists() and "Exit Success (SU2_CFD)" in log.read_text(errors="replace")
    omega = max(abs(float(value)) for key in ("PITCHING_OMEGA", "PLUNGING_OMEGA")
                for value in settings.get(key, "0 0 0").split())
    omega_dt = omega*float(settings["TIME_STEP"])
    steps_per_period = round(2*math.pi/omega_dt)
    if not math.isclose(steps_per_period*omega_dt, 2*math.pi, rel_tol=1e-5):
        raise ValueError(f"{folder.name}: period is not an integral number of steps")
    cycles = []
    for start in range(0, max(samples, default=-1)+1, steps_per_period):
        indices = range(start, start+steps_per_period)
        if all(step in samples for step in indices):
            cycles.append({step: samples[step] for step in indices})
    status = dict(case=folder.name, exited=exited, samples=len(samples),
                  steps_per_cycle=steps_per_period, complete_cycles=len(cycles),
                  last_cycle_inner_limit_fraction=None,
                  state="FEWER_THAN_THREE_COMPLETE_PERIODS")
    records = []
    for cycle in cycles:
        start = min(cycle)
        for name, mean, sin, cos, rms in harmonics(cycle, omega_dt):
            records.append(dict(case=folder.name, cycle=1+start//steps_per_period,
                                coefficient=name, mean=mean, sin=sin, cos=cos,
                                residual_rms=rms, amplitude=math.hypot(sin, cos)))
    if cycles:
        last = cycles[-1]
        inner_limit = int(settings["INNER_ITER"])-1
        status["last_cycle_inner_limit_fraction"] = sum(
            row["Inner_Iter"] >= inner_limit for row in last.values())/len(last)
    if len(cycles) >= 3:
        previous, current = records[-2*len(COEFFICIENTS):-len(COEFFICIENTS)], records[-len(COEFFICIENTS):]
        for a, b in zip(previous, current, strict=True):
            b["period_to_period_change"] = math.hypot(b["sin"]-a["sin"], b["cos"]-a["cos"])
            b["period_to_period_mean_change"] = abs(b["mean"]-a["mean"])
        status["state"] = "CHECK_PERIODICITY_INNER_CONVERGENCE_AND_TIME_STEP"
    return records, status


if __name__ == "__main__":
    all_records, all_statuses = [], []
    for filename in sorted(ROOT.glob("*/case.cfg")):
        records, status = study(filename.parent)
        if status:
            all_statuses.append(status)
            all_records.extend(records)
    write_csv(ROOT / "motion-status.csv", all_statuses)
    if all_records:
        write_csv(ROOT / "motion-harmonics.csv", all_records)
