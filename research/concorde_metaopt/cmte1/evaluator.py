"""CMTE1 fixed-alpha direct aerodynamic evaluation.

The legacy DREAL006 backend solves for the angle of attack that hits a lift
target (secant on alpha).  CMTE1 forbids that path: the task itself names
alpha, so the solver is called exactly once at the task alpha and the returned
CL is the answer.  Reusing the alpha solver would silently make alpha a function
of the design, which would leak the task condition into the search.

What this module reuses from the frozen backend:
  * the validated design-space loader and the frozen-baseline hash check,
  * the atmosphere block at the campaign Mach/altitude,
  * the VLM solve (one call, fixed lattice).

What it changes:
  * the vehicle is built with the task's uniform spanwise twist instead of the
    design vector's tip_twist variable,
  * the objective is -CL (minimised) rather than induced drag,
  * every attempt is charged to the campaign ledger before it runs.
"""

from __future__ import annotations

import hashlib
import math
import time
from typing import Any, Dict, Mapping, Optional, Tuple

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1.geometry import (
    build_geometry_with_twist,
    twist_reaches_solver,
    wing_twist_signature,
)

SCHEMA = "cmte1.evaluator.v1"
EVALUATOR_VERSION = "1.0.0"
REFERENCE_AREA_TOLERANCE_M2 = 1e-6


class EvaluatorError(RuntimeError):
    """Raised for a programming error, never for a solver failure."""


def _digest(values) -> str:
    payload = ",".join("%.12g" % float(v) for v in values)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _finite(value: Any, name: str) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise EvaluatorError("%s must be numeric, got %r" % (name, value))
    if not math.isfinite(x):
        raise EvaluatorError("%s must be finite, got %r" % (name, value))
    return x


class FixedAlphaEvaluator:
    """One VLM call per (design, alpha, twist); CL is returned, never inverted."""

    def __init__(
        self,
        repo_root: str,
        design_space_config: str,
        *,
        lattice: Tuple[int, int] = (20, 10),
        mach: float = contract.MACH,
        altitude_m: float = contract.ALTITUDE_M,
    ) -> None:
        from research.concorde_metaopt.evaluation.rcaide_vlm_backend import (
            SupersonicVLMBackend,
        )

        # The parent backend is used only as a carrier for the validated design
        # space, the atmosphere, the frozen template and the single VLM solve.
        # Its evaluate() (alpha solve) is never called.
        self.backend = SupersonicVLMBackend(
            repo_root=repo_root,
            design_space_config=design_space_config,
            mach=mach,
            altitude_m=altitude_m,
            cl_target=0.0,
            lattice=lattice,
        )
        self.repo_root = repo_root
        self.design_space_config = design_space_config
        self.space = self.backend.space
        self._declared_baseline = dict(self.backend._declared_baseline)
        self._atmo = dict(self.backend._atmo)
        self.mach = float(mach)
        self.altitude_m = float(altitude_m)
        self.lattice = (int(lattice[0]), int(lattice[1]))
        self._vehicles: Dict[Tuple[str, float], Tuple[Any, Dict[str, float]]] = {}
        self.cache: Dict[Tuple[str, float, float], Dict[str, Any]] = {}
        self.build_count = 0
        self.solve_count = 0
        self.cache_hits = 0
        self.failed_attempts = 0
        self.wall_seconds = 0.0

    # -- vehicle construction --------------------------------------------
    def _canonical_design(self, design: Mapping[str, float]) -> Dict[str, float]:
        """Validate a design against the frozen schema and return the full 12D row.

        CMTE1 only searches the four active variables; everything else is pinned
        to the frozen baseline.  A caller that tries to smuggle a held variable
        is rejected instead of silently widening the campaign.
        """
        if not isinstance(design, Mapping):
            raise EvaluatorError("design must be a mapping, got %r" % (type(design).__name__,))
        active = set(contract.ACTIVE_DESIGN_VARIABLES)
        unknown = set(design) - active
        if unknown:
            raise EvaluatorError(
                "design carries variables outside the four active dims: %s" % (sorted(unknown),)
            )
        missing = active - set(design)
        if missing:
            raise EvaluatorError("design is missing active variables: %s" % (sorted(missing),))
        full = dict(self._declared_baseline)
        for name in active:
            full[name] = _finite(design[name], name)
        for name, (low, high, _baseline) in contract.DESIGN_BOUNDS.items():
            value = full[name]
            if not (low - 1e-12 <= value <= high + 1e-12):
                raise EvaluatorError(
                    "design variable %s=%r outside the frozen bounds [%r, %r]"
                    % (name, value, low, high)
                )
        return full

    def _vehicle(self, design: Mapping[str, float], twist_deg: float):
        full = self._canonical_design(design)
        key = (
            _digest([float(full[name]) for name in self.space.names]),
            round(float(twist_deg), 9),
        )
        cached = self._vehicles.get(key)
        if cached is not None:
            return cached[0], key, dict(cached[1])

        from research.concorde_metaopt.aircraft.concorde_adapter import build_vehicle

        expanded = self.space.expand(full)
        geometry = build_geometry_with_twist(
            tuple(expanded), tuple(expanded.values()), float(twist_deg)
        )
        if not twist_reaches_solver(geometry):
            raise EvaluatorError("uniform twist did not reach every wing section")
        _, vehicle = build_vehicle(geometry, module=self.backend._module)
        if vehicle.wings:
            from RCAIDE.Library.Methods.Geometry.Planform.wing_planform import wing_planform

            for wing in vehicle.wings:
                wing_planform(wing)

        refs = {
            "Sref_m2": float(geometry.wing.area_m2),
            "Cref_m": float(geometry.wing.mean_aerodynamic_chord_m),
            "Bref_m": float(geometry.wing.span_m),
        }
        for name, value in refs.items():
            if not math.isfinite(value) or value <= 0.0:
                raise EvaluatorError("non-physical reference quantity %s=%r" % (name, value))
        if abs(refs["Sref_m2"] - contract.REFERENCE_AREA_M2) > REFERENCE_AREA_TOLERANCE_M2:
            raise EvaluatorError(
                "reference area moved off the frozen 358.25 m2: %.9f" % refs["Sref_m2"]
            )
        vehicle.reference_area = refs["Sref_m2"]
        vehicle.reference_chord = refs["Cref_m"]
        vehicle.reference_span = refs["Bref_m"]
        self.build_count += 1
        self._vehicles[key] = (vehicle, dict(refs))
        return vehicle, key, dict(refs)

    # -- evaluation -------------------------------------------------------
    def evaluate(
        self,
        design: Mapping[str, float],
        *,
        alpha_deg: float,
        fixed_spanwise_twist_deg: float,
        task_id: str = "unset",
        purpose: str = "search",
        ledger: Optional[Any] = None,
        stage: Optional[str] = None,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        """One charged attempt: one vehicle build, one VLM solve at alpha_deg."""
        alpha_deg = _finite(alpha_deg, "alpha_deg")
        twist_deg = _finite(fixed_spanwise_twist_deg, "fixed_spanwise_twist_deg")
        if not -45.0 <= twist_deg <= 45.0:
            raise EvaluatorError("twist outside [-45, 45] deg: %r" % (twist_deg,))
        if ledger is not None and stage is not None:
            ledger.reserve(stage, note="%s|%s|a=%.4f|t=%.4f" % (task_id, purpose, alpha_deg, twist_deg))

        full_design = self._canonical_design(design)
        cache_key = (
            _digest([float(full_design[name]) for name in self.space.names]),
            round(twist_deg, 9),
            round(alpha_deg, 9),
        )
        cached = self.cache.get(cache_key) if use_cache else None
        if cached is not None:
            self.cache_hits += 1
            record = dict(cached)
            record["cached"] = True
            record["purpose"] = purpose
            if ledger is not None and stage is not None:
                ledger.settle(
                    stage=stage,
                    record=record,
                    counters={"cache_hits": 1},
                    outcome=record.get("status", "UNKNOWN"),
                )
            return record

        started = time.perf_counter()
        status = "VALID"
        diagnostics = ""
        record: Dict[str, Any] = {}
        try:
            vehicle, vehicle_key, refs = self._vehicle(design, twist_deg)
            cl, cdi = self.backend._solve(vehicle, alpha_deg)
            self.solve_count += 1
            if not (math.isfinite(cl) and math.isfinite(cdi)):
                status = "NON_FINITE_SOLUTION"
                diagnostics = "VLM returned non-finite CL=%r CDi=%r" % (cl, cdi)
            record = {
                "schema": SCHEMA,
                "evaluator_version": EVALUATOR_VERSION,
                "purpose": purpose,
                "task_id": task_id,
                "design": {name: float(full_design[name]) for name in contract.ACTIVE_DESIGN_VARIABLES},
                "design_full": dict(full_design),
                "design_key": vehicle_key[0],
                "alpha_deg": alpha_deg,
                "fixed_spanwise_twist_deg": twist_deg,
                "wing_section_twists_deg": list(wing_twist_signature(twist_deg)),
                "mach": self.mach,
                "altitude_m": self.altitude_m,
                "lattice": list(self.lattice),
                "sref_m2": refs["Sref_m2"],
                "cref_m": refs["Cref_m"],
                "bref_m": refs["Bref_m"],
                "dynamic_pressure_pa": self._atmo["dynamic_pressure_Pa"],
                "density_kg_m3": self._atmo["density_kg_m3"],
                "velocity_m_s": self._atmo["velocity_m_s"],
                "cl": cl if math.isfinite(cl) else None,
                "cdi_trefftz": cdi if math.isfinite(cdi) else None,
                "objective": (-cl) if math.isfinite(cl) else None,
                "objective_name": "-CL",
                "alpha_solver_used": False,
                "status": status,
                "diagnostics": diagnostics,
                "cached": False,
            }
            if record["cl"] is not None:
                record["lift_n"] = (
                    self._atmo["dynamic_pressure_Pa"] * refs["Sref_m2"] * record["cl"]
                )
        except Exception as exc:  # noqa: BLE001 - solver failures are data, not bugs
            status = "FAILED"
            self.failed_attempts += 1
            diagnostics = "%s: %s" % (type(exc).__name__, exc)
            record = {
                "schema": SCHEMA,
                "evaluator_version": EVALUATOR_VERSION,
                "purpose": purpose,
                "task_id": task_id,
                "design": {
                    name: float(full_design[name]) for name in contract.ACTIVE_DESIGN_VARIABLES
                },
                "design_full": dict(full_design),
                "design_key": None,
                "alpha_deg": alpha_deg,
                "fixed_spanwise_twist_deg": twist_deg,
                "wing_section_twists_deg": list(wing_twist_signature(twist_deg)),
                "mach": self.mach,
                "altitude_m": self.altitude_m,
                "lattice": list(self.lattice),
                "sref_m2": None,
                "cref_m": None,
                "bref_m": None,
                "dynamic_pressure_pa": self._atmo["dynamic_pressure_Pa"],
                "density_kg_m3": self._atmo["density_kg_m3"],
                "velocity_m_s": self._atmo["velocity_m_s"],
                "cl": None,
                "cdi_trefftz": None,
                "objective": None,
                "objective_name": "-CL",
                "alpha_solver_used": False,
                "status": status,
                "diagnostics": diagnostics,
                "cached": False,
            }

        elapsed = time.perf_counter() - started
        self.wall_seconds += elapsed
        record["wall_seconds"] = elapsed
        record["status"] = status
        record["diagnostics"] = diagnostics
        if status == "VALID" and use_cache:
            self.cache[cache_key] = dict(record)

        if ledger is not None and stage is not None:
            counters = {"failed_attempts": 1} if status != "VALID" else {}
            counters["fresh_solver_evaluations"] = 1 if status == "VALID" else 0
            ledger.settle(
                stage=stage,
                record=record,
                counters=counters,
                wall_seconds={
                    "solver": elapsed,
                    "total": elapsed,
                },
                outcome=status,
            )
        return record

    # -- identities -------------------------------------------------------
    def assert_lift_identity(self, record: Mapping[str, Any], rel_tol: float = 1e-9) -> float:
        return lift_identity_deviation(record, rel_tol=rel_tol)

    def provenance(self) -> Dict[str, Any]:
        parent = self.backend.provenance()
        return {
            "schema": SCHEMA,
            "evaluator_version": EVALUATOR_VERSION,
            "fixed_alpha_direct": True,
            "alpha_solver_used": False,
            "objective_name": "-CL",
            "objective_sign": contract.OBJECTIVE_SIGN,
            "mach": self.mach,
            "altitude_m": self.altitude_m,
            "lattice": list(self.lattice),
            "reference_area_contract_m2": contract.REFERENCE_AREA_M2,
            "reference_mode": "geometry",
            "backing_backend": parent,
            "build_count": self.build_count,
            "solve_count": self.solve_count,
            "cache_hits": self.cache_hits,
            "failed_attempts": self.failed_attempts,
            "wall_seconds": round(self.wall_seconds, 3),
        }

def lift_identity_deviation(record: Mapping[str, Any], rel_tol: float = 1e-9) -> float:
    """Relative deviation between q*Sref*CL and the stored lift, fail-closed on drift."""
    if record.get("status") != "VALID":
        raise EvaluatorError("cannot check the lift identity of a %r record" % (record.get("status"),))
    q = float(record["dynamic_pressure_pa"])
    sref = float(record["sref_m2"])
    cl = float(record["cl"])
    expected = q * sref * cl
    stored = float(record["lift_n"])
    scale = max(abs(expected), abs(stored), 1e-12)
    relative = abs(expected - stored) / scale
    if relative > rel_tol:
        raise AssertionError(
            "lift identity broken: q*Sref*CL=%.12g stored=%.12g rel=%.3e" % (expected, stored, relative)
        )
    return relative


def assert_lift_identity(record: Mapping[str, Any], rel_tol: float = 1e-9) -> float:
    """Backwards-compatible module-level alias used by the tests."""
    return lift_identity_deviation(record, rel_tol=rel_tol)
