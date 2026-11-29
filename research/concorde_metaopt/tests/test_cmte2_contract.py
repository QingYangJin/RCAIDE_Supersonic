"""Zero-aerodynamics tests for the CMTE#2 contract.

These must run in well under a second and must never build a vehicle: they are
the gate that protects the fresh 100,000 evaluation budget from a broken
bookkeeping layer.  Everything asserted here is a promise Issue #18 made before
any CMTE#2 number existed, so a failure means the protocol drifted.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte2 import contract


def test_identity_matches_issue_18():
    assert contract.SCHEMA == "cmte2.contract.v1"
    assert contract.CAMPAIGN_ID == "CMTE2"
    assert contract.ISSUE_NUMBER == 18
    assert contract.BRANCH == "research/cmte-2-advantage-validation"
    assert contract.BASE_SHA == "e8aacf780c12763b7ee8709d1ca1774793981f92"
    assert len(contract.BASE_SHA) == 40


def test_previous_campaign_is_read_only_input():
    # The leftover 2,720 evaluations are explicitly NOT carried over.
    assert contract.PREVIOUS_TOTAL_CHARGED == 97280
    assert contract.PREVIOUS_REMAINING == 2720
    assert contract.PREVIOUS_BRANCH == "research/cmte-1-low-speed-wing"


def test_budget_sums_to_one_hundred_thousand():
    assert contract.validate_budget() == 100000
    assert sum(contract.STAGE_BUDGETS.values()) == 100000


def test_stage_caps_match_the_issue_table():
    expected = {
        "S0": 512,
        "S1": 0,
        "S2": 3072,
        "S3A": 4096,
        "S3B": 9216,
        "S4": 30720,
        "S5": 12288,
        "S6": 20736,
        "S7": 6912,
        "S8": 2048,
        "R": 10400,
    }
    assert dict(contract.STAGE_BUDGETS) == expected
    assert sum(expected.values()) == contract.TOTAL_BUDGET


def test_every_product_factorisation_is_exact():
    for stage, factors in contract.STAGE_FACTORS.items():
        product = 1
        for factor in factors:
            product *= factor
        assert product == contract.STAGE_BUDGETS[stage], stage
    assert set(contract.STAGE_FACTORS) == set(contract.STAGE_BUDGETS) - {"S8", "R"}


def test_s8_and_r_components_sum_to_their_caps():
    s8 = sum(contract._product(v) for v in contract.S8_COMPONENTS.values())
    repairs = sum(contract._product(v) for v in contract.R_COMPONENTS.values())
    assert s8 == contract.STAGE_BUDGETS["S8"] == 2048
    assert repairs == contract.STAGE_BUDGETS["R"] == 10400


def test_s1_is_exactly_zero_by_design():
    """S1 is a development stage on frozen CMTE#1 labels: no solver may run."""
    assert contract.STAGE_BUDGETS["S1"] == 0
    assert contract.STAGE_FACTORS["S1"] == (0,)


def test_budget_report_is_machine_checkable():
    report = contract.validate_budget_report()
    assert report["sum_ok"] is True
    assert report["formulas_ok"] is True
    assert report["total"] == 100000
    assert report["campaign_id"] == "CMTE2"
    assert set(report["stages"]) == set(contract.STAGE_BUDGETS)


def test_budget_summary_carries_reproducibility_identity():
    summary = contract.budget_summary()
    assert summary["base_sha"] == contract.BASE_SHA
    assert summary["branch"] == contract.BRANCH
    assert summary["sum_ok"] is True


def test_aerodynamic_carrier_is_bit_identical_to_cmte1():
    """Issue #18 section 1: the physical task does not change at all."""
    assert contract.MACH == contract1.MACH == 0.2
    assert contract.ALTITUDE_M == contract1.ALTITUDE_M == 0.0
    assert contract.BETA_DEG == contract1.BETA_DEG == 0.0
    assert contract.REFERENCE_AREA_M2 == contract1.REFERENCE_AREA_M2 == 358.25
    assert contract.OBJECTIVE_NAME == contract1.OBJECTIVE_NAME == "CL"
    assert contract.OBJECTIVE_SIGN == contract1.OBJECTIVE_SIGN == -1.0
    assert contract.ACTIVE_DESIGN_VARIABLES == contract1.ACTIVE_DESIGN_VARIABLES
    assert dict(contract.DESIGN_BOUNDS) == dict(contract1.DESIGN_BOUNDS)
    assert dict(contract.HELD_AT_BASELINE) == dict(contract1.HELD_AT_BASELINE)
    assert contract.SOURCE_ALPHA_RANGE == contract1.SOURCE_ALPHA_RANGE == (3.0, 7.0)
    assert contract.SOURCE_TWIST_RANGE == contract1.SOURCE_TWIST_RANGE == (-1.0, 1.0)
    assert contract.FULL_ALPHA_RANGE == contract1.FULL_ALPHA_RANGE == (2.0, 8.0)
    assert contract.FULL_TWIST_RANGE == contract1.FULL_TWIST_RANGE == (-2.0, 2.0)


def test_dataset_shape_matches_the_issue():
    assert contract.N_SOURCE_TASKS == 32
    assert contract.N_VAL_TASKS == 8
    assert contract.N_TEST_TASKS == 24
    assert contract.N_TEST_STRATA == 8
    assert contract.DESIGNS_PER_TASK_P1 == 256
    assert contract.TEST_QUERIES_PER_TASK == 128
    assert contract.N_FOLDS == 4
    assert contract.MODEL_SEEDS == (7, 19, 43, 71, 101)
    assert contract.SUPPORT_K_MAIN == 5
    assert contract.OFFLINE_K_DIAGNOSTICS == (1, 3, 5, 10, 20)


def test_reused_corpus_points_at_the_audited_manifest():
    assert contract.REUSED_P1_MANIFEST_DIGEST == "1d8cc34bd59ad2ce195c22718ab710d2"
    assert contract.REUSED_P1_ROOT == "results/cmte1/p1"
    assert contract.REUSED_P1_ROWS == 10240
    assert contract.REUSED_P1_TASKS == 40
    assert contract.REUSED_P1_ROWS == contract.REUSED_P1_TASKS * contract.DESIGNS_PER_TASK_P1


def test_split_seeds_are_distinct_and_recorded():
    assert contract.CMTE1_SPLIT_SEED == 20261129
    assert contract.CMTE2_SPLIT_SEED == 20261216
    assert contract.CMTE2_SPLIT_SEED != contract.CMTE1_SPLIT_SEED
    assert contract.MIN_CONDITION_SEPARATION == pytest.approx(0.02)
    assert 0.0 < contract.MIN_CONDITION_SEPARATION < 1.0


def test_dev_grids_are_finite_and_preregistered():
    assert contract.INNER_LR_GRID == (1e-3, 3e-3, 1e-2)
    assert contract.INNER_STEPS_GRID == (1, 3, 5, 10)
    assert contract.MAML_STEP_GRID == (400, 2000, 5000)
    assert contract.MAML_STEP_HARD_CAP == 10000
    assert max(contract.MAML_STEP_GRID) < contract.MAML_STEP_HARD_CAP
    assert contract.JT_STEP_GRID == (600, 2000, 5000)
    assert contract.JT_STEP_HARD_CAP == 10000
    assert contract.HIDDEN_GRID == ((64, 64), (32, 32))
    assert contract.MAML_TRAIN_SUPPORT_GRID == (5, 8, 16)
    # section 2.1: the deployment K=5 has to be inside the training grid
    assert contract.SUPPORT_K_MAIN in contract.MAML_TRAIN_SUPPORT_GRID
    assert contract.MIXED_SUPPORT_SETS == ((3, 5, 10, 20), (5,))


def test_fusion_grid_includes_the_flux_free_endpoint():
    assert contract.LAMBDA_GRID == (0.0, 1e-4, 1e-3, 1e-2, 0.1, 1.0)
    assert contract.LAMBDA_BASE_DEFAULT in contract.LAMBDA_GRID
    assert contract.SCALE_FLOOR > 0.0
    assert contract.REJECTION_K_MIN == 3
    assert contract.GATE_TIE_RESOLUTION == 1e-4


def test_route_a_protocol_matches_the_issue():
    assert contract.ROUTE_A_BUDGET == 64
    assert contract.INIT_POINTS == 16
    assert contract.INIT_BASELINE_POINTS + contract.INIT_GUIDED_POINTS + contract.INIT_EXPLORE_POINTS == 16
    assert contract.INIT_GUIDED_POINTS == 8
    assert contract.INIT_EXPLORE_POINTS == 3
    assert contract.CANDIDATE_POOL_SIZE == 2048
    assert contract.ROUTE_A_CHECKPOINTS[0] == 5
    assert contract.ROUTE_A_CHECKPOINTS[-1] == contract.ROUTE_A_BUDGET
    assert tuple(sorted(contract.ROUTE_A_CHECKPOINTS)) == contract.ROUTE_A_CHECKPOINTS


def test_route_b_pool_strictly_exceeds_the_budget():
    """The CMTE#1 defect was candidate_pool == budget; this is the regression."""
    assert contract.ROUTE_B_CANDIDATE_POOL > contract.ROUTE_B_BUDGET
    assert contract.ROUTE_B_CANDIDATE_POOL == 4096
    assert contract.ROUTE_B_BUDGET == 96
    assert contract.ROUTE_B_CHECKPOINTS[-1] == contract.ROUTE_B_BUDGET
    assert contract.ROUTE_B_PREFIX_LENGTH + contract.ROUTE_B_SUFFIX_LENGTH <= contract.ROUTE_B_BUDGET
    assert contract.ROUTE_B_WARMUP_STEPS < contract.ROUTE_B_BUDGET


def test_route_b_groups_are_the_six_the_issue_names():
    assert len(contract.ROUTE_B_GROUPS) == 6
    assert contract.ROUTE_B_GROUPS[0] == "B0_GP_EI_REFERENCE"
    assert contract.ROUTE_B_GROUPS[3] == "B3_CMTE_SCORE_META"
    assert set(contract.ROUTE_B_GROUPS) == set(contract.ROUTE_B_GROUP_DESCRIPTIONS_ZH)
    assert contract.AB_GROUPS == ("A0_B0", "A1_B0", "A0_B1", "A1_B1")
    assert contract.AB_NEW_GROUPS == ("A1_B0", "A1_B1")
    for group in contract.AB_NEW_GROUPS:
        assert group in contract.AB_GROUPS


def test_route_a_arms_are_exactly_the_four_the_issue_names():
    assert contract.ROUTE_A_ARMS == (
        "SOBOL_BO",
        "COND_JT_BO",
        "COND_MAML_BO",
        "CMTE_V2_BO",
    )
    assert contract.ARM_CMTE == "CMTE_V2_BO"
    # section 0: no double-JT or extra ensemble arm this round
    assert len(contract.ROUTE_A_ARMS) == 4
    for stale in ("TWO_JT_GATED_RANK", "PAPER_INSPIRED_STACKING"):
        assert stale not in contract.ROUTE_A_ARMS


def test_acceptance_thresholds_are_frozen_before_confirmatory_data():
    assert contract.PRIMARY_TASKS_A == 24
    assert contract.PRIMARY_TASKS_B == 12
    assert contract.BOOTSTRAP_RESAMPLES == 4000
    assert contract.PERMUTATION_RESAMPLES == 4000
    assert contract.ALPHA_LEVEL == 0.05
    assert contract.MEANINGFUL_ANYTIME_AREA == pytest.approx(2.0e-3)
    assert contract.NONINFERIORITY_MARGIN_BEST_CL == pytest.approx(5.0e-4)
    assert contract.CONCLUSIONS == (
        "POSITIVE",
        "PARTIAL",
        "NO_EVIDENCE",
        "NEGATIVE_TRANSFER",
        "IMPLEMENTATION_INCOMPLETE",
    )


def test_status_vocabulary_is_shared_with_cmte1():
    assert contract.VALID_STATUSES == (contract.STATUS_VALID,) == contract1.VALID_STATUSES
    assert contract.STATUS_VALID == "VALID"
    assert contract.EVIDENCE_SCOPE == "RCAIDE_VLM_INTERNAL_ONLY"
    assert contract.PHYSICS_VALIDATED is False


def test_shard_and_sync_limits_match_the_issue():
    assert contract.LOCAL_SHARD_MAX_EVALUATIONS == 500
    assert contract.LOCAL_SHARD_MAX_MINUTES == 30
    assert contract.REMOTE_SYNC_MAX_EVALUATIONS == 2000
    assert contract.REMOTE_SYNC_MAX_MINUTES == 60
    assert contract.DISPATCH_PAUSE_UNSYNCED == 2000


def test_condition_space_helper_reports_the_frozen_boxes():
    space = contract.task_condition_space()
    assert space["source_alpha_deg"] == [3.0, 7.0]
    assert space["source_twist_deg"] == [-1.0, 1.0]
    assert space["full_alpha_deg"] == [2.0, 8.0]
    assert space["full_twist_deg"] == [-2.0, 2.0]


def test_contract_import_is_aerodynamics_free():
    """Importing the contract must not pull in RCAIDE, OpenVSP or torch.

    Checked in a fresh interpreter: other test modules in the same pytest session
    legitimately import torch, so an in-process check would only measure import
    order rather than what the contract itself needs.
    """
    probe = (
        "import sys\n"
        "import research.concorde_metaopt.cmte2.contract as contract\n"
        "bad = [name for name in ('RCAIDE', 'openvsp', 'torch') if name in sys.modules]\n"
        "print(','.join(bad))\n"
        "raise SystemExit(1 if bad else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], cwd=REPO_ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
