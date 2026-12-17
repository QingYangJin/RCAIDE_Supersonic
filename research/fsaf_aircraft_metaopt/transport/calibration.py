"""Calibration constants for transport model v0.2 (#28).

Basis (see README/P4.md and validation/calibration_v02.json):
- The tutorial model differs from the official 737-800 model in the engine cycle
  (turbine inlet temperature 1600 K vs 1500 K) and nacelle diameter (1.6 m vs
  2.05 m). Tests on anchor A1 at identical mass/geometry/thrust settings show
  the 1600 K TIT alone causes the throttle exceedance: 1.0174 -> 0.8691.
- v0.2 therefore uses the official 1500 K TIT and 2.05 m nacelle diameter for
  the twin turbofans, and adds independent structural mass limits anchored to
  the public 737-800 values (MTOW 79,016 kg; MZFW 62,731 kg at wing area
  127.56 m2) scaled with wing area**1.25 as a stated research assumption.
- The 4-D task domain and all 17 variable bounds are unchanged; the upper
  bounds x15<=0.40 and x1<=850 kg/m2 are not raised.
"""

VERSION = "transport-v0.2"

# Engine calibration (applied to the in-memory RCAIDE vehicle only).
TURBOFAN_TIT_K = 1500.0          # official 737-800 value (tutorial had 1600 K)
FAN_NACELLE_DIAMETER_M = 2.05    # official 737-800 value (tutorial had 1.6 m)

# Independent structural limits, anchored at the 737-800 official reference.
REF_AREA_M2 = 127.56196939200002
REF_MTOW_KG = 79016.0
REF_MZFW_KG = 62731.0
AREA_EXPONENT = 1.25


def structural_limits(design):
    """Return independent MTOW/MZFW limits from wing area (not the design mass)."""
    ratio = float(design["area_m2"]) / REF_AREA_M2
    scale = ratio ** AREA_EXPONENT
    return dict(mtow_kg=REF_MTOW_KG * scale, mzfw_kg=REF_MZFW_KG * scale,
                area_m2=float(design["area_m2"]), area_ratio=ratio,
                exponent=AREA_EXPONENT, anchor_mtow_kg=REF_MTOW_KG,
                anchor_mzfw_kg=REF_MZFW_KG, anchor_area_m2=REF_AREA_M2)


def apply_engine(vehicle):
    """Apply calibrated engine cycle to both turbofans in a loaded RCAIDE vehicle."""
    count = 0
    for prop in vehicle.networks.fuel.propulsors.values():
        if hasattr(prop, "combustor"):
            prop.combustor.turbine_inlet_temperature = TURBOFAN_TIT_K
            count += 1
        if hasattr(prop, "nacelle"):
            old_d = float(prop.nacelle.diameter)
            prop.nacelle.diameter = FAN_NACELLE_DIAMETER_M
            if old_d > 0 and hasattr(prop.nacelle, 'areas'):
                prop.nacelle.areas.wetted = float(prop.nacelle.areas.wetted) * FAN_NACELLE_DIAMETER_M / old_d
    if count != 2:
        raise ValueError("Expected two turbofans for calibration, got %d" % count)
    return count
