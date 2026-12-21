"""Modular broad-speed (Ma 1.2-4.0) v5.2 evaluation package (Issue #32 Task 1.2)."""
from .l0_gate import L0Report, evaluate_l0_gate
from .mission_tlar import (
    TLARTask,
    TLARResult,
    iso_q_altitude_m,
    evaluate_mission_tlar,
    default_tlar_benchmark_matrix,
)
from .su2_broad_speed import (
    BROAD_SPEED_MACH_GRID,
    GRID_INDEP_MACH_GRID,
    SU2BroadSpeedRunner,
    evaluate_design_su2,
)

__all__ = [
    "L0Report",
    "evaluate_l0_gate",
    "TLARTask",
    "TLARResult",
    "iso_q_altitude_m",
    "evaluate_mission_tlar",
    "default_tlar_benchmark_matrix",
    "BROAD_SPEED_MACH_GRID",
    "GRID_INDEP_MACH_GRID",
    "SU2BroadSpeedRunner",
    "evaluate_design_su2",
]
