
"""Independent lateral translation to identify the sideslip-rate derivative."""
import math
from batch import ROOT, config, solve

source = ROOT / "cruise-h24.3-direct-yaw-unsteady"
basis = config(source / "case.cfg")
omega = float(basis["PITCHING_OMEGA"].split()[-1])
mach, temperature = map(float,(basis["MACH_NUMBER"],basis["FREESTREAM_TEMPERATURE"]))
speed = mach*math.sqrt(1.4*287.05287*temperature)
amplitude = math.tan(math.radians(.5)) * speed / omega
changes = {
    "PITCHING_OMEGA": "0 0 0", "PITCHING_AMPL": "0 0 0",
    "PLUNGING_OMEGA": f"0 {omega:.12g} 0", "PLUNGING_AMPL": f"0 {amplitude:.12g} 0",
    "INNER_ITER": "90", "SCREEN_WRT_FREQ_INNER": "15", "OUTPUT_WRT_FREQ": "64",
    "CONV_FIELD": "( SIDEFORCE, MOMENT_X, MOMENT_Z )", "CONV_STARTITER": "20",
    "CONV_CAUCHY_ELEMS": "12", "CONV_CAUCHY_EPS": "1e-8",
}
raise SystemExit(solve("modal24-sway-64steps-90inner",source,changes,mesh=source/"fluid.su2",ranks=6))
