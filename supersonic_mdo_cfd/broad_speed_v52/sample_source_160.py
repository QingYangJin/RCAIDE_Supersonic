"""Task 1.3 Step 1: Generate 160 L0-valid + manifold3d-verified 18D broad-speed source designs.

Composition (Issue #32 Task 1.3):
  - 1 finalized v5.2 baseline (BS160_000)
  - 15 regime-anchored physical configurations (BS160_001..BS160_015) spanning Ma 1.2-4.0
  - 144 space-filling scrambled Sobol configurations (BS160_016..BS160_159) filtered by L0 gate
    and verified for exact manifold3d closed boolean union, recording full rejection statistics.

Outputs under supersonic_mdo_cfd/broad_speed_v52/datasets/:
  - source_160_manifest.json
  - source_160_manifest.csv
  - source_160_l0_audit.json
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats.qmc import Sobol

PKG_PARENT = Path(__file__).resolve().parent.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52.evaluator.l0_gate import evaluate_l0_gate
from broad_speed_v52.evaluator.su2_broad_speed import canonical_design_key, now_iso


def build_physical_anchors() -> list[tuple[str, af.Design18D]]:
    """15 domain-grounded physical anchors spanning low-supersonic to near-hypersonic waverider regimes."""
    return [
        # Low-supersonic (Ma 1.25-1.60): high span, moderate sweep, gentle/flat tips, thicker wing
        ("anchor_low_sup_high_span", af.Design18D(
            M_des_fb=2.0, d_shock_deg=6.5, L_fb_m=21.0, dH_upper_m=0.35,
            x_root_m=23.5, sweep_in_deg=66.5, sweep_out_deg=38.0, eta_kink=0.34,
            half_span_m=29.5, tip_droop_deg=-5.0, i_root_deg=1.4, twist_deg=-2.0,
            wing_tc=0.048, wing_camber=0.012, i_tail_deg=-1.5, tail_tc=0.080, tail_camber=0.005, tail_cant_deg=38.0,
        )),
        ("anchor_low_sup_short_tofl", af.Design18D(
            M_des_fb=1.9, d_shock_deg=7.5, L_fb_m=20.0, dH_upper_m=0.25,
            x_root_m=22.5, sweep_in_deg=65.5, sweep_out_deg=36.5, eta_kink=0.32,
            half_span_m=29.2, tip_droop_deg=0.0, i_root_deg=1.8, twist_deg=-2.2,
            wing_tc=0.052, wing_camber=0.018, i_tail_deg=-2.5, tail_tc=0.085, tail_camber=-0.010, tail_cant_deg=34.0,
        )),
        ("anchor_low_sup_heavy_tank", af.Design18D(
            M_des_fb=2.2, d_shock_deg=5.5, L_fb_m=22.5, dH_upper_m=0.95,
            x_root_m=24.5, sweep_in_deg=68.5, sweep_out_deg=41.5, eta_kink=0.38,
            half_span_m=28.5, tip_droop_deg=-12.0, i_root_deg=1.2, twist_deg=-1.8,
            wing_tc=0.053, wing_camber=0.010, i_tail_deg=-1.8, tail_tc=0.080, tail_camber=0.0, tail_cant_deg=40.0,
        )),
        # Mid-supersonic (Ma 2.0-2.5): Concorde-class double-delta balance
        ("anchor_mid_sup_balanced", af.Design18D(
            M_des_fb=2.5, d_shock_deg=4.8, L_fb_m=23.5, dH_upper_m=0.30,
            x_root_m=25.5, sweep_in_deg=71.0, sweep_out_deg=47.0, eta_kink=0.40,
            half_span_m=27.2, tip_droop_deg=-25.0, i_root_deg=1.0, twist_deg=-1.5,
            wing_tc=0.042, wing_camber=0.006, i_tail_deg=-2.0, tail_tc=0.075, tail_camber=0.0, tail_cant_deg=42.0,
        )),
        ("anchor_mid_sup_long_range", af.Design18D(
            M_des_fb=2.7, d_shock_deg=4.2, L_fb_m=24.0, dH_upper_m=0.80,
            x_root_m=26.2, sweep_in_deg=72.5, sweep_out_deg=49.0, eta_kink=0.42,
            half_span_m=28.0, tip_droop_deg=-20.0, i_root_deg=0.8, twist_deg=-1.2,
            wing_tc=0.047, wing_camber=0.004, i_tail_deg=-1.0, tail_tc=0.078, tail_camber=0.010, tail_cant_deg=44.0,
        )),
        ("anchor_mid_sup_forward_wing", af.Design18D(
            M_des_fb=2.4, d_shock_deg=5.2, L_fb_m=21.5, dH_upper_m=0.45,
            x_root_m=23.0, sweep_in_deg=70.0, sweep_out_deg=45.0, eta_kink=0.37,
            half_span_m=27.8, tip_droop_deg=-18.0, i_root_deg=1.1, twist_deg=-1.6,
            wing_tc=0.044, wing_camber=0.008, i_tail_deg=-3.0, tail_tc=0.072, tail_camber=-0.008, tail_cant_deg=39.0,
        )),
        # High-supersonic (Ma 2.8-3.4): slender swept double-delta + waverider forebody
        ("anchor_high_sup_slender", af.Design18D(
            M_des_fb=3.1, d_shock_deg=3.8, L_fb_m=25.0, dH_upper_m=0.20,
            x_root_m=26.8, sweep_in_deg=75.0, sweep_out_deg=54.0, eta_kink=0.42,
            half_span_m=25.5, tip_droop_deg=-38.0, i_root_deg=0.7, twist_deg=-1.1,
            wing_tc=0.036, wing_camber=0.000, i_tail_deg=-2.2, tail_tc=0.070, tail_camber=0.0, tail_cant_deg=45.0,
        )),
        ("anchor_high_sup_deep_droop", af.Design18D(
            M_des_fb=3.3, d_shock_deg=3.4, L_fb_m=25.5, dH_upper_m=0.50,
            x_root_m=27.5, sweep_in_deg=76.0, sweep_out_deg=56.0, eta_kink=0.44,
            half_span_m=24.8, tip_droop_deg=-52.0, i_root_deg=0.6, twist_deg=-1.0,
            wing_tc=0.038, wing_camber=-0.004, i_tail_deg=-1.5, tail_tc=0.068, tail_camber=0.005, tail_cant_deg=46.0,
        )),
        ("anchor_high_sup_aft_wing", af.Design18D(
            M_des_fb=3.2, d_shock_deg=4.0, L_fb_m=26.5, dH_upper_m=0.35,
            x_root_m=29.0, sweep_in_deg=74.0, sweep_out_deg=52.0, eta_kink=0.41,
            half_span_m=26.0, tip_droop_deg=-35.0, i_root_deg=0.9, twist_deg=-1.3,
            wing_tc=0.041, wing_camber=0.002, i_tail_deg=0.5, tail_tc=0.075, tail_camber=0.015, tail_cant_deg=42.0,
        )),
        # Near-hypersonic waverider boundary (Ma 3.6-4.0): high M_des_fb, sharp shock, thin wing, high sweep
        ("anchor_hyp_waverider_thin", af.Design18D(
            M_des_fb=3.9, d_shock_deg=2.9, L_fb_m=26.0, dH_upper_m=0.10,
            x_root_m=27.5, sweep_in_deg=77.5, sweep_out_deg=59.0, eta_kink=0.45,
            half_span_m=23.2, tip_droop_deg=-50.0, i_root_deg=0.4, twist_deg=-0.8,
            wing_tc=0.032, wing_camber=-0.006, i_tail_deg=-1.2, tail_tc=0.060, tail_camber=0.0, tail_cant_deg=48.0,
        )),
        ("anchor_hyp_waverider_tank", af.Design18D(
            M_des_fb=4.0, d_shock_deg=3.1, L_fb_m=26.8, dH_upper_m=1.05,
            x_root_m=28.2, sweep_in_deg=78.0, sweep_out_deg=60.5, eta_kink=0.46,
            half_span_m=22.5, tip_droop_deg=-48.0, i_root_deg=0.5, twist_deg=-0.6,
            wing_tc=0.035, wing_camber=-0.005, i_tail_deg=-0.5, tail_tc=0.062, tail_camber=0.012, tail_cant_deg=50.0,
        )),
        ("anchor_hyp_compact_span", af.Design18D(
            M_des_fb=3.8, d_shock_deg=3.6, L_fb_m=25.0, dH_upper_m=0.60,
            x_root_m=26.5, sweep_in_deg=77.0, sweep_out_deg=57.5, eta_kink=0.43,
            half_span_m=21.8, tip_droop_deg=-42.0, i_root_deg=0.3, twist_deg=-0.5,
            wing_tc=0.034, wing_camber=-0.008, i_tail_deg=-2.5, tail_tc=0.058, tail_camber=-0.010, tail_cant_deg=49.0,
        )),
        # Stability, trim & volume boundary probes
        ("anchor_vtail_low_cant_trim", af.Design18D(
            M_des_fb=2.8, d_shock_deg=4.5, L_fb_m=23.5, dH_upper_m=0.40,
            x_root_m=25.2, sweep_in_deg=73.0, sweep_out_deg=50.0, eta_kink=0.39,
            half_span_m=26.5, tip_droop_deg=-30.0, i_root_deg=1.0, twist_deg=-1.4,
            wing_tc=0.042, wing_camber=0.003, i_tail_deg=-4.5, tail_tc=0.082, tail_camber=-0.025, tail_cant_deg=32.0,
        )),
        ("anchor_vtail_high_cant_pos", af.Design18D(
            M_des_fb=3.0, d_shock_deg=4.2, L_fb_m=24.0, dH_upper_m=0.55,
            x_root_m=25.8, sweep_in_deg=73.5, sweep_out_deg=51.5, eta_kink=0.40,
            half_span_m=26.2, tip_droop_deg=-32.0, i_root_deg=0.8, twist_deg=-1.2,
            wing_tc=0.040, wing_camber=-0.002, i_tail_deg=1.2, tail_tc=0.072, tail_camber=0.025, tail_cant_deg=50.5,
        )),
        ("anchor_high_camber_thick", af.Design18D(
            M_des_fb=2.3, d_shock_deg=6.0, L_fb_m=22.0, dH_upper_m=0.70,
            x_root_m=24.2, sweep_in_deg=69.5, sweep_out_deg=43.0, eta_kink=0.36,
            half_span_m=28.2, tip_droop_deg=-15.0, i_root_deg=1.5, twist_deg=-2.1,
            wing_tc=0.050, wing_camber=0.020, i_tail_deg=-2.0, tail_tc=0.085, tail_camber=0.0, tail_cant_deg=37.0,
        )),
    ]


def main() -> None:
    ap = argparse.ArgumentParser(description="Sample 160 L0-valid + manifold3d-verified Design18D configs")
    ap.add_argument("--n-total", type=int, default=160)
    ap.add_argument("--seed", type=int, default=20261221)
    ap.add_argument("--verify-manifold3d", action="store_true", default=True)
    ap.add_argument("--no-verify-manifold3d", dest="verify_manifold3d", action="store_false")
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "datasets",
    )
    args = ap.parse_args()

    t0 = time.perf_counter()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    lo = np.array([s[1] for s in af.VAR_SPECS], dtype=float)
    hi = np.array([s[2] for s in af.VAR_SPECS], dtype=float)
    names = [s[0] for s in af.VAR_SPECS]

    accepted: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    fail_counts: dict[str, int] = {}
    stats = dict(
        total_proposed=0,
        anchor_proposed=0,
        anchor_accepted=0,
        sobol_proposed=0,
        sobol_accepted=0,
        fast_reject=0,
        geom_reject=0,
        manifold_reject=0,
    )

    def try_accept(d: af.Design18D, source: str, tag: str) -> bool:
        dkey = canonical_design_key(d)
        if dkey in seen_keys:
            return False
        stats["total_proposed"] += 1
        if source == "anchor":
            stats["anchor_proposed"] += 1
        elif source == "sobol":
            stats["sobol_proposed"] += 1

        # Fast L0 gate first; only pay ~0.8s manifold3d verification on L0-passing candidates
        rep = evaluate_l0_gate(d, verify_manifold3d=False)
        if not rep.passed:
            if not rep.checks.get("geometry_build", False):
                stats["fast_reject"] += 1
            else:
                stats["geom_reject"] += 1
            for chk, ok in rep.checks.items():
                if not ok:
                    fail_counts[chk] = fail_counts.get(chk, 0) + 1
            return False

        if args.verify_manifold3d:
            rep_m = evaluate_l0_gate(d, verify_manifold3d=True)
            if not rep_m.passed:
                stats["manifold_reject"] += 1
                for chk, ok in rep_m.checks.items():
                    if not ok:
                        fail_counts[chk] = fail_counts.get(chk, 0) + 1
                return False
            rep = rep_m

        idx = len(accepted)
        design_id = f"BS160_{idx:03d}"
        seen_keys.add(dkey)
        if source == "anchor":
            stats["anchor_accepted"] += 1
        elif source == "sobol":
            stats["sobol_accepted"] += 1

        accepted.append(dict(
            design_id=design_id,
            design_key=dkey,
            source=source,
            tag=tag,
            geometry_hash=rep.geometry_hash,
            g4_violation=rep.g4_violation,
            l0_elapsed_s=rep.elapsed_s,
            design_18d=asdict(d),
            geometry_metrics=rep.geometry_metrics,
            l0_margins=rep.margins,
        ))
        return True

    # 1. Baseline v5.2
    ok_base = try_accept(af.Design18D(), source="baseline", tag="v52_baseline")
    assert ok_base, "Finalized v5.2 baseline MUST pass L0 + manifold3d!"
    print(f"[SAMPLE] Accepted baseline BS160_000 (key={accepted[0]['design_key']})", flush=True)

    # 2. 15 Physical regime anchors
    for tag, d_anch in build_physical_anchors():
        if len(accepted) >= args.n_total:
            break
        ok = try_accept(d_anch, source="anchor", tag=tag)
        print(f"[SAMPLE] Anchor {tag:28s}: {'PASS' if ok else 'REJECT'} (total={len(accepted)}/{args.n_total})", flush=True)

    # 3. Scrambled 18D Sobol sequence until reaching n_total=160
    sobol = Sobol(d=len(af.VAR_SPECS), scramble=True, seed=args.seed)
    batch_u = sobol.random(2048)
    cursor = 0
    while len(accepted) < args.n_total:
        if cursor >= len(batch_u):
            batch_u = sobol.random(2048)
            cursor = 0
        u = batch_u[cursor]
        cursor += 1
        x = lo + u * (hi - lo)
        d = af.Design18D.from_vector(x)
        if try_accept(d, source="sobol", tag=f"sobol_{cursor}"):
            if len(accepted) % 20 == 0 or len(accepted) == args.n_total:
                rate = stats["sobol_accepted"] / max(stats["sobol_proposed"], 1) * 100.0
                print(
                    f"[SAMPLE] Progress {len(accepted):3d}/{args.n_total} | sobol_accept={rate:4.1f}% "
                    f"({stats['sobol_accepted']}/{stats['sobol_proposed']}) | elapsed={time.perf_counter()-t0:.1f}s",
                    flush=True,
                )

    # Export JSON manifest, flat CSV, and L0 audit report
    manifest_json = args.out_dir / "source_160_manifest.json"
    manifest_csv = args.out_dir / "source_160_manifest.csv"
    audit_json = args.out_dir / "source_160_l0_audit.json"

    manifest_doc = dict(
        schema="broad_speed_v52_manifest_v1",
        generated_at=now_iso(),
        seed=args.seed,
        n_designs=len(accepted),
        verify_manifold3d=bool(args.verify_manifold3d),
        var_specs=[{"name": s[0], "lo": s[1], "hi": s[2], "baseline": s[3]} for s in af.VAR_SPECS],
        designs=accepted,
    )
    manifest_json.write_text(json.dumps(manifest_doc, indent=2), encoding="utf-8")

    rows = []
    for item in accepted:
        row = {
            "design_id": item["design_id"],
            "design_key": item["design_key"],
            "source": item["source"],
            "tag": item["tag"],
            "geometry_hash": item["geometry_hash"],
            "g4_violation": item["g4_violation"],
        }
        row.update(item["design_18d"])
        for mk in ("planform_full_m2", "mac_m", "aspect_ratio", "usable_fuel_vol_m3",
                   "usable_fuel_mass_kg", "x_cg_m", "nose_wheel_load_frac", "est_full_wetted_area_m2"):
            row[mk] = item["geometry_metrics"][mk]
        rows.append(row)
    pd.DataFrame(rows).to_csv(manifest_csv, index=False)

    sobol_pass_rate = stats["sobol_accepted"] / max(stats["sobol_proposed"], 1)
    audit_doc = dict(
        schema="broad_speed_v52_l0_audit_v1",
        generated_at=now_iso(),
        elapsed_s=round(time.perf_counter() - t0, 2),
        seed=args.seed,
        n_accepted=len(accepted),
        composition={
            "baseline": sum(1 for x in accepted if x["source"] == "baseline"),
            "anchor": sum(1 for x in accepted if x["source"] == "anchor"),
            "sobol": sum(1 for x in accepted if x["source"] == "sobol"),
        },
        proposal_stats=stats,
        sobol_l0_pass_rate=round(sobol_pass_rate, 4),
        sobol_l0_reject_rate=round(1.0 - sobol_pass_rate, 4),
        failure_reason_counts=dict(sorted(fail_counts.items(), key=lambda kv: -kv[1])),
        var_coverage={
            n: {
                "min": round(float(min(x["design_18d"][n] for x in accepted)), 4),
                "median": round(float(np.median([x["design_18d"][n] for x in accepted])), 4),
                "max": round(float(max(x["design_18d"][n] for x in accepted)), 4),
            }
            for n in names
        },
    )
    audit_json.write_text(json.dumps(audit_doc, indent=2), encoding="utf-8")
    print(f"[SAMPLE DONE] {len(accepted)} designs saved in {audit_doc['elapsed_s']:.1f}s -> {manifest_json}", flush=True)
    print(json.dumps({k: v for k, v in audit_doc.items() if k != "var_coverage"}, indent=2), flush=True)


if __name__ == "__main__":
    main()
