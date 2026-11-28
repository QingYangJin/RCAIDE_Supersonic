
"""M4 figures: budget curves, paired task-level deltas and the lattice audit.

Every figure is drawn from the frozen analysis files (data/<stage>/analysis.json and
data/m4/stats.json); nothing is recomputed from raw records here except the task-level
means, which use the same helpers as m4_stats.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

from research.concorde_metaopt.dreal006 import common, m4_stats

STAGE_TITLES = {
    "s3": "S3 dev set (4 val tasks x 16 repeats)",
    "s4": "S4 sealed test (12 test tasks x 10 repeats)",
    "s5": "S5 DE/PSO extension (4 test tasks x 12 repeats)",
}
ARM_COLOURS = {
    "SOBOL_BO": "#444444",
    "SOBOL_INIT": "#444444",
    "COND_SUPERVISED_KSHOT_BO": "#1f77b4",
    "COND_FOMAML_KSHOT_BO": "#d62728",
    "DE|SOBOL_INIT": "#444444",
    "DE|COND_SUPERVISED_INIT": "#1f77b4",
    "DE|COND_FOMAML_INIT": "#d62728",
    "PSO|SOBOL_INIT": "#888888",
    "PSO|COND_SUPERVISED_INIT": "#17becf",
    "PSO|COND_FOMAML_INIT": "#ff7f0e",
}


def _task_means(stage, payload):
    """{(task, arm): {mark: mean rel improvement}} with repeats averaged inside a task."""
    marks = m4_stats.STAGES[stage]["marks"]
    buckets = {}
    for row in payload["per_trial"]:
        arm = m4_stats._arm_of(stage, row)
        key = (row["task_id"], arm)
        entry = buckets.setdefault(key, {mark: [] for mark in marks})
        for mark in marks:
            value = m4_stats._mark_value(row, mark)
            if value is not None:
                entry[mark].append(value)
    return {key: {mark: statistics.fmean(vals) for mark, vals in per_mark.items() if vals}
            for key, per_mark in buckets.items()}


def _ci(values):
    if len(values) < 2:
        return None
    return m4_stats._bootstrap_ci(values, level=0.95)


def figure_budget_curves(stages, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    usable = [stage for stage in ("s3", "s4", "s5") if stage in stages]
    fig, axes = plt.subplots(1, len(usable), figsize=(5.2 * len(usable), 4.0), sharey=True)
    if len(usable) == 1:
        axes = [axes]
    for axis, stage in zip(axes, usable):
        payload = stages[stage]
        means = _task_means(stage, payload)
        marks = m4_stats.STAGES[stage]["marks"]
        arms = sorted({arm for (_task, arm) in means})
        for arm in arms:
            xs, ys, los, his = [], [], [], []
            for mark in marks:
                values = [per_mark[mark] for (_task, a), per_mark in means.items()
                          if a == arm and mark in per_mark]
                if not values:
                    continue
                xs.append(mark)
                ys.append(statistics.fmean(values))
                ci = _ci(values)
                if ci:
                    los.append(ci[0])
                    his.append(ci[1])
            if not xs:
                continue
            colour = ARM_COLOURS.get(arm, "#7f7f7f")
            axis.plot(xs, ys, marker="o", markersize=3.5, linewidth=1.4, color=colour, label=arm)
            if los:
                axis.fill_between(xs, los, his, color=colour, alpha=0.12, linewidth=0)
        axis.set_xscale("log")
        axis.set_title(STAGE_TITLES.get(stage, stage), fontsize=9)
        axis.set_xlabel("charged evaluations per trial")
        axis.grid(alpha=0.25, linewidth=0.5)
    axes[0].set_ylabel("best relative improvement over task baseline (task mean, 95% bootstrap CI)")
    axes[0].legend(fontsize=6.5, loc="lower right", frameon=False)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def figure_paired_deltas(stages, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = []
    for stage in ("s4", "s5"):
        if stage not in stages:
            continue
        for comp in stages[stage]["comparisons"]:
            if comp["mark"] != m4_stats.STAGES[stage]["marks"][-1]:
                continue
            rows.append((stage, comp))
    if not rows:
        return
    fig, axis = plt.subplots(figsize=(7.4, 0.34 * len(rows) + 1.6))
    for index, (stage, comp) in enumerate(rows):
        mean = comp["mean_delta"]
        ci = comp["ci95"] or [mean, mean]
        colour = ARM_COLOURS.get(comp["arm"], "#7f7f7f")
        axis.plot([ci[0], ci[1]], [index, index], color=colour, linewidth=2.2, solid_capstyle="round")
        axis.plot([mean], [index], marker="o", color=colour, markersize=6)
        axis.annotate("%+.3f" % mean, (max(ci[1], mean) + 0.006, index), fontsize=7,
                      va="center", color=colour)
    axis.axvline(0.0, color="black", linewidth=0.8)
    axis.set_yticks(range(len(rows)))
    axis.set_yticklabels(["%s %s" % (stage.upper(), comp["arm"]) for stage, comp in rows], fontsize=7)
    axis.invert_yaxis()
    axis.set_xlabel("task-level mean delta of best relative improvement at the final budget (95% CI)")
    axis.grid(axis="x", alpha=0.25, linewidth=0.5)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def figure_lattice(stats, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    s6 = stats.get("s6_lattice_audit")
    if not s6:
        return
    per_design = s6["per_design"]
    errors = [100.0 * entry["rel_error"] for entry in per_design if entry["rel_error"] is not None]
    fig, (left, right) = plt.subplots(1, 2, figsize=(9.0, 3.6))
    left.hist(errors, bins=28, color="#4c72b0", alpha=0.85)
    left.axvline(statistics.median(errors), color="#c44e52", linewidth=1.2,
                 label="median %.2f%%" % statistics.median(errors))
    left.set_xlabel("relative CDi difference, 45x25 vs 20x10 (%)")
    left.set_ylabel("designs")
    left.set_title("Lattice sensitivity (%d valid designs, all candidates and losers)" % len(errors),
                   fontsize=9)
    left.legend(fontsize=7, frameon=False)
    left.grid(alpha=0.2, linewidth=0.5)

    tasks = s6["per_task"]
    xs = range(len(tasks))
    left_vals = [100.0 * (t["median_rel_error"] or 0.0) for t in tasks]
    max_vals = [100.0 * (t["max_rel_error"] or 0.0) for t in tasks]
    right.bar(xs, max_vals, color="#dddddd", label="max")
    right.bar(xs, left_vals, color="#55a868", label="median")
    right.set_xticks(list(xs))
    right.set_xticklabels([t["task_id"].replace("DREAL006-TEST-", "") for t in tasks],
                          rotation=60, fontsize=6)
    right.set_ylabel("relative CDi difference (%)")
    right.set_title("Per-task lattice sensitivity; argmin changed in %d/%d tasks"
                    % (len(s6["rank_changes"]), len(tasks)), fontsize=9)
    right.legend(fontsize=7, frameon=False)
    right.grid(axis="y", alpha=0.2, linewidth=0.5)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description="M4 figures")
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args(argv)
    common.apply_phase("s1")
    stats_path = common.RUN_DIR / "data" / "m4" / "stats.json"
    if not stats_path.exists():
        raise SystemExit("run m4_stats first: %s" % stats_path)
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    m4_stats._FACTORS.clear()
    m4_stats._FACTORS.update(m4_stats._reference_factors())
    stages = {stage: m4_stats._load(stage) for stage in ("s3", "s4", "s5")}
    stages = {stage: payload for stage, payload in stages.items() if payload}

    out_dir = pathlib.Path(args.out_dir) if args.out_dir else (common.RUN_DIR / "data" / "m4" / "figures")
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = {
        "budget_curves.png": lambda path: figure_budget_curves(stages, path),
        "paired_deltas.png": lambda path: figure_paired_deltas(stats["stages"], path),
        "lattice_audit.png": lambda path: figure_lattice(stats, path),
    }
    written = {}
    for name, draw in targets.items():
        path = out_dir / name
        draw(path)
        if path.exists():
            written[name] = {"path": str(path), "bytes": path.stat().st_size,
                             "sha256": common.sha256_file(path)}
            print("wrote %s (%d bytes)" % (path, path.stat().st_size))
    common.atomic_write_json(out_dir / "figures_manifest.json", {
        "schema": "dreal006.m4_figures.v1",
        "created_utc": common.utc_now(),
        "stats_sha256": common.sha256_file(stats_path),
        "figures": written,
        "notes": [
            "budget_curves: task mean with 95% bootstrap CI over tasks, repeats averaged inside a task",
            "paired_deltas: arm minus that stage's own Sobol reference at the final budget",
            "lattice_audit: all audited designs including losers, random and boundary samples",
        ],
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

