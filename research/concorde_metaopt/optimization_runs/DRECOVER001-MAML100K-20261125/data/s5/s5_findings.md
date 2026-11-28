# S5 — DE/PSO extension of the warm-start study

Protocol frozen before the run (`metadata/s5_trial_plan.json`): 4 test physical conditions x 3 paired
repeats x 3 initialisation methods x 2 backends x 128 charged evaluations = **9,216 / 9,216 charged**.

* Tasks: DREAL006-TEST-M166-L0112, -M186-L0088, -M226-L0112, -M240-L0115 (test split only).
* Repeats (model seed / environment seed): (7, 20261125), (19, 20261126), (43, 20261127).
* Every trajectory: 5 K-support designs + a 12-member initial population + 111 DE/PSO iterations.
* Only the seeding of the 12-member population changes between methods: SOBOL_INIT = pool order;
  COND_SUPERVISED_INIT / COND_FOMAML_INIT = 3 shared exploration points + 9 lowest model-predicted
  means (FOMAML adapts 10 SGD steps on the valid support set first). Engine, seeds and constraint
  handling are identical across methods.
* DE/rand/1/bin F=0.7 CR=0.9, population 12; PSO w=0.7298 c1=c2=1.49618 vmax=0.25, swarm 12.
  Objective CDi (minimised); invalid designs are charged and carry infinite fitness.

## Head-to-head (mean best relative improvement over the same task/repeat)

| arm | trials | B=17 | B=32 | B=64 | B=96 | B=128 |
|---|---|---|---|---|---|---|
| DE \| COND_FOMAML_INIT | 12 | 0.740 | 0.767 | 0.837 | 0.862 | 0.884 |
| DE \| COND_SUPERVISED_INIT | 12 | 0.738 | 0.825 | 0.877 | 0.895 | 0.912 |
| DE \| SOBOL_INIT | 12 | 0.414 | 0.608 | 0.724 | 0.827 | 0.882 |
| PSO \| COND_FOMAML_INIT | 12 | 0.740 | 0.814 | 0.881 | 0.900 | 0.906 |
| PSO \| COND_SUPERVISED_INIT | 12 | 0.738 | 0.812 | 0.863 | 0.873 | 0.895 |
| PSO \| SOBOL_INIT | 12 | 0.414 | 0.584 | 0.766 | 0.826 | 0.840 |

Paired deltas vs the same-backend SOBOL_INIT baseline at B=128:

| backend | method | mean delta | sd | wins |
|---|---|---|---|---|
| DE | COND_SUPERVISED_INIT | +0.0299 | 0.1051 | 8/12 |
| DE | COND_FOMAML_INIT | +0.0021 | 0.0747 | 5/12 |
| PSO | COND_SUPERVISED_INIT | +0.0541 | 0.1974 | 8/12 |
| PSO | COND_FOMAML_INIT | +0.0657 | 0.1664 | 9/12 |

Per task at B=128 (mean over 3 repeats):

| task | DE SOBOL | DE supervised | DE FOMAML | PSO SOBOL | PSO supervised | PSO FOMAML |
|---|---|---|---|---|---|---|
| M166-L0112 | 0.976 | 0.985 | 0.973 | 0.926 | 0.993 | 0.993 |
| M186-L0088 | 0.981 | 0.993 | 0.980 | 0.928 | 0.998 | 0.985 |
| M226-L0112 | 0.894 | 0.974 | 0.890 | 0.825 | 0.997 | 0.989 |
| M240-L0115 | 0.678 | 0.696 | 0.694 | 0.683 | 0.591 | 0.658 |

## Observations

1. **The warm start is worth ~+0.32 at the first reported budget (B=17) and decays as the population
   search matures.** DE goes 0.414 → 0.882 for the non-learning baseline between B=17 and B=128, so
   the learning initialisation advantage shrinks from +0.324 to +0.030 (supervised). This is the
   opposite of the BO result in S3/S4, where the gap persisted (+0.113 at B=64): a population-based
   optimiser recovers by itself the information the prior was supplying, whereas EI needs a good
   model early and never fully catches up.
2. **Evolutionary search is much stronger than the BO arm on three of four test conditions**
   (M226: PSO 0.989 vs BO-supervised 0.57; M240: DE 0.696 vs BO 0.472; M166: 0.993 vs 0.92). The
   head-line conclusion is therefore not "learning beats search" but "a cheap task prior buys the
   first ~20 evaluations; a stronger search buys the rest". Any claim about MAML must be phrased per
   optimiser, never cross-optimiser.
3. **Transfer is uneven and occasionally negative on the Mach 2.40 corner.** All five negative paired
   deltas beyond -0.02 are on M240-L0115 (worst PSO supervised -0.425), where the guidance lands the
   population in a low-drag but infeasible corner and PSO's velocity clipping cannot escape. This is
   the same boundary task where the BO arm also did worst, so it is a property of the task, not of
   one optimiser.
4. **FOMAML initialisation is not better than plain supervised initialisation.** DE 0.884 vs 0.912
   (-0.028), PSO 0.906 vs 0.895 (+0.011); per-repeat wins 5/12 and 9/12. Consistent with S3/S4, the
   adaptation step buys nothing once the network already sees the task features.
5. **Coverage is high**: 7,908 unique (task, design) labels out of 9,216 charged (85.8%), versus 9.9%
   in S3 — evolutionary proposals are genuinely new designs, so S5 re-uses very little of the S2/S4
   label pool.
6. Failure profile: VALID 8,312, NON_PHYSICAL_CDI 843 (9.1%, concentrated in PSO where particles visit
   the low-drag boundary), ERROR 61 (0.66%, all "inner VLM solve budget 16 exceeded"), max inner
   solves 16, inner solves total 49,375 (5.36/design), cache hits 0.

## Limitations

* 4 test conditions x 3 repeats; per-repeat pools differ (environment seed), so per-task means have n=3.
* DE/PSO hyper-parameters were fixed in advance, not tuned per task; a tuned DE would move the
  baseline and shrink the reported deltas further.
* CDi is still the 20x10-lattice low-fidelity value; the ~9% median bias applies to every arm equally.
* Models are the frozen S1 checkpoints; no test-split label ever entered training or model selection.
* 61 guard errors are charged and excluded from fitness, so they bias the learning arms slightly
  downward (hard designs are more likely to be proposed by guided arms).

## Artifacts

* `metadata/s5_trial_plan.json` (72 trials, plan_sha256 4c78f6caf1a98b5d…)
* `metadata/s5_ledger.json`, `metadata/s5_run_status.json` (phase complete), `metadata/s5_smoke_spend.json`
* `data/s5/trials/*.summary.json` (72), `data/s5/trials/*.jsonl` (per-evaluation records, git-ignored)
* `data/s5/analysis.json` (same aggregate the ledger carries)

## Reproduction

```
TMP=<writable> python -m research.concorde_metaopt.dreal006.s5_evolution --workers 10
TMP=<writable> python -m research.concorde_metaopt.dreal006.s5_evolution --analyze
```

Budget: S1 8,192 + S2 1,536 + S3 3,072 + S4 69,120 + S5 9,216 = 91,136 charged; S6 2,000 and the
4,864 reserve remain.
