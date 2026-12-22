"""Demand graph and trace state for simulator traces.

The engine produces immutable Definiens objects: literal text with
headword holes. A Demand records how a human resolves those original
holes while leaving the Definiens itself untouched.

How a headword reads in the text of a trace (prototype, 15 November 2026;
see specs/2026-11-15-braces-and-replacement-at-expansion.md):

    net-force                  still to be expanded
    {mass times acceleration}  expanded: one pair of braces round the
                               definition's text
    {mass}                     left unexpanded on purpose

The braces are plain text. Nothing reads them, and a person may take a
pair out with a recorded edit.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator, Optional, Union

from application import HeadwordApplicationError, HeadwordCall
from definiens import Definiens
from residual import Residual


@dataclass(frozen=True)
class ArgumentSnapshot:
    """One delivered argument as it appeared when a change was made."""

    position: int
    headword: str
    text: str
    resolution: str
    source_index: Optional[int]


@dataclass(frozen=True)
class NodeSnapshot:
    """Copied context, independent of later edits and rendering choices."""

    address: tuple[int, ...]
    render: str
    latents: tuple[str, ...]
    headwords: tuple[str, ...]
    arguments: tuple[ArgumentSnapshot, ...]
    provenance: str
    source_index: Optional[int]
    source_text: Optional[str]
    reduction: Optional[str]


@dataclass(frozen=True)
class EntryUse:
    """Which dictionary entry a step applied, copied when it was applied.

    ``headword`` and ``definition`` are the entry as authored. ``call`` is
    the demand it answered, ``bindings`` the formal/actual pairs the call
    supplied, and ``text`` the definition after instantiation. ``clauses``
    lists every entry that defines the stem of the call, with its authored
    headword; ``candidates`` are the ones whose required form the arguments
    of the call have. A clause that is not a candidate was ruled out by
    form, with no judgement; a choice among several candidates was made by
    a person.
    """

    index: int
    headword: str
    definition: str
    call: str
    bindings: tuple[tuple[str, str], ...]
    text: str
    candidates: tuple[int, ...]
    dictionary: str = ""
    clauses: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class TraceChange:
    """Evidence for one recorded step, not a certificate that it was right."""

    stimulus: str
    response: str
    before: NodeSnapshot
    after: NodeSnapshot
    position: Optional[int] = None
    dependencies: tuple[int, ...] = ()
    dependencies_complete: bool = True
    entry: Optional[EntryUse] = None


RESPONDER_KINDS = ("person", "ai", "tool")


@dataclass(frozen=True)
class Responder:
    """Who answered a step: a person, an AI, or a tool such as a calculator.

    This is what the caller reported. The engine does not check it, and
    nothing in the engine behaves differently because of it. A tool must be
    named, since "a tool" does not say what would have to be checked.
    """

    kind: str
    name: str = ""

    def __post_init__(self) -> None:
        if self.kind not in RESPONDER_KINDS:
            raise ValueError(
                f"unknown responder kind {self.kind!r}; use one of {', '.join(RESPONDER_KINDS)}"
            )
        if not isinstance(self.name, str):
            raise ValueError("a responder's name must be text")
        if self.kind == "tool" and not self.name.strip():
            raise ValueError("a tool needs a name, such as 'calculator'")

    def label(self) -> str:
        kind = "AI" if self.kind == "ai" else self.kind
        return f"{kind} {self.name!r}" if self.name else kind


@dataclass(frozen=True)
class TraceEvent:
    """One recorded trace/evaluator event.

    Every step that changes what the trace says carries ``change``: starting
    the trace, applying or recalling an entry, leaving a headword unexpanded,
    supplying an input, a reduction, a wording clean-up, a reopening and
    issuing a result.
    Navigation events carry none.

    ``by`` is who answered the step. None means it was not recorded; it is
    never read as "a person".
    """

    kind: str
    detail: str
    change: Optional[TraceChange] = None
    by: Optional[Responder] = None


@dataclass(frozen=True)
class RootProvenance:
    """Demand created by trace bootstrap."""

    text: str


@dataclass(frozen=True)
class ExpandProvenance:
    """Demand created by expanding a dictionary entry."""

    source_index: int


@dataclass(frozen=True)
class InjectProvenance:
    """Demand created from user-supplied text."""

    text: str


Provenance = Union[RootProvenance, ExpandProvenance, InjectProvenance]


@dataclass(frozen=True)
class RecallResolution:
    """A hole filled with literal text from a dictionary entry."""

    text: str
    source_index: int
    compressed: bool = False


@dataclass(frozen=True)
class ExpandResolution:
    """A hole filled by a child demand from a dictionary entry."""

    child: "Demand"
    source_index: int
    compressed: bool = False


@dataclass(frozen=True)
class InjectResolution:
    """A hole filled by a child demand from user-supplied text."""

    child: "Demand"
    compressed: bool = False
    abbreviation: Optional[str] = None


@dataclass(frozen=True)
class LiteralResolution:
    """A hole filled with literal text.

    `inert=True` means the text should be escaped if exported for later
    analysis, so it will not be recognised as a headword again.
    """

    text: str
    inert: bool = False
    source: str = "literal"


Resolution = Union[
    RecallResolution,
    ExpandResolution,
    InjectResolution,
    LiteralResolution,
]


@dataclass(frozen=True)
class _ClaimSupport:
    """Recorded response lineage; completeness says nothing about correctness."""

    event_indexes: tuple[int, ...] = ()
    complete: bool = True


def _combine_support(
    *supports: _ClaimSupport, event_index: Optional[int] = None,
) -> _ClaimSupport:
    indexes = {index for support in supports for index in support.event_indexes}
    if event_index is not None:
        indexes.add(event_index)
    return _ClaimSupport(tuple(sorted(indexes)), all(s.complete for s in supports))


@dataclass
class Demand:
    """One demanded Definiens plus decisions for its original holes."""

    definiens: Definiens
    resolutions: dict[int, Resolution] = field(default_factory=dict)
    parent: Optional["Demand"] = None
    provenance: Provenance = field(default_factory=lambda: RootProvenance(""))
    reduced: Optional[str] = None
    cleaned: bool = False
    cleaned_recalls: set[int] = field(default_factory=set)
    unbraced: set[int] = field(default_factory=set)
    reduced_instances: tuple[str, ...] = ()
    _prose_support: _ClaimSupport = field(
        default_factory=_ClaimSupport, init=False, repr=False,
    )
    _resolution_support: dict[int, _ClaimSupport] = field(
        default_factory=dict, init=False, repr=False,
    )
    _reduction_support: _ClaimSupport = field(
        default_factory=lambda: _ClaimSupport(complete=False), init=False, repr=False,
    )

    def __post_init__(self) -> None:
        for pos in self.resolutions:
            self._check_position(pos)
        if self.cleaned:
            self._prose_support = _ClaimSupport(complete=False)
        for pos in self.cleaned_recalls:
            self._resolution_support[pos] = _ClaimSupport(complete=False)

    def claim_support(self, *, underlying: bool = False) -> _ClaimSupport:
        """Select recorded support for the current value, including consumed claims.

        Compression is a display choice and keeps a child's obligations.
        An overlay carries the lineage of the stimulus it actually consumed.
        A hole filled without a recorded step (a direct ``resolve_*`` call)
        and an unrecorded response mutation each leave an explicit gap.
        """
        if self.reduced is not None and not underlying:
            return self._reduction_support
        supports = [self._prose_support]
        unrecorded = _ClaimSupport(complete=False)
        for pos, resolution in self.resolutions.items():
            supports.append(self._resolution_support.get(pos, unrecorded))
            if isinstance(resolution, (ExpandResolution, InjectResolution)):
                supports.append(resolution.child.claim_support())
        return _combine_support(*supports)

    def _clear_reductions_upward(self) -> None:
        node = self
        while node is not None:
            node.reduced = None
            node.reduced_instances = ()
            node._reduction_support = _ClaimSupport()
            node = node.parent

    def _invalidate_consumers(self) -> None:
        if self.parent is not None:
            self.parent._clear_reductions_upward()

    def _check_position(self, pos: int) -> None:
        if pos < 0 or pos >= self.definiens.order:
            if self.definiens.order == 0:
                raise ValueError(
                    f"demand has no holes; got position {pos}"
                )
            raise ValueError(
                f"position {pos} out of range; valid: "
                f"0..{self.definiens.order - 1}"
            )

    def _check_open_position(self, pos: int) -> None:
        self._check_position(pos)
        if pos in self.resolutions:
            raise ValueError(f"position {pos} is already resolved")

    def resolve_recall(
        self,
        pos: int,
        text: str,
        source_index: int,
        compressed: bool = False,
    ) -> None:
        """Resolve a hole by recalling dictionary entry text."""

        self._check_open_position(pos)
        self.resolutions[pos] = RecallResolution(
            text=text,
            source_index=source_index,
            compressed=compressed,
        )

    def resolve_expand(
        self,
        pos: int,
        child: "Demand",
        source_index: int,
        compressed: bool = False,
    ) -> None:
        """Resolve a hole by expanding into a dictionary-sourced child."""

        self._check_open_position(pos)
        child.parent = self
        self.resolutions[pos] = ExpandResolution(
            child=child,
            source_index=source_index,
            compressed=compressed,
        )

    def resolve_inject(
        self,
        pos: int,
        child: "Demand",
        compressed: bool = False,
        abbreviation: Optional[str] = None,
    ) -> None:
        """Resolve a hole by expanding into a user-supplied child."""

        self._check_open_position(pos)
        child.parent = self
        self.resolutions[pos] = InjectResolution(
            child=child,
            compressed=compressed,
            abbreviation=abbreviation,
        )

    def resolve_literal(
        self,
        pos: int,
        text: str,
        inert: bool = False,
        source: str = "literal",
    ) -> None:
        """Resolve a hole with literal text."""

        self._check_open_position(pos)
        self.resolutions[pos] = LiteralResolution(
            text=text,
            inert=inert,
            source=source,
        )

    def unresolve(self, pos: int) -> None:
        """Remove a resolution, orphaning any child subtree."""

        if pos not in self.resolutions:
            raise KeyError(pos)

        resolution = self.resolutions.pop(pos)
        self._resolution_support.pop(pos, None)
        self.unbraced.discard(pos)
        if isinstance(resolution, (ExpandResolution, InjectResolution)):
            resolution.child.parent = None

        self._clear_reductions_upward()

    def set_compression(
        self,
        pos: int,
        compressed: bool,
        abbreviation: Optional[str] = None,
    ) -> None:
        """Replace a resolved position's rendering choice."""

        self._check_position(pos)
        if pos not in self.resolutions:
            raise KeyError(pos)

        resolution = self.resolutions[pos]
        if isinstance(resolution, RecallResolution):
            self.resolutions[pos] = RecallResolution(
                text=resolution.text,
                source_index=resolution.source_index,
                compressed=compressed,
            )
        elif isinstance(resolution, ExpandResolution):
            self.resolutions[pos] = ExpandResolution(
                child=resolution.child,
                source_index=resolution.source_index,
                compressed=compressed,
            )
        elif isinstance(resolution, InjectResolution):
            self.resolutions[pos] = InjectResolution(
                child=resolution.child,
                compressed=compressed,
                abbreviation=abbreviation,
            )
        elif isinstance(resolution, LiteralResolution):
            self.resolutions[pos] = resolution
        else:
            raise RuntimeError(f"unknown resolution type: {resolution!r}")

    def set_reduction(self, text: str, instances: tuple[str, ...] = ()) -> None:
        """Overlay a human-supplied equivalent for this node's render.

        ``instances`` are the headwords left unexpanded that the new text
        still names in braces (see ``split_response``).
        """

        if not self.is_resolved:
            raise ValueError(
                "cannot reduce: demand subtree is not fully resolved"
            )
        self.reduced = text
        self.reduced_instances = tuple(instances)
        self._reduction_support = _ClaimSupport(complete=False)
        self._invalidate_consumers()

    def clear_reduction(self) -> None:
        """Remove the reduction overlay, restoring the full render."""

        had_reduction = self.reduced is not None
        self.reduced = None
        self.reduced_instances = ()
        self._reduction_support = _ClaimSupport()
        if had_reduction:
            self._invalidate_consumers()

    def set_latents(self, new_latents: list[str]) -> None:
        """Replace this demand's latent strings, preserving headwords."""

        expected = self.definiens.order + 1
        if len(new_latents) != expected:
            raise ValueError(
                f"expected {expected} latents, got {len(new_latents)}"
            )
        self.definiens = Definiens(
            Residual(list(new_latents)),
            self.definiens.headwords,
        )
        self.cleaned = True
        self._prose_support = _ClaimSupport(complete=False)
        if self.reduced is None:
            self._invalidate_consumers()

    def clean_recall_text(self, pos: int, text: str) -> None:
        """Rewrite the stored text of a recalled hole."""

        self._check_position(pos)
        if pos not in self.resolutions:
            raise KeyError(pos)
        resolution = self.resolutions[pos]
        if not isinstance(resolution, RecallResolution):
            raise ValueError(f"position {pos} is not a recall")
        self.resolutions[pos] = RecallResolution(
            text=text,
            source_index=resolution.source_index,
            compressed=resolution.compressed,
        )
        self.cleaned_recalls.add(pos)
        self._resolution_support[pos] = _ClaimSupport(complete=False)
        if self.reduced is None:
            self._invalidate_consumers()

    def set_braces(self, pos: int, shown: bool) -> None:
        """Show or hide the braces round a filled position.

        The braces are text only, so this changes how the position reads
        and nothing else. A headword still to be expanded has no braces,
        and neither has a supplied call, which is itself still to be
        expanded.
        """

        self._check_position(pos)
        if pos not in self.resolutions:
            raise ValueError(
                f"position {pos} is still to be expanded; it has no braces"
            )
        if isinstance(self.resolutions[pos], InjectResolution):
            raise ValueError(f"position {pos} is a supplied call; it has no braces")
        if shown == (pos not in self.unbraced):
            raise ValueError(
                f"position {pos} already has {'its' if shown else 'no'} braces"
            )
        if shown:
            self.unbraced.discard(pos)
        else:
            self.unbraced.add(pos)
        if self.reduced is None:
            self._invalidate_consumers()

    def instances(self) -> tuple[str, ...]:
        """Headwords left unexpanded that this demand's text shows in braces.

        A reduced demand shows the ones its replacement text carried over.
        """

        if self.reduced is not None:
            return self.reduced_instances
        found: list[str] = []
        for pos in range(self.definiens.order):
            resolution = self.resolutions.get(pos)
            if isinstance(resolution, LiteralResolution):
                if resolution.source == "flatten" and pos not in self.unbraced:
                    found.append(resolution.text)
            elif isinstance(resolution, (ExpandResolution, InjectResolution)):
                if not resolution.compressed:
                    found.extend(resolution.child.instances())
        return tuple(dict.fromkeys(found))

    def headword_at(self, pos: int) -> str:
        """Return the original headword demanded at this hole."""

        self._check_position(pos)
        return self.definiens.headwords[pos]

    def ancestor_cycle(self, pos: int) -> Optional["Demand"]:
        """The nearest ancestor with this hole's headword still open.

        Returns the ancestor Demand whose own open holes include the
        headword demanded at `pos` here, walking parent-ward. None if no
        such ancestor exists. Pure read; mutates nothing.
        """

        self._check_position(pos)
        target = self.headword_at(pos)
        node = self.parent
        while node is not None:
            for open_pos in node.open_positions:
                if node.headword_at(open_pos) == target:
                    return node
            node = node.parent
        return None

    @property
    def open_positions(self) -> list[int]:
        """Original hole positions that do not yet have resolutions."""

        return [
            pos for pos in range(self.definiens.order)
            if pos not in self.resolutions
        ]

    @property
    def degree(self) -> int:
        """Open holes in this demand's subtree, computed on read."""

        total = len(self.open_positions)
        for child in self.children().values():
            total += child.degree
        return total

    @property
    def is_resolved(self) -> bool:
        """True when all holes and descendant demands are resolved."""

        if self.open_positions:
            return False

        for resolution in self.resolutions.values():
            if isinstance(resolution, (RecallResolution, LiteralResolution)):
                continue
            if isinstance(resolution, (ExpandResolution, InjectResolution)):
                if not resolution.child.is_resolved:
                    return False
                continue
            raise RuntimeError(f"unknown resolution type: {resolution!r}")

        return True

    def children(self) -> dict[int, "Demand"]:
        """Child demands keyed by original hole position."""

        children: dict[int, Demand] = {}
        for pos, resolution in self.resolutions.items():
            if isinstance(resolution, (ExpandResolution, InjectResolution)):
                children[pos] = resolution.child
            elif not isinstance(
                resolution,
                (RecallResolution, LiteralResolution),
            ):
                raise RuntimeError(f"unknown resolution type: {resolution!r}")
        return children

    def text(self) -> str:
        """Render the current demand without mutating its Definiens."""

        return self._render(escaped=False)

    def escaped_text(self) -> str:
        """Render with inert literal resolutions escaped for re-analysis."""

        return self._render(escaped=True)

    def _render(self, escaped: bool) -> str:
        if self.reduced is not None:
            return self.reduced
        parts = [self.definiens.residual.latent[0]]
        for pos in range(self.definiens.order):
            parts.append(self._render_position(pos, escaped=escaped))
            parts.append(self.definiens.residual.latent[pos + 1])
        return "".join(parts)

    def _render_position(self, pos: int, escaped: bool = False) -> str:
        if pos not in self.resolutions:
            # Still to be expanded: the bare headword.
            return self.headword_at(pos)

        resolution = self.resolutions[pos]
        if isinstance(resolution, InjectResolution):
            # A supplied call is still to be expanded, so it has no braces.
            if resolution.compressed:
                return resolution.abbreviation or self.headword_at(pos)
            if escaped:
                return resolution.child.escaped_text()
            return resolution.child.text()

        if isinstance(resolution, RecallResolution):
            if resolution.compressed:
                text = self.headword_at(pos)
            else:
                text = resolution.text
        elif isinstance(resolution, ExpandResolution):
            if resolution.compressed:
                text = self.headword_at(pos)
            elif escaped:
                text = resolution.child.escaped_text()
            else:
                text = resolution.child.text()
        elif isinstance(resolution, LiteralResolution):
            if escaped and resolution.inert:
                text = _escape_literal(resolution.text)
            else:
                text = resolution.text
        else:
            raise RuntimeError(f"unknown resolution type: {resolution!r}")

        # Dealt with: one pair of braces, unless a person took them out.
        if pos in self.unbraced:
            return text
        return "{" + text + "}"


@dataclass
class Trace:
    """A tree of demands plus the current navigation focus.

    ``responder`` is who is answering now. Every step recorded while it is
    set carries it; ``answered_by`` sets it for a block of steps.
    """

    root: Demand
    active: Demand
    events: list[TraceEvent] = field(default_factory=list)
    responder: Optional[Responder] = None

    @classmethod
    def start(cls, sim, text: str, by: Optional[Responder] = None) -> "Trace":
        """Bootstrap a trace by analysing user text through a Simulator.

        ``by`` is who asks. It stays the trace's responder until changed.
        """

        root = Demand(
            sim.analyse(text),
            provenance=RootProvenance(text),
        )
        trace = cls(root=root, active=root, responder=by)
        root._prose_support = _ClaimSupport((len(trace.events),))
        asked = trace.snapshot(root)
        trace.record_event(
            "trace", f"started from {text!r}",
            TraceChange(text, asked.render, asked, asked),
        )
        return trace

    def record_event(
        self, kind: str, detail: str, change: Optional[TraceChange] = None,
    ) -> TraceEvent:
        """Append one trace event, marked with who is answering now."""

        event = TraceEvent(kind=kind, detail=detail, change=change, by=self.responder)
        self.events.append(event)
        return event

    @contextmanager
    def answered_by(self, responder: Optional[Responder]) -> Iterator["Trace"]:
        """Mark the steps recorded in this block as answered by ``responder``.

        The earlier responder comes back afterwards, also after a refusal.
        None marks the steps as not recorded.
        """
        earlier, self.responder = self.responder, responder
        try:
            yield self
        finally:
            self.responder = earlier

    def address_of(self, node: Demand) -> tuple[int, ...]:
        """Locate a member by original hole positions, using identity."""
        path = []
        seen = set()
        while node is not self.root:
            if id(node) in seen or node.parent is None:
                raise ValueError("demand is not attached to this trace")
            seen.add(id(node))
            parent = node.parent
            pos = next(
                (pos for pos, child in parent.children().items() if child is node),
                None,
            )
            if pos is None:
                raise ValueError("demand is not attached to this trace")
            path.append(pos)
            node = parent
        return tuple(reversed(path))

    def snapshot(self, node: Demand) -> NodeSnapshot:
        """Freeze the local residue, delivered arguments and provenance."""
        return NodeSnapshot(
            address=self.address_of(node),
            render=node.text(),
            latents=tuple(node.definiens.residual.latent),
            headwords=tuple(node.definiens.headwords),
            arguments=tuple(
                ArgumentSnapshot(
                    pos, node.headword_at(pos), node._render_position(pos),
                    type(resolution).__name__,
                    getattr(resolution, "source_index", None),
                )
                for pos, resolution in sorted(node.resolutions.items())
            ),
            provenance=type(node.provenance).__name__,
            source_index=getattr(node.provenance, "source_index", None),
            source_text=getattr(node.provenance, "text", None),
            reduction=node.reduced,
        )

    def reduce_node(
        self, node: Demand, text: str, detail: str,
        instances: tuple[str, ...] = (),
    ) -> TraceEvent:
        """Apply and record an evaluator response with its exact stimulus.

        ``instances`` are the headwords left unexpanded that the response
        still names in braces; ``split_response`` finds them.
        """
        before = self.snapshot(node)
        support = node.claim_support()
        node.set_reduction(text, instances)
        node._reduction_support = _combine_support(support, event_index=len(self.events))
        return self.record_event(
            "reduce", detail,
            TraceChange(
                before.render, text, before, self.snapshot(node),
                dependencies=support.event_indexes, dependencies_complete=support.complete,
            ),
        )

    def unreduce_node(self, node: Demand, detail: str) -> TraceEvent:
        """Reopen the original expression and invalidate consumers, keeping history."""
        before = self.snapshot(node)
        if node.reduced is None:
            raise ValueError("node is not reduced")
        support = node.claim_support()
        node.clear_reduction()
        after = self.snapshot(node)
        return self.record_event(
            "unreduce", detail,
            TraceChange(
                before.render, after.render, before, after,
                dependencies=support.event_indexes, dependencies_complete=support.complete,
            ),
        )

    def expand_node(
        self, sim, node: Demand, pos: int, index: int, detail: str,
        replacement: Optional[str] = None,
    ) -> TraceEvent:
        """Apply dictionary entry ``index`` at an open hole as a child demand.

        The entry text is instantiated for the demanded call and analysed by
        ``sim`` here, so the recorded evidence is exactly what was inserted.

        With ``replacement``, the person replaces the definition's text as
        it goes in. That is three recorded steps: the entry is applied, the
        headwords still in its text are left unexpanded, and the text is
        replaced. A value therefore answers the wording of one entry, never
        a bare headword. A replacement that names any other headword is
        refused before anything is recorded. Returns the entry step.
        """
        before = self.snapshot(node)
        use = self._entry_use(sim, node, pos, index)
        definiens = sim.analyse(use.text)
        carried: tuple[str, ...] = ()
        if replacement is not None:
            if not replacement.strip():
                raise ValueError("a replacement needs some text")
            carried, others = split_response(sim, definiens.headwords, replacement)
            if others:
                raise ValueError(
                    f"{others} are headwords; a replacement may name only "
                    "headwords of the text it replaces, written in braces"
                )
        child = Demand(definiens, provenance=ExpandProvenance(index))
        node.resolve_expand(pos, child, index)
        node._resolution_support[pos] = _ClaimSupport((len(self.events),))
        event = self.record_event(
            "expand", detail,
            TraceChange(use.call, use.text, before, self.snapshot(node), pos, entry=use),
        )
        if replacement is not None:
            if child.open_positions:
                self._flatten(
                    child, list(child.open_positions),
                    f"{detail}: headwords left unexpanded by the replacement",
                )
            self.reduce_node(
                child, replacement, f"{detail}: text replaced", instances=carried,
            )
        return event

    def recall_node(
        self, sim, node: Demand, pos: int, index: int, detail: str,
        compressed: bool = False,
    ) -> TraceEvent:
        """Fill an open hole with entry ``index``'s instantiated text, literally."""
        before = self.snapshot(node)
        use = self._entry_use(sim, node, pos, index)
        node.resolve_recall(pos, use.text, index, compressed=compressed)
        node._resolution_support[pos] = _ClaimSupport((len(self.events),))
        return self.record_event(
            "recall", detail,
            TraceChange(use.call, use.text, before, self.snapshot(node), pos, entry=use),
        )

    @staticmethod
    def _entry_use(sim, node: Demand, pos: int, index: int) -> EntryUse:
        node._check_open_position(pos)
        call = node.headword_at(pos)
        if index not in sim.entry_indexes(call):
            if index in sim.clause_indexes(call):
                raise ValueError(f"E{index} requires a form that {call!r} does not have")
            raise ValueError(f"E{index} does not define {call!r}")
        return sim.entry_use(index, call)

    def inject_node(
        self, node: Demand, pos: int, child: Demand, text: str, detail: str,
    ) -> TraceEvent:
        """Record a supplied fuller call of the demanded headword.

        Only a call of the same headword with arguments supplied is taken:
        the list of members, say, or the next value of a counter. A value is
        refused here. It goes in through a definition: apply an entry and
        replace its text (``expand_node`` with ``replacement``).
        """
        node._check_open_position(pos)
        stimulus = node.headword_at(pos)
        if not _is_fuller_call(stimulus, child.definiens):
            raise ValueError(
                f"{text!r} is not a fuller call of {stimulus!r}; a value goes "
                "in through a definition: expand an entry and replace its text"
            )
        before = self.snapshot(node)
        node.resolve_inject(pos, child)
        node._resolution_support[pos] = _ClaimSupport((len(self.events),))
        return self.record_event(
            "inject", detail,
            TraceChange(stimulus, text, before, self.snapshot(node), pos),
        )

    def clean_node(
        self, node: Demand, latents: list[str], detail: str,
    ) -> TraceEvent:
        """Record a residual wording edit, even beneath a reduction."""
        before = self.snapshot(node)
        support = node.claim_support(underlying=True)
        node.set_latents(latents)
        node._prose_support = _combine_support(support, event_index=len(self.events))
        after = self.snapshot(node)
        return self.record_event(
            "clean", detail,
            TraceChange(
                _snapshot_prose(before), _snapshot_prose(after), before, after,
                dependencies=support.event_indexes, dependencies_complete=support.complete,
            ),
        )

    def clean_recall(
        self, node: Demand, pos: int, text: str, detail: str,
    ) -> TraceEvent:
        """Record the actual recalled text, even when its display is folded."""
        before = self.snapshot(node)
        resolution = node.resolutions.get(pos)
        if not isinstance(resolution, RecallResolution):
            raise ValueError(f"position {pos} is not a recall")
        stimulus = resolution.text
        support = node.claim_support(underlying=True)
        node.clean_recall_text(pos, text)
        node._resolution_support[pos] = _combine_support(support, event_index=len(self.events))
        return self.record_event(
            "clean", detail,
            TraceChange(
                stimulus, text, before, self.snapshot(node), pos,
                dependencies=support.event_indexes, dependencies_complete=support.complete,
            ),
        )

    def set_braces_node(
        self, node: Demand, pos: int, shown: bool, detail: str,
    ) -> TraceEvent:
        """Record taking out, or putting back, the braces round a filled position.

        The braces are text, so this is a wording edit like any other: the
        record says the text means the same with the change.
        """
        before = self.snapshot(node)
        support = node.claim_support(underlying=True)
        node.set_braces(pos, shown)
        node._resolution_support[pos] = _combine_support(support, event_index=len(self.events))
        after = self.snapshot(node)
        return self.record_event(
            "clean", detail,
            TraceChange(
                _snapshot_prose(before), _snapshot_prose(after), before, after, pos,
                dependencies=support.event_indexes, dependencies_complete=support.complete,
            ),
        )

    def up(self) -> None:
        """Move active focus to the parent demand."""

        if self.active.parent is None:
            raise ValueError("already at root")
        self.active = self.active.parent

    def down(self, pos: int) -> None:
        """Move active focus to a child demand at position."""

        children = self.active.children()
        if pos not in children:
            raise ValueError(f"no child at position {pos}")
        self.active = children[pos]

    def flatten_active(self) -> list[int]:
        """Flatten every open position on the active demand."""

        positions = list(self.active.open_positions)
        if positions:
            self._flatten(self.active, positions, _format_position_event(positions))
        return positions

    def flatten_active_position(self, pos: int) -> list[int]:
        """Flatten one open position on the active demand."""

        self.active._check_open_position(pos)
        self._flatten(self.active, [pos], f"active position {pos}")
        return [pos]

    def flatten_node(self, node: Demand, positions: list[int], detail: str) -> TraceEvent:
        """Leave the headwords at open positions of any attached demand unexpanded."""
        positions = list(positions)
        if not positions or len(set(positions)) != len(positions):
            raise ValueError("flatten needs distinct positions")
        for pos in positions:
            node._check_open_position(pos)
        return self._flatten(node, positions, detail)

    def issue(self, detail: str) -> TraceEvent:
        """Issue the root's current result as the trace's answer.

        A step in its own right: the person declares that this result is the
        prediction. The evidence freezes the result and the event indexes it
        rests on at this moment. Nothing is locked; work recorded afterwards
        (reopening and redoing, say) belongs to a later issue, and this one
        keeps what it froze.
        """
        if not self.is_complete:
            raise ValueError("cannot issue: the trace still has open holes")
        root = self.snapshot(self.root)
        support = self.root.claim_support()
        asked = getattr(self.root.provenance, "text", "") or _snapshot_prose(root)
        return self.record_event(
            "issue", detail,
            TraceChange(
                asked, root.render, root, root,
                dependencies=support.event_indexes, dependencies_complete=support.complete,
            ),
        )

    def _flatten(self, node: Demand, positions: list[int], detail: str) -> TraceEvent:
        """Leave headwords unexpanded, in braces, and record which ones."""
        before = self.snapshot(node)
        headwords = [node.headword_at(pos) for pos in positions]
        for pos, headword in zip(positions, headwords):
            node.resolve_literal(pos, headword, inert=True, source="flatten")
            node._resolution_support[pos] = _ClaimSupport((len(self.events),))
        listed = ", ".join(headwords)
        return self.record_event(
            "flatten", detail,
            TraceChange(
                listed, listed, before, self.snapshot(node),
                positions[0] if len(positions) == 1 else None,
            ),
        )

    @property
    def worklist(self) -> list[tuple[Demand, int]]:
        """Open positions across the tree, depth-first left-to-right."""

        out: list[tuple[Demand, int]] = []

        def walk(demand: Demand) -> None:
            for pos in demand.open_positions:
                out.append((demand, pos))
            for pos in sorted(demand.children()):
                walk(demand.children()[pos])

        walk(self.root)
        return out

    @property
    def is_complete(self) -> bool:
        return self.root.is_resolved


def _snapshot_prose(snapshot: NodeSnapshot) -> str:
    """Render residual prose with its recorded arguments, ignoring overlay."""
    arguments = {arg.position: arg.text for arg in snapshot.arguments}
    parts = [snapshot.latents[0]]
    for pos, headword in enumerate(snapshot.headwords):
        parts.extend((arguments.get(pos, headword), snapshot.latents[pos + 1]))
    return "".join(parts)


def _escape_literal(text: str) -> str:
    """Escape literal text for the tokeniser's backtick rule."""

    return "`" + text.replace("`", "") + "`"


def _format_positions(positions: list[int]) -> str:
    return ", ".join(str(pos) for pos in positions)


def _format_position_event(positions: list[int]) -> str:
    if len(positions) == 1:
        return f"active position {positions[0]}"
    return f"active positions {_format_positions(positions)}"


def split_response(sim, allowed, text: str) -> tuple[tuple[str, ...], list[str]]:
    """Sort the headwords a response names.

    ``allowed`` are the headwords left unexpanded in the text being
    replaced. A response may carry one of them over by writing it in
    braces, as it stood. Returns ``(carried, others)``: the allowed ones
    the response names in braces, and every other headword it names.
    Backtick-escaped text is never a headword.
    """

    carried: list[str] = []
    remainder = text
    for headword in sorted(dict.fromkeys(allowed), key=len, reverse=True):
        token = "{" + headword + "}"
        if token in remainder:
            carried.append(headword)
            remainder = remainder.replace(token, " ")
    others = sorted(set(sim.analyse(remainder).headwords))
    return tuple(carried), others


def _is_fuller_call(demanded: str, supplied: Definiens) -> bool:
    """Whether the supplied text is one call of the demanded headword and
    nothing else, different from the demand and with no fewer arguments."""

    if supplied.order != 1 or any(supplied.residual.latent):
        return False
    try:
        asked = HeadwordCall.parse(demanded)
        given = HeadwordCall.parse(supplied.headwords[0])
    except HeadwordApplicationError:
        return False
    return (
        given.stem == asked.stem
        and given.text != asked.text
        and given.arity >= asked.arity
    )
