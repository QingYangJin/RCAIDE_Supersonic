# MSCA-Unified: Feasibility-Adaptive & Shift-Guarded Meta-Learned Acquisition for Multi-Task Constrained Aircraft MDO

This directory contains the self-contained, publication-ready codebase, statistical audit files, watertight champion geometries, L3 SA-RANS surface flow slices, 6 LaTeX source CSV tables (`tables_latex/`), and **13 bilingual SMO benchmark figures** (`figures/en/*.{pdf,png}`, `figures/zh/*.png`, `figures/source_tables/*.csv`) for the unified **MSCA (Meta-Learned Surrogate-Conditioned Acquisition)** framework submitted to *Structural and Multidisciplinary Optimization (SMO)*.

One **dimension-agnostic** implementation ([`msca_core.py`](msca_core.py) + [`policies_unified.py`](policies_unified.py)) runs identically across three hierarchical test suites:
1. **Level 1 · Synthetic Constrained Benchmarks** (90 unseen tasks across 10D Ellipsoid, 6D Hartmann, and 12D Ackley with mixed linear/nonlinear constraints).
2. **Level 2 · 17D Subsonic Transport Aircraft MDO** (96 tasks on hierarchical GP surrogates + 7 blind tasks × 5 seeds + real 6-factor ablations on live 7-segment **RCAIDE v0.3 VLM**).
3. **Level 3 · 19D Strictly Equal-Area Supersonic Concorde MDO** ($S_{\rm ref} \equiv 358.25\,\mathrm{m}^2$; 172 tasks incl. ID/OOD/Hidden-Shift FastAdapt + **5 blind targets × 5 independent random seeds = 125 paired live half-model Gmsh + SU2 8.5 CFD episodes**, verified by full 11-case polar closure, **RCAIDE 1.5.0** 9-segment mission closure, and **SU2 L3 adiabatic SA-RANS**).

---

## 1. Unified Method Overview

The unified acquisition score for candidate $x \in [0, 1]^d$ under augmented task descriptor $\tilde{\tau}$ at step $t$ of budget $B$ with GP posterior atoms $\mathcal{A}(x)$ (standardised EI, EVR, exploration std, and per-constraint feasibility log-probabilities $\log \Phi_k(x)$) is:

$$
\alpha_{\rm unified}(x; \mathcal{D}_t, \tilde{\tau}) = I_{\rm feas}(w_{\rm EI}\tilde{\ell}_{\rm EI} + w_{\rm exp}\tilde{\sigma}_F) + (1 - I_{\rm feas})w_{\rm EVR}\tilde{\ell}_{\rm EVR} + \sum_{k=1}^{K_c}\gamma_k(\tilde{\tau}, \phi_t)\,\tilde{\ell}_{{\rm PoF},k} + \lambda_{\rm ann}(t)\,\eta_{\rm prior}(\mathcal{D}_t, \tilde{\tau})\,w_{\rm prior}\,\tilde{\Phi}_{\rm prior}(x \mid \tilde{\tau})
$$

1. **Shared Single-Scale Log Atoms + FiLM + Bounded Physical Weights + 8D CAVIA**: Shared scale $S_t = \mathrm{std}(L_{\rm CEI}(C_t)) + \varepsilon$ prevents inactive-constraint amplification; FiLM task conditioning modulates bounded discipline weights $\gamma_k = \exp(\ln 4\cdot\tanh(\lambda_{\rm ann}\delta_k)) \in [0.25, 4.0]$; an 8D latent vector $\phi_t$ adapts online with $K=4$ zero-CFD proximal steps and automatic LOO rollback.
2. **Feasibility-Adaptive Budget Annealing $\lambda_{\rm ann}(t)$**:
   - While feasible count $N_{\rm feas}(t) < N_{\rm sat}$ ($N_{\rm sat}=4$), $\lambda_{\rm ann}(t) \equiv 1.0$, keeping full constraint-discovery power during infeasible recovery and hidden shifts.
   - Once $N_{\rm feas}(t) \ge N_{\rm sat}$ at step $t_{\rm sat}$, $\lambda_{\rm ann}(t) = 1 - \tilde{s}(t)^{p_{\rm ann}}$ smoothly decays toward exact `LogCEI` ($\lambda_{\rm ann}(B)=0$), with $p_{\rm ann}$ meta-learned end-to-end (L1 `1.67`, L2 `2.17`, L3 `1.50`).
3. **Shift-Guarded $\pi$BO Kernel Design Prior $\Phi_{\rm prior}(x \mid \tilde{\tau})$**:
   - Smooth Gaussian mixture over top-$m$ source optima gated online by $\eta_{\rm prior}(\mathcal{D}_t, \tilde{\tau}) = \eta_{\rm dist}(d_{\min})\cdot\eta_{\rm emp}(\text{prior viol.}) \in [0, 1]$, cutting negative transfer to $\eta_{\rm prior}\to 0$ under hidden shifts.
4. **Orthogonal Shift-Guarded `WarmStart-MSCA`**:
   - Evaluates top-$k$ ($k=3$) nearest source optima inside budget $B$ (zero free evaluations), triggering stateless early abort when evaluated warm-start points are infeasible without improving violation over $\mathcal{D}_{n_0}$.

---

## 2. Summary of Quantitative Results

### 2.1 Level 1 · Synthetic Math Benchmarks (90 Unseen Tasks, $B=48$, $n_0=6$ Shared Sobol)

| Family (All-30 Unseen Tasks) | `MSCA_Unified` (Cold) | `WarmStart_MSCA` | `LogCEI` | `LogCEI_DimScaled` (ICML'24) | `IterDecay_Prior` (ICLR'26) | `SCBO` | `MSCA_Unified` vs `LogCEI` ($p_{\rm Holm}$) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **10D Ellipsoid** (Mean Regret ↓) | **0.0415 (#1)** | 0.0442 | 0.1127 | 0.0540 | 0.0522 | 0.0631 | **`0.00068`** |
| **6D Hartmann** (Mean Regret ↓) | **0.1576 (#1)** | 0.1688 | 0.1862 | 0.2094 | 0.1621 | 0.2273 | `0.594` |
| **12D Ackley** (Mean Regret ↓) | **0.1633 (#1)** | 0.1683 | 0.2913 | 0.4055 | 0.1801 | 0.3087 | **`0.00069`** (vs DimScaled `1.03e-5`) |

---

### 2.2 Level 2 · 17D Subsonic Transport MDO (HGP 16×3 + Live v0.3 RCAIDE 7×5)

#### Live v0.3 RCAIDE Blind Benchmark (6 Solvable Tasks × 5 Seeds = 30 Episodes/Arm, $B=48$)

| Arm | Track | Hit Rate | First Feas. ↓ | **`EarlyFeas15` ↑** | `t=15` Gap ↓ | **`t=48` Pen. Gap ↓** | Mean Best Fuel (kg) ↓ | Extreme `O4_05` minV ↓ |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`WarmStart_MSCA`** | Guarded Warm-Start | **100.0%** | **5.03** | **61.33%** | **13.72%** | **3.45% (#1)** | **16,030.5** | **0.00567 (#1)** |
| `WarmStart_CEI` | Warm-Start Baseline | 100.0% | 5.03 | 61.33% | 14.01% | 3.81% | 16,151.6 | 0.00621 *(1/5 hit)* |
| **`MSCA_Unified`** | **Cold-Start Unified** | **100.0%** | **6.23** | **52.00%** | **21.18%** | **5.06% (#1 Cold)** | **16,380.6** | **0.00936** |
| `LogCEI` | Cold-Start BO | 100.0% | 6.90 | 47.78% | 35.44% | 6.66% | 16,421.6 | 0.03251 |
| `MSCA_v2_Adapted` | Prior Meta-BO | 100.0% | 6.90 | 50.00% | 30.89% | 7.88% | 16,672.1 | 0.02564 |
| `SCBO` | Trust-Region BO | 100.0% | 10.83 | 22.67% | 41.21% | 11.85% | 17,077.4 | 0.08313 |
| `PSO` / `Sobol` | Non-BO | 93.3% / 80.0% | 16.1 / 18.5 | 18.0% / 18.0% | 52.2% / 55.7% | 26.59% / 32.60% | 19,827 / 21,378 | 0.125 / 0.284 |

- **Real RCAIDE 6-Factor Ablation (`I4_04 + O4_01`, seeds 401–403, $n=6$)**: Monotonic degradation upon removing any component — `MSCA_Unified Full (3.83%)` vs `w/o Annealing (4.64%)`, `LogCEI (6.41%)`, `w/o Kernel Prior (7.53%)`, `w/o FiLM (8.37%)`, `w/o CAVIA (8.59%)`, and `w/o 4-Group ScalarFeas (9.65%)`.
- **Real Online Physics Weight Alignment (7 tasks × 4 constraint groups, $n=28$)**: **`Pearson r = 0.8937` ($p = 1.54\times 10^{-10}$)**, **`Spearman ρ = 0.7343` ($p = 8.66\times 10^{-6}$)**.

---

### 2.3 Level 3 · 19D Equal-Area Concorde MDO (Offline 52×3 + Stage 1b + **5-Target × 5-Seed Live SU2 8.5**)

#### Offline 52 Unseen Tasks × 3 Seeds (Incl. 2024–2026 Modern BO Baselines)

| Arm | All-52 Gap ↓ | ID-24 ↓ | OOD-16 ↓ | FastAdapt-12 ↓ | `hot_high` B20 / B40 ↓ | `hot_high` FF ↓ |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`MSCA_Unified_DimScaled`** *(Zero-Retrain Orthogonal)* | **-8.65% (#1)** | -9.61% | **-8.61%** | **-6.77% (#1)** | **-1.02% / -8.59%** | **9.33** |
| `IterDecay_Prior_LogCEI` *(ICLR 2026 Fixed Decay)* | -8.40% | **-10.17%** | -8.29% | -4.99% | `+18.61%` / -4.96% | 15.67 |
| **`WarmStart_MSCA`** *(65 Shift-Guard Aborts)* | **-8.15%** | -9.53% | -7.83% | -5.81% | +1.76% / -6.47% | 9.67 |
| **`MSCA_Unified`** *(Isotropic GP Cold-Start)* | **-7.93%** | -9.05% | -7.58% | **-6.14%** | +0.93% / -5.62% | **9.67** |
| `WarmStart_CEI` / `RGPE` / `LogCEI_DimScaled` / `LogCEI` | -7.19 / -5.87 / -4.55 / -4.13% | — | — | -3.27 / -2.97 / -2.62 / -2.62% | — | — |

#### Live Half-Model SU2 8.5 Paired 5-Seed Campaign (**5 Targets × 5 Seeds × 5 Arms = 125 Live 3D CFD Episodes**, $B=40$)

| Arm (`4 Feasible Targets × 5 Seeds = 20 Paired Live SU2 Eps`) | Hit Rate | First Feas. ↓ | **`EarlyFeas15` ↑** | `t=15` Gap ↓ | **`t=40` Mean ± SD / Med [IQR] / 95% CI ↓** | `MSCA_Unified` Paired `W/T/L` & **Holm–Wilcoxon** |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`MSCA_Unified` (Cold-Start)** | **100.0% (20/20)** | 8.60 | **36.3%** | 16.12% | **`6.35% ± 4.73%`** / `5.24% [5.02]` / `[4.45, 8.44]` | **#1 Overall (39% lower SD than WS-CEI)** |
| `WarmStart_CEI` | 100.0% (20/20) | **8.35** | **38.3%** | **8.73%** | `6.85% ± 7.71%` / `5.72% [2.35]` / `[4.38, 10.57]` | `9W/11L` (`-0.49 pp`, `p_Holm=0.622`) |
| `WarmStart_MSCA` | 100.0% (20/20) | 11.05 | 27.0% | 25.07% | `10.88% ± 10.71%` / `6.04% [12.11]` / `[6.66, 15.70]` | `10W/10L` (`-4.53 pp`, `p_Holm=0.491`) |
| `SCBO` | 100.0% (20/20) | 10.20 | 15.7% | 31.22% | `15.24% ± 7.65%` / `12.68% [14.44]` / `[12.02, 18.55]` | **`16W/4L (80%)`**, `-8.88 pp`, **`p_Holm = 0.00212`** |
| `LogCEI` | 95.0% (19/20) | 13.25 | 23.3% | 43.25% | `22.30% ± 13.98%` / `19.22% [15.76]` / `[16.76, 28.58]` | **`18W/2L (90%)`**, **`-15.94 pp`**, **`p_Holm = 0.000107`** |

- **All 5 Targets × 5 Seeds (`N=25` paired live SU2 eps/arm)**: `MSCA_Unified` remains **#1 Overall (`17.73%`)** vs `WarmStart_CEI` (`18.33%`), `WarmStart_MSCA` (`21.28%`, lowest overall mean violation `0.00579`), `SCBO` (`25.33%`, `20W/5L`, **`p_Holm=0.00151`**), and `LogCEI` (`28.01%`, `19W/6L`, **`p_Holm=0.00215`**).
- **Verified 5-Seed Champion Airframes (Full 11-Case + RCAIDE 1.5.0 9-Seg + Watertight STL + Fresh L3 SA-RANS)**:
  - `P3_ID_M202_Nom`: `MSCA_Unified` (`full11 = 48,549.0 kg`, `boom = 82.53 Pa`, `L3 SA-RANS L/D = 9.56`)
  - `P3_ID_M202_LowBoom`: `MSCA_Unified` Wave 3 (`full11 = 47,095.0 kg`, `boom = 78.69 Pa ≤ 80`, `L3 SA-RANS L/D = 8.98`)
  - `P3_ID_M150_ShortField`: `WarmStart_MSCA` (`full11 = 40,298.6 kg`, `boom = 93.81 Pa`, `L3 SA-RANS L/D = 7.91`)
  - `P3_OOD_M238_HighMach`: `MSCA_Unified` Wave 2 (`full11 = 58,030.0 kg`, `boom = 78.10 Pa`, `L3 SA-RANS L/D = 8.19`)
  - `P3_ADAPT_M202_HiddenShift`: `LogCEI` Wave 3 1/5 hit (`full11 = 57,232.8 kg`, `L3 SA-RANS L/D = 8.61`; `WarmStart_MSCA` achieved lowest non-hitting mean violation `0.02896` across 5 seeds).

---

## 3. Single-Step Wall-Clock Breakdown, $O(1)$ Scalability & Lifecycle Compute Ledger

- **Single-Step Wall-Clock Breakdown** ([`validation/wallclock_o1_scaling_benchmark.json`](validation/wallclock_o1_scaling_benchmark.json)):
  - Real `Gmsh + SU2 8.5` 5-case CFD: `143.9 s` (`99.97%`); Real `RCAIDE v0.3` 7-seg VLM: `387.6 s` (`99.99%`).
  - **`MSCA_Unified` online decision overhead**: **`41.1 ms` (`0.03%` of SU2)** = Target+Constraint GPs `18.6 ms` + 8D CAVIA ($K=4$ + LOO rollback) `21.7 ms` + Shift-Guarded $\pi$BO Prior `0.47 ms` + FiLM Forward `0.29 ms`.
- **$O(1)$ vs $O(N_{\rm src})$ CPU Scalability ($N_{\rm src} = 5 \to 240$)**: `MSCA_Unified (K=4)` stays flat at **`41.0–48.5 ms`** (`K=0`: `19.8–22.5 ms`), whereas `RGPE_Transfer_cEI` grows linearly (`19.4 → 59.2 ms`, `+17.0 ms / 100 tasks`), crossing `MSCA_Unified` at $N_{\rm src} \approx 145$.
- **Full Lifecycle Compute & Cache-Reuse Savings (`#39 + #40`)**: Total new compute across all 3 offline levels, 17D real RCAIDE (7×5), and 19D live SU2 (5×5, `19,860/20,000 = 99.30%` SU2 convergence, `0` diverged) = **`958.2` core-h**, while baseline & cache reuse saved **`1,439.6` core-h (`60.0%` net compute savings)**. Full ledger in [`validation/smo_final_unified_audit_v2.json`](validation/smo_final_unified_audit_v2.json).

---

## 4. Transparent Limitations & Operational Boundaries

1. **Tight Hard-Constraint Warm-Start Abort (`P3_ID_M202_LowBoom`)**: Across all 5 live SU2 seeds, `WarmStart_MSCA`'s first warm-start candidate exceeded the `80 Pa` boom bound and triggered early abort, yielding `59.3 ± 5.9 t`, whereas cold-start `MSCA_Unified` avoided hard-seed lock-in and won LowBoom (`50.3 ± 2.3 t`, best `47.8 t`). Thus cold-start `MSCA_Unified` is recommended whenever hard feasibility boundaries tighten sharply relative to the source bank.
2. **Shift-Guard on Soft Prior vs Hard Warm-Start**: On nominal ID tasks (`Rep_32`), conservative Shift-Guard damping on the soft additive prior slightly attenuated pull (`NoShiftGuard -7.89%` vs `Full -7.43%`), while on hard budget-consuming `WarmStart_MSCA` it prevented severe negative transfer (`65` aborts, FastAdapt hit `97.2% → 100%`).
3. **Fixed Decay vs Feasibility-Adaptive Annealing**: `IterDecay_Prior_LogCEI` (ICLR 2026) excels on nominal ID (`-10.17%` on 19D ID-24) but stalls under hidden shifts (`hot_high B20=+18.61%`), whereas zero-retrain orthogonal `MSCA_Unified_DimScaled` dominates both regimes (`All_52 = -8.65%`, `hot_high B20=-1.02% / B40=-8.59%`).
4. **Ultra-Narrow Hidden-Shift Live Target (`P3_ADAPT_M202_HiddenShift`)**: Only 1 of 25 live SU2 runs (`LogCEI`, Wave 3) hit strict feasibility (`58,114 kg`), while `WarmStart_MSCA` (`0.0290`) and `MSCA_Unified` (`0.0323`) maintained lower mean violation than `WarmStart_CEI` (`0.0425`) and `SCBO` (`0.0571`).
5. **Memory Footprint**: All 19D live SU2 waves maintained `min_free_ram ≥ 9.45 GiB` (`≥ 20.83 GiB` in Waves 3–4); during 17D real RCAIDE at `workers=20`, simultaneous VLM peaks transiently dipped free RAM to `4.33 GiB` (zero OOM; use `--workers 12–16` to stay `> 8 GiB` on 32 GiB machines).

---

## 5. Bilingual Publication Figures (13 Figures) & LaTeX Source Tables (6 CSVs)

Generated from [`plotting/generate_smo_bilingual_figures.py`](plotting/generate_smo_bilingual_figures.py) & [`plotting/generate_smo_latex_tables.py`](plotting/generate_smo_latex_tables.py):
- **13 Bilingual Figures** (`figures/en/*.{pdf,png}`, `figures/zh/*.png`, `figures/source_tables/*.csv`):
  1. `fig01_msca_dual_panel_architecture`
  2. `fig02_mdo_xdsm_and_airframes`
  3. `fig03_cross_task_infeasibility_and_switching`
  4. `fig04_l1_math_benchmarks_with_2026_baselines`
  5. `fig05_l2_rcaide_5seeds_convergence_and_wallclock`
  6. `fig06_l2_real_ablations_and_physics_weights`
  7. `fig07_l3_concorde_5tiers_and_stage1b_orthogonality`
  8. `fig08_l3_ablations_and_same_tau_mechanism_quad`
  9. `fig09_l3_live_su2_5targets_x_5seeds_convergence`
  10. `fig10_l3_live_su2_5seeds_early_and_final_boxplots`
  11. `fig11_l3_equal_area_champion_planforms_19d`
  12. `fig12_l3_rcaide_9seg_rans_cp_and_sonic_boom`
  13. `fig13_wallclock_breakdown_and_o1_scalability`
- **6 LaTeX Source Tables** (`tables_latex/`): `table01_platforms_tlar_constraints.csv`, `table02_baseline_taxonomy.csv`, `table03_offline_3levels_and_stage1b.csv`, `table04_six_way_ablations.csv`, `table05_live_dual_platforms_5seeds.csv`, `table06_wallclock_breakdown_and_ledger.csv`.

---

## 6. Reproducibility Commands & SHA-256 Checksums

```bash
# 1. Verify all 20 unit & mathematical-invariant tests
pytest msca_unified/test_msca_unified.py msca_unified/test_baselines_2024_2026.py -v

# 2. Reproduce Level 1 / Level 2 / Level 3 offline benchmarks & Stage 1b 2024-2026 baselines
python msca_unified/stage1_l1_math_unified.py
python msca_unified/stage1_l2_subsonic17d_unified.py
python msca_unified/stage1_l3_concorde19d_unified.py
python msca_unified/stage1b_modern_2024_2026_baselines.py

# 3. Reproduce live high-fidelity verification campaigns (requires SU2 8.5, Gmsh, RCAIDE)
python msca_unified/stage2a_concorde19d_live_su2.py
python msca_unified/stage2a_concorde19d_5seeds_live_su2.py --waves 1,2,3,4 --concurrent-arms 4 --ranks 4
python msca_unified/stage2b_subsonic17d_real_rcaide.py --workers 14
python msca_unified/stage2b_extract_optimal_aero_unified.py --workers 6

# 4. Run O(1) vs RGPE micro-benchmark, final v2 audit, 6 LaTeX tables & all 13 bilingual figures
python msca_unified/stage3_wallclock_o1_benchmark.py
python msca_unified/stage3_final_audit.py
python msca_unified/plotting/generate_smo_latex_tables.py
python msca_unified/plotting/generate_smo_bilingual_figures.py --figs all
```

| Artifact | Path (Relative to `msca_unified/`) | SHA-256 |
| :--- | :--- | :--- |
| Unified Core | `msca_core.py` | `5d71f8f2d5efe2bec8ea7bce3fbc6591a3719f11e3d38aedd72238527c5c6c90` |
| Unified Policies | `policies_unified.py` | `4eae2f5501e481d53a73d2dfe06930add1e24aa9ee0493dc3cf0bbf0b396052e` |
| 2024–2026 Baselines | `baselines_2024_2026.py` | `e20a5e142063715532305031effc196449e7dc0694e6301ffb107a3fe021144b` |
| 5-Seed Live SU2 Runner | `stage2a_concorde19d_5seeds_live_su2.py` | `d203355b24421942db165f12fb213bdc51c63fabba795e2c32c2afd8958ce8e0` |
| Frozen 17D Checkpoint | `runs/frozen/msca_unified_subsonic17d.pt` *(local)* | `59250947ea51dc34f436e2abdd9aa497bfdfd1408a23eb32becb2c30fa9e5971` |
| Frozen 19D Checkpoint | `runs/frozen/msca_unified_concorde19d.pt` *(local)* | `eb52cd97daf0b1ec94e16338e26bb53f1553d9a01284c190f1abcd6418d57e48` |
| Champion STL (`M202_Nom`) | `champions/P3_ID_M202_Nom_MSCA_Unified_eq19d_watertight.stl` | `275475488c1bfa46690e00fe7bf0c530455cf98fc9cd9a4de1c3b2d43f950000` |
| Champion STL (`M202_LowBoom`) | `champions/P3_ID_M202_LowBoom_MSCA_Unified_eq19d_watertight.stl` | `448527e5c40cdfb3ef7d52433c5a0f81f7db3583700502d246dcc3db6cecdb05` |
| Champion STL (`M150_ShortField`) | `champions/P3_ID_M150_ShortField_WarmStart_MSCA_eq19d_watertight.stl` | `b497f1b4f34677725560cd978b539cf0102072d2e90019b5cc0bfbb0aeaf6a38` |
| Champion STL (`M238_HighMach`) | `champions/P3_OOD_M238_HighMach_MSCA_Unified_eq19d_watertight.stl` | `d25a2f86ceab131ca80c2ffe89c167c63e8b0ed5802618084293ed1add7b7709` |
| Champion STL (`HiddenShift`) | `champions/P3_ADAPT_M202_HiddenShift_LogCEI_eq19d_watertight.stl` | `25c823487faa800c891889b00fca1be6aa2cdc33663693fcbd568539dd01d8e1` |
