"""CMTE#2 campaign contract: identities, budgets, seeds and acceptance thresholds.

This module is data + assertions only.  Importing it must never import RCAIDE,
OpenVSP, torch or start any solver, so the plan document, the budget JSON, the
ledger and the tests all read one copy of every number Issue #18 promises.

Status discipline
-----------------
DISPATCHED : the issue exists, nothing has been run on this machine.
RUNNING / COMPLETED : only when this worktree holds actual evidence.
S1 is a zero-aerodynamic-cost stage: its cap is exactly 0, which is a promise,
not an oversight.  Every charged evaluation in this campaign is an RCAIDE VLM
call or an offline bank lookup pre-registered in the stage table below.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

SCHEMA = 'cmte2.contract.v1'

CAMPAIGN_ID = 'CMTE2'
ISSUE_NUMBER = 18
ISSUE_URL = 'https://github.com/QingYangJin/RCAIDE_Supersonic/issues/18'
REPO = 'QingYangJin/RCAIDE_Supersonic'
BRANCH = 'research/cmte-2-advantage-validation'
BASE_SHA = 'e8aacf780c12763b7ee8709d1ca1774793981f92'
# The CMTE#1 campaign is read-only input here; nothing in this package writes it.
PREVIOUS_BRANCH = 'research/cmte-1-low-speed-wing'
PREVIOUS_TOTAL_CHARGED = 97280
PREVIOUS_REMAINING = 2720  # explicitly NOT carried over (Issue #18 section 0)

# --------------------------------------------------------------------------
# Budget (Issue #18 section 5).  An attempt cap, never a promise, and never a
# reason to re-run a stage just to spend the remainder.
# --------------------------------------------------------------------------
STAGE_BUDGETS: Dict[str, int] = {
    'S0': 512,
    'S1': 0,
    'S2': 3072,
    'S3A': 4096,
    'S3B': 9216,
    'S4': 30720,
    'S5': 12288,
    'S6': 20736,
    'S7': 6912,
    'S8': 2048,
    'R': 10400,
}
TOTAL_BUDGET = 100000

STAGE_DESCRIPTIONS_ZH: Dict[str, str] = {
    'S0': '原任务/evaluator 回归、必要数值冒烟',
    'S1': '旧 source/val 复用、元训练与融合开发（零气动成本）',
    'S2': '24 个新测试任务 x 128 个封存 query',
    'S3A': '8 val x 4 臂 x 2 重复 x 64（路线A 开发验证）',
    'S3B': '8 val x 6 组 x 2 重复 x 96（路线B 开发验证）',
    'S4': 'A 主实验：24 新 test x 4 臂 x 5 配对重复 x 64',
    'S5': 'DE/PSO：6 新 test x 2 后端 x 4 臂 x 2 重复 x 128',
    'S6': 'B 主实验：12 新 test x 6 组 x 3 重复 x 96',
    'S7': 'A x B 另两组：12 x 2 x 3 x 96（复用 S6 匹配组）',
    'S8': '基准/最终候选/随机边界，多格架复验及几何',
    'R': '预登记修复、补采与必要复验',
}

STAGE_FORMULAS: Dict[str, str] = {
    'S0': 'regression + numeric smoke (pre-registered line items)',
    'S1': 'zero charged evaluations (reuses frozen source/val labels)',
    'S2': '24*128',
    'S3A': '8*4*2*64',
    'S3B': '8*6*2*96',
    'S4': '24*4*5*64',
    'S5': '6*2*4*2*128',
    'S6': '12*6*3*96',
    'S7': '12*2*3*96',
    'S8': 'sum of pre-registered verification components',
    'R': 'sum of pre-registered repair purposes',
}

# Product factorisations, machine checked against the caps above.
STAGE_FACTORS: Dict[str, Tuple[int, ...]] = {
    'S0': (512,),
    'S1': (0,),
    'S2': (24, 128),
    'S3A': (8, 4, 2, 64),
    'S3B': (8, 6, 2, 96),
    'S4': (24, 4, 5, 64),
    'S5': (6, 2, 4, 2, 128),
    'S6': (12, 6, 3, 96),
    'S7': (12, 2, 3, 96),
}

# S8 and R are sums of named components; each component is itself a product.
S8_COMPONENTS: Dict[str, Tuple[int, ...]] = {
    'ARM_BEST_MULTI_LATTICE': (24, 4, 2),        # 192
    'BASELINE_MULTI_LATTICE': (24, 3),           # 72
    'FINAL_CANDIDATE_GEOMETRY': (24, 2),         # 48
    'RANDOM_BOUNDARY': (24, 16, 2),              # 768
    'BOUNDARY_CORNERS': (24, 16),                # 384
    'DETERMINISM_REPEAT': (24, 4, 2),            # 192
    'CROSS_LATTICE_EXTRA': (24, 4, 4),           # 384
    'SPOT_CHECK_GEOMETRY': (8,),                 # 8
}
R_COMPONENTS: Dict[str, Tuple[int, ...]] = {
    'FAILED_ATTEMPT_REPLACEMENT': (2048,),
    'MECHANISM_DEVELOPMENT': (3072,),
    'NUMERIC_REPAIR_REVERIFICATION': (1536,),
    'S2_QUERY_GAP_FILL': (1024,),
    'S4_PAIRING_GAP': (1536,),
    'FINAL_REPLICATION': (1184,),
}

# --------------------------------------------------------------------------
# Ledger counters: same vocabulary as CMTE#1 so the two campaigns stay
# comparable, plus the CMTE#2 specific counters the issue asks us to log.
# --------------------------------------------------------------------------
LEDGER_COUNTERS: Tuple[str, ...] = (
    'evaluation_attempts_charged',
    'fresh_solver_evaluations',
    'unique_task_design_lattice_attempts',
    'valid_unique_labels',
    'solver_internal_calls',
    'cache_hits',
    'failed_attempts',
    'offline_bank_lookups',
    'training_wall_seconds',
    'adaptation_wall_seconds',
    'total_wall_seconds',
)
# Wall clock buckets use the same names the CMTE1 evaluator emits ("solver" and
# "total" per aerodynamic attempt), so a shared evaluator can settle into this
# ledger without a translation layer that could silently drop a duration.
WALL_COUNTERS = ('training', 'adaptation', 'solver', 'total')

# --------------------------------------------------------------------------
# Aerodynamic carrier: identical to CMTE#1 on purpose (Issue #18 section 1).
# Nothing in this round may hide task conditions, add noise or move the target.
# --------------------------------------------------------------------------
MACH = 0.2
ALTITUDE_M = 0.0
BETA_DEG = 0.0
REFERENCE_AREA_M2 = 358.25
OBJECTIVE_NAME = 'CL'
OBJECTIVE_SIGN = -1.0

ACTIVE_DESIGN_VARIABLES: Tuple[str, ...] = (
    'aspect_ratio',
    'sweep_1',
    'span_location_2',
    'chord_ratio_2',
)
DESIGN_BOUNDS: Dict[str, Tuple[float, float, float]] = {
    # name: (lower, upper, 12D baseline) -- frozen, inherited verbatim
    'aspect_ratio': (1.50, 2.20, 1.83),
    'sweep_1': (62.0, 72.0, 67.0),
    'span_location_2': (0.35, 0.58, 0.480469),
    'chord_ratio_2': (0.30, 0.50, 0.408284),
}
HELD_AT_BASELINE: Dict[str, float] = {
    'wing_area': 358.25,
    'sweep_2': 48.0,
    'sweep_3': 71.0,
    'span_location_3': 0.945313,
    'chord_ratio_3': 0.130178,
    'vertical_tail_area': 33.91,
    'vertical_tail_sweep_delta': 0.0,
    'fuselage_length': 61.66,
    'fuselage_fineness': 4.30,
    'fuselage_height_width_ratio': 1.152778,
}

SOURCE_ALPHA_RANGE = (3.0, 7.0)
SOURCE_TWIST_RANGE = (-1.0, 1.0)
FULL_ALPHA_RANGE = (2.0, 8.0)
FULL_TWIST_RANGE = (-2.0, 2.0)
TWIST_VARIABLE = 'fixed_spanwise_twist_deg'

# --------------------------------------------------------------------------
# Dataset shape.  source/val are reused verbatim from the audited CMTE#1 P1
# corpus; only the 24 test tasks are new physical conditions (section 1).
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
OFFLINE_K_DIAGNOSTICS: Tuple[int, ...] = (1, 3, 5, 10, 20)

# New condition set.  A different seed from CMTE#1 and a hard minimum distance
# from every old test condition keep the confirmatory set physically new.
CMTE1_SPLIT_SEED = 20261129
CMTE2_SPLIT_SEED = 20261216  # chosen on condition geometry only (see split.validate_split)
MIN_CONDITION_SEPARATION = 0.02  # normalised units, see split.py

# Reproducibility of the reused corpus (Issue #18 section 7 asks for it).
REUSED_P1_MANIFEST_DIGEST = '1d8cc34bd59ad2ce195c22718ab710d2'
REUSED_P1_ROOT = 'results/cmte1/p1'
REUSED_P1_ROWS = 10240
REUSED_P1_TASKS = 40

# --------------------------------------------------------------------------
# S1 development grids (section 2.1).  Finite by construction: the campaign
# may not grow a grid after seeing a validation number.
# --------------------------------------------------------------------------
INNER_LR_GRID: Tuple[float, ...] = (1e-3, 3e-3, 1e-2)
INNER_STEPS_GRID: Tuple[int, ...] = (1, 3, 5, 10)
MAML_STEP_GRID: Tuple[int, ...] = (400, 2000, 5000)
MAML_STEP_HARD_CAP = 10000
JT_STEP_GRID: Tuple[int, ...] = (600, 2000, 5000)
JT_STEP_HARD_CAP = 10000
HIDDEN_GRID: Tuple[Tuple[int, ...], ...] = ((64, 64), (32, 32))
MAML_TRAIN_SUPPORT_GRID: Tuple[int, ...] = (5, 8, 16)  # 5 is the deployment K
MIXED_SUPPORT_SETS: Tuple[Tuple[int, ...], ...] = ((3, 5, 10, 20), (5,))

# --------------------------------------------------------------------------
# CMTE-v2 fusion (section 2.2)
# --------------------------------------------------------------------------
LAMBDA_GRID: Tuple[float, ...] = (0.0, 1e-4, 1e-3, 1e-2, 0.1, 1.0)
LAMBDA_BASE_DEFAULT = 1e-3
SCALE_FLOOR = 1e-3          # s_train floor, in CL units
REJECTION_K_MIN = 3         # effective support below this falls back to JT
GATE_TEMPERATURE_GRID: Tuple[float, ...] = (0.01, 0.05, 0.2)
GATE_RANK_WEIGHT_GRID: Tuple[float, ...] = (0.0, 0.1, 0.25, 0.5)
GATE_TIE_RESOLUTION = 1e-4
GATE_TOPK_GRID: Tuple[int, ...] = (4, 8)

# Route A (section 3)
ROUTE_A_BUDGET = 64
ROUTE_A_CHECKPOINTS: Tuple[int, ...] = (5, 8, 16, 32, 64)
INIT_POINTS = 16
INIT_GUIDED_POINTS = 8
INIT_EXPLORE_POINTS = 3
INIT_BASELINE_POINTS = 5   # K=5 support, includes the real task baseline
CANDIDATE_POOL_SIZE = 2048
MIN_INIT_DIVERSITY = 0.10

# Route B (section 4)
ROUTE_B_BUDGET = 96
ROUTE_B_CHECKPOINTS: Tuple[int, ...] = (16, 32, 48, 64, 80, 96)
ROUTE_B_CANDIDATE_POOL = 4096   # strictly greater than the budget
ROUTE_B_WARMUP_STEPS = 8
ROUTE_B_PREFIX_LENGTH = 16      # independent prefix trajectory for the inner update
ROUTE_B_SUFFIX_LENGTH = 32      # independent suffix trajectory for the outer return
ROUTE_B_META_TASKS = 24
ROUTE_B_TEMPERATURE = 1.0
ROUTE_B_ACTION_SET = 64        # candidates offered to the policy at one step, sampled from the unused pool
ROUTE_B_MODEL_BONUS = 0.05     # logit scale of the standardised expert score

DE_PSO_BUDGET = 128

# --------------------------------------------------------------------------
# Arms and groups
# --------------------------------------------------------------------------
ARM_SOBOL = 'SOBOL_BO'
ARM_COND_JT = 'COND_JT_BO'
ARM_COND_MAML = 'COND_MAML_BO'
ARM_CMTE = 'CMTE_V2_BO'
ROUTE_A_ARMS: Tuple[str, ...] = (ARM_SOBOL, ARM_COND_JT, ARM_COND_MAML, ARM_CMTE)
# CMTE#1 arm names, only so the old results can be read as history.
ARM_HISTORY: Tuple[str, ...] = ('SOBOL', 'COND_JT', 'COND_MAML', 'EQUAL_JT_MAML',
                                 'PAPER_INSPIRED_STACKING', 'TWO_JT_GATED_RANK', 'CMTE')

ROUTE_B_GROUPS: Tuple[str, ...] = (
    'B0_GP_EI_REFERENCE',
    'B1_JT_SCORE_META',
    'B2_MAML_SCORE_META',
    'B3_CMTE_SCORE_META',
    'B4_CMTE_SCORE_SUPERVISED',
    'B5_CMTE_SCORE_FROZEN_META',
)
ROUTE_B_GROUP_DESCRIPTIONS_ZH: Dict[str, str] = {
    'B0_GP_EI_REFERENCE': '固定 GP-EI 参考：无学习评分，同预算同候选池',
    'B1_JT_SCORE_META': 'JT 评分 + 同协议元采集',
    'B2_MAML_SCORE_META': 'MAML 评分 + 同协议元采集',
    'B3_CMTE_SCORE_META': 'CMTE 评分 + 同协议元采集（主臂）',
    'B4_CMTE_SCORE_SUPERVISED': 'CMTE 评分 + 无元目标的监督采集策略',
    'B5_CMTE_SCORE_FROZEN_META': 'CMTE 评分 + 冻结元策略（关闭目标适应）',
}

AB_GROUPS: Tuple[str, ...] = (
    'A0_B0',
    'A1_B0',
    'A0_B1',
    'A1_B1',
)
AB_NEW_GROUPS: Tuple[str, ...] = (
    'A1_B0',
    'A1_B1',
)

# --------------------------------------------------------------------------
# Acceptance (section 6).  Thresholds are frozen here BEFORE any confirmatory
# test number exists; a later edit is a protocol violation, not a tweak.
# --------------------------------------------------------------------------
PRIMARY_TASKS_A = 24
PRIMARY_TASKS_B = 12
BOOTSTRAP_RESAMPLES = 4000
PERMUTATION_RESAMPLES = 4000
ALPHA_LEVEL = 0.05
# Practical-significance floor on the normalised anytime area.  A positive mean
# smaller than this is reported as a tie, not as an engineering advantage.
MEANINGFUL_ANYTIME_AREA = 2.0e-3
# Non-inferiority margin on the B=64 best feasible CL (CL units).
NONINFERIORITY_MARGIN_BEST_CL = 5.0e-4

CONCLUSIONS: Tuple[str, ...] = ('POSITIVE', 'PARTIAL', 'NO_EVIDENCE',
                                'NEGATIVE_TRANSFER', 'IMPLEMENTATION_INCOMPLETE')

# --------------------------------------------------------------------------
# Status vocabulary shared with the CMTE#1 evaluator (same physical pipeline).
# --------------------------------------------------------------------------
STATUS_VALID = 'VALID'
STATUS_GEOMETRY_INVALID = 'GEOMETRY_INVALID'
STATUS_GEOMETRY_MISMATCH = 'GEOMETRY_MISMATCH'
STATUS_SOLVER_FAILED = 'SOLVER_FAILED'
STATUS_NON_FINITE = 'NON_FINITE_RESPONSE'
STATUS_AREA_MISMATCH = 'AREA_MISMATCH'
STATUS_OUT_OF_DOMAIN = 'OUT_OF_DOMAIN'
STATUS_ERROR = 'ERROR'
VALID_STATUSES = (STATUS_VALID,)

EVIDENCE_SCOPE = 'RCAIDE_VLM_INTERNAL_ONLY'
PHYSICS_VALIDATED = False

LOCAL_SHARD_MAX_EVALUATIONS = 500
LOCAL_SHARD_MAX_MINUTES = 30
REMOTE_SYNC_MAX_EVALUATIONS = 2000
REMOTE_SYNC_MAX_MINUTES = 60
DISPATCH_PAUSE_UNSYNCED = 2000


def _product(values) -> int:
    total = 1
    for value in values:
        total *= int(value)
    return total


def validate_budget() -> int:
    """Assert the stage table sums to 100,000 and every factorisation matches."""
    total = sum(STAGE_BUDGETS.values())
    if total != TOTAL_BUDGET:
        raise AssertionError(
            'CMTE2 stage budgets sum to %d, contract says %d' % (total, TOTAL_BUDGET)
        )
    for stage, cap in STAGE_BUDGETS.items():
        if not isinstance(cap, int) or cap < 0:
            raise AssertionError('stage %s has a negative or non-integer cap %r' % (stage, cap))
    for stage, factors in STAGE_FACTORS.items():
        if _product(factors) != STAGE_BUDGETS[stage]:
            raise AssertionError(
                'stage %s factors %r multiply to %d but the cap is %d'
                % (stage, factors, _product(factors), STAGE_BUDGETS[stage])
            )
    if sum(_product(v) for v in S8_COMPONENTS.values()) != STAGE_BUDGETS["S8"]:
        raise AssertionError('S8 components do not sum to the S8 cap')
    if sum(_product(v) for v in R_COMPONENTS.values()) != STAGE_BUDGETS["R"]:
        raise AssertionError('R components do not sum to the R cap')
    return total


def validate_budget_report() -> Dict[str, object]:
    """validate_budget() as data, for documents, receipts and the ledger."""
    total = validate_budget()
    return {
        'campaign_id': CAMPAIGN_ID,
        'issue_number': ISSUE_NUMBER,
        'stages': dict(STAGE_BUDGETS),
        'factors': {stage: list(values) for stage, values in STAGE_FACTORS.items()},
        's8_components': {name: list(v) for name, v in S8_COMPONENTS.items()},
        'r_components': {name: list(v) for name, v in R_COMPONENTS.items()},
        'total': total,
        'sum_ok': total == TOTAL_BUDGET,
        'formulas_ok': all(
            _product(values) == STAGE_BUDGETS[stage]
            for stage, values in STAGE_FACTORS.items()
        ),
    }


def budget_summary() -> Dict[str, object]:
    total = validate_budget()
    return {
        'campaign_id': CAMPAIGN_ID,
        'issue_number': ISSUE_NUMBER,
        'base_sha': BASE_SHA,
        'branch': BRANCH,
        'stages': dict(STAGE_BUDGETS),
        'formulas': dict(STAGE_FORMULAS),
        'total': total,
        'sum_ok': total == TOTAL_BUDGET,
    }


def task_condition_space() -> Dict[str, object]:
    return {
        'source_alpha_deg': list(SOURCE_ALPHA_RANGE),
        'source_twist_deg': list(SOURCE_TWIST_RANGE),
        'full_alpha_deg': list(FULL_ALPHA_RANGE),
        'full_twist_deg': list(FULL_TWIST_RANGE),
        'note_zh': '条件域与 CMTE#1 完全一致；仅测试任务条件组合是新的。',
    }
