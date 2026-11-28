# M4 statistics: task-level paired results and cost

Statistical unit: task (repeats averaged inside a task first). Bootstrap 5000 resamples (seed 20261128); Holm family of 46 tests.

Reference: every mean below is measured against the frozen 12-variable baseline (1 - CDi/CDi_baseline), not against the S1/S2 label reference. The S1/S2 j_ref was the all-lower-bound corner (design_bank np.zeros bug); re-referencing is the affine map r_base = f*r_corner + (1-f) with f = j_ref/CDi_base, f in [0.634, 1.430] (median 1.059). Paired deltas scale by f>0, so all win/loss counts are unchanged; only task-averaged means move.
Consistency: f recomputed from the label manifests agrees with the S6 audit corner/baseline ratio to 0.00e+00 over 12 tasks.

## S3 (dev, split val)

Feasibility: VALID 99.1%, invalid/failed 0.9%; repeats per task-arm [4].

| arm | vs reference | budget | mean delta | 95% CI | W/L/T | sign p | Holm p | neg-transfer tasks |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 5 | +0.000 | [+0.000, +0.000] | 0/0/4 | n/a | 1.000 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 8 | +0.223 | [+0.181, +0.266] | 4/0/0 | 0.125 | 1.000 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 11 | +0.223 | [+0.181, +0.266] | 4/0/0 | 0.125 | 1.000 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 16 | +0.205 | [+0.168, +0.242] | 4/0/0 | 0.125 | 1.000 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 32 | +0.162 | [+0.132, +0.192] | 4/0/0 | 0.125 | 1.000 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 48 | +0.075 | [-0.078, +0.171] | 3/1/0 | 0.625 | 1.000 | 1 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 64 | +0.087 | [+0.025, +0.155] | 3/0/1 | 0.250 | 1.000 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 5 | +0.000 | [+0.000, +0.000] | 0/0/4 | n/a | 1.000 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 8 | +0.249 | [+0.173, +0.325] | 4/0/0 | 0.125 | 1.000 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 11 | +0.249 | [+0.173, +0.325] | 4/0/0 | 0.125 | 1.000 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 16 | +0.230 | [+0.173, +0.288] | 4/0/0 | 0.125 | 1.000 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 32 | +0.192 | [+0.138, +0.247] | 4/0/0 | 0.125 | 1.000 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 48 | +0.105 | [-0.042, +0.219] | 3/1/0 | 0.625 | 1.000 | 1 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 64 | +0.113 | [+0.050, +0.169] | 4/0/0 | 0.125 | 1.000 | 0 |

Causal comparison (conditional FOMAML minus conditional supervised):

| comparison | budget | mean delta | 95% CI | W/L | sign p |
| --- | --- | --- | --- | --- | --- |
| FOMAML - SUPERVISED | 5 | +0.000 | [+0.000, +0.000] | 0/0 | n/a |
| FOMAML - SUPERVISED | 8 | -0.026 | [-0.092, +0.036] | 2/2 | 1.000 |
| FOMAML - SUPERVISED | 11 | -0.026 | [-0.092, +0.036] | 2/2 | 1.000 |
| FOMAML - SUPERVISED | 16 | -0.026 | [-0.092, +0.036] | 2/2 | 1.000 |
| FOMAML - SUPERVISED | 32 | -0.030 | [-0.093, +0.027] | 2/2 | 1.000 |
| FOMAML - SUPERVISED | 48 | -0.030 | [-0.093, +0.027] | 2/2 | 1.000 |
| FOMAML - SUPERVISED | 64 | -0.026 | [-0.096, +0.027] | 2/2 | 1.000 |

In-domain vs extrapolation at the final budget:

| arm | in-domain mean (n) | extrapolation mean (n) |
| --- | --- | --- |
| COND_FOMAML_KSHOT_BO | 0.693 (16) | n/a (0) |
| COND_SUPERVISED_KSHOT_BO | 0.719 (16) | n/a (0) |
| SOBOL_BO | 0.606 (16) | n/a (0) |

## S4 (formal BO, split test)

Feasibility: VALID 99.2%, invalid/failed 0.8%; repeats per task-arm [10].

| arm | vs reference | budget | mean delta | 95% CI | W/L/T | sign p | Holm p | neg-transfer tasks |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 8 | +0.000 | [+0.000, +0.000] | 0/0/12 | n/a | 1.000 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 16 | +0.294 | [+0.231, +0.356] | 12/0/0 | 0.000 | 0.022 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 32 | +0.274 | [+0.218, +0.329] | 12/0/0 | 0.000 | 0.022 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 64 | +0.214 | [+0.176, +0.253] | 12/0/0 | 0.000 | 0.022 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 128 | +0.117 | [+0.085, +0.146] | 11/1/0 | 0.006 | 0.241 | 0 |
| COND_FOMAML_KSHOT_BO | SOBOL_BO | 192 | +0.067 | [+0.048, +0.084] | 12/0/0 | 0.000 | 0.022 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 8 | +0.000 | [+0.000, +0.000] | 0/0/12 | n/a | 1.000 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 16 | +0.300 | [+0.235, +0.364] | 12/0/0 | 0.000 | 0.022 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 32 | +0.280 | [+0.223, +0.337] | 12/0/0 | 0.000 | 0.022 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 64 | +0.221 | [+0.181, +0.262] | 12/0/0 | 0.000 | 0.022 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 128 | +0.122 | [+0.091, +0.148] | 11/1/0 | 0.006 | 0.241 | 0 |
| COND_SUPERVISED_KSHOT_BO | SOBOL_BO | 192 | +0.070 | [+0.051, +0.087] | 12/0/0 | 0.000 | 0.022 | 0 |

Causal comparison (conditional FOMAML minus conditional supervised):

| comparison | budget | mean delta | 95% CI | W/L | sign p |
| --- | --- | --- | --- | --- | --- |
| FOMAML - SUPERVISED | 8 | +0.000 | [+0.000, +0.000] | 0/0 | n/a |
| FOMAML - SUPERVISED | 16 | -0.006 | [-0.012, +0.000] | 3/9 | 0.146 |
| FOMAML - SUPERVISED | 32 | -0.006 | [-0.012, +0.000] | 3/9 | 0.146 |
| FOMAML - SUPERVISED | 64 | -0.006 | [-0.012, +0.000] | 3/9 | 0.146 |
| FOMAML - SUPERVISED | 128 | -0.005 | [-0.010, +0.001] | 3/9 | 0.146 |
| FOMAML - SUPERVISED | 192 | -0.003 | [-0.008, +0.002] | 5/7 | 0.774 |

In-domain vs extrapolation at the final budget:

| arm | in-domain mean (n) | extrapolation mean (n) |
| --- | --- | --- |
| COND_FOMAML_KSHOT_BO | n/a (0) | 0.813 (120) |
| COND_SUPERVISED_KSHOT_BO | n/a (0) | 0.816 (120) |
| SOBOL_BO | n/a (0) | 0.746 (120) |

## S5 (formal DE/PSO, split test)

Feasibility: VALID 90.2%, invalid/failed 9.8%; repeats per task-arm [3].

| arm | vs reference | budget | mean delta | 95% CI | W/L/T | sign p | Holm p | neg-transfer tasks |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DE|COND_FOMAML_INIT | DE|SOBOL_INIT | 17 | +0.338 | [+0.220, +0.455] | 4/0/0 | 0.125 | 1.000 | 0 |
| DE|COND_FOMAML_INIT | DE|SOBOL_INIT | 32 | +0.157 | [+0.103, +0.212] | 4/0/0 | 0.125 | 1.000 | 0 |
| DE|COND_FOMAML_INIT | DE|SOBOL_INIT | 64 | +0.103 | [+0.071, +0.145] | 4/0/0 | 0.125 | 1.000 | 0 |
| DE|COND_FOMAML_INIT | DE|SOBOL_INIT | 96 | +0.028 | [-0.013, +0.090] | 2/2/0 | 1.000 | 1.000 | 1 |
| DE|COND_FOMAML_INIT | DE|SOBOL_INIT | 128 | +0.001 | [-0.003, +0.008] | 1/3/0 | 0.625 | 1.000 | 0 |
| DE|COND_SUPERVISED_INIT | DE|SOBOL_INIT | 17 | +0.337 | [+0.210, +0.457] | 4/0/0 | 0.125 | 1.000 | 0 |
| DE|COND_SUPERVISED_INIT | DE|SOBOL_INIT | 32 | +0.211 | [+0.156, +0.267] | 4/0/0 | 0.125 | 1.000 | 0 |
| DE|COND_SUPERVISED_INIT | DE|SOBOL_INIT | 64 | +0.141 | [+0.093, +0.182] | 4/0/0 | 0.125 | 1.000 | 0 |
| DE|COND_SUPERVISED_INIT | DE|SOBOL_INIT | 96 | +0.060 | [+0.016, +0.132] | 4/0/0 | 0.125 | 1.000 | 0 |
| DE|COND_SUPERVISED_INIT | DE|SOBOL_INIT | 128 | +0.027 | [+0.012, +0.053] | 4/0/0 | 0.125 | 1.000 | 0 |
| PSO|COND_FOMAML_INIT | PSO|SOBOL_INIT | 17 | +0.338 | [+0.220, +0.455] | 4/0/0 | 0.125 | 1.000 | 0 |
| PSO|COND_FOMAML_INIT | PSO|SOBOL_INIT | 32 | +0.234 | [+0.161, +0.299] | 4/0/0 | 0.125 | 1.000 | 0 |
| PSO|COND_FOMAML_INIT | PSO|SOBOL_INIT | 64 | +0.111 | [+0.057, +0.176] | 4/0/0 | 0.125 | 1.000 | 0 |
| PSO|COND_FOMAML_INIT | PSO|SOBOL_INIT | 96 | +0.075 | [+0.012, +0.136] | 3/1/0 | 0.625 | 1.000 | 0 |
| PSO|COND_FOMAML_INIT | PSO|SOBOL_INIT | 128 | +0.068 | [+0.006, +0.120] | 3/1/0 | 0.625 | 1.000 | 0 |
| PSO|COND_SUPERVISED_INIT | PSO|SOBOL_INIT | 17 | +0.337 | [+0.210, +0.457] | 4/0/0 | 0.125 | 1.000 | 0 |
| PSO|COND_SUPERVISED_INIT | PSO|SOBOL_INIT | 32 | +0.236 | [+0.138, +0.303] | 4/0/0 | 0.125 | 1.000 | 0 |
| PSO|COND_SUPERVISED_INIT | PSO|SOBOL_INIT | 64 | +0.097 | [+0.017, +0.175] | 3/1/0 | 0.625 | 1.000 | 0 |
| PSO|COND_SUPERVISED_INIT | PSO|SOBOL_INIT | 96 | +0.054 | [-0.025, +0.111] | 3/1/0 | 0.625 | 1.000 | 1 |
| PSO|COND_SUPERVISED_INIT | PSO|SOBOL_INIT | 128 | +0.061 | [-0.029, +0.126] | 3/1/0 | 0.625 | 1.000 | 1 |

Causal comparison (conditional FOMAML minus conditional supervised):

| comparison | budget | mean delta | 95% CI | W/L | sign p |
| --- | --- | --- | --- | --- | --- |
| DE: FOMAML - SUPERVISED | 17 | +0.001 | [-0.007, +0.010] | 1/1 | 1.000 |
| DE: FOMAML - SUPERVISED | 32 | -0.054 | [-0.081, -0.028] | 0/4 | 0.125 |
| DE: FOMAML - SUPERVISED | 64 | -0.037 | [-0.081, -0.003] | 0/4 | 0.125 |
| DE: FOMAML - SUPERVISED | 96 | -0.032 | [-0.043, -0.022] | 0/4 | 0.125 |
| DE: FOMAML - SUPERVISED | 128 | -0.026 | [-0.055, -0.006] | 0/4 | 0.125 |
| PSO: FOMAML - SUPERVISED | 17 | +0.001 | [-0.007, +0.010] | 1/1 | 1.000 |
| PSO: FOMAML - SUPERVISED | 32 | -0.001 | [-0.022, +0.023] | 2/2 | 1.000 |
| PSO: FOMAML - SUPERVISED | 64 | +0.014 | [-0.003, +0.039] | 3/1 | 0.625 |
| PSO: FOMAML - SUPERVISED | 96 | +0.021 | [+0.001, +0.040] | 3/1 | 0.625 |
| PSO: FOMAML - SUPERVISED | 128 | +0.007 | [-0.013, +0.037] | 1/3 | 0.625 |

In-domain vs extrapolation at the final budget:

| arm | in-domain mean (n) | extrapolation mean (n) |
| --- | --- | --- |
| DE|COND_FOMAML_INIT | n/a (0) | 0.905 (12) |
| DE|COND_SUPERVISED_INIT | n/a (0) | 0.931 (12) |
| DE|SOBOL_INIT | n/a (0) | 0.904 (12) |
| PSO|COND_FOMAML_INIT | n/a (0) | 0.926 (12) |
| PSO|COND_SUPERVISED_INIT | n/a (0) | 0.919 (12) |
| PSO|SOBOL_INIT | n/a (0) | 0.858 (12) |

## S6 lattice audit roll-up

Relative CDi difference 20x10 vs 45x25 over 132 designs: median 12.26%, p90 91.83%, max 347.75%. After removing the per-task lattice scale (dense/production CDi ratio, median 1.090): median 6.69%, p90 124.78%, max 4671.38%.

Sign flips of baseline-referenced improvement 14/111 designs; argmin changes (descaled) 7/12 tasks; repeatability median 0.00e+00.
Actual winners: median improvement 0.697 at 20x10 vs 0.516 at 45x25 (median drop 0.200); 5/24 candidate designs change sign; worst drop 4.352 on M226-L0088 / bo_best:COND_FOMAML_KSHOT_BO.

## Cost

Charged evaluations summed from stage analyses: 81408; inner VLM solves: 450556.

Whole-campaign charged: 91738 of 100000 (stages 91136, S6 audit 352, baseline re-measurement 4, S4 protocol smoke 246); remaining 8262.

| stage | charged | fresh | unique labels | inner solves | cache hits |
| --- | --- | --- | --- | --- | --- |
| s1 | 8192 | 8192 | 8192 | 44801 | 0 |
| s2 | 1536 | 1536 | 1536 | 8549 | 0 |
| s3 | 3072 | 3072 | 305 | 16620 | 0 |
| s4 | 69120 | 69120 | 5072 | 384561 | 0 |
| s5 | 9216 | 9216 | 7908 | 49375 | 0 |
| s6 | 352 | 352 | 164 | 2102 | 0 |
