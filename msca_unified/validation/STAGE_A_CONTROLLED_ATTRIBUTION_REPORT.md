# Stage A Controlled Attribution & Pre-Specified Fuel-Threshold Benchmark (`52 Tasks × 5 Seeds = 3,120 Episodes`)

- **Script**: `msca_unified/stage1c_controlled_attribution_52x5.py`
- **Raw Data JSON**: `msca_unified/validation/stage_a_controlled_attribution_52x5.json`
- **Seeds**: `[401, 402, 403, 404, 405]` (`N_init = 6` LHS, `B = 40` total evaluations)
- **Test Tasks (`52` Unseen 19D Concorde-MDO-v2 Tasks)**: `24 Test_ID_24` + `16 Test_OOD_16` + `12 Test_FastAdapt_12`
- **Shared Locked Controls**:
  1. Identical `Train_96` historical source bank (`leave-one-out` during training, full `96`-task bank at test);
  2. Identical per-(task, seed) `6`-point initial Latin Hypercube DOE;
  3. Identical single-task Matérn-5/2 GP surrogate fitting & `L0`-filtered candidate menu at every step;
  4. Identical `Val_24`-calibrated historical kernel prior strength $w_{\mathrm{prior}}^* = 1.15$ across all Track B arms.

## 1. Overall Controlled Comparison (`All_52`, `260` Episodes / Arm)

| Track | Arm | `Gap@20` | `Gap@40` | Cold-Start `Hit@15` | Feas-Init `Fuel@40` | $\mathcal{T}_{\mathrm{base}}$ `Hit@40` | $\mathcal{T}_{\mathrm{base}}$ Mean Steps (Core-h) | $\mathcal{T}_{+3\%}$ `Hit@20` (Steps) | Prior-Wasted Steps `(7..20)` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Track A**<br>(`w_prior = 0`) | `LogCEI` | `+6.56%` | `-4.19%` | `76.0%` | `-4.43%` | `60.0%` | `36.32` (`6.51 h`) | `48.5%` (`22.57`) | `0.00` |
| | `FixedW_NoPrior` | `+7.99%` | `-4.54%` | `74.0%` | `-4.90%` | `56.5%` | `35.41` (`6.34 h`) | `45.0%` (`22.47`) | `0.00` |
| | `Supervised_NoPrior_Frozen` | `+6.83%` | `-4.28%` | `78.0%` | `-4.62%` | `50.8%` | `35.41` (`6.33 h`) | `48.1%` (`22.37`) | `0.00` |
| | `Meta_NoPrior_Frozen` | **`+5.84%`** | `-4.35%` | **`80.0%`** | `-4.63%` | `54.6%` | **`34.75` (`6.22 h`)** | **`51.5%` (`21.92`)** | `0.00` |
| | `Meta_NoPrior_Online` ($K=4$) | `+5.68%` | `-4.12%` | `75.0%` | `-4.89%` | `51.9%` | `35.49` (`6.35 h`) | `48.8%` (`22.07`) | `0.00` |
| **Track B**<br>(`w_prior* = 1.15`) | **`ShiftGuard_EqualW`** (No NN) | **`-1.81%`** | **`-8.07%`** | `86.0%` | **`-8.43%`** | **`90.8%`** | **`24.87` (`4.49 h`)** | **`90.4%`** (`12.91`) | `2.29` |
| | `IterDecay_Fixed` | `-1.57%` | `-7.78%` | `84.0%` | `-8.08%` | `88.8%` | `24.93` (`4.50 h`) | `88.1%` (**`12.68`**) | `2.59` |
| | `Supervised_FiLM_Frozen` | `-1.51%` | `-7.89%` | **`88.0%`** | `-7.96%` | `86.2%` | `25.64` (`4.62 h`) | `86.9%` (`13.52`) | **`2.17`** |
| | `Meta_FiLM_Frozen` ($K=0$) | `-0.34%` | `-7.49%` | `87.0%` | `-7.67%` | `82.7%` | `26.88` (`4.84 h`) | `82.3%` (`14.11`) | `2.32` |
| | `Meta_FiLM_Online` ($K=4$) | `-0.85%` | `-7.38%` | `87.0%` | `-7.63%` | `83.5%` | `26.44` (`4.76 h`) | `82.7%` (`14.24`) | `2.30` |
| | `Meta_EqualGroup_Frozen` | `-0.68%` | `-7.41%` | `87.0%` | `-8.10%` | `81.9%` | `26.30` (`4.73 h`) | `84.2%` (`14.03`) | `2.42` |

## 2. Key Scientific Findings

1. **Without a historical design prior (Track A)**, bi-level meta-learned FiLM acquisition weights (`Meta_NoPrior_Frozen`) accelerate early convergence and threshold attainment over `LogCEI` (`32W/20L`, `-1.57` steps to $\mathcal{T}_{\mathrm{base}}$, Wilcoxon $p = 0.0085$; on `Test_OOD_16`: `11W/5L`, `-2.49` steps, $p = 0.0279$) and outperform pooled supervised ranking at half-budget $B=20$ (`32W/20L`, `-1.00%`, $p = 0.0432$), while converging to similar terminal fuel at $B=40$.
2. **With equal-strength historical mission-kernel prior ($w_{\mathrm{prior}}^* = 1.15$, Track B)**, `ShiftGuard_EqualW` (shared-scale two-stage log acquisition + mission-kernel prior + feasibility-saturation annealing $\lambda_{\mathrm{ann}}$ + online violation shift-guard $\eta_{\mathrm{prior}}$ + equal discipline weights $\gamma_k \equiv 1$, zero neural parameters) achieves the strongest overall efficiency (`Gap@40 = -8.07%`, $\mathcal{T}_{\mathrm{base}}$ `90.8%` attainment in `24.87` steps vs. `LogCEI` `60.0%` in `36.32` steps, saving `31.5%` evaluations/core-hours).
3. **Under locked prior strength, neither bi-level support/query meta-training nor online 8D CAVIA inner updates ($K=4$) outperform `ShiftGuard_EqualW`, `IterDecay_Fixed`, or `Supervised_FiLM_Frozen`** (`Meta_FiLM_Online` vs `Meta_FiLM_Frozen`: $p = 0.72$; `5-Group` vs `Equal-Group`: $p = 0.22$).
