"""Broad-speed (Ma 1.2-4.0) redesigned waverider-double-delta airframe v5.2 & half-model CFD toolkit."""

from .airframe_v52 import (
    Design18D,
    VAR_SPECS,
    build_main_wing_grid,
    build_redesigned_airframe,
    build_tail_surface_grid,
    naca4_ordinates,
    write_binary_stl,
)

__all__ = [
    "Design18D",
    "VAR_SPECS",
    "build_main_wing_grid",
    "build_redesigned_airframe",
    "build_tail_surface_grid",
    "naca4_ordinates",
    "write_binary_stl",
]
