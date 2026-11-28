"""CMTE#1 campaign contract: identities, budgets, task conditions, design subspace.

This module is data + assertions only.  Importing it must never import RCAIDE,
OpenVSP, torch or start any solver.  Every number that the campaign promises in
Issue #17 lives here exactly once so that the plan document, the budget JSON, the
ledger and the tests all read the same constants.

Status discipline
-----------------
PUBLISHED / DISPATCHED  : the issue exists, nothing has been run on this machine.
RUNNING / COMPLETED     : only when this worktree holds actual evidence.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

SCHEMA = "cmte1.contract.v1"

CAMPAIGN_ID = "CMTE1"
ISSUE_NUMBER = 17
ISSUE_URL = "https://github.com/QingYangJin/RCAIDE_Supersonic/issues/17"
REPO = "QingYangJin/RCAIDE_Supersonic"
BRANCH = "research/cmte-1-low-speed-wing"
BASE_SHA = "e60f481bc0c796aeddb6dc6838761169f7e5dcd4"
BASE_PARENT_SHA = "4e8876636d5815ceffb096101639b63a3743bd56"
UPSTREAM_ISSUE = 16

# --------------------------------------------------------------------------
# Budget (Issue #17 section 7).  This is an attempt cap, never a promise.
# --------------------------------------------------------------------------
STAGE_BUDGETS: Dict[str, int] = {
    "P0": 1024,
    "P1": 10240,
    "P2": 3072,
    "P3": 3584,
    "P4": 53760,
    "P5": 9216,
    "P6": 13824,
    "P7": 1536,
    "R": 3744,
}
TOTAL_BUDGET = 100000

STAGE_DESCRIPTIONS_ZH: Dict[str, str] = {
    "P0": "低速固定迎角评价器、格架、几何与任务响应 pilot（含冒烟/定标）",
    "P1": "(32 source + 8 val) x 256 预注册设计",
    "P2": "24 test x 128 封存 query",
    "P3": "8 val x 7 方法 x 2 配对重复 x 32 在线评价（开发验证）",
    "P4": "路线A：24 test x 7 方法 x 5 配对重复 x 64",
    "P5": "DE/PSO：6 test x 2 后端 x 3 方法 x 2 重复 x 128",
    "P6": "路线B：12 test x 6 方法 x 2 重复 x 96",
    "P7": "各臂基准/候选、随机/边界独立数值复验",
    "R": "事前登记的修复、失败补采、机制开发/复验",
}

STAGE_FORMULAS: Dict[str, str] = {
    "P0": "solver+geometry+lattice+tasks pilot (smoke and calibration included)",
    "P1": "32*256+8*256",
    "P2": "24*128",
    "P3": "8*7*2*32",
    "P4": "24*7*5*64",
    "P5": "6*2*3*2*128",
    "P6": "12*6*2*96",
    "P7": "independent numeric re-verification (pre-registered)",
    "R": "pre-registered repairs, failed-attempt replacement, mechanism development",
}


# --------------------------------------------------------------------------
# Ledger counters required verbatim by Issue #17 section 7.
# --------------------------------------------------------------------------
LEDGER_COUNTERS: Tuple[str, ...] = (
    "evaluation_attempts_charged",
    "fresh_solver_evaluations",
    "unique_task_design_lattice_attempts",
    "valid_unique_labels",
    "solver_internal_calls",
    "cache_hits",
    "failed_attempts",
    "offline_bank_lookups",
    "training_wall_seconds",
    "adaptation_wall_seconds",
    "total_wall_seconds",
)
WALL_COUNTERS = ("training_wall_seconds", "adaptation_wall_seconds", "total_wall_seconds")

# --------------------------------------------------------------------------
# Low-speed carrier (Issue #17 section 5.1)
# --------------------------------------------------------------------------
MACH = 0.2
ALTITUDE_M = 0.0
BETA_DEG = 0.0
REFERENCE_AREA_M2 = 358.25  # reference AND actual wing area are frozen here
OBJECTIVE_NAME = "CL"  # maximize CL, the interface returns -CL
OBJECTIVE_SIGN = -1.0

# 4D active search subspace; the remaining 12D schema stays for provenance.
ACTIVE_DESIGN_VARIABLES: Tuple[str, ...] = (
    "aspect_ratio",
    "sweep_1",
    "span_location_2",
    "chord_ratio_2",
)

DESIGN_BOUNDS: Dict[str, Tuple[float, float, float]] = {
    # name: (lower, upper, 12D baseline)
    "aspect_ratio": (1.50, 2.20, 1.83),
    "sweep_1": (62.0, 72.0, 67.0),
    "span_location_2": (0.35, 0.58, 0.480469),
    "chord_ratio_2": (0.30, 0.50, 0.408284),
}

# Everything outside the active subspace is pinned to the frozen 12D baseline.
HELD_AT_BASELINE: Dict[str, float] = {
    "wing_area": 358.25,
    "sweep_2": 48.0,
    "sweep_3": 71.0,
    "span_location_3": 0.945313,
    "chord_ratio_3": 0.130178,
    "vertical_tail_area": 33.91,
    "vertical_tail_sweep_delta": 0.0,
    "fuselage_length": 61.66,
    "fuselage_fineness": 4.30,
    "fuselage_height_width_ratio": 1.152778,
}

# Task conditions (Issue #17 section 5.1).  These are PROPOSALS pending P0
# validation, not a physical flight envelope.
SOURCE_ALPHA_RANGE = (3.0, 7.0)
SOURCE_TWIST_RANGE = (-1.0, 1.0)
FULL_ALPHA_RANGE = (2.0, 8.0)
FULL_TWIST_RANGE = (-2.0, 2.0)
TWIST_VARIABLE = "fixed_spanwise_twist_deg"

# --------------------------------------------------------------------------
# Dataset shape (Issue #17 section 6)
# --------------------------------------------------------------------------
N_SOURCE_TASKS = 32
N_VAL_TASKS = 8
N_TEST_TASKS = 24
N_TEST_STRATA = 8  # in-domain / near-offset / far-offset
DESIGNS_PER_TASK_P1 = 256
TEST_QUERIES_PER_TASK = 128
N_FOLDS = 4
MODEL_SEEDS: Tuple[int, ...] = (7, 19, 43, 71, 101)
SUPPORT_K_MAIN = 5
INIT_BUDGET_POINTS = 16
ROUTE_A_BUDGET = 64      # total evaluations per trajectory, initialisation included
ROUTE_B_BUDGET = 96      # anytime area horizon
DE_PSO_BUDGET = 128
ROUTE_A_CHECKPOINTS = (5, 8, 16, 32, 64)
OFFLINE_K_DIAGNOSTICS = (1, 3, 5, 10, 20)

ARM_SOBOL = "SOBOL"
ARM_COND_JT = "COND_JT"
ARM_COND_MAML = "COND_MAML"
ARM_EQUAL_JT_MAML = "EQUAL_JT_MAML"
ARM_PAPER_INSPIRED_STACKING = "PAPER_INSPIRED_STACKING"
ARM_TWO_JT_GATED_RANK = "TWO_JT_GATED_RANK"
ARM_CMTE = "CMTE"

ROUTE_A_ARMS: Tuple[str, ...] = (
    ARM_SOBOL,
    ARM_COND_JT,
    ARM_COND_MAML,
    ARM_EQUAL_JT_MAML,
    ARM_PAPER_INSPIRED_STACKING,
    ARM_TWO_JT_GATED_RANK,
    ARM_CMTE,
)
ROUTE_B_GROUPS: Tuple[str, ...] = (
    "A0_B0",
    "A1_B0",
    "A0_B1",
    "A1_B1",
    "A1_B1_NO_TARGET_POLICY_ADAPTATION",
    "A1_SUPERVISED_POLICY_WITHOUT_META_OBJECTIVE",
)
P5_METHODS: Tuple[str, ...] = ("SOBOL", "COND_JT", "CMTE")
P5_BACKENDS: Tuple[str, ...] = ("DE", "PSO")

# --------------------------------------------------------------------------
# Status vocabulary shared by the evaluator and the ledger
# --------------------------------------------------------------------------
STATUS_VALID = "VALID"
STATUS_GEOMETRY_INVALID = "GEOMETRY_INVALID"
STATUS_GEOMETRY_MISMATCH = "GEOMETRY_MISMATCH"
STATUS_SOLVER_FAILED = "SOLVER_FAILED"
STATUS_NON_FINITE = "NON_FINITE_RESPONSE"
STATUS_AREA_MISMATCH = "AREA_MISMATCH"
STATUS_OUT_OF_DOMAIN = "OUT_OF_DOMAIN"
STATUS_ERROR = "ERROR"

VALID_STATUSES = (STATUS_VALID,)
COUNTED_FAILURE_STATUSES = (
    STATUS_GEOMETRY_INVALID,
    STATUS_GEOMETRY_MISMATCH,
    STATUS_SOLVER_FAILED,
    STATUS_NON_FINITE,
    STATUS_AREA_MISMATCH,
    STATUS_OUT_OF_DOMAIN,
    STATUS_ERROR,
)

# --------------------------------------------------------------------------
# Storage discipline (Issue #17 section 11)
# --------------------------------------------------------------------------
LOCAL_SHARD_MAX_EVALUATIONS = 500
LOCAL_SHARD_MAX_MINUTES = 30
REMOTE_SYNC_MAX_EVALUATIONS = 2000
REMOTE_SYNC_MAX_MINUTES = 60
DISPATCH_PAUSE_UNSYNCED = 2000

EVIDENCE_SCOPE = "RCAIDE_VLM_INTERNAL_ONLY"
PHYSICS_VALIDATED = False


# Machine-checkable arithmetic behind each stage cap.  Issue #17 section 7 lists
# the multiplicands; these tuples are the same numbers in executable form, so a
# typo in either place fails a test instead of quietly changing the plan.
STAGE_FACTORS: Dict[str, Tuple[int, ...]] = {
    "P1": (N_SOURCE_TASKS + N_VAL_TASKS, DESIGNS_PER_TASK_P1),
    "P2": (N_TEST_TASKS, TEST_QUERIES_PER_TASK),
    "P3": (N_VAL_TASKS, len(ROUTE_A_ARMS), 2, 32),
    "P4": (N_TEST_TASKS, len(ROUTE_A_ARMS), len(MODEL_SEEDS), ROUTE_A_BUDGET),
    "P5": (6, len(P5_BACKENDS), len(P5_METHODS), 2, DE_PSO_BUDGET),
    "P6": (12, len(ROUTE_B_GROUPS), 2, ROUTE_B_BUDGET),
}


def _product(values) -> int:
    total = 1
    for value in values:
        total *= int(value)
    return total


def validate_budget() -> int:
    """Assert the stage table sums to the declared 100,000 cap and return it."""
    total = sum(STAGE_BUDGETS.values())
    if total != TOTAL_BUDGET:
        raise AssertionError(
            "CMTE1 stage budgets sum to %d, contract says %d" % (total, TOTAL_BUDGET)
        )
    for stage, cap in STAGE_BUDGETS.items():
        if not isinstance(cap, int) or cap <= 0:
            raise AssertionError("stage %s has non-positive cap %r" % (stage, cap))
    for stage, factors in STAGE_FACTORS.items():
        product = _product(factors)
        if product != STAGE_BUDGETS[stage]:
            raise AssertionError(
                "stage %s factors %r multiply to %d but the cap is %d"
                % (stage, factors, product, STAGE_BUDGETS[stage])
            )
    return total


def validate_budget_report() -> Dict[str, object]:
    """validate_budget() as data, for documents, receipts and the ledger."""
    total = validate_budget()
    return {
        "stages": dict(STAGE_BUDGETS),
        "factors": {stage: list(values) for stage, values in STAGE_FACTORS.items()},
        "total": total,
        "sum_ok": total == TOTAL_BUDGET,
        "formulas_ok": all(
            _product(values) == STAGE_BUDGETS[stage]
            for stage, values in STAGE_FACTORS.items()
        ),
    }


def budget_summary() -> Dict[str, object]:
    """Machine-checkable budget summary used by the plan doc and the receipt."""
    total = validate_budget()
    return {
        "campaign_id": CAMPAIGN_ID,
        "issue_number": ISSUE_NUMBER,
        "base_sha": BASE_SHA,
        "branch": BRANCH,
        "stages": dict(STAGE_BUDGETS),
        "formulas": dict(STAGE_FORMULAS),
        "total": total,
        "sum_ok": total == TOTAL_BUDGET,
    }


def task_condition_space() -> Dict[str, object]:
    return {
        "source_alpha_deg": list(SOURCE_ALPHA_RANGE),
        "source_twist_deg": list(SOURCE_TWIST_RANGE),
        "full_alpha_deg": list(FULL_ALPHA_RANGE),
        "full_twist_deg": list(FULL_TWIST_RANGE),
        "note_zh": "候选任务条件域，待 P0 数值与响应验证后冻结；不是已证实物理包线。",
    }
