# Concorde-MDO 22D (Issue #36 v1.1) — High-Dimensional Supersonic Airliner Meta-Optimization & Live SU2 Closed-Loop Benchmark

**Branch**: `research/concorde-mdo-p1` (strictly isolated under `supersonic_mdo_cfd/concorde_mdo_22d/`; zero modifications to `broad_speed_v52/`, `ma25_mvp/`, `digital_hangar/`, `research/fsaf_aircraft_metaopt/`, or `main`).  
**Algorithm Freeze Lock**: 100% bitwise reuse of `#35` finalized **`MSCA-v2`** (`msca_v2_frozen/msca_v2.py` SHA-256 `49d011c8c53a2e3d...`, `msca_v2_frozen/gp_atoms_v2.py` SHA-256 `806b1c1d081d4506...`) — zero architectural edits, zero geometric prior heads or annealing gates added, verified at runtime on every script execution.

---

## 1. Benchmark Architecture: 22D Concorde Airframe × Pure 4D TLAR Task Space

- **22D Design Vector (`concorde_airframe_22d.py`)**: 20 continuous watertight 3D geometric parameters (area-ruled fuselage length/diameter/nose/waist, ogival compound-delta double-kink planform with sweeps, chords, thickness-to-chord with `tc_tip >= 0.018` anti-piercing guard, CST camber & max-thickness position, washout twist, single vertical fin sizing) + 2 coupled variable-cycle propulsion variables (`TW_sl_reheat`, `BPR_cycle`).
- **Pure 4D TLAR Task Vector (`mission_concorde_4d.py`)**: $\tau = (M_{\mathrm{cr}}, R_{\mathrm{cr}}, m_{\mathrm{pay}}, \mathrm{TOFL}_{\max})$ with 4 coupled physical constraint classes (`g1` Tank & Cabin Closure, `g2` Transonic/Cruise Propulsion Margin, `g3` TOFL / $V_{\mathrm{app}}(\mathrm{MLW})$ / Tailstrike Clearance, `g4` Tailless Trim & Static Margin with active fuel-transfer CG band).
- **Half-Model Watertight CFD Pipeline (`su2_concorde_runner.py`)**: Exact `manifold3d` boolean union -> Gmsh 4.15.2 half-domain tetrahedral mesh (`lc_prod = 0.36 m`, ~131k tets, symmetry plane $y=0$) -> SU2 8.5.0 compressible Euler + flat-plate turbulent $C_f$ across Ma `0.25–2.40` -> RCAIDE 1.5.0 9-segment mission verification (`rcaide_concorde_verify.py`) + SU2 8.5.0 L3 adiabatic no-slip SA-RANS audit (`stage3_l3_rans_concorde.py`).

---

## 2. End-to-End Verification Summary (Stages 0–4)

### Stage 0 — Gate 0 Unit Tests & 3-Tier Grid Independence (`validation/stage0_grid_independence.json`)
- `test_concorde_p1.py`: **8/8 PASS** (including bitwise SHA-256 lock on `msca_v2_frozen/`, `tc_tip` guard, `BPR_cycle` thrust/nacelle wave-drag monotonicity, thin-wing structural mass monotonicity, `C_BASE_000` vortex-lift `V_app(MLW)` closure).
- 3-tier `C_BASE_000` half-model grid independence (`{0.48, 0.36, 0.28} m`, 30/30 = **100%** SU2 strict convergence): locked production grid **`lc_prod = 0.36 m`** (`131,703` tets, `mean |Δ(L/D)| = 1.775% < 2.0%` Gate 0 threshold).
- Authentic Concorde physics confirmed on `C_BASE_000`: measured **`+14.7% MAC`** aft aerodynamic-center shift (`37.8% -> 52.5% MAC` from `M=0.25` to `M=1.95`); closes nominal `M=2.02` feasible while failing hidden shifts `HotHigh`, `CGHalf`, and `P3_ADAPT_M202_HiddenShift`.

### Stage 1 — 240-Config × 11-Case Source Library & 12-Task Differentiation (`datasets/dataset_audit_concorde.json`, `validation/task_diff_audit_concorde.json`)
- **Source Library (`datasets/source_240_concorde.parquet`)**: `240` L0+manifold-valid configs sampled; Gmsh mesh success **`235 / 240 = 97.92%`** (`>= 96%` Gate 1; honest `MESH_FAIL` IDs: `CON240_063, 087, 149, 162, 199`); meshed SU2 strict convergence **`2,585 / 2,585 = 100.00%`** (`0` diverged, `0` unconverged, `29` fallbacks all converged); **`200.627 core-h`**, `min_free_ram = 18.37 GiB`.
- **12-Task Differentiation**: Cross-task Top-1 infeasibility **`83 / 132 = 62.88%`** (`>> 25%` Gate 1), feasible mean fuel degradation `+12.64%` (max `+37.43%`); **4/4** physical constraint classes actively switch as #1 dominant constraint; **4/4** same-Mach contrasting pairs separated (`unit_l2_dist = 0.78–1.53`, 7 unique optima).
- **Gate 1 Lock on Stage 3 Task #2**: `T09_M210_HeavyLong` had `0.85% < 2.0%` source feasibility -> automatically locked Stage 3 Task #2 to **`P3_ID_M150_ShortField (1.50, 5000 km, 11.0 t, 2750 m)`** (`12.34%` feasibility).
- **RCAIDE 1.5.0 9-Segment Baseline (`validation/stage1_rcaide_cbase000.json`)**: `C_BASE_000` closes all 9 segments with MTOW agreement `-1.42%` (`M=1.45`), `-3.53%` (`M=2.02`), and `-5.36%` (`M=2.35`).

### Stage 2 — 20D ARD GP Surrogate, 172-Task 5-Layer Diagnostic & Frozen MSCA-v2 (`validation/stage2_*.json`, `validation/tasks_172_concorde.json`)
- **20D ARD Matérn-5/2 GP 5-Fold CV (`59.96 s`)**: 33 derived aero targets **`Mean R² = 0.8425, Median R² = 0.8777`** (`x_ac/MAC` `R² = 0.927–0.967`; `M1.95/M2.40 log_CD0_p` `R² = 0.804 / 0.810` [phys `CD` `7.16 / 6.71 cts`]; honest transonic shock nonlinearity disclosure: `M1.15 log_CD0_p` `R² = 0.436`, phys `CD R² = 0.511, ρ = 0.726`). End-to-end mission fuel CV: `M1.50 R² = 0.931 (feas_acc 94.0%)`, `M2.02 R² = 0.956 (98.3%)`, `M2.38 R² = 0.816 (99.6%)`.
- **172-Task 5-Layer Split (`min d_w >= 0.1400` everywhere)**: `Train_96 (96)` + `Val_24 (24)` + `Test_ID_24 (24)` + `Test_OOD_16 (16)` + `Test_FastAdapt_12 (12)`.
- **Frozen Stage 2 Winner Checkpoint (ZERO retraining in Stage 3)**: `runs/frozen_p3/msca_v2_concorde_winner.pt` (`SHA-256 = d6e9510261b1b2be9c6771d795b1002547fb2d0e2f7a965da9bbbeaa529a9c79`, `7,588` params, `Val_24 = 10.2576`).
- **Main 8-Arm × 52 Unseen Tasks × 3 Seeds (`1,248` episodes, `B=40, n_0=6`)**:

| Arm | `Test_ID_24` (Gap / Hit) | `Test_OOD_16` (Gap / Hit) | `Test_FastAdapt_12` (Gap / Hit) | **`All_52` (Gap / Hit)** | CPU (`ms/step`) |
|---|---:|---:|---:|---:|---:|
| `Random_Sobol` | `36.45%` / `97.2%` | `31.52%` / `89.6%` | `35.00%` / `77.8%` | `34.60%` / `90.4%` | `2.4` |
| `DE_Constrained` | `28.53%` / `95.8%` | `31.63%` / `83.3%` | `36.67%` / `77.8%` | `31.36%` / `87.8%` | `0.0` |
| `RGPE_Transfer_cEI` | `20.06%` / `98.6%` | `16.60%` / `100.0%` | `8.95%` / `100.0%` | `16.43%` / `99.4%` | `8.6` |
| `LogCEI` | `15.11%` / `95.8%` | `13.12%` / `93.8%` | `10.31%` / `97.2%` | `13.39%` / `95.5%` | `4.4` |
| `SCBO` | `13.31%` / `100.0%` | `10.12%` / `100.0%` | `3.52%` / `100.0%` | `10.07%` / `100.0%` | `10.6` |
| `WarmStart_CEI` *(in B=40)* | `-8.13%` / `100.0%` | `-11.48%` / `100.0%` | `-12.54%` / `100.0%` | `-10.18%` / `100.0%` | `5.1` |
| **`MSCA_v2_Frozen (K=0)`** | **`13.54%` / `100.0%`** | **`12.71%` / `95.8%`** | **`4.96%` / `100.0%`** | **`11.30%` / `98.7%`** | **`5.3`** |
| **`MSCA_v2_Adapted (K=4)`** | `14.95%` / `100.0%` | `16.53%` / `95.8%` | `8.45%` / `97.2%` | `13.94%` / `98.1%` | `33.9` |

### Stage 3 — Live Half-Model SU2 Closed-Loop, Champion Polars/RCAIDE/STL & L3 SA-RANS (`validation/stage3_*.json`, `champions/*.stl`)
- **Live SU2 Ledger (`4 targets × 5 arms × B=40 = 800 designs = 4,000 billed SU2 cases`)**: `L0_FAIL = 0`, `MESH_FAIL = 1 / 800` (`99.88%` mesh OK), **`3,993 / 4,000 = 99.82%`** strict SU2 convergence (`3,993 / 3,995 = 99.95%` meshed; `CFD_DIVERGED = 2`, `CFD_UNCONVERGED = 0`, `fallback = 23`), `3,180` new SU2 + `833` cache hits (`20.82%`), **`202.691 core-h`**, `min_free_ram = 18.00–18.17 GiB`.

| Live SU2 Target (`B=40, n_0=6`) | `LogCEI` | `SCBO` | `WarmStart_CEI` | `MSCA_v2_Frozen` | `MSCA_v2_Adapted` | M=0.85 Err / RCAIDE Diff |
|---|---:|---:|---:|---:|---:|---|
| `P3_ID_M202_ConcordeNom` | `60,411 kg` | `64,025 kg` | **`58,254 kg`** | `59,571 kg` | `61,531 kg` (`32/40`) | `-1.19%` / `-1.79%` |
| `P3_ADAPT_M202_HiddenShift` *(same τ!)* | `67,906 kg` | `77,639 kg` | `78,131 kg` (`ff=31`) | `69,958 kg` | **`64,740 kg` (#1)** | `-0.97%` / `-2.75%` |
| `P3_ID_M150_ShortField` *(Gate 1 lock)* | `73,361 kg` | `63,451 kg` | `51,221 kg` | **`50,523 kg` (#1)** | **`50,523 kg` (#1)** | `-1.37%` / `-1.68%` |
| `P3_OOD_M238_HighMach` *(OOD)* | **`102,752 kg`** | `102,911 kg` | `104,049 kg` | `110,310 kg` (**`ff=7`**) | `134,313 kg` | `-0.95%` / `-5.26%` |

- **Stage 3.2 Champions**: All 4/4 remain strictly feasible under full 11–13 case real SU2 polars (`|M=0.85 PG error| <= 1.37%`), close all 9 RCAIDE 1.5.0 mission segments, and are exported as watertight full-airframe STLs under `champions/`.
- **Stage 3.3 L3 SA-RANS (`1.211 core-h`, `lc=0.28 m`, adiabatic no-slip `MARKER_HEATFLUX=(airframe,0.0)`)**: **5/5** strict convergence and **3/3 = 100%** relative $L/D$ ranking consistency vs `Euler + Flat-Plate Cf` (`CHAMP_M202_Nom` gains `+0.312` in Euler+Cf and `+0.316` in SA-RANS).

---

## 3. Honest Scientific Disclosures & Limitations

1. **22D Online Prefix-Replay Variance vs Hidden-Shift Causal Gain**: On the smooth 22D offline surrogate (`All_52`), static physics-conditioned `MSCA_v2_Frozen (K=0)` (`11.30%`) outperforms cold-start `LogCEI` (`13.39%`) and `RGPE` (`16.43%`), while `K=4` CAVIA online adaptation (`13.94%`) incurs small-prefix 22D GP-ranking variance; meanwhile `WarmStart_CEI` (`-10.18%`) and `SCBO` (`10.07%`) excel on smooth surrogate transfer. Crucially, under **real live SU2 with an unlabelled hidden shift (`P3_ADAPT_M202_HiddenShift`, identical 4D $\tau$)**, `WarmStart_CEI` suffers severe negative transfer (`78,131 kg`, dead last) and `MSCA_v2_Frozen` is static (`69,958 kg`), whereas **`MSCA_v2_Adapted (K=4)` adapts $\phi$ online and wins #1 (`64,740 kg`, `-4.7%` vs `LogCEI`, `-7.5%` vs `Frozen`, `-17.1%` vs `WarmStart_CEI`)**. Conversely, at extreme Mach OOD (`M=2.38`), `MSCA_v2_Adapted` over-adapts (`mean ||φ|| = 0.452`, `134.3 t`), showing where online adaptation helps (hidden physical/constraint shift) vs where unshifted local/cold BO (`LogCEI`/`SCBO`) remains stronger.
2. **Transonic GP Accuracy**: `M=1.15 log_CD0_p` 5-fold CV `R² = 0.436` (phys `CD R² = 0.511`, `10.56 cts`) due to sharp 20D transonic shock nonlinearity; end-to-end cruise mission fuel CV remains high (`R² = 0.816–0.956`).
3. **L3 SA-RANS Unstructured Mesh Caveat**: `has_prism_layers = False` (`lc=0.28 m` isotropic near-wall tets, `est_first_cell_height = 0.2286 m`, flat-plate estimated $y^+_{\mathrm{est}} \approx 2.94\times 10^4\text{–}3.64\times 10^4$), so absolute viscous skin friction is under-resolved relative to a $y^+\approx 1$ prism-layer mesh (yielding higher absolute $L/D$ than `Euler+Cf`); accordingly, Stage 3.3 is strictly used for **viscous shock/surface-$C_p$ verification and relative champion-vs-baseline ranking consistency** (`3/3 = 100%`), not absolute drag certification.

---

## 4. Publication Figures (`figures/` — 300 DPI PNG + Vector PDF + `source_tables/*.csv`)

1. `fig01_concorde_grid_and_source240_audit` — 3-tier grid independence, 240-config 6-Mach $L/D$ envelope, measured $+14.7\%$ MAC $x_{\mathrm{ac}}$ shift, and 2,585/2,585 SU2 convergence audit.
2. `fig02_concorde_transfer_matrix_and_22d_drift` — 12×12 cross-task transfer heatmap (`62.9%` infeasibility), 4-class constraint switching, and 22D optimal parameter drift.
3. `fig03_p2_surrogate_cv_and_task_map` — 20D ARD GP 5-fold CV $R^2$ heatmap and 172-task 5-layer isolation map ($d_w \ge 0.14$).
4. `fig04_p2_id24_ood16_convergence_and_radius` — `Test_ID_24` & `Test_OOD_16` convergence curves, transfer-radius $d_{\mathrm{OOD}}$ decay, and $N_{\mathrm{train}} \in \{12,24,48,96\}$ scaling.
5. `fig05_p2_fast_adapt_12_causal_proof` — `Test_FastAdapt_12` convergence, per-shift breakdown, and real online CAVIA $\gamma_k(t)$ / $\|\phi(t)\|_2$ evolution.
6. `fig06_p2_ablations_and_breakeven` — `#35`-aligned component ablations, CPU decision latency (`<35 ms`), and real-cost amortization break-even $K^*$.
7. `fig07_p3_live_su2_4tasks_convergence` — Live half-model SU2 closed-loop convergence across all 4 unseen targets (highlighting same-$\tau$ `P3_ADAPT_M202_HiddenShift` reversal).
8. `fig08_p3_champion_3view_and_22d_comparison` — Top-view planforms, area-ruled fuselage/fin elevations, and 22D parameter profiles of `C_BASE_000` vs all 4 live-SU2 champions.
9. `fig09_p3_rcaide_mission_and_l3_rans` — RCAIDE 1.5.0 9-segment mission profiles, Euler+Cf vs L3 SA-RANS ranking consistency, and real SU2 symmetry Mach & surface $C_p$ fields.
10. `fig10_end_to_end_cost_ledger` — Complete `408.4 core-h` end-to-end compute ledger, reliability/cache metrics, and executive scorecard.

---

## 5. Exact Reproduction Commands

```powershell
$env:OMP_NUM_THREADS='1'; $env:OPENBLAS_NUM_THREADS='1'; $env:MKL_NUM_THREADS='1'; $env:NUMEXPR_NUM_THREADS='1'

# Stage 0: Unit tests & 3-tier grid independence
pytest supersonic_mdo_cfd/concorde_mdo_22d/test_concorde_p1.py -v
python supersonic_mdo_cfd/concorde_mdo_22d/stage0_grid_indep.py --ranks 8

# Stage 1: 240-config x 11-case SU2 source library, 12-task audit & RCAIDE baseline
python supersonic_mdo_cfd/concorde_mdo_22d/stage1_source_240.py --n-designs 240 --lc-airframe 0.36 --workers 7 --ranks 4 --gmsh-threads 4

# Stage 2: 20D ARD GP CV, 172-task split & frozen MSCA-v2 benchmark/ablations
python supersonic_mdo_cfd/concorde_mdo_22d/stage2_surrogate_and_tasks.py
python supersonic_mdo_cfd/concorde_mdo_22d/stage2_msca_v2_concorde.py --workers 16 --epochs 50 --k-steps 4

# Stage 3: Live SU2 closed-loop (3a + 3b + 3.2 champions/RCAIDE/STL) & Stage 3.3 L3 SA-RANS
python supersonic_mdo_cfd/concorde_mdo_22d/stage3_live_su2_concorde.py --stage 3a --lc-airframe 0.36 --concurrent-arms 7 --ranks 4 --gmsh-threads 4
python supersonic_mdo_cfd/concorde_mdo_22d/stage3_live_su2_concorde.py --stage 3b --lc-airframe 0.36 --concurrent-arms 7 --ranks 4 --gmsh-threads 4 --post-champions
python supersonic_mdo_cfd/concorde_mdo_22d/stage3_l3_rans_concorde.py --ranks 12 --gmsh-threads 8 --lc-airframe 0.28 --max-iter 500

# Stage 4: All 10 publication figures (300 DPI PNG + vector PDF + source CSVs)
python supersonic_mdo_cfd/concorde_mdo_22d/stage4_concorde_plots.py
```
