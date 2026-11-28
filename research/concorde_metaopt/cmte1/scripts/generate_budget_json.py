import json, os, sys
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
sys.path.insert(0, REPO)
from research.concorde_metaopt.cmte1 import contract as c

report = c.validate_budget_report()
payload = {
    "schema": "cmte1.budget_and_protocol.v1",
    "campaign_id": c.CAMPAIGN_ID,
    "issue_number": c.ISSUE_NUMBER,
    "issue_url": "https://github.com/QingYangJin/RCAIDE_Supersonic/issues/17",
    "status": "RUNNING",
    "status_note_zh": "已认领并开始执行；P0 冒烟进行中。发布时为 DISPATCHED，只有工作机有实际证据才报 RUNNING/COMPLETED。",
    "branch": c.BRANCH,
    "base_commit": c.BASE_SHA,
    "total_charged_evaluation_cap": c.TOTAL_BUDGET,
    "stages": [
        {
            "id": stage,
            "cap": cap,
            "factor": list(c.STAGE_FACTORS[stage]) if stage in c.STAGE_FACTORS else None,
            "formula": c.STAGE_FORMULAS[stage],
        }
        for stage, cap in c.STAGE_BUDGETS.items()
    ],
    "budget_check": report,
    "task_counts": {
        "source_tasks": c.N_SOURCE_TASKS,
        "val_tasks": c.N_VAL_TASKS,
        "test_tasks": c.N_TEST_TASKS,
        "test_strata_per_stratum": c.N_TEST_STRATA,
        "designs_per_task_p1": c.DESIGNS_PER_TASK_P1,
        "test_queries_per_task_p2": c.TEST_QUERIES_PER_TASK,
        "folds": c.N_FOLDS,
    },
    "flight_condition": {
        "mach": c.MACH,
        "altitude_m": c.ALTITUDE_M,
        "beta_deg": c.BETA_DEG,
        "reference_area_m2": c.REFERENCE_AREA_M2,
        "objective_name": c.OBJECTIVE_NAME,
        "objective_sign": c.OBJECTIVE_SIGN,
        "objective_note_zh": "最小化 objective = -CL，等价于最大化 CL；参考面积锁定 358.25 m2，alpha 为任务输入不做升力反解。",
    },
    "design_space": {
        "active_dimensions": list(c.ACTIVE_DESIGN_VARIABLES),
        "bounds": {name: {"lower": v[0], "upper": v[1], "baseline": v[2]} for name, v in c.DESIGN_BOUNDS.items()},
        "held_at_baseline": dict(c.HELD_AT_BASELINE),
        "twist_variable": c.TWIST_VARIABLE,
        "task_condition_space": c.task_condition_space(),
    },
    "primary_arms": {
        "route_a": list(c.ROUTE_A_ARMS),
        "route_b_groups": list(c.ROUTE_B_GROUPS),
        "p5_backends": list(c.P5_BACKENDS),
        "p5_methods": list(c.P5_METHODS),
        "support_k_main": c.SUPPORT_K_MAIN,
        "init_budget_points": c.INIT_BUDGET_POINTS,
        "route_a_budget": c.ROUTE_A_BUDGET,
        "route_b_budget": c.ROUTE_B_BUDGET,
        "de_pso_budget": c.DE_PSO_BUDGET,
        "route_a_checkpoints": list(c.ROUTE_A_CHECKPOINTS),
        "offline_k_diagnostics": list(c.OFFLINE_K_DIAGNOSTICS),
    },
    "model_seeds": list(c.MODEL_SEEDS),
    "ledger_fields": list(c.LEDGER_COUNTERS),
    "storage": {
        "immutable_shard_every_evaluations": 500,
        "immutable_shard_every_minutes": 30,
        "remote_sync_every_evaluations": 2000,
        "remote_sync_every_minutes": 60,
        "pause_dispatch_when_unsynced_over": 2000,
    },
    "statistics": {
        "unit_of_replication": "task",
        "repeat_handling": "平均到任务内，种子不是独立任务",
        "multiplicity": "Holm",
        "interval": "任务级 bootstrap",
        "primary_endpoint_a": "B=64 最好可行 CL 的任务级配对差",
        "primary_endpoint_b": "B=96 内 anytime 面积",
    },
    "physics_validated": False,
    "fuel_burn_kg": None,
    "note_zh": "P0-P7 与 R 共 9 个阶段，合计 100,000 次计费评价；每次评价先登记后结算，失败与超时同样计费且不得免费补齐 K。",
}
out = os.path.join(REPO, "docs", "planning", "cmte_1_budget_and_protocol.json")
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, "w", encoding="utf-8") as handle:
    json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
    handle.write("\n")
print("wrote", out)
print("sum", sum(c.STAGE_BUDGETS.values()), "formulas_ok", report["formulas_ok"])
