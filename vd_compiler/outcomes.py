"""Piece 3: 8-Case Algebraic OutcomeValue, ConstraintStore, and Scoped Branches.

All 8 outcome cases are first-class immutable runtime Terms so child outcomes
flow directly as arguments into callers, serialize cleanly into Layer 1
DerivationRecords, and replay deterministically under Option-A verification:

1. ExactValue(term, units, quals)
2. ConstrainedSet(target, constraints, bounds, cost_curve)
3. ConditionalBranch(branches)
4. EntailedConsequence(proposition, witness_steps, via_entries)
5. Distribution(support, law, parameters)
6. DomainInapplicable (N/A — defined in terms.py, re-exported here)
7. Contradiction(kind, conflict_steps, detail)
8. OpenDemand (cycle / unresolved_condition / missing — defined in terms.py)
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Optional, Union

from .terms import (
    DomainInapplicable,
    OpenDemand,
    Scalar,
    Term,
    display_term,
    serialize_term,
)


@dataclass(frozen=True)
class Constraint:
    """One symbolic or numeric constraint carried in a ConstrainedSet or ConstraintStore."""

    lhs: str
    op: str  # "=" | "<=" | "<" | ">=" | ">" | "!=" | "in" | "not_in"
    rhs: str
    detail: str = ""
    source_step: Optional[str] = None

    def display(self) -> str:
        base = f"{self.lhs} {self.op} {self.rhs}"
        return f"{base} ({self.detail})" if self.detail else base

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"lhs": self.lhs, "op": self.op, "rhs": self.rhs}
        if self.detail:
            out["detail"] = self.detail
        if self.source_step is not None:
            out["source_step"] = self.source_step
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Constraint":
        return cls(
            lhs=data["lhs"],
            op=data["op"],
            rhs=data["rhs"],
            detail=data.get("detail", ""),
            source_step=data.get("source_step"),
        )


@dataclass(frozen=True)
class ExactValue:
    """Case 1: Exact value optionally carrying units and qualifications."""

    term: Term
    units: Optional[str] = None
    quals: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConstrainedSet:
    """Case 2: Underdetermined or bounded admissible set (e.g. haze bound or 0/0 mass)."""

    target: str
    constraints: tuple[Constraint, ...]
    bounds: Optional[tuple[Optional[Fraction], Optional[Fraction]]] = None
    cost_curve: Optional[dict[str, Any]] = None


@dataclass(frozen=True)
class ConditionalBranch:
    """Case 3: Scoped case-split where each branch holds an isolated local assumption."""

    branches: tuple[tuple[str, Any], ...]  # (proposition, Term/OutcomeValue)


@dataclass(frozen=True)
class EntailedConsequence:
    """Case 4: Definitional or logical entailment carrying its witness steps and entries."""

    proposition: str
    witness_steps: tuple[str, ...] = ()
    via_entries: tuple[str, ...] = ()


@dataclass(frozen=True)
class Distribution:
    """Case 5: Probabilistic law output (does not fabricate hidden determiners)."""

    support: str
    law: str
    parameters: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Contradiction:
    """Case 7: Explicit derivation contradiction (e.g. haze exceeded, Newton I violated)."""

    kind: str
    conflict_steps: tuple[str, ...] = ()
    detail: str = ""


OutcomeValue = Union[
    ExactValue,
    ConstrainedSet,
    ConditionalBranch,
    EntailedConsequence,
    Distribution,
    DomainInapplicable,
    Contradiction,
    OpenDemand,
]


def is_outcome_value(val: Any) -> bool:
    return isinstance(
        val,
        (
            ExactValue,
            ConstrainedSet,
            ConditionalBranch,
            EntailedConsequence,
            Distribution,
            DomainInapplicable,
            Contradiction,
            OpenDemand,
        ),
    )


def promote_to_outcome(
    term: Any,
    *,
    units: Optional[str] = None,
    quals: tuple[str, ...] = (),
) -> OutcomeValue:
    """Lift any runtime Term into the closed 8-case OutcomeValue union."""
    if is_outcome_value(term):
        return term
    return ExactValue(term=term, units=units, quals=quals)


class ConstraintStore:
    """Scoped immutable-fork constraint store for branch-local assumptions."""

    def __init__(self, constraints: tuple[Constraint, ...] = ()) -> None:
        self._constraints: list[Constraint] = list(constraints)

    @property
    def constraints(self) -> tuple[Constraint, ...]:
        return tuple(self._constraints)

    def add(self, constraint: Constraint) -> None:
        self._constraints.append(constraint)

    def fork(self, extra: Optional[Constraint] = None) -> "ConstraintStore":
        """Create an isolated child store so branch assumptions never leak globally."""
        child = ConstraintStore(tuple(self._constraints))
        if extra is not None:
            child.add(extra)
        return child

    def find_contradiction(self) -> Optional[Contradiction]:
        """Detect direct syntactic contradictions (e.g. `x in S` and `x not_in S`, or `a = 1` & `a = 2`)."""
        equalities: dict[str, str] = {}
        memberships: dict[tuple[str, str], str] = {}
        for c in self._constraints:
            if c.op == "=":
                prev = equalities.get(c.lhs)
                if prev is not None and prev != c.rhs:
                    return Contradiction(
                        kind="constraint_conflict",
                        detail=f"Conflicting equalities for {c.lhs}: {prev} vs {c.rhs}",
                    )
                equalities[c.lhs] = c.rhs
            elif c.op in ("in", "not_in"):
                key = (c.lhs, c.rhs)
                prev_op = memberships.get(key)
                if prev_op is not None and prev_op != c.op:
                    return Contradiction(
                        kind="membership_conflict",
                        detail=f"Contradictory membership: {c.lhs} {prev_op} {c.rhs} and {c.op} {c.rhs}",
                    )
                memberships[key] = c.op
        return None


def _fmt_frac_opt(v: Optional[Fraction]) -> str:
    if v is None:
        return "∞"
    if v.denominator == 1:
        return str(v.numerator)
    return f"{v.numerator}/{v.denominator}"


def display_outcome(val: Any) -> Optional[str]:
    """Render any of the 6 rich outcome cases defined here (or None if not an outcome)."""
    if isinstance(val, ExactValue):
        base = display_term(val.term)
        if val.units:
            base = f"{base} {val.units}"
        if val.quals:
            base = f"{base} [{'; '.join(val.quals)}]"
        return base
    if isinstance(val, ConstrainedSet):
        parts = [c.display() for c in val.constraints]
        if val.bounds is not None:
            lo, hi = val.bounds
            lo_s = "-∞" if lo is None else _fmt_frac_opt(lo)
            hi_s = _fmt_frac_opt(hi)
            parts.append(f"bounds=[{lo_s}, {hi_s}]")
        return f"ConstrainedSet({val.target}: {'; '.join(parts)})"
    if isinstance(val, ConditionalBranch):
        rendered = [f"if {prop} => {display_term(out)}" for prop, out in val.branches]
        return "ConditionalBranch(" + " | ".join(rendered) + ")"
    if isinstance(val, EntailedConsequence):
        via = f" via [{', '.join(val.via_entries)}]" if val.via_entries else ""
        return f"Entailed({val.proposition}{via})"
    if isinstance(val, Distribution):
        return f"Distribution({val.law} on {val.support})"
    if isinstance(val, Contradiction):
        return f"Contradiction[{val.kind}]: {val.detail}"
    return None


def serialize_outcome(val: Any) -> Optional[dict[str, Any]]:
    """Serialize any of the 6 rich outcome cases into stable JSON-safe dicts."""
    if isinstance(val, ExactValue):
        return {
            "$exact": serialize_term(val.term),
            "units": val.units,
            "quals": list(val.quals),
        }
    if isinstance(val, ConstrainedSet):
        bounds_json = None
        if val.bounds is not None:
            lo, hi = val.bounds
            bounds_json = [
                [lo.numerator, lo.denominator] if lo is not None else None,
                [hi.numerator, hi.denominator] if hi is not None else None,
            ]
        return {
            "$constrained_set": val.target,
            "constraints": [c.to_dict() for c in val.constraints],
            "bounds": bounds_json,
            "cost_curve": val.cost_curve,
        }
    if isinstance(val, ConditionalBranch):
        return {
            "$conditional_branch": [
                {"proposition": prop, "outcome": serialize_term(out)}
                for prop, out in val.branches
            ]
        }
    if isinstance(val, EntailedConsequence):
        return {
            "$entailed": val.proposition,
            "witness_steps": list(val.witness_steps),
            "via_entries": list(val.via_entries),
        }
    if isinstance(val, Distribution):
        return {
            "$distribution": val.law,
            "support": val.support,
            "parameters": [list(p) for p in val.parameters],
        }
    if isinstance(val, Contradiction):
        return {
            "$contradiction": val.kind,
            "conflict_steps": list(val.conflict_steps),
            "detail": val.detail,
        }
    return None


def deserialize_outcome(data: dict[str, Any], deserialize_term_fn: Any) -> Optional[Any]:
    """Reconstruct any of the 6 rich outcome cases for Option-A ReplayHandler."""
    if "$exact" in data:
        return ExactValue(
            term=deserialize_term_fn(data["$exact"]),
            units=data.get("units"),
            quals=tuple(data.get("quals", ())),
        )
    if "$constrained_set" in data:
        bounds = None
        if data.get("bounds") is not None:
            b0, b1 = data["bounds"]
            bounds = (
                Fraction(b0[0], b0[1]) if b0 is not None else None,
                Fraction(b1[0], b1[1]) if b1 is not None else None,
            )
        return ConstrainedSet(
            target=data["$constrained_set"],
            constraints=tuple(Constraint.from_dict(c) for c in data.get("constraints", ())),
            bounds=bounds,
            cost_curve=data.get("cost_curve"),
        )
    if "$conditional_branch" in data:
        return ConditionalBranch(
            branches=tuple(
                (item["proposition"], deserialize_term_fn(item["outcome"]))
                for item in data["$conditional_branch"]
            )
        )
    if "$entailed" in data:
        return EntailedConsequence(
            proposition=data["$entailed"],
            witness_steps=tuple(data.get("witness_steps", ())),
            via_entries=tuple(data.get("via_entries", ())),
        )
    if "$distribution" in data:
        return Distribution(
            support=data["support"],
            law=data["$distribution"],
            parameters=tuple((p[0], p[1]) for p in data.get("parameters", ())),
        )
    if "$contradiction" in data:
        return Contradiction(
            kind=data["$contradiction"],
            conflict_steps=tuple(data.get("conflict_steps", ())),
            detail=data.get("detail", ""),
        )
    return None
