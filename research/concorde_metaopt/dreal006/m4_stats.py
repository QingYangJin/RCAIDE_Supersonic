
"""M4 statistics: task-level paired comparisons, cost accounting and lattice audit roll-up.

The statistical unit is the task, never the seed.  Repeats inside a task (model seed x
optimisation seed) are averaged first; the task-level paired difference is then tested
with a bootstrap CI over tasks and a two-sided sign test.  Raw p-values are reported next
to Holm-adjusted ones for the whole (stage, arm, mark) family.

Core causal comparison: COND_FOMAML_KSHOT_BO - COND_SUPERVISED_KSHOT_BO.
Engineering comparison: each learning arm against its own stage's Sobol baseline.
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import random
import statistics
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

from research.concorde_metaopt.dreal006 import common

SCHEMA = "dreal006.m4_stats.v1"
BOOTSTRAP = 5000
BOOTSTRAP_SEED = 20261128
FOMAML = "COND_FOMAML_KSHOT_BO"
SUPERVISED = "COND_SUPERVISED_KSHOT_BO"

STAGES = {
    "s3": {"marks": [5, 8, 11, 16, 32, 48, 64], "reference": {"default": "SOBOL_BO"},
           "split": "val", "role": "dev"},
    "s4": {"marks": [8, 16, 32, 64, 128, 192], "reference": {"default": "SOBOL_BO"},
           "split": "test", "role": "formal BO"},
    "s5": {"marks": [17, 32, 64, 96, 128], "reference": {"default": "SOBOL_INIT"},
           "split": "test", "role": "formal DE/PSO", "backend_split": True},
}

EXTREME_MACH = 0.05
EXTREME_LIFT = 0.12


def _load(stage):
    path = common.RUN_DIR / "data" / stage / "analysis.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _arm_of(stage, row):
    if STAGES[stage].get("backend_split"):
        return "%s|%s" % (row["backend"], row["method"]) if "method" in row else row["arm"]
    return row["arm"]


def _task_meta(family):
    out = {}
    for task in family.get("tasks", []):
        task_id = task["task_id"]
        out[task_id] = {
            "mach": float(task["mach"]),
            "lift_fraction": float(task.get("lift_fraction_of_base", 1.0)),
            "split": task.get("split"),
        }
    return out


def _stratum(meta):
    """In-domain vs extrapolation, from the frozen train band (Mach 1.65-2.35,
    lift fraction 0.86/1.00/1.14)."""
    if meta["mach"] < 1.65 or meta["mach"] > 2.35:
        return "extrapolation"
    if abs(meta["lift_fraction"] - 1.0) > EXTREME_LIFT:
        return "extrapolation"
    return "in_domain"


_FACTORS: dict[str, float] = {}


def _reference_factors():
    """j_ref / true-baseline CDi per task, for re-referencing S3-S5 to the frozen baseline.

    S1/S2 labels used the all-lower-bound corner as j_ref (design_bank.py built the
    "anchor-baseline" from np.zeros(5)).  Stage rewards are 1 - CDi/j_ref, so the change
    of reference is the affine map r_base = f * r_corner + (1 - f), f = j_ref / CDi_base.
    """
    path = common.RUN_DIR / "data" / "m4" / "baseline_reference.json"
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    base = {task: float(entry["cdi"]) for task, entry in payload.get("per_task", {}).items()
            if entry.get("cdi")}
    factors = {}
    for stage in ("s1", "s2"):
        manifest = common.RUN_DIR / "data" / stage / "labels_manifest.json"
        if not manifest.exists():
            continue
        labels = json.loads(manifest.read_text(encoding="utf-8"))
        for task, entry in labels.get("per_task", {}).items():
            j_ref = entry.get("j_ref")
            if j_ref and task in base:
                factors[task] = float(j_ref) / base[task]
    return factors


def _mark_value(row, mark):
    entry = (row.get("best_at") or {}).get(str(mark))
    if not entry:
        return None
    value = entry.get("rel_improvement")
    if value is None:
        return None
    value = float(value)
    factor = _FACTORS.get(row.get("task_id"))
    if factor is None:
        return value
    return factor * value + (1.0 - factor)


def _bootstrap_ci(values, level=0.95):
    if len(values) < 2:
        return None
    rng = random.Random(BOOTSTRAP_SEED)
    n = len(values)
    means = []
    for _ in range(BOOTSTRAP):
        means.append(statistics.fmean(values[rng.randrange(n)] for _ in range(n)))
    means.sort()
    lo = means[int(round((1.0 - level) / 2.0 * (len(means) - 1)))]
    hi = means[int(round((1.0 + level) / 2.0 * (len(means) - 1)))]
    return [lo, hi]


def _sign_test(wins, losses):
    n = wins + losses
    if n == 0:
        return None
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2.0 * tail)


def _holm(pvalues):
    """Holm step-down adjustment; returns adjusted values in the input order."""
    indexed = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    adjusted = [1.0] * len(pvalues)
    running = 0.0
    m = len(pvalues)
    for rank, index in enumerate(indexed):
        value = (m - rank) * pvalues[index]
        running = max(running, value)
        adjusted[index] = min(1.0, running)
    return adjusted



def _ref_arm(stage, arm, reference):
    """S5 compares inside a backend: DE|x against DE|SOBOL_INIT, PSO|x against PSO|SOBOL_INIT."""
    if STAGES[stage].get("backend_split") and "|" in arm:
        return "%s|%s" % (arm.split("|")[0], reference)
    return reference


def _stage_block(stage, payload, family, meta):
    trial_rows = payload["per_trial"]
    marks = STAGES[stage]["marks"]
    arms = sorted({_arm_of(stage, row) for row in trial_rows})
    reference = STAGES[stage]["reference"]["default"]

    # Per (task, arm) mean over repeats; the task is the statistical unit.
    per_task_arm = {}
    trials_per_task_arm = {}
    for row in trial_rows:
        arm = _arm_of(stage, row)
        key = (row["task_id"], arm)
        trials_per_task_arm[key] = trials_per_task_arm.get(key, 0) + 1
        bucket = per_task_arm.setdefault(key, {mark: [] for mark in marks})
        for mark in marks:
            value = _mark_value(row, mark)
            if value is not None:
                bucket[mark].append(value)

    comparisons = []
    for arm in arms:
        reference_arm = _ref_arm(stage, arm, reference)
        if arm == reference_arm:
            continue
        for mark in marks:
            deltas = []
            wins = losses = ties = 0
            tasks = sorted({task_id for (task_id, a) in per_task_arm if a == reference_arm})
            for task_id in tasks:
                ref_values = per_task_arm.get((task_id, reference_arm), {}).get(mark) or []
                arm_values = per_task_arm.get((task_id, arm), {}).get(mark) or []
                if not ref_values or not arm_values:
                    continue
                delta = statistics.fmean(arm_values) - statistics.fmean(ref_values)
                deltas.append(delta)
                if delta > 1e-12:
                    wins += 1
                elif delta < -1e-12:
                    losses += 1
                else:
                    ties += 1
            if not deltas:
                continue
            comparisons.append({
                "stage": stage,
                "arm": arm,
                "reference": reference_arm,
                "mark": mark,
                "metric": "best rel improvement (arm - reference)",
                "n_tasks": len(deltas),
                "mean_delta": statistics.fmean(deltas),
                "sd_delta": statistics.stdev(deltas) if len(deltas) > 1 else 0.0,
                "ci95": _bootstrap_ci(deltas),
                "wins": wins,
                "losses": losses,
                "ties": ties,
                "sign_test_p": _sign_test(wins, losses),
                "negative_transfer_tasks": [task_id for task_id, delta in
                                            zip(tasks, deltas) if delta < -0.02],
            })

    # Causal comparison reported separately from the engineering one.
    causal = []
    pairs = []
    if FOMAML in arms and SUPERVISED in arms:
        pairs.append((FOMAML, SUPERVISED, "FOMAML - SUPERVISED"))
    if STAGES[stage].get("backend_split"):
        for backend in ("DE", "PSO"):
            a_arm = "%s|COND_FOMAML_INIT" % backend
            b_arm = "%s|COND_SUPERVISED_INIT" % backend
            if a_arm in arms and b_arm in arms:
                pairs.append((a_arm, b_arm, "%s: FOMAML - SUPERVISED" % backend))
    for a_arm, b_arm, pair_label in pairs:
        for mark in marks:
            deltas = []
            tasks = sorted({task_id for (task_id, a) in per_task_arm if a == b_arm})
            for task_id in tasks:
                a_vals = per_task_arm.get((task_id, a_arm), {}).get(mark) or []
                b_vals = per_task_arm.get((task_id, b_arm), {}).get(mark) or []
                if a_vals and b_vals:
                    deltas.append(statistics.fmean(a_vals) - statistics.fmean(b_vals))
            if deltas:
                causal.append({
                    "comparison": pair_label,
                    "arm": a_arm,
                    "reference": b_arm,
                    "mark": mark,
                    "n_tasks": len(deltas),
                    "mean_delta": statistics.fmean(deltas),
                    "sd_delta": statistics.stdev(deltas) if len(deltas) > 1 else 0.0,
                    "ci95": _bootstrap_ci(deltas),
                    "wins": sum(1 for d in deltas if d > 1e-12),
                    "losses": sum(1 for d in deltas if d < -1e-12),
                    "sign_test_p": _sign_test(sum(1 for d in deltas if d > 1e-12),
                                              sum(1 for d in deltas if d < -1e-12)),
                })

    # Strata: in-domain vs extrapolation, at the last mark.
    strata = {}
    last = marks[-1]
    for arm in arms:
        for stratum in ("in_domain", "extrapolation"):
            values = []
            for row in trial_rows:
                if _arm_of(stage, row) != arm:
                    continue
                task_meta = meta.get(row["task_id"])
                if not task_meta or _stratum(task_meta) != stratum:
                    continue
                value = _mark_value(row, last)
                if value is not None:
                    values.append(value)
            if values:
                strata.setdefault(arm, {})[stratum] = {
                    "n_trials": len(values),
                    "mean": statistics.fmean(values),
                    "median": statistics.median(values),
                }

    by_status = payload.get("by_status", {})
    total = sum(by_status.values()) or 1
    return {
        "stage": stage,
        "role": STAGES[stage]["role"],
        "split": STAGES[stage]["split"],
        "marks": marks,
        "arms": arms,
        "repeats_per_task_arm": sorted({v for v in trials_per_task_arm.values()}),
        "comparisons": comparisons,
        "causal_fomaml_minus_supervised": causal,
        "strata_at_final_mark": strata,
        "feasibility": {
            "by_status": by_status,
            "valid_fraction": by_status.get("VALID", 0) / total,
            "failure_fraction": (by_status.get("ERROR", 0) + by_status.get("NON_PHYSICAL_CDI", 0)) / total,
        },
        "counters": payload.get("counters", {}),
        "protocol": payload.get("protocol", {}),
        "pre_protocol_smoke_charged": payload.get("pre_protocol_smoke_charged", 0),
    }


def _budget_block(stages, s6, ledger_totals):
    """Whole-campaign charged accounting, including audits and pre-protocol smokes."""
    s6_charged = 0
    if ledger_totals.get("s6"):
        s6_charged = int(ledger_totals["s6"].get("evaluation_attempts_charged", 0))
    elif s6:
        s6_charged = int((s6.get("counters") or {}).get("evaluation_attempts_charged", 0))

    rebaseline = {"charged": 0, "inner_solves": 0, "tasks_measured": 0, "tasks_reused": 0}
    path = common.RUN_DIR / "data" / "m4" / "baseline_reference.json"
    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        counts = payload.get("counts") or {}
        rebaseline = {
            "charged": sum(int(e.get("charged") or 0) for e in payload.get("per_task", {}).values()),
            "inner_solves": int(counts.get("inner_solves_now") or 0),
            "tasks_measured": int(counts.get("measured_now") or 0),
            "tasks_reused": int(counts.get("reused_from_s6") or 0),
        }

    smoke = {"s4_pre_protocol": 0, "s5_reused_inside_cap": 0}
    s4 = stages.get("s4") or {}
    smoke["s4_pre_protocol"] = int((s4.get("pre_protocol_smoke_charged") or 0))
    s5_path = common.META_DIR / "s5_smoke_spend.json"
    if s5_path.exists():
        smoke["s5_reused_inside_cap"] = int(
            json.loads(s5_path.read_text(encoding="utf-8")).get("pre_run_smoke_charged") or 0)

    # stages only carries s3-s5 (the analysis files that exist); s1/s2 live in their ledgers
    stage_charged = sum(int((ledger_totals.get(stage) or {}).get("evaluation_attempts_charged", 0))
                        for stage in ("s1", "s2", "s3", "s4", "s5"))
    if stage_charged == 0:
        stage_charged = sum(int(b["counters"].get("evaluation_attempts_charged", 0))
                            for b in stages.values())
    total = stage_charged + s6_charged + rebaseline["charged"] + smoke["s4_pre_protocol"]
    contract = 100000
    return {
        "stage_charged": stage_charged,
        "s6_audit_charged": s6_charged,
        "rebaseline_charged": rebaseline["charged"],
        "rebaseline": rebaseline,
        "pre_protocol_smoke": smoke,
        "total_charged": total,
        "contract_budget": contract,
        "remaining": contract - total,
        "note": ("s5 pre-run smoke reuses frozen trial ids and is already inside the 9,216 S5 cap; "
                 "the S4 246-evaluation protocol smoke was charged before the stage ledger opened"),
    }


def run(argv=None):
    parser = argparse.ArgumentParser(description="M4 task-level statistics")
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args(argv)

    from research.concorde_metaopt.dreal006 import s6_audit  # noqa: F401  (phase constants)

    family = common.load_task_family()
    meta = _task_meta(family)

    common.apply_phase("s1")  # base paths; per-stage files are loaded by name
    _FACTORS.clear()
    _FACTORS.update(_reference_factors())

    s6_path_pre = common.RUN_DIR / "data" / "s6" / "analysis.json"
    s6_pre = json.loads(s6_path_pre.read_text(encoding="utf-8")) if s6_path_pre.exists() else None
    factor_check = []
    if s6_pre:
        for task in s6_pre.get("per_task", []):
            factor = _FACTORS.get(task["task_id"])
            ratio = task.get("corner_bias_ratio")
            if factor is not None and ratio is not None:
                factor_check.append({"task_id": task["task_id"],
                                     "factor_from_manifests": factor,
                                     "corner_ratio_from_s6": ratio,
                                     "abs_diff": abs(factor - ratio)})
    stages = {}
    for stage in STAGES:
        payload = _load(stage)
        if payload is None:
            print("skip %s: no analysis.json" % stage)
            continue
        stages[stage] = _stage_block(stage, payload, family, meta)

    flat = []
    for stage, block in stages.items():
        for comp in block["comparisons"]:
            flat.append((stage, comp))
    adjusted = _holm([max(comp["sign_test_p"] or 1.0, 1e-12) for _stage, comp in flat])
    for (_stage, comp), value in zip(flat, adjusted):
        comp["sign_test_p_holm"] = value

    total_charged = sum(block["counters"].get("evaluation_attempts_charged", 0)
                        for block in stages.values())
    total_inner = sum(block["counters"].get("vlm_inner_solves_actual", 0)
                      for block in stages.values())

    s6_path = common.RUN_DIR / "data" / "s6" / "analysis.json"
    s6 = json.loads(s6_path.read_text(encoding="utf-8")) if s6_path.exists() else None

    ledger_totals = {}
    for stage in ("s1", "s2", "s3", "s4", "s5", "s6"):
        candidates = [common.META_DIR / ("%s_ledger.json" % stage),
                      common.RUN_DIR / "data" / stage / "ledger.json"]
        for path in candidates:
            if path.exists():
                try:
                    ledger_totals[stage] = json.loads(path.read_text(encoding="utf-8")).get("counters")
                except json.JSONDecodeError:
                    pass
                break

    payload = {
        "schema": SCHEMA,
        "created_utc": common.utc_now(),
        "statistical_unit": "task (repeats averaged inside a task first)",
        "family": {
            "stages": list(stages),
            "holm_family_size": len(flat),
            "bootstrap_resamples": BOOTSTRAP,
            "bootstrap_seed": BOOTSTRAP_SEED,
            "alpha": 0.05,
            "strata_rule": "extrapolation if Mach outside [1.65, 2.35] or |lift_fraction-1| > 0.12",
        },
        "reference_correction": {
            "rule": ("stage rewards are 1 - CDi/j_ref with j_ref = the all-lower-bound corner; "
                     "all reported means are re-referenced to 1 - CDi/CDi_baseline via "
                     "r_base = f * r_corner + (1 - f), f = j_ref / CDi_baseline"),
            "why": "design_bank.py used np.zeros(5) for the anchor-baseline unit vector",
            "factors": dict(sorted(_FACTORS.items())),
            "n_tasks": len(_FACTORS),
            "factor_min": min(_FACTORS.values()) if _FACTORS else None,
            "factor_median": statistics.median(_FACTORS.values()) if _FACTORS else None,
            "factor_max": max(_FACTORS.values()) if _FACTORS else None,
            "consistency_check_vs_s6": {
                "n": len(factor_check),
                "max_abs_diff": max((c["abs_diff"] for c in factor_check), default=None),
                "rows": factor_check,
            },
            "invariants": [
                "per-task paired deltas scale by f > 0, so win/loss counts and signs are unchanged",
                "only task-averaged means and CI bounds move",
            ],
        },
        "stages": stages,
        "s6_lattice_audit": s6,
        "cost": dict(
            evaluation_attempts_charged_stage_analysis=total_charged,
            vlm_inner_solves_actual_stage_analysis=total_inner,
            ledger_counters=ledger_totals,
            **_budget_block(stages, s6, ledger_totals),
        ),
    }
    out_dir = pathlib.Path(args.out_dir) if args.out_dir else (common.RUN_DIR / "data" / "m4")
    out_dir.mkdir(parents=True, exist_ok=True)
    common.atomic_write_json(out_dir / "stats.json", payload)
    (out_dir / "m4_report.md").write_text(_render(payload), encoding="utf-8")
    print(json.dumps({
        "stats": str(out_dir / "stats.json"),
        "report": str(out_dir / "m4_report.md"),
        "stages": list(stages),
        "holm_family_size": len(flat),
    }, indent=1, sort_keys=True))
    return 0



def _render(payload):
    def fmt(value, pattern="%+.3f"):
        return "n/a" if value is None else pattern % value

    def pct(value):
        return "n/a" if value is None else "%.2f%%" % (100.0 * value)

    lines = ["# M4 statistics: task-level paired results and cost", ""]
    lines.append("Statistical unit: %s. Bootstrap %d resamples (seed %d); Holm family of %d tests."
                 % (payload["statistical_unit"], payload["family"]["bootstrap_resamples"],
                    payload["family"]["bootstrap_seed"], payload["family"]["holm_family_size"]))
    lines.append("")
    ref = payload.get("reference_correction") or {}
    if ref.get("n_tasks"):
        lines.append("Reference: every mean below is measured against the frozen 12-variable baseline "
                     "(1 - CDi/CDi_baseline), not against the S1/S2 label reference. The S1/S2 j_ref was "
                     "the all-lower-bound corner (design_bank np.zeros bug); re-referencing is the affine "
                     "map r_base = f*r_corner + (1-f) with f = j_ref/CDi_base, f in [%s, %s] (median %s). "
                     "Paired deltas scale by f>0, so all win/loss counts are unchanged; only task-averaged "
                     "means move." % (
                         fmt(ref["factor_min"], "%.3f"), fmt(ref["factor_max"], "%.3f"),
                         fmt(ref["factor_median"], "%.3f")))
        check = ref.get("consistency_check_vs_s6") or {}
        if check.get("n"):
            lines.append("Consistency: f recomputed from the label manifests agrees with the S6 audit "
                         "corner/baseline ratio to %.2e over %d tasks." % (
                             check["max_abs_diff"] or 0.0, check["n"]))
        lines.append("")

    for stage, block in payload["stages"].items():
        lines.append("## %s (%s, split %s)" % (stage.upper(), block["role"], block["split"]))
        lines.append("")
        feas = block["feasibility"]
        lines.append("Feasibility: VALID %.1f%%, invalid/failed %.1f%%; repeats per task-arm %s."
                     % (100.0 * feas["valid_fraction"], 100.0 * feas["failure_fraction"],
                        block["repeats_per_task_arm"]))
        lines.append("")
        lines.append("| arm | vs reference | budget | mean delta | 95% CI | W/L/T | sign p | Holm p | neg-transfer tasks |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for comp in block["comparisons"]:
            ci = comp["ci95"]
            lines.append("| %s | %s | %d | %s | [%s, %s] | %d/%d/%d | %s | %s | %d |" % (
                comp["arm"], comp["reference"], comp["mark"],
                fmt(comp["mean_delta"]),
                fmt(None if ci is None else ci[0]), fmt(None if ci is None else ci[1]),
                comp["wins"], comp["losses"], comp["ties"],
                fmt(comp["sign_test_p"], "%.3f"), fmt(comp.get("sign_test_p_holm"), "%.3f"),
                len(comp["negative_transfer_tasks"]),
            ))
        lines.append("")
        if block["causal_fomaml_minus_supervised"]:
            lines.append("Causal comparison (conditional FOMAML minus conditional supervised):")
            lines.append("")
            lines.append("| comparison | budget | mean delta | 95% CI | W/L | sign p |")
            lines.append("| --- | --- | --- | --- | --- | --- |")
            for comp in block["causal_fomaml_minus_supervised"]:
                ci = comp["ci95"]
                lines.append("| %s | %d | %s | [%s, %s] | %d/%d | %s |" % (
                    comp["comparison"], comp["mark"], fmt(comp["mean_delta"]),
                    fmt(None if ci is None else ci[0]), fmt(None if ci is None else ci[1]),
                    comp["wins"], comp["losses"], fmt(comp["sign_test_p"], "%.3f")))
            lines.append("")
        strata = block["strata_at_final_mark"]
        if strata:
            lines.append("In-domain vs extrapolation at the final budget:")
            lines.append("")
            lines.append("| arm | in-domain mean (n) | extrapolation mean (n) |")
            lines.append("| --- | --- | --- |")
            for arm, blocks in strata.items():
                inner = blocks.get("in_domain", {})
                outer = blocks.get("extrapolation", {})
                lines.append("| %s | %s (%d) | %s (%d) |" % (
                    arm, fmt(inner.get("mean"), "%.3f"), inner.get("n_trials", 0),
                    fmt(outer.get("mean"), "%.3f"), outer.get("n_trials", 0)))
            lines.append("")

    s6 = payload.get("s6_lattice_audit")
    if s6:
        err = s6["lattice_error"]
        lines.append("## S6 lattice audit roll-up")
        lines.append("")
        lines.append("Relative CDi difference 20x10 vs 45x25 over %d designs: median %s, p90 %s, max %s. "
                     "After removing the per-task lattice scale (dense/production CDi ratio, median %s): "
                     "median %s, p90 %s, max %s." % (
                         err["n"], pct(err["median_rel"]), pct(err.get("p90_rel")),
                         pct(err.get("max_rel")),
                         fmt((s6.get("reference") or {}).get("lattice_scale_median"), "%.3f"),
                         pct(err.get("bias_corrected_median_rel")),
                         pct(err.get("bias_corrected_p90_rel")),
                         pct(err.get("bias_corrected_max_rel"))))
        lines.append("")
        lines.append("Sign flips of baseline-referenced improvement %d/%d designs; argmin changes "
                     "(descaled) %d/%d tasks; repeatability median %s." % (
                         s6["sign_changes"]["disagreements"], s6["sign_changes"]["checked"],
                         len(s6["rank_changes"]), len(s6["per_task"]),
                         fmt(s6["repeatability"]["median_rel_diff"], "%.2e")))
        winner = s6.get("winner_degradation") or {}
        if winner.get("n"):
            worst = winner.get("max_drop_design") or {}
            lines.append("Actual winners: median improvement %s at 20x10 vs %s at 45x25 "
                         "(median drop %s); %d/%d candidate designs change sign; worst drop %s on %s / %s." % (
                             fmt(winner.get("median_improvement_20"), "%.3f"),
                             fmt(winner.get("median_improvement_45"), "%.3f"),
                             fmt(winner.get("median_drop"), "%.3f"),
                             winner.get("n_sign_flip", 0), winner.get("n", 0),
                             fmt(winner.get("max_drop"), "%.3f"),
                             (worst.get("task_id") or "n/a").replace("DREAL006-TEST-", ""),
                             worst.get("design_label", "n/a")))
        lines.append("")

    cost = payload["cost"]
    lines.append("## Cost")
    lines.append("")
    lines.append("Charged evaluations summed from stage analyses: %d; inner VLM solves: %d."
                 % (cost["evaluation_attempts_charged_stage_analysis"],
                    cost["vlm_inner_solves_actual_stage_analysis"]))
    lines.append("")
    if cost.get("total_charged") is not None:
        lines.append("Whole-campaign charged: %d of %d (stages %d, S6 audit %d, baseline re-measurement %d, "
                     "S4 protocol smoke %d); remaining %d." % (
                         cost["total_charged"], cost["contract_budget"], cost["stage_charged"],
                         cost["s6_audit_charged"], cost["rebaseline_charged"],
                         (cost.get("pre_protocol_smoke") or {}).get("s4_pre_protocol", 0),
                         cost["remaining"]))
        lines.append("")
    lines.append("| stage | charged | fresh | unique labels | inner solves | cache hits |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for stage, counters in (cost.get("ledger_counters") or {}).items():
        if not counters:
            continue
        lines.append("| %s | %d | %d | %d | %d | %d |" % (
            stage, counters.get("evaluation_attempts_charged", 0),
            counters.get("fresh_evaluator_attempts", 0),
            counters.get("unique_task_design_labels", 0),
            counters.get("vlm_inner_solves_actual", 0),
            counters.get("cache_hits", 0)))
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(run())

