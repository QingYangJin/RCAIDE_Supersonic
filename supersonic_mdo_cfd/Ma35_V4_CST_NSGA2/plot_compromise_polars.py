"""Plot the independently rerun engineering polars and any screened Euler points."""

import csv
import json
from pathlib import Path
import re

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.font_manager import fontManager
import numpy as np


RUN = Path(__file__).parent / "runs" / "compromise-7ef1d5b1-verification-20261127"


def euler_diagnostics():
    """Record residual and force drift, and keep pressure-only polars separate."""
    records = []
    for path in sorted(RUN.glob("mesh-*/m*/result.json")):
        result = json.loads(path.read_text())
        solver = result.get("solver", "Euler")
        if solver not in {"Euler", "Incompressible Euler"} or "last_history" not in result:
            continue
        with path.with_name("history.csv").open(newline="") as stream:
            history = [{key.strip(): float(value) for key, value in row.items()}
                       for row in csv.DictReader(stream, skipinitialspace=True)]
        last = history[-1]
        tail = history[-20:]
        cl_span = float(np.ptp([row["CL"] for row in tail]))
        cd_span = float(np.ptp([row["CD"] for row in tail]))
        config = dict(line.split("=", 1) for line in path.with_name("case.cfg")
                      .read_text().splitlines() if "=" in line and not line.startswith("%"))
        residual = "rms[P]" if solver == "Incompressible Euler" else "rms[Rho]"
        start = history[:10]
        if solver == "Incompressible Euler" and result["order"] == 1 and "SOLUTION_FILENAME" in config:
            restart = path.parent / config["SOLUTION_FILENAME"].strip()
            with restart.with_name("history.csv").open(newline="") as stream:
                start = [{key.strip(): float(value) for key, value in row.items()}
                         for _, row in zip(range(10), csv.DictReader(stream, skipinitialspace=True))]
        residual_drop = max(row[residual] for row in start) - last[residual]
        stable = (result["exit_code"] == 0 and last["CD"] > 0
                  and not result["nonphysical_points"] and len(tail) == 20
                  and residual_drop >= 4
                  and cl_span <= max(1e-5, abs(last["CL"]) * 0.0025)
                  and cd_span <= max(2e-6, last["CD"] * 0.0025))
        records.append({
            "case": str(path.parent.relative_to(RUN)).replace("\\", "/"),
            "mesh": result["level"],
            "solver": solver,
            "flux": config["CONV_NUM_METHOD_FLOW"].strip(),
            "mach": result["mach"],
            "alpha_deg": result["alpha"],
            "order": result["order"],
            "iterations": result["iterations"],
            "cl": last["CL"],
            "cd_pressure": last["CD"],
            "cl_over_cd_pressure": last["CL"] / last["CD"] if last["CD"] > 0 else None,
            "cm_y": last["CMy"],
            "csf": last["CSF"],
            "residual": residual,
            "log_rms_residual": last[residual],
            "residual_drop_decades": residual_drop,
            "last_20_cl_span": cl_span,
            "last_20_cd_span": cd_span,
            "iteration_screen_pass": stable,
        })
    (RUN / "euler-diagnostics.json").write_text(
        json.dumps(records, indent=2, allow_nan=False) + "\n", encoding="ascii")
    with (RUN / "euler-diagnostics.csv").open("w", newline="", encoding="ascii") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    return records


def write_rans_diagnostics():
    records = []
    for path in sorted(RUN.glob("mesh-*/m*/result.json")):
        result = json.loads(path.read_text())
        if "RANS" not in result.get("solver", ""):
            continue
        mesh = json.loads((path.parents[1] / "mesh.json").read_text())
        last = result.get("last_history", {})
        residual = "rms[P]" if result["solver"].startswith("Incompressible") else "rms[Rho]"
        force_path = path.with_name("forces_breakdown.dat")
        drag_breakdown = None
        if force_path.exists():
            drag = re.search(r"^Total CD:\s+[-.\d]+\s+\|\s+Pressure.*?:\s+([-.\d]+)"
                             r"\s+\|\s+Friction.*?:\s+([-.\d]+)", force_path.read_text(), re.M)
            if drag:
                drag_breakdown = dict(zip(("cd_pressure", "cd_friction"), map(float, drag.groups())))
        records.append({
            "case": path.parent.relative_to(RUN).as_posix(),
            "method": result["solver"],
            "mach": result["mach"],
            "alpha_deg": result["alpha"],
            "order": result["order"],
            "tetrahedra": mesh["tetrahedra"],
            "prisms": mesh["prisms"],
            "exit_code": result["exit_code"],
            "iterations": result.get("iterations", 0),
            "nonphysical_points": result["nonphysical_points"],
            "residual": residual,
            "last_log_rms": last.get(residual),
            "last_cl": last.get("CL"),
            "last_cd": last.get("CD"),
            "last_50_cl_span": result.get("last_50_span", {}).get("CL"),
            "last_50_cd_span": result.get("last_50_span", {}).get("CD"),
            "last_drag_breakdown": drag_breakdown,
            "surface_vtk_exported": any(path.parent.glob("surface*.vt?")),
        })
    if records:
        (RUN / "rans-diagnostics.json").write_text(
            json.dumps(records, indent=2, allow_nan=False) + "\n", encoding="ascii")


def plot_euler(engineering):
    records = euler_diagnostics()
    fig, axes = plt.subplots(2, 2, figsize=(10.7, 7.1), facecolor="#fbfcfd")
    fig.subplots_adjust(left=.09, right=.965, bottom=.13, top=.80, wspace=.30, hspace=.53)
    fig.text(.07, .95, "Ma35 v4  |  SU2 Euler 对照", fontsize=19, weight="bold")
    panels = (
        (3.5, "cl", "Ma 3.5  升力", r"$C_L$"),
        (3.5, "cd_pressure", "Ma 3.5  压力阻力", r"$C_{D,p}$"),
        (3.5, "cl_over_cd_pressure", "Ma 3.5  仅按压力阻力计算的升阻比",
         r"$C_L/C_{D,p}$"),
        (.2, "cl", "Ma 0.2  升力", r"$C_L$"),
    )
    for axis, (mach, key, title, ylabel) in zip(axes.ravel(), panels):
        source = engineering["fine"]["ma_3p5" if mach == 3.5 else "ma_0p2"]
        if key != "cl":
            pressure = [r["forebody_cd_pressure"] + r["wing_cd_pressure"] for r in source]
            values = (pressure if key == "cd_pressure"
                      else [r["cl"] / drag for r, drag in zip(source, pressure)])
        else:
            values = [r["cl"] for r in source]
        axis.plot([r["alpha"] for r in source], values, "--", color="#627782",
                  linewidth=1.45, label="工程模型")
        for mesh, desc, marker, color, order in (
                ("netgen", "粗网格 · 一阶", "o", "#18745f", 1),
                ("mid", "中网格 · 一阶", "s", "#2d65a4", 1),
                ("fine", "细网格 · 一阶", "D", "#946023", 1),
                ("32k-hxt", "细化壁面 · 一阶", "p", "#8b4f35", 1),
                ("mid", "中网格 · 二阶", "^", "#8d5483", 2),
                ("netgen", "粗网格 · 高阶", "v", "#8d5483", 2),
                ("fine", "细网格 · 二阶", "<", "#8d5483", 2)):
            rows = [r for r in records if r["mach"] == mach and r["order"] == order
                    and r["solver"] == "Euler"
                    and r["mesh"] == f"mesh-remesh-vtk-{mesh}" and r[key] is not None]
            if mach == 3.5 and order == 1 and rows:
                ordered = sorted(rows, key=lambda row: row["alpha_deg"])
                axis.plot([r["alpha_deg"] for r in ordered],
                          [r[key] if r["iteration_screen_pass"] else np.nan for r in ordered],
                          color=color, alpha=.45, linewidth=.8, zorder=2)
            for index, row in enumerate(rows):
                axis.scatter(row["alpha_deg"], row[key], marker=marker, s=36,
                             edgecolor=color, facecolor=color if row["iteration_screen_pass"]
                             else "none", linewidth=.95, zorder=3,
                             label=desc if index == 0 else None)
        if mach == .2:
            fds = [r for r in records if r["solver"] == "Incompressible Euler"]
            for mesh, order, marker, label in (
                    ("netgen", 1, "P", "FDS · 粗网格一阶"),
                    ("mid", 1, "X", "FDS · 中网格一阶"),
                    ("fine", 1, "d", "FDS · 细网格一阶"),
                    ("netgen", 2, "h", "FDS · 粗网格二阶")):
                latest = {r["alpha_deg"]: r for r in sorted(fds, key=lambda r: r["case"])
                          if r["order"] == order and r["mesh"] == f"mesh-remesh-vtk-{mesh}"}
                for index, row in enumerate(latest.values()):
                    axis.scatter(row["alpha_deg"], row[key], marker=marker, s=60,
                                 edgecolor="#5e4786", facecolor=(
                                     "#5e4786" if row["iteration_screen_pass"] else "none"),
                                 zorder=4, label=label if index == 0 else None)
            if fds:
                fds_handles, fds_labels = axis.get_legend_handles_labels()
                fds_legend = [(h, l) for h, l in zip(fds_handles, fds_labels) if l.startswith("FDS")]
                axis.legend(*zip(*fds_legend), loc="upper left", frameon=False, fontsize=9)
        axis.set_title(title, loc="left", fontsize=12, weight="bold", pad=8)
        axis.set_xlabel(r"迎角 $\alpha$ (°)")
        axis.set_ylabel(ylabel)
        axis.grid(color="#dee8eb", linewidth=.8)
        axis.set_axisbelow(True)
        axis.spines[["top", "right", "left", "bottom"]].set_visible(False)
        axis.tick_params(length=0)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(.065, .917),
               ncol=4, frameon=False)
    fig.text(.09, .037, "实心点通过迭代稳定性筛查，空心点为试算。网格敏感性与黏性影响见验算记录。",
             fontsize=9, color="#536774")
    fig.savefig(RUN / "euler-diagnostics.png", dpi=180)
    plt.close(fig)


def plot_geometry(design):
    replay = Path(design["sources"]["run"]) / "replay" / design["candidate"]
    with np.load(replay / "airframe.npz") as skin:
        triangles = skin["vertices"][skin["faces"]]
    fig, axes = plt.subplots(2, 1, figsize=(10.7, 6.3), facecolor="#fbfcfd",
                             gridspec_kw={"height_ratios": [4, 1.25]})
    fig.subplots_adjust(left=.09, right=.96, bottom=.11, top=.86, hspace=.36)
    fig.text(.07, .94, "Ma35 v4  |  折中方案 7ef1d5b1 蒙皮", fontsize=19, weight="bold")
    for axis, (display, depth, title, label) in zip(
            axes, ((1, 2, "俯视", "展向 y (m)"), (2, 1, "侧视", "高度 z (m)"))):
        order = np.argsort(triangles[:, :, depth].mean(axis=1))
        points = triangles[order][:, :, [0, display]]
        patches = PolyCollection(points, facecolors="#bdcfd5", edgecolors="face",
                                 linewidths=.12)
        shades = .80 + .17 * (np.linspace(0, 1, len(order)))
        rgb = np.array([.38, .56, .62])
        patches.set_facecolors(1 - shades[:, None] * (1 - rgb))
        axis.add_collection(patches)
        axis.autoscale_view()
        axis.set_xlim(-3, 93)
        axis.set_aspect("equal", adjustable="box")
        axis.set_title(title, loc="left", fontsize=12, weight="bold")
        axis.set_ylabel(label)
        axis.set_axisbelow(True)
        axis.grid(color="#dee8eb", linewidth=.8)
        axis.spines[["top", "right", "left", "bottom"]].set_visible(False)
    axes[-1].set_xlabel("纵向 x (m)")
    fig.savefig(RUN / "candidate-geometry.png", dpi=180)
    plt.close(fig)


def main():
    engineering = json.loads((RUN / "engineering-polar.json").read_text())
    if set(engineering) != {"fine", "search"}:
        raise ValueError("Both engineering meshes are required")
    fontManager.addfont("C:/Windows/Fonts/msyh.ttc")
    muted, ink, green = "#536774", "#20343e", "#1b7762"
    plt.rcParams.update({"font.family": ["Microsoft YaHei", "DejaVu Sans"],
                         "font.size": 10.5, "text.color": ink, "axes.labelcolor": ink,
                         "xtick.color": muted, "ytick.color": muted})
    fig, axes = plt.subplots(2, 2, figsize=(10.7, 6.7), facecolor="#fbfcfd")
    fig.subplots_adjust(left=.086, right=.969, bottom=.115, top=.80, wspace=.32, hspace=.49)
    fig.text(.067, .935, "Ma35 v4  |  折中方案 7ef1d5b1 单独复算", fontsize=19, weight="bold")
    for axis, regime, key, title, label in zip(
            axes.ravel(), ("ma_3p5", "ma_3p5", "ma_3p5", "ma_0p2"), ("ld", "cl", "cd", "cl"),
            ("Ma 3.5  升阻比", "Ma 3.5  升力", "Ma 3.5  压阻与估算摩阻", "Ma 0.2  附着流升力"),
            ("$L/D$", "$C_L$", "$C_D$", "$C_L$")):
        axis.set_title(title, loc="left", fontsize=12, weight="bold", pad=8)
        axis.set_xlabel(r"迎角 $\alpha$ (°)")
        axis.set_ylabel(label)
        axis.grid(color="#dee8eb", linewidth=.8)
        axis.set_axisbelow(True)
        axis.spines[["top", "right", "left", "bottom"]].set_visible(False)
        axis.tick_params(length=0)
        for name, desc, color, style, marker in (
                ("search", "搜索离散", muted, "--", None),
                ("fine", "精细离散", green, "-", "o")):
            rows = engineering[name][regime]
            axis.plot([r["alpha"] for r in rows], [r[key] for r in rows],
                      linestyle=style, marker=marker, markersize=3, linewidth=1.55,
                      color=color, label=desc)
        rows = engineering["fine"][regime]
        mark = max(rows, key=lambda row: row["ld"]) if key == "ld" else next(
            row for row in rows if row["alpha"] == (2 if regime == "ma_3p5" else 6))
        axis.scatter(mark["alpha"], mark[key], color=green, s=29, zorder=4)
        if key == "ld":
            axis.annotate(f"{mark[key]:.3f} @ {mark['alpha']}°", (mark["alpha"], mark[key]),
                          xytext=(-18, -17), textcoords="offset points", color=green,
                          ha="center", fontsize=9)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(.063, .903), ncol=2, frameon=False)
    fig.text(.086, .028, "Ma 3.5：VORLAX + 激波膨胀 + 估算摩阻。Ma 0.2：RCAIDE 联合 VLM。",
             fontsize=9, color=muted)
    fig.savefig(RUN / "engineering-polars.png", dpi=180)
    plt.close(fig)
    if list(RUN.glob("mesh-remesh-vtk-*/m*/result.json")):
        plot_euler(engineering)
        write_rans_diagnostics()
    plot_geometry(json.loads((RUN / "design.json").read_text()))


if __name__ == "__main__":
    main()
