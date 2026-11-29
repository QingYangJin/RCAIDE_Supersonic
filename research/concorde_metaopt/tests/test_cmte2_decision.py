"""Tests for the frozen CMTE2 conclusion cascade (preregistration v1 section 4.4)."""

from __future__ import annotations

import pytest

from research.concorde_metaopt.cmte2 import contract, decision


def _block(mean, p_holm, lower=None):
    payload = {"mean_difference": float(mean), "p_value_holm": float(p_holm)}
    if lower is not None:
        payload["bootstrap"] = {"lower": float(lower), "upper": 1.0, "mean_difference": float(mean)}
    return payload


def _family(anytime_a, anytime_b, best_a=0.0, best_b=0.0, *, p_a=0.001, p_b=0.001, lower_a=None, lower_b=None):
    if lower_a is None:
        lower_a = best_a - 1e-4
    if lower_b is None:
        lower_b = best_b - 1e-4
    return {
        "CMTE_JT": {
            "anytime_area": _block(anytime_a, p_a),
            "best_cl": _block(best_a, p_a, lower_a),
        },
        "CMTE_MAML": {
            "anytime_area": _block(anytime_b, p_b),
            "best_cl": _block(best_b, p_b, lower_b),
        },
    }


PRIMARY = ("CMTE_JT", "CMTE_MAML")


def _classify(family, **kwargs):
    return decision.classify(family, primary=PRIMARY, **kwargs)


def test_module_constants_match_contract():
    # The contract lists the five allowed verdicts; decision.py stores them in the
    # cascade order of preregistration section 4.4, so compare as sets plus order.
    assert set(decision.CONCLUSION_ORDER) == set(contract.CONCLUSIONS)
    assert decision.CONCLUSION_ORDER == (
        decision.IMPLEMENTATION_INCOMPLETE,
        decision.NEGATIVE_TRANSFER,
        decision.POSITIVE,
        decision.PARTIAL,
        decision.NO_EVIDENCE,
    )
    assert decision.SCHEMA == "cmte2.decision.v1"


def test_positive_requires_both_members_and_non_inferiority():
    payload = _classify(_family(3.0e-3, 2.5e-3, best_a=1.0e-4, best_b=2.0e-4))
    assert payload["conclusion"] == decision.POSITIVE
    assert payload["integrity_problems"] == []
    assert len(payload["contrasts"]) == 2
    assert all(row["anytime_meets_threshold"] for row in payload["contrasts"])


def test_threshold_is_inclusive_but_holm_must_be_below_alpha():
    at_threshold = _classify(_family(2.0e-3, 2.0e-3, best_a=1.0e-4, best_b=1.0e-4))
    assert at_threshold["conclusion"] == decision.POSITIVE
    just_below = _classify(_family(1.9999e-3, 2.0e-3, best_a=1.0e-4, best_b=1.0e-4))
    assert just_below["conclusion"] == decision.PARTIAL
    not_significant = _classify(_family(3.0e-3, 3.0e-3, best_a=1.0e-4, best_b=1.0e-4, p_a=0.06, p_b=0.001))
    assert not_significant["conclusion"] == decision.PARTIAL


def test_one_member_only_is_partial():
    payload = _classify(_family(2.6e-3, 1.0e-4, best_a=1.0e-4, best_b=-2.0e-4))
    assert payload["conclusion"] == decision.PARTIAL
    assert "failing" in payload["reasons"][0]


def test_anytime_gain_but_best_cl_inferior_is_partial_not_positive():
    payload = _classify(
        _family(3.0e-3, 3.0e-3, best_a=-1.0e-4, best_b=-1.0e-4, lower_a=-5.1e-4, lower_b=-6.0e-4)
    )
    assert payload["conclusion"] == decision.PARTIAL
    assert "best CL is inferior" in payload["reasons"][0]


def test_exact_noninferiority_boundary_passes():
    payload = _classify(
        _family(3.0e-3, 3.0e-3, best_a=0.0, best_b=0.0, lower_a=-5.0e-4, lower_b=-5.0e-4)
    )
    assert payload["conclusion"] == decision.POSITIVE


def test_negative_transfer_beats_partial():
    payload = _classify(_family(3.0e-3, -2.5e-3, best_a=1.0e-4, best_b=-1.0e-4))
    assert payload["conclusion"] == decision.NEGATIVE_TRANSFER
    assert payload["contrasts"][1]["anytime_negative_threshold"] is True


def test_negative_but_not_significant_is_not_negative_transfer():
    payload = _classify(_family(-3.0e-3, -3.0e-3, p_a=0.30, p_b=0.30))
    assert payload["conclusion"] == decision.NO_EVIDENCE


def test_flat_result_is_no_evidence():
    payload = _classify(_family(0.0, 0.0, p_a=1.0, p_b=1.0))
    assert payload["conclusion"] == decision.NO_EVIDENCE


def test_integrity_problems_short_circuit_everything():
    payload = _classify(_family(9.9e-3, 9.9e-3), integrity_problems=["ledger chain broken"])
    assert payload["conclusion"] == decision.IMPLEMENTATION_INCOMPLETE
    assert payload["integrity_problems"] == ["ledger chain broken"]
    assert "ledger chain broken" in payload["reasons"][0]


def test_missing_primary_contrast_raises():
    with pytest.raises(decision.DecisionError):
        _classify({"CMTE_JT": {"anytime_area": _block(0.0, 1.0), "best_cl": _block(0.0, 1.0)}})


def test_wrong_number_of_primaries_raises():
    with pytest.raises(decision.DecisionError):
        decision.classify({}, primary=("A",))


def test_missing_endpoint_raises():
    family = _family(1.0e-3, 1.0e-3)
    del family["CMTE_JT"]["anytime_area"]
    with pytest.raises(decision.DecisionError):
        _classify(family)


def test_missing_bootstrap_marks_non_inferior_unknown():
    family = _family(3.0e-3, 3.0e-3)
    for name in PRIMARY:
        family[name]["best_cl"].pop("bootstrap", None)
    payload = _classify(family)
    assert payload["conclusion"] == decision.PARTIAL
    assert all(row["noninferior"] is False for row in payload["contrasts"])
