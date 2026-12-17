"""Calibration constants for transport model v0.3 (#28).

Basis (see README and validation/calibration_v0*.json):
- The tutorial 737-800 model differs from the official 737-800 model mainly in
  the engine cycle: tutorial turbine inlet temperature is 1600 K, official is
  1500 K. At the same mass/geometry/design thrust, 1600 K gave peak throttle
  1.0694 on T01 while the official model gives 0.8955; setting TIT=1500 K alone
  brought the A1 anchor to feasible (peak throttle 0.8691).
- v0.2 also resized the nacelle from 1.6 m to 2.05 m. A controlled check on the
  near-feasible source design S4_07/X093 showed the larger nacelle slightly
  raises required throttle (0.9968 vs 0.9953 without it), so v0.3 keeps the
  tutorial nacelle diameter 1.6 m and applies only the TIT=1500 K calibration.
- Structural limits stay independent of the design mass: anchored at the public
  737-800 values MTOW 79,016 kg / MZFW 62,731 kg (wing area 127.56 m2) and
  scaled by wing area**1.25 (research assumption, not airworthiness data).
- The 4-D task domain and all 17 variable bounds are unchanged; x15<=0.40 and
  x1<=850 are NOT raised.
"""

VERSION = "transport-v0.3"

# Engine calibration (applied to the in-memory RCAIDE vehicle only).
TURBOFAN_TIT_K = 1500.0          # official 737-800 value (tutorial had 1600 K)
FAN_NACELLE_DIAMETER_M = None    # v0.3: keep tutorial 1.6 m nacelle (v0.2 used 2.05 m)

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
        if FAN_NACELLE_DIAMETER_M is not None and hasattr(prop, "nacelle"):
            old_d = float(prop.nacelle.diameter)
            prop.nacelle.diameter = FAN_NACELLE_DIAMETER_M
            if old_d > 0 and hasattr(prop.nacelle, 'areas'):
                prop.nacelle.areas.wetted = float(prop.nacelle.areas.wetted) * FAN_NACELLE_DIAMETER_M / old_d
    if count != 2:
        raise ValueError("Expected two turbofans for calibration, got %d" % count)
    return count
