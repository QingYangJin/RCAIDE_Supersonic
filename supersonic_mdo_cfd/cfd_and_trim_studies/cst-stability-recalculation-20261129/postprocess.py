"""Collect SU2 histories and estimate body-axis static derivatives."""
import csv
from itertools import groupby
import json
import math
import os
from pathlib import Path
from statistics import mean

from solve import HERE, REF

# SU2 coordinates are x aft, y right, z up. Rotate x-z by 180 degrees
# for body axes x forward, y right, z down. SU2 uses one moment length.
OUTPUT = {
    "CL": ("CL", 1.),
    "Cm": ("CMy", 1.),
    "CY": ("CFy", 1.),
    "Cl": ("CMx", -REF["chord"]/REF["span"]),
    "Cn": ("CMz", -REF["chord"]/REF["span"]),
    "CFz_up": ("CFz", 1.),
    "CD_Euler": ("CD", 1.),
}
LONG = ("CL", "Cm", "CFz_up")
LATERAL = ("CY", "Cl", "Cn")
REPORT = {"Cma": 0, "CYb": 1, "Clb": 2, "Cnb": 3}
STATION_SCALE = 90. / 73.


def reduce_case(path):
    case = path.parent
    config = json.loads(path.read_text())
    data = {key: config[key] for key in (
        "state", "variant", "level", "alpha", "beta", "order", "mach", "cg",
        "dynamic_pressure", "report_cl", "weight_balance_cl", "requested_iterations")}
    data["alpha"], data["beta"] = round(data["alpha"], 3), round(data["beta"], 3)
    data["path"] = str(case.relative_to(HERE))
    exitfile, histfile = case / "exit.json", case / "history.csv"
    data["exit_code"] = json.loads(exitfile.read_text())["exit_code"] if exitfile.is_file() else None
    data["iterations"] = 0
    if not histfile.is_file():
        return data
    with histfile.open(newline="") as stream:
        history = []
        for row in csv.DictReader(stream, skipinitialspace=True):
            try:
                history.append({key.strip(): float(value) for key,value in row.items()})
            except (AttributeError, TypeError, ValueError):
                continue
    history = [row for row in history if all(key in row and math.isfinite(row[key])
               for key in ("rms[Rho]", "Inner_Iter", *(field for field,_ in OUTPUT.values())))]
    data["iterations"] = len(history)
    if not history:
        return data
    last = history[-1]
    tail = history[-30:]
    data["rms_log10_density"] = last["rms[Rho]"]
    data["rms_log10_density_drop"] = max(row["rms[Rho]"] for row in history[:10]) - last["rms[Rho]"]
    for key,(source,sign) in OUTPUT.items():
        values = [sign*row[source] for row in tail]
        data[key] = mean(values)
        data[key+"_span"] = max(values)-min(values)
        data[key+"_last"] = values[-1]
    data["lift_kN"] = data["CL"]*config["dynamic_pressure"]*REF["area"]/1000.
    data["lift_to_weight"] = data["CL"]/config["weight_balance_cl"]
    data["pitch_kNm"] = data["Cm"]*config["dynamic_pressure"]*REF["area"]*REF["chord"]/1000.
    # Iterative repeatability threshold for a preliminary static derivative,
    # not a validation threshold.
    data["history_stable"] = data["exit_code"] == 0 and len(history) >= 60 and (
        data["rms_log10_density_drop"] >= 2.0 and
        all(data[key+"_span"] <= 3e-4 for key in LONG+LATERAL))
    return data


def derivatives(cases):
    rows = []
    key = lambda r: tuple(r[k] for k in ("state","variant","level","order"))
    for group, members in groupby(sorted(cases,key=key),key):
        members = [r for r in members if r["iterations"]>=30]
        lookup = {(r["alpha"],r["beta"]):r for r in members}
        for cmid in (r for r in members if r["beta"]==0):
            center = cmid["alpha"]
            row_base = dict(zip(("state","variant","level","order"),group))
            row_base.update(alpha=center,cg=cmid["cg"],lift_to_weight=cmid["lift_to_weight"])
            for axis, series, fields in (
                ("a",[(a,row) for (a,b),row in lookup.items() if b==0 and a>center],LONG),
                ("b",[(b,row) for (a,b),row in lookup.items() if a==center and b>0],LATERAL),
            ):
                for coord, plus in sorted(series):
                    delta = coord-center if axis=="a" else coord
                    minus = lookup.get((round(center-delta,3),0)) if axis=="a" else lookup.get((center,-delta))
                    if minus is None:
                        continue
                    denom = math.radians(2*delta)
                    item = dict(row_base, axis=axis, step_deg=round(delta,6),
                                exit_all_zero=all(r["exit_code"]==0 for r in (cmid,plus,minus)),
                                histories_stable=all(r["history_stable"] for r in (cmid,plus,minus)),
                                min_iterations=min(r["iterations"] for r in (cmid,plus,minus)))
                    for f in fields:
                        d = f+axis
                        item[d] = (plus[f]-minus[f])/denom
                        item[d+"_final_iteration"] = (plus[f+"_last"]-minus[f+"_last"])/denom
                        item[d+"_iteration_bound"] = (plus[f+"_span"]+minus[f+"_span"])/denom
                        item[f+"_center"] = cmid[f]
                        item[f+"_even_error"] = (plus[f]+minus[f])/2.-cmid[f]
                        if d in REPORT:
                            item[d+"_report"] = json.loads((HERE/cmid["path"]/"condition.json").read_text())["report"][REPORT[d]]
                    if axis=="a" and abs(item["CFz_upa"])>1e-8:
                        # Derived by translating the pitch moment to a point on x
                        # with zero pitch derivative at constant z_ref.
                        item["neutral_point_x_m"] = item["cg"]-REF["chord"]*item["Cma"]/item["CFz_upa"]
                        item["static_margin_percent_report_chord"] = (
                            (item["neutral_point_x_m"]-item["cg"])/REF["chord"]*100)
                        scaled_cg = item["cg"]*STATION_SCALE
                        item["scaled_cg_m"] = scaled_cg
                        item["scaled_cg_Cma"] = item["Cma"]+(scaled_cg-item["cg"])/REF["chord"]*item["CFz_upa"]
                        item["scaled_cg_margin_percent_report_chord"] = (item["neutral_point_x_m"]-scaled_cg)/REF["chord"]*100
                    if axis=="b":
                        scaled_cg = item["cg"]*STATION_SCALE
                        item["scaled_cg_m"] = scaled_cg
                        item["scaled_cg_Cnb"] = item["Cnb"]+(scaled_cg-item["cg"])/REF["span"]*item["CYb"]
                        if abs(item["CYb"])>1e-8:
                            item["zero_Cnb_reference_x_m"] = item["cg"]-REF["span"]*item["Cnb"]/item["CYb"]
                        # Geometric mirror test independent of the selected sign convention.
                        sym_fields = ("CFz_up", "CL", "CD_Euler", "Cm")
                        item["largest_even_quantity_antisymmetric_part"] = max(
                            abs(plus[f]-minus[f])/2 for f in sym_fields)
                        item["largest_odd_quantity_offset"] = max(
                            abs(item[f+"_even_error"]) for f in LATERAL)
                    rows.append(item)
    return rows


def paired(rows):
    def condition(row):
        return tuple(row[k] for k in ("state","level","order","alpha","axis","step_deg"))
    no_tail = {condition(r):r for r in rows if r["variant"]=="without-v-tail"}
    result = []
    for row in rows:
        if row["variant"]!="with-v-tail" or condition(row) not in no_tail:
            continue
        other = no_tail[condition(row)]
        entry = dict(zip(("state","level","order","alpha","axis","step_deg"), condition(row)))
        entry["both_cases_stable"] = row["histories_stable"] and other["histories_stable"]
        for key in ("CLa","Cma","CYb","Clb","Cnb","neutral_point_x_m","static_margin_percent_report_chord","scaled_cg_Cma","scaled_cg_Cnb","scaled_cg_margin_percent_report_chord"):
            if key in row:
                entry[key+"_with"] = row[key]
                entry[key+"_without"] = other[key]
                entry[key+"_delta"] = row[key]-other[key]
                if key+"_report" in row:
                    entry[key+"_report"] = row[key+"_report"]
        result.append(entry)
    return result


def write_csv(name, rows):
    output = HERE / name
    temporary = output.with_suffix(f".{os.getpid()}.tmp")
    with temporary.open("w", newline="", encoding="utf-8-sig") as stream:
        fields = list(dict.fromkeys(key for row in rows for key in row))
        rename = {key: "C_roll"+key[2:] if key=="Cl" or key.startswith(("Cl_","Clb"))
                  else key for key in fields}
        writer = csv.DictWriter(stream, fieldnames=[rename[key] for key in fields])
        writer.writeheader()
        writer.writerows({rename[key]:value for key,value in row.items()} for row in rows)
    temporary.replace(output)


if __name__=="__main__":
    cases = [reduce_case(path) for path in sorted(HERE.glob("*/*/*/condition.json"))]
    rows = derivatives(cases)
    comparisons = paired(rows)
    write_csv("cases.csv",cases)
    write_csv("static-derivatives.csv",rows)
    write_csv("v-tail-increments.csv",comparisons)
    temporary = HERE / f"results.{os.getpid()}.tmp"
    temporary.write_text(json.dumps(dict(cases=cases, static_derivatives=rows,
                           v_tail_increments=comparisons), indent=2), encoding="utf-8")
    temporary.replace(HERE/"results.json")
    print(f"{len(cases)} cases, {len(rows)} derivative rows, {len(comparisons)} paired comparisons")






