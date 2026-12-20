"""Immutable runtime values, lazy call-by-need Thunks, and first-class lazy Records.

In Prototype v2, objects are first-class Haskell-style lazy RecordValues produced
by smart-constructor admission entries. Projecting any field or matching a record
constructor forces the target to Weak Head Normal Form (WHNF), making the object's
admission step a computationally irreducible node in the trace's provenance cone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Callable, Mapping, Optional, Union


ScalarData = Union[bool, int, Fraction, float, str]


@dataclass(frozen=True)
class Scalar:
    """Primitive scalar value. Exact integers and Fractions stay exact."""

    value: ScalarData

    def __post_init__(self) -> None:
        if isinstance(self.value, Fraction) and self.value.denominator == 1:
            object.__setattr__(self, "value", int(self.value.numerator))


@dataclass(frozen=True)
class Atom:
    """Nominal symbol or user-supplied entity identifier (e.g. A, s1, Earth)."""

    name: str


@dataclass(frozen=True)
class Tagged:
    """Tagged structured value (e.g. A:spring:s1)."""

    tag: str
    value: "Term"


@dataclass(frozen=True)
class TermList:
    """Immutable list value supporting [] and [h|t] pattern matching."""

    items: tuple["Term", ...] = ()

    @property
    def is_empty(self) -> bool:
        return len(self.items) == 0


@dataclass(frozen=True)
class SymRef:
    """Unresolved symbolic attribute or unknown (e.g. B.acceleration, T)."""

    name: str
    step_id: Optional[str] = None


@dataclass(frozen=True)
class SymOp:
    """Symbolic residual expression retained when operands are unresolved."""

    template: str
    args: tuple["Term", ...]


@dataclass(frozen=True)
class DomainInapplicable:
    """First-class N/A: a headword/projection was demanded outside its record domain."""

    headword: str
    args: tuple[str, ...]
    expected_ctor: str
    actual_ctor: str
    reason: str


@dataclass(frozen=True)
class OpenDemand:
    """First-class non-terminal halt: cycle (<<loop>>), unresolved condition, or missing entry."""

    residual: str
    open_holes: tuple[str, ...] = ()
    reason: str = "open"
    cycle_path: tuple[str, ...] = ()


class Thunk:
    """Mutable call-by-need suspension cell (unforced -> evaluating -> forced).

    Memoizes its forced Term and the trace step address that produced it so
    sharing works cleanly without re-evaluating or losing provenance.
    """

    def __init__(
        self,
        label: str,
        compute: Callable[[], tuple["Term", Optional[str]]],
    ) -> None:
        self.label = label
        self._compute: Optional[Callable[[], tuple[Term, Optional[str]]]] = compute
        self.state: str = "unforced"  # "unforced" | "evaluating" | "forced"
        self.value: Optional[Term] = None
        self.origin_step: Optional[str] = None

    def force(self) -> tuple["Term", Optional[str], bool]:
        """Force this thunk to WHNF.

        Returns ``(term, origin_step, was_cached)``.
        If already being evaluated on the active call stack, returns an
        ``OpenDemand(reason="cycle")`` instead of recursing infinitely.
        """
        if self.state == "forced":
            assert self.value is not None
            return self.value, self.origin_step, True
        if self.state == "evaluating":
            return (
                OpenDemand(
                    residual=self.label,
                    open_holes=(self.label,),
                    reason="cycle",
                    cycle_path=(self.label,),
                ),
                self.origin_step,
                False,
            )
        self.state = "evaluating"
        try:
            assert self._compute is not None
            val, step_id = self._compute()
            self.value = val
            self.origin_step = step_id
            self.state = "forced"
            self._compute = None
            return val, step_id, False
        except Exception:
            self.state = "unforced"
            raise


@dataclass
class RecordValue:
    """First-class Haskell-style lazy record produced by an admission constructor.

    - ``ctor`` names the admitted kind constructor (e.g. ``MaterialObject``).
    - ``obj_id`` is the user-supplied nominal identity (e.g. ``"A"``).
    - ``fields`` holds lazy ``Thunk`` slots; forcing the record to WHNF allocates
      these slots without forcing their values.
    - ``admission_step`` is the runtime step address that produced this record;
      every field projection or constructor match depends on it irreducibly.
    - ``base`` supports append-only layered composition (e.g. MaterialObject
      extending PointParticle) without modifying earlier record declarations.
    """

    ctor: str
    obj_id: str
    fields: dict[str, Thunk]
    admission_step: str
    base: Optional["RecordValue"] = None
    entailed_fields: tuple[str, ...] = ()
    _field_order: tuple[str, ...] = field(default=(), repr=False)
    _self_box: list["RecordValue"] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        if not self._field_order:
            self._field_order = tuple(self.fields.keys())
        if not self._self_box:
            self._self_box.append(self)

    def retarget_self(self, outer: "RecordValue") -> None:
        """Bind open-recursion self on this auto-built base chain to ``outer``."""
        self._self_box[0] = outer
        if self.base is not None:
            self.base.retarget_self(outer)

    def has_ctor(self, name: str) -> bool:
        if self.ctor == name:
            return True
        return self.base.has_ctor(name) if self.base is not None else False

    def find_ctor(self, name: str) -> Optional["RecordValue"]:
        if self.ctor == name:
            return self
        return self.base.find_ctor(name) if self.base is not None else None

    def all_admission_steps(self) -> tuple[str, ...]:
        steps = [self.admission_step]
        cur = self.base
        while cur is not None:
            if cur.admission_step not in steps:
                steps.append(cur.admission_step)
            cur = cur.base
        return tuple(steps)

    def lookup_field(self, field_name: str) -> Optional[tuple[Thunk, tuple[str, ...]]]:
        """Locate ``field_name`` on this record or its layered base.

        Returns ``(thunk, traversed_admission_steps)`` so any projection carries
        the exact constructor admissions required to reach the field.
        """
        steps: list[str] = []
        cur: Optional[RecordValue] = self
        while cur is not None:
            steps.append(cur.admission_step)
            if field_name in cur.fields:
                return cur.fields[field_name], tuple(steps)
            cur = cur.base
        return None

    def all_field_names(self) -> tuple[str, ...]:
        names: list[str] = []
        if self.base is not None:
            for name in self.base.all_field_names():
                if name not in names:
                    names.append(name)
        for name in self._field_order:
            if name not in names:
                names.append(name)
        return tuple(names)

    def field_summary(self) -> dict[str, dict[str, Any]]:
        """Inspect field states without forcing any unforced sibling thunks."""
        summary: dict[str, dict[str, Any]] = {}
        if self.base is not None:
            summary.update(self.base.field_summary())
        for name in self._field_order:
            thunk = self.fields[name]
            entry: dict[str, Any] = {"state": thunk.state}
            if thunk.state == "forced" and thunk.value is not None:
                entry["value"] = display_term(thunk.value)
                entry["step"] = thunk.origin_step
            summary[name] = entry
        return summary


Term = Union[
    Scalar,
    Atom,
    Tagged,
    TermList,
    SymRef,
    SymOp,
    RecordValue,
    DomainInapplicable,
    OpenDemand,
]


INFIX_DISPLAY: Mapping[str, str] = {
    "□ equals □": "=",
    "□ does not equal □": "≠",
    "□ is less than □": "<",
    "□ is at most □": "≤",
    "□ is greater than □": ">",
    "□ is at least □": "≥",
    "□ plus □": "+",
    "□ minus □": "−",
    "□ times □": "×",
    "□ divided by □": "/",
}


def is_symbolic(term: Term) -> bool:
    return isinstance(term, (SymRef, SymOp))


def is_halt(term: Term) -> bool:
    return isinstance(term, (DomainInapplicable, OpenDemand)) or type(term).__name__ == "Contradiction"


def display_term(term: Term) -> str:
    """Human-readable rendering of any runtime Term without forcing thunks."""
    if isinstance(term, Scalar):
        val = term.value
        if isinstance(val, bool):
            return "true" if val else "false"
        if isinstance(val, Fraction):
            return f"{val.numerator}/{val.denominator}"
        return str(val)
    if isinstance(term, Atom):
        return term.name
    if isinstance(term, Tagged):
        return f"{term.tag}:{display_term(term.value)}"
    if isinstance(term, TermList):
        return "[" + ",".join(display_term(item) for item in term.items) + "]"
    if isinstance(term, SymRef):
        return term.name
    if isinstance(term, SymOp):
        if term.template in INFIX_DISPLAY and len(term.args) == 2:
            def fmt_arg(arg: Term) -> str:
                text = display_term(arg)
                return f"({text})" if isinstance(arg, SymOp) else text

            return f"{fmt_arg(term.args[0])} {INFIX_DISPLAY[term.template]} {fmt_arg(term.args[1])}"
        parts = term.template.split("□")
        out = parts[0]
        for arg, tail in zip(term.args, parts[1:]):
            out += display_term(arg) + tail
        return out
    if isinstance(term, RecordValue):
        return f"{term.ctor}({term.obj_id})"
    if isinstance(term, DomainInapplicable):
        return f"N/A ({term.reason})"
    if isinstance(term, OpenDemand):
        if term.reason == "cycle":
            return f"<<loop: {' -> '.join(term.cycle_path)}>>"
        return f"<open:{term.reason}: {term.residual}>"
    from .outcomes import display_outcome

    rendered = display_outcome(term)
    if rendered is not None:
        return rendered
    raise TypeError(f"Unsupported term: {term!r}")


def serialize_term(term: Term) -> Any:
    """Stable JSON-compatible encoding of a runtime Term (never forces thunks)."""
    if isinstance(term, Scalar):
        val = term.value
        if isinstance(val, Fraction):
            return {"$rat": [val.numerator, val.denominator]}
        return val
    if isinstance(term, Atom):
        return {"$atom": term.name}
    if isinstance(term, Tagged):
        return {"$tag": term.tag, "value": serialize_term(term.value)}
    if isinstance(term, TermList):
        return {"$list": [serialize_term(item) for item in term.items]}
    if isinstance(term, SymRef):
        out: dict[str, Any] = {"$ref": term.name}
        if term.step_id is not None:
            out["step"] = term.step_id
        return out
    if isinstance(term, SymOp):
        return {"$op": term.template, "args": [serialize_term(a) for a in term.args]}
    if isinstance(term, RecordValue):
        return {
            "$record": term.ctor,
            "id": term.obj_id,
            "admission_step": term.admission_step,
            "base": serialize_term(term.base) if term.base is not None else None,
            "fields": term.field_summary(),
        }
    if isinstance(term, DomainInapplicable):
        return {
            "$na": True,
            "headword": term.headword,
            "args": list(term.args),
            "expected_ctor": term.expected_ctor,
            "actual_ctor": term.actual_ctor,
            "reason": term.reason,
        }
    if isinstance(term, OpenDemand):
        return {
            "$open": term.reason,
            "residual": term.residual,
            "open_holes": list(term.open_holes),
            "cycle_path": list(term.cycle_path),
        }
    from .outcomes import serialize_outcome

    ser = serialize_outcome(term)
    if ser is not None:
        return ser
    raise TypeError(f"Cannot serialize term: {term!r}")
