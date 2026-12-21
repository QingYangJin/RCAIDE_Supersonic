from __future__ import annotations

import csv
import json
import math
from itertools import pairwise
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT.parent / "ma25-cg-static-recheck-20261207" / "复算结果.json"
COEFFICIENTS = ("CL", "CD", "CFz", "CSF", "CMx", "CMy", "CMz")
WINDOW = 30
SPAN_LIMIT = 1e-4


def config(path):
    return dict(tuple(part.strip() for part in line.split("=", 1))
                for line in path.read_text().splitlines()
                if "=" in line and not line.lstrip().startswith("%"))


def read_case(folder):
    settings = config(folder / "case.cfg")
    result = dict(case=folder.name, mach=float(settings["MACH_NUMBER"]),
                  alpha_deg=float(settings["AOA"]), beta_deg=float(settings["SIDESLIP_ANGLE"]),
                  stage=settings.get("SOLVER"), state="WAITING", iterations=0)
    history, log = folder / "history.csv", folder / "solver.log"
    exit_record = folder / "solver-exit.json"
    if exit_record.exists():
        try:
            exit_code = json.loads(exit_record.read_text())["returncode"]
        except (OSError, ValueError, KeyError):
            exit_code = None
        if exit_code not in (None, 0):
            result["state"] = "SOLVER_FAILED"
            result["returncode"] = exit_code
            return result
    if not history.exists():
        return result
    records = []
    with history.open(newline="") as handle:
        for fields in csv.DictReader(handle, skipinitialspace=True):
            if any(value is None for value in fields.values()):
                continue
            try:
                row = {key.strip().strip('"'): float(value) for key, value in fields.items()}
            except ValueError:
                continue
            if not all(math.isfinite(value) for value in row.values()):
                continue
            records.append(row)
    result["iterations"] = len(records)
    exit_success = log.exists() and "Exit Success (SU2_CFD)" in log.read_text(errors="replace")
    time_domain = settings.get("TIME_DOMAIN") == "YES"
    if len(records) < WINDOW or time_domain:
        result["state"] = ("UNSTEADY_FINISHED" if exit_success else "RUNNING")
        return result
    latest = records[-WINDOW:]
    for key in COEFFICIENTS:
        values = [row[key] for row in latest]
        result[key] = mean(values)
        result[key + "_span"] = max(values) - min(values)
    result["rms_rho"] = latest[-1]["rms[Rho]"]
    passes = result["CD"] > 0 and max(result[key + "_span"] for key in COEFFICIENTS) <= SPAN_LIMIT
    result["latest_window_passed"] = passes
    result["state"] = "RUNNING"
    if exit_success:
        result["state"] = "PASSED_WINDOW" if passes else "FAILED_WINDOW"
    return result


def write_csv(path, rows):
    if rows:
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            keys = list(dict.fromkeys(key for row in rows for key in row))
            writer = csv.DictWriter(handle, keys)
            writer.writeheader()
            writer.writerows(rows)


def reduce_cruise(rows, mass, allow_running=False):
    cases = sorted((row for row in rows if
                    (row["state"] == "PASSED_WINDOW" or
                     (allow_running and row.get("latest_window_passed")))
                    and row["mach"] == 3.5 and row["beta_deg"] == 0
                    and row["case"].startswith("m350-a")
                    and "-" not in row["case"][len("m350-"):]),
                   key=lambda row: row["alpha_deg"])
    x_cg = mass["cg_trim_m"]
    assumed_torque = mass["thrust_moment_assumed_mnm"]
    ref_x, ref_length, area = 44.816, 34.8472212710228, 1200.0
    targets = ((24.3, mass["q_kpa"]), (26.0, 18.4627))
    result = []
    for altitude, pressure_kpa in targets:
        q_area_mn = pressure_kpa * area / 1000
        target = mass["cruise_mass_t"] * 9.80665 / (1000 * q_area_mn)
        out = dict(altitude_km=altitude, mass_t=mass["cruise_mass_t"],
                   cg_m=x_cg, assumed_propulsion_mnm=assumed_torque,
                   required_cl=target, passed_incidences=len(cases), state="NO_LIFT_BRACKET")
        for lo, hi in pairwise(cases):
            if hi["CL"] <= lo["CL"] or not lo["CL"] <= target <= hi["CL"]:
                continue
            fraction = (target - lo["CL"]) / (hi["CL"] - lo["CL"])
            def interp(key):
                return lo[key] + fraction * (hi[key] - lo[key])
            arc = math.radians(hi["alpha_deg"] - lo["alpha_deg"])
            dcn = (hi["CFz"] - lo["CFz"]) / arc
            dcm = (hi["CMy"] - lo["CMy"]) / arc
            m_ref = ref_length * interp("CMy")
            normal = interp("CFz")
            out.update(state="INTERPOLATED_LIFT_ONLY", lo=lo["case"], hi=hi["case"],
                       alpha_deg=interp("alpha_deg"), pressure_drag_kn=1000*q_area_mn*interp("CD"),
                       pitch_residual_mnm=q_area_mn*(m_ref+(x_cg-ref_x)*normal)+assumed_torque,
                       cm_alpha_at_cg_per_rad=dcm+(x_cg-ref_x)*dcn/ref_length,
                       cl_alpha_per_rad=(hi["CL"]-lo["CL"])/arc)
            if lo["state"] != "PASSED_WINDOW" or hi["state"] != "PASSED_WINDOW":
                out["state"] = "RUNNING_HISTORY_DIAGNOSTIC"
            if abs(normal) > 1e-9:
                out["zero_pitched_cg_m"] = ref_x - (m_ref + assumed_torque / q_area_mn) / normal
                out["zero_pitch_cg_in_capacity_range"] = (
                    mass["cg_fore_m"] <= out["zero_pitched_cg_m"] <= mass["cg_aft_m"])
            if abs(dcn) > 1e-9:
                out["neutral_point_m"] = ref_x - ref_length*dcm/dcn
                out["static_margin_pct_mac"] = 100*(out["neutral_point_m"]-x_cg)/mass["mac_m"]
                if "zero_pitched_cg_m" in out:
                    out["static_margin_at_zero_pitch_pct_mac"] = (
                        100*(out["neutral_point_m"]-out["zero_pitched_cg_m"])/mass["mac_m"])
            break
        result.append(out)
    return result


def central_differences(rows):
    by_name = {row["case"]: row for row in rows}
    derivatives = []
    for name, lo in by_name.items():
        if not name.endswith("-1") or lo["state"] != "PASSED_WINDOW":
            continue
        base, axis = name[:-2].rsplit("-", 1)
        if axis not in ("alpha", "beta", "mach"):
            continue
        hi = by_name.get(name[:-2] + "+1")
        if hi is None or hi["state"] != "PASSED_WINDOW":
            continue
        key = dict(alpha="alpha_deg", beta="beta_deg", mach="mach")[axis]
        width = hi[key] - lo[key]
        if axis != "mach":
            width = math.radians(width)
        row = dict(case=base, axis=axis, unit="per_mach" if axis=="mach" else "per_rad",
                   negative_case=name, positive_case=hi["case"])
        for key in COEFFICIENTS:
            numerator = hi[key] - lo[key]
            variation = hi[key + "_span"] + lo[key + "_span"]
            row[key] = numerator / width
            row[key + "_span_bound"] = variation / width
        derivatives.append(row)
    return derivatives


def cruise_residuals(rows, mass):
    results = []
    for row in rows:
        if (row["state"] != "PASSED_WINDOW" or row["mach"] != 3.5 or
                row["beta_deg"] != 0. or "-refined" in row["case"] or
                row["case"].endswith(("-1", "+1"))):
            continue
        for altitude, pressure_kpa in ((24.3, mass["q_kpa"]), (26., 18.4627)):
            q_area_mn = pressure_kpa * 1200 / 1000
            lift_mn = q_area_mn * row["CL"]
            moment_ref = q_area_mn * 34.8472212710228 * row["CMy"]
            moment_cg = moment_ref + q_area_mn * (mass["cg_trim_m"]-44.816) * row["CFz"]
            results.append(dict(case=row["case"], altitude_km=altitude,
                                mach=row["mach"], alpha_deg=row["alpha_deg"],
                                cg_m=mass["cg_trim_m"], lift_kn=1000*lift_mn,
                                lift_residual_kn=1000*lift_mn - mass["cruise_mass_t"]*9.80665,
                                pitch_residual_mnm=moment_cg+mass["thrust_moment_assumed_mnm"],
                                pressure_drag_kn=1000*q_area_mn*row["CD"],
                                alpha_status="DIRECT_POINT"))
    return results


if __name__ == "__main__":
    data = [read_case(path.parent) for path in sorted(ROOT.glob("*/case.cfg"))]
    write_csv(ROOT / "case-status.csv", data)
    mass = json.loads(SOURCE.read_text(encoding="utf-8-sig"))
    cruise = reduce_cruise(data, mass)
    write_csv(ROOT / "cruise-lift-pitch.csv", cruise)
    write_csv(ROOT / "cruise-iteration-diagnostics.csv", reduce_cruise(data, mass, allow_running=True))
    write_csv(ROOT / "cruise-direct-residuals.csv", cruise_residuals(data, mass))
    write_csv(ROOT / "steady-derivatives.csv", central_differences(data))
    for row in data:
        print(row["case"], row["state"], row["iterations"],
              *(f"{key}={row[key]:.6f}" for key in ("CL", "CMy") if key in row))
    for row in cruise:
        print(row)

