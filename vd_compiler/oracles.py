"""Opt-in Admitted FFI Oracles with explicit DossierAdmission provenance.

Every oracle invocation stamps its StepRecord with:
    EffectTag(kind="oracle", oracle_id=..., dossier_ref=..., detail=...)
so Layer 2 HypothesisSet tracks every external solver/estimator transparently.

Built-in pure-Python stdlib oracles (exact Fraction arithmetic):
1. ``interval_haze`` — Forward haze bound (ConstrainedSet), backward haze
   admissibility check (ExactValue vs Contradiction), and Newton I free-particle check.
2. ``linear_solve`` — Exact rational Gaussian elimination over symbolic SymOp/SymRef
   linear equations (e.g. Atwood machine coupled {a, T} system).
3. ``mass_estimator_layer1`` — Exact 0/0 underdetermination (ConstrainedSet m > 0)
   and Layer-1 noisy-measurement cost-curve K_Y(m) (for DerivedStore, NEVER WitnessRegistry).
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Any, Callable, Mapping, Optional, Sequence, Union

from .outcomes import (
    ConstrainedSet,
    Constraint,
    Contradiction,
    ExactValue,
)
from .record import EffectTag
from .terms import Atom, OpenDemand, RecordValue, Scalar, SymOp, SymRef, Term, TermList, display_term


@dataclass(frozen=True)
class DossierAdmission:
    """Standing dossier authorization for an admitted external oracle."""

    oracle_id: str
    dossier_ref: str
    scope: str
    grain: str = "exact-rational"

    def effect_tag(self, detail: str = "") -> EffectTag:
        return EffectTag(
            kind="oracle",
            oracle_id=self.oracle_id,
            dossier_ref=self.dossier_ref,
            detail=detail or self.scope,
        )


@dataclass(frozen=True)
class AdmittedOracle:
    """One registered oracle binding a residue template to an audited function."""

    template: str
    admission: DossierAdmission
    fn: Callable[[Sequence[Term]], Any]


class OracleRegistry:
    """Registry of admitted FFI oracles usable by AutoHandler."""

    def __init__(self) -> None:
        self._by_template: dict[str, AdmittedOracle] = {}

    def register(self, oracle: AdmittedOracle) -> None:
        self._by_template[oracle.template] = oracle

    def get(self, template: str) -> Optional[AdmittedOracle]:
        return self._by_template.get(template)

    def templates(self) -> tuple[str, ...]:
        return tuple(self._by_template.keys())


def _as_fraction(term: Term) -> Optional[Fraction]:
    if isinstance(term, ExactValue):
        term = term.term
    if isinstance(term, Scalar) and not isinstance(term.value, bool):
        if isinstance(term.value, int):
            return Fraction(term.value)
        if isinstance(term.value, Fraction):
            return term.value
        if isinstance(term.value, float):
            return Fraction(str(term.value))
    return None


def _fmt_frac(f: Fraction) -> str:
    return str(f.numerator) if f.denominator == 1 else f"{f.numerator}/{f.denominator}"


# ---------------------------------------------------------------------------
# Oracle 1: Interval / Haze Bounds & Newton I Check
# ---------------------------------------------------------------------------

HAZE_DOSSIER = DossierAdmission(
    oracle_id="interval_haze",
    dossier_ref="dossier/interval-haze-v1",
    scope="1D/norm exact rational haze interval propagation and admissibility check",
    grain="exact-rational",
)


def _oracle_haze_forward(args: Sequence[Term]) -> Any:
    """Template: ``haze-forward-bound □ □ □ □`` -> (target_label, mass, c0, h_max)."""
    target_t, m_t, c0_t, hmax_t = args
    target = display_term(target_t)
    m = _as_fraction(m_t)
    c0 = _as_fraction(c0_t)
    hmax = _as_fraction(hmax_t)
    if m is None or c0 is None or hmax is None:
        return OpenDemand(residual=f"haze-forward-bound({target})", reason="non_numeric_oracle_arg")
    if m <= 0:
        return Contradiction(kind="non_positive_mass", detail=f"inertial mass must be > 0, got {_fmt_frac(m)}")
    if hmax < 0:
        return Contradiction(kind="negative_haze_bound", detail=f"haze allowance must be >= 0, got {_fmt_frac(hmax)}")

    center = c0 / m
    radius = hmax / m
    lo = center - radius
    hi = center + radius
    eq_rhs = f"H / {_fmt_frac(m)}" if c0 == 0 else f"({_fmt_frac(c0)} + H) / {_fmt_frac(m)}"
    a_bound_lhs = f"||{target}||" if c0 == 0 else f"||{target} - {_fmt_frac(center)}||"
    return ConstrainedSet(
        target=target,
        constraints=(
            Constraint(target, "=", eq_rhs),
            Constraint("||H||", "<=", f"{_fmt_frac(hmax)} N"),
            Constraint(a_bound_lhs, "<=", f"{_fmt_frac(radius)} m/s^2"),
        ),
        bounds=(lo, hi),
    )


def _oracle_haze_backward(args: Sequence[Term]) -> Any:
    """Template: ``haze-backward-check □ □ □ □`` -> (mass, c0, a_obs, h_max)."""
    m_t, c0_t, aobs_t, hmax_t = args
    m = _as_fraction(m_t)
    c0 = _as_fraction(c0_t)
    aobs = _as_fraction(aobs_t)
    hmax = _as_fraction(hmax_t)
    if m is None or c0 is None or aobs is None or hmax is None:
        return OpenDemand(residual="haze-backward-check", reason="non_numeric_oracle_arg")
    h_req = m * aobs - c0
    abs_h = abs(h_req)
    if abs_h <= hmax:
        return ExactValue(
            term=Scalar(abs_h),
            units="N",
            quals=(f"||H_req|| = {_fmt_frac(abs_h)} N <= {_fmt_frac(hmax)} N (admissible)",),
        )
    return Contradiction(
        kind="haze_exceeded",
        detail=f"required ||H|| = {_fmt_frac(abs_h)} N exceeds allowance {_fmt_frac(hmax)} N",
    )


def _oracle_free_particle_check(args: Sequence[Term]) -> Any:
    """Template: ``check-free-acceleration □`` -> (a_obs,)."""
    aobs = _as_fraction(args[0])
    if aobs is None:
        return OpenDemand(residual="check-free-acceleration", reason="non_numeric_oracle_arg")
    if aobs == 0:
        return ExactValue(
            term=Scalar(True),
            quals=("consistent with Newton I (a = 0)",),
        )
    return Contradiction(
        kind="newton_i_violated",
        detail=f"free particle requires a = 0 under Newton I, observed {_fmt_frac(aobs)} m/s^2",
    )


# ---------------------------------------------------------------------------
# Oracle 2: Exact Rational Linear Equation Solver
# ---------------------------------------------------------------------------

LINEAR_DOSSIER = DossierAdmission(
    oracle_id="linear_solve",
    dossier_ref="dossier/exact-linear-rational-v1",
    scope="Exact Gaussian elimination over Q for linear symbolic SymOp/SymRef systems",
    grain="exact-rational",
)


def extract_linear_form(term: Term) -> Optional[tuple[dict[str, Fraction], Fraction]]:
    """Decompose a linear symbolic Term into ``({var: coeff}, constant)`` over Q."""
    if isinstance(term, ExactValue):
        term = term.term
    num = _as_fraction(term)
    if num is not None:
        return {}, num
    if isinstance(term, SymRef):
        return {term.name: Fraction(1)}, Fraction(0)
    if isinstance(term, SymOp):
        if term.template == "the negative of □" and len(term.args) == 1:
            sub = extract_linear_form(term.args[0])
            if sub is None:
                return None
            coeffs, const = sub
            return {k: -v for k, v in coeffs.items()}, -const
        if len(term.args) == 2:
            left = extract_linear_form(term.args[0])
            right = extract_linear_form(term.args[1])
            if left is None or right is None:
                return None
            lc, l0 = left
            rc, r0 = right
            if term.template == "□ plus □":
                merged = dict(lc)
                for k, v in rc.items():
                    merged[k] = merged.get(k, Fraction(0)) + v
                return _prune_zeros(merged), l0 + r0
            if term.template == "□ minus □":
                merged = dict(lc)
                for k, v in rc.items():
                    merged[k] = merged.get(k, Fraction(0)) - v
                return _prune_zeros(merged), l0 - r0
            if term.template == "□ times □":
                if not lc:
                    return _prune_zeros({k: l0 * v for k, v in rc.items()}), l0 * r0
                if not rc:
                    return _prune_zeros({k: r0 * v for k, v in lc.items()}), l0 * r0
                return None  # Nonlinear product of two unknowns
            if term.template == "□ divided by □":
                if not rc and r0 != 0:
                    return _prune_zeros({k: v / r0 for k, v in lc.items()}), l0 / r0
                return None
            if term.template == "□ equals □":
                # Represent equation lhs = rhs as (lhs - rhs) = 0
                merged = dict(lc)
                for k, v in rc.items():
                    merged[k] = merged.get(k, Fraction(0)) - v
                return _prune_zeros(merged), l0 - r0
    return None


def _prune_zeros(d: dict[str, Fraction]) -> dict[str, Fraction]:
    return {k: v for k, v in d.items() if v != 0}


def solve_linear_system(
    equations: Sequence[tuple[dict[str, Fraction], Fraction]],
) -> Union[dict[str, Fraction], Contradiction, ConstrainedSet]:
    """Solve ``sum(c_i * x_i) + const = 0`` over Q using exact Gauss-Jordan elimination."""
    variables = sorted({v for coeffs, _ in equations for v in coeffs})
    if not variables:
        for _, const in equations:
            if const != 0:
                return Contradiction(
                    kind="inconsistent_linear_system",
                    detail=f"Inconsistent constant equation {_fmt_frac(const)} = 0",
                )
        return {}

    n_vars = len(variables)
    var_idx = {v: i for i, v in enumerate(variables)}
    # Augmented matrix: sum(a_ij * x_j) = -const
    mat: list[list[Fraction]] = []
    for coeffs, const in equations:
        row = [Fraction(0)] * (n_vars + 1)
        for v, c in coeffs.items():
            row[var_idx[v]] = c
        row[n_vars] = -const
        mat.append(row)

    pivot_row = 0
    pivot_cols: list[int] = []
    for col in range(n_vars):
        found = None
        for r in range(pivot_row, len(mat)):
            if mat[r][col] != 0:
                found = r
                break
        if found is None:
            continue
        mat[pivot_row], mat[found] = mat[found], mat[pivot_row]
        piv = mat[pivot_row][col]
        mat[pivot_row] = [x / piv for x in mat[pivot_row]]
        for r in range(len(mat)):
            if r != pivot_row and mat[r][col] != 0:
                factor = mat[r][col]
                mat[r] = [mat[r][c] - factor * mat[pivot_row][c] for c in range(n_vars + 1)]
        pivot_cols.append(col)
        pivot_row += 1

    # Check inconsistency: [0, ..., 0 | rhs != 0]
    for r in range(pivot_row, len(mat)):
        if mat[r][n_vars] != 0:
            return Contradiction(
                kind="inconsistent_linear_system",
                detail=f"Linear equations are inconsistent (0 = {_fmt_frac(mat[r][n_vars])})",
            )

    if len(pivot_cols) < n_vars:
        # Underdetermined system
        cons: list[Constraint] = []
        for r, pcol in enumerate(pivot_cols):
            rhs_terms = [_fmt_frac(mat[r][n_vars])]
            for c in range(n_vars):
                if c != pcol and mat[r][c] != 0:
                    rhs_terms.append(f"({_fmt_frac(-mat[r][c])})*{variables[c]}")
            cons.append(Constraint(variables[pcol], "=", " + ".join(rhs_terms)))
        return ConstrainedSet(
            target=", ".join(variables),
            constraints=tuple(cons),
        )

    return {variables[col]: mat[r][n_vars] for r, col in enumerate(pivot_cols)}


def _oracle_linear_solve_2eq(args: Sequence[Term]) -> Any:
    """Template: ``linear-solve-2 □ □ for □`` -> (eq1, eq2, target_var)."""
    eq1, eq2, target_t = args
    f1 = extract_linear_form(eq1)
    f2 = extract_linear_form(eq2)
    if f1 is None or f2 is None:
        return OpenDemand(residual="linear-solve-2", reason="nonlinear_or_unparseable_equation")
    solved = solve_linear_system([f1, f2])
    if isinstance(solved, (Contradiction, ConstrainedSet)):
        return solved
    target_name = target_t.name if isinstance(target_t, (SymRef, Atom)) else display_term(target_t)
    if target_name not in solved:
        return OpenDemand(residual=f"linear-solve-2 for {target_name}", reason="unknown_target_variable")
    return Scalar(solved[target_name])


def _oracle_linear_solve_list(args: Sequence[Term]) -> Any:
    """Template: ``linear-solve □ for □`` -> (TermList of equations, target_var)."""
    eq_list, target_t = args
    if not isinstance(eq_list, TermList):
        return OpenDemand(residual="linear-solve", reason="expected_equation_list")
    forms: list[tuple[dict[str, Fraction], Fraction]] = []
    for eq in eq_list.items:
        lf = extract_linear_form(eq)
        if lf is None:
            return OpenDemand(residual=f"linear-solve({display_term(eq)})", reason="nonlinear_equation")
        forms.append(lf)
    solved = solve_linear_system(forms)
    if isinstance(solved, (Contradiction, ConstrainedSet)):
        return solved
    target_name = target_t.name if isinstance(target_t, (SymRef, Atom)) else display_term(target_t)
    if target_name not in solved:
        return OpenDemand(residual=f"linear-solve for {target_name}", reason="unknown_target_variable")
    return Scalar(solved[target_name])


# ---------------------------------------------------------------------------
# Oracle 3: Layer-1 E10 Mass Estimator (Exact 0/0 + Noisy Cost Curve K_Y(m))
# ---------------------------------------------------------------------------

MASS_ESTIMATOR_DOSSIER = DossierAdmission(
    oracle_id="mass_estimator_layer1",
    dossier_ref="dossier/mass-estimator-layer1-v1",
    scope="Newton II E10 mass inference: exact 0/0 underdetermination & K_Y(m) profile cost curve",
    grain="exact-rational-and-cost-curve",
)


def _oracle_mass_from_newton_ii_exact(args: Sequence[Term]) -> Any:
    """Template: ``mass-from-newton-ii □ □`` -> (F, a)."""
    f_val = _as_fraction(args[0])
    a_val = _as_fraction(args[1])
    if f_val is None or a_val is None:
        return OpenDemand(residual="mass-from-newton-ii", reason="non_numeric_oracle_arg")
    if f_val == 0 and a_val == 0:
        return ConstrainedSet(
            target="inertial-mass",
            constraints=(
                Constraint("m", ">", "0", detail="exact 0/0: Newton II satisfied for every positive mass"),
            ),
            bounds=(Fraction(0), None),
        )
    if a_val == 0 and f_val != 0:
        return Contradiction(
            kind="newton_ii_zero_accel_nonzero_force",
            detail=f"net force {_fmt_frac(f_val)} N != 0 with acceleration 0 m/s^2 violates F = m*a",
        )
    m = f_val / a_val
    if m <= 0:
        return Contradiction(
            kind="non_positive_inferred_mass",
            detail=f"F/a = {_fmt_frac(m)} kg violates m > 0",
        )
    return Scalar(m)


def _oracle_mass_estimator_noisy(args: Sequence[Term]) -> Any:
    """Template: ``mass-estimator-layer1 □ □ □ □`` -> (F_obs, sigma_F, a_obs, sigma_a)."""
    f_obs = _as_fraction(args[0])
    s_f = _as_fraction(args[1])
    a_obs = _as_fraction(args[2])
    s_a = _as_fraction(args[3])
    if f_obs is None or s_f is None or a_obs is None or s_a is None:
        return OpenDemand(residual="mass-estimator-layer1", reason="non_numeric_oracle_arg")
    if s_f <= 0 or s_a <= 0:
        return Contradiction(kind="invalid_uncertainty", detail="sigma_F and sigma_a must be > 0")
    if a_obs == 0:
        return ConstrainedSet(
            target="inertial-mass",
            constraints=(
                Constraint("m", ">", "0", detail="a_obs = 0: cost curve K_Y(m) plateaus without finite upper bound"),
            ),
            bounds=(Fraction(0), None),
            cost_curve={
                "formula": "K_Y(m) = (F_obs - m*a_obs)^2 / (sigma_F^2 + m^2*sigma_a^2)",
                "F_obs": _fmt_frac(f_obs),
                "sigma_F": _fmt_frac(s_f),
                "a_obs": "0",
                "sigma_a": _fmt_frac(s_a),
                "m_hat": None,
                "k_min": float((f_obs ** 2) / (s_f ** 2)),
                "derived_only": True,
            },
        )
    m_hat = f_obs / a_obs
    if m_hat <= 0:
        return Contradiction(
            kind="non_positive_mle_mass",
            detail=f"F_obs/a_obs = {_fmt_frac(m_hat)} <= 0",
        )
    # Solve K_Y(m) <= z^2 (for z=2, ~95% profile interval):
    # (a_obs^2 - z^2 * s_a^2) m^2 - 2 F_obs a_obs m + (F_obs^2 - z^2 * s_f^2) <= 0
    z2 = Fraction(4)  # z = 2
    qa = float(a_obs * a_obs - z2 * s_a * s_a)
    qb = float(-2 * f_obs * a_obs)
    qc = float(f_obs * f_obs - z2 * s_f * s_f)
    lo_f: Optional[Fraction] = Fraction(0)
    hi_f: Optional[Fraction] = None
    if qa > 0:
        disc = qb * qb - 4.0 * qa * qc
        if disc >= 0:
            r1 = (-qb - math.sqrt(disc)) / (2.0 * qa)
            r2 = (-qb + math.sqrt(disc)) / (2.0 * qa)
            lo_f = Fraction(max(0.0, r1)).limit_denominator(10000)
            hi_f = Fraction(max(0.0, r2)).limit_denominator(10000)
    return ConstrainedSet(
        target="inertial-mass",
        constraints=(
            Constraint("m", ">", "0"),
            Constraint("m_hat", "=", f"{_fmt_frac(m_hat)} kg", detail="K_Y(m_hat) = 0"),
            Constraint("K_Y(m)", "<=", "4", detail="z=2 profile cost interval"),
        ),
        bounds=(lo_f, hi_f),
        cost_curve={
            "formula": "K_Y(m) = (F_obs - m*a_obs)^2 / (sigma_F^2 + m^2*sigma_a^2)",
            "F_obs": _fmt_frac(f_obs),
            "sigma_F": _fmt_frac(s_f),
            "a_obs": _fmt_frac(a_obs),
            "sigma_a": _fmt_frac(s_a),
            "m_hat": _fmt_frac(m_hat),
            "k_min": 0.0,
            "derived_only": True,
        },
    )


def default_oracle_registry() -> OracleRegistry:
    """Build an OracleRegistry pre-loaded with Prototype v2's standard admitted oracles."""
    reg = OracleRegistry()
    reg.register(AdmittedOracle("haze-forward-bound □ □ □ □", HAZE_DOSSIER, _oracle_haze_forward))
    reg.register(AdmittedOracle("haze-backward-check □ □ □ □", HAZE_DOSSIER, _oracle_haze_backward))
    reg.register(AdmittedOracle("check-free-acceleration □", HAZE_DOSSIER, _oracle_free_particle_check))
    reg.register(AdmittedOracle("linear-solve-2 □ □ for □", LINEAR_DOSSIER, _oracle_linear_solve_2eq))
    reg.register(AdmittedOracle("linear-solve □ for □", LINEAR_DOSSIER, _oracle_linear_solve_list))
    reg.register(AdmittedOracle("mass-from-newton-ii □ □", MASS_ESTIMATOR_DOSSIER, _oracle_mass_from_newton_ii_exact))
    reg.register(AdmittedOracle("mass-estimator-layer1 □ □ □ □", MASS_ESTIMATOR_DOSSIER, _oracle_mass_estimator_noisy))
    return reg
