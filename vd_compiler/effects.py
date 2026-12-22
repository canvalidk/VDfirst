"""Algebraic effect handlers for Prototype v2: AutoHandler, PresentHandler, ReplayHandler.

Every handler implements just two hooks:
1. ``pick(...)`` — chooses which matching entry answers a call when >1 entries fit.
2. ``reduce(...)`` — receives a residual template and *lazy* hole callables so the
   reader controls which operands are forced, returning ``ReduceResult``.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import re
from types import MappingProxyType
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence, Union

from .ir import CompiledEntry
from .record import DerivationRecord, EffectTag
from .terms import (
    BOX,
    Atom,
    DomainInapplicable,
    OpenDemand,
    RecordValue,
    Scalar,
    SymOp,
    SymRef,
    Tagged,
    Term,
    TermList,
    Thunk,
    display_term,
    is_halt,
    is_symbolic,
    read_term,
    whole,
)


class ReplayMismatchError(RuntimeError):
    """Raised when Option-A replay deviates from the recorded Option-B trace."""


@dataclass(frozen=True)
class ReduceResult:
    """Outcome returned by an EffectHandler's ``reduce`` hook."""

    value: Term
    stimulus: str
    effect: EffectTag
    forced_holes: tuple[int, ...] = ()
    reply_text: Optional[str] = None
    branch_chosen: Optional[str] = None  # "then" | "else" when a conditional branch was picked


class EffectHandler(Protocol):
    name: str

    def pick(
        self,
        address: str,
        stem: str,
        all_clauses: tuple[CompiledEntry, ...],
        matching_clauses: tuple[CompiledEntry, ...],
    ) -> tuple[CompiledEntry, EffectTag]:
        ...

    def reduce(
        self,
        address: str,
        template: str,
        hole_thunks: Sequence[Callable[[], Term]],
        hole_spellings: Sequence[str],
        *,
        is_wall: bool,
        entry_id: str,
    ) -> ReduceResult:
        ...


def render_template(
    template: str,
    filled: Mapping[int, str],
    *,
    braced: bool = False,
) -> str:
    """Substitute filled hole strings into ``template``; unfilled holes remain ``□``."""
    parts = template.split("□")
    out = [parts[0]]
    for idx, tail in enumerate(parts[1:]):
        if idx in filled:
            piece = f"{{{filled[idx]}}}" if braced else filled[idx]
            out.append(piece)
        else:
            out.append("□")
        out.append(tail)
    return "".join(out).replace(BOX, "□")


def _to_exact_number(term: Term) -> Optional[Union[int, Fraction, float]]:
    from .outcomes import ExactValue

    if isinstance(term, ExactValue):
        term = term.term
    if isinstance(term, Scalar) and not isinstance(term.value, bool):
        if isinstance(term.value, (int, Fraction, float)):
            return term.value
    return None


def _parse_numeric_wording(text: str) -> Optional[Scalar]:
    s = text.strip()
    if re.fullmatch(r"-?\d+", s):
        return Scalar(int(s))
    if re.fullmatch(r"-?\d+/\d+", s):
        num, den = s.split("/")
        if int(den) != 0:
            return Scalar(Fraction(int(num), int(den)))
    if re.fullmatch(r"-?\d+\.\d+", s):
        return Scalar(Fraction(s))
    if s == "true":
        return Scalar(True)
    if s == "false":
        return Scalar(False)
    return None


def _eval_binary(template: str, left: Term, right: Term) -> Term:
    if is_halt(left):
        return left
    if is_halt(right):
        return right
    if is_symbolic(left) or is_symbolic(right):
        return SymOp(template, (left, right))

    a = _to_exact_number(left)
    b = _to_exact_number(right)
    if template == "□ equals □":
        if a is not None and b is not None:
            return Scalar(a == b)
        return Scalar(left == right)
    if template == "□ does not equal □":
        if a is not None and b is not None:
            return Scalar(a != b)
        return Scalar(left != right)

    if a is None or b is None:
        return SymOp(template, (left, right))

    if template == "□ plus □":
        return Scalar(a + b)
    if template == "□ minus □":
        return Scalar(a - b)
    if template == "□ times □":
        return Scalar(a * b)
    if template == "□ divided by □":
        if b == 0:
            return OpenDemand(
                residual=f"{display_term(left)} divided by 0",
                reason="division_by_zero",
            )
        if isinstance(a, (int, Fraction)) and isinstance(b, (int, Fraction)):
            return Scalar(Fraction(a, b))
        return Scalar(a / b)
    if template == "□ is less than □":
        return Scalar(a < b)
    if template == "□ is at most □":
        return Scalar(a <= b)
    if template == "□ is greater than □":
        return Scalar(a > b)
    if template == "□ is at least □":
        return Scalar(a >= b)
    raise ValueError(f"Unsupported binary template: {template!r}")


_BINARY_TEMPLATES = frozenset({
    "□ plus □",
    "□ minus □",
    "□ times □",
    "□ divided by □",
    "□ equals □",
    "□ does not equal □",
    "□ is less than □",
    "□ is at most □",
    "□ is greater than □",
    "□ is at least □",
})


class AutoHandler:
    """Automatic admitted-reader handler supporting exact arithmetic, symbolic propagation,
    policy picks, scripted/callback wall answers, and custom residue extensions.
    """

    name = "auto"

    def __init__(
        self,
        *,
        choices: Optional[Mapping[str, str]] = None,
        wall_answers: Optional[Mapping[str, Any]] = None,
        wall_effects: Optional[Mapping[str, EffectTag]] = None,
        ask_wall: Optional[Callable[[str, str], Any]] = None,
        custom_residues: Optional[Mapping[str, Callable[[Sequence[Term]], Term]]] = None,
        pick_callback: Optional[Callable[[str, tuple[CompiledEntry, ...]], str]] = None,
        witness_registry: Optional[Any] = None,
        on_missing_sheet: Optional[Callable[[str, str], Optional[str]]] = None,
        derived_store: Optional[Any] = None,
        oracle_registry: Optional[Any] = None,
        fork_symbolic_branches: bool = False,
    ) -> None:
        self.choices = dict(choices or {})
        self.wall_answers = dict(wall_answers or {})
        self.wall_effects = dict(wall_effects or {})
        self.ask_wall = ask_wall
        self.custom_residues = dict(custom_residues or {})
        self.pick_callback = pick_callback
        self.witness_registry = witness_registry
        self.on_missing_sheet = on_missing_sheet
        self.derived_store = derived_store
        self.oracle_registry = oracle_registry
        self.fork_symbolic_branches = fork_symbolic_branches

    def pick(
        self,
        address: str,
        stem: str,
        all_clauses: tuple[CompiledEntry, ...],
        matching_clauses: tuple[CompiledEntry, ...],
    ) -> tuple[CompiledEntry, EffectTag]:
        if len(matching_clauses) == 1:
            return matching_clauses[0], EffectTag(kind="pure")
        # Check address-specific or stem-level policy
        wanted = self.choices.get(address) or self.choices.get(stem)
        if wanted is None and self.pick_callback is not None:
            wanted = self.pick_callback(stem, matching_clauses)
        if wanted is not None:
            for entry in matching_clauses:
                if entry.label == wanted or entry.entry_id == wanted:
                    return entry, EffectTag(kind="pure", detail=f"policy:{wanted}")
            raise ValueError(
                f"Configured choice {wanted!r} does not match any fitting entry for {stem!r}: "
                f"{[f'{e.entry_id}[{e.label}]' for e in matching_clauses]}"
            )
        labels = [f"{e.entry_id}[{e.label}]" for e in matching_clauses]
        raise ValueError(f"Ambiguous headword {stem!r} at {address}: choose from {labels}")

    def reduce(
        self,
        address: str,
        template: str,
        hole_thunks: Sequence[Callable[[], Term]],
        hole_spellings: Sequence[str],
        *,
        is_wall: bool,
        entry_id: str,
    ) -> ReduceResult:
        # 1. Wall entry: force all template holes (e.g. object IDs), then consult wall source.
        if is_wall:
            forced_idx: list[int] = []
            filled: dict[int, str] = {}
            sheets: list[str] = []
            for idx, thunk in enumerate(hole_thunks):
                val = thunk()
                forced_idx.append(idx)
                if is_halt(val):
                    filled[idx] = display_term(val)
                    stim = render_template(template, filled)
                    return ReduceResult(
                        value=val,
                        stimulus=stim,
                        effect=EffectTag(kind="pure"),
                        forced_holes=tuple(forced_idx),
                    )
                if isinstance(val, RecordValue):
                    filled[idx] = val.obj_id
                    if val.obj_id not in sheets:
                        sheets.append(val.obj_id)
                elif isinstance(val, Atom):
                    filled[idx] = val.name
                    if val.name not in sheets:
                        sheets.append(val.name)
                else:
                    filled[idx] = display_term(val)
            stimulus = render_template(template, filled)
            answer, eff = self._answer_wall(stimulus, entry_id, tuple(sheets))
            return ReduceResult(
                value=answer,
                stimulus=stimulus,
                effect=eff,
                forced_holes=tuple(forced_idx),
                reply_text=display_term(answer),
            )

        # 2. Pass-through single hole
        if template == "□" and len(hole_thunks) == 1:
            val = hole_thunks[0]()
            return ReduceResult(
                value=val,
                stimulus=display_term(val),
                effect=EffectTag(kind="pure"),
                forced_holes=(0,),
            )

        # 3. Lazy conditional: force ONLY guard first, then ONLY chosen branch!
        if template == "if □ then □ otherwise □" and len(hole_thunks) == 3:
            cond = hole_thunks[0]()
            stim = render_template(template, {0: display_term(cond)})
            if is_halt(cond):
                return ReduceResult(value=cond, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0,))
            if is_symbolic(cond):
                if self.fork_symbolic_branches:
                    from .outcomes import ConditionalBranch

                    cond_s = display_term(cond)
                    then_val = whole(hole_thunks[1]())
                    else_val = whole(hole_thunks[2]())
                    full_stim = render_template(
                        template,
                        {0: cond_s, 1: display_term(then_val), 2: display_term(else_val)},
                    )
                    return ReduceResult(
                        value=ConditionalBranch(
                            branches=(
                                (cond_s, then_val),
                                (f"not ({cond_s})", else_val),
                            )
                        ),
                        stimulus=full_stim,
                        effect=EffectTag(kind="pure", detail="scoped-symbolic-fork"),
                        forced_holes=(0, 1, 2),
                    )
                return ReduceResult(
                    value=OpenDemand(
                        residual=stim,
                        open_holes=(hole_spellings[1], hole_spellings[2]),
                        reason="unresolved_condition",
                    ),
                    stimulus=stim,
                    effect=EffectTag(kind="pure"),
                    forced_holes=(0,),
                )
            if isinstance(cond, Scalar) and isinstance(cond.value, bool):
                branch_idx = 1 if cond.value else 2
                branch_name = "then" if cond.value else "else"
                val = hole_thunks[branch_idx]()
                return ReduceResult(
                    value=val,
                    stimulus=stim,
                    effect=EffectTag(kind="pure"),
                    forced_holes=(0, branch_idx),
                    branch_chosen=branch_name,
                )
            raise ValueError(f"Condition must evaluate to a boolean, got {display_term(cond)!r}")

        # 4. Zero-hole literal / stock constant
        if len(hole_thunks) == 0:
            template = template.replace(BOX, "□")
            if template.strip() == "the zero vector":
                return ReduceResult(
                    value=Scalar(0),
                    stimulus=template,
                    effect=EffectTag(kind="convention", detail="zero-vector-as-0"),
                )
            num = _parse_numeric_wording(template)
            if num is not None:
                return ReduceResult(value=num, stimulus=template, effect=EffectTag(kind="pure"))
            if template in self.custom_residues:
                val = self.custom_residues[template](())
                return ReduceResult(value=val, stimulus=template, effect=EffectTag(kind="pure"))
            raise ValueError(f"Unrecognised zero-hole residue: {template!r}")

        # 5. Entailment wrapper R("entail □", prop)
        if template == "entail □" and len(hole_thunks) == 1:
            from .outcomes import EntailedConsequence

            val = hole_thunks[0]()
            prop_text = val.obj_id if isinstance(val, RecordValue) else display_term(val)
            stim = render_template(template, {0: prop_text})
            if is_halt(val):
                return ReduceResult(value=val, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0,))
            ent = EntailedConsequence(
                proposition=prop_text,
                witness_steps=(address,),
                via_entries=(entry_id,) if entry_id else (),
            )
            return ReduceResult(
                value=ent,
                stimulus=stim,
                effect=EffectTag(kind="pure", detail="entailment"),
                forced_holes=(0,),
            )

        # 6. Unary negative
        if template == "the negative of □" and len(hole_thunks) == 1:
            operand = hole_thunks[0]()
            stim = render_template(template, {0: display_term(operand)})
            if is_halt(operand):
                return ReduceResult(value=operand, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0,))
            if is_symbolic(operand):
                return ReduceResult(
                    value=SymOp(template, (operand,)),
                    stimulus=stim,
                    effect=EffectTag(kind="pure"),
                    forced_holes=(0,),
                )
            num = _to_exact_number(operand)
            if num is not None:
                return ReduceResult(
                    value=Scalar(-num),
                    stimulus=stim,
                    effect=EffectTag(kind="pure"),
                    forced_holes=(0,),
                )
            return ReduceResult(
                value=SymOp(template, (operand,)),
                stimulus=stim,
                effect=EffectTag(kind="pure"),
                forced_holes=(0,),
            )

        # 6. Lazy boolean conjunction / disjunction (short-circuiting)
        if template == "□ and □" and len(hole_thunks) == 2:
            left = hole_thunks[0]()
            if is_halt(left):
                stim = render_template(template, {0: display_term(left)})
                return ReduceResult(value=left, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0,))
            if isinstance(left, Scalar) and left.value is False:
                stim = render_template(template, {0: "false"})
                return ReduceResult(value=Scalar(False), stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0,))
            right = hole_thunks[1]()
            stim = render_template(template, {0: display_term(left), 1: display_term(right)})
            if is_halt(right):
                return ReduceResult(value=right, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0, 1))
            if is_symbolic(left) or is_symbolic(right):
                return ReduceResult(value=SymOp(template, (left, right)), stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0, 1))
            if isinstance(left, Scalar) and isinstance(left.value, bool) and isinstance(right, Scalar) and isinstance(right.value, bool):
                return ReduceResult(value=Scalar(left.value and right.value), stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0, 1))
            return ReduceResult(value=SymOp(template, (left, right)), stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0, 1))

        if template == "□ or □" and len(hole_thunks) == 2:
            left = hole_thunks[0]()
            if is_halt(left):
                stim = render_template(template, {0: display_term(left)})
                return ReduceResult(value=left, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0,))
            if isinstance(left, Scalar) and left.value is True:
                stim = render_template(template, {0: "true"})
                return ReduceResult(value=Scalar(True), stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0,))
            right = hole_thunks[1]()
            stim = render_template(template, {0: display_term(left), 1: display_term(right)})
            if is_halt(right):
                return ReduceResult(value=right, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0, 1))
            if is_symbolic(left) or is_symbolic(right):
                return ReduceResult(value=SymOp(template, (left, right)), stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0, 1))
            if isinstance(left, Scalar) and isinstance(left.value, bool) and isinstance(right, Scalar) and isinstance(right.value, bool):
                return ReduceResult(value=Scalar(left.value or right.value), stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0, 1))
            return ReduceResult(value=SymOp(template, (left, right)), stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0, 1))

        # 7. Binary operators
        if template in _BINARY_TEMPLATES and len(hole_thunks) == 2:
            left = hole_thunks[0]()
            if is_halt(left):
                stim = render_template(template, {0: display_term(left)})
                return ReduceResult(value=left, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0,))
            right = hole_thunks[1]()
            stim = render_template(template, {0: display_term(left), 1: display_term(right)})
            val = _eval_binary(template, left, right)
            return ReduceResult(
                value=val,
                stimulus=stim,
                effect=EffectTag(kind="pure"),
                forced_holes=(0, 1),
            )

        # 8. Admitted FFI Oracles (explicitly tagged with EffectTag(kind="oracle", ...))
        if self.oracle_registry is not None:
            oracle = self.oracle_registry.get(template)
            if oracle is not None:
                vals = [thunk() for thunk in hole_thunks]
                filled = {i: display_term(v) for i, v in enumerate(vals)}
                stim = render_template(template, filled)
                for v in vals:
                    if is_halt(v):
                        return ReduceResult(
                            value=v,
                            stimulus=stim,
                            effect=EffectTag(kind="pure"),
                            forced_holes=tuple(range(len(vals))),
                        )
                out = oracle.fn(vals)
                return ReduceResult(
                    value=out,
                    stimulus=stim,
                    effect=oracle.admission.effect_tag(),
                    forced_holes=tuple(range(len(vals))),
                )

        # 9. Custom residues
        if template in self.custom_residues:
            vals = [thunk() for thunk in hole_thunks]
            filled = {i: display_term(v) for i, v in enumerate(vals)}
            stim = render_template(template, filled)
            for v in vals:
                if is_halt(v):
                    return ReduceResult(
                        value=v,
                        stimulus=stim,
                        effect=EffectTag(kind="pure"),
                        forced_holes=tuple(range(len(vals))),
                    )
            out = self.custom_residues[template](vals)
            return ReduceResult(
                value=out,
                stimulus=stim,
                effect=EffectTag(kind="pure"),
                forced_holes=tuple(range(len(vals))),
            )

        raise ValueError(f"Unrecognised residue: {template!r}")

    def _answer_wall(
        self,
        stimulus: str,
        entry_id: str,
        sheets: tuple[str, ...],
    ) -> tuple[Term, EffectTag]:
        raw: Any = _MISSING
        if stimulus in self.wall_answers:
            raw = self.wall_answers[stimulus]
        elif (entry_id, stimulus) in self.wall_answers:  # type: ignore[operator]
            raw = self.wall_answers[(entry_id, stimulus)]  # type: ignore[index]
        elif self.ask_wall is not None:
            raw = self.ask_wall(stimulus, entry_id)

        if raw is _MISSING:
            raise ValueError(f"Wall answer required for {stimulus!r} ({entry_id})")

        # Allow caller to return (value, EffectTag) explicitly, or supply wall_effects[stimulus]
        explicit_tag: Optional[EffectTag] = self.wall_effects.get(stimulus) or self.wall_effects.get(entry_id)
        if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[1], EffectTag):
            raw, explicit_tag = raw

        # Support DerivedBinding objects from DerivedStore directly -> always tagged 'derived'!
        if hasattr(raw, "binding_id") and hasattr(raw, "effect") and hasattr(raw, "value_json"):
            term = _deserialize_term(raw.value_json)
            return term, raw.effect

        if raw is None:
            # Explicit None -> unresolved symbolic value!
            term = SymRef(name=stimulus)
            eff = explicit_tag or EffectTag(kind="witness", sheets=sheets, detail="symbolic-omitted")
            self._touch_witness_sheets(eff, stimulus)
            return term, eff

        term = _coerce_term(raw)
        eff = explicit_tag or EffectTag(kind="witness", sheets=sheets)
        self._touch_witness_sheets(eff, stimulus)
        return term, eff

    def _touch_witness_sheets(self, eff: EffectTag, stimulus: str) -> None:
        """Validate/touch witness sheets (or trigger lazy Option-B allocation) when registry is attached."""
        if self.witness_registry is None or eff.kind != "witness":
            return
        for sheet_id in eff.sheets:
            page = self.witness_registry.read(sheet_id)
            if page is None:
                if self.on_missing_sheet is not None:
                    new_text = self.on_missing_sheet(sheet_id, stimulus)
                    if new_text is not None:
                        self.witness_registry.allocate(sheet_id, new_text)
                        self.witness_registry.read(sheet_id)
                        continue
                raise KeyError(
                    f"Witness sheet {sheet_id!r} required by wall stimulus {stimulus!r} "
                    f"is not allocated in WitnessRegistry"
                )


_MISSING = object()


def _coerce_term(raw: Any) -> Term:
    from .outcomes import is_outcome_value

    if isinstance(raw, (Scalar, Atom, Tagged, TermList, SymRef, SymOp, RecordValue, DomainInapplicable, OpenDemand)) or is_outcome_value(raw):
        return raw
    if isinstance(raw, (bool, int, Fraction, float, str)):
        return Scalar(raw)
    if isinstance(raw, (list, tuple)):
        return TermList(tuple(_coerce_term(x) for x in raw))
    raise TypeError(f"Cannot coerce wall answer {raw!r} to Term")


class PresentHandler:
    """Interactive / callback human reader matching VDfirst schema 6 braces & GPT --present.

    Every reply is stored verbatim as data (never evaluated as code).
    On conditionals, only the condition hole is forced first; replying ``:then``
    or ``:else`` records a branch choice rather than a meaning-preservation claim.
    """

    name = "present"

    def __init__(
        self,
        respond: Callable[[str, bool, bool], Union[str, Term, tuple[Union[str, Term], EffectTag]]],
        *,
        choices: Optional[Mapping[str, str]] = None,
        pick_callback: Optional[Callable[[str, tuple[CompiledEntry, ...]], str]] = None,
        braced: bool = True,
    ) -> None:
        self.respond = respond
        self.choices = dict(choices or {})
        self.pick_callback = pick_callback
        self.braced = braced

    def pick(
        self,
        address: str,
        stem: str,
        all_clauses: tuple[CompiledEntry, ...],
        matching_clauses: tuple[CompiledEntry, ...],
    ) -> tuple[CompiledEntry, EffectTag]:
        if len(matching_clauses) == 1:
            return matching_clauses[0], EffectTag(kind="pure")
        wanted = self.choices.get(address) or self.choices.get(stem)
        if wanted is None and self.pick_callback is not None:
            wanted = self.pick_callback(stem, matching_clauses)
        if wanted is not None:
            for entry in matching_clauses:
                if entry.label == wanted or entry.entry_id == wanted:
                    return entry, EffectTag(kind="pure", detail=f"chosen:{wanted}")
        labels = [f"{e.entry_id}[{e.label}]" for e in matching_clauses]
        raise ValueError(f"Ambiguous headword {stem!r} at {address}: choose from {labels}")

    def reduce(
        self,
        address: str,
        template: str,
        hole_thunks: Sequence[Callable[[], Term]],
        hole_spellings: Sequence[str],
        *,
        is_wall: bool,
        entry_id: str,
    ) -> ReduceResult:
        is_conditional = (not is_wall) and template == "if □ then □ otherwise □" and len(hole_thunks) == 3

        if is_conditional:
            cond = hole_thunks[0]()
            if is_halt(cond):
                stim = render_template(template, {0: display_term(cond)}, braced=self.braced)
                return ReduceResult(value=cond, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=(0,))
            stim = render_template(template, {0: display_term(cond)}, braced=self.braced)
            raw = self.respond(stim, True, False)
            eff = EffectTag(kind="pure")
            if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[1], EffectTag):
                raw, eff = raw
            if raw == ":then":
                val = hole_thunks[1]()
                return ReduceResult(
                    value=val,
                    stimulus=stim,
                    effect=eff,
                    forced_holes=(0, 1),
                    reply_text=":then",
                    branch_chosen="then",
                )
            if raw == ":else":
                val = hole_thunks[2]()
                return ReduceResult(
                    value=val,
                    stimulus=stim,
                    effect=eff,
                    forced_holes=(0, 2),
                    reply_text=":else",
                    branch_chosen="else",
                )
            term = _coerce_term(raw)
            return ReduceResult(
                value=term,
                stimulus=stim,
                effect=eff,
                forced_holes=(0,),
                reply_text=display_term(term),
            )

        # Standard residue or wall: force all holes in order, present braced wording.
        filled: dict[int, str] = {}
        forced: list[int] = []
        sheets: list[str] = []
        for idx, thunk in enumerate(hole_thunks):
            val = thunk()
            forced.append(idx)
            if is_halt(val):
                filled[idx] = display_term(val)
                stim = render_template(template, filled, braced=self.braced and not is_wall)
                return ReduceResult(value=val, stimulus=stim, effect=EffectTag(kind="pure"), forced_holes=tuple(forced))
            if is_wall and isinstance(val, RecordValue):
                filled[idx] = val.obj_id
                if val.obj_id not in sheets:
                    sheets.append(val.obj_id)
            elif is_wall and isinstance(val, Atom):
                filled[idx] = val.name
                if val.name not in sheets:
                    sheets.append(val.name)
            else:
                # What is only passed on is named as written, whatever was opened before.
                filled[idx] = read_term(val) if template == "□" and not is_wall else display_term(val)

        stim = render_template(template, filled, braced=self.braced and not is_wall)
        raw = self.respond(stim, False, is_wall)
        default_eff = EffectTag(kind="witness", sheets=tuple(sheets)) if is_wall else EffectTag(kind="pure")
        if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[1], EffectTag):
            raw, eff = raw
        else:
            eff = default_eff
        if isinstance(raw, str) and not raw.strip():
            raise ValueError(f"Empty reader response for {stim!r}")
        term = _coerce_term(raw)
        return ReduceResult(
            value=term,
            stimulus=stim,
            effect=eff,
            forced_holes=tuple(forced),
            reply_text=display_term(term),
        )


def _objects_in(values: Sequence[Any]) -> dict[str, RecordValue]:
    """The objects in some values, by the place where each was opened. Opens nothing."""
    from .outcomes import ConditionalBranch

    found: dict[str, RecordValue] = {}
    seen: set[int] = set()  # a value may be part of itself
    stack = list(values)
    while stack:
        term = stack.pop()
        if id(term) in seen:
            continue
        seen.add(id(term))
        if isinstance(term, Thunk):
            stack.append(term.value)
        elif isinstance(term, RecordValue):
            found[term.admission_step] = term
        elif isinstance(term, Tagged):
            stack.append(term.value)
        elif isinstance(term, TermList):
            stack += term.items
        elif isinstance(term, SymOp):
            stack += term.args
        elif isinstance(term, ConditionalBranch):
            stack += [value for _, value in term.branches]
    return found


def _deserialize_term(data: Any, objects: Mapping[str, RecordValue] = MappingProxyType({})) -> Term:
    """Reconstruct a primitive/symbolic Term from a serialized StepRecord value.

    An object is not made again from what was saved of it: ``objects`` are
    those the run done again has opened for this step.
    """
    def inner(part: Any) -> Term:
        return _deserialize_term(part, objects)

    if isinstance(data, dict):
        if data.get("admission_step") in objects:
            return objects[data["admission_step"]]
        if "$rat" in data:
            return Scalar(Fraction(data["$rat"][0], data["$rat"][1]))
        if "$atom" in data:
            return Atom(data["$atom"])
        if "$tag" in data:
            return Tagged(data["$tag"], inner(data["value"]))
        if "$list" in data:
            return TermList(tuple(inner(x) for x in data["$list"]))
        if "$ref" in data:
            return SymRef(data["$ref"], step_id=data.get("step"))
        if "$op" in data:
            return SymOp(data["$op"], tuple(inner(x) for x in data["args"]))
        if "$na" in data:
            return DomainInapplicable(
                headword=data["headword"],
                args=tuple(data["args"]),
                expected_ctor=data["expected_ctor"],
                actual_ctor=data["actual_ctor"],
                reason=data["reason"],
            )
        if "$open" in data:
            return OpenDemand(
                residual=data["residual"],
                open_holes=tuple(data["open_holes"]),
                reason=data["$open"],
                cycle_path=tuple(data["cycle_path"]),
            )
        from .outcomes import deserialize_outcome

        deser_out = deserialize_outcome(data, inner)
        if deser_out is not None:
            return deser_out
    if isinstance(data, (bool, int, float, str)):
        return Scalar(data)
    raise ReplayMismatchError(f"Cannot deserialize recorded value for replay: {data!r}")


class ReplayHandler:
    """Read-only Option-A replay handler verifying determinism & monotonicity.

    Re-executes the compiled dictionary from step 0 with zero external I/O,
    asserting that every runtime address presents the exact same stimulus and
    entry candidates as the frozen DerivationRecord.
    """

    name = "replay"

    def __init__(self, record: DerivationRecord) -> None:
        self.record = record
        self.braced = record.handler_name == "present"

    def pick(
        self,
        address: str,
        stem: str,
        all_clauses: tuple[CompiledEntry, ...],
        matching_clauses: tuple[CompiledEntry, ...],
    ) -> tuple[CompiledEntry, EffectTag]:
        step = self.record.steps.get(address)
        if step is None or step.entry_use is None:
            raise ReplayMismatchError(f"Missing recorded pick step at {address!r}")
        eu = step.entry_use
        if eu.stem != stem:
            raise ReplayMismatchError(f"Stem mismatch at {address}: recorded {eu.stem!r}, got {stem!r}")
        live_cands = tuple((e.index, e.label) for e in matching_clauses)
        if live_cands != eu.matching_candidates:
            raise ReplayMismatchError(
                f"Candidate mismatch at {address}: recorded {eu.matching_candidates}, got {live_cands}"
            )
        for entry in matching_clauses:
            if entry.index == eu.index:
                return entry, step.effect
        raise ReplayMismatchError(f"Recorded entry E{eu.index} not in matching clauses at {address}")

    def reduce(
        self,
        address: str,
        template: str,
        hole_thunks: Sequence[Callable[[], Term]],
        hole_spellings: Sequence[str],
        *,
        is_wall: bool,
        entry_id: str,
    ) -> ReduceResult:
        step = self.record.steps.get(address)
        if step is None:
            raise ReplayMismatchError(f"Missing recorded reduce/wall step at {address!r}")
        if step.template is not None and step.template != template:
            raise ReplayMismatchError(
                f"Template mismatch at {address}: recorded {step.template!r}, got {template!r}"
            )

        # Force the exact holes recorded in the original run.
        is_conditional = step.branch_chosen is not None
        filled: dict[int, str] = {}
        branch_val: Optional[Term] = None
        opened: list[Term] = []

        for idx in step.forced_holes:
            val = hole_thunks[idx]()
            opened.append(val)
            if is_conditional and idx > 0:
                branch_val = val
            else:
                if is_wall and isinstance(val, RecordValue):
                    filled[idx] = val.obj_id
                elif is_wall and isinstance(val, Atom):
                    filled[idx] = val.name
                else:
                    named = template == "□" and not is_wall
                    filled[idx] = read_term(val) if named else display_term(whole(val))

        if template == "□" and len(hole_thunks) == 1 and step.forced_holes == (0,) and step.reply is None and not is_wall:
            val0 = hole_thunks[0]()
            return ReduceResult(
                value=val0,
                stimulus=display_term(val0),
                effect=step.effect,
                forced_holes=(0,),
            )

        reconstructed_stim = render_template(
            template,
            filled,
            braced=self.braced and not is_wall,
        )
        if step.stimulus is not None and reconstructed_stim != step.stimulus:
            raise ReplayMismatchError(
                f"Stimulus drift on replay at {address}: recorded {step.stimulus!r}, "
                f"got {reconstructed_stim!r}"
            )

        if is_conditional and branch_val is not None:
            return ReduceResult(
                value=branch_val,
                stimulus=reconstructed_stim,
                effect=step.effect,
                forced_holes=step.forced_holes,
                reply_text=step.reply,
                branch_chosen=step.branch_chosen,
            )

        value = _deserialize_term(step.value_json, _objects_in(opened))
        return ReduceResult(
            value=value,
            stimulus=reconstructed_stim,
            effect=step.effect,
            forced_holes=step.forced_holes,
            reply_text=step.reply,
            branch_chosen=step.branch_chosen,
        )
