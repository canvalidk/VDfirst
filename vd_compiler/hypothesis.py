"""Layer 2: Pure HypothesisSet projection over a frozen Layer 1 DerivationRecord.

Sorts every step inside a query's causal provenance cone into:
- ``theory_steps``: dictionary entry applications (``only`` / ``forced`` / ``judged``)
- ``admitted_objects``: WHNF-forced Haskell record constructors in the provenance cone
- ``execution_members``: pure substitutions, witness readings, judged entry choices,
  branch directives, and admitted oracle invocations
- ``world_members``: deduplicated per-sheet ``scene_fidelity`` commitments (excluding
  stipulated sheets), ``model`` commitments (linked to shared tolerance budgets ε),
  ``derived`` persistence bindings, and ``random`` draws
- ``non_world_context``: ``convention`` steps (axis sign, units, 1D zero-vector, list order)

Honesty invariants (from PR #7 / VD-docs):
- Pure projection of Layer 1 — performs zero evaluation or hidden inference.
- Explicitly sets ``is_upper_bound_only = True`` (used commitments bound needed ones).
- Explicitly sets ``observation_side_attached = False`` unless an observation step exists.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .record import DerivationRecord, StepRecord
from .witness import FrozenWitnessState


@dataclass(frozen=True)
class TheoryStep:
    step_address: str
    entry_id: str
    stem: str
    label: str
    role: str
    choice_kind: str  # only | forced | judged
    entry_line: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_address": self.step_address,
            "entry_id": self.entry_id,
            "stem": self.stem,
            "label": self.label,
            "role": self.role,
            "choice_kind": self.choice_kind,
            "entry_line": self.entry_line,
        }


@dataclass(frozen=True)
class AdmittedObjectCommitment:
    step_address: str
    ctor: str
    obj_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_address": self.step_address,
            "ctor": self.ctor,
            "obj_id": self.obj_id,
        }


@dataclass(frozen=True)
class ExecutionMember:
    kind: str  # pure_substitution | witness_reading | judged_choice | branch_directive | oracle_use
    step_address: str
    description: str
    sheets: tuple[str, ...] = ()
    oracle_id: Optional[str] = None
    dossier_ref: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "step_address": self.step_address,
            "description": self.description,
        }
        if self.sheets:
            out["sheets"] = list(self.sheets)
        if self.oracle_id is not None:
            out["oracle_id"] = self.oracle_id
        if self.dossier_ref is not None:
            out["dossier_ref"] = self.dossier_ref
        return out


@dataclass(frozen=True)
class WorldMember:
    kind: str  # scene_fidelity | model_commitment | derived_persistence | random_boundary
    key: str
    description: str
    step_addresses: tuple[str, ...]
    budget_id: Optional[str] = None
    stipulated: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "key": self.key,
            "description": self.description,
            "step_addresses": list(self.step_addresses),
            "stipulated": self.stipulated,
        }
        if self.budget_id is not None:
            out["budget_id"] = self.budget_id
        return out


@dataclass(frozen=True)
class ContextMember:
    kind: str  # convention | stipulated_sheet
    step_address: str
    description: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "step_address": self.step_address,
            "description": self.description,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class HypothesisSet:
    """Layer 2 pure projection organizing everything standing behind one prediction."""

    dictionary_id: str
    question: str
    answer_display: str
    prediction_text: str
    theory_steps: tuple[TheoryStep, ...]
    admitted_objects: tuple[AdmittedObjectCommitment, ...]
    execution_members: tuple[ExecutionMember, ...]
    world_members: tuple[WorldMember, ...]
    non_world_context: tuple[ContextMember, ...]
    tolerance_budgets: dict[str, tuple[str, ...]]
    witness_hash: Optional[str] = None
    replay_verified: bool = False
    is_upper_bound_only: bool = True
    observation_side_attached: bool = False

    def world_member_keys(self, kind: Optional[str] = None) -> tuple[str, ...]:
        return tuple(
            m.key for m in self.world_members if kind is None or m.kind == kind
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "dictionary_id": self.dictionary_id,
            "question": self.question,
            "answer_display": self.answer_display,
            "prediction_text": self.prediction_text,
            "replay_verified": self.replay_verified,
            "witness_hash": self.witness_hash,
            "honesty_flags": {
                "is_upper_bound_only": self.is_upper_bound_only,
                "observation_side_attached": self.observation_side_attached,
            },
            "theory_steps": [t.to_dict() for t in self.theory_steps],
            "admitted_objects": [a.to_dict() for a in self.admitted_objects],
            "execution_members": [e.to_dict() for e in self.execution_members],
            "world_members": [w.to_dict() for w in self.world_members],
            "non_world_context": [c.to_dict() for c in self.non_world_context],
            "tolerance_budgets": {k: list(v) for k, v in self.tolerance_budgets.items()},
        }

    def format_summary(self) -> str:
        lines = [
            f"Prediction: {self.prediction_text}",
            f"  Theory steps: {len(self.theory_steps)} "
            f"(judged: {sum(1 for t in self.theory_steps if t.choice_kind == 'judged')})",
        ]
        if self.admitted_objects:
            objs = ", ".join(f"{a.ctor}({a.obj_id})" for a in self.admitted_objects)
            lines.append(f"  Admitted objects (WHNF): {objs}")
        lines.append(f"  Execution members ({len(self.execution_members)}):")
        for em in self.execution_members:
            lines.append(f"    - [{em.kind}] {em.description}")
        lines.append(f"  World members ({len(self.world_members)}):")
        for wm in self.world_members:
            bnote = f" [budget:{wm.budget_id}]" if wm.budget_id else ""
            lines.append(f"    - [{wm.kind}] {wm.key}: {wm.description}{bnote}")
        if self.non_world_context:
            lines.append(f"  Non-world context ({len(self.non_world_context)}):")
            for cm in self.non_world_context:
                lines.append(f"    - [{cm.kind}] {cm.description}")
        lines.append(
            f"  Flags: upper_bound_only={self.is_upper_bound_only}, "
            f"observation_side_attached={self.observation_side_attached}"
        )
        return "\n".join(lines)


def build_hypothesis_set(
    record: DerivationRecord,
    *,
    question_index: int = 0,
    witness_state: Optional[FrozenWitnessState] = None,
    observation_side_attached: bool = False,
) -> HypothesisSet:
    """Pure Layer-2 projection of a frozen ``DerivationRecord`` for one question."""
    if question_index < 0 or question_index >= len(record.questions):
        raise IndexError(f"question_index {question_index} out of range (len={len(record.questions)})")

    q = record.questions[question_index]
    cone = q.provenance_steps if q.provenance_steps else record.provenance_cone(q.root_step)

    theory_steps: list[TheoryStep] = []
    admitted_objects: list[AdmittedObjectCommitment] = []
    execution_members: list[ExecutionMember] = []
    world_members: list[WorldMember] = []
    non_world_context: list[ContextMember] = []
    budgets: dict[str, list[str]] = {}

    # Track per-sheet citations so shared witness sheets deduplicate into ONE scene_fidelity member!
    sheet_citations: dict[str, list[str]] = {}
    seen_admitted: set[str] = set()

    for addr in cone:
        step: Optional[StepRecord] = record.steps.get(addr)
        if step is None:
            continue

        # 1. Forced WHNF object constructor admissions
        if step.kind == "construct" and step.ctor is not None and step.obj_id is not None:
            if addr not in seen_admitted:
                seen_admitted.add(addr)
                admitted_objects.append(
                    AdmittedObjectCommitment(
                        step_address=addr,
                        ctor=step.ctor,
                        obj_id=step.obj_id,
                    )
                )

        # 2. Theory entry applications + judged choices
        if step.kind == "call" and step.entry_use is not None:
            eu = step.entry_use
            theory_steps.append(
                TheoryStep(
                    step_address=addr,
                    entry_id=eu.entry_id,
                    stem=eu.stem,
                    label=eu.label,
                    role=eu.role,
                    choice_kind=eu.choice_kind,
                    entry_line=eu.entry_line,
                )
            )
            if eu.choice_kind == "judged":
                others = ", ".join(
                    f"E{i}[{lbl}]" for i, lbl in eu.matching_candidates if i != eu.index
                )
                execution_members.append(
                    ExecutionMember(
                        kind="judged_choice",
                        step_address=addr,
                        description=f"Chose {eu.entry_id}[{eu.label}] for {eu.stem} over {others}",
                    )
                )

        # 3. Branch directives (human :then/:else)
        if step.kind == "branch" and step.reply in (":then", ":else"):
            execution_members.append(
                ExecutionMember(
                    kind="branch_directive",
                    step_address=addr,
                    description=f"Branch {step.reply} on “{step.stimulus}”",
                )
            )

        # 4. Sort residue / wall / effect-bearing steps by typed EffectTag
        if step.kind in ("residue", "wall", "branch"):
            eff = step.effect
            if eff.kind == "pure":
                # Skip trivial single-hole pass-throughs ("□") from substitution clutter
                if step.template != "□" and step.stimulus is not None:
                    execution_members.append(
                        ExecutionMember(
                            kind="pure_substitution",
                            step_address=addr,
                            description=f"“{step.stimulus}” -> “{step.value_display}”",
                        )
                    )
            elif eff.kind == "convention":
                non_world_context.append(
                    ContextMember(
                        kind="convention",
                        step_address=addr,
                        description=f"“{step.stimulus}” -> “{step.value_display}”",
                        detail=eff.detail,
                    )
                )
            elif eff.kind == "witness":
                execution_members.append(
                    ExecutionMember(
                        kind="witness_reading",
                        step_address=addr,
                        description=f"Read “{step.stimulus}” -> “{step.value_display}” from sheets {list(eff.sheets)}",
                        sheets=eff.sheets,
                    )
                )
                for sheet_id in eff.sheets:
                    sheet_citations.setdefault(sheet_id, []).append(addr)
            elif eff.kind == "model":
                key = eff.detail or f"model:{addr}"
                world_members.append(
                    WorldMember(
                        kind="model_commitment",
                        key=key,
                        description=f"“{step.stimulus}” -> “{step.value_display}”",
                        step_addresses=(addr,),
                        budget_id=eff.budget_id,
                    )
                )
                if eff.budget_id is not None:
                    budgets.setdefault(eff.budget_id, []).append(addr)
            elif eff.kind == "oracle":
                execution_members.append(
                    ExecutionMember(
                        kind="oracle_use",
                        step_address=addr,
                        description=f"Oracle {eff.oracle_id}: “{step.stimulus}” -> “{step.value_display}”",
                        oracle_id=eff.oracle_id,
                        dossier_ref=eff.dossier_ref,
                    )
                )
            elif eff.kind == "derived":
                world_members.append(
                    WorldMember(
                        kind="derived_persistence",
                        key=eff.detail or f"derived:{addr}",
                        description=f"Reused derived value “{step.stimulus}” -> “{step.value_display}”",
                        step_addresses=(addr,),
                    )
                )
            elif eff.kind == "random":
                world_members.append(
                    WorldMember(
                        kind="random_boundary",
                        key=eff.detail or f"random:{addr}",
                        description=f"Observed draw “{step.stimulus}” -> “{step.value_display}”",
                        step_addresses=(addr,),
                    )
                )

    # 5. Emit deduplicated per-sheet scene_fidelity WorldMembers (or non-world context if stipulated!)
    for sheet_id, addrs in sheet_citations.items():
        is_stip = witness_state.is_stipulated(sheet_id) if witness_state is not None else False
        if is_stip:
            non_world_context.append(
                ContextMember(
                    kind="stipulated_sheet",
                    step_address=addrs[0],
                    description=f"Stipulated sheet:{sheet_id} (cited by {len(addrs)} step(s))",
                    detail=f"sheet:{sheet_id}",
                )
            )
        else:
            world_members.insert(
                0,
                WorldMember(
                    kind="scene_fidelity",
                    key=f"sheet:{sheet_id}",
                    description=f"Fidelity of witness sheet:{sheet_id} (cited by {len(addrs)} reading(s))",
                    step_addresses=tuple(addrs),
                    stipulated=False,
                ),
            )

    prediction_text = f"{q.question} = {q.answer_display} [according to {record.dictionary_id}]"
    return HypothesisSet(
        dictionary_id=record.dictionary_id,
        question=q.question,
        answer_display=q.answer_display,
        prediction_text=prediction_text,
        theory_steps=tuple(theory_steps),
        admitted_objects=tuple(admitted_objects),
        execution_members=tuple(execution_members),
        world_members=tuple(world_members),
        non_world_context=tuple(non_world_context),
        tolerance_budgets={k: tuple(v) for k, v in budgets.items()},
        witness_hash=witness_state.content_hash if witness_state is not None else None,
        replay_verified=record.replay_verified,
        is_upper_bound_only=True,
        observation_side_attached=observation_side_attached,
    )
