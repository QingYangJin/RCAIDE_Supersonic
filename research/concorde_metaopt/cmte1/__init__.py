"""CMTE#1: jointly-conditioned dual-expert transfer ensemble (Issue #17).

See docs/planning/cmte_1_execution.md for the frozen protocol and
research/concorde_metaopt/cmte1/ for the implementation modules.
"""

from .contract import CAMPAIGN_ID, ISSUE_NUMBER, TOTAL_BUDGET  # noqa: F401

__all__ = ["CAMPAIGN_ID", "ISSUE_NUMBER", "TOTAL_BUDGET"]
