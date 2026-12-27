# Concorde-MDO v2: Strict Equal-Area 19D Fixed-Root-Chord Supersonic Airliner MDO (`S_ref ≡ 358.25 m²`) with 5D TLAR (Sonic Boom & Full Tailless Stability), Frozen `#35 MSCA-v2`, Live SU2 Closed-Loop & Seamless Half-Model Delivery

[![Branch](https://img.shields.io/badge/branch-research%2Fconcorde--mdo--v2-0072B2)](#)
[![Issue](https://img.shields.io/badge/issue-%2338%20(from%20%2337)-009E73)](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/38)
[![Unit Tests](https://img.shields.io/badge/pytest-11%2F11%20PASS-009E73)](#reproducibility)

## 1. Mission & Three Iron Laws (Issue #38)

`Concorde-MDO v2` upgrades the Concorde-scale supersonic transport benchmark from `#36` (`concorde_mdo_22d/`) and `#37` (Stage 0) by enforcing **three non-negotiable engineering & scientific laws**:

1. **Strict Equal-Area 19D + 5 Permanent Golden Skeleton Invariants** (`concorde_airframe_v2.py`):
   - `L_fuse ≡ 61.66 m`, `D_fuse ≡ 2.88 m` (`H_fuse = 3.32 m`), `x_root ≡ 14.00 m`, `c_root ≡ 33.80 m` (`x_TE_root ≡ 47.80 m`), and **`S_ref ≡ 358.25 m²`** (`|S_ref - 358.25| < 0.05 m²`, verified `max|ΔS| = 0.000000 m²` across all 240 Stage 1 designs and 1,000 Stage 3 live SU2 designs!).
   - Given the 5D ogee S-wing shape variables `(sweep_in, sweep_mid, sweep_tip, eta_infl, te_sweep)`, `half_span_m` is uniquely inverted via exact 1D bisection / Citardauq closure (`half_span_m ∈ [11.2, 14.6] m`, `AR ∈ [1.40, 2.38]`, `Λ_LE(η) ∈ [42°, 82°]`), completely preventing optimizers from cheating takeoff, fuel tank, or sonic boom constraints by inflating wing area — while guaranteeing **100% seamless `Y=0` left-baseline vs. right-champion half-model overlays** with zero root-chord step.
   - Design vector: **16D geometry** (`3D` nose/area-rule waist + `5D` equal-area ogee S-wing + `6D` segmented CST airfoil/twist + `2D` single vertical tail) + **2D VCE propulsion** (`TW_sl_reheat`, `BPR_cycle`) + **1D cruise dynamic pressure** (`q_cr_kpa`) = **19D**.
2. **Byte-Identical Frozen `#35 MSCA-v2` Core (Zero Architectural Edits)**:
   - Strictly imports `msca_v2_frozen/{msca_v2.py, gp_atoms_v2.py}` with runtime SHA-256 verification on every execution (`tau_dim=5, n_constraints=5`, zero geometric prior head $\Phi_\theta$, zero annealing gate $\lambda_\theta$):
     - `msca_v2_frozen/msca_v2.py`: `49d011c8c53a2e3d8eed1a813d48098e7830875e6b71fb20ec8d203398c75ef4`
     - `msca_v2_frozen/gp_atoms_v2.py`: `806b1c1d081d4506851875a1232ddd672c1ff276038ac093801ee33da6814c1d`
3. **Strict Isolation, Clean Repository Hygiene & 100% Scientific Honesty**:
   - All work confined strictly to `supersonic_mdo_cfd/concorde_mdo_v2/` on branch `research/concorde-mdo-v2` (`OUTSIDE_FILES = 0`, `FORBIDDEN_HEAVY (.su2/.dat/.vtu/.vtp/runs/) = 0`, `min_free_ram >= 8.95 GiB > 6.21 GiB`). All negative results, limitations, and solver/mesh nuances are disclosed transparently.

---

## 2. End-to-End Experimental Ledger & Verified Results

### Stage 0 + 0b: Official Blueprint Replication, Grid Independence & Equal-Area 19D Closure
- **`C_TRUE_000`**: `L = 61.66 m`, `b/2 = 12.80 m`, `S_ref = 358.25 m²`, `AR = 1.830`, `c_root = 33.80 m` (`[14.00, 47.80] m`), subsonic-to-supersonic aerodynamic center shift `+13.5%–14.4% MAC`.
- **3-Tier Half-Model Grid Independence**: `30/30 = 100%` SU2 convergence; `lc_prod = 0.36 m` (`133k` tets) achieves `mean |Δ(L/D)| = 1.33% < 2.0%` vs fine `lc = 0.28 m` (`251k` tets).
- **Stage 0b Equal-Area Audit**: `11/11` pytest PASS (`test_concorde_v2_stage0.py`, incl. `test_11_exact_equal_area_closure`); 4 equal-area corners + `C_TRUE_000` (`55/55 = 100.00%` SU2 convergence, `1.36 core-h`, `figures/stage0_fig02_19d_equal_area_corners.{png,pdf}`).

### Stage 1 (Gate 1 PASS): 240 Equal-Area Configs × 11 SU2 Runs (`2,640` Cases) & 5-Constraint Switching
- **Dataset**: `datasets/source_240_concorde_v2.{parquet,csv}` + `datasets/source_240_av_features_v2.{parquet,csv}` (precomputed 6-Mach 3D Mach-plane volume areas $A_V(x)$).
- **Reliability**: `max|ΔS| = 0.000000 m²`, `AR ∈ [1.405, 2.374]`, Gmsh watertight half-model mesh **`239/240 = 99.58%`** (only `CON240_037` `MESH_FAIL`), meshed SU2 strict convergence **`2,629/2,629 = 100.00%`** (`0` diverged, `0` unconverged, `0` fallbacks), **`115.95 CPU core-h`**, `min_free_ram = 9.60 GiB`.
- **12-Task 5D TLAR Differentiation (`validation/task_diff_audit_v2.json`)**:
  - Cross-task Top-1 infeasibility = **`54.55%`** (`60/110 >= 25%`).
  - **All 5 physical constraints (`g1..g5`) switch as #1 dominant constraint** across the 12 tasks (`g1` Tank/Cabin, `g2` Transonic/Cruise Prop, `g3` TOFL/Vapp/Tailstrike, `g4` Long+Dir Tailless Stability & Trim, `g5` Whitham-Carlson Sonic Boom).
  - Under strict `S_ref ≡ 358.25 m²`, same-Mach tasks separate cleanly (`M2.02 Nom` vs `LowBoom80` L2 = `1.259`; `M1.50 ShortField` vs `LowBoom` L2 = `1.456`).

### Stage 2 (Gate 2 PASS): 16D Ridge+Physics+TE-Gap ARD GP Surrogate, 172-Task 5D Suite & Frozen `MSCA-v2`
- **Key Aerodynamic / Surrogate Discovery (`te_gap` Bimodal Base Drag)**: Across the 239 meshed Stage 1 configs, `132` meshed with sharp TE (`te_gap=0.0`) and `107` triggered Gmsh blunt-TE fallback (`te_gap=0.0005–0.0030 m`, `+8.9 drag counts` mean Euler base drag). Upgrading `ConcordeV2Surrogate16D` to **GCV-Ridge (`16D` + `8D` exact analytical geometry features + `2D` `te_gap` nuisance covariate) + `16D` ARD Matérn-5/2 GP residual** (evaluated at canonical sharp `te_gap=0.0`) lifted 5-fold CV dramatically (`validation/stage2_surrogate_cv_audit_v2.json`):
  - **33 Aero Targets**: mean $R^2 = \mathbf{0.7378}$ (median `0.7752`, vs `0.6757` blind no-TE and `0.6052` plain 16D GP); supersonic `log_CD0_p` RMSE = `4.19–4.54 counts`.
  - **12 Boom $A_V$ Targets**: mean $R^2 = \mathbf{0.9994}$.
  - **End-to-End 5-Fold OOF Mission CV**: Fuel $R^2 = \mathbf{0.845\text{–}0.882}$ (MAPE `2.59%–3.39%`, $\rho = \mathbf{0.933\text{–}0.955}$), Sonic Boom $R^2 = \mathbf{0.959\text{–}0.996}$ (**RMSE `0.50–0.79 Pa`**, $\rho = \mathbf{0.977\text{–}0.998}$), 5-constraint feasibility accuracy **`88.7%–97.9%`**.
- **Strict 5D-Isolated 172-Task Suite (`validation/tasks_172_concorde_v2.json`)**: `Train_96 (96)` / `Val_24 (24)` / `Test_ID_24 (24)` / `Test_OOD_16 (16, 4 rings incl. 72–78 Pa LowBoom)` / `Test_FastAdapt_12 (12, HotHigh / TSFC+8% / CGHalf)`, all inter-split distances strictly **`min d_w >= 0.1405`**.
- **8-Arm Main Benchmark (`All_52 = 52 × 3 = 156 episodes/arm`, `n_0=6, B=40`)** (`validation/stage2_msca_v2_benchmark_v2.json`, frozen checkpoint SHA-256 `605556570af2583a1894470504afc618ed5b86e639725b6e734e7e7b17b8535e` early-stopped strictly on `Val_24`):

| Arm (`B=40`) | `Test_ID_24` (Hit / Gap%) | `Test_OOD_16` (Hit / Gap%) | `Test_FastAdapt_12` (Hit / Gap%) | **`All_52` (Hit / Gap% / FF)** | CPU (ms/step) |
|---|---:|---:|---:|---:|---:|
| `Random_Sobol` | `97.2% / +8.47%` | `95.8% / +11.25%` | `86.1% / +15.91%` | `94.2% / +11.04% / 10.85` | `8.9` |
| `DE_Constrained` | `97.2% / +9.18%` | `89.6% / +13.05%` | `86.1% / +16.90%` | `92.3% / +12.15% / 11.84` | `0.0` |
| `SCBO` | `100.0% / -1.20%` | `100.0% / -0.47%` | `100.0% / +2.84%` | `100.0% / -0.04% / 7.56` | `25.6` |
| `LogCEI` | `100.0% / -5.41%` | `100.0% / -6.09%` | `100.0% / +1.05%` | `100.0% / -4.13% / 6.56` | `10.6` |
| `MSCA_v2_Frozen (K=0)` | `100.0% / -4.25%` | `100.0% / -6.76%` | `100.0% / +1.08%` | `100.0% / -3.79% / 6.64` | `11.7` |
| **`MSCA_v2_Adapted (K=4)`** | `100.0% / -4.59%` | `100.0% / -6.27%` | **`100.0% / +0.03%`** | `100.0% / -4.04% / 6.54` | `37.4` |
| `RGPE_Transfer_cEI` | `100.0% / -7.43%` | `100.0% / -6.86%` | `100.0% / -1.43%` | `100.0% / -5.87% / 6.15` | `14.8` |
| `WarmStart_CEI` *(in B=40)* | `100.0% / -8.68%` | `100.0% / -8.92%` | **`97.2%`** `/ -1.91%` | `99.4% / -7.19% / 6.69` | `11.6` |

- **Honest Takeaways & Ablation Findings (`validation/stage2_ablations_concorde_v2.json`)**:
  - `MSCA_v2_Adapted` achieves `100.0%` feasibility hit across all 156 episodes, significantly outperforms `Random_Sobol`, `DE_Constrained`, and `SCBO` (`-4.00%`, $p_{\rm Holm} < 10^{-6}$), beats `LogCEI` and `MSCA_v2_Frozen` on `Test_FastAdapt_12` (`+0.03%` vs `+1.05% / +1.08%`; specifically **`HotHigh +1.82%`** vs `WarmStart +5.74% (91.7% hit)` / `SCBO +5.76%` / `LogCEI +4.10%`, and **`CGHalf -1.82%`** vs `Frozen -0.15%` / `LogCEI -0.22%`), and beats **all** component ablations on `Rep_FastAdapt_12` (`-0.56%` vs `LogCEI +1.27%`, `Frozen +0.26%`, `wo_FiLM -0.10%`, `wo_5Group +0.03%`, `wo_iMAML +0.43%`).
  - Conversely, in this tight equal-area 19D corridor, direct geometric/surrogate transfer (`WarmStart_CEI -7.19%`, `RGPE -5.87%`) significantly outperforms acquisition-weight-only transfer (`MSCA_v2_Adapted -4.04%`, statistically tied with `LogCEI -4.13%` on `All_52`), and on `Rep_ID_12`/`Rep_OOD_8` `wo_5Group_Scalar` and `wo_FiLM_Concat` slightly outperform full `MSCA_v2` because offline `cl_weight=2.0` down-weights non-dominant constraints toward $\gamma_k \approx 0.65\text{–}0.75$.

### Stage 3 (Live Half-Model SU2 Closed-Loop + RCAIDE 1.5.0 + L3 SA-RANS)
- **Live SU2 Compute & Reliability (`validation/stage3_live_su2_results_v2.json`)**: `1,000` billed equal-area designs (`0` L0 rejects), **`993/1,000 = 99.30%`** Gmsh mesh success, **`4,965/4,965 = 100.00%`** meshed SU2 strict convergence (`0` diverged, `0` unconverged, `6` fallbacks), `3,618` new runs + `1,348` cache hits (`26.96%`), **`126.541 CPU core-h`**, `min_free_ram = 8.95 GiB`.
- **Stage 3.1 / 3.2 Champions (`validation/stage3_champions_rcaide_v2.json`, `champions/*.stl`)**:

| Target | Winning Arm / Status | `S_ref` / `AR` | Online 5-Case vs Full 11–13-Case (`M=0.85` Err) | Cruise `L/D` / Boom (Pa) | `SM_low / SM_cr / Cnβ` | RCAIDE MTOW Diff |
|---|---|---:|---:|---:|---:|---:|
| `P3_ID_M202_Nom` | `WarmStart_CEI` (Feas) | `358.25 / 1.410` | `52.08t` vs `51.43t` (`-1.26%`) | `7.65 / 86.98` | `+2.6% / +5.5% / 0.00118` | `-2.81%` |
| `P3_ID_M202_LowBoom` | `WarmStart_CEI` (Feas)* | `358.25 / 1.512` | `49.64t` vs `48.78t` (`-1.73%`) | `7.63 / 77.13` | `+1.9% / +5.5% / 0.00114` | `-3.02%` |
| `P3_ID_M150_ShortField` | `WarmStart_CEI` (Feas) | `358.25 / 1.637` | `41.51t` vs `40.93t` (`-1.40%`) | `8.96 / 96.84` | `+2.0% / +5.5% / 0.00139` | `-0.47%` |
| `P3_OOD_M238_HighMach` | `WarmStart_CEI` (Feas) | `358.25 / 1.622` | `62.01t` vs `61.05t` (`-1.56%`) | `7.03 / 76.01` | `+3.0% / +5.7% / 0.00102` | `-4.96%` |
| `P3_ADAPT_M202_HiddenShift` | `WarmStart_CEI` (**Near-Feas `minV=0.0104`**) | `358.25 / 1.542` | `62.81t` vs `61.88t` (`-1.48%`) | `6.80 / 92.04` | `+0.8% / +8.1% / 0.00197` | `-2.77%` |

*\*Notable live-SU2 highlight*: On `P3_ID_M202_LowBoom`, `MSCA_v2_Frozen` achieved **`49,724.84 kg` (`77.88 Pa`, `AR=1.838`)** — within `0.18%` of `WarmStart_CEI` and beating `LogCEI` (`53.01 t`, by `-3.28 t` / 21 live steps saved!) and `SCBO` (`51.96 t`); on `P3_OOD_M238_HighMach`, `MSCA_v2_Frozen (13/40)` and `MSCA_v2_Adapted (12/40)` achieved the highest feasible yield of all 5 arms. Under simultaneous `HotHigh + CGHalf` on fixed `S_ref ≡ 358.25 m²` (`P3_ADAPT_M202_HiddenShift`), the feasible island shrinks below `0.8%`, so all 5 arms reached `g1, g2, g4, g5 < 0` with only `g3` TOFL remaining `+1.0%–2.9%` (`+36 m` to `+102 m` over `3500 m`) within `B=40`.
- **Stage 3.3 L3 Viscous SA-RANS (`validation/stage3_l3_rans_audit_v2.json`, `0.818 core-h`, `lc=0.28 m`)**: All **3 strictly feasible champions** (`Nom`, `LowBoom`, `M238_OOD`) are **`3/3 = 100%` ranking-consistent** vs `C_TRUE_000` between Euler+$C_f$ and SA-RANS (`3/4` overall; near-feasible `CHAMP_M202_Adapt` fell back to Tier 6 `149k` tets / `te_gap=2.5 mm` and reversed). Note `has_prism_layers=False` (isotropic tets, est. flat-plate $y^+ \approx 3.0\text{–}4.4 \times 10^4$), so SA-RANS serves as a viscous pressure-distribution & ranking cross-check rather than a $y^+ \sim 1$ skin-friction benchmark.

---

## 3. Publication Figure Catalog (`figures/`, 10/10 Visually Audited, 300 DPI PNG + Vector PDF + CSVs)

1. `fig01_concorde_v2_grid_and_source240_audit.{png,pdf}` — `C_TRUE_000` grid independence (`1.33%`), 240 equal-area 6-Mach `L/D` envelope, `+13.5% MAC` `x_ac` shift & `100.00%` SU2 convergence.
2. `fig02_concorde_v2_transfer_5constraints_drift.{png,pdf}` — 12-task 5D transfer matrix (`54.5%` off-diag infeasibility), all 5 constraint groups (`g1..g5`) switching, equal-area 19D + `AR` drift.
3. `fig03_p2_surrogate_cv_and_5d_task_map.{png,pdf}` — 16D Ridge+Phys+TE ARD GP 5-fold CV heatmap (`Aero=0.738, Boom AV=0.999`) & 172-task 5D projections (incl. `Δp_boom` axis).
4. `fig04_p2_id24_ood16_convergence_and_radius.{png,pdf}` — `Test_ID_24` & `Test_OOD_16` 8-arm convergence, 5D transfer radius $d_{\rm OOD}$ decay, and `N_train` sample efficiency.
5. `fig05_p2_fast_adapt_12_and_5weights_evolution.{png,pdf}` — `Test_FastAdapt_12` by hidden shift (`HotHigh / TSFC+8% / CGHalf`) & online CAVIA 5-group weights $\gamma_1\dots\gamma_5(t)$ and $\|\phi(t)\|_2$.
6. `fig06_p2_ablations_and_breakeven.{png,pdf}` — `#35`-aligned component ablation matrix, millisecond CPU latency (`10.6–37.4 ms`), and amortization break-even $K^*$.
7. `fig07_p3_live_su2_5tasks_convergence.{png,pdf}` — All 5 live-SU2 targets convergence (`Nom`, `LowBoom`, `ShortField`, `HighMach`, plus `minV(t)` trace on `HiddenShift`) & feasible yield.
8. **`fig08_p3_seamless_halfmodel_geometry_and_19d.{png,pdf}`** — **100% seamless `Y=0` left-baseline (`C_TRUE_000`) vs. right-champion equal-area overlays** for all 5 targets + nose/waist/vtail side views + 19D scorecard.
9. **`fig09_p3_rcaide_rans_halfmodel_cp_and_boom.{png,pdf}`** — RCAIDE 1.5.0 9-segment altitude/Mach trajectories, L3 SA-RANS vs Euler+$C_f$ ranking (`3/4` overall, `3/3` feasible), **seamless half-model L3 SA-RANS upper-surface $C_p$ contour**, and Whitham equivalent area $A_e(x)$ sonic-boom mechanism.
10. `fig10_end_to_end_cost_ledger_v2.{png,pdf}` — Complete end-to-end compute ledger (**`249.9 CPU core-h`** total), convergence/cache reliability, and executive scorecard.

---

## 4. Reproducibility

```powershell
# 0. Unit tests (11/11 PASS, incl. exact equal-area closure)
pytest supersonic_mdo_cfd/concorde_mdo_v2/test_concorde_v2_stage0.py -v

# 0b. Equal-area 19D corner audit
python supersonic_mdo_cfd/concorde_mdo_v2/stage0b_equal_area_audit.py --concurrent 5 --ranks 4

# 1. Stage 1: 240 equal-area configs x 11 SU2 runs + 12-task 5-constraint audit
python supersonic_mdo_cfd/concorde_mdo_v2/stage1_source240_concorde_v2.py --concurrent 5 --ranks 4

# 2. Stage 2: 16D surrogate CV + 172-task 5D suite + frozen MSCA-v2 8-arm & 5 ablations (0 new SU2)
python supersonic_mdo_cfd/concorde_mdo_v2/stage2_surrogate_and_tasks_v2.py --workers 16
python supersonic_mdo_cfd/concorde_mdo_v2/stage2_msca_v2_concorde_v2.py --workers 16 --epochs 50 --k-steps 4

# 3. Stage 3: Live SU2 closed-loop (3a smoke -> 3b + 3.2 champions/RCAIDE/STLs -> 3.3 L3 SA-RANS)
python supersonic_mdo_cfd/concorde_mdo_v2/stage3_live_su2_concorde_v2.py --stage 3a --concurrent-arms 5 --ranks 4 --gmsh-threads 1
python supersonic_mdo_cfd/concorde_mdo_v2/stage3_live_su2_concorde_v2.py --stage 3b --concurrent-arms 5 --ranks 4 --gmsh-threads 1 --post-champions
python supersonic_mdo_cfd/concorde_mdo_v2/stage3_l3_rans_concorde_v2.py --ranks 16 --lc-airframe 0.28 --max-iter 500

# 4. Stage 4: All 10 publication figures (300 DPI PNG + PDF + CSV source tables)
python supersonic_mdo_cfd/concorde_mdo_v2/stage4_concorde_v2_plots.py
```
