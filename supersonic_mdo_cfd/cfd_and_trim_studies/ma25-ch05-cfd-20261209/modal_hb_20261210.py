
"""Time-spectral pitch check using SU2 harmonic balance at three phase samples."""
import math
from batch import ROOT, config, solve

source = ROOT/"cruise-h24.3-direct-pitch-unsteady"
cfg = config(source/"case.cfg")
omega = float(cfg["PITCHING_OMEGA"].split()[1])
changes = {
    "TIME_MARCHING": "HARMONIC_BALANCE", "TIME_DOMAIN": "NO", "ITER": "360",
    "TIME_INSTANCES": "3", "HB_PERIOD": f"{2*math.pi/omega:.12g}",
    "OMEGA_HB": f"( 0, {omega}, {-omega} )", "HB_PRECONDITION": "YES",
    "SCREEN_WRT_FREQ_INNER": "10", "OUTPUT_WRT_FREQ": "360",
    "SCREEN_OUTPUT": "( INNER_ITER, RMS_DENSITY, LIFT, DRAG, MOMENT_Y )",
    "CONV_FIELD": "( LIFT, DRAG, MOMENT_Y )", "CONV_STARTITER": "40",
    "CONV_CAUCHY_ELEMS": "30", "CONV_CAUCHY_EPS": "1e-8",
}
raise SystemExit(solve("modalhb24-pitch-3phase",source,changes,mesh=source/"fluid.su2",ranks=2))
