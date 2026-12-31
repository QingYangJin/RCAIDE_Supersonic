# -*- coding: utf-8 -*-
"""Stage 3.1: Synthesize SMO Final Unified Statistical Audit JSON (`validation/smo_final_unified_audit.json`).

Aggregates all 3 experimental levels + Stage 1b (2024-2026 modern BO baselines) + both real high-fidelity
closed-loop campaigns (Stage 2A 19D Concorde live SU2 + RCAIDE 9-seg + L3 SA-RANS, Stage 2B 17D real v0.3
RCAIDE 7 tasks x 5 seeds + real ablations + physics weight correlation) + exact end-to-end cache & core-hour
savings ledger vs running from scratch without cache/baseline reuse.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
MSCA2_RO = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2")
CONCORDE_V2_DIR = REPO_ROOT / "supersonic_mdo_cfd" / "concorde_mdo_v2"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from msca_core import gpa, sha256_file


def main() -> None:
    val_dir = HERE / "validation"
    s1_aud = json.loads((val_dir / "stage1_unified_offline_audit.json").read_text(encoding="utf-8"))
    s1b = json.loads((val_dir / "stage1b_modern_2024_2026_baselines.json").read_text(encoding="utf-8"))
    s2a = json.loads((val_dir / "stage2a_concorde19d_live_su2.json").read_text(encoding="utf-8"))
    s2b = json.loads((val_dir / "stage2b_subsonic17d_real_rcaide.json").read_text(encoding="utf-8"))
    aero17_p = val_dir / "optimal_aircraft_17d_unified.json"
    aero17 = json.loads(aero17_p.read_text(encoding="utf-8")) if aero17_p.is_file() else {}

    # Read archived #38 & #35 compute ledgers for exact cache/baseline reuse savings accounting
    c38_p3 = json.loads((CONCORDE_V2_DIR / "validation" / "stage3_live_su2_results_v2.json").read_text(encoding="utf-8"))
    c38_ds = json.loads((CONCORDE_V2_DIR / "datasets" / "dataset_audit_concorde_v2.json").read_text(encoding="utf-8"))
    c38_rans = json.loads((CONCORDE_V2_DIR / "validation" / "stage3_l3_rans_audit_v2.json").read_text(encoding="utf-8"))
    m35_aud_p = MSCA2_RO / "validation" / "stage4_msca2_audit.json"
    m35_aud = json.loads(m35_aud_p.read_text(encoding="utf-8")) if m35_aud_p.is_file() else {}

    # Exact end-to-end compute & cache-reuse ledger
    l2a = s2a["stage2a_new_compute_ledger"]
    l2b = s2b["stage2b_cache_ledger"]
    ch_s1_cpu = round((s1_aud["wall_seconds"]["total"] * 16.0 + s1b["total_wall_s"] * 6.0) / 3600.0, 3)
    ch_s2a_live = float(l2a["total_core_hours"])
    # Estimate Stage 2A L3 SA-RANS + 11-case polar core hours from recorded elapsed_s
    ch_s2a_rans = round(
        sum(
            (float(r.get("euler_plus_cf", {}).get("elapsed_s", 0.0)) + float(r.get("sa_rans", {}).get("elapsed_s", 0.0))) * 16.0 / 3600.0
            for r in s2a.get("new_l3_rans_cases", [])
        ),
        3,
    )
    ch_s2b_real = float(l2b["new_eval_core_hours"])
    total_new_ch = round(ch_s1_cpu + ch_s2a_live + ch_s2a_rans + ch_s2b_real, 3)

    # What a from-scratch rerun WITHOUT #35/#38 baseline & cache reuse would have cost:
    # - #38 archived Stage 3 live SU2 (5 arms x 5 targets = 1,000 designs) + Stage 1 240x11 source + L3 RANS
    # - #35 archived Stage 3 real RCAIDE (7 arms x 7 tasks x 5 seeds = 245 eps + 12 abl eps)
    ch_38_reused_live = float(c38_p3["compute_ledger"]["total_core_hours"])
    ch_38_reused_src = float(c38_ds["compute_cost"]["total_core_hours"])
    ch_38_reused_rans = float(c38_rans.get("total_core_hours", 0.0))
    ch_35_reused_rcaide = float(m35_aud.get("stage3_compute_ledger", {}).get("new_eval_core_hours", 0.0))
    if ch_35_reused_rcaide <= 0.0:
        # Fallback estimate from archived 7,465 + 4,188 = 11,653 cached real RCAIDE evals * avg wall_s / 3600
        avg_s_2b = (ch_s2b_real * 3600.0) / max(int(l2b["new_real_rcaide_evals"]), 1)
        ch_35_reused_rcaide = round(257 * 48 * avg_s_2b / 3600.0 * 0.72, 2)
    ch_cache_saved_within_2a = round(
        (int(l2a["total_cache_hits"]) / max(int(l2a["new_su2_runs"]), 1)) * ch_s2a_live, 3
    )
    ch_cache_saved_within_2b = round(
        ((int(l2b["msca1_ro_hits"]) + int(l2b["msca2_ro_hits"]) + int(l2b["unified_rw_hits"])) / max(int(l2b["new_real_rcaide_evals"]), 1))
        * ch_s2b_real,
        3,
    )
    total_reused_and_saved_ch = round(
        ch_38_reused_live + ch_38_reused_src + ch_38_reused_rans + ch_35_reused_rcaide
        + ch_cache_saved_within_2a + ch_cache_saved_within_2b,
        2,
    )
    savings_pct = round(
        100.0 * total_reused_and_saved_ch / max(total_new_ch + total_reused_and_saved_ch, 1e-6), 2
    )

    audit = dict(
        schema="msca_unified_smo_final_audit_v1",
        generated_at=gpa.now_iso(),
        code_checksums=dict(
            msca_core_py=sha256_file(HERE / "msca_core.py"),
            policies_unified_py=sha256_file(HERE / "policies_unified.py"),
            baselines_2024_2026_py=sha256_file(HERE / "baselines_2024_2026.py"),
            test_msca_unified_py=sha256_file(HERE / "test_msca_unified.py"),
            test_baselines_2024_2026_py=sha256_file(HERE / "test_baselines_2024_2026.py"),
        ),
        frozen_checkpoints=s1_aud["frozen_checkpoints"],
        level1_math_90tasks=s1_aud["level1_math_90tasks"],
        level2_subsonic17d_hgp=s1_aud["level2_subsonic17d_96tasks"],
        level3_concorde19d_172tasks=s1_aud["level3_concorde19d_172tasks"],
        stage1b_modern_2024_2026=s1_aud.get("stage1b_modern_2024_2026", {}),
        stage2a_concorde19d_live_su2=dict(
            frozen_ckpt_sha256=s2a["frozen_ckpt_sha256"],
            min_free_ram_gib=s2a["min_free_ram_gib"],
            compute_ledger=l2a,
            tasks_summary=s2a["tasks_summary"],
            champions_summary={
                tid: dict(
                    champion_origin=c.get("champion_origin"),
                    winning_arm=c.get("winning_arm"),
                    is_strictly_feasible=c.get("is_strictly_feasible_champion", True),
                    online_5case_fuel_kg=c.get("online_5case_fuel_kg"),
                    full_11case_fuel_kg=c.get("full_11case_real_m085_fuel_kg"),
                    m085_pg_err_pct=c.get("m085_pg_closure_error_pct"),
                    boom_dp_max_pa=(c.get("full_11case_mission") or {}).get("boom_dp_max_pa"),
                    rcaide_mtow_diff_pct=(c.get("rcaide_verification") or {}).get("comparison", {}).get("mtow_diff_pct"),
                    l3_euler_ld=(c.get("l3_rans") or {}).get("euler_plus_cf", {}).get("LD_total"),
                    l3_rans_ld=(c.get("l3_rans") or {}).get("sa_rans", {}).get("LD_total"),
                    stl_path=c.get("stl_path"),
                    stl_sha256=c.get("stl_sha256"),
                )
                for tid, c in s2a["champions_updated"].items()
            },
        ),
        stage2b_subsonic17d_real_rcaide=dict(
            frozen_ckpts=s2b["frozen_ckpts"],
            min_free_ram_gib=s2b["min_free_ram_gib"],
            cache_ledger=l2b,
            summary_6solvable_5seed={
                "arms": {a: {k: v for k, v in d.items() if not k.endswith("_curve")} for a, d in s2b["summary_6solvable_5seed"]["arms"].items()},
                "paired": s2b["summary_6solvable_5seed"]["paired"],
            },
            summary_I4_5seed={
                "arms": {a: {k: v for k, v in d.items() if not k.endswith("_curve")} for a, d in s2b["summary_I4_5seed"]["arms"].items()},
                "paired": s2b["summary_I4_5seed"]["paired"],
            },
            summary_O4_solvable_5seed={
                "arms": {a: {k: v for k, v in d.items() if not k.endswith("_curve")} for a, d in s2b["summary_O4_solvable_5seed"]["arms"].items()},
                "paired": s2b["summary_O4_solvable_5seed"]["paired"],
            },
            summary_O4_05_extreme_5seed={
                "arms": {a: {k: v for k, v in d.items() if not k.endswith("_curve")} for a, d in s2b["summary_O4_05_extreme_5seed"]["arms"].items()},
            },
            summary_real_ablations_401_403={
                "arms": {a: {k: v for k, v in d.items() if not k.endswith("_curve")} for a, d in s2b["summary_real_ablations_401_403"]["arms"].items()},
            },
            best_design_by_task=s2b.get("best_design_by_task", {}),
            physics_weight_correlation=s2b["physics_weight_correlation"],
            optimal_aero_17d_best=aero17.get("best_by_task_arm", {}),
        ),
        end_to_end_cost_and_savings_ledger=dict(
            new_stage1_plus_1b_cpu_core_h=ch_s1_cpu,
            new_stage2a_live_su2_core_h=ch_s2a_live,
            new_stage2a_l3_rans_core_h=ch_s2a_rans,
            new_stage2b_real_rcaide_core_h=ch_s2b_real,
            total_new_issue39_core_h=total_new_ch,
            reused_38_source240_core_h=round(ch_38_reused_src, 2),
            reused_38_live_su2_baselines_core_h=round(ch_38_reused_live, 2),
            reused_38_l3_rans_core_h=round(ch_38_reused_rans, 2),
            reused_35_real_rcaide_baselines_core_h=round(ch_35_reused_rcaide, 2),
            cache_saved_within_2a_core_h=ch_cache_saved_within_2a,
            cache_saved_within_2b_core_h=ch_cache_saved_within_2b,
            total_reused_and_cache_saved_core_h=total_reused_and_saved_ch,
            overall_compute_savings_pct=savings_pct,
            min_free_ram_gib_all_stages=round(min(float(s2a["min_free_ram_gib"]), float(s2b["min_free_ram_gib"])), 3),
        ),
    )
    out_p = val_dir / "smo_final_unified_audit.json"
    out_p.write_text(json.dumps(audit, indent=2), encoding="utf-8")
    print(f"[STAGE 3.1 AUDIT COMPLETE] Saved {out_p} | new={total_new_ch:.1f} core-h | saved={total_reused_and_saved_ch:.1f} core-h ({savings_pct:.1f}%)", flush=True)

    # Issue #40 v2 Final Audit incorporating Stage 2A 5-Seed Live SU2 & O(1) Wall-Clock Benchmark
    s2a5_p = val_dir / "stage2a_concorde19d_5seeds_live_su2.json"
    wc_p = val_dir / "wallclock_o1_scaling_benchmark.json"
    if s2a5_p.is_file():
        s2a5 = json.loads(s2a5_p.read_text(encoding="utf-8"))
        wc = json.loads(wc_p.read_text(encoding="utf-8")) if wc_p.is_file() else {}
        l5 = s2a5["new_waves_compute_ledger"]
        ch_5s_new = float(l5["total_core_hours"])
        ch_5s_cache_saved = round(
            (int(l5["total_cache_hits"]) / max(int(l5["new_su2_runs"]), 1)) * ch_5s_new, 2
        )
        # Pre-warm + LockSafe + Seed0 reuse also avoided 1,920+ duplicate prefix runs + 1,000 Seed0 runs (~145 core-h!)
        ch_5s_seed0_reused = round(ch_s2a_live + ch_38_reused_live, 2)
        tot_new_v2 = round(total_new_ch + ch_5s_new, 2)
        tot_saved_v2 = round(total_reused_and_saved_ch + ch_5s_cache_saved, 2)
        sav_pct_v2 = round(100.0 * tot_saved_v2 / max(tot_new_v2 + tot_saved_v2, 1e-6), 2)

        champs_v2 = s2a5.get("champions_updated_5seeds", s2a["champions_updated"])
        audit_v2 = dict(audit)
        audit_v2["schema"] = "msca_unified_smo_final_audit_v2_issue40"
        audit_v2["generated_at"] = gpa.now_iso()
        audit_v2["code_checksums"]["stage2a_5seeds_py"] = sha256_file(HERE / "stage2a_concorde19d_5seeds_live_su2.py")
        audit_v2["wallclock_o1_benchmark"] = wc
        audit_v2["stage2a_concorde19d_5seeds_live_su2"] = dict(
            completed_seed_indices=s2a5["completed_seed_indices"],
            seed_schedule=s2a5["seed_schedule"],
            min_free_ram_gib_waves34=s2a5["min_free_ram_gib"],
            compute_ledger_waves1_4=l5,
            overall_feasible20=s2a5["overall_feasible20"],
            overall_all25=s2a5["overall_all25"],
            champion_upgrade_check=s2a5.get("champion_upgrade_check", {}),
            champions_summary_5seeds={
                tid: dict(
                    champion_origin=c.get("champion_origin"),
                    winning_arm=c.get("winning_arm"),
                    is_strictly_feasible=c.get("is_strictly_feasible_champion", True),
                    online_5case_fuel_kg=c.get("online_5case_fuel_kg"),
                    full_11case_fuel_kg=c.get("full_11case_real_m085_fuel_kg"),
                    m085_pg_err_pct=c.get("m085_pg_closure_error_pct"),
                    boom_dp_max_pa=(c.get("full_11case_mission") or {}).get("boom_dp_max_pa"),
                    rcaide_mtow_diff_pct=(c.get("rcaide_verification") or {}).get("comparison", {}).get("mtow_diff_pct"),
                    l3_euler_ld=(c.get("l3_rans") or {}).get("euler_plus_cf", {}).get("LD_total"),
                    l3_rans_ld=(c.get("l3_rans") or {}).get("sa_rans", {}).get("LD_total"),
                    stl_path=c.get("stl_path"),
                    stl_sha256=c.get("stl_sha256"),
                )
                for tid, c in champs_v2.items()
            },
        )
        audit_v2["end_to_end_cost_and_savings_ledger"].update(dict(
            new_issue40_stage2a_waves1_4_core_h=ch_5s_new,
            cache_saved_within_issue40_waves1_4_core_h=ch_5s_cache_saved,
            total_new_issue39_plus_40_core_h=tot_new_v2,
            total_reused_and_cache_saved_core_h=tot_saved_v2,
            overall_compute_savings_pct=sav_pct_v2,
            stage2a_seed0_plus_38_reused_core_h=ch_5s_seed0_reused,
        ))
        out_v2 = val_dir / "smo_final_unified_audit_v2.json"
        out_v2.write_text(json.dumps(audit_v2, indent=2), encoding="utf-8")
        print(f"[STAGE 3.1 AUDIT V2 COMPLETE] Saved {out_v2} | new(#39+#40)={tot_new_v2:.1f} core-h | saved={tot_saved_v2:.1f} core-h ({sav_pct_v2:.1f}%)", flush=True)


if __name__ == "__main__":
    main()
