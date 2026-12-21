"""Assemble the verified Ma25 lift-slope comparison from the raw solver records."""
import csv
import math
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ANGLES = (2, 3, 4)
SREF = 1231.0
DT = math.radians(2)


def read(path):
    return list(csv.DictReader(path.open(newline="", encoding="utf-8-sig")))


def result(method, case, cl, source, area=SREF, cl0=""):
    assert len(cl) == 3
    slope = (cl[-1] - cl[0]) / DT
    return dict(method=method, case=case, reference_area_m2=area, cl0=cl0,
                cl2=cl[0], cl3=cl[1], cl4=cl[2], slope_per_rad=slope,
                slope_per_deg=(cl[-1]-cl[0])/2, source=source)


def select_angle(rows, angle_column, coefficient):
    return [next(float(r[coefficient]) for r in rows if float(r[angle_column]) == a)
            for a in ANGLES]


def main():
    output = []
    for r in read(HERE / "linear-surface-results.csv"):
        if r["target_dx_m"] not in {"", "0.2"}:
            continue
        area = r["reference_area_m2"] if r["case"].startswith("Ma25") else "benchmark area"
        output.append(result(r["method"], r["case"], [float(r[f"cl{a}"]) for a in ANGLES],
                             "linear-surface-results.csv", area, r["cl0"]))
    for level in ("fine", "search"):
        src = f"../ma25-1p5pct-angle-sweep-20261129/{level}/polar.csv"
        rows = read(HERE / src)
        for col, method in (("wing_cl", "VORLAX"), ("forebody_cl", "shock-expansion"),
                            ("cl", "VORLAX + shock-expansion")):
            output.append(result(method, level, select_angle(rows, "alpha", col), src))
    src = "../ma25-wing-body-joint-20261129/polar-and-lift-balance.csv"
    rows = read(HERE / src)
    for variant in ("baseline", "modified"):
        sample = [r for r in rows if (r["variant"], r["level"], r["order"], r["flux"])
                  == (variant, "half-param-fine", "1", "HLLC")]
        assert len(sample) == 3
        assert all(int(r["nonphysical_points"]) == 0 and float(r["log_rms_density"]) < -7
                   for r in sample)
        output.append(result("SU2 Euler", variant + " fine",
                             select_angle(sample, "alpha_deg", "Cl"), src,
                             cl0=0.004207136703 if variant == "baseline" else ""))
    for grid in (3, 4, 5):
        src = f"ames-wingbody-coupled-{grid}/wingbody.out"
        text = (HERE / src).read_text(errors="replace")
        records = re.findall(r"Lift coeff[.]+([ \d.\-]+)", text)
        polar = [list(map(float, line.split())) for line in records]
        assert len(polar) == 4 and all(len(r) == 4 for r in polar)
        output.append(result("NASA Ames WingBody", f"circular body surrogate grid {grid}",
                             [r[3] for r in polar[1:]], src, cl0=polar[0][3]))
    middle = []
    for alpha in ANGLES:
        source = HERE / f"euler-baseline-half-param-{alpha}"
        rows = [{k.strip().strip('"'): v for k, v in r.items()} for r in read(source/"history.csv")]
        assert float(rows[-1]["rms[Rho]"]) < -7
        assert "Exit Success" in (source/"solver.log").read_text(errors="ignore")
        middle.append(float(rows[-1]["CL"]))
    output.append(result("SU2 Euler", "baseline middle", middle, "euler-baseline-half-param-*/history.csv"))
    src = "../ma25-wing-body-joint-20261129/pressure-by-region-diagnostic.csv"
    rows = [r for r in read(HERE / src) if
            (r["variant"], r["level"], r["order"], r["flux"])
            == ("baseline", "half-param-fine", "1", "HLLC")]
    parts = []
    for region in sorted({r["region"] for r in rows}):
        load = select_angle([r for r in rows if r["region"] == region], "alpha_deg", "Cl")
        parts.append(result("SU2 Euler component", region, load, src))
    fine = next(row for row in output if row["case"] == "baseline fine")
    for a in ANGLES:
        assert math.isclose(sum(p[f"cl{a}"] for p in parts), fine[f"cl{a}"], abs_tol=1e-8)
    output.extend(parts)
    with (HERE / "lift-slope-comparison.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(output[0]))
        writer.writeheader()
        writer.writerows(output)
    for r in output:
        print(r["method"], r["case"], f'{r["slope_per_rad"]:.6f}')


if __name__ == "__main__":
    main()

