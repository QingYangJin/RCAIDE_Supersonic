# Swept-wing qualification inputs

The qualification reads a source report named `NASA-TN-D-8247.pdf` and a
digitization named `nasa_d8247_cases.json`. The JSON object has `pdf_sha256` and
`cases`. The three case IDs are `flat_55`, `flat_76`, and `warped_76`.
Use the report's geometry and aerodynamic coefficient reference system.

Each case records `id`, `figure`, `mach`, `alpha_deg`, `reference_basis`,
`cd_pressure_reference`, and the fields defining the sandwich-panel geometry:

| Field | Meaning |
| --- | --- |
| `reference` | Reference area, chord, span, and three-coordinate moment origin |
| `leading` | X, Y, Z station leading-edge coordinates in the lofting frame |
| `chord` | Chord at each station in the same units as `leading` |
| `x` | Common normalized chord stations, including 0 and 1 |
| `upper`, `lower` | Surface ordinates normalized by chord, by station |
| `leading_edge_radii` | Upper and lower normalized radii, by station |

Supply the ordinates of the actual wing surfaces. `alpha_deg` is `[0, 2, 4]`.
`reference_basis` must describe the digitization and the corrections used to
isolate pressure drag, including skin-friction and base-drag accounting as
appropriate. Keep the published and corrected values traceable to the report
figure. These inputs must be available before the test can be evaluated.

## Published force and pressure data

NASA TN D-8247 Appendix A tabulates the measured stability-axis drag coefficient
at Mach 3.5. The following entries bracket the target angles of 0, 2, and 4
degrees. Each pair gives `(alpha_deg, CD)` as printed in the report.

| Case | Force table | Measured pairs | Surface pressure table |
| --- | --- | --- | --- |
| `flat_55` | A-6 | `(-0.48, .0078), (1.78, .0090), (2.96, .0113), (4.08, .0145)` | B-13 |
| `flat_76` | A-1 | `(-0.60, .0062), (0.51, .0061), (1.62, .0066), (2.72, .0079), (3.85, .0100), (4.99, .0129)` | B-3 |
| `warped_76` | A-3 | `(-0.41, .0074), (0.70, .0082), (1.81, .0098), (2.93, .0119), (4.01, .0147)` | B-8 |

The force models include a center body, and the report already adjusts the
force data to freestream static pressure at its base. Record the angle
interpolation, skin-friction estimate, and treatment of the center body before
using a force-derived value in `cd_pressure_reference`. The pressure tables
provide a separate check on the surface loading. Figure 7(a), (b), and (e)
plots the corresponding results.

## Mach 3.5 force-model comparison

Figure 5 gives wind-tunnel peak lift-to-drag ratios of about 6.0 to 6.6.
At the v4 objective angle of 2 degrees, linear interpolation of `CL` and
`CD` separately in Appendix A gives the following force-model values.

| Case | Force table | Bracketing `(alpha_deg, CL, CD)` rows | `CL` | `CD` | `L/D` |
| --- | --- | --- | ---: | ---: | ---: |
| `flat_55` | A-6 | `(1.78, .0385, .0090)`, `(2.96, .0650, .0113)` | .043441 | .009429 | 4.61 |
| `flat_76` | A-1 | `(1.62, .0250, .0066)`, `(2.72, .0438, .0079)` | .031495 | .007049 | 4.47 |
| `warped_76` | A-3 | `(1.81, .0536, .0098)`, `(2.93, .0718, .0119)` | .056688 | .010156 | 5.58 |

The models use 4-percent-thick circular-arc airfoils and a circular center
body with a 5.08 cm base diameter. The test unit Reynolds number is
8.1 million per meter and the Mach 3.5 stagnation temperature is 338 K.
The force values include skin friction. Qualification still requires the
actual lofted sections from Tables I to VI and an independently derived
wing-only pressure-drag reference.
