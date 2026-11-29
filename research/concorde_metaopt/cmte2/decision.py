"""The pre-registered conclusion cascade of CMTE2 (preregistration v1, section 4.4).

This module is deliberately tiny and data-agnostic: it takes the already computed
task-level contrasts and returns one of the five frozen verdicts. Keeping the rule in
one place lets the A5 audit check the code against the document instead of trusting
a human reading of the prose.

Ordered cascade (first hit wins):

1. IMPLEMENTATION_INCOMPLETE - any integrity problem was supplied;
2. NEGATIVE_TRANSFER - any primary contrast has anytime mean <= -2.0e-3 and Holm p < 0.05;
3. POSITIVE - both primary contrasts have anytime mean >= +2.0e-3 and Holm p < 0.05,
   and both best-CL bootstrap lower bounds are >= -5.0e-4;
4. PARTIAL - exactly one primary contrast meets the anytime condition of item 3, or both
   do but a best-CL non-inferiority lower bound is below -5.0e-4;
5. NO_EVIDENCE - none of the above.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

SCHEMA = "cmte2.decision.v1"
DECISION_VERSION = "1.0.0"

ANYTIME_KEY = "anytime_area"
BEST_CL_KEY = "best_cl"

IMPLEMENTATION_INCOMPLETE = "IMPLEMENTATION_INCOMPLETE"
NEGATIVE_TRANSFER = "NEGATIVE_TRANSFER"
POSITIVE = "POSITIVE"
PARTIAL = "PARTIAL"
NO_EVIDENCE = "NO_EVIDENCE"

CONCLUSION_ORDER = (
    IMPLEMENTATION_INCOMPLETE,
    NEGATIVE_TRANSFER,
    POSITIVE,
    PARTIAL,
    NO_EVIDENCE,
)


class DecisionError(RuntimeError):
    """Raised when the contrast payload does not carry the frozen endpoints."""


def _endpoint(contrast: Mapping[str, Any], endpoint: str) -> Mapping[str, Any]:
    block = contrast.get(endpoint)
    if not isinstance(block, Mapping):
        raise DecisionError("contrast is missing the %r endpoint" % (endpoint,))
    return block


def _mean(block: Mapping[str, Any], *, endpoint: str) -> float:
    if "mean_difference" not in block:
        raise DecisionError("endpoint %r has no mean_difference" % (endpoint,))
    return float(block["mean_difference"])


def _holm(block: Mapping[str, Any], *, endpoint: str) -> float:
    value = block.get("p_value_holm", block.get("p_value_raw"))
    if value is None:
        raise DecisionError("endpoint %r has no Holm p value" % (endpoint,))
    return float(value)


def _lower(block: Mapping[str, Any]) -> Optional[float]:
    bootstrap = block.get("bootstrap")
    if not isinstance(bootstrap, Mapping):
        return None
    lower = bootstrap.get("lower")
    return None if lower is None else float(lower)


def classify(
    contrasts: Mapping[str, Mapping[str, Any]],
    *,
    primary: Sequence[str],
    integrity_problems: Optional[Sequence[str]] = None,
    meaningful_anytime_area: float = 2.0e-3,
    noninferiority_margin_best_cl: float = 5.0e-4,
    alpha: float = 0.05,
) -> Dict[str, Any]:
    """Apply the frozen cascade to one family of task-level contrasts."""
    names = [str(name) for name in primary]
    if len(names) != 2:
        raise DecisionError("the frozen cascade expects exactly two primary contrasts, got %d" % (len(names),))
    for name in names:
        if name not in contrasts:
            raise DecisionError("primary contrast %r is missing from the payload" % (name,))

    anytime = {}
    best = {}
    rows: List[Dict[str, Any]] = []
    for name in names:
        block = contrasts[name]
        anytime_block = _endpoint(block, ANYTIME_KEY)
        best_block = _endpoint(block, BEST_CL_KEY)
        record = {
            "contrast": name,
            "anytime_mean": _mean(anytime_block, endpoint=ANYTIME_KEY),
            "anytime_p_holm": _holm(anytime_block, endpoint=ANYTIME_KEY),
            "best_cl_mean": _mean(best_block, endpoint=BEST_CL_KEY),
            "best_cl_p_holm": _holm(best_block, endpoint=BEST_CL_KEY),
            "best_cl_lower": _lower(best_block),
        }
        record["anytime_meets_threshold"] = bool(
            record["anytime_mean"] >= float(meaningful_anytime_area)
            and record["anytime_p_holm"] < float(alpha)
        )
        record["anytime_negative_threshold"] = bool(
            record["anytime_mean"] <= -float(meaningful_anytime_area)
            and record["anytime_p_holm"] < float(alpha)
        )
        record["noninferior"] = bool(
            record["best_cl_lower"] is not None
            and record["best_cl_lower"] >= -float(noninferiority_margin_best_cl)
        )
        anytime[name] = record
        best[name] = record
        rows.append(record)

    problems = [str(item) for item in (integrity_problems or [])]
    reasons: List[str] = []
    if problems:
        conclusion = IMPLEMENTATION_INCOMPLETE
        reasons.append("integrity problems: %s" % ("; ".join(problems[:5]),))
    elif any(record["anytime_negative_threshold"] for record in rows):
        conclusion = NEGATIVE_TRANSFER
        for record in rows:
            if record["anytime_negative_threshold"]:
                reasons.append(
                    "%s anytime mean %.6g is at or below -%.1e with Holm p %.4g"
                    % (record["contrast"], record["anytime_mean"], meaningful_anytime_area, record["anytime_p_holm"])
                )
    else:
        n_meeting = sum(1 for record in rows if record["anytime_meets_threshold"])
        all_inferior = all(record["noninferior"] for record in rows)
        if n_meeting == len(rows) and all_inferior:
            conclusion = POSITIVE
            reasons.append("both primary contrasts clear +%.1e anytime area with Holm p < %.2g and stay non-inferior on best CL" % (meaningful_anytime_area, alpha))
        elif n_meeting >= 1:
            conclusion = PARTIAL
            if n_meeting < len(rows):
                missing = [record["contrast"] for record in rows if not record["anytime_meets_threshold"]]
                reasons.append("only part of the primary family clears the anytime threshold; failing: %s" % (", ".join(missing),))
            else:
                broken = [record["contrast"] for record in rows if not record["noninferior"]]
                reasons.append("both anytime gains clear the threshold but best CL is inferior for: %s" % (", ".join(broken),))
        else:
            conclusion = NO_EVIDENCE
            reasons.append("no primary contrast reaches the frozen meaningful anytime area")

    payload = {
        "schema": SCHEMA,
        "decision_version": DECISION_VERSION,
        "conclusion": conclusion,
        "reasons": reasons,
        "primary": names,
        "contrasts": rows,
        "thresholds": {
            "meaningful_anytime_area": float(meaningful_anytime_area),
            "noninferiority_margin_best_cl": float(noninferiority_margin_best_cl),
            "alpha": float(alpha),
        },
        "integrity_problems": problems,
    }
    return payload
