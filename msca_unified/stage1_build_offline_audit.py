# -*- coding: utf-8 -*-
"""Synthesize Stage 1 (Level 1 + Level 2 + Level 3) unified offline audit JSON + Gate 1 report."""
from __future__ import annotations

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from msca_core import gpa, sha256_file


def main() -> None:
    val_dir = HERE / "validation"
    l1 = json.loads((val_dir / "stage1_l1_math_unified.json").read_text(encoding="utf-8"))
    l2 = json.loads((val_dir / "stage1_l2_subsonic17d_unified.json").read_text(encoding="utf-8"))
    l3 = json.loads((val_dir / "stage1_l3_concorde19d_unified.json").read_text(encoding="utf-8"))

    l1_compact = {}
    for fam, fd in l1["families"].items():
        l1_compact[fam] = dict(
            val_selection_grid=fd["val_selection_grid"],
            learned_p_ann=fd["unified_train"]["learned_p_ann"],
            learned_w_prior=fd["unified_train"]["learned_w_prior"],
            ckpt_sha256=fd["unified_train"]["ckpt_sha256"],
            all30_arms={
                a: {k: v for k, v in d.items() if k != "norm_curve_mean"}
                for a, d in fd["summary_all30"]["arms"].items()
            },
            all30_paired=fd["summary_all30"]["paired_new_arms"],
            ood6_arms={
                a: {k: v for k, v in d.items() if k != "norm_curve_mean"}
                for a, d in fd["summary_ood6"]["arms"].items()
            },
        )

    l2_compact = dict(
        val_selection_grid=l2["val_selection_grid"],
        frozen_ckpts=l2["frozen_ckpts"],
        all16_arms=l2["summaries"]["all16"]["arms"],
        all16_paired=l2["summaries"]["all16"]["paired"],
        id12_arms=l2["summaries"]["id12"]["arms"],
        ood4_arms=l2["summaries"]["ood4"]["arms"],
        tight_arms=l2["summaries"]["tight"]["arms"],
        loose_arms=l2["summaries"]["loose"]["arms"],
    )

    l3_compact = dict(
        val_selection_grid=l3["val_selection_grid"],
        frozen_ckpt=l3["frozen_ckpt"],
        by_split={
            sp: dict(
                arms={a: {k: v for k, v in d.items() if k != "pen_gap_curve"} for a, d in sd["arms"].items()},
                paired=sd["paired"],
            )
            for sp, sd in l3["by_split"].items()
        },
        ood_by_ring={
            r: {a: {k: v for k, v in d.items() if k != "pen_gap_curve"} for a, d in rd["arms"].items()}
            for r, rd in l3["ood_by_ring"].items()
        },
        fast_adapt_by_shift={
            sh: {a: {k: v for k, v in d.items() if k != "pen_gap_curve"} for a, d in sd["arms"].items()}
            for sh, sd in l3["fast_adapt_by_shift"].items()
        },
        ablations_rep32={
            sp: dict(
                arms={a: {k: v for k, v in d.items() if k != "pen_gap_curve"} for a, d in sd["arms"].items()},
                paired=sd["paired"],
            )
            for sp, sd in l3["ablations_rep32"].items()
        },
    )

    audit = dict(
        schema="msca_unified_stage1_offline_audit_v1",
        generated_at=gpa.now_iso(),
        code_hashes=dict(
            msca_core_py=sha256_file(HERE / "msca_core.py"),
            policies_unified_py=sha256_file(HERE / "policies_unified.py"),
            test_msca_unified_py=sha256_file(HERE / "test_msca_unified.py"),
        ),
        frozen_checkpoints=dict(
            subsonic17d=l2["frozen_ckpts"],
            concorde19d=l3["frozen_ckpt"],
        ),
        level1_math_90tasks=l1_compact,
        level2_subsonic17d_96tasks=l2_compact,
        level3_concorde19d_172tasks=l3_compact,
        wall_seconds=dict(
            l1=l1["total_wall_s"],
            l2=l2["total_wall_s"],
            l3=l3["total_wall_s"],
            total=round(l1["total_wall_s"] + l2["total_wall_s"] + l3["total_wall_s"], 2),
        ),
    )
    out_p = val_dir / "stage1_unified_offline_audit.json"
    out_p.write_text(json.dumps(audit, indent=2), encoding="utf-8")
    print(f"[STAGE 1 AUDIT WRITTEN] {out_p} (L1={l1['total_wall_s']}s, L2={l2['total_wall_s']}s, L3={l3['total_wall_s']}s)", flush=True)


if __name__ == "__main__":
    main()
