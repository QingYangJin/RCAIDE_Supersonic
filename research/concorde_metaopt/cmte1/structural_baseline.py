"""CMTE1 structural baseline: CL ~ a(x) * alpha + b(x) * twist + c(x).

The protocol wants this baseline evaluated alongside the learned arms, so that a
meta-learning win cannot come from beating a needlessly weak reference.  The model is
deliberately what the name says: a globally linear fit in the two task conditions with
coefficients that are themselves linear in the four design variables.  That is a
two-way interaction model with exactly 12 parameters, which is enough to capture the
first-order aerodynamics at fixed low-speed conditions and far too small to memorise a
lattice.

The fit is closed form (ordinary least squares on a 12-column design matrix), so the
baseline costs no optimisation budget and no aerodynamic evaluations of its own: it is
fitted on labels the campaign has already bought.
"""

from __future__ import annotations

import numpy as np

from research.concorde_metaopt.cmte1 import contract, tasks as task_mod

SCHEMA = 'cmte1.structural_baseline.v1'
DESIGN_DIM = len(contract.ACTIVE_DESIGN_VARIABLES)
# c(x) = c0 + c_u.u, a(x) = a0 + a_u.u, b(x) = b0 + b_u.u  ->  1 + 4 + 1 + 4 + 1 + 4
N_PARAMETERS = 3 * (1 + DESIGN_DIM)


class StructuralBaselineError(RuntimeError):
    """Raised when the structural baseline cannot be fitted or evaluated."""


def design_matrix(designs, alpha_deg, twist_deg) -> np.ndarray:
    """Columns for CL = c(x) + a(x) * alpha + b(x) * twist with linear c, a, b.

    Written out, that is  1, u (4), alpha, alpha*u (4), twist, twist*u (4)  - fifteen
    columns - and it is exactly the structural form the protocol names.  Alpha and twist
    are centred on the middle of the full condition box so that the intercept stays
    interpretable and the constant and interaction blocks remain near orthogonal, which
    keeps the least-squares fit well conditioned without an explicit ridge term.
    """
    u = np.asarray([task_mod.design_feature(design) for design in designs], dtype=np.float64)
    u = u.reshape(-1, DESIGN_DIM)
    a_lo, a_hi = contract.FULL_ALPHA_RANGE
    t_lo, t_hi = contract.FULL_TWIST_RANGE
    a = (float(alpha_deg) - 0.5 * (a_lo + a_hi)) / (a_hi - a_lo)
    t = (float(twist_deg) - 0.5 * (t_lo + t_hi)) / (t_hi - t_lo)
    rows = u.shape[0]
    columns = [
        np.ones((rows, 1)),
        u,
        np.full((rows, 1), a),
        u * a,
        np.full((rows, 1), t),
        u * t,
    ]
    return np.concatenate(columns, axis=1)


def design_matrix_from_rows(rows) -> np.ndarray:
    """Build the matrix from recorded P1 rows (one alpha/twist per row)."""
    blocks = []
    for row in rows:
        blocks.append(
            design_matrix(
                [row["design"]],
                float(row["alpha_deg"]),
                float(row["fixed_spanwise_twist_deg"]),
            )
        )
    if not blocks:
        return np.zeros((0, N_PARAMETERS), dtype=np.float64)
    return np.concatenate(blocks, axis=0)


class StructuralBaseline:
    """Least-squares fit of CL on the 12-column design matrix."""

    def __init__(self, coefficients=None):
        self.coefficients = None if coefficients is None else np.asarray(coefficients, dtype=np.float64)
        self.n_rows = 0
        self.r2 = None
        self.condition_number = None

    @property
    def fitted(self) -> bool:
        return self.coefficients is not None

    def fit(self, rows):
        """Fit on rows that each carry design, alpha_deg, fixed_spanwise_twist_deg, cl."""
        usable = [
            row
            for row in rows
            if row.get("cl") is not None and str(row.get("status", "VALID")) == "VALID"
        ]
        if len(usable) < N_PARAMETERS:
            raise StructuralBaselineError(
                "need at least %d valid rows to fit, got %d" % (N_PARAMETERS, len(usable))
            )
        matrix = design_matrix_from_rows(usable)
        target = np.asarray([float(row["cl"]) for row in usable], dtype=np.float64)
        coefficients, _residuals, rank, singular = np.linalg.lstsq(matrix, target, rcond=None)
        if rank < N_PARAMETERS:
            raise StructuralBaselineError(
                "design matrix is rank deficient (%d < %d); the lattice does not cover the model"
                % (rank, N_PARAMETERS)
            )
        prediction = matrix @ coefficients
        residual = target - prediction
        total = float(np.sum((target - target.mean()) ** 2))
        self.coefficients = coefficients
        self.n_rows = len(usable)
        self.r2 = 1.0 - float(np.sum(residual ** 2)) / total if total > 0 else None
        smallest = float(singular[-1]) if singular.size else 0.0
        self.condition_number = float(singular[0] / smallest) if smallest > 0 else None
        return self

    def predict(self, designs, alpha_deg, twist_deg) -> np.ndarray:
        if self.coefficients is None:
            raise StructuralBaselineError("predict on an unfitted structural baseline")
        matrix = design_matrix(designs, alpha_deg, twist_deg)
        return matrix @ self.coefficients

    def predict_rows(self, rows) -> np.ndarray:
        if self.coefficients is None:
            raise StructuralBaselineError("predict on an unfitted structural baseline")
        if not rows:
            return np.zeros((0,), dtype=np.float64)
        matrix = design_matrix_from_rows(rows)
        return matrix @ self.coefficients

    def to_dict(self):
        return {
            "schema": SCHEMA,
            "n_parameters": N_PARAMETERS,
            "n_rows": int(self.n_rows),
            "r2": self.r2,
            "condition_number": self.condition_number,
            "coefficients": None if self.coefficients is None else [float(v) for v in self.coefficients],
            "form": "CL = c(x) + a(x) * alpha + b(x) * twist, c/a/b linear in the unit-box design",
        }


def fit_on_p1_rows(task_rows) -> dict:
    """Fit the baseline once per task (and once pooled) from recorded P1 labels."""
    if not task_rows:
        raise StructuralBaselineError("no rows to fit")
    pooled = StructuralBaseline().fit(task_rows)
    return pooled.to_dict()


def compare_to_arms(baseline, rows) -> dict:
    """Mean absolute and squared error of the baseline on the rows it is scored on."""
    usable = [
        row
        for row in rows
        if row.get("cl") is not None and str(row.get("status", "VALID")) == "VALID"
    ]
    if not usable:
        return {"n_rows": 0, "mae": None, "mse": None}
    prediction = baseline.predict_rows(usable)
    target = np.asarray([float(row["cl"]) for row in usable], dtype=np.float64)
    error = prediction - target
    return {
        "n_rows": len(usable),
        "mae": float(np.mean(np.abs(error))),
        "mse": float(np.mean(error ** 2)),
        "rmse": float(np.sqrt(np.mean(error ** 2))),
    }