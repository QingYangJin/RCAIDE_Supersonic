"""Combine the matching zero-sideslip Euler runs and plot the sampled L/D."""
import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
import matplotlib.pyplot as plt
import numpy as np

HERE = Path(__file__).resolve().parent
REFERENCE_AREA = 1200
CRUISE = HERE / "hllc/enlarged/with-v-tail/coarse"
ADDITIONAL = HERE / "stability-recalculation/with-v-tail/coarse"


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def settings(path):
    return [line.strip() for line in path.read_text().splitlines()
            if not line.startswith("AOA=")]


def extra_point(folder, reference_config):
    if settings(folder / "case.cfg") != reference_config:
        raise ValueError(f"Different settings in {folder}")
    if read_json(folder / "exit.json")["exit_code"] != 0:
        raise ValueError(f"Run did not complete in {folder}")
    condition = read_json(folder / "condition.json")
    with (folder / "history.csv").open(newline="") as stream:
        reader = csv.reader(stream, skipinitialspace=True)
        columns = [name.strip() for name in next(reader)]
        rows = [dict(zip(columns, row)) for row in reader]
    scale = condition["reference"]["area"] / REFERENCE_AREA
    residual_drop = float(rows[0]["rms[Rho]"]) - float(rows[-1]["rms[Rho]"])
    samples = [[float(row[name]) for row in rows[-30:]] for name in ("CL", "CD")]
    if len(rows) != condition["requested_iterations"] or residual_drop < 2 or any(
            max(s) - min(s) > 3e-4 for s in samples):
        raise ValueError(f"Force history did not stabilize in {folder}")
    cl, cd = (mean(s) * scale for s in samples)
    return float(condition["alpha"]), cl, cd


def main():
    with (HERE / "hllc/cruise_comparison.csv").open(newline="") as stream:
        main_rows = [row for row in csv.DictReader(stream) if row["geometry"] == "enlarged"]
    points = [tuple(float(row[name]) for name in ("alpha_deg", "cl", "cd_pressure"))
              for row in main_rows]
    reference = CRUISE / "C-a+4.600-b+0.000-o1"
    if sha(CRUISE / "fluid.su2") != sha(ADDITIONAL / "fluid.su2"):
        raise ValueError("The cruise and additional runs use different meshes")
    for folder in sorted(ADDITIONAL.glob("C-a*-b+0.000-o1")):
        points.append(extra_point(folder, settings(reference / "case.cfg")))
    a, cl, cd = np.array(sorted(points)).T
    ld = cl / cd
    iw = int(ld.argmax())
    q = read_json(reference / "condition.json")["dynamic_pressure"]
    masses = np.array([351238, 366238])
    required = masses * 9.80665 / (q * REFERENCE_AREA)
    alo = np.interp(required, cl, a)
    ldlo = required / np.interp(required, cl, cd)
    with (HERE / "cruise_ld_curve.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("alpha_deg", "cl", "cd_pressure", "lift_drag_pressure_only"))
        writer.writerows(zip(a, cl, cd, ld))
    font = Path("C:/Windows/Fonts/msyh.ttc")
    font_manager.fontManager.addfont(font)
    plt.rcParams.update({"font.family": font_manager.FontProperties(fname=font).get_name(),
                         "axes.unicode_minus": False, "svg.fonttype": "none"})
    fig, ax = plt.subplots(figsize=(8.1, 4.9), layout="constrained")
    ax.plot(a, ld, color="#235987", lw=1.8, marker="o", ms=5.5, label="CFD 算点")
    ax.scatter(alo, ldlo, marker="D", facecolor="white", edgecolor="#bd4c2e",
               linewidth=1.55, s=53, zorder=3, label="等升力插值点")
    ax.annotate(f"已算最高点  {a[iw]:.2f}° / {ld[iw]:.2f}",
                (a[iw], ld[iw]), xytext=(5.07, 7.5),
                arrowprops={"arrowstyle": "-", "color": "#626f7c"})
    for i, (mass, angle, ratio) in enumerate(zip(masses, alo, ldlo)):
        ax.annotate(f"{mass / 1000:.2f} t", (angle, ratio), xytext=((-10, -24), (12, 13))[i],
                    textcoords="offset points", ha="center", va="center", fontsize=9,
                    color="#963b28")
    ax.set(xlim=(4.32, 9.64), ylim=(4.9, 7.72),
           xlabel="迎角 α（°）", ylabel="升阻比（仅计压阻）")
    ax.set_title("新版 CST 巡航升阻比\nMa 3.50  ·  26 km  ·  零侧滑", loc="left", pad=10)
    ax.grid(alpha=.23)
    ax.legend(loc="upper right", frameon=False)
    fig.savefig(HERE / "cruise_ld_curve.png", dpi=175)
    fig.savefig(HERE / "cruise_ld_curve.svg")
    print(f"maximum sampled: alpha={a[iw]:.6f}, CL={cl[iw]:.9f}, CDp={cd[iw]:.9f}, L/Dp={ld[iw]:.9f}")
    print("equal lift: mass, alpha, CL, CDp, L/Dp")
    for row in zip(masses, alo, required, np.interp(required, cl, cd), ldlo):
        print(*row)


if __name__ == "__main__":
    main()
