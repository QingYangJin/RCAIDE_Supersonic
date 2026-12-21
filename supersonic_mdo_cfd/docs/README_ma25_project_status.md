# Ma25 project status

The [current geometry and aerodynamic analysis baseline](docs/ma25-analysis-baseline/)
was updated on 2026-11-30. Its record identifies the current geometry, reference
quantities, and the status of the angle-of-attack data.

Status checked on 2026-11-29. Project code and run records live under `Softwares/RCAIDE`.
Use the project root as the Git checkout. Run the RCAIDE examples from
`Softwares/RCAIDE`; local geometry and solver outputs can go in its `outputs/`
directory. Each optimization runner keeps its own `runs/` directory.

| Work | Status and evidence |
| --- | --- |
| Ma35 v4 geometry | [RCAIDE MVP](Softwares/RCAIDE/README.md) contains the waverider forebody, CST fuselage and wing, cargo clearance checks, and optional tail surfaces. The [geometry snapshot](docs/ma35-v4-geometry/) records the parameters and geometry checks for the tail-free configuration. |
| Differential evolution | The [completed run](Softwares/RCAIDE/Ma35_V4_CST_Optimization/runs/20261124-de-full-r2/实验结果.md) records 862 evaluated designs and four Pareto candidates after grid checks. The comparison uses combined forebody and wing lift and forebody pressure drag. |
| Mach 2–5 aerodynamics | The forebody and wing analysis paths exist. The four-level forebody refinement scan did not qualify the surveyed v3 height-envelope cases. A reproducible sweep of qualified combined lift, drag and moment remains open. See [Issue #1](https://github.com/QingYangJin/ma25/issues/1). |
| NSGA-II | The November 26 search ran 7,680 evaluations and produced 35 provisional fine-grid Pareto candidates. The diamond, control and candidate 283 checks passed for that run. The independent swept-wing check still requires verified geometry and wing-only pressure drag. [Run summary](Softwares/RCAIDE/Ma35_V4_CST_NSGA2/runs/ma35-v4-nsga2-20261126/summary.json) · [Qualification receipt](Softwares/RCAIDE/Ma35_V4_CST_NSGA2/runs/ma35-v4-nsga2-20261126/qualification/gate.json) · [Exported candidates](Softwares/RCAIDE/Ma35_V4_CST_NSGA2/runs/ma35-v4-nsga2-20261126/pareto_provisional.csv) · [Benchmark inputs](Softwares/RCAIDE/Ma35_V4_CST_NSGA2/benchmarks/README.md) |
| CFD and stability | The November 27 follow-up reproduced the saved geometry for candidate `7ef1d5b1` and recorded engineering estimates, Euler grid sensitivity and RANS convergence diagnostics. The full drag polars at Mach 3.5 and Mach 0.2, trim and whole-aircraft stability remain open. [Verification record](Softwares/RCAIDE/Ma35_V4_CST_NSGA2/runs/compromise-7ef1d5b1-verification-20261127/verification.md) |
| Mission and overall design | The overall design baseline and editable report are maintained in the local project materials. The v4 configuration still needs an integrated RCAIDE mission with aerodynamic, mass and available-thrust models. |
| CPACS and OpenVSP tools | The [CPACS viewer](Softwares/RCAIDE/cpacs_viewer/README.md) and [portable kit build sources](Softwares/RCAIDE/portable/README.md) include setup details and known conversion limits. |

The source directories for [differential evolution](Softwares/RCAIDE/Ma35_V4_CST_Optimization/) and [NSGA-II](Softwares/RCAIDE/Ma35_V4_CST_NSGA2/) each carry a copy of the CST package used by their runner. Preserve that separation when replaying these results.

The scripts expect a separate local Windows Python 3.11 environment at `Softwares/RCAIDE/.venv`, with `python.exe` directly inside that directory and RCAIDE installed from `requirements.txt`. Several Windows examples refer to machine-specific paths. Point them to the equivalent paths on the current machine. Explicit VSP import requires the original OpenVSP model. NSGA-II requires a local VORLAX executable and Python dependencies. The GUI and portable kit use local TiGL, OpenVSP, and CPACS-Exchange components. The portable build also uses the project-specific conversion scripts and schema listed in `portable/build-stage.ps1`.

The repository snapshot includes source files, baseline inputs, selected geometry records, and optimization evidence. Design research materials in `Projects/`, large generated meshes, original aircraft models, packaged runtimes, and full solver working folders are kept locally.
