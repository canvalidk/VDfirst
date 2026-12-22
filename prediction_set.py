"""A read-only projection of every recorded trace step into claim candidates.

Production only: one candidate per recorded step, in the order recorded.
Nothing is pruned, grouped or judged here. Sorting the list (theory side
against commitments, current against history, needed against used) and
testing its members are separate layers that read this output.
It does not decide equivalence, observational fidelity, or theory failure.

Prototype: which steps are listed, how a choice among definitions is recorded
and the wording of the statements are provisional. See §9 of
specs/2026-11-11-record-every-step.md before relying on them.

Since schema 6 the text quoted in evidence follows the brace convention of
specs/2026-11-15-braces-and-replacement-at-expansion.md: a bare headword is
still to be expanded, and braces stand round one that has been dealt with,
by expanding it or by leaving it unexpanded. A supplied input is now always
a fuller call of the demanded headword; a value enters as a replacement of
a definition's text and is listed as a meaning preservation.

A trace run by the evaluator (``object_trace.ObjectTrace``) gives an
``ObjectPredictionSet``, schema 8: the same list, with each object that was
opened, what was recovered from it, and each value used at more than one
place. The trace in ``demand.py`` still gives schema 7. See
specs/2026-12-22-objects-by-need.md.

Since schema 7 every candidate and issued result says who answered the step
(``by``): a person, an AI or a named tool, as reported by whoever ran the
trace. None means it was not recorded. See
specs/2026-12-22-who-answered-each-step.md.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from typing import Mapping, Sequence

from demand import EntryUse, Responder, Trace, TraceChange


# The kind of candidate each recorded event kind produces. A reopening carries
# evidence too, but it sets a response aside and asserts nothing, so it has no
# candidate; navigation events are not steps.
STEP_KINDS = {
    "trace": "normalization",
    "expand": "entry_application",
    "recall": "entry_recall",
    "flatten": "left_unexpanded",
    "inject": "supplied_input",
    "reduce": "meaning_preservation",
    "clean": "meaning_preservation",
}

KIND_DESCRIPTIONS = {
    "normalization": "the starting demand states what is asked",
    "entry_application": "a dictionary entry was applied to a demand, which continues as a child demand",
    "entry_recall": "a dictionary entry's text was inserted for a demand as it stands",
    "left_unexpanded": "a headword was left unexpanded, in braces, with no entry applied",
    "supplied_input": "a fuller call of the demanded headword was supplied from outside the dictionary",
    "meaning_preservation": "one wording was replaced by another said to mean the same",
}


@dataclass(frozen=True)
class Classification:
    """A reader's label. 'correct maths' is a category, not a verdict."""

    category: str = "unclassified"
    note: str = ""

    def __post_init__(self) -> None:
        if not self.category.strip():
            raise ValueError("classification needs a nonempty category")


@dataclass(frozen=True)
class Prediction:
    id: str
    event_index: int
    operation: str
    kind: str
    statement: str
    evidence: TraceChange
    classification: Classification
    verification: str = "unchecked"
    by: Responder | None = None


@dataclass(frozen=True)
class IssuedResult:
    """A result issued as the trace's answer, frozen when issued.

    prediction_ids are the candidates the result rested on at that moment.
    Work recorded after the issue does not change them: a result reached by
    reopening and redoing is issued again and gets its own record.
    """

    id: str
    event_index: int
    demand: str
    result: str
    statement: str
    prediction_ids: tuple[str, ...]
    dependency_selection_complete: bool
    evidence: TraceChange
    verification: str = "unchecked"
    by: Responder | None = None


@dataclass(frozen=True)
class PredictionSet:
    """An immutable partial set derived from the recorded history.

    result is the current render; it may still contain unresolved holes.
    predictions holds one candidate per recorded step, of every kind.
    Current support follows the recorded steps that produced the result.
    History is retained separately, including reopened or superseded work.
    """

    result: str
    trace_complete: bool
    predictions: tuple[Prediction, ...]
    unrecorded_events: tuple[int, ...]
    schema_version: int = 7
    scope: str = "recorded trace history"
    coverage_complete: bool = False
    limitations: tuple[str, ...] = (
        "Every recorded step is listed: the starting demand, entry applications and recalls, "
        "headwords left unexpanded, supplied inputs, reductions and cleanup edits.",
        "The list is unsorted and unpruned; which candidates are theory-side, needed or members is not decided here.",
        "Current support is recorded step lineage, not a proof or a minimal semantic dependency set.",
        "Equivalence criteria and input fidelity require human interpretation.",
        "This is not the full disjunction of alternatives and gives no theory verdict.",
        "An issued result records what it rested on when issued; whether it still stands is not decided here.",
        "Direct Demand mutations bypass recording; use the Trace recording methods.",
        "Who answered a step is as reported by whoever ran the trace and is not checked; "
        "null means it was not recorded, not that a person answered.",
    )
    current_prediction_ids: tuple[str, ...] = ()
    historical_prediction_ids: tuple[str, ...] = ()
    dependency_selection_complete: bool = False
    issued: tuple[IssuedResult, ...] = ()

    def to_dict(self) -> dict:
        """Return a fresh JSON-compatible object."""
        return json.loads(self.to_json())

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


# ── Traces run by the evaluator (schema 8) ──────────────────────────


@dataclass(frozen=True)
class StepEvidence:
    """Evidence for one step of an ``ObjectTrace``, as it stood when recorded.

    ``place`` is where it was done. ``parts`` are the parts of the wording it
    dealt with and ``headwords`` how they read. ``dependencies`` are the
    earlier claims the stimulus rested on.
    """

    place: str
    stimulus: str
    response: str
    dependencies: tuple[str, ...] = ()
    parts: tuple[str, ...] = ()
    headwords: tuple[str, ...] = ()
    entry: EntryUse | None = None


@dataclass(frozen=True)
class Recovery:
    """What one step got from an object: see ``vd_compiler.record.RecoveryRecord``."""

    place: str
    what: str
    detail: str = ""
    entry: str = ""


@dataclass(frozen=True)
class OpenedObject:
    """An object the run opened, and everything recovered from it.

    It is a fact about the run, not a claim, so it is never a candidate. Its
    ``name`` is as written where the object was made.
    """

    place: str
    kind: str
    name: str
    recoveries: tuple[Recovery, ...] = ()

    @property
    def only_ruled_out(self) -> bool:
        """Whether all it was opened for was an entry that it then ruled out."""
        ruled_out = {(r.place, r.entry) for r in self.recoveries if r.what == "ruled-out"}
        return bool(ruled_out) and all((r.place, r.entry) in ruled_out for r in self.recoveries)


@dataclass(frozen=True)
class SharedValue:
    """A value worked out once and used at more than one place."""

    place: str
    value: str
    used_at: tuple[str, ...]


@dataclass(frozen=True)
class IssuedObjectResult(IssuedResult):
    """An issued result, with the objects it rested on when issued."""

    objects: tuple[OpenedObject, ...] = ()
    shared: tuple[SharedValue, ...] = ()


@dataclass(frozen=True)
class ObjectPredictionSet(PredictionSet):
    """The prediction set of an ``ObjectTrace``."""

    schema_version: int = 8
    limitations: tuple[str, ...] = (
        "Every recorded step is listed: the question, entry applications, headwords left "
        "unexpanded, supplied calls and answers.",
        "The list is unsorted and unpruned; which candidates are theory-side, needed or members is not decided here.",
        "Objects are listed as opened by this run. Whether a run could have avoided one is not decided here.",
        "An object opened only to rule out an entry is listed and can be told from its recoveries.",
        "Equivalence criteria and input fidelity require human interpretation.",
        "This is not the full disjunction of alternatives and gives no theory verdict.",
        "An issued result records what it rested on when issued; whether it still stands is not decided here.",
        "Who answered a step is as reported by whoever ran the trace and is not checked; "
        "null means it was not recorded, not that a person answered.",
    )
    objects: tuple[OpenedObject, ...] = ()
    objects_in_history: tuple[OpenedObject, ...] = ()
    shared: tuple[SharedValue, ...] = ()


def step_statement(kind: str, evidence: StepEvidence) -> str:
    """What the step of an ``ObjectTrace`` claims, worded as for the other trace."""
    if kind == "left_unexpanded":
        return _left_statement(evidence.headwords)
    return _statement(kind, evidence)


def _entry_statement(use: EntryUse, recalled: bool) -> str:
    statement = (
        f"According to {use.dictionary!r}, entry E{use.index} defines "
        f"{use.headword!r} as {use.definition!r}"
    )
    if use.bindings:
        pairs = ", ".join(f"{formal} := {actual}" for formal, actual in use.bindings)
        statement += f"; with {pairs} that gives {use.text!r} for the demand {use.call!r}"
    elif use.call != use.headword:
        statement += f"; it answers the demand {use.call!r}"
    ruled_out = [index for index, _ in use.clauses if index not in use.candidates]
    if ruled_out:
        statement += "; the form of the demand rules out " + ", ".join(f"E{index}" for index in ruled_out)
    others = [index for index in use.candidates if index != use.index]
    if others:
        statement += "; chosen over " + ", ".join(f"E{index}" for index in others)
    statement += "."
    if recalled:
        statement += " Its text is inserted as it stands, without further expansion."
    return statement


def _left_statement(headwords: Sequence[str]) -> str:
    left = [repr(headword) for headword in headwords]
    if len(left) == 1:
        return f"The headword {left[0]} is left unexpanded here; no entry is applied to it."
    return (f"The headwords {', '.join(left)} are left unexpanded here; "
            "no entry is applied to them.")


def _statement(kind: str, change: TraceChange | StepEvidence) -> str:
    if kind == "normalization":
        return f"The demand {change.stimulus!r} states what is asked in the recorded context."
    if kind in ("entry_application", "entry_recall"):
        return _entry_statement(change.entry, recalled=kind == "entry_recall")
    if kind == "left_unexpanded":
        already = {argument.position for argument in change.before.arguments}
        return _left_statement([argument.headword for argument in change.after.arguments
                                if argument.position not in already])
    if kind == "supplied_input":
        return (
            f"The supplied response {change.response!r} is appropriate "
            f"for the demand {change.stimulus!r} in the recorded context."
        )
    return (
        f"What is meant by {change.stimulus!r} is the same as "
        f"what is meant by {change.response!r} in the recorded context."
    )


def build_prediction_set(
    trace: Trace,
    classifications: Mapping[str, Classification] | None = None,
) -> PredictionSet:
    """Extract without modifying trace state or guessing semantic categories.

    P<n> refers to event index n within this trace, so unrelated navigation
    events do not renumber earlier claims. Annotations belong to this trace.
    Missing legacy evidence is reported, never reconstructed from current text.
    """
    annotations = classifications or {}
    predictions = []
    unrecorded = []
    issues = []
    started = False
    for index, event in enumerate(trace.events):
        if event.kind == "issue":
            if event.change is None:
                unrecorded.append(index)
            else:
                issues.append((index, event))
            continue
        kind = STEP_KINDS.get(event.kind)
        if kind is None:
            continue
        change = event.change
        if change is None or (kind in ("entry_application", "entry_recall") and change.entry is None):
            unrecorded.append(index)
            continue
        started = started or kind == "normalization"
        claim_id = f"P{index}"
        predictions.append(Prediction(
            id=claim_id, event_index=index, operation=event.kind,
            kind=kind, statement=_statement(kind, change), evidence=change,
            classification=annotations.get(claim_id, Classification()),
            by=event.by,
        ))
    unknown = set(annotations) - {claim.id for claim in predictions}
    if unknown:
        raise ValueError(f"unknown prediction IDs: {', '.join(sorted(unknown))}")
    support = trace.root.claim_support()
    claim_ids = {claim.id for claim in predictions}
    current_ids = tuple(
        f"P{index}" for index in support.event_indexes if f"P{index}" in claim_ids
    )
    # The starting demand must itself be a recorded step: a trace assembled
    # without Trace.start has no record of what was asked.
    selection_complete = (
        started and support.complete and not unrecorded
        and len(current_ids) == len(support.event_indexes)
    )
    historical_ids = tuple(
        claim.id for claim in predictions if claim.id not in current_ids
    ) if selection_complete else ()
    issued = []
    for index, event in issues:
        change = event.change
        rested_on = tuple(f"P{i}" for i in change.dependencies if f"P{i}" in claim_ids)
        earlier_gaps = any(i < index for i in unrecorded)
        issued.append(IssuedResult(
            id=f"I{index}", event_index=index, demand=change.stimulus, result=change.response,
            statement=(
                f"The result {change.response!r} holds for the demand "
                f"{change.stimulus!r} in the recorded context."
            ),
            prediction_ids=rested_on,
            dependency_selection_complete=(
                started and change.dependencies_complete and not earlier_gaps
                and len(rested_on) == len(change.dependencies)
            ),
            evidence=change, by=event.by,
        ))
    return PredictionSet(
        result=trace.root.text(), trace_complete=trace.is_complete,
        predictions=tuple(predictions), unrecorded_events=tuple(unrecorded),
        current_prediction_ids=current_ids, historical_prediction_ids=historical_ids,
        dependency_selection_complete=selection_complete,
        issued=tuple(issued),
    )
