"""Screen low-speed convergence using SA and the available tetrahedral mesh.

This is a solver diagnostic until a near-wall mesh and a wall-resolution
comparison have been checked.
"""
from batch import ROOT, solve


if __name__ == "__main__":
    base = ROOT / "m0319-a200"
    raise SystemExit(solve(
        "m0319-a200-sa-tet-diagnostic", base,
        dict(SOLVER="RANS", KIND_TURB_MODEL="SA", VISCOSITY_MODEL="SUTHERLAND",
             INIT_OPTION="TD_CONDITIONS", REYNOLDS_LENGTH="34.8472212710228",
             MARKER_EULER="( NONE )", MARKER_HEATFLUX="( airframe, 0.0 )",
             MARKER_WALL_FUNCTIONS="( airframe, STANDARD_WALL_FUNCTION )",
             CFL_REDUCTION_TURB="0.3", CONV_NUM_METHOD_FLOW="ROE",
             LOW_MACH_CORR="YES", MUSCL_FLOW="NO", CFL_NUMBER="0.8", ITER="650"),
        ranks=3))
