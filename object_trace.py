"""A trace run by the evaluator, answered by a person, an AI or a tool.

The evaluator (``vd_compiler``) holds every object, list and headword closed
until something needs it. Here it runs a question, and whoever works the trace
says which headwords to open and which to leave, which entry to use where
several fit, and what each wording comes to. They can work anywhere, in any
order.

An ``ObjectTrace`` is a theory, a question and a log of acts. The log only
grows. The state is a function of the acts that still stand: after each act the
evaluator runs again from the question, reading them. Setting one aside also
sets aside every act that rested on it, and none of them comes back by itself.

See ``specs/2026-12-22-objects-by-need.md``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import json
import re
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Sequence

from application import HeadwordCall
from demand import EntryUse, Responder
from prediction_set import (
    Classification, IssuedObjectResult, ObjectPredictionSet, OpenedObject, Prediction, Recovery,
    SharedValue, StepEvidence, step_statement,
)
from vd_compiler.effects import EffectTag, ReduceResult
from vd_compiler.ir import Branch, Call, CompiledEntry, Construct, Lit, Residue
from vd_compiler.terms import (
    BOX, Cell, OpenDemand, RecordValue, Scalar, Tagged, Term, TermList, Thunk, Waiting, display_term, is_halt,
    unknown_form,
)
from vd_compiler.theory import Theory, has_form, parse_value
from vd_compiler.vm import CONDITIONAL, QUESTION as ROOT, Hole, VDMachine


FORMAT = "vd-object-trace"
VERSION = 1
ACT_KINDS = ("open", "leave", "supply", "choose", "answer", "reopen", "issue")
# An entry that the form of a demand settled, with nobody asked.
EVALUATOR = Responder("tool", "evaluator")
_CLAIM_OF_ACT = {
    "leave": "left_unexpanded", "supply": "supplied_input", "answer": "meaning_preservation",
}


@dataclass(frozen=True)
class Act:
    """One thing done to a trace. ``target`` is the act that ``reopen`` sets aside."""

    kind: str
    place: str = ""
    parts: tuple[str, ...] = ()
    text: str = ""
    entry: Optional[int] = None
    target: Optional[int] = None
    by: Optional[Responder] = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if k in ("kind", "by") or v not in ("", (), None)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Act":
        return cls(**{
            **data, "parts": tuple(data.get("parts", ())),
            "by": Responder(**data["by"]) if data.get("by") else None,
        })


@dataclass(frozen=True)
class Part:
    """Something named in a wording that is, or was, closed.

    ``name`` is its position, such as ``0``, or ``0.1`` for a member of a list
    shown there. ``state`` is ``closed``, ``open``, ``left``, or ``waiting``
    when it was opened and cannot go on until ``waits_for`` is answered.
    """

    name: str
    text: str
    state: str
    waits_for: Optional[str] = None


@dataclass(frozen=True)
class Place:
    """A place in the trace: a wording, or a choice between entries that fit.

    ``text`` is the wording with its headwords as they stand, before any
    answer, or the demand several entries fit. ``ready`` says every headword in
    it is dealt with, so it can be answered. ``needed`` says something cannot go
    on until it is. ``stopped`` is why it has no value, when it cannot have one.
    """

    place: str
    kind: str
    text: str
    parts: tuple[Part, ...] = ()
    ready: bool = False
    needed: bool = False
    answers: tuple[str, ...] = ()
    left: tuple[str, ...] = ()
    candidates: tuple[int, ...] = ()
    chosen: Optional[int] = None
    stopped: str = ""

    @property
    def closed(self) -> tuple[Part, ...]:
        return tuple(part for part in self.parts if part.state == "closed")

    @property
    def now(self) -> str:
        """The wording as it reads now, its last answer included."""
        return self.answers[-1] if self.answers else self.text


@dataclass(frozen=True)
class _Shown:
    """How the value of a place reads. ``left`` are the headwords it names in braces.

    ``halt`` is why it cannot be read, when something opened in it has no
    value. The value itself does not change with that: a list is still a list.
    """

    text: str
    left: tuple[str, ...] = ()
    ready: bool = True
    answered: bool = False
    # Objects it shows that are passed on with it, to be noted where they are read.
    objects: tuple[RecordValue, ...] = ()
    halt: Optional[Term] = None


class _Reader:
    """Answers the evaluator from the acts that stand, and notes the state."""

    name = "trace"
    reads_whole_values = False

    def __init__(self, theory: Theory, acts: Mapping[int, Act], given: Mapping[int, Any]) -> None:
        self.theory, self.acts = theory, acts
        self.given = dict(given)  # what each answer or choice was given for
        self.at: dict[str, list[tuple[int, Act]]] = {}
        for number in sorted(acts):
            self.at.setdefault(acts[number].place, []).append((number, acts[number]))
        self.places: dict[str, Place] = {}
        self.shown: dict[str, _Shown] = {}
        self.values: dict[str, Term] = {}  # what each wording came to
        self.read: set[tuple[str, str]] = set()  # a wording, and a step it shows as that step reads
        self.named: dict[str, list[str]] = {}  # a wording, and what made the values its left headwords name
        self.routes: dict[str, tuple[str, ...]] = {}
        self.opened_for: dict[str, tuple[str, ...]] = {}
        self.used: dict[str, list[int]] = {}
        self.opened_by: dict[int, str] = {}  # open or supply act -> the step it opened
        self.needed: set[str] = set()
        self.machine: VDMachine

    def _use(self, place: str, number: int) -> None:
        self.used.setdefault(place, []).append(number)

    # ── Which entry ─────────────────────────────────────────────────

    def pick(
        self, address: str, stem: str, all_clauses: tuple[CompiledEntry, ...],
        matching_clauses: tuple[CompiledEntry, ...],
    ) -> tuple[Optional[CompiledEntry], EffectTag]:
        self.opened_for[address] = self.machine.opened_here
        self.routes[address] = (*self.machine.route, *self.machine.opened_here)
        if len(matching_clauses) == 1:
            return matching_clauses[0], EffectTag(kind="pure")
        demand = self.machine.demand
        candidates = tuple(entry.index for entry in matching_clauses)
        chosen = None
        for number, act in self.at.get(address, ()):
            if act.kind == "choose" and self.given.setdefault(number, (demand, candidates)) == (demand, candidates):
                self._use(address, number)
                chosen = act.entry
        self.places[address] = Place(
            address, "choice", demand, candidates=candidates, chosen=chosen, needed=chosen is None,
        )
        return (
            next((entry for entry in matching_clauses if entry.index == chosen), None),
            EffectTag(kind="pure", detail="chosen"),
        )

    # ── What a wording comes to ─────────────────────────────────────

    def reduce(
        self, address: str, template: str, hole_thunks: Sequence[Hole], hole_spellings: Sequence[str],
        *, is_wall: bool, entry_id: str,
    ) -> ReduceResult:
        self.routes[address] = self.machine.route
        if template == CONDITIONAL and len(hole_thunks) == 3 and self.theory.compiled.spelled is None:
            return self._conditional(address, hole_thunks)

        wording = _Wording(self, address)
        chunks = [chunk.replace(BOX, "□") for chunk in template.split("□")]
        text = chunks[0] + "".join(
            wording.hole(str(i), hole) + tail for i, (hole, tail) in enumerate(zip(hole_thunks, chunks[1:]))
        )
        halt = wording.halt
        left, ready = tuple(dict.fromkeys(wording.left)), wording.ready and halt is None
        stopped = display_term(halt) if halt is not None else ""
        # An entry that is one headword has the value of that headword, whatever has
        # none among the things opened in it: that is only how it reads here.
        if halt is not None and (template != "□" or address == ROOT):
            wording.note_objects()
            self.places[address] = Place(address, "wording", text, tuple(wording.parts), stopped=stopped)
            self.shown[address] = _Shown(stopped)
            return ReduceResult(halt, text, EffectTag(kind="pure"))

        now, answers = text, []
        for number, act in self.at.get(address, ()):
            if act.kind == "answer" and ready and self.given.setdefault(number, now) == now:
                self._use(address, number)
                now, left = act.text, tuple(h for h in left if "{" + h + "}" in act.text)
                answers.append(now)
        self.places[address] = Place(
            address, "wording", text, tuple(wording.parts), ready, answers=tuple(answers), left=left,
            stopped=stopped,
        )
        # A wording that only passes a value on leaves it to be read where it is shown.
        passed_on = template == "□" and address != ROOT and not answers
        if not passed_on:
            wording.note_objects()
        self.shown[address] = _Shown(
            now, left, ready, bool(answers), tuple(wording.objects) if passed_on else (), halt,
        )
        if not answers and template == "□" and wording.value is not None:
            # A wording that is one headword and nothing else has its value.
            value = wording.value
            if isinstance(value, Waiting):
                value = Waiting(value.place, now)
        elif ready and not left and (answers or has_form(parse_value(now))):
            value = parse_value(now)
        else:
            value = Waiting(address, now)
        if not is_halt(value):
            self.values[address] = value
        return ReduceResult(value, text, EffectTag(kind="pure"), reply_text=now if answers else None)

    def _conditional(self, address: str, holes: Sequence[Hole]) -> ReduceResult:
        """The side is taken once the condition is answered with true or false."""
        wording = _Wording(self, address)
        condition = wording.needed(holes[0])
        wording.note_objects()
        text = f"if {condition} then {holes[1].label} otherwise {holes[2].label}"
        value = wording.value
        if isinstance(value, Scalar) and isinstance(value.value, bool):
            side = holes[1] if value.value else holes[2]
            taken = side()
            assert side.step is not None
            self.machine.passes_on[address] = side.step
            return ReduceResult(
                taken, text, EffectTag(kind="pure"), branch_chosen="then" if value.value else "else",
            )
        self.shown[address] = _Shown(text, ready=False)
        assert value is not None
        if is_halt(value) and not isinstance(value, Waiting):
            return ReduceResult(value, text, EffectTag(kind="pure"))
        # Waiting, or answered with something that is neither true nor false.
        source = self.machine.source(holes[0].step or address)
        if not isinstance(value, Waiting) and source not in self.places:
            # No wording that could be answered again: it is not true or false at all.
            self.shown[address] = _Shown(text)
            return ReduceResult(unknown_form(value), text, EffectTag(kind="pure"))
        place = value.place if isinstance(value, Waiting) else source
        self.needed.add(place)
        return ReduceResult(Waiting(place, text), text, EffectTag(kind="pure"))


class _Wording:
    """Works out how one wording reads: what is bare, in braces, or plain text."""

    def __init__(self, reader: _Reader, place: str) -> None:
        self.reader = reader
        self.machine = reader.machine
        self.place = place
        self.parts: list[Part] = []
        self.left: list[str] = []
        self.ready = True
        self.halt: Optional[Term] = None
        self.value: Optional[Term] = None  # of the last hole
        self.objects: list[RecordValue] = []
        self.dealt: dict[str, tuple[int, Act]] = {}
        for number, act in reader.at.get(place, ()):
            if act.kind in ("open", "leave", "supply"):
                self.dealt.update({name: (number, act) for name in act.parts})

    # A person deals with a hole that names a headword, a slot or an object. An
    # expression written in place, such as ``n + 1``, is worded where it stands.

    def note_objects(self) -> None:
        for shown in self.objects:
            self.machine.note_shown(shown)

    def hole(self, name: str, hole: Hole) -> str:
        cell = hole.cell
        if isinstance(hole.node, (Residue, Branch)):
            return self.needed(hole, name)
        if isinstance(hole.node, (Lit, Construct)) or (cell is not None and cell.is_text):
            value = hole()
            text = self.show(value, name)
            self.value = value
            return "{" + text + "}" if isinstance(value, RecordValue) else text
        if cell is not None and cell.by_form:
            return self._opened(name, hole.label, hole(), hole.step)

        def opening(number: int, act: Act) -> tuple[Term, Optional[str]]:
            instead = self.reader.theory.fuller_call(hole.label, act.text) if act.kind == "supply" else None
            return hole(instead, (f"act:{number}",)), hole.step

        return self._closed(name, hole.label, opening, hole.values_from)

    def needed(self, hole: Hole, name: str = "0") -> str:
        """A hole the evaluator opens by itself, shown inside this wording."""
        self.value = value = hole()
        shown = self._shown(hole.step, value)
        if isinstance(value, Waiting):
            if value.text is None:
                self.reader.needed.add(value.place)
        elif is_halt(value):
            self.halt = self.halt or value
        if shown is None:
            if isinstance(value, Waiting):
                self.ready = False
                return hole.label
            text = self.show(value, name)
            self.value = value
            return "{" + text + "}"
        self._take_in(shown)
        inline = isinstance(hole.node, (Residue, Branch)) and not shown.answered
        return shown.text if inline else "{" + shown.text + "}"

    def _shown(self, step: Optional[str], value: Term) -> Optional[_Shown]:
        """How the wording that ``value`` is from reads.

        None if there is none, or if ``value`` is a part taken out of what that
        wording came to: a member of an answered list is not the list.
        """
        source = self.machine.source(step) if step is not None else ""
        if source not in self.reader.shown or self.reader.values.get(source, value) is not value:
            return None
        self.reader.read.add((self.place, step or ""))
        return self.reader.shown[source]

    def _closed(
        self, name: str, label: str, opening: Callable[[int, Act], tuple[Term, Optional[str]]],
        values_from: tuple[str, ...],
    ) -> str:
        """A closed part: bare until it is opened or left, then in braces."""
        if name not in self.dealt:
            self.parts.append(Part(name, label, "closed"))
            self.ready = False
            return label
        number, act = self.dealt[name]
        self.reader._use(self.place, number)
        if act.kind == "leave":
            self.parts.append(Part(name, label, "left"))
            self.left.append(label)
            self.reader.named.setdefault(self.place, []).extend(values_from)
            return "{" + label + "}"
        value, step = opening(number, act)
        if step is not None:
            self.reader.opened_by[number] = step
        return self._opened(name, label, value, step, reads=act.text or label)

    def _opened(
        self, name: str, label: str, value: Term, step: Optional[str], reads: Optional[str] = None,
    ) -> str:
        """``reads`` is how it reads while it waits, if a fuller call was put in."""
        self.value = value
        if isinstance(value, Waiting) and value.text is None:
            self.parts.append(Part(name, label, "waiting", value.place))
            self.reader.needed.add(value.place)
            self.ready = False
            return reads or label
        self.parts.append(Part(name, label, "open"))
        if is_halt(value) and not isinstance(value, Waiting):
            self.halt = self.halt or value
            return "{" + display_term(value) + "}"
        shown = self._shown(step, value)
        if shown is None:
            text = self.show(value, name)
            self.value = value  # and not that of something shown inside it
            return "{" + text + "}"
        self._take_in(shown)
        return "{" + shown.text + "}"

    def _take_in(self, shown: _Shown) -> None:
        self.left += shown.left
        self.objects += shown.objects
        self.ready &= shown.ready
        self.halt = self.halt or shown.halt

    def show(self, value: Term, name: str) -> str:
        """A value to its outermost form, its closed parts dealt with one by one."""
        if isinstance(value, Tagged):
            return f"{value.tag}:{self._cell(value.value, f'{name}.value')}"
        if isinstance(value, RecordValue):
            self.objects.append(value)
            cell = value.name
            if isinstance(cell, Thunk) and cell.is_text:
                return f"{value.ctor}({cell.label})"
            return f"{value.ctor}({self._cell(cell, f'{name}.name')})"
        if not isinstance(value, TermList):
            return display_term(value)
        out: list[str] = []
        while True:
            start = len(out)
            out += [self._cell(item, f"{name}.{start + i}") for i, item in enumerate(value.items)]
            if value.rest is None:
                return "[" + ",".join(out) + "]"
            # The rest of a list, once opened, is shown as more of the same list.
            rest, rest_name = value.rest, f"{name}.rest{len(out)}"
            opened = self.dealt.get(rest_name)
            following = rest.force()[0] if rest.is_text or (opened and opened[1].kind == "open") else None
            if not isinstance(following, TermList):
                if following is not None and not is_halt(following):
                    self.halt = self.halt or OpenDemand(rest.label, (rest.label,), "not_a_list")
                return "[" + ",".join(out) + "|" + self._cell(rest, rest_name) + "]"
            if opened:
                self.parts.append(Part(rest_name, rest.label, "open"))
                self.reader._use(self.place, opened[0])
                if rest.origin_step is not None:
                    self.reader.opened_by[opened[0]] = rest.origin_step
            value = following

    def _cell(self, cell: Cell, name: str) -> str:
        if not isinstance(cell, Thunk):
            return self.show(cell, name)
        if cell.is_text:
            return self.show(cell.force()[0], name)

        def opening(number: int, act: Act) -> tuple[Term, Optional[str]]:
            value, step, _ = cell.force()
            return value, step

        return self._closed(name, cell.label, opening, cell.values_from)


class _State:
    """What the trace comes to with a given set of acts."""

    def __init__(self, trace: "ObjectTrace", acts: Mapping[int, Act], given: Mapping[int, Any]) -> None:
        self.reader = reader = _Reader(trace.theory, acts, given)
        self.machine = machine = VDMachine(
            trace.theory.compiled, reader, prefers_specific=False, max_call_depth=trace.max_depth,
        )
        reader.machine = machine
        self.value, self.root_step = machine.evaluate(trace.wording, ROOT)
        self.steps = machine.steps()
        for step in self.steps.values():
            if isinstance(step.value_json, dict) and step.value_json.get("$open") == "cycle":
                raise ValueError(
                    f"{step.expression!r} cannot be opened there: its value would need itself "
                    f"({step.value_display}). Leave it unexpanded; if it is open already, "
                    "set aside the act that opened it first"
                )
        self.live = {number for numbers in reader.used.values() for number in numbers}
        self.places = {
            name: replace(place, needed=True) if name in reader.needed | machine.waited_for else place
            for name, place in reader.places.items()
        }

    @property
    def root(self) -> Place:
        return self.places[ROOT]

    @property
    def text(self) -> str:
        return self.reader.shown[ROOT].text

    @property
    def complete(self) -> bool:
        return bool(self.root.stopped) or self.root.ready

    def behind(self, start: Iterable[str]) -> tuple[dict[str, bool], set[int], set[str]]:
        """What ``start`` rests on, given as steps, choices or acts.

        The steps whose value was used, the acts, and the demands whose entry
        was used. ``read:<step>`` is for how a step reads and not only its
        value: the parts of a list are dealt with where it is shown, and what
        only used the list does not rest on that. The steps say which it is:
        False where only the value of a wording's one headword was used.
        """
        seen: set[str] = set()
        steps: dict[str, bool] = {}
        acts: set[int] = set()
        entries: set[str] = set()
        stack = list(start)
        while stack:
            item = stack.pop()
            if item.startswith("act:"):
                acts.add(int(item[4:]))
                continue
            if item.startswith("choice:"):
                acts.update(self.reader.used.get(item[7:], ()))
                continue
            mark, reads, item = item, item.startswith("read:"), item.removeprefix("read:")
            if mark in seen or item not in self.steps:
                continue
            seen.add(mark)
            step, used = self.steps[item], self.reader.used.get(item, ())
            wording = self.reader.places.get(item)
            only_value = not reads and step.template == "□" and wording is not None and not wording.answers
            steps[item] = steps.get(item, False) or not only_value
            if only_value:
                acts.update(n for n in used if "0" in self.reader.acts[n].parts)
                stack.append(f"{item}/h0")
            else:
                acts.update(used)
                # An object is relied on where something was recovered from it.
                stack += [recovery.object for recovery in step.recovered]
                passed = self.machine.passes_on.get(item)
                stack += [f"read:{d}" if reads and d == passed else d for d in self.shown_in(item)]
            if step.entry_use is not None:
                entries.add(item)
            made_in = re.match(r"(.*)/E\d+(?=/|\.|$)", item) if step.kind == "construct" else None
            if made_in and made_in[1] not in entries:
                # An object comes from the entry it was made in, whatever that entry's value is.
                entries.add(made_in[1])
                acts.update(self.reader.used.get(made_in[1], ()))
                stack += self.reader.opened_for.get(made_in[1], ())
        return steps, acts, entries

    def shown_in(self, place: str) -> list[str]:
        """What the step at ``place`` depends on, marked where it shows how that reads.

        A headword left unexpanded is shown too, with the values written in it.
        """
        depends = [f"read:{d}" if (place, d) in self.reader.read else d for d in self.steps[place].dependencies]
        return depends + self.reader.named.get(place, [])

    def _led_to(self, act: Act) -> list[str]:
        """What ``act`` was done because of: what led to its place, and what it was done to."""
        start = list(self.reader.routes.get(act.place, ()))
        if act.kind == "answer":
            start += self.shown_in(act.place)
        # A part of what a hole shows, such as a member of a list, is there because of that value.
        start += [f"{act.place}/h{name.split('.')[0]}" for name in act.parts if "." in name]
        # And because of what each opened part that it stands in came to.
        return start + [
            self.reader.opened_by[n] for n in self.reader.used.get(act.place, ()) if n in self.reader.opened_by
            and any(_encloses(p, q) for p in self.reader.acts[n].parts for q in act.parts)
        ]

    def rests_on(self, number: int, act: Act) -> set[int]:
        """The acts before this one that it was done because of."""
        found = self.behind(self._led_to(act))[1]
        for n in self.reader.used.get(act.place, ()):
            earlier = self.reader.acts[n]
            if act.kind == "answer" or any(_encloses(p, q) for p in earlier.parts for q in act.parts):
                found.add(n)
        return {n for n in found if n < number}

    def done_under(self, act: Act, place: str) -> bool:
        """Whether ``act`` was done elsewhere because of how the wording at ``place`` stands."""
        return act.place != place and place in self.behind(self._led_to(act))[0]

    def applied(self, step: str) -> str:
        """The demand that an opened step came to: where its entry was applied.

        Not past a conditional: which side it takes is the evaluator's doing.
        """
        while (
            self.steps[step].entry_use is None and self.steps[step].kind != "branch"
            and step in self.machine.passes_on
        ):
            step = self.machine.passes_on[step]
        return step

    @property
    def everything(self) -> dict[str, bool]:
        """Every step as it stands, in the form ``behind`` gives."""
        return dict.fromkeys(self.steps, True)

    def objects(self, steps: Mapping[str, bool]) -> tuple[OpenedObject, ...]:
        """The objects opened among ``steps``, with what those steps recovered."""
        found: dict[str, list[Recovery]] = {
            place: [] for place, step in self.steps.items() if step.kind == "construct" and place in steps
        }
        for place, step in self.steps.items():
            if not steps.get(place):
                continue
            for r in step.recovered:
                detail = r.detail
                if r.what == "name":
                    detail = self.steps[f"{r.object}/id"].value_display if f"{r.object}/id" in self.steps else detail
                found.setdefault(r.object, []).append(Recovery(self._owner(place), r.what, detail, r.entry))
        return tuple(
            OpenedObject(place, self.steps[place].ctor or "", self.steps[place].obj_id or "",
                         tuple(dict.fromkeys(recoveries)))
            for place, recoveries in found.items()
        )

    def shared(self, steps: Mapping[str, bool]) -> tuple[SharedValue, ...]:
        """Values used by more than one wording or demand, at the place where each is made."""
        users: dict[str, list[str]] = {}
        for place, step in self.steps.items():
            if place in steps:
                for origin in step.dependencies if steps[place] else (f"{place}/h0",):
                    # A step that only passes a value on is not a use of it. A part that has
                    # no place of its own, such as a member of an answered list, counts for it.
                    if origin != self.machine.passes_on.get(place):
                        users.setdefault(self.machine.source(origin), []).append(self._owner(place))
        # A value written out counts where it is what an entry or a slot is, not as an argument.
        given = {
            self.machine.passes_on.get(place) for place, step in self.steps.items()
            if step.kind in ("call", "branch")
        }
        return tuple(
            SharedValue(place, self._reads(place), tuple(dict.fromkeys(users[place])))
            for place, step in self.steps.items()
            if (step.kind not in ("construct", "literal", "halt")
                or step.kind == "literal" and (place in given or self._is_slot(place)))
            and len(set(users.get(place, ()))) > 1
        )

    def _is_slot(self, place: str) -> bool:
        """Whether ``place`` is a slot of an object, given with it or given anew."""
        made = self.steps.get(place.rpartition(".")[0].removesuffix("/given"))
        return made is not None and made.kind == "construct"

    def _owner(self, place: str) -> str:
        """The wording or demand a step belongs to: a headword opened at ``root/h0`` is part of ``root``."""
        while re.search(r"/(h\d+|obj)$", place) and (
            place not in self.places and place not in self.machine.demands
        ):
            place = place.rsplit("/", 1)[0]
        return place

    def _reads(self, place: str) -> str:
        shown = self.reader.shown.get(self.machine.source(place))
        return shown.text if shown is not None else self.steps[place].value_display


class ObjectTrace:
    """A question put to a theory, and everything done to answer it."""

    def __init__(
        self, theory: Theory, question: str, by: Optional[Responder] = None, *, max_depth: int = 250,
    ) -> None:
        if not question.strip():
            raise ValueError("a trace needs a question")
        self.theory = theory
        self.question = question
        self.by = by
        self.max_depth = max_depth
        self.wording = theory.read_question(question)
        self.acts: list[Act] = []
        self.set_aside: dict[int, int] = {}  # act -> the act that set it aside
        self._given: dict[int, Any] = {}
        self._state = _State(self, {}, {})
        self._predictions: list[Prediction] = []
        self._claim_of_act: dict[int, str] = {}
        self._claim_of_entry: dict[Any, str] = {}
        self._entry_at: dict[str, str] = {}  # where an entry is in use -> its claim
        self._issued: list[IssuedObjectResult] = []
        self._objects_seen: dict[tuple[str, str, str], dict[Any, Recovery]] = {}
        self._claim("trace", "normalization", -1, StepEvidence(ROOT, question, self._as_read()), by)
        self._note_entries(-1, None)

    def _as_read(self) -> str:
        """The question as the theory reads it, before anything is done."""
        if self.theory.compiled.spelled is None:
            return self.question
        chunks = [chunk.replace(BOX, "□") for chunk in self.wording.template.split("□")]
        return chunks[0] + "".join(hole.spelling + tail for hole, tail in zip(self.wording.holes, chunks[1:]))

    # ── Looking ─────────────────────────────────────────────────────

    @property
    def text(self) -> str:
        """The question as it reads now."""
        return self._state.text

    @property
    def is_complete(self) -> bool:
        """Whether a result can be issued.

        That is once every headword is dealt with, or once the question cannot
        have a value: then nothing else in it is needed.
        """
        return self._state.complete

    def places(self) -> dict[str, Place]:
        return dict(self._state.places)

    def to_do(self) -> tuple[Place, ...]:
        """Places with a headword to deal with, an entry to choose or an answer that is needed."""
        return tuple(p for p in self._state.places.values() if not p.stopped and (p.closed or p.needed))

    def standing(self) -> dict[int, Act]:
        """The acts that still stand, by number."""
        return {n: act for n, act in enumerate(self.acts) if self._stands(n)}

    def _stands(self, number: int) -> bool:
        return number not in self.set_aside and self.acts[number].kind not in ("reopen", "issue")

    def _place(self, place: str, kind: str) -> Place:
        found = self._state.places.get(place)
        if found is None:
            raise ValueError(f"no place {place!r}; there are {', '.join(self._state.places)}")
        if found.kind != kind:
            raise ValueError(f"{place!r} is a {found.kind}, not a {kind}")
        return found

    def _parts(self, place: Place, parts: Iterable[Optional[str]]) -> tuple[str, ...]:
        """Closed parts by position or by how they read. None is the only one."""
        names = []
        for wanted in parts:
            fits = [p for p in place.closed if wanted is None or wanted == p.name] or [
                p for p in place.closed if wanted == p.text
            ]
            if len(fits) != 1:
                closed = ", ".join(f"{p.name} ({p.text})" for p in place.closed) or "none"
                what = "part" if wanted is None else repr(wanted)
                problem = "is not closed there" if not fits else "is not enough to tell which"
                raise ValueError(f"{what} {problem}; closed at {place.place!r}: {closed}")
            names.append(fits[0].name)
        if len(set(names)) != len(names):
            raise ValueError("a part is named twice")
        return tuple(names)

    # ── Doing ───────────────────────────────────────────────────────

    def open(self, place: str = ROOT, part: Optional[str] = None, *, by: Optional[Responder] = None) -> int:
        """Let the evaluator open a closed headword, slot or object."""
        found = self._place(place, "wording")
        name, = self._parts(found, [part])
        self._fits_some_entry(next(p.text for p in found.parts if p.name == name))
        return self._do(Act("open", place, (name,), by=by))

    def _fits_some_entry(self, call: str) -> None:
        """With underscores that is told by the spelling, so it can be left as it stands."""
        spelled = self.theory.compiled.spelled
        if spelled is not None and not spelled.fitting(call):
            raise ValueError(f"no entry fits {call!r}; it can be left unexpanded")

    def leave(
        self, place: str = ROOT, *parts: str, by: Optional[Responder] = None,
    ) -> int:
        """Leave closed parts unexpanded, in braces. All of them if none is named."""
        found = self._place(place, "wording")
        names = self._parts(found, parts) if parts else tuple(p.name for p in found.closed)
        if not names:
            raise ValueError(f"nothing is closed at {place!r}")
        return self._do(Act("leave", place, names, by=by))

    def supply(
        self, place: str, call: str, part: Optional[str] = None, *, by: Optional[Responder] = None,
    ) -> int:
        """Open a closed call with another call of the same headword put in for it.

        One with no fewer arguments: the list of members, say, or the next
        value of a counter.
        """
        found = self._place(place, "wording")
        name, = self._parts(found, [part])
        self.theory.fuller_call(next(p.text for p in found.parts if p.name == name), call)
        self._fits_some_entry(call)
        return self._do(Act("supply", place, (name,), text=call, by=by))

    def choose(self, place: str, entry: int, *, by: Optional[Responder] = None) -> int:
        """Say which of the entries that fit a demand is the one to use."""
        found = self._place(place, "choice")
        if found.chosen is not None:
            raise ValueError(f"E{found.chosen} is chosen for {found.text!r}; reopen that first")
        if entry not in found.candidates:
            fits = ", ".join(f"E{index}" for index in found.candidates)
            raise ValueError(f"E{entry} does not fit {found.text!r}; {fits} do")
        return self._do(Act("choose", place, entry=entry, by=by))

    def answer(self, place: str, text: str, *, by: Optional[Responder] = None) -> int:
        """Replace a wording with another said to mean the same.

        Every headword in it must be dealt with. The answer may name, in
        braces, headwords the wording leaves unexpanded, and no other.
        """
        found = self._place(place, "wording")
        if not text.strip():
            raise ValueError("an answer needs some text")
        if found.stopped:
            raise ValueError(f"{found.text!r} has no value: {found.stopped}")
        if not found.ready:
            waiting = [p.text for p in found.parts if p.state in ("closed", "waiting")]
            raise ValueError(
                f"{found.text!r} still has headwords to deal with: {', '.join(waiting) or 'further in'}"
            )
        others = self.theory.other_headwords(text, found.left)
        if others:
            raise ValueError(
                f"{others} are headwords; an answer may name only headwords left "
                "unexpanded in the wording it replaces, written in braces. Plain text "
                "that reads like a headword is written in backticks"
            )
        return self._do(Act("answer", place, text=text, by=by))

    def reopen(self, number: int, *, by: Optional[Responder] = None) -> int:
        """Set aside act ``number`` and every act that rested on it."""
        if not 0 <= number < len(self.acts) or not self._stands(number):
            raise ValueError(f"act {number} does not stand, so it cannot be set aside")
        standing = self.standing()
        gone = {number} | {
            n for n, act in standing.items() if number in self._state.rests_on(n, act)
        }
        self._settle(Act("reopen", target=number, by=by), {n: a for n, a in standing.items() if n not in gone})
        return len(self.acts) - 1

    def issue(self, *, by: Optional[Responder] = None) -> int:
        """Issue the result as it reads now, and freeze what it rests on."""
        if not self.is_complete:
            raise ValueError("cannot issue: the trace still has open headwords")
        state, number = self._state, len(self.acts)
        self.acts.append(Act("issue", by=by))
        steps = state.behind([f"read:{ROOT}"])[0]
        rested_on = self._claims_behind([f"read:{ROOT}"], question=True)
        self._issued.append(IssuedObjectResult(
            id=f"I{len(self._issued)}", event_index=number, demand=self.question, result=self.text,
            statement=(f"The result {self.text!r} holds for the demand {self.question!r} "
                       "in the recorded context."),
            prediction_ids=rested_on, dependency_selection_complete=True,
            evidence=StepEvidence(ROOT, self.question, self.text, rested_on), by=by,
            objects=state.objects(steps), shared=state.shared(steps),
        ))
        return number

    # ── The log ─────────────────────────────────────────────────────

    def _do(self, act: Act) -> int:
        number, standing = len(self.acts), self.standing()
        if act.kind == "answer":
            # What was done because of how this wording stood goes with it.
            standing = {n: a for n, a in standing.items() if not self._state.done_under(a, act.place)}
        self._settle(act, {**standing, number: act})
        return number

    def _settle(self, act: Act, standing: Mapping[int, Act]) -> None:
        """Run with ``standing`` and keep the outcome, or refuse and change nothing."""
        number = len(self.acts)
        state = _State(self, standing, self._given)
        if number in standing and number not in state.live:
            raise ValueError(f"{act.kind} had nothing to act on at {act.place!r}")
        for n in self.standing():
            if n not in state.live:
                self.set_aside[n] = number
        self.acts.append(act)
        self._state = state
        self._given = {n: given for n, given in state.reader.given.items() if n in state.live}
        kind = _CLAIM_OF_ACT.get(act.kind)
        if kind is not None:
            self._claim_of_act[number] = self._claim(act.kind, kind, number, self._evidence(number, act), act.by)
        self._note_entries(number, act)

    def _claim(
        self, operation: str, kind: str, number: int, evidence: StepEvidence, by: Optional[Responder],
    ) -> str:
        claim_id = f"P{len(self._predictions)}"
        self._predictions.append(Prediction(
            id=claim_id, event_index=number, operation=operation, kind=kind,
            statement=step_statement(kind, evidence), evidence=evidence,
            classification=Classification(), by=by,
        ))
        return claim_id

    def _evidence(self, number: int, act: Act) -> StepEvidence:
        place = self._state.places[act.place]
        if act.kind == "answer":
            before = self._given[number]
            earlier = [self._claim_of_act[n] for n in self._state.reader.used[act.place]
                       if n != number and n in self._claim_of_act]
            behind = self._claims_behind(self._state.shown_in(act.place))
            return StepEvidence(act.place, before, act.text, _in_order({*earlier, *behind}))
        labels = {part.name: part.text for part in place.parts}
        headwords = tuple(labels[name] for name in act.parts)
        named = ", ".join(headwords)
        return StepEvidence(act.place, named, act.text or named, parts=act.parts, headwords=headwords)

    def _note_entries(self, number: int, act: Optional[Act]) -> None:
        """A claim for each entry applied, and each object seen.

        The claim stays the same for as long as the entry stays in use there and
        rests on the same claims. It is by whoever first brought it into use.
        """
        state = self._state
        before, self._claim_of_entry, self._entry_at = self._claim_of_entry, {}, {}
        openers: dict[str, int] = {}
        for n, step_opened in sorted(state.reader.opened_by.items()):
            openers.setdefault(state.applied(step_opened), n)
        for what, address in state.machine.journal:
            if what != "entry" or address in self._entry_at:
                continue
            use, step = state.steps[address].entry_use, state.steps[address]
            assert use is not None
            behind = self._claims_behind(state.reader.opened_for[address])
            key = (address, step.expression, use.index, behind)
            if key in before:
                self._claim_of_entry[key] = self._entry_at[address] = before[key]
                continue
            chosen = [n for n in state.reader.used.get(address, ()) if self._act(n, act).kind == "choose"]
            credited = chosen[-1] if chosen else openers.get(address)
            by = EVALUATOR if credited is None else self._act(credited, act).by
            headword, definition = self.theory.headword_line(use.index)
            entry = EntryUse(
                index=use.index, headword=headword, definition=definition, call=step.expression,
                bindings=use.actuals, text=use.text,
                candidates=tuple(index for index, _ in use.matching_candidates),
                dictionary=self.theory.name,
                clauses=tuple((index, self.theory.headword_line(index)[0]) for index, _ in use.all_clauses),
            )
            self._claim_of_entry[key] = self._entry_at[address] = self._claim(
                "expand", "entry_application", number,
                StepEvidence(address, step.expression, use.text, behind, entry=entry), by,
            )
        for seen in state.objects(state.everything):
            known = self._objects_seen.setdefault((seen.place, seen.kind, seen.name), {})
            known.update({_told(r): r for r in seen.recoveries})

    def _act(self, number: int, current: Optional[Act]) -> Act:
        return self.acts[number] if number < len(self.acts) else current  # type: ignore[return-value]

    def _claims_behind(self, start: Iterable[str], question: bool = False) -> tuple[str, ...]:
        _, acts, entries = self._state.behind(start)
        claims = {self._claim_of_act[n] for n in acts if n in self._claim_of_act}
        claims |= {self._entry_at[address] for address in entries}
        return _in_order(claims | ({"P0"} if question else set()))

    # ── The record ──────────────────────────────────────────────────

    def prediction_set(
        self, classifications: Optional[Mapping[str, Classification]] = None,
    ) -> ObjectPredictionSet:
        """Every step so far as a candidate, the objects opened, and the results issued."""
        notes = classifications or {}
        unknown = set(notes) - {claim.id for claim in self._predictions}
        if unknown:
            raise ValueError(f"unknown prediction IDs: {', '.join(sorted(unknown))}")
        state = self._state
        current = self._claims_behind([f"read:{ROOT}"], question=True)
        now = {(o.place, o.kind, o.name): o for o in state.objects(state.everything)}
        before = []
        for key, recoveries in self._objects_seen.items():
            still = {_told(r) for r in now[key].recoveries} if key in now else set()
            past = tuple(r for told, r in recoveries.items() if told not in still)
            if past or key not in now:
                before.append(OpenedObject(*key, past))
        return ObjectPredictionSet(
            result=self.text, trace_complete=self.is_complete,
            predictions=tuple(
                replace(claim, classification=notes.get(claim.id, claim.classification))
                for claim in self._predictions
            ),
            unrecorded_events=(),
            current_prediction_ids=current,
            historical_prediction_ids=tuple(c.id for c in self._predictions if c.id not in current),
            dependency_selection_complete=True,
            issued=tuple(self._issued),
            objects=tuple(now.values()), objects_in_history=tuple(before), shared=state.shared(state.everything),
        )

    # ── Saving ──────────────────────────────────────────────────────

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps({
            "format": FORMAT, "version": VERSION, "theory": self.theory.to_dict(),
            "question": self.question, "by": asdict(self.by) if self.by else None,
            "max_depth": self.max_depth, "acts": [act.to_dict() for act in self.acts],
            "record": self.prediction_set().to_dict(),
        }, ensure_ascii=False))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ObjectTrace":
        """Do the saved acts again. Refused if that does not give the saved record."""
        if data.get("format") != FORMAT or data.get("version") != VERSION:
            raise ValueError(f"not a {FORMAT} version {VERSION} file")
        trace = cls(
            Theory.from_dict(data["theory"]), data["question"],
            Responder(**data["by"]) if data["by"] else None, max_depth=data["max_depth"],
        )
        for saved in data["acts"]:
            trace.do(Act.from_dict(saved))
        if trace.to_dict()["record"] != data["record"]:
            raise ValueError("doing the saved acts again does not give the saved record")
        return trace

    def do(self, act: Act) -> int:
        """Do one act given as data."""
        if act.kind == "open":
            return self.open(act.place, *act.parts, by=act.by)
        if act.kind == "leave":
            return self.leave(act.place, *act.parts, by=act.by)
        if act.kind == "supply":
            return self.supply(act.place, act.text, *act.parts, by=act.by)
        if act.kind == "choose" and act.entry is not None:
            return self.choose(act.place, act.entry, by=act.by)
        if act.kind == "answer":
            return self.answer(act.place, act.text, by=act.by)
        if act.kind == "reopen" and act.target is not None:
            return self.reopen(act.target, by=act.by)
        if act.kind == "issue":
            return self.issue(by=act.by)
        raise ValueError(f"not an act: {act!r}")


def _encloses(part: str, name: str) -> bool:
    """Whether ``name`` is shown because ``part`` was opened.

    ``0.1`` is part of what ``0`` shows, and of what ``0.rest1`` shows.
    """
    if name.startswith(part + "."):
        return True
    listed, rest, count = part.rpartition(".rest")
    member = re.match(r"(?:rest)?(\d+)", name[len(listed) + 1:]) if rest and name.startswith(listed + ".") else None
    return member is not None and count.isdigit() and name != part and int(member[1]) >= int(count)


def _told(recovery: Recovery) -> tuple[str, ...]:
    """What was recovered. How a name reads can change without that changing."""
    detail = "" if recovery.what == "name" else recovery.detail
    return recovery.place, recovery.what, detail, recovery.entry


def _in_order(claims: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(claims, key=lambda claim: int(claim[1:])))
