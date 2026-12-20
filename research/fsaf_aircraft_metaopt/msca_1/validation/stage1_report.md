# MSCA-1 Stage 1 Report: Data Audit, Cross-Task Transfer & Short-Budget Protocol Checkup

- Generated: 2026-12-20T17:25:12+08:00 | Wall time: 52.1s | New RCAIDE simulations: **0 Mission / 0 VLM**
- **Gate 1 Verdict**: `PASS_GO_STAGE2`
- **C80 Differentiation Note**: 8x8 unique Top-1 designs = ['H024', 'K007', 'K017', 'K023'], off-diag Top-1 infeasible rate = 3.6%, while 16-task transfer (including S4_11/S4_14) shows infeasible rate = 15.5% and K007 fails on ['S4_11', 'S4_14']. Both 8x80 and 16-task pools confirm clear task differentiation; Stage 2 proceeds with the 16-task hierarchical GP continuous environment.

## 1.1 Unified Real RCAIDE Asset Audit
- P6 8x80 index SHA256: `12c3dd27045f1e291710eade77d2e30dd3830203a0c042e37cd3c7582e91f264` (exact match: `True`)
- Totals: **1100 valid** (640 C80 + 428 B-ext + 32 S4_14 N-runs), **662 feasible**, **438 infeasible**, **0 numerical failures**, **0 audit errors**.
- 4-class physical constraints (`throttle`, `mass`, `tank`, `stall_thrust`): 1098/1100 full 4-class exact; 2 cited-only records (`S4_07/H001` exact throttle only, `S4_07/H002` all NaN, **0 zero-fill**).

## 1.2 Cross-Task Transfer Matrix & Active Constraints
- **8x8 (C80, 56 off-diag Top-1 / 168 Top-3)**: Top-1 infeasible = `2/56` (3.6%), mean fuel degradation = `3.832%` (max `26.148%`); Top-3 infeasible = `12/168` (7.1%), mean deg = `5.894%`.
- **16-Task Overlap**: Unique Top-1 designs = `['H024', 'K007', 'K017', 'K023', 'K027', 'N027']`; K007 Top-1 on `10/16`, Top-3 on `12/16`, feasible on `14/16`, **infeasible on `['S4_11', 'S4_14']`**.
- **16-Task Top-1 Transfer (evaluated pairs = 213, missing = 27)**: infeasible = `33/213` (15.5%), mean deg when feasible = `3.029%` (max `53.704%`).
- **Optimal Design Shift (17D normalized L2)**: 8-task mean `0.8961` (max `1.6168`); 16-task mean `0.8858` (max `2.3746`).

## 1.3 Short-Budget Cold-Start Protocol Checkup (B=24, 4+4+16, 5 seeds)
### Strictly 10%-30% Feasible Suite (8 tasks: S4_02, S4_03, S4_04, S4_06, S4_07, S4_08, S4_11, S4_14_C80N; 40 episodes/arm)
| Arm | Hit Rate | First Feas (Penalized Mean) | First Feas (Found Mean) | Feasible Rate | Mean Rel Gap to Pool Opt (%) | Mean Min Viol |
|---|---:|---:|---:|---:|---:|---:|
| Random | 39/40 (97.5%) | 4.75 | 4.23 | 19.0% | 2.10% | 0.00008 |
| CEI_4plus20 | 40/40 (100.0%) | 3.77 | 3.77 | 27.9% | 0.01% | 0.00000 |
| CEI_4plus4plus16 | 40/40 (100.0%) | 4.28 | 4.28 | 27.3% | 0.02% | 0.00000 |
| P6_TC_Frozen | 39/40 (97.5%) | 4.92 | 4.41 | 30.8% | 0.00% | 0.00008 |
| P6_TC_Adapted | 39/40 (97.5%) | 4.92 | 4.41 | 31.2% | 0.20% | 0.00008 |
| P6_FSAF4_Frozen | 40/40 (100.0%) | 4.53 | 4.53 | 31.5% | 0.14% | 0.00000 |
| P6_FSAF4_Adapted | 40/40 (100.0%) | 4.78 | 4.78 | 30.6% | 0.20% | 0.00000 |
| P6_FSAF5_Frozen | 40/40 (100.0%) | 4.65 | 4.65 | 31.4% | 0.14% | 0.00000 |
| P6_FSAF5_Adapted | 40/40 (100.0%) | 4.72 | 4.72 | 31.2% | 0.20% | 0.00000 |

- **Paired CEI (4+20) vs Random (strict 10-30%, 40 pairs)**: W/T/L = **12/27/1**, Δfirst_feasible(pen) = `-0.97`, Δfeasible_rate = `+8.96%`, Δrel_gap = `-2.09%`.
- **Paired CEI (4+4+16) vs Random (40 pairs)**: W/T/L = **11/28/1**, Δrel_gap = `-2.09%`.
- **Paired CEI (4+20) vs P6_TC_Adapted (40 pairs)**: W/T/L = **2/36/2**, Δfirst_feasible(pen) = `-1.15`.

### Natural Hard Tasks Suite (S4_11 + S4_14_C80N + S4_14_FULL; 15 episodes/arm)
| Arm | Hit Rate | First Feas (Pen Mean) | Feasible Rate | Mean Rel Gap (%) | Mean Min Viol |
|---|---:|---:|---:|---:|---:|
| Random | 13/15 (86.7%) | 8.00 | 12.5% | 2.88% | 0.00046 |
| CEI_4plus20 | 15/15 (100.0%) | 5.27 | 20.6% | 0.03% | 0.00000 |
| CEI_4plus4plus16 | 15/15 (100.0%) | 6.27 | 18.9% | 0.06% | 0.00000 |
| P6_TC_Frozen | 12/15 (80.0%) | 8.80 | 35.0% | 0.00% | 0.00483 |
| P6_TC_Adapted | 12/15 (80.0%) | 9.00 | 35.3% | 0.00% | 0.00483 |
| P6_FSAF4_Frozen | 13/15 (86.7%) | 8.47 | 34.2% | 0.01% | 0.00551 |
| P6_FSAF4_Adapted | 13/15 (86.7%) | 8.80 | 32.2% | 0.01% | 0.00581 |
| P6_FSAF5_Frozen | 13/15 (86.7%) | 8.73 | 32.2% | 0.00% | 0.00652 |
| P6_FSAF5_Adapted | 13/15 (86.7%) | 8.80 | 31.9% | 0.00% | 0.00461 |

