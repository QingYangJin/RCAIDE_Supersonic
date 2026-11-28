# j_ref correction: the S1/S2 label reference was the all-lower-bound corner

Schema: `dreal006.baseline_reference.v1` (data/m4/baseline_reference.json).
Status: corrected for reporting; S1/S2 raw data are NOT regenerated.

## What was wrong

`research/concorde_metaopt/dreal006/design_bank.py` built each task's four shared anchors as
`("anchor-baseline", np.zeros(5))` in the unit box, i.e. the anchor labelled "baseline" sat at
(300.0, 1.5, 62.0, 0.35, 0.30) — the all-lower-bound corner — not at the frozen 12-variable
baseline (358.25, 1.83, 67, 0.480469, 0.408284).

Consequences:

* `data/s1/labels_manifest.json` and `data/s2/labels_manifest.json` store `j_ref` = the CDi of
  that corner design (and `j_ref_design_id` is the corner design), not the baseline.
* The true 12-variable baseline was never evaluated in S1 or S2.
* Every "relative improvement" reported for S1-S5 (`(CDi - j_ref)/j_ref` in S1-S4, and the
  stage reward `1 - CDi/j_ref`) is really relative to the corner.

## Evidence

S6 measured both designs on the same task/lattice, so the two references can be compared
directly: `corner_bias_ratio = j_ref / CDi_baseline` ranges 0.634-1.339 across the 12 sealed
test tasks (median 1.067). The corner is therefore not a uniform stand-in for the baseline.

## Per-task factors (f = j_ref / CDi_baseline, 20x10 lattice)

| task | CDi baseline | j_ref (corner) | f | source |
| --- | --- | --- | --- | --- |
| DREAL006-TEST-M240-L0085 | 0.002569 | 0.001629 | 0.634 | S6 record |
| DREAL006-TEST-M226-L0088 | 0.003519 | 0.002548 | 0.724 | S6 record |
| DREAL006-TEST-M240-L0115 | 0.004712 | 0.003564 | 0.756 | S6 record |
| DREAL006-VAL-M230-L0108 | 0.004959 | 0.003794 | 0.765 | measured now |
| DREAL006-TEST-M226-L0112 | 0.005760 | 0.004721 | 0.820 | S6 record |
| DREAL006-VAL-M210-L0090 | 0.004952 | 0.004113 | 0.831 | measured now |
| DREAL006-TEST-M206-L0088 | 0.005096 | 0.004506 | 0.884 | S6 record |
| DREAL006-TEST-M206-L0112 | 0.008433 | 0.008087 | 0.959 | S6 record |
| DREAL006-VAL-M170-L0090 | 0.012847 | 0.014898 | 1.160 | measured now |
| DREAL006-TEST-M166-L0088 | 0.013325 | 0.015646 | 1.174 | S6 record |
| DREAL006-TEST-M166-L0112 | 0.021910 | 0.026335 | 1.202 | S6 record |
| DREAL006-TEST-M160-L0085 | 0.014099 | 0.016971 | 1.204 | S6 record |
| DREAL006-TEST-M160-L0115 | 0.026233 | 0.032351 | 1.233 | S6 record |
| DREAL006-TEST-M186-L0088 | 0.008241 | 0.011017 | 1.337 | S6 record |
| DREAL006-TEST-M186-L0112 | 0.013618 | 0.018238 | 1.339 | S6 record |
| DREAL006-VAL-M190-L0108 | 0.011445 | 0.016365 | 1.430 | measured now |

## What changes and what does not

Re-referencing is the affine map `r_base = f * r_corner + (1 - f)` because both are of the form
`1 - CDi/reference`. Since f > 0:

* **Invariant**: per-task paired differences scale by f, so win/loss counts, signs, sign tests,
  rank orders inside a task and "best design at budget" are unchanged.
* **Changed**: absolute reported improvement levels, task-averaged means, bootstrap CI bounds and
  cross-task comparisons. All M4 numbers use the corrected reference.
* The corner reference was also *harder* on average (f > 1 on 7/12 test tasks meaning the corner
  has higher CDi), so the old numbers understated improvement on those tasks and overstated it on
  the other five.

## Repairs

* `design_bank.py` now uses `base_unit = (baseline - lower) / (upper - lower)` for the
  "anchor-baseline" anchor, so future phases label the true baseline.
* `rebaseline.py` measures the true baseline per task: 12 of 16 reused from S6 audit records, 4
  val tasks measured once (4 charged, 42 inner solves, all VALID).
* S6 `analyze()` references every improvement to the same-lattice baseline measured in the audit
  itself; the old numbers survive as `*_vs_corner` fields for traceability.
* M4 `_mark_value` applies the affine re-referencing to all stage means; the correction block is
  written into data/m4/stats.json with a consistency check against S6 (max abs diff 0.0).

## Not repaired (deliberately)

S1/S2 raw evaluations and their manifests stay frozen: 9,728 charged evaluations are sealed and
paid for, and every S1-S5 analysis can be re-referenced analytically with no additional cost.
Regenerating the manifests would create data whose labels no longer match the archived records.
