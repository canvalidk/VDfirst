"""Layer 1: Frozen address-keyed DerivationRecord and offline because-trace explain().

Every runtime occurrence has a unique structural address (e.g. ``root/q0``,
``MaterialObject(A).net-force``) so repeated identical wordings retain distinct
records, shared lazy thunks link back to one computation, and forced WHNF record
admissions sit directly inside causal dependency cones.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from typing import Any, Iterator, Optional

from .terms import Term, display_term, serialize_term


@dataclass(frozen=True)
class EffectTag:
    """Typed algebraic effect provenance carried by every recorded step."""

    kind: str = "pure"  # pure | witness | model | convention | random | oracle | derived
    sheets: tuple[str, ...] = ()
    detail: str = ""
    budget_id: Optional[str] = None
    oracle_id: Optional[str] = None
    dossier_ref: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind}
        if self.sheets:
            out["sheets"] = list(self.sheets)
        if self.detail:
            out["detail"] = self.detail
        if self.budget_id is not None:
            out["budget_id"] = self.budget_id
        if self.oracle_id is not None:
            out["oracle_id"] = self.oracle_id
        if self.dossier_ref is not None:
            out["dossier_ref"] = self.dossier_ref
        return out


@dataclass(frozen=True)
class RecoveryRecord:
    """What one step got from an object it had to open.

    ``object`` is the place where the object was opened. ``what`` is one of:

    - ``kind``: it is of kind ``detail``, which entry ``entry`` asks for;
    - ``ruled-out``: it is not of the form ``detail``, so ``entry`` was ruled out;
    - ``not-kind``: it is not of kind ``detail``, and an object was to be made over one;
    - ``slot``: the value of its slot ``detail``;
    - ``no-slot``: it has no slot ``detail``;
    - ``base``: the object of a more general kind it is made over, ``detail``;
    - ``name``: its name;
    - ``shown``: its kind and name were shown in a wording.

    ``entry`` is the entry being matched, when it was recovered for that.
    """

    object: str
    what: str
    detail: str = ""
    entry: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v or k in ("object", "what")}


@dataclass(frozen=True)
class EntryUseRecord:
    """Frozen evidence for one Pick / entry application.

    ``actuals`` and ``text`` are the parameters' arguments and the definition as
    they read before anything is opened, so they never depend on what was.
    ``less_specific`` are entries that fit but gave way to a more specific one.
    """

    index: int
    stem: str
    label: str
    role: str
    entry_line: str
    source_line: int
    all_clauses: tuple[tuple[int, str], ...]
    matching_candidates: tuple[tuple[int, str], ...]
    choice_kind: str  # "only" | "forced" | "judged"
    bindings: tuple[tuple[str, str], ...] = ()
    actuals: tuple[tuple[str, str], ...] = ()
    text: str = ""
    less_specific: tuple[int, ...] = ()

    @property
    def entry_id(self) -> str:
        return f"E{self.index}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "entry_id": self.entry_id,
            "stem": self.stem,
            "label": self.label,
            "role": self.role,
            "entry_line": self.entry_line,
            "source_line": self.source_line,
            "all_clauses": [list(c) for c in self.all_clauses],
            "matching_candidates": [list(c) for c in self.matching_candidates],
            "choice_kind": self.choice_kind,
            "bindings": [list(b) for b in self.bindings],
            "actuals": [list(a) for a in self.actuals],
            "text": self.text,
            "less_specific": list(self.less_specific),
        }


@dataclass(frozen=True)
class StepRecord:
    """One frozen runtime step in the Layer 1 execution proof term."""

    address: str
    kind: str  # call | construct | field | residue | wall | branch | parameter | literal | link | halt
    expression: str
    value_display: str
    value_json: Any
    dependencies: tuple[str, ...] = ()
    effect: EffectTag = field(default_factory=EffectTag)
    entry_use: Optional[EntryUseRecord] = None
    stimulus: Optional[str] = None
    reply: Optional[str] = None
    template: Optional[str] = None
    forced_holes: tuple[int, ...] = ()
    branch_chosen: Optional[str] = None
    target_step: Optional[str] = None
    ctor: Optional[str] = None
    obj_id: Optional[str] = None
    allocated_fields: tuple[str, ...] = ()
    admission_steps: tuple[str, ...] = ()
    recovered: tuple[RecoveryRecord, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "address": self.address,
            "kind": self.kind,
            "expression": self.expression,
            "value_display": self.value_display,
            "value": self.value_json,
            "dependencies": list(self.dependencies),
            "effect": self.effect.to_dict(),
        }
        if self.entry_use is not None:
            out["entry_use"] = self.entry_use.to_dict()
        if self.stimulus is not None:
            out["stimulus"] = self.stimulus
        if self.reply is not None:
            out["reply"] = self.reply
        if self.template is not None:
            out["template"] = self.template
        if self.forced_holes:
            out["forced_holes"] = list(self.forced_holes)
        if self.branch_chosen is not None:
            out["branch_chosen"] = self.branch_chosen
        if self.target_step is not None:
            out["target_step"] = self.target_step
        if self.ctor is not None:
            out["ctor"] = self.ctor
        if self.obj_id is not None:
            out["obj_id"] = self.obj_id
        if self.allocated_fields:
            out["allocated_fields"] = list(self.allocated_fields)
        if self.admission_steps:
            out["admission_steps"] = list(self.admission_steps)
        if self.recovered:
            out["recovered"] = [r.to_dict() for r in self.recovered]
        return out


@dataclass(frozen=True)
class QuestionOutcome:
    """Top-level recorded outcome for one query in a DerivationRecord."""

    question: str
    root_step: str
    answer_display: str
    answer_json: Any
    provenance_steps: tuple[str, ...]
    forced_constructors: tuple[tuple[str, str, str], ...]  # (step_addr, ctor, obj_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "root_step": self.root_step,
            "answer_display": self.answer_display,
            "answer": self.answer_json,
            "provenance_steps": list(self.provenance_steps),
            "forced_constructors": [
                {"step": s, "ctor": c, "obj_id": o} for s, c, o in self.forced_constructors
            ],
        }


@dataclass(frozen=True)
class DerivationRecord:
    """Frozen Layer 1 execution proof term for one run of a compiled VD dictionary."""

    version: int
    dictionary_id: str
    dictionary_name: str
    content_hash: str
    source: str
    handler_name: str
    questions: tuple[QuestionOutcome, ...]
    steps: dict[str, StepRecord]
    step_order: tuple[str, ...]
    replay_verified: bool = False
    verification: str = "unchecked"
    witness_snapshot: Optional[dict[str, Any]] = None

    def provenance_cone(self, step_address: str) -> tuple[str, ...]:
        """Return all causal ancestor step addresses reachable from ``step_address``."""
        visited: set[str] = set()
        order: list[str] = []
        stack = [(step_address, False)]
        while stack:
            addr, done = stack.pop()
            if done:
                order.append(addr)
                continue
            if addr in visited or addr not in self.steps:
                continue
            visited.add(addr)
            step = self.steps[addr]
            before = [*step.dependencies, *step.admission_steps]
            if step.target_step is not None:
                before.append(step.target_step)
            stack.append((addr, True))
            stack += [(item, False) for item in reversed(before)]
        return tuple(order)

    def forced_constructors_for(self, step_address: str) -> tuple[tuple[str, str, str], ...]:
        """All WHNF record constructors irreducibly forced in ``step_address``'s provenance cone."""
        out: list[tuple[str, str, str]] = []
        for addr in self.provenance_cone(step_address):
            step = self.steps[addr]
            if step.kind == "construct" and step.ctor is not None and step.obj_id is not None:
                out.append((addr, step.ctor, step.obj_id))
        return tuple(out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "dictionary_id": self.dictionary_id,
            "dictionary_name": self.dictionary_name,
            "content_hash": self.content_hash,
            "source": self.source,
            "handler_name": self.handler_name,
            "replay_verified": self.replay_verified,
            "verification": self.verification,
            "witness_snapshot": self.witness_snapshot,
            "questions": [q.to_dict() for q in self.questions],
            "step_order": list(self.step_order),
            "steps": {addr: self.steps[addr].to_dict() for addr in self.step_order},
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


def explain(record: DerivationRecord, *, why: Optional[str] = None) -> str:
    """Render an offline human-readable because-trace without re-evaluating anything."""
    if why is not None:
        if why not in record.steps:
            raise ValueError(f"No recorded step {why!r} in this derivation")
        step = record.steps[why]
        targets = [(step.expression, why, step.value_display)]
    else:
        targets = [(q.question, q.root_step, q.answer_display) for q in record.questions]

    blocks: list[str] = []
    for title, root_addr, answer_display in targets:
        lines = [f"{title} = {answer_display}  [according to {record.dictionary_id}]"]
        seen: set[str] = set()
        # Each step says which to show inside it next, so a deep one needs no deep calls.
        inside = [_render_step(record, root_addr, depth=1, lines=lines, seen=seen)]
        while inside:
            step_id = next(inside[-1], None)
            if step_id is None:
                inside.pop()
            else:
                inside.append(_render_step(record, step_id, depth=len(inside) + 1, lines=lines, seen=seen))
        ctors = record.forced_constructors_for(root_addr)
        if ctors:
            admitted = ", ".join(f"{c}({o})" for _, c, o in ctors)
            lines.append(f"  Admitted objects forced to WHNF: {admitted}.")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _render_step(
    record: DerivationRecord,
    addr: str,
    *,
    depth: int,
    lines: list[str],
    seen: set[str],
) -> Iterator[str]:
    """Say how a step went, and yield each step to show inside it."""
    if addr in seen or addr not in record.steps:
        return
    seen.add(addr)
    step = record.steps[addr]
    indent = "  " * depth

    if step.kind == "link" and step.target_step is not None:
        lines.append(f"{indent}Shared {step.expression} -> {step.target_step} (= {step.value_display}).")
        yield step.target_step
        return

    if step.kind == "construct":
        slots = ", ".join(step.allocated_fields) if step.allocated_fields else "(none)"
        lines.append(
            f"{indent}Admitted {step.ctor}({step.obj_id}) at {addr} "
            f"(lazy slots allocated: {slots})."
        )
        for dep in step.dependencies:
            yield dep
        return

    if step.kind == "field":
        lines.append(
            f"{indent}Projected {step.expression} = {step.value_display} "
            f"(forced admission: {', '.join(step.admission_steps) or 'none'})."
        )
        for adm in step.admission_steps:
            yield adm
        for dep in step.dependencies:
            if dep not in step.admission_steps:
                yield dep
        return

    if step.kind == "call" and step.entry_use is not None:
        eu = step.entry_use
        choice_note = ""
        if eu.choice_kind == "judged":
            others = ", ".join(f"E{i}[{lbl}]" for i, lbl in eu.matching_candidates if i != eu.index)
            choice_note = f" (chosen over {others})"
        elif eu.choice_kind == "forced":
            ruled_out = ", ".join(
                f"E{i}[{lbl}]" for i, lbl in eu.all_clauses
                if (i, lbl) not in eu.matching_candidates
            )
            choice_note = f" (forced by form; ruled out {ruled_out})"
        lines.append(
            f"{indent}Because {step.expression} uses {eu.entry_id}[{eu.label}]: "
            f"{eu.entry_line}{choice_note}."
        )
        for adm in step.admission_steps:
            yield adm
        for dep in step.dependencies:
            if dep not in step.admission_steps:
                yield dep
        return

    if step.kind == "wall":
        tag = step.effect.kind
        sheets = f" sheets={list(step.effect.sheets)}" if step.effect.sheets else ""
        lines.append(
            f'{indent}Wall [{tag}{sheets}]: “{step.stimulus}” -> “{step.value_display}”.'
        )
        for dep in step.dependencies:
            yield dep
        return

    if step.kind == "branch":
        for dep in step.dependencies:
            yield dep
        lines.append(
            f'{indent}Branch choice on “{step.stimulus}”: took {step.branch_chosen} -> {step.value_display}.'
        )
        return

    if step.kind == "residue":
        for dep in step.dependencies:
            yield dep
        tag = step.effect.kind
        lines.append(
            f'{indent}Reader [{tag}] took “{step.stimulus}” to mean “{step.value_display}”.'
        )
        return

    if step.kind == "halt":
        lines.append(f"{indent}Halted on {step.expression}: {step.value_display}.")
        for dep in step.dependencies:
            yield dep
        return

    if step.kind == "literal":
        return

    for dep in step.dependencies:
        yield dep
