"""CMTE1 geometry: the 12D design lattice plus the task fixed spanwise twist.

CMTE1 differs from the legacy DREAL006 chain in exactly one geometric input: the
task names a single spanwise twist (deg) that is applied to every wing section,
instead of the legacy tip-twist-only W10 variable.  RCAIDE VLM builds its
vortex-ring rotation from segment.twist (see
Library/Methods/Aerodynamics/Vortex_Lattice_Method/generate_wing_vortex_distribution.py
lines 151-159), and concorde_adapter._wing_patch writes one segment per section,
so four identical section twists are equivalent to one uniform wing twist.  This
module reproduces that mapping without touching the frozen legacy geometry model.

Pure scalar geometry: importing this module never imports RCAIDE or torch.
"""

from __future__ import annotations

import math
from typing import Sequence

from research.concorde_metaopt.aircraft.geometry_model import (
    GEOMETRY_MODEL_VERSION,
    SOURCE_BASELINE,
    TAIL_THICKNESS_TO_CHORD,
    WING_THICKNESS_TO_CHORD,
    ConcordeGeometry,
    GeometryError,
    _baseline_comparison,
    _clamp_sweep,
    _finite,
    _fuselage_geometry,
    _nacelle_geometry,
    _positive,
    _provisional_mass_and_cg,
    _wing_planform,
)

SCHEMA = "cmte1.geometry.v1"
WING_SECTION_COUNT = 4


def _twist_vector(fixed_spanwise_twist_deg: float) -> tuple:
    """Four identical section twists == one uniform wing twist."""
    twist = _finite(fixed_spanwise_twist_deg, "fixed_spanwise_twist_deg")
    if not -45.0 <= twist <= 45.0:
        raise GeometryError(
            "fixed_spanwise_twist_deg outside [-45, 45] deg: %r" % (twist,)
        )
    return tuple(twist for _ in range(WING_SECTION_COUNT))


def build_geometry_with_twist(
    names: Sequence[str],
    vector: Sequence[float],
    fixed_spanwise_twist_deg: float,
) -> ConcordeGeometry:
    """Build the 15D geometry with a uniform spanwise twist from the task.

    names/vector are the same expanded 15 entries the frozen model expects
    (12 design variables + 3 fixed fuselage variables).  The tip_twist design
    variable is NOT read: CMTE1 replaces it with the task condition.
    """
    if len(names) != 15 or len(vector) != 15:
        raise GeometryError("expected 15 variable names and 15 values")
    values = {str(name): float(value) for name, value in zip(names, vector)}
    for name, value in values.items():
        if not math.isfinite(value):
            raise GeometryError("design variable %s is not finite" % name)

    wing_area = _positive(values["wing_area"], "wing_area")
    aspect_ratio = _positive(values["aspect_ratio"], "aspect_ratio")
    tail_area = _positive(values["vertical_tail_area"], "vertical_tail_area")
    fuselage_length = _positive(values["fuselage_length"], "fuselage_length")
    fuselage_fineness = _positive(values["fuselage_fineness"], "fuselage_fineness")
    height_width_ratio = _positive(
        values["fuselage_height_width_ratio"], "fuselage_height_width_ratio"
    )

    span_2 = _finite(values["span_location_2"], "span_location_2")
    span_3 = _finite(values["span_location_3"], "span_location_3")
    if not span_2 < span_3:
        raise GeometryError("span_location_2 must be smaller than span_location_3")
    chord_2 = _finite(values["chord_ratio_2"], "chord_ratio_2")
    chord_3 = _finite(values["chord_ratio_3"], "chord_ratio_3")
    if not chord_3 < chord_2 < 1.0:
        raise GeometryError("chord_ratio_3 < chord_ratio_2 < 1 required")

    wing = _wing_planform(
        tag="main_wing",
        vertical=False,
        area=wing_area,
        aspect_ratio=aspect_ratio,
        span_fractions=(0.0, span_2, span_3, 1.0),
        chord_fractions=(1.0, chord_2, chord_3, SOURCE_BASELINE["wing_taper_ratio"]),
        sweep_deg=(values["sweep_1"], values["sweep_2"], values["sweep_3"], values["sweep_3"]),
        twist_deg=_twist_vector(fixed_spanwise_twist_deg),
        thickness_to_chord=WING_THICKNESS_TO_CHORD,
    )

    tail_sweep_delta = values["vertical_tail_sweep_delta"]
    tail_sweeps = tuple(
        _clamp_sweep(angle + tail_sweep_delta)
        for angle in SOURCE_BASELINE["tail_section_sweeps_deg"]
    )
    vertical_tail = _wing_planform(
        tag="vertical_stabilizer",
        vertical=True,
        area=tail_area,
        aspect_ratio=SOURCE_BASELINE["tail_aspect_ratio"],
        span_fractions=SOURCE_BASELINE["tail_section_span_fractions"],
        chord_fractions=SOURCE_BASELINE["tail_section_chord_ratios"],
        sweep_deg=tail_sweeps,
        twist_deg=(0.0, 0.0, 0.0),
        thickness_to_chord=TAIL_THICKNESS_TO_CHORD,
    )

    fuselage = _fuselage_geometry(
        length=fuselage_length,
        width=SOURCE_BASELINE["fuselage_width_m"],
        nose_fineness=fuselage_fineness,
        height_width_ratio=height_width_ratio,
    )

    nacelle = _nacelle_geometry()
    mass, cg_x, static_margin = _provisional_mass_and_cg(wing, vertical_tail, fuselage)
    comparison = _baseline_comparison(wing, vertical_tail, fuselage)
    return ConcordeGeometry(
        names=tuple(names),
        vector=tuple(float(value) for value in vector),
        wing=wing,
        vertical_tail=vertical_tail,
        fuselage=fuselage,
        nacelle=nacelle,
        mass_kg=mass,
        cg_x_m=cg_x,
        static_margin=static_margin,
        baseline_comparison=comparison,
        model_version=GEOMETRY_MODEL_VERSION,
        mass_model_status="PROVISIONAL_NOT_FROZEN",
    )


def wing_twist_signature(fixed_spanwise_twist_deg: float) -> tuple:
    """The four section twists, for provenance and cache keys."""
    return _twist_vector(fixed_spanwise_twist_deg)


def twist_reaches_solver(geometry: ConcordeGeometry) -> bool:
    """True when every wing section carries the same effective twist."""
    twists = [float(section.twist_deg) for section in geometry.wing.sections]
    return len(twists) == WING_SECTION_COUNT and len(set(twists)) == 1
