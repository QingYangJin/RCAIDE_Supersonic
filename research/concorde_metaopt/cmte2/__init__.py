"""CMTE#2: advantage validation for the CMTE dual-expert fusion (Issue #18).

The aerodynamic task, the design subspace and the source/val corpus are inherited
verbatim from the audited CMTE#1 campaign.  What changes is the science: this
round compares CMTE against *basic* Full MAML and *basic* JT only, with the
fusion made scale-consistent and able to reject a weak expert.

See docs/planning/cmte_2_execution.md for the frozen protocol.
"""

from .contract import CAMPAIGN_ID, ISSUE_NUMBER, TOTAL_BUDGET  # noqa: F401

__all__ = ["CAMPAIGN_ID", "ISSUE_NUMBER", "TOTAL_BUDGET"]
