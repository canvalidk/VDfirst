"""Runtime values in weak head normal form, and the cells that hold their parts.

A *cell* is either a value that is known or a ``Thunk``: a closed expression
with a label. Opening a cell evaluates it to its outermost form only and keeps
the result, so it is evaluated at most once. Lists, tagged values and objects
hold their parts in cells, so seeing the outermost form of one opens none of
its parts. See ``specs/2026-12-22-objects-by-need.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Callable, Mapping, Optional, Sequence, Union


# Stands for the sign □ in a template when it is part of the text, not a hole.
BOX = "\ue000"
# A printed list is opened to its end. One that has not ended by here is given up on.
LONGEST_PRINTED = 1000
# The most parts a printed value may have in all, lists inside lists counted.
MOST_PRINTED = 100_000
# The most objects that one may be made over, each inside the one before.
MOST_BASES = 1000
# The most characters an expression may come to with its arguments written out.
LONGEST_TEXT = 10_000_000


class TooDeep(RuntimeError):
    """More entries inside one another, members to print, or text, than the evaluator allows.

    Not a loop: a loop is a value that needs itself, and is found as one. The
    value may exist, so nothing is recorded or kept as if it were known.
    """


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
    """Tagged structured value (e.g. A:spring:s1). What the tag wraps is a cell."""

    tag: str
    value: "Cell"


@dataclass(frozen=True)
class TermList:
    """A list in weak head normal form: empty, or a first member and the rest.

    ``items`` are the cells of the members known to be there. ``rest`` is the
    closed remainder of a list built with ``[h|t]``, or None when ``items`` is
    the whole list. A list with a ``rest`` has at least one item, so whether a
    list is empty is known without opening anything in it.
    """

    items: tuple["Cell", ...] = ()
    rest: Optional["Thunk"] = None

    @property
    def is_empty(self) -> bool:
        return len(self.items) == 0

    def uncons(self) -> tuple["Cell", "Cell"]:
        """The cells of the first member and of the rest. Opens neither."""
        if not self.items:
            raise ValueError("an empty list has no first member")
        if len(self.items) == 1 and self.rest is not None:
            return self.items[0], self.rest
        return self.items[0], TermList(self.items[1:], self.rest)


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


@dataclass(frozen=True)
class Waiting:
    """A halt: ``place`` has not been answered, or no entry chosen there, yet.

    When the value would be the wording at ``place`` itself, ``text`` is how
    that wording reads now. It can be shown, and its form is not known.
    """

    place: str
    text: Optional[str] = None


class Thunk:
    """A closed expression (unforced -> evaluating -> forced).

    Keeps its value and the step that produced it. ``label`` is how the closed
    expression reads and never changes. ``on_open`` is told each time the cell
    is opened, also when its value was already known, so that the step doing
    the opening records it. ``part_of`` is ``(object place, slot name)`` for a
    slot or name of an object. ``given`` marks a cell that was made with its
    value, and ``plain`` one whose expression is a literal: nothing is closed
    about either. ``by_form`` marks one that was opened because the form of a
    demand had to be known. ``no_object`` marks the slot of an object that could
    not be had, so that it is not known whether there is such a slot. ``among``
    are the cells being evaluated now, the outermost first. ``values_from`` are
    the steps that made the values written out in the label.
    """

    @classmethod
    def known(
        cls,
        label: str,
        value: "Term",
        origin: Optional[str],
        on_open: Optional[Callable[["Thunk"], None]] = None,
    ) -> "Thunk":
        cell = cls(label, lambda: (value, origin), on_open=on_open, values_from=(origin,) if origin else ())
        cell.state, cell.value, cell.origin_step = "forced", value, origin
        cell._compute, cell.given = None, True
        return cell

    def seen_by_form(self) -> "Thunk":
        """This opened cell, as handed to an entry whose choice needed it opened."""
        assert self.value is not None
        cell = Thunk.known(self.label, self.value, self.origin_step, self.on_open)
        cell.given, cell.by_form, cell.part_of = False, True, self.part_of
        cell.values_from = self.values_from
        return cell

    @property
    def is_text(self) -> bool:
        """Whether the closed expression is plain text or a value, with nothing to open."""
        return self.given or self.plain

    @property
    def all_text(self) -> bool:
        """Whether nothing inside it is closed either, as a member of a list may be."""
        def closed(cell: "Cell") -> bool:
            if isinstance(cell, Thunk):
                return not cell.all_text
            if isinstance(cell, Tagged):
                return closed(cell.value)
            if isinstance(cell, RecordValue):
                return closed(cell.name)
            return isinstance(cell, TermList) and (cell.rest is not None or any(map(closed, cell.items)))

        return self.literal or (self.given and self.value is not None and not closed(self.value))

    def __init__(
        self,
        label: str,
        compute: Callable[[], tuple["Term", Optional[str]]],
        *,
        on_open: Optional[Callable[["Thunk"], None]] = None,
        part_of: Optional[tuple[str, str]] = None,
        plain: bool = False,
        literal: bool = False,
        among: Optional[list["Thunk"]] = None,
        values_from: tuple[str, ...] = (),
    ) -> None:
        self.label = label
        self.on_open = on_open
        self.part_of = part_of
        self.given = False
        self.plain = plain
        self.literal = literal  # plain, and so is everything inside it
        self.by_form = False
        self.no_object = False
        self.values_from = values_from
        self.among: list[Thunk] = among if among is not None else []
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
            self._opened()
            return self.value, self.origin_step, True
        if self.state == "evaluating":
            ring = self.among[self.among.index(self):]
            return _loop(*(cell.label for cell in ring)), self.origin_step, False
        self.state = "evaluating"
        self.among.append(self)
        try:
            assert self._compute is not None
            val, step_id = self._compute()
            self.value = val
            self.origin_step = step_id
            self.state = "forced"
            self._compute = None
            self._opened()
            return val, step_id, False
        except BaseException:
            self.state = "unforced"
            raise
        finally:
            self.among.pop()

    def _opened(self) -> None:
        if self.on_open is not None:
            self.on_open(self)


@dataclass(eq=False)
class RecordValue:
    """An object in weak head normal form: its kind is known, its parts closed.

    - ``ctor`` is its kind (e.g. ``MaterialObject``).
    - ``name`` is the cell of its name.
    - ``fields`` are the cells of its own slots.
    - ``base`` is the cell of the object of the more general kind it was made
      over, or None. ``base_fields`` are the slots that kind declares.
    - ``kinds`` are the kinds the declarations say it is, its own first. Whether
      an object is of one of these is known without opening ``base``.
    - ``base_given`` says ``base`` was supplied, so it may be of a kind the
      declarations do not tell.
    - ``admission_step`` is the place where it was opened.
    """

    ctor: str
    name: "Cell"
    fields: dict[str, Thunk]
    admission_step: str
    base: Optional[Thunk] = None
    kinds: tuple[str, ...] = ()
    base_fields: tuple[str, ...] = ()
    base_given: bool = False
    entailed_fields: tuple[str, ...] = ()
    _field_order: tuple[str, ...] = field(default=(), repr=False)
    _self_box: list["RecordValue"] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        if not self._field_order:
            self._field_order = tuple(self.fields.keys())
        if not self.kinds:
            self.kinds = (self.ctor,)
        if not self._self_box:
            self._self_box.append(self)

    @property
    def called(self) -> str:
        """How the name reads whatever has been opened: its label."""
        return self.name.label if isinstance(self.name, Thunk) else display_term(self.name)

    @property
    def obj_id(self) -> str:
        """How the name reads: the name itself once known, else its closed label."""
        return show_cell(self.name)

    def is_a(self, kind: str) -> tuple[Union[bool, "Term"], tuple["RecordValue", ...]]:
        """Whether this object is of ``kind``, and the objects that had to be asked.

        Answered from the declarations when they say so. Only a supplied
        ``base`` can make it something they do not, and then it is opened. If
        that cannot be had, or not yet, it is not known: the halt says why.
        """
        asked = [self]
        while kind not in asked[-1].kinds:
            base = asked[-1].base
            if base is None or not asked[-1].base_given:
                return False, tuple(asked)
            value = base.force()[0]
            if not isinstance(value, RecordValue):
                return value, tuple(asked)
            if value._made_over(asked):
                return value._ring(asked), tuple(asked)
            asked.append(value)
        return True, tuple(asked)

    def _made_over(self, others: Sequence["RecordValue"]) -> bool:
        """Whether this object is one of ``others``, each made over the next.

        Told by the place: an object with some slots given anew is the same one.
        """
        if len(others) > MOST_BASES:
            raise TooDeep(f"{others[0].ctor}({others[0].called}) is made over more than {MOST_BASES} others")
        return any(self.admission_step == other.admission_step for other in others)

    def _ring(self, others: Sequence["RecordValue"]) -> OpenDemand:
        """The loop of ``others`` from this object round to itself."""
        first = next(i for i, other in enumerate(others) if other.admission_step == self.admission_step)
        return _loop(*(other.base.label for other in others[first:] if other.base is not None))

    def all_admission_steps(self) -> tuple[str, ...]:
        return (self.admission_step,)

    def lookup_field(self, field_name: str) -> tuple[Optional[Thunk], tuple["RecordValue", ...]]:
        """The slot's cell, or None, and the objects opened to look for it.

        Opens the more general object only when the slot belongs to it. The
        slot itself stays closed. If that object cannot be had, the cell holds
        the halt that says why and is marked ``no_object``.
        """
        def not_known(halt: "Term", origin: Optional[str]) -> Thunk:
            cell = Thunk.known(field_name, halt, origin)
            cell.no_object = True
            return cell

        asked = [self]
        while field_name not in asked[-1].fields:
            here = asked[-1]
            if here.base is None or not (here.base_given or field_name in here.base_fields):
                return None, tuple(asked)
            value, origin, _ = here.base.force()
            if not isinstance(value, RecordValue):
                if isinstance(value, Waiting):
                    # The slot waits for it, and does not read as it does.
                    value = Waiting(value.place)
                return not_known(value, origin), tuple(asked)
            if value._made_over(asked):
                return not_known(value._ring(asked), None), tuple(asked)
            asked.append(value)
        return asked[-1].fields[field_name], tuple(asked)

    def all_field_names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys([*self.base_fields, *self._field_order]))

    def field_summary(self) -> dict[str, dict[str, Any]]:
        """How each slot stands. Opens nothing."""
        layers, inside = [self], set()
        while (base := layers[-1].base) is not None and isinstance(base.value, RecordValue):
            if base in inside:
                break
            inside.add(base)
            layers.append(base.value)
        summary: dict[str, dict[str, Any]] = {}
        for layer in layers:
            summary.update({name: {"state": "unforced"} for name in layer.base_fields if name not in summary})
        for layer in reversed(layers):
            for name in layer._field_order:
                thunk = layer.fields[name]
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
    Waiting,
]
Cell = Union[Term, Thunk]


def open_cell(cell: Cell) -> Term:
    """The value of a cell, to its outermost form."""
    return cell.force()[0] if isinstance(cell, Thunk) else cell


def _loop(*labels: str) -> OpenDemand:
    """The loop round ``labels``, named the same wherever it was come upon."""
    ring = [label for i, label in enumerate(labels) if label != labels[i - 1]] or [labels[0]]
    first = min(range(len(ring)), key=lambda i: ring[i:] + ring[:i])
    path = (*ring[first:], *ring[:first])
    return OpenDemand(residual=path[0], open_holes=(path[0],), reason="cycle", cycle_path=path)


def unknown_form(term: Term) -> OpenDemand:
    """The halt for something no entry defines, where its form has to be known."""
    shown = read_term(term)
    return OpenDemand(residual=shown, open_holes=(shown,), reason="unknown_form")


Inside = frozenset  # the cells being shown on the way down to a value


def show_cell(cell: Cell, inside: Inside = frozenset()) -> str:
    """How a cell reads: its value once known, else its label. Opens nothing.

    A cell shown inside its own value reads as its label.
    """
    if not isinstance(cell, Thunk):
        return display_term(cell, inside)
    if cell.state == "forced" and cell.value is not None and cell not in inside:
        return display_term(cell.value, inside | {cell})
    return cell.label


def read_term(term: Term) -> str:
    """How a value reads with its closed parts by their labels.

    Unlike ``display_term`` this never depends on what has been opened since,
    so it can name things: the same value always reads the same.
    """
    def read(cell: Cell) -> str:
        if not isinstance(cell, Thunk):
            return read_term(cell)
        return read_term(cell.value) if cell.given and cell.value is not None else cell.label

    if isinstance(term, Tagged):
        return f"{term.tag}:{read(term.value)}"
    if isinstance(term, TermList):
        rest = f"|{read(term.rest)}" if term.rest is not None else ""
        return "[" + ",".join(read(item) for item in term.items) + rest + "]"
    if isinstance(term, RecordValue):
        return f"{term.ctor}({term.called})"
    return display_term(term)


def whole(term: Term, inside: Inside = frozenset(), printed: Optional[list[None]] = None) -> Term:
    """Open everything a printed value would show, and give the value without cells.

    For a reader who needs the whole of it, such as arithmetic or a printed
    answer. Matching never uses this. A halt found inside is given back
    instead. An object is given back itself, with its name opened. A value
    that is part of itself has no whole: that is a loop. ``printed`` counts the
    parts so far.
    """
    printed = [] if printed is None else printed

    def part(cell: Cell) -> Term:
        printed.append(None)
        if len(printed) > MOST_PRINTED:
            raise TooDeep(f"a value to be printed has more than {MOST_PRINTED} parts")
        if isinstance(cell, Thunk) and cell in inside:
            return _loop(cell.label)
        return whole(open_cell(cell), inside | {cell} if isinstance(cell, Thunk) else inside, printed)

    if isinstance(term, Tagged):
        inner = part(term.value)
        return inner if is_halt(inner) else Tagged(term.tag, inner)
    if isinstance(term, TermList):
        items: list[Term] = []
        while True:
            for cell in term.items:
                value = part(cell)
                if is_halt(value):
                    return value
                items.append(value)
            if term.rest is None:
                return TermList(tuple(items))
            if len(items) > LONGEST_PRINTED:
                raise TooDeep(f"a list to be printed has more than {LONGEST_PRINTED} members")
            label = term.rest.label
            if term.rest in inside:
                return _loop(label)
            inside |= {term.rest}
            following = open_cell(term.rest)
            if is_halt(following):
                return following
            if not isinstance(following, TermList):
                return OpenDemand(residual=label, open_holes=(label,), reason="not_a_list")
            term = following
    if isinstance(term, RecordValue):
        name = part(term.name)
        return name if is_halt(name) else term
    return term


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
    return (
        isinstance(term, (DomainInapplicable, OpenDemand, Waiting))
        or type(term).__name__ == "Contradiction"
    )


def display_term(term: Term, inside: Inside = frozenset()) -> str:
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
        return f"{term.tag}:{show_cell(term.value, inside)}"
    if isinstance(term, TermList):
        shown = [show_cell(item, inside) for item in term.items]
        rest = term.rest
        while rest is not None and rest not in inside and isinstance(rest.value, TermList):
            inside |= {rest}
            shown += [show_cell(item, inside) for item in rest.value.items]
            rest = rest.value.rest
        return "[" + ",".join(shown) + (f"|{show_cell(rest, inside)}" if rest is not None else "") + "]"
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
        return out.replace(BOX, "□")
    if isinstance(term, RecordValue):
        return f"{term.ctor}({show_cell(term.name, inside)})"
    if isinstance(term, DomainInapplicable):
        return f"N/A ({term.reason})"
    if isinstance(term, OpenDemand):
        if term.reason == "cycle":
            return f"<<loop: {' -> '.join(term.cycle_path)}>>"
        return f"<open:{term.reason}: {term.residual}>"
    if isinstance(term, Waiting):
        return f"<waiting: {term.place}>" if term.text is None else term.text
    from .outcomes import display_outcome

    rendered = display_outcome(term)
    if rendered is not None:
        return rendered
    raise TypeError(f"Unsupported term: {term!r}")


def _serialize_cell(cell: Cell, inside: Inside) -> Any:
    if not isinstance(cell, Thunk):
        return serialize_term(cell, inside)
    if cell.state == "forced" and cell.value is not None and cell not in inside:
        return serialize_term(cell.value, inside | {cell})
    return {"$closed": cell.label}


def serialize_term(term: Term, inside: Inside = frozenset()) -> Any:
    """Stable JSON-compatible encoding of a runtime Term (never forces thunks)."""
    if isinstance(term, Scalar):
        val = term.value
        if isinstance(val, Fraction):
            return {"$rat": [val.numerator, val.denominator]}
        return val
    if isinstance(term, Atom):
        return {"$atom": term.name}
    if isinstance(term, Tagged):
        return {"$tag": term.tag, "value": _serialize_cell(term.value, inside)}
    if isinstance(term, TermList):
        listed: dict[str, Any] = {"$list": [_serialize_cell(item, inside) for item in term.items]}
        if term.rest is not None:
            listed["rest"] = _serialize_cell(term.rest, inside)
        return listed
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
            "id": show_cell(term.name, inside),
            "admission_step": term.admission_step,
            "base": _serialize_cell(term.base, inside) if term.base is not None else None,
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
    if isinstance(term, Waiting):
        return {"$waiting": term.place, **({} if term.text is None else {"text": term.text})}
    from .outcomes import serialize_outcome

    ser = serialize_outcome(term)
    if ser is not None:
        return ser
    raise TypeError(f"Cannot serialize term: {term!r}")
