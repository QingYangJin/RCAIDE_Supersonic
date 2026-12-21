from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
import sys
from batch import ROOT, solve

def main():
    yaw = ROOT / "cruise-h24.3-direct-yaw-unsteady"
    fine = ROOT / "cruise-h24.3-direct-refined"
    base = ROOT / "cruise-h24.3-direct"
    beta = [("modal24-fine-beta-neg", fine, {"SIDESLIP_ANGLE": "-1", "ITER": "1100"},
             {"restart": fine/"restart.dat", "mesh": fine/"fluid.su2", "ranks": 5}),
            ("modal24-fine-beta-pos", fine, {"SIDESLIP_ANGLE": "1", "ITER": "1100"},
             {"restart": fine/"restart.dat", "mesh": fine/"fluid.su2", "ranks": 5})]
    motions = []
    dt = 0.0421667827342
    for steps, inner in [(64, 90), (128, 90)]:
        name = f"modal24-yaw-{steps}steps-{inner}inner"
        dt_use = dt * 64 / steps
        overrides = {
            "TIME_STEP": str(dt_use), "TIME_ITER": str(4*steps), "INNER_ITER": str(inner),
            "SCREEN_WRT_FREQ_INNER": "15", "OUTPUT_WRT_FREQ": str(steps),
            "CONV_FIELD": "( LIFT, DRAG, MOMENT_Z )", "CONV_STARTITER": "20",
            "CONV_CAUCHY_ELEMS": "12", "CONV_CAUCHY_EPS": "1e-8",
        }
        motions.append((name, yaw, overrides, {"mesh": yaw/"fluid.su2", "ranks": 6}))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [pool.submit(solve, name, src, change, **kwargs)
                   for name, src, change, kwargs in beta+motions]
        codes = [job.result() for job in results]
    sys.exit(int(any(codes)))

if __name__ == "__main__":
    main()
