# MSCA-Unified: Feasibility-Adaptive & Shift-Guarded Meta-Learned Acquisition for Multi-Task Constrained Aircraft MDO

This directory contains the self-contained, publication-ready codebase, statistical audit files, watertight champion geometries, L3 SA-RANS surface flow slices, and 12 bilingual (`en/` vector PDF + 300-DPI PNG, `zh/` 300-DPI PNG, `source_tables/` CSV) figures for the unified **MSCA (Meta-Learned Surrogate-Conditioned Acquisition)** framework submitted to *Structural and Multidisciplinary Optimization (SMO)*.

One **dimension-agnostic** implementation ([`msca_core.py`](msca_core.py) + [`policies_unified.py`](policies_unified.py)) runs identically across three hierarchical test suites:
1. **Level 1 · Synthetic Constrained Benchmarks** (90 unseen tasks across 10D Ellipsoid, 6D Hartmann, and 12D Ackley with mixed linear/nonlinear constraints).
2. **Level 2 · 17D Subsonic Transport Aircraft MDO** (96 tasks on hierarchical GP surrogates + 7 blind tasks × 5 seeds + real 6-factor ablations on live 7-segment **RCAIDE v0.3 VLM**).
3. **Level 3 · 19D Strictly Equal-Area Supersonic Concorde MDO** ($S_{\rm ref} \equiv 358.25\,\mathrm{m}^2$; 172 tasks incl. ID/OOD/Hidden-Shift FastAdapt + 5 blind targets on live half-model **Gmsh + SU2 8.5 CFD**, verified by full 11-case polar closure, **RCAIDE 1.5.0** 9-segment mission closure, and **SU2 L3 adiabatic SA-RANS**).

---

## 1. Unified Method Overview

The unified acquisition score for candidate $x \in [0, 1]^d$ under augmented task descriptor $\tilde{\tau}$ at step $t$ of budget $B$ with GP posterior atoms $\mathcal{A}(x)$ (standardised EI, PI, UCB, and per-constraint feasibility log-probabilities $\log \Phi_k(x)$) is:

$$
\alpha_{\rm unified}(x; \mathcal{D}_t, \tilde{\tau}) = \log \alpha_{\rm LogCEI}(x) + \lambda_{\rm ann}(t)\, \Delta\alpha_{\rm FiLM+CAVIA}(x; \theta, \phi_t, \tilde{\tau}) + \lambda_{\rm ann}(t)\,\eta_{\rm prior}(\mathcal{D}_t, \tilde{\tau})\, w_{\rm prior}\,\Phi_{\rm prior}(x \mid \tilde{\tau})
$$

1. **FiLM Task Conditioning + Multi-Constraint Decomposition + CAVIA Online Adaptation**: Task descriptor $\tilde{\tau}$ modulates per-constraint weights $\gamma_k(\tilde{\tau}, \phi_t)$ via FiLM layers; a small context vector $\phi_t \in \mathbb{R}^4$ adapts online with $K$ inner steps and automatic rollback on validation-loss regression.
2. **Feasibility-Adaptive Budget Annealing $\lambda_{\rm ann}(t)$**:
   - While feasible count $N_{\rm feas}(t) < m_{\rm sat}$ (default $m_{\rm sat}=3$), $\lambda_{\rm ann}(t) \equiv 1.0$, keeping full constraint-discovery guidance during infeasible recovery and hidden-shift exploration.
   - Once $N_{\rm feas}(t) \ge m_{\rm sat}$ at step $t_{\rm sat}$, $\lambda_{\rm ann}(t) = \bigl(\mathrm{clip}((B - t) / \max(B - t_{\rm sat}, 1), 0, 1)\bigr)^{p_{\rm ann}}$ smoothly decays toward exact `LogCEI` ($\lambda_{\rm ann}(B)=0$) for high-precision local exploitation. The exponent $p_{\rm ann} = \mathrm{softplus}(\rho) + 0.5$ is meta-learned end-to-end.
3. **Shift-Guarded $\pi$BO Kernel Design Prior $\Phi_{\rm prior}(x \mid \tilde{\tau})$**:
   - Constructs a smooth Gaussian mixture over top-$k$ source-task optima weighted by task proximity and scaled by an online trust gate $\eta_{\rm prior}(\mathcal{D}_t, \tilde{\tau}) \in [0, 1]$ combining normalised task distance $d_{\min}$ and empirical feasibility/violation consistency in the prior neighborhood.
4. **Orthogonal Shift-Guarded `WarmStart-MSCA`**:
   - Evaluates top-$k$ ($k=3$) nearest source optima sequentially inside the same budget $B$ (zero free evaluations), triggering stateless **early abort** if already-evaluated warm-start points are all infeasible and fail to improve violation over the initial design prefix $\mathcal{D}_{n_0}$.

---

## 2. Summary of Quantitative Results

### 2.1 Level 1 · Synthetic Math Benchmarks (90 Unseen Tasks, $B=48$, $n_0=6$ Shared Sobol)

| Family (All-30 Unseen Tasks) | `MSCA_Unified` (Cold) | `WarmStart_MSCA` | `LogCEI` | `LogCEI_DimScaled` (ICML'24) | `IterDecay_Prior` (ICLR'26) | `SCBO` | `MSCA_Unified` vs `LogCEI` ($p_{\rm Holm}$) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **10D Ellipsoid** (Mean Regret ↓) | **0.0415 (#1)** | 0.0480 | 0.1127 | 0.1235 | 0.0568 | 0.1462 | **`0.00068`** |
| **6D Hartmann** (Mean Regret ↓) | **0.1576 (#1)** | 0.1628 | 0.2286 | 0.2211 | 0.1818 | 0.3016 | `0.068` (`p_two=0.017`) |
| **12D Ackley** (Mean Regret ↓) | **0.1633 (#1)** | 0.1725 | 0.2913 | 0.3401 | 0.2145 | 0.3910 | **`0.00069`** (vs DimScaled `1.03e-5`) |

---

### 2.2 Level 2 · 17D Subsonic Transport MDO (HGP 16×3 + Live v0.3 RCAIDE 7×5)

#### Live v0.3 RCAIDE Blind Benchmark (6 Solvable Tasks × 5 Seeds = 30 Episodes/Arm, $B=48$)

| Arm | Track | Hit Rate | First Feas. ↓ | Mean Pen. Gap ↓ | Mean Best Fuel (kg) ↓ | OOD (`O4_01, O4_04`) Gap ↓ | Extreme `O4_05` minV ↓ |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`WarmStart_MSCA`** | Guarded Warm-Start | **100.0%** | **5.03** | **3.45% (#1)** | **16,030.5** | 3.48% | **0.00567 (#1)** |
| `WarmStart_CEI` | Warm-Start Baseline | 100.0% | 5.03 | 3.81% | 16,151.6 | 2.81% | 0.00621 *(1/5 hit)* |
| **`MSCA_Unified`** | **Cold-Start Unified** | **100.0%** | **6.23** | **5.06% (#1 Cold)** | **16,380.6** | **4.20% (#1 Cold)** | **0.00936** |
| `LogCEI` | Cold-Start BO | 100.0% | 6.90 | 6.66% | 16,421.6 | 8.67% | 0.03251 |
| `MSCA_v2_Adapted` | Prior Meta-BO | 100.0% | 6.90 | 7.88% | 16,672.1 | 9.70% | 0.02564 |
| `SCBO` | Trust-Region BO | 100.0% | 10.83 | 11.85% | 17,077.4 | 17.49% | 0.08313 |
| `PSO` / `Sobol` | Non-BO | 93.3% / 80.0% | 16.1 / 18.5 | 26.59% / 32.60% | 19,827 / 21,378 | 41.2% / 41.6% | 0.125 / 0.284 |

- **Statistical significance (6-solvable real RCAIDE, $n=30$)**:
  - `WarmStart_MSCA` outperforms `LogCEI` (`24W/6L`, $p_{\rm two}=2.56\times 10^{-4}$), `MSCA_v2_Adapted` (`25W/5L`, $p_{\rm two}=9.90\times 10^{-5}$), and `SCBO` (`27W/3L`, $p_{\rm two}=3.79\times 10^{-6}$), while edging `WarmStart_CEI` (`17W/13L`, `-121.1 kg` mean fuel).
  - Cold-start `MSCA_Unified` outperforms `LogCEI` (`19W/11L`, $p_{\rm less}=0.0318$; on OOD `9W/1L`, $p_{\rm two}=0.00977$), `MSCA_v2_Adapted` (`20W/10L`, $p_{\rm two}=0.00403$), and `SCBO` (`22W/8L`, $p_{\rm two}=2.32\times 10^{-4}$).
- **Real RCAIDE 6-Factor Ablation (`I4_04 + O4_01`, seeds 401–403, $n=6$)**: Removing any component degrades performance monotonically — `MSCA_Unified Full (3.83%)` vs `w/o Annealing (4.64%)`, `LogCEI (6.41%)`, `w/o Kernel Prior (7.53%)`, `w/o FiLM (8.37%)`, `w/o CAVIA (8.59%)`, and `w/o 4-Group ScalarFeas (9.65%)`.
- **Real Online Physics Weight Alignment (7 tasks × 4 constraint groups, $n=28$)**: **`Pearson r = 0.8937` ($p = 1.54\times 10^{-10}$)**, **`Spearman ρ = 0.7343` ($p = 8.66\times 10^{-6}$)**.
- **17D HGP Broad Benchmark (16×3 = 48 eps/arm)**: `WarmStart_MSCA = -21.94%` (OOD-4 `-27.66%` #1), `MSCA_Unified = -21.24%` (vs `LogCEI_DimScaled -14.78%`, $p=2.88\times 10^{-9}$; vs `MSCA_v2_Full -15.53%`, $p=7.68\times 10^{-9}$).

---

### 2.3 Level 3 · 19D Equal-Area Concorde MDO (Offline 52×3 + Stage 1b Modern BO + Live Half-Model SU2 8.5)

#### Offline 52 Unseen Tasks × 3 Seeds (156 Episodes/Arm, Incl. 2024–2026 Modern BO Baselines)

| Arm | All-52 Gap ↓ | ID-24 ↓ | OOD-16 ↓ | FastAdapt-12 ↓ | `hot_high` B20 / B40 ↓ | `hot_high` FF ↓ |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`MSCA_Unified_DimScaled`** *(Zero-Retrain Orthogonal)* | **-8.65% (#1)** | -9.61% | **-8.61%** | **-6.77% (#1)** | **-1.02% / -8.59%** | **9.33** |
| `IterDecay_Prior_LogCEI` *(ICLR 2026 Fixed Decay)* | -8.40% | **-10.17%** | -8.29% | -4.99% | `+18.61%` / -4.96% | 15.67 |
| **`WarmStart_MSCA`** *(65 Shift-Guard Aborts)* | **-8.15%** | -9.53% | -7.83% | -5.81% | +1.76% / -6.47% | 9.67 |
| **`MSCA_Unified`** *(Isotropic GP Cold-Start)* | **-7.93%** | -9.05% | -7.58% | **-6.14%** | +0.93% / -5.62% | **9.67** |
| `WarmStart_CEI` | -7.19% | -9.23% | -7.08% | -3.27% | +5.74% / -1.00% | 12.67 |
| `RGPE_Transfer_cEI` | -5.87% | -7.68% | -5.33% | -2.97% | +9.22% / -2.14% | 13.33 |
| `LogCEI_DimScaled` *(ICML 2024)* | -4.55% | -5.54% | -4.51% | -2.62% | +16.53% / -2.84% | 13.00 |
| `LogCEI` / `MSCA_v2_Adapted` | -4.13% / -4.04% | -4.91% / -5.19% | -4.08% / -3.96% | -2.62% / -1.87% | — | — |

#### Live Half-Model SU2 8.5 Closed-Loop Campaign (5 Blind Targets, $B=40$, 4/4 Feasible Champion Sweep)

| Target | Best Prior `#38` (`WS-CEI` / `LogCEI`) | `MSCA_Unified` (Cold) | `WarmStart_MSCA` | New Champion (Full 11-Case Fuel) | `M0.85` Err | RCAIDE MTOW $\Delta$ | Boom $\Delta p_{\max}$ | L3 SA-RANS $L/D$ |
| :--- | :--- | :---: | :---: | :--- | :---: | :---: | :---: | :---: |
| **`P3_ID_M202_Nom`** | 52,084 / 63,564 kg | **49,203.9 kg** | 49,549.0 kg | **`MSCA_Unified` (48,549.0 kg)** | `-1.331%` | `-2.853%` | `82.53 Pa` | **9.56** |
| **`P3_ID_M202_LowBoom`** | 49,636 / 53,008 kg | **48,548.9 kg** | 64,983.3 kg | **`MSCA_Unified` (47,780.0 kg)** | `-1.584%` | `-3.245%` | **`77.83 Pa`** | **8.88** |
| **`P3_ID_M150_ShortField`** | 41,506 / 48,579 kg | 42,758.7 kg | **40,906.5 kg** | **`WarmStart_MSCA` (40,298.6 kg)** | `-1.486%` | `-1.077%` | `93.81 Pa` | **7.91** |
| **`P3_OOD_M238_HighMach`** | 62,011 / 62,236 kg | **60,661.9 kg** | **61,617.6 kg** | **`MSCA_Unified` (59,694.0 kg)** | `-1.596%` | `-4.606%` | `77.36 Pa` | **8.56** |
| **`P3_ADAPT_M202_HiddenShift`** | Infeas (`WS-CEI minV=0.0104`) | `minV=0.0107` | `minV=0.0239` | Infeasible probe across all 7 arms | — | — | — | — |

---

## 3. End-to-End Compute & Cache-Reuse Savings Ledger

| Component | CPU Core-Hours | Notes |
| :--- | :---: | :--- |
| New Stage 1 + Stage 1b (3-level offline + 2024–2026 baselines) | `25.48` | 90 L1 + 96 L2 + 172 L3 tasks, zero test leakage |
| New Stage 2A (19D Live Half-Model SU2 + Full 11-Case + L3 SA-RANS) | `55.22` | `1,990/2,000` SU2 OK (99.5%), `470` cache hits, `min_free_ram = 12.43 GiB` |
| New Stage 2B (17D Live v0.3 RCAIDE + Real Ablations + Aero) | `330.75` | `864/3,936` cache hits (21.95%), `310,770` VLM calls (99.67% OK) |
| **Total New Compute** | **`411.45`** | — |
| Reused Baselines & Read-Only Cache Savings | **`1,309.64`** | Reused 11,653 RCAIDE + 5,279 SU2 caches + archived baselines |
| **Overall Compute Saved** | **`76.09%`** | Full ledger in [`validation/smo_final_unified_audit.json`](validation/smo_final_unified_audit.json) |

---

## 4. Transparent Limitations & Operational Boundaries

1. **Shift-Guard on Soft Prior vs Hard Warm-Start**: On nominal in-distribution tasks (`Rep_32`), conservative Shift-Guard damping on the *soft additive* kernel prior slightly attenuated nominal pull (`NoShiftGuard -7.89%` vs `Full -7.43%`), whereas on *hard budget-consuming* `WarmStart_MSCA` it prevented severe negative transfer (`65` early aborts, `-5.47 pp` saved on `hot_high`, FastAdapt hit rate `97.2% → 100.0%`).
2. **Fixed Decay vs Feasibility-Adaptive Annealing**: `IterDecay_Prior_LogCEI` (ICLR 2026) is strong on nominal ID tasks (`-10.17%` on 19D ID-24) because fixed decay lets the GP exploit rapidly once initial feasibility is easy, but it stalls under hidden feasibility shifts (`hot_high FF=15.67, B20=+18.61%`). Combining `MSCA_Unified` with Hvarfner's $\sqrt{D}$ lengthscale prior (`MSCA_Unified_DimScaled`, zero re-training) resolves both regimes (`All_52 = -8.65%`, `hot_high B20 = -1.02% / B40 = -8.59%`).
3. **Sparse-Feasibility Live CFD Warm-Start (`P3_ID_M202_LowBoom`)**: Under the tight `80 Pa` boom constraint, `WarmStart_MSCA`'s first warm-start point violated boom and triggered early abort, yielding sparse feasibility (`2/40` feasible, `64,983 kg`), whereas cold-start `MSCA_Unified` smoothly converged to the overall LowBoom champion (`48,548.9 kg`, `25/40` feasible, `77.83 Pa`).
4. **Infeasible Extreme Boundary Probes (`O4_05` and `P3_ADAPT_M202_HiddenShift`)**: On `O4_05`, `WarmStart_MSCA` achieved the lowest 5-seed mean violation (`0.00567`), while archived `WarmStart_CEI` found 1/5 feasible point at step 45 on seed 402; on `P3_ADAPT_M202_HiddenShift`, no tested arm found a strictly feasible design within $B=40$.
5. **Memory Footprint under High Parallelism**: During Stage 2B's resumed `workers=20` tail run, simultaneous VLM solver peaks briefly reduced system free RAM to `4.333 GiB` (median `7.5–14 GiB`, zero OOM/failures), whereas Stage 2A maintained `≥ 12.426 GiB`. Reducing `--workers` to `12–16` keeps free RAM strictly above `8 GiB` on 32 GiB workstations.

---

## 5. Bilingual Publication Figures Catalog (12 Figures × EN PDF/PNG + ZH PNG + Source CSV)

All 12 figures are generated from one shared script ([`plotting/generate_smo_bilingual_figures.py`](plotting/generate_smo_bilingual_figures.py)) with identical data, layout, and colour palettes:

| # | Base Filename | Content | Outputs |
| :-: | :--- | :--- | :--- |
| 01 | `fig01_msca_unified_architecture` | Unified MSCA architecture, Feasibility-Adaptive Annealing $\lambda_{\rm ann}(t)$, Shift-Guard $\eta_{\rm prior}$ | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 02 | `fig02_mdo_xdsm_and_airframes` | Standard MDO XDSM + 17D Subsonic & 19D Equal-Area Concorde planforms | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 03 | `fig03_cross_task_infeasibility_and_switching` | Dual-platform cross-task infeasibility matrices & active constraint switching | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 04 | `fig04_l1_math_benchmarks_dualtrack` | Level 1 Math (90 tasks) convergence, OOD-6 bars & paired win-rate heatmap | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 05 | `fig05_l2_rcaide_convergence_and_dualtrack` | Level 2 Live v0.3 RCAIDE (`I4`, `O4`, `O4_05`) + HGP 2024–2026 dual-track bars | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 06 | `fig06_l2_real_ablations_and_physics_weights` | Level 2 6-factor HGP & real RCAIDE ablation matrix + online physics weight regression ($r=0.8937$) | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 07 | `fig07_l3_concorde_id_ood_fastadapt` | Level 3 19D Concorde ID/OOD/FastAdapt trajectories & 2015–2026 paired comparison | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 08 | `fig08_l3_concorde_ablations_and_annealing_trace` | Level 3 6-factor ablation bars + online $\lambda_{\rm ann}(t)$ & $\eta_{\rm prior}$ traces | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 09 | `fig09_l3_live_su2_5targets_convergence` | Stage 2A Live SU2 8.5 convergence across all 5 blind Concorde targets | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 10 | `fig10_l3_seamless_halfmodel_geometry_19d` | 100% seamless half-model baseline vs champion geometry overlays & 19D deltas | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 11 | `fig11_l3_rcaide_rans_cp_and_sonic_boom` | RCAIDE 1.5.0 9-seg profiles, L3 SA-RANS vs Euler $L/D$, seamless $C_p$ map & Whitham $A_e(x)$ | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |
| 12 | `fig12_scalability_breakeven_and_cost_ledger` | $O(1)$ CPU latency, multi-task break-even $K^*$, and 76.1% compute-savings ledger | `en/*.{pdf,png}`, `zh/*.png`, `source_tables/*.csv` |

---

## 6. Reproducibility & Artifact Integrity Checksums (SHA-256)

### Quick Reproduction Commands (Run from Repository Root)

```bash
# 1. Verify all 20 unit & mathematical-invariant tests (Stage 0 + Stage 1b)
pytest msca_unified/test_msca_unified.py msca_unified/test_baselines_2024_2026.py -v

# 2. Reproduce Level 1 / Level 2 / Level 3 offline benchmarks & Stage 1b 2024-2026 baselines
python msca_unified/stage1_l1_math_unified.py
python msca_unified/stage1_l2_subsonic17d_unified.py
python msca_unified/stage1_l3_concorde19d_unified.py
python msca_unified/stage1b_modern_2024_2026_baselines.py

# 3. Reproduce live high-fidelity verification campaigns (requires SU2 8.5, Gmsh, RCAIDE)
python msca_unified/stage2a_concorde19d_live_su2.py
python msca_unified/stage2b_subsonic17d_real_rcaide.py --workers 14
python msca_unified/stage2b_extract_optimal_aero_unified.py --workers 6

# 4. Synthesize final audit JSON and regenerate all 12 bilingual figures + source CSVs
python msca_unified/stage3_final_audit.py
python msca_unified/plotting/generate_smo_bilingual_figures.py --figs all
```

### SHA-256 Verification Table

| Artifact | Path (Relative to `msca_unified/`) | SHA-256 |
| :--- | :--- | :--- |
| Unified Core | `msca_core.py` | `5d71f8f2d5efe2bec8ea7bce3fbc6591a3719f11e3d38aedd72238527c5c6c90` |
| Unified Policies | `policies_unified.py` | `4eae2f5501e481d53a73d2dfe06930add1e24aa9ee0493dc3cf0bbf0b396052e` |
| 2024–2026 Baselines | `baselines_2024_2026.py` | `e20a5e142063715532305031effc196449e7dc0694e6301ffb107a3fe021144b` |
| Stage 0 Unit Tests | `test_msca_unified.py` | `4adff9f0730854a949db29bc30dfd498c2db2843710fdb0236d162df14aa2b00` |
| Stage 1b Unit Tests | `test_baselines_2024_2026.py` | `357737295c5fe82510810606649685bd657b719cf9299563a1f3fa4b29537a4f` |
| Frozen 17D Checkpoint | `runs/frozen/msca_unified_subsonic17d.pt` *(local / untracked)* | `59250947ea51dc34f436e2abdd9aa497bfdfd1408a23eb32becb2c30fa9e5971` |
| Frozen 19D Checkpoint | `runs/frozen/msca_unified_concorde19d.pt` *(local / untracked)* | `eb52cd97daf0b1ec94e16338e26bb53f1553d9a01284c190f1abcd6418d57e48` |
| Champion STL (`M202_Nom`) | `champions/P3_ID_M202_Nom_MSCA_Unified_eq19d_watertight.stl` | `275475488c1bfa46690e00fe7bf0c530455cf98fc9cd9a4de1c3b2d43f950000` |
| Champion STL (`M202_LowBoom`) | `champions/P3_ID_M202_LowBoom_MSCA_Unified_eq19d_watertight.stl` | `74ff87d6fee0ccf165600ffec8e5e38c76411a17edb0ec128c304b14adc503d1` |
| Champion STL (`M150_ShortField`) | `champions/P3_ID_M150_ShortField_WarmStart_MSCA_eq19d_watertight.stl` | `b497f1b4f34677725560cd978b539cf0102072d2e90019b5cc0bfbb0aeaf6a38` |
| Champion STL (`M238_HighMach`) | `champions/P3_OOD_M238_HighMach_MSCA_Unified_eq19d_watertight.stl` | `3ae4b7430713c22fc91b5805191956485ad27e0566fc408ce8ce159312a40238` |
