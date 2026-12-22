"""The evaluator: weak head normal form, by need.

Executes a ``CompiledDictionary`` under any ``EffectHandler`` (automatic, the
interactive ``PresentHandler``, ``ReplayHandler``, or the log of an
``ObjectTrace``) with:

- Every argument, part of a value, slot, name and headword without arguments
  held closed in a cell and evaluated at most once, when something needs it.
- Entries matched one by one, their arguments left to right, opening an
  argument only when the match reaches it.
- A step depending on every cell it opened, whatever it opened it for, and
  saying what it recovered from each object.
- Places named by the dictionary, the question and the entries chosen, never by
  the order of work.
- Cycle detection (``<<loop>>`` -> ``OpenDemand(reason="cycle")``).
- Replay verification (``verify_replay``).

See ``specs/2026-12-22-objects-by-need.md``.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import sys
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence, Union

from .effects import AutoHandler, EffectHandler, ReplayHandler, ReplayMismatchError
from .ir import (
    Assert,
    Branch,
    Call,
    CompiledDictionary,
    CompiledEntry,
    Construct,
    FieldAccess,
    IR,
    Lit,
    MakeRecord,
    Residue,
    Var,
    compile_dictionary,
    compile_query,
)
from .outcomes import ConditionalBranch
from .record import (
    DerivationRecord,
    EffectTag,
    EntryUseRecord,
    QuestionOutcome,
    RecoveryRecord,
    StepRecord,
)
from .syntax import (
    ConsPat,
    EmptyListPat,
    LitPat,
    Pattern,
    RecordPat,
    TagPat,
    VarPat,
    format_pattern,
    pattern_is_scrutinizing,
)
from .terms import (
    Atom,
    BOX,
    Cell,
    DomainInapplicable,
    LONGEST_TEXT,
    OpenDemand,
    RecordValue,
    Scalar,
    SymOp,
    SymRef,
    Tagged,
    Term,
    TermList,
    Thunk,
    TooDeep,
    Waiting,
    display_term,
    is_halt,
    read_term,
    serialize_term,
    show_cell,
    unknown_form,
    whole,
)


@dataclass(frozen=True)
class RunResult:
    """Result of executing one or more queries against a compiled dictionary."""

    answers: tuple[Term, ...]
    record: DerivationRecord
    witness_state: Optional[Any] = None


# What of an object a cell is, when it is not one of its slots.
NAME_SLOT = "(name)"
BASE_SLOT = "(base)"
# The place of a question. A headword of this name is at ``root()`` instead.
QUESTION = "root"
CONDITIONAL = "if □ then □ otherwise □"


class _MatchFailure(Exception):
    """The form of an argument rules the entry out. ``at`` is as for ``_MatchStuck``."""

    def __init__(
        self, *, ctor_mismatch: Optional[tuple[str, str]] = None, at: tuple[Union[int, str], ...] = (),
    ) -> None:
        self.ctor_mismatch = ctor_mismatch
        self.at = at


class _MatchStuck(Exception):
    """The form of an argument the match needs is not known.

    ``at`` is where in the call it stands: the argument, then the part of it.
    """

    def __init__(self, halt: Term, at: tuple[Union[int, str], ...]) -> None:
        self.halt = halt
        self.at = at


@dataclass
class _Frame:
    """What the step being worked on has opened and recovered so far.

    ``matching`` is the entry being matched, when that is what it is opened for.
    """

    opened: list[str] = field(default_factory=list)
    recovered: list[RecoveryRecord] = field(default_factory=list)
    matching: str = ""

    def note(self, recovery: RecoveryRecord) -> None:
        if recovery not in self.recovered:
            self.recovered.append(recovery)


class Hole:
    """One hole of a wording, as a handler sees it. Calling it opens it.

    ``label`` is how the closed expression reads with the actual arguments in
    place. ``node`` and ``cell`` let a handler tell plain text and values the
    entry's own form already opened from what is still closed. ``values_from``
    are the steps that made the values written out in the label.
    """

    def __init__(
        self, label: str, node: IR, cell: Optional[Thunk], opener: Callable[..., Term],
        values_from: tuple[str, ...] = (),
    ) -> None:
        self.label = label
        self.node = node
        self.cell = cell
        self.values_from = values_from
        self.step: Optional[str] = None  # set once opened
        self._opener = opener

    def __call__(self, instead: Optional[IR] = None, because: tuple[str, ...] = ()) -> Term:
        """Open it. ``instead`` is evaluated in its place, a fuller call say.

        ``because`` is added to what led to the places inside it.
        """
        return self._opener(instead, because)


def spell(node: IR, env: Mapping[str, Thunk]) -> str:
    """How an expression reads with its parameters replaced by their arguments.

    A cell's label never changes, so neither does this: it does not depend on
    what has been opened.
    """
    text = _spell_out(node, env)
    if len(text) > LONGEST_TEXT:
        raise TooDeep(f"{_shortened(text)!r} would be more than {LONGEST_TEXT} characters written out")
    return text


def _shortened(text: str) -> str:
    return text if len(text) <= 300 else f"{text[:200]} … {text[-80:]}"


def _spell_out(node: IR, env: Mapping[str, Thunk]) -> str:
    def said(part: IR) -> str:
        return spell(part, env)

    if isinstance(node, Lit):
        return display_term(node.value)
    if isinstance(node, Var):
        return env[node.name].label
    if isinstance(node, Call):
        return node.stem + (f"({', '.join(said(a) for a in node.args)})" if node.args else "")
    if isinstance(node, FieldAccess):
        return f"{said(node.target)}.{node.field}"
    if isinstance(node, Construct):
        parts = [said(part) for part in node.parts]
        if node.kind == "tag":
            return f"{node.tag}:{parts[0]}"
        return "[" + ("|" if node.kind == "cons" else ",").join(parts) + "]"
    if isinstance(node, MakeRecord):
        given = "".join(f", {name} = {said(value)}" for name, value in node.field_overrides)
        base = f", base = {said(node.base)}" if node.base is not None else ""
        return f"new {node.ctor}({said(node.obj_id)}{base}{given})"
    if isinstance(node, Branch):
        return f"if {said(node.guard)} then {said(node.then_br)} otherwise {said(node.else_br)}"
    if isinstance(node, Residue):
        chunks = [chunk.replace(BOX, "□") for chunk in node.template.split("□")]
        return chunks[0] + "".join(said(h) + tail for h, tail in zip(node.holes, chunks[1:]))
    if isinstance(node, Assert):
        return said(node.body)
    raise TypeError(f"Unsupported IR node: {node!r}")


def _values_from(node: Any, env: Mapping[str, Thunk]) -> tuple[str, ...]:
    """The steps that made the values written out in how an expression reads."""
    if isinstance(node, Var):
        return env[node.name].values_from
    parts: tuple[Any, ...] = ()
    if isinstance(node, Call):
        parts = node.args
    elif isinstance(node, FieldAccess):
        parts = (node.target,)
    elif isinstance(node, Construct):
        parts = node.parts
    elif isinstance(node, MakeRecord):
        parts = (node.obj_id, node.base, *(value for _, value in node.field_overrides))
    elif isinstance(node, Branch):
        parts = (node.guard, node.then_br, node.else_br)
    elif isinstance(node, Residue):
        parts = node.holes
    elif isinstance(node, Assert):
        parts = (node.body,)
    return tuple(dict.fromkeys(step for part in parts for step in _values_from(part, env)))


def _written_out(node: IR, env: Mapping[str, Thunk]) -> bool:
    """Whether an expression is plain text or a value through and through, with nothing to open."""
    if isinstance(node, Var):
        return env[node.name].all_text
    return isinstance(node, Lit) or isinstance(node, Construct) and all(_written_out(p, env) for p in node.parts)


@contextmanager
def _room_for(depth: int) -> Iterator[None]:
    """Let Python nest far enough for ``depth`` entries inside one another.

    So the evaluator's own limit is the one that is met. Expressions nested
    very deep in one entry can still need more, and that is the same error.
    """
    before = sys.getrecursionlimit()
    sys.setrecursionlimit(max(before, 1000 + 20 * depth))
    try:
        yield
    except RecursionError as problem:
        raise TooDeep("the expressions are nested deeper than can be worked out") from problem
    finally:
        sys.setrecursionlimit(before)


class VDMachine:
    """In-process lazy call-by-need evaluator over VD Core IR."""

    def __init__(
        self,
        compiled: CompiledDictionary,
        handler: EffectHandler,
        *,
        max_call_depth: int = 250,
        prefers_specific: bool = True,
    ) -> None:
        """``prefers_specific``: of the entries that fit, drop those that a more
        specific one also covers. Without it every entry that fits is offered,
        so the evaluator never chooses.
        """
        self.compiled = compiled
        self.handler = handler
        self.max_call_depth = max_call_depth
        self.prefers_specific = prefers_specific
        # Entries applied and objects opened, in the order it happened.
        self.journal: list[tuple[str, str]] = []
        self._steps: dict[str, StepRecord] = {}
        self._step_order: list[str] = []
        self._zero_arg_cache: dict[str, Thunk] = {}
        self._active_calls: list[str] = []
        self._frames: list[_Frame] = [_Frame()]
        # What led to the place being worked on: the steps whose values decided
        # the entries used on the way to it, and ``choice:<place>`` for a choice.
        # A closed expression keeps the route it was made on.
        self.route: tuple[str, ...] = ()
        # A step that only passes a value on, and the step the value is from.
        self.passes_on: dict[str, str] = {}
        # Places a demand cannot go on without.
        self.waited_for: set[str] = set()
        # Demands whose arguments were matched against entries.
        self.demands: set[str] = set()
        # The cells being evaluated now, the outermost first.
        self._evaluating: list[Thunk] = []
        self._slots = frozenset(name for decl in compiled.records.values() for name in decl.fields)

    def source(self, step_id: str) -> str:
        """The step where the value of ``step_id`` was first made."""
        while step_id in self.passes_on:
            step_id = self.passes_on[step_id]
        return step_id

    def _pass(self, address: str, origin: Optional[str]) -> None:
        if origin is not None and origin != address:
            self.passes_on[address] = origin

    @contextmanager
    def _on_route(self, route: tuple[str, ...]) -> Iterator[None]:
        before, self.route = self.route, route
        try:
            yield
        finally:
            self.route = before

    def _closed(
        self, compute: Callable[[], tuple[Term, Optional[str]]], route: Optional[tuple[str, ...]] = None,
    ) -> Callable[[], tuple[Term, Optional[str]]]:
        """``compute``, to be run later on the route it is made on now."""
        kept = self.route if route is None else route

        def run() -> tuple[Term, Optional[str]]:
            with self._on_route(kept):
                return compute()

        return run

    def _record_step(self, step: StepRecord) -> str:
        """Record a step, with everything opened while it was worked on."""
        if step.address in self._steps:
            raise RuntimeError(f"Duplicate runtime step address: {step.address!r}")
        frame = self._frames[-1]
        step = replace(
            step,
            dependencies=tuple(
                d for d in dict.fromkeys([*step.dependencies, *frame.opened]) if d != step.address
            ),
            recovered=tuple(frame.recovered),
        )
        self._steps[step.address] = step
        self._step_order.append(step.address)
        return step.address

    @contextmanager
    def _working(self) -> Iterator[None]:
        """What is opened inside belongs to the step recorded inside."""
        self._frames.append(_Frame())
        try:
            yield
        finally:
            self._frames.pop()

    def _on_open(self, cell: Thunk) -> None:
        """A cell was opened: the step being worked on depends on its value."""
        frame = self._frames[-1]
        if cell.origin_step is not None and cell.origin_step not in frame.opened:
            frame.opened.append(cell.origin_step)
        if cell.part_of is None or (isinstance(cell.value, Waiting) and cell.value.text is None):
            # Not of an object, or nothing to recover until an entry is chosen.
            return
        object_place, slot = cell.part_of
        if slot == NAME_SLOT:
            frame.note(RecoveryRecord(object_place, "name", entry=frame.matching))
        elif slot == BASE_SLOT:
            frame.note(RecoveryRecord(object_place, "base", cell.label, frame.matching))
        else:
            frame.note(RecoveryRecord(object_place, "slot", slot, frame.matching))

    def note_shown(self, value: Term) -> None:
        """An object is shown in the wording being worked on, itself or in a list or tagged value."""
        if isinstance(value, RecordValue):
            self._frames[-1].note(RecoveryRecord(value.admission_step, "shown"))
        elif isinstance(value, Tagged) and not isinstance(value.value, Thunk):
            self.note_shown(value.value)
        elif isinstance(value, TermList):
            for item in value.items:
                if not isinstance(item, Thunk):
                    self.note_shown(item)

    def _note_no_slot(self, asked: Sequence[RecordValue], slot: str) -> None:
        for obj in asked:
            self._frames[-1].note(
                RecoveryRecord(obj.admission_step, "no-slot", slot, self._frames[-1].matching)
            )

    def _halt(self, address: str, expression: str, halt: Term) -> tuple[Term, str]:
        """``expression`` cannot go on because of ``halt``."""
        if isinstance(halt, Waiting):
            # What it waits for is not what it reads as.
            halt = Waiting(halt.place)
        return halt, self._record_step(
            StepRecord(
                address=address,
                kind="halt",
                expression=expression,
                value_display=display_term(halt),
                value_json=serialize_term(halt),
            )
        )

    def evaluate(self, node: IR, address: str = QUESTION) -> tuple[Term, str]:
        """Evaluate one compiled question to its outermost form."""
        with _room_for(self.max_call_depth):
            return self._eval(node, {}, address)

    @property
    def opened_here(self) -> tuple[str, ...]:
        """The steps whose values the step being worked on has opened so far."""
        return tuple(self._frames[-1].opened)

    def _spell(self, node: IR, env: Mapping[str, Thunk]) -> str:
        if self.compiled.spelled is not None and isinstance(node, Call):
            return node.spelling
        return spell(node, env)

    def steps(self) -> dict[str, StepRecord]:
        """The steps recorded so far, in the order they finished."""
        return {address: self._steps[address] for address in self._step_order}

    def run(
        self,
        questions: Sequence[str],
        *,
        verify: bool = False,
    ) -> RunResult:
        answers: list[Term] = []
        q_outcomes: list[QuestionOutcome] = []

        for idx, q_text in enumerate(questions):
            ir_q = compile_query(self.compiled, q_text)
            addr = f"root/q{idx}"
            with _room_for(self.max_call_depth):
                val, root_step = self._eval(ir_q, env={}, address=addr)
                val, root_step = self._show_answer(val, root_step, q_text, addr)
                answers.append(val)
                q_outcomes.append(
                    QuestionOutcome(
                        question=q_text,
                        root_step=root_step,
                        # An object is named as written, whatever was opened before.
                        answer_display=read_term(val) if isinstance(val, RecordValue) else display_term(val),
                        answer_json=serialize_term(val),
                        provenance_steps=(),
                        forced_constructors=(),
                    )
                )

        # Freeze Option-B witness registry (if attached) into immutable Option-A W_final.
        witness_state: Optional[Any] = None
        witness_snapshot: Optional[dict[str, Any]] = None
        wreg = getattr(self.handler, "witness_registry", None)
        if wreg is not None:
            witness_state = wreg.freeze()
            witness_snapshot = witness_state.to_dict()

        # Build draft record so provenance cones & forced constructors can be computed cleanly.
        draft = DerivationRecord(
            version=2,
            dictionary_id=self.compiled.dictionary_id,
            dictionary_name=self.compiled.name,
            content_hash=self.compiled.content_hash,
            source=self.compiled.source,
            handler_name=self.handler.name,
            questions=tuple(q_outcomes),
            steps=dict(self._steps),
            step_order=tuple(self._step_order),
            replay_verified=False,
            witness_snapshot=witness_snapshot,
        )
        enriched_outcomes = tuple(
            QuestionOutcome(
                question=q.question,
                root_step=q.root_step,
                answer_display=q.answer_display,
                answer_json=q.answer_json,
                provenance_steps=draft.provenance_cone(q.root_step),
                forced_constructors=draft.forced_constructors_for(q.root_step),
            )
            for q in q_outcomes
        )
        record = DerivationRecord(
            version=2,
            dictionary_id=draft.dictionary_id,
            dictionary_name=draft.dictionary_name,
            content_hash=draft.content_hash,
            source=draft.source,
            handler_name=draft.handler_name,
            questions=enriched_outcomes,
            steps=draft.steps,
            step_order=draft.step_order,
            replay_verified=False,
            witness_snapshot=witness_snapshot,
        )

        if verify:
            verify_replay(
                self.compiled, record, max_call_depth=self.max_call_depth, prefers_specific=self.prefers_specific,
            )
            record = DerivationRecord(
                version=record.version,
                dictionary_id=record.dictionary_id,
                dictionary_name=record.dictionary_name,
                content_hash=record.content_hash,
                source=record.source,
                handler_name=record.handler_name,
                questions=record.questions,
                steps=record.steps,
                step_order=record.step_order,
                replay_verified=True,
                witness_snapshot=witness_snapshot,
            )

        return RunResult(answers=tuple(answers), record=record, witness_state=witness_state)

    # ------------------------------------------------------------------
    # Core IR Evaluation
    # ------------------------------------------------------------------

    def _show_answer(
        self, val: Term, step_id: str, question: str, address: str,
    ) -> tuple[Term, str]:
        """Print an answer: open the parts of a list or tagged value it shows."""
        if not isinstance(val, (TermList, Tagged)):
            return val, step_id
        with self._working():
            shown = whole(val)
            if shown == val:
                return val, step_id
            return shown, self._record_step(
                StepRecord(
                    address=f"{address}/shown",
                    kind="halt" if is_halt(shown) else "literal",
                    expression=question,
                    value_display=display_term(shown),
                    value_json=serialize_term(shown),
                    dependencies=(step_id,),
                )
            )

    def _make_thunk(
        self,
        ir_node: IR,
        env: Mapping[str, Thunk],
        address: str,
        *,
        part_of: Optional[tuple[str, str]] = None,
    ) -> Thunk:
        # A parameter passed on is the same cell, not a new one round it.
        if isinstance(ir_node, Var) and part_of is None:
            return env[ir_node.name]
        captured_env = dict(env)
        return Thunk(
            label=self._spell(ir_node, captured_env),
            compute=self._closed(lambda: self._eval(ir_node, captured_env, address)),
            on_open=self._on_open,
            part_of=part_of,
            # A list or tagged value written out is a value already; only its
            # parts are closed.
            plain=isinstance(ir_node, (Lit, Construct)),
            literal=_written_out(ir_node, captured_env),
            among=self._evaluating,
            values_from=_values_from(ir_node, captured_env),
        )

    def _eval(
        self,
        node: IR,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        with self._working():
            return self._eval_node(node, env, address)

    def _eval_node(
        self,
        node: IR,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        if isinstance(node, Lit):
            step = StepRecord(
                address=address,
                kind="literal",
                expression=node.spelling or display_term(node.value),
                value_display=display_term(node.value),
                value_json=serialize_term(node.value),
            )
            return node.value, self._record_step(step)

        if isinstance(node, Var):
            thunk = env[node.name]
            val, origin, was_cached = thunk.force()
            self._pass(address, origin)
            step = StepRecord(
                address=address,
                kind="link" if was_cached and origin is not None else "parameter",
                expression=node.name,
                value_display=display_term(val),
                value_json=serialize_term(val),
                target_step=origin if was_cached else None,
            )
            return val, self._record_step(step)

        if isinstance(node, Construct):
            return self._eval_construct(node, env, address)

        if isinstance(node, MakeRecord):
            return self._eval_make_record(node, env, address)

        if isinstance(node, FieldAccess):
            return self._eval_field_access(node, env, address)

        if isinstance(node, Call):
            return self._eval_call(node, env, address)

        if isinstance(node, Branch):
            res = Residue(
                template=CONDITIONAL,
                holes=(node.guard, node.then_br, node.else_br),
                is_wall=False,
                entry_id="",
                spelling=node.spelling,
            )
            return self._eval_residue(res, env, address)

        if isinstance(node, Residue):
            return self._eval_residue(node, env, address)

        if isinstance(node, Assert):
            # Phase 1 passthrough; Phase 3 wires into ConstraintStore.
            return self._eval(node.body, env, address)

        raise TypeError(f"Unsupported IR node: {node!r}")

    def _eval_construct(
        self,
        node: Construct,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        """A list, pair or tagged value. Its parts stay closed."""
        cells = tuple(
            self._make_thunk(part, env, f"{address}/c{idx}")
            for idx, part in enumerate(node.parts)
        )
        if node.kind == "tag":
            assert node.tag is not None
            result: Term = Tagged(node.tag, cells[0])
        elif node.kind == "list":
            result = TermList(cells)
        elif node.kind == "cons":
            result = TermList(cells[:1], cells[1])
        else:
            raise ValueError(f"Unknown Construct kind: {node.kind!r}")

        step = StepRecord(
            address=address,
            kind="literal",
            expression=node.spelling,
            value_display=display_term(result),
            value_json=serialize_term(result),
        )
        return result, self._record_step(step)

    def _eval_make_record(
        self,
        node: MakeRecord,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        """Open an object: its kind is known, everything in it stays closed."""
        written_out = _written_out(node.obj_id, env)
        name = Thunk(
            label=self._spell(node.obj_id, env),
            compute=self._closed(lambda: self._eval(node.obj_id, env, f"{address}/id")),
            on_open=self._on_open,
            part_of=(address, NAME_SLOT),
            plain=written_out,
            literal=written_out,
            among=self._evaluating,
        )
        record_val = self._build_object(node.ctor, name, address, node.field_overrides, env, node.base)
        return self._record_object(record_val, node.spelling or f"new {node.ctor}({name.label})")

    def _record_object(self, obj: RecordValue, expression: str) -> tuple[Term, str]:
        self.journal.append(("object", obj.admission_step))
        return obj, self._record_step(
            StepRecord(
                address=obj.admission_step,
                kind="construct",
                expression=expression,
                value_display=display_term(obj),
                value_json=serialize_term(obj),
                ctor=obj.ctor,
                obj_id=obj.called,
                allocated_fields=obj.all_field_names(),
                admission_steps=obj.all_admission_steps(),
            )
        )

    def _build_object(
        self,
        ctor: str,
        name: Thunk,
        address: str,
        given: Sequence[tuple[str, IR]],
        env: Mapping[str, Thunk],
        base_ir: Optional[IR],
        self_box: Optional[list[RecordValue]] = None,
    ) -> RecordValue:
        """An object with its slots closed.

        ``self_box`` is set for the object of the more general kind inside
        another: its slots then ask about the outer object.
        """
        decl = self.compiled.records[ctor]
        chain = self.compiled.record_chain(ctor)
        supplied = dict(given)
        captured = dict(env)
        obj = RecordValue(
            ctor=ctor,
            name=name,
            fields={},
            admission_step=address,
            kinds=tuple(d.name for d in reversed(chain)),
            base_fields=self.compiled.all_fields_of(decl.extends) if decl.extends is not None else (),
            base_given=base_ir is not None,
            entailed_fields=tuple(dict.fromkeys(e for d in chain for e in d.entails)),
            _field_order=decl.fields,
            _self_box=self_box if self_box is not None else [],
        )
        for fname in decl.fields:
            obj.fields[fname] = self._slot(obj, fname, supplied.get(fname), captured)

        if decl.extends is not None:
            passed_on = tuple((f, ir) for f, ir in given if f not in decl.fields)
            checked = _Frame()

            def on_open(cell: Thunk) -> None:
                self._on_open(cell)
                # Whoever opens it, now or later, relies on what was asked of it.
                frame = self._frames[-1]
                frame.opened += [step for step in checked.opened if step not in frame.opened]
                for recovery in checked.recovered:
                    frame.note(replace(recovery, entry=frame.matching))

            obj.base = Thunk(
                label=f"{decl.extends}({name.label})" if base_ir is None else self._spell(base_ir, captured),
                compute=self._closed(
                    lambda: self._open_base(obj, decl.extends, passed_on, captured, base_ir, checked)
                ),
                on_open=on_open,
                part_of=(address, BASE_SLOT),
                among=self._evaluating,
            )
        return obj

    def _slot(
        self, obj: RecordValue, fname: str, given: Optional[IR], env: Mapping[str, Thunk],
    ) -> Thunk:
        """The closed cell of one slot: a value given with the object, else its headword."""
        place = f"{obj.admission_step}.{fname}"
        part_of = (obj.admission_step, fname)
        if given is not None:
            return self._make_thunk(given, env, place, part_of=part_of)
        name = obj.called
        # A headword answers for a slot when it takes the object and nothing else.
        clauses = self.compiled.entries_by_stem.get(fname)
        if clauses and clauses[0].arity == 1:
            def compute() -> tuple[Term, Optional[str]]:
                # An object of the more general kind inside another asks about the outer one.
                outer = obj._self_box[0]
                itself = Thunk.known(read_term(outer), outer, outer.admission_step, self._on_open)
                with self._working():
                    return self._eval_stem_call(
                        stem=fname,
                        arg_thunks=(itself,),
                        arg_spellings=(outer.called,),
                        call_expr=f"{outer.called}.{fname}",
                        address=place,
                        bypass_field_cache=True,
                    )

            return Thunk(
                f"{name}.{fname}", self._closed(compute), on_open=self._on_open, part_of=part_of,
                among=self._evaluating,
            )
        # The kind declares the slot and no entry says what it is.
        symbol = SymRef(name=f"{name}.{fname}", step_id=obj.admission_step)
        return Thunk(
            f"{name}.{fname}",
            lambda: (symbol, obj.admission_step),
            on_open=self._on_open,
            part_of=part_of,
        )

    def _open_base(
        self,
        obj: RecordValue,
        kind: str,
        given: Sequence[tuple[str, IR]],
        env: Mapping[str, Thunk],
        base_ir: Optional[IR],
        checked: _Frame,
    ) -> tuple[Term, Optional[str]]:
        """Open the object of the more general kind that ``obj`` was made over.

        ``checked`` gets what had to be opened and asked to tell whether a
        supplied one is of ``kind``.
        """
        assert isinstance(obj.name, Thunk)
        if base_ir is None:
            with self._working():
                inner = self._build_object(
                    kind, obj.name, f"{obj.admission_step}/base/{kind}", given, env, None,
                    self_box=obj._self_box,
                )
                return self._record_object(inner, f"new {kind}({obj.name.label})")

        value, step_id = self._eval(base_ir, env, f"{obj.admission_step}/base")
        if is_halt(value):
            return value, step_id
        if isinstance(value, (SymRef, SymOp)):
            return unknown_form(value), step_id
        checked.opened, checked.recovered = [], []
        self._frames.append(checked)
        try:
            told, asked = value.is_a(kind) if isinstance(value, RecordValue) else (False, ())
        finally:
            self._frames.pop()
        if not isinstance(told, bool):
            return told, step_id
        if not told or len(asked) > 1:
            # Its own kind did not tell, or it is of the wrong one.
            for item in asked:
                checked.note(RecoveryRecord(item.admission_step, "kind" if told else "not-kind", kind))
        if not told:
            actual = value.ctor if isinstance(value, RecordValue) else type(value).__name__
            return DomainInapplicable(
                headword=obj.ctor,
                args=(obj.called,),
                expected_ctor=kind,
                actual_ctor=actual,
                reason=f"{obj.ctor} requires base {kind}, got {actual}",
            ), step_id
        return (self._with_slots(value, dict(given), env, obj.admission_step) if given else value), step_id

    def _with_slots(
        self, base: RecordValue, given: Mapping[str, IR], env: Mapping[str, Thunk], place: str,
    ) -> RecordValue:
        """``base`` with some slots given anew. ``base`` itself is not changed."""
        here = {f: ir for f, ir in given.items() if f in base.fields}
        below = {f: ir for f, ir in given.items() if f not in base.fields}
        fields = dict(base.fields)
        for fname, ir_node in here.items():
            fields[fname] = self._make_thunk(
                ir_node, env, f"{place}/given.{fname}", part_of=(base.admission_step, fname)
            )
        inner = base.base
        if below and inner is not None:
            under = inner

            def compute() -> tuple[Term, Optional[str]]:
                value, origin, _ = under.force()
                if isinstance(value, RecordValue):
                    value = self._with_slots(value, below, env, place)
                return value, origin

            inner = Thunk(
                under.label, compute, on_open=under.on_open, part_of=under.part_of, among=self._evaluating,
            )
        return RecordValue(
            ctor=base.ctor, name=base.name, fields=fields, admission_step=base.admission_step,
            base=inner, kinds=base.kinds, base_fields=base.base_fields, base_given=base.base_given,
            entailed_fields=base.entailed_fields, _field_order=base._field_order,
            _self_box=base._self_box,
        )

    def _eval_field_access(
        self,
        node: FieldAccess,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        """Read a slot. The object has to be opened for it."""
        expression = self._spell(node, env)
        target_val, target_step = self._eval(node.target, env, f"{address}/obj")
        self._frames[-1].opened.append(target_step)
        if is_halt(target_val):
            return self._halt(address, expression, target_val)
        if not isinstance(target_val, RecordValue):
            return self._halt(address, expression, DomainInapplicable(
                headword=node.field,
                args=(read_term(target_val),),
                expected_ctor=node.expected_ctor or "Record",
                actual_ctor=type(target_val).__name__,
                reason=f"Cannot project field {node.field!r} from non-record {read_term(target_val)!r}",
            ))

        field_thunk, asked = self._look_up(target_val, node.field)
        if field_thunk is None:
            self._note_no_slot(asked, node.field)
            return self._halt(address, expression, DomainInapplicable(
                headword=node.field,
                args=(target_val.called,),
                expected_ctor=node.expected_ctor or f"Record with field {node.field}",
                actual_ctor=target_val.ctor,
                reason=f"{target_val.ctor}({target_val.called}) does not carry field {node.field!r}",
            ))

        val, origin, was_cached = field_thunk.force()
        self._pass(address, origin)
        step = StepRecord(
            address=address,
            kind="field",
            expression=node.spelling,
            value_display=display_term(val),
            value_json=serialize_term(val),
            target_step=origin if was_cached else None,
            admission_steps=tuple(obj.admission_step for obj in asked),
        )
        return val, self._record_step(step)

    def _look_up(self, obj: RecordValue, slot: str) -> tuple[Optional[Thunk], tuple[RecordValue, ...]]:
        """As ``lookup_field``, and nothing is opened for a slot that no kind declares."""
        return obj.lookup_field(slot) if slot in self._slots else (None, (obj,))

    def _eval_call(
        self,
        node: Call,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        # A headword without arguments means one thing for the whole run. Its
        # place is its own name, whichever wording asks for it first.
        if self.compiled.spelled is not None:
            return self._eval_spelled_call(node, address)
        if not node.args:
            cell = self._zero_arg_cache.get(node.stem)
            if cell is None:
                place = node.stem if node.stem != QUESTION else f"{QUESTION}()"

                def compute() -> tuple[Term, Optional[str]]:
                    with self._working():
                        return self._eval_stem_call(
                            stem=node.stem,
                            arg_thunks=(),
                            arg_spellings=(),
                            call_expr=node.stem,
                            address=place,
                            bypass_field_cache=False,
                        )

                cell = Thunk(
                    node.stem, self._closed(compute, route=()), on_open=self._on_open, among=self._evaluating,
                )
                self._zero_arg_cache[node.stem] = cell
            val, origin, _ = cell.force()
            if isinstance(val, OpenDemand) and val.reason == "cycle" and origin is None:
                return self._halt(address, node.stem, val)
            self._pass(address, origin)
            return val, self._record_step(
                StepRecord(
                    address=address,
                    kind="link",
                    expression=node.spelling or node.stem,
                    value_display=display_term(val),
                    value_json=serialize_term(val),
                    target_step=origin,
                )
            )

        arg_thunks = tuple(
            self._make_thunk(arg, env, f"{address}/a{i}")
            for i, arg in enumerate(node.args)
        )
        return self._eval_stem_call(
            stem=node.stem,
            arg_thunks=arg_thunks,
            arg_spellings=tuple(cell.label for cell in arg_thunks),
            call_expr=self._spell(node, env),
            address=address,
            bypass_field_cache=False,
        )

    def _eval_stem_call(
        self,
        *,
        stem: str,
        arg_thunks: tuple[Thunk, ...],
        arg_spellings: tuple[str, ...],
        call_expr: str,
        address: str,
        bypass_field_cache: bool,
    ) -> tuple[Term, str]:
        clauses = self.compiled.entries_by_stem.get(stem)
        if not clauses:
            return self._halt(
                address, call_expr,
                OpenDemand(residual=call_expr, open_holes=(stem,), reason="missing_entry"),
            )

        # An entry that looks at the object opens it, and an object that has this
        # headword as a slot then answers from the slot. An entry with a plain
        # parameter opens nothing and is used as written, whatever is open already.
        if (
            not bypass_field_cache
            and len(arg_thunks) == 1
            and any(pattern_is_scrutinizing(c.patterns[0]) for c in clauses)
        ):
            v0 = arg_thunks[0].force()[0]
            if is_halt(v0):
                self.demands.add(address)
                return self._halt(address, call_expr, v0)
            if isinstance(v0, RecordValue):
                f_thunk, asked = self._look_up(v0, stem)
                if f_thunk is None:
                    # The entries are matched against ``v0`` itself below.
                    self._note_no_slot(asked[1:], stem)
                else:
                    f_val, f_origin, _ = f_thunk.force()
                    if isinstance(f_val, OpenDemand) and f_val.reason == "cycle":
                        return self._halt(address, call_expr, f_val)
                    self._pass(address, f_origin)
                    return f_val, self._record_step(
                        StepRecord(
                            address=address,
                            kind="link",
                            expression=call_expr,
                            value_display=display_term(f_val),
                            value_json=serialize_term(f_val),
                            target_step=f_origin,
                            admission_steps=tuple(obj.admission_step for obj in asked),
                        )
                    )

        self.demands.add(address)
        # Which entries fit. All are tried, because a choice between several has
        # to be offered; each opens only what its own match reaches.
        matching: list[tuple[CompiledEntry, dict[str, Thunk]]] = []
        ctor_mismatches: list[tuple[tuple[Union[int, str], ...], str, str]] = []
        stuck: list[_MatchStuck] = []
        looked_at: set[Thunk] = set()
        for clause in clauses:
            bound: dict[str, Thunk] = {}
            self._frames[-1].matching = clause.entry_id
            try:
                for position, (pat, cell) in enumerate(zip(clause.patterns, arg_thunks)):
                    self._match_pattern(pat, cell, bound, clause.entry_id, (position,), looked_at)
                matching.append((clause, bound))
            except _MatchFailure as failure:
                if failure.ctor_mismatch is not None:
                    ctor_mismatches.append((failure.at, *failure.ctor_mismatch))
            except _MatchStuck as problem:
                stuck.append(problem)
            finally:
                self._frames[-1].matching = ""
        if stuck:
            # Until these are known it is not known which entries fit. The one
            # reported is the first in the call, whatever the order of the entries.
            first = min(stuck, key=lambda s: (isinstance(s.halt, Waiting), s.at))
            for problem in stuck:
                if isinstance(problem.halt, Waiting):
                    self.waited_for.add(problem.halt.place)
            return self._halt(address, call_expr, first.halt)
        matching = [
            (clause, {
                name: cell.seen_by_form() if cell in looked_at and not cell.is_text else cell
                for name, cell in bound.items()
            })
            for clause, bound in matching
        ]

        if not matching:
            if ctor_mismatches:
                # Of the first argument that was of the wrong kind, whatever the order of the entries.
                first_at = min(at for at, _, _ in ctor_mismatches)
                there = sorted({(expected, got) for at, expected, got in ctor_mismatches if at == first_at})
                expected_ctors = " | ".join(expected for expected, _ in there)
                actual_ctor = there[0][1]
                return self._halt(address, call_expr, DomainInapplicable(
                    headword=stem,
                    args=arg_spellings,
                    expected_ctor=expected_ctors,
                    actual_ctor=actual_ctor,
                    reason=f"{stem} requires {expected_ctors}, got {actual_ctor}",
                ))
            return self._halt(
                address, call_expr,
                OpenDemand(residual=call_expr, open_holes=(stem,), reason="no_matching_clause"),
            )

        return self._apply_entry(stem, clauses, matching, call_expr, address)

    def _eval_spelled_call(self, node: Call, address: str) -> tuple[Term, str]:
        """A call written with underscores. Its arguments are spellings: none is
        opened to find what fits, and the same call at two places is two demands.
        """
        spelled = self.compiled.spelled
        assert spelled is not None
        call = node.spelling
        clauses = self.compiled.entries_by_stem.get(node.stem, ())
        fitting = spelled.fitting(call)
        matching: list[tuple[CompiledEntry, dict[str, Thunk]]] = [
            (clause, {}) for clause in clauses if clause.index in fitting
        ]
        if not matching:
            return self._halt(
                address, call,
                OpenDemand(residual=call, open_holes=(node.stem,), reason="no_matching_clause"),
            )
        return self._apply_entry(node.stem, clauses, matching, call, address)

    def _apply_entry(
        self,
        stem: str,
        clauses: tuple[CompiledEntry, ...],
        matching: list[tuple[CompiledEntry, dict[str, Thunk]]],
        call_expr: str,
        address: str,
    ) -> tuple[Term, str]:
        """Use one of the entries that fit, and evaluate its definition."""
        # Filter to maximally specific matching clauses: e.g. LitPat(0) shadows VarPat(n),
        # while equal-specificity law-house alternatives ([corner] vs [wall]) all survive to Pick.
        fitting = tuple(m[0] for m in matching)
        if len(matching) > 1 and self.prefers_specific:
            maximal = [
                m
                for m in matching
                if not any(
                    self._clause_strictly_more_specific(other[0], m[0])
                    for other in matching
                    if other[0].index != m[0].index
                )
            ]
            if maximal:
                matching = maximal

        matching_entries = tuple(m[0] for m in matching)
        self.demand = call_expr
        chosen_entry, pick_effect = self.handler.pick(
            address=address,
            stem=stem,
            all_clauses=clauses,
            matching_clauses=matching_entries,
        )
        if chosen_entry is None:
            return self._halt(address, call_expr, Waiting(address))
        chosen_env = next(env for entry, env in matching if entry.index == chosen_entry.index)

        if len(matching_entries) > 1:
            choice_kind = "judged"
        elif len(clauses) > 1:
            choice_kind = "forced"
        else:
            choice_kind = "only"

        if len(self._active_calls) >= self.max_call_depth:
            raise TooDeep(
                f"{_shortened(call_expr)!r} would be more than {self.max_call_depth} entries inside one another"
            )

        spelled = self.compiled.spelled
        if spelled is not None:
            text = spelled.text(chosen_entry.index, call_expr)
            body: IR = replace(spelled.read(text), entry_id=chosen_entry.entry_id, spelling=text)
            actuals = binding_pairs = spelled.bindings(chosen_entry.index, call_expr)
        else:
            body = chosen_entry.ir_body
            text = self._spell(body, chosen_env)
            actuals = tuple((name, cell.label) for name, cell in chosen_env.items())
            binding_pairs = ()

        self.journal.append(("entry", address))
        self._active_calls.append(call_expr)
        led_here = (*self.route, *self._frames[-1].opened, f"choice:{address}")
        try:
            with self._on_route(tuple(dict.fromkeys(led_here))):
                result_val, body_step = self._eval(
                    body, chosen_env, f"{address}/{chosen_entry.entry_id}"
                )
        finally:
            self._active_calls.pop()

        self._pass(address, body_step)
        # What each parameter stood for. Parameters nothing opened stay closed here too.
        binding_pairs = binding_pairs or tuple(
            (name, display_term(cell.value) if cell.state == "forced" and cell.value is not None
             else f"<unforced:{cell.label}>")
            for name, cell in chosen_env.items()
        )
        eu = EntryUseRecord(
            index=chosen_entry.index,
            stem=stem,
            label=chosen_entry.label,
            role=chosen_entry.role,
            entry_line=chosen_entry.raw_entry.raw_line,
            source_line=chosen_entry.source_line,
            all_clauses=tuple((c.index, c.label) for c in clauses),
            matching_candidates=tuple((c.index, c.label) for c in matching_entries),
            choice_kind=choice_kind,
            bindings=binding_pairs,
            actuals=actuals,
            text=text,
            less_specific=tuple(c.index for c in fitting if c not in matching_entries),
        )
        step = StepRecord(
            address=address,
            kind="call",
            expression=call_expr,
            value_display=display_term(result_val),
            value_json=serialize_term(result_val),
            dependencies=(body_step,),
            effect=pick_effect,
            entry_use=eu,
        )
        return result_val, self._record_step(step)

    def _match_pattern(
        self, pat: Pattern, cell: Cell, bound: dict[str, Thunk], entry_id: str,
        at: tuple[int, ...], looked_at: set[Thunk], origin: Optional[str] = None,
    ) -> None:
        """Match one argument, opening it only if the pattern looks at it.

        Raises ``_MatchFailure`` when its form rules the entry out and
        ``_MatchStuck`` when its form is not known. ``at`` is where in the call
        it stands and ``looked_at`` collects the cells opened. ``origin`` is
        the step that gave a part which is not a cell of its own.
        """
        if isinstance(pat, VarPat):
            bound[pat.name] = (
                cell if isinstance(cell, Thunk)
                else Thunk.known(read_term(cell), cell, origin, self._on_open)
            )
            return

        if isinstance(cell, Thunk):
            val, origin, _ = cell.force()
            looked_at.add(cell)
        else:
            val = cell
        if is_halt(val):
            raise _MatchStuck(val, at)
        if isinstance(val, (SymRef, SymOp, ConditionalBranch)):
            # No entry says what it is, or which of two it is, so it neither fits nor fails to fit.
            raise _MatchStuck(unknown_form(val), at)

        if isinstance(val, RecordValue) and not isinstance(pat, RecordPat):
            self._frames[-1].note(
                RecoveryRecord(val.admission_step, "ruled-out", format_pattern(pat), entry_id)
            )
            raise _MatchFailure()

        if isinstance(pat, LitPat):
            if isinstance(val, Scalar) and type(val.value) is type(pat.value) and val.value == pat.value:
                return
            if isinstance(val, Atom) and isinstance(pat.value, str) and val.name == pat.value:
                return
            raise _MatchFailure()

        if isinstance(pat, EmptyListPat):
            if isinstance(val, TermList) and val.is_empty:
                return
            raise _MatchFailure()

        if isinstance(pat, ConsPat):
            if isinstance(val, TermList) and not val.is_empty:
                head, tail = val.uncons()
                self._match_pattern(pat.head, head, bound, entry_id, (*at, 0), looked_at, origin)
                self._match_pattern(pat.tail, tail, bound, entry_id, (*at, 1), looked_at, origin)
                return
            raise _MatchFailure()

        if isinstance(pat, TagPat):
            if isinstance(val, Tagged) and val.tag == pat.tag:
                self._match_pattern(pat.inner, val.value, bound, entry_id, (*at, 0), looked_at, origin)
                return
            raise _MatchFailure()

        if isinstance(pat, RecordPat):
            if not isinstance(val, RecordValue):
                raise _MatchFailure(ctor_mismatch=(pat.ctor, type(val).__name__), at=at)
            told, asked = val.is_a(pat.ctor)
            if not isinstance(told, bool):
                raise _MatchStuck(told, at)
            for obj in asked:
                self._frames[-1].note(
                    RecoveryRecord(obj.admission_step, "kind" if told else "ruled-out", pat.ctor, entry_id)
                )
            if not told:
                raise _MatchFailure(ctor_mismatch=(pat.ctor, val.ctor), at=at)
            if pat.bind_name:
                bound[pat.bind_name] = Thunk.known(
                    read_term(val), val, origin or val.admission_step, self._on_open
                )
            order = self.compiled.all_fields_of(pat.ctor)
            for fname, fpat in pat.field_pats:
                if isinstance(fpat, VarPat) and fname not in val.fields and fname in val.base_fields:
                    # Naming a slot of the more general object does not open that object.
                    bound[fpat.name] = self._named_slot(val, fname)
                    continue
                # By its name too: slots of two kinds can have the same number.
                slot_at = (*at, order.index(fname) if fname in order else len(order), fname)
                cell_of, asked = self._look_up(val, fname)
                try:
                    if cell_of is None:
                        self._note_no_slot(asked, fname)
                        raise _MatchFailure(ctor_mismatch=(f"{pat.ctor}.{fname}", val.ctor), at=slot_at)
                    if cell_of.no_object:
                        # Then it is not known whether it has the slot, also where that is only named.
                        assert cell_of.value is not None
                        raise _MatchStuck(cell_of.value, slot_at)
                    self._match_pattern(fpat, cell_of, bound, entry_id, slot_at, looked_at)
                except _MatchFailure:
                    for obj in asked:
                        self._frames[-1].note(
                            RecoveryRecord(obj.admission_step, "ruled-out", format_pattern(pat), entry_id)
                        )
                    raise
            return

        raise TypeError(f"Unknown pattern: {pat!r}")

    def _ctor_extends_or_eq(self, child: str, base: str) -> bool:
        cur: Optional[str] = child
        while cur is not None:
            if cur == base:
                return True
            decl = self.compiled.records.get(cur)
            cur = decl.extends if decl is not None else None
        return False

    def _pattern_at_least_as_specific(self, a: Pattern, b: Pattern) -> bool:
        if isinstance(b, VarPat):
            return True
        if isinstance(a, VarPat):
            return False
        if isinstance(a, LitPat) and isinstance(b, LitPat):
            return type(a.value) is type(b.value) and a.value == b.value
        if isinstance(a, EmptyListPat) and isinstance(b, EmptyListPat):
            return True
        if isinstance(a, ConsPat) and isinstance(b, ConsPat):
            return self._pattern_at_least_as_specific(a.head, b.head) and self._pattern_at_least_as_specific(
                a.tail, b.tail
            )
        if isinstance(a, TagPat) and isinstance(b, TagPat):
            return a.tag == b.tag and self._pattern_at_least_as_specific(a.inner, b.inner)
        if isinstance(a, RecordPat) and isinstance(b, RecordPat):
            if not self._ctor_extends_or_eq(a.ctor, b.ctor):
                return False
            a_fields = dict(a.field_pats)
            for fname, bfpat in b.field_pats:
                if fname not in a_fields:
                    return False
                if not self._pattern_at_least_as_specific(a_fields[fname], bfpat):
                    return False
            return True
        return False

    def _clause_strictly_more_specific(self, a: CompiledEntry, b: CompiledEntry) -> bool:
        if len(a.patterns) != len(b.patterns):
            return False
        a_ge_b = all(self._pattern_at_least_as_specific(pa, pb) for pa, pb in zip(a.patterns, b.patterns))
        if not a_ge_b:
            return False
        b_ge_a = all(self._pattern_at_least_as_specific(pb, pa) for pa, pb in zip(a.patterns, b.patterns))
        return not b_ge_a

    def _named_slot(self, obj: RecordValue, slot: str) -> Thunk:
        """A slot of the more general object, as a pattern names it: that object stays closed."""
        def read() -> tuple[Term, Optional[str]]:
            cell, _ = obj.lookup_field(slot)
            assert cell is not None
            value, origin, _ = cell.force()
            return value, origin

        def on_open(cell: Thunk) -> None:
            # Whoever opens it recovers the slot, whether or not it was open already.
            self._on_open(cell)
            read()

        return Thunk(f"{obj.called}.{slot}", self._closed(read), on_open=on_open, among=self._evaluating)

    def _eval_residue(
        self,
        node: Residue,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        opened: dict[int, Term] = {}
        # With underscores a definition of this wording is prose like any other.
        conditional = (
            node.template == CONDITIONAL and len(node.holes) == 3 and self.compiled.spelled is None
        )
        # The automatic readers take a whole value into a wording. A wording that
        # is only a headword, and the sides of a conditional, just pass it on. What
        # is asked of a wall, or claimed by an [entail] entry, names it.
        reads_whole = getattr(self.handler, "reads_whole_values", True)
        named = reads_whole and (node.is_wall or node.is_entail)
        passes_on = node.template == "□" and len(node.holes) == 1 and not named

        def hole(idx: int, hole_ir: IR) -> Hole:
            def open_hole(instead: Optional[IR] = None, because: tuple[str, ...] = ()) -> Term:
                if idx not in opened:
                    # The side of a conditional is there because of its condition.
                    led = (holes[0].step,) if conditional and idx > 0 and holes[0].step else ()
                    with self._on_route(tuple(dict.fromkeys((*self.route, *led, *because)))):
                        val, step_id = self._eval(instead or hole_ir, env, f"{address}/h{idx}")
                    self._frames[-1].opened.append(step_id)
                    this.step = step_id
                    if reads_whole and not passes_on and not (conditional and idx > 0):
                        val = whole(val)
                    opened[idx] = val
                return opened[idx]

            cell = env[hole_ir.name] if isinstance(hole_ir, Var) else None
            this = Hole(self._spell(hole_ir, env), hole_ir, cell, open_hole, _values_from(hole_ir, env))
            return this

        holes = [hole(i, h) for i, h in enumerate(node.holes)]

        def admissions() -> tuple[str, ...]:
            return tuple(dict.fromkeys(
                place for val in opened.values() if isinstance(val, RecordValue)
                for place in val.all_admission_steps()
            ))

        # Declarative [entail] entry: force holes, gather upstream entries & WHNF admissions,
        # and emit a first-class EntailedConsequence without external I/O. For a
        # reader who opens and answers wordings it is a wording like any other.
        if node.is_entail and reads_whole:
            from .effects import render_template
            from .outcomes import EntailedConsequence

            filled: dict[int, str] = {}
            upstream_entries: list[str] = []
            upstream_witness: list[str] = []
            for idx, open_hole in enumerate(holes):
                val = open_hole()
                if is_halt(val):
                    step = StepRecord(
                        address=address,
                        kind="halt",
                        expression=node.spelling or node.template,
                        value_display=display_term(val),
                        value_json=serialize_term(val),
                        stimulus=render_template(node.template, filled),
                        template=node.template,
                        forced_holes=tuple(range(idx + 1)),
                        admission_steps=admissions(),
                    )
                    return val, self._record_step(step)
                self.note_shown(val)
                if isinstance(val, EntailedConsequence):
                    filled[idx] = val.proposition
                    upstream_entries.extend(val.via_entries)
                    upstream_witness.extend(val.witness_steps)
                elif isinstance(val, RecordValue):
                    filled[idx] = val.obj_id
                elif isinstance(val, Atom):
                    filled[idx] = val.name
                else:
                    filled[idx] = display_term(val)

            prop = render_template(node.template, filled)
            ent = EntailedConsequence(
                proposition=prop,
                witness_steps=tuple(dict.fromkeys([address, *admissions(), *upstream_witness])),
                via_entries=tuple(dict.fromkeys(e for e in (node.entry_id, *upstream_entries) if e)),
            )
            step = StepRecord(
                address=address,
                kind="residue",
                expression=node.spelling or node.template,
                value_display=display_term(ent),
                value_json=serialize_term(ent),
                effect=EffectTag(kind="pure", detail="entailment"),
                stimulus=prop,
                template=node.template,
                forced_holes=tuple(range(len(holes))),
                admission_steps=admissions(),
            )
            return ent, self._record_step(step)

        outcome = self.handler.reduce(
            address=address,
            template=node.template,
            hole_thunks=holes,
            hole_spellings=[h.spelling or f"h{i}" for i, h in enumerate(node.holes)],
            is_wall=node.is_wall,
            entry_id=node.entry_id,
        )

        if not passes_on:
            for idx, val in opened.items():
                if not (conditional and idx > 0):
                    self.note_shown(val)

        if node.is_wall:
            step_kind = "wall"
        elif outcome.branch_chosen is not None:
            step_kind = "branch"
        else:
            step_kind = "residue"

        step = StepRecord(
            address=address,
            kind=step_kind,
            expression=node.spelling or node.template,
            value_display=display_term(outcome.value),
            value_json=serialize_term(outcome.value),
            effect=outcome.effect,
            stimulus=outcome.stimulus,
            reply=outcome.reply_text,
            template=node.template,
            forced_holes=outcome.forced_holes,
            branch_chosen=outcome.branch_chosen,
            admission_steps=admissions(),
        )
        return outcome.value, self._record_step(step)


def verify_replay(
    compiled: CompiledDictionary, record: DerivationRecord, *, max_call_depth: int = 250,
    prefers_specific: bool = True,
) -> bool:
    """Re-execute ``record.questions`` under a read-only Option-A ReplayHandler.

    Raises ``ReplayMismatchError`` if any step address, candidate set, stimulus,
    or final answer diverges. Returns ``True`` when replay matches bit-for-bit.
    The limit and the rule for which entries are offered are those of the run.
    """
    replay_vm = VDMachine(
        compiled, ReplayHandler(record), max_call_depth=max_call_depth, prefers_specific=prefers_specific,
    )
    replay_result = replay_vm.run([q.question for q in record.questions], verify=False)
    for orig_q, new_q in zip(record.questions, replay_result.record.questions):
        if orig_q.answer_display != new_q.answer_display:
            raise ReplayMismatchError(
                f"Replay answer mismatch for {orig_q.question!r}: "
                f"recorded {orig_q.answer_display!r}, got {new_q.answer_display!r}"
            )
    return True


def run_program(
    source_or_compiled: Union[str, CompiledDictionary],
    questions: Sequence[str],
    *,
    handler: Optional[EffectHandler] = None,
    name: str = "unnamed",
    edition: str = "draft",
    verify: bool = True,
) -> RunResult:
    """Convenience entry point: compile (if needed), execute, and replay-verify."""
    compiled = (
        compile_dictionary(source_or_compiled, name=name, edition=edition)
        if isinstance(source_or_compiled, str)
        else source_or_compiled
    )
    active_handler = handler if handler is not None else AutoHandler()
    vm = VDMachine(compiled, active_handler)
    return vm.run(questions, verify=verify)
