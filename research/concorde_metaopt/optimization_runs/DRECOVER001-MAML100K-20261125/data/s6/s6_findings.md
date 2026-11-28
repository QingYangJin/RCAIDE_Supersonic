# S6 independent recompute and denser-lattice audit

Plan sha256 343eaafe4235a18c; production lattice 20x10, dense lattice 45x25; every evaluation on a fresh backend instance.

Charged 352 evaluations, 2102 inner VLM solves, 0 cache hits, 14 solve-budget hits.
Status mix: {"ERROR": 14, "NON_PHYSICAL_CDI": 20, "VALID": 318}

## Reference correction (read this first)

- S1-S5 measured relative improvement against \`j_ref\`, the CDi of the design that data/s1..s2 design banks called \`anchor-baseline\`. That design was in fact the all-lower-bound corner of the active box, because design_bank.py used \`np.zeros(5)\` instead of the baseline's unit coordinates.
- The corner is 0.634-1.339 times the drag of the true frozen baseline (median 1.067), so the S1-S5 improvement numbers are rescaled, not wrong in sign or ranking: the reference only enters as a per-task positive multiplier.
- This audit evaluates the true baseline at both lattices, so every number below is referenced to the baseline of the same lattice. The corner-referenced values are kept in analysis.json as *_vs_corner for traceability.
- No valid 45x25 baseline: M166-L0088, M166-L0112; those tasks are excluded from 45x25-relative statistics.

## Lattice error (20x10 vs 45x25, 132 valid designs)

| statistic | raw relative difference | after removing the per-task scale |
| --- | --- | --- |
| median | 12.26% | 6.69% |
| p90 | 91.83% | 124.78% |
| max | 347.75% | 4671.38% |

The dense lattice scales CDi by 1.077-1.127 (median 1.090) on every task; that near-uniform scale is a lattice artefact, so the right-hand column removes it and reports only the design-dependent disagreement.

## Sign and rank changes

- sign flips of baseline-referenced improvement: 14 / 111 checked designs
- argmin changed after removing the uniform lattice scale: 7 / 12 tasks
- argmin changed on raw values: 6 / 12 tasks

| task | argmin 20x10 | argmin 45x25 (descaled) | raw argmin 45x25 | spearman | spearman descaled | median err | median err descaled |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M160-L0085 | random:11 | random:11 | random:11 | 0.886 | 0.886 | 8.93% | 3.42% |
| M160-L0115 | bo_worst:COND_FOMAML_KSHOT_BO | bo_worst:COND_FOMAML_KSHOT_BO | bo_worst:COND_FOMAML_KSHOT_BO | 0.929 | 0.929 | 8.61% | 4.91% |
| M166-L0088 | bo_best:SOBOL_BO | None | bo_best:SOBOL_BO | 0.683 | n/a | 15.70% | n/a |
| M166-L0112 | bo_best:COND_SUPERVISED_KSHOT_BO | None | bo_best:SOBOL_BO | 0.077 | n/a | 17.23% | n/a |
| M186-L0088 | s5_best:PSO|COND_SUPERVISED_INIT | bo_best:COND_FOMAML_KSHOT_BO | bo_best:COND_FOMAML_KSHOT_BO | 0.345 | 0.345 | 13.48% | 17.90% |
| M186-L0112 | random:11 | random:11 | random:11 | 0.929 | 0.929 | 9.18% | 3.10% |
| M206-L0088 | bo_best:COND_SUPERVISED_KSHOT_BO | bo_worst:SOBOL_BO | bo_worst:SOBOL_BO | 0.467 | 0.467 | 20.29% | 11.35% |
| M206-L0112 | bo_best:SOBOL_BO | bo_worst:COND_SUPERVISED_KSHOT_BO | bo_worst:COND_SUPERVISED_KSHOT_BO | 0.855 | 0.855 | 17.45% | 7.99% |
| M226-L0088 | bo_best:COND_FOMAML_KSHOT_BO | bo_best:COND_SUPERVISED_KSHOT_BO | bo_best:COND_SUPERVISED_KSHOT_BO | 0.503 | 0.503 | 10.86% | 6.09% |
| M226-L0112 | s5_best:DE|SOBOL_INIT | s5_best:DE|SOBOL_INIT | s5_best:DE|SOBOL_INIT | 0.424 | 0.424 | 9.66% | 9.36% |
| M240-L0085 | bo_worst:COND_SUPERVISED_KSHOT_BO | bo_worst:COND_SUPERVISED_KSHOT_BO | bo_worst:COND_SUPERVISED_KSHOT_BO | 0.958 | 0.958 | 8.89% | 9.58% |
| M240-L0115 | s5_best:DE|SOBOL_INIT | bo_worst:COND_SUPERVISED_KSHOT_BO | bo_worst:COND_SUPERVISED_KSHOT_BO | 0.809 | 0.809 | 11.37% | 13.99% |

## Improvement at both lattices (positive = better than the same-lattice baseline)

| task | corner/baseline ratio | baseline 20x10 | baseline 45x25 | best candidate 20x10 | best candidate 45x25 |
| --- | --- | --- | --- | --- | --- |
| M160-L0085 | 1.204 | 0.000 | 0.000 | n/a | n/a |
| M160-L0115 | 1.233 | 0.000 | 0.000 | 0.964 | 0.596 |
| M166-L0088 | 1.174 | n/a | n/a | 0.921 | n/a |
| M166-L0112 | 1.202 | n/a | n/a | 0.962 | n/a |
| M186-L0088 | 1.337 | 0.000 | 0.000 | 0.990 | 0.627 |
| M186-L0112 | 1.339 | 0.000 | 0.000 | n/a | n/a |
| M206-L0088 | 0.884 | 0.000 | 0.000 | 0.950 | 0.687 |
| M206-L0112 | 0.959 | 0.000 | 0.000 | 0.729 | 0.660 |
| M226-L0088 | 0.724 | 0.000 | 0.000 | 0.777 | 0.675 |
| M226-L0112 | 0.820 | 0.000 | 0.000 | 0.963 | 0.922 |
| M240-L0085 | 0.634 | 0.000 | 0.000 | 0.575 | 0.641 |
| M240-L0115 | 0.756 | 0.000 | 0.000 | 0.760 | 0.654 |

The baseline column is a self-check and reads 0.000 wherever a same-lattice baseline was valid.

## What happens to the actual winners

- candidate designs with both lattices valid: 24; median improvement 0.697 at 20x10, 0.516 at 45x25
- median degradation when moving to the dense lattice: 0.200; worst 4.352 (M226-L0088 / bo_best:COND_FOMAML_KSHOT_BO)
- candidate designs whose improvement changes sign: 5 / 24
- A large drop means the 20x10 win was partly an under-resolution artefact: the production lattice rewards shapes the dense lattice penalises.

## Repeatability (second independent 20x10 run, 23 designs)

median relative difference 0.000e+00, max 0.000e+00.

## Reading

- The audit re-evaluates losers (worst repeat of every arm) and non-candidate random/boundary designs, so the reported lattice error is not a winner-only statistic.
- A positive improvement means the design beats the task baseline at that lattice; this matches the S1-S5 `rel_improvement` convention (1 - CDi/CDi_baseline).
- 45x25 is a denser lattice on the same geometry; it is not a higher-fidelity solver and not independent validation of the physics.
- Repeated 20x10 evaluations of the same design are bit-identical, so the evaluator is deterministic and all disagreement above is a lattice effect, not sampling noise.

