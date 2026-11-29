"""Generate docs/planning/cmte_2_budget_and_protocol.json from the frozen contract.

The JSON is a machine-readable mirror of contract.py plus the frozen choices of
docs/planning/cmte_2_preregistration.md. It is written by this script so the numbers
cannot drift from the contract; every value is asserted before the file is written.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte2 import contract  # noqa: E402

OUT = os.path.join(REPO_ROOT, "docs", "planning", "cmte_2_budget_and_protocol.json")
PREREG = os.path.join(REPO_ROOT, "docs", "planning", "cmte_2_preregistration.md")

S4_SEEDS = list(contract.MODEL_SEEDS)
S5_SEEDS = list(contract.MODEL_SEEDS[:2])
S6_SEEDS = list(contract.MODEL_SEEDS[:3])
S4_OPT_SEED = 20261129
S5_OPT_SEED = 20261129
POLICY_SEED = 7
BANK_SEED = 20261129

S5_TASKS = ["tst2_06", "tst2_02", "tst2_05", "tst2_07", "tst2_12", "tst2_13"]
S6_TASKS = [
    "tst2_01",
    "tst2_02",
    "tst2_03",
    "tst2_04",
    "tst2_05",
    "tst2_06",
    "tst2_07",
    "tst2_08",
    "tst2_12",
    "tst2_13",
    "tst2_16",
    "tst2_10",
]


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build():
    report = contract.validate_budget_report()
    stages = []
    for stage_id in list(contract.STAGE_BUDGETS):
        stages.append(
            {
                "id": stage_id,
                "cap": int(contract.STAGE_BUDGETS[stage_id]),
                "factor": list(contract.STAGE_FACTORS[stage_id]) if stage_id in contract.STAGE_FACTORS else None,
                "formula": contract.STAGE_FORMULAS[stage_id],
                "description_zh": contract.STAGE_DESCRIPTIONS_ZH[stage_id],
            }
        )
    total = sum(int(contract.STAGE_BUDGETS[s]) for s in list(contract.STAGE_BUDGETS))
    assert total == int(contract.TOTAL_BUDGET), total
    assert report["sum_ok"] and report["formulas_ok"], report
    assert set(S5_TASKS) <= set(S6_TASKS)
    assert len(set(S6_TASKS)) == 12 and len(set(S5_TASKS)) == 6
    payload = {
        "schema": "cmte2.budget_and_protocol.v1",
        "campaign_id": contract.CAMPAIGN_ID,
        "issue_number": int(contract.ISSUE_NUMBER),
        "issue_url": "https://github.com/QingYangJin/RCAIDE_Supersonic/issues/18",
        "status": "RUNNING",
        "status_note_zh": (
            "S0/S1/S2/S3A 已完成，S3B 执行中；S4-S8/R 在预注册与 A5 独立复核 GO 之后才启动。"
        ),
        "branch": contract.BRANCH,
        "base_commit": contract.BASE_SHA,
        "total_charged_evaluation_cap": int(contract.TOTAL_BUDGET),
        "previous_campaign": {
            "campaign_id": "CMTE1",
            "total_charged": int(contract.PREVIOUS_TOTAL_CHARGED),
            "remaining_unused": int(contract.PREVIOUS_REMAINING),
            "carried_over": False,
            "note_zh": "CMTE#1 的 2,720 次余量按 issue #18 不结转，本战役独立 100,000 次预算。",
        },
        "stages": stages,
        "budget_check": {
            "stages": {s: int(contract.STAGE_BUDGETS[s]) for s in list(contract.STAGE_BUDGETS)},
            "factors": {s: list(v) for s, v in contract.STAGE_FACTORS.items()},
            "total": total,
            "sum_ok": bool(report["sum_ok"]),
            "formulas_ok": bool(report["formulas_ok"]),
        },
        "s8_components": {k: {"factor": list(v), "cap": int(_product(v))} for k, v in contract.S8_COMPONENTS.items()},
        "r_components": {k: {"factor": list(v), "cap": int(_product(v))} for k, v in contract.R_COMPONENTS.items()},
        "task_counts": {
            "source_tasks": int(contract.N_SOURCE_TASKS),
            "val_tasks": int(contract.N_VAL_TASKS),
            "test_tasks": int(contract.N_TEST_TASKS),
            "test_strata_per_stratum": int(contract.N_TEST_STRATA),
            "designs_per_task_p1": int(contract.DESIGNS_PER_TASK_P1),
            "test_queries_per_task": int(contract.TEST_QUERIES_PER_TASK),
            "folds": int(contract.N_FOLDS),
        },
        "flight_condition": {
            "mach": float(contract.MACH),
            "altitude_m": float(contract.ALTITUDE_M),
            "beta_deg": 0.0,
            "reference_area_m2": float(contract.REFERENCE_AREA_M2),
            "objective_name": contract.OBJECTIVE_NAME,
            "objective_sign": float(contract.OBJECTIVE_SIGN),
            "objective_zh": "最大化升力系数 CL（记账目标 = -CL）",
            "active_design_variables": list(contract.ACTIVE_DESIGN_VARIABLES),
            "held_at_baseline": list(contract.HELD_AT_BASELINE),
        },
        "preregistration": {
            "document": "docs/planning/cmte_2_preregistration.md",
            "document_id": "cmte2.preregistration.v1",
            "sha256": _sha256_file(PREREG),
            "frozen_at": "2026-11-30T00:20+08:00",
            "subsets": {
                "S4": "all 24 new test tasks",
                "S5": S5_TASKS,
                "S6": S6_TASKS,
                "S7": S6_TASKS,
                "containment": "S5 subset of S6 subset of S4",
            },
            "seeds": {
                "S4_model_seeds": S4_SEEDS,
                "S4_optimisation_seed": S4_OPT_SEED,
                "S5_model_seeds": S5_SEEDS,
                "S5_optimisation_seed": S5_OPT_SEED,
                "S6_model_seeds": S6_SEEDS,
                "S6_policy_seed": POLICY_SEED,
                "S6_bank_seed": BANK_SEED,
                "S7_reuses_S6_policy_and_bank_seeds": True,
            },
            "metrics": {
                "route_a_checkpoints": list(contract.ROUTE_A_CHECKPOINTS),
                "route_a_area_rule": "trapezoid-free step integral divided by (last-first checkpoint) = 59",
                "route_b_checkpoints": list(contract.ROUTE_B_CHECKPOINTS),
                "route_b_area_rule": "equal-weight mean of the six checkpoint best-CL values",
                "statistical_unit": "task; repeats averaged within task before comparison",
                "bootstrap_resamples": int(contract.BOOTSTRAP_RESAMPLES),
                "permutation_resamples": int(contract.PERMUTATION_RESAMPLES),
                "resample_seed": 20261129,
            },
            "primary_contrasts": {
                "S4": ["CMTE_V2_BO - COND_JT_BO", "CMTE_V2_BO - COND_MAML_BO"],
                "S6": ["B3_CMTE_SCORE_META - B1_JT_SCORE_META", "B3_CMTE_SCORE_META - B2_MAML_SCORE_META"],
                "S7": ["A1B0 - A0B0", "A1B1 - A0B1", "interaction (A1B1-A0B1)-(A1B0-A0B0)"],
                "multiplicity": "Holm within each pre-registered family",
            },
            "thresholds": {
                "meaningful_anytime_area": float(contract.MEANINGFUL_ANYTIME_AREA),
                "noninferiority_margin_best_cl": float(contract.NONINFERIORITY_MARGIN_BEST_CL),
                "alpha_level": float(contract.ALPHA_LEVEL),
                "frozen_from_development_data_only": True,
            },
            "conclusion_cascade": list(contract.CONCLUSIONS),
        },
        "routes": {
            "route_a": {
                "arms": list(contract.ROUTE_A_ARMS),
                "budget": int(contract.ROUTE_A_BUDGET),
                "initial_points": int(contract.INIT_POINTS),
                "candidate_pool": int(contract.CANDIDATE_POOL_SIZE),
            },
            "route_b": {
                "groups": list(contract.ROUTE_B_GROUPS),
                "budget": int(contract.ROUTE_B_BUDGET),
                "candidate_pool": int(contract.ROUTE_B_CANDIDATE_POOL),
                "prefix_length": int(contract.ROUTE_B_PREFIX_LENGTH),
                "suffix_length": int(contract.ROUTE_B_SUFFIX_LENGTH),
                "action_set": int(contract.ROUTE_B_ACTION_SET),
                "warmup_steps": int(contract.ROUTE_B_WARMUP_STEPS),
            },
            "de_pso": {"budget": int(contract.DE_PSO_BUDGET), "backends": ["DE", "PSO"]},
        },
        "evaluation_unit": {
            "unit": "one design x one task condition x one lattice evaluation attempt",
            "unit_zh": "一个设计 - 一个任务 - 一个格架 的一次评价尝试；失败/重试/换格架/基准补测均计费；每条 raw 评价有唯一阶段与唯一全局 attempt 编号。",
        },
        "evidence_scope": contract.EVIDENCE_SCOPE,
        "physics_validated": bool(contract.PHYSICS_VALIDATED),
    }
    return payload


def _product(values):
    total = 1
    for value in values:
        total *= int(value)
    return total


def main():
    payload = build()
    text = json.dumps(payload, indent=2, sort_keys=False, ensure_ascii=False) + "\n"
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print("[protocol] wrote %s (%d bytes)" % (OUT, len(text.encode("utf-8"))))
    print("[protocol] total=%d sum_ok=%s formulas_ok=%s" % (payload["budget_check"]["total"], payload["budget_check"]["sum_ok"], payload["budget_check"]["formulas_ok"]))


if __name__ == "__main__":
    main()
