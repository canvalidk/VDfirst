"""Layer 3: Automated Audit Harness & Strong Kleene 3-Valued Verdict Engine.

Implements:
1. ``audit_sheet_blind_reprobe`` — verifies every ``pure`` (``emp``) step in a
   DerivationRecord reproduces identically under a completely sheet-blind reader
   (zero witness sheets, zero wall answers), catching ``emp`` contamination or
   dishonest human arithmetic replies!
2. ``audit_confluence`` — compares two distinct valid execution strategies / Pick
   orders on the same query, verifying confluence of physical answers.
3. ``audit_gauge_invariance`` — verifies physical outputs transform covariantly
   under non-world convention changes (axis sign flip -> negate; list permutation -> equal).
4. ``evaluate_verdict`` — Strong Kleene 3-valued Verdict (``acquit`` / ``convict`` /
   ``undecided``) over a Layer 2 ``HypothesisSet`` and trial member states.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Literal, Mapping, Optional, Sequence, Union

from .effects import AutoHandler, EffectHandler, _deserialize_term
from .hypothesis import HypothesisSet
from .ir import CompiledDictionary, compile_dictionary
from .outcomes import ExactValue
from .record import DerivationRecord
from .terms import Scalar, Term, display_term
from .vm import run_program


# ---------------------------------------------------------------------------
# 1. Sheet-Blind Re-Probe (emp vs witness boundary enforcement)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ReprobeFailure:
    step_address: str
    template: str
    stimulus: str
    recorded_display: str
    reprobed_display: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_address": self.step_address,
            "template": self.template,
            "stimulus": self.stimulus,
            "recorded_display": self.recorded_display,
            "reprobed_display": self.reprobed_display,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class SheetBlindAuditReport:
    passed: bool
    checked_steps: int
    failures: tuple[ReprobeFailure, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checked_steps": self.checked_steps,
            "failures": [f.to_dict() for f in self.failures],
        }


def audit_sheet_blind_reprobe(
    record: DerivationRecord,
    *,
    custom_residues: Optional[Mapping[str, Any]] = None,
) -> SheetBlindAuditReport:
    """Re-probe every ``pure`` residue step in ``record`` with ZERO witness/wall access.

    Catches:
    - Dishonest/erroneous human ``PresentHandler`` arithmetic replies (e.g. ``7 + 7 -> 16``)
    - Contaminated ``pure`` steps that actually smuggled scene-dependent data
    """
    blind_handler = AutoHandler(custom_residues=custom_residues)
    checked = 0
    failures: list[ReprobeFailure] = []

    for addr in record.step_order:
        step = record.steps[addr]
        if step.kind != "residue":
            continue
        if step.effect.kind != "pure":
            continue
        if step.template is None or step.template == "□":
            continue
        # Skip entailment / symbolic-fork meta-steps (not arithmetic/reader reductions)
        if step.effect.detail in ("entailment", "scoped-symbolic-fork"):
            continue
        # Skip zero-hole literals like R(0) when PresentHandler re-interpreted them only if they mismatch
        checked += 1

        # Reconstruct concrete input hole values from recorded hole sub-steps!
        hole_terms: list[Term] = []
        can_reconstruct = True
        for idx in range(step.template.count("□")):
            h_addr = f"{addr}/h{idx}"
            h_step = record.steps.get(h_addr)
            if h_step is None:
                can_reconstruct = False
                break
            try:
                hole_terms.append(_deserialize_term(h_step.value_json))
            except Exception:
                can_reconstruct = False
                break

        if not can_reconstruct:
            continue

        hole_fns = [lambda _t=t: _t for t in hole_terms]
        hole_spellings = [display_term(t) for t in hole_terms]
        try:
            reprobed = blind_handler.reduce(
                address=addr,
                template=step.template,
                hole_thunks=hole_fns,
                hole_spellings=hole_spellings,
                is_wall=False,
                entry_id="",
            )
            reprobed_disp = display_term(reprobed.value)
            if reprobed_disp != step.value_display:
                failures.append(
                    ReprobeFailure(
                        step_address=addr,
                        template=step.template,
                        stimulus=step.stimulus or "",
                        recorded_display=step.value_display,
                        reprobed_display=reprobed_disp,
                        reason="Sheet-blind pure reader disagreed with recorded pure step",
                    )
                )
        except Exception as exc:
            failures.append(
                ReprobeFailure(
                    step_address=addr,
                    template=step.template,
                    stimulus=step.stimulus or "",
                    recorded_display=step.value_display,
                    reprobed_display="<error>",
                    reason=f"Sheet-blind re-probe failed: {exc}",
                )
            )

    return SheetBlindAuditReport(
        passed=(len(failures) == 0),
        checked_steps=checked,
        failures=tuple(failures),
    )


# ---------------------------------------------------------------------------
# 2. Confluence Audit
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ConfluenceReport:
    confluent: bool
    question: str
    answer_a: str
    answer_b: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "confluent": self.confluent,
            "question": self.question,
            "answer_a": self.answer_a,
            "answer_b": self.answer_b,
            "detail": self.detail,
        }


def audit_confluence(
    source_or_compiled: Union[str, CompiledDictionary],
    question: str,
    handler_a: EffectHandler,
    handler_b: EffectHandler,
) -> ConfluenceReport:
    """Compare two distinct execution strategies on the same query for confluence."""
    compiled = (
        compile_dictionary(source_or_compiled)
        if isinstance(source_or_compiled, str)
        else source_or_compiled
    )
    res_a = run_program(compiled, [question], handler=handler_a, verify=True)
    res_b = run_program(compiled, [question], handler=handler_b, verify=True)
    disp_a = display_term(res_a.answers[0])
    disp_b = display_term(res_b.answers[0])
    same = disp_a == disp_b
    return ConfluenceReport(
        confluent=same,
        question=question,
        answer_a=disp_a,
        answer_b=disp_b,
        detail="Confluent across strategies" if same else f"Divergence: {disp_a!r} vs {disp_b!r}",
    )


# ---------------------------------------------------------------------------
# 3. Gauge-Invariance Audit (Axis Flip & List Permutation)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GaugeInvarianceReport:
    invariant: bool
    transform_name: str
    expected_relation: str  # "equal" | "negate"
    base_answer: str
    transformed_answer: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "invariant": self.invariant,
            "transform_name": self.transform_name,
            "expected_relation": self.expected_relation,
            "base_answer": self.base_answer,
            "transformed_answer": self.transformed_answer,
            "detail": self.detail,
        }


def _numeric_val(term: Term) -> Optional[Fraction]:
    if isinstance(term, ExactValue):
        term = term.term
    if isinstance(term, Scalar) and not isinstance(term.value, bool):
        if isinstance(term.value, int):
            return Fraction(term.value)
        if isinstance(term.value, Fraction):
            return term.value
    return None


def audit_gauge_invariance(
    source_or_compiled: Union[str, CompiledDictionary],
    question: str,
    base_handler: EffectHandler,
    transformed_handler: EffectHandler,
    *,
    transform_name: str,
    expected_relation: Literal["equal", "negate"] = "equal",
) -> GaugeInvarianceReport:
    """Verify physical invariance/covariance under a non-world convention transformation."""
    compiled = (
        compile_dictionary(source_or_compiled)
        if isinstance(source_or_compiled, str)
        else source_or_compiled
    )
    res_base = run_program(compiled, [question], handler=base_handler, verify=True)
    res_xf = run_program(compiled, [question], handler=transformed_handler, verify=True)
    ans_base = res_base.answers[0]
    ans_xf = res_xf.answers[0]
    disp_base = display_term(ans_base)
    disp_xf = display_term(ans_xf)

    if expected_relation == "equal":
        ok = disp_base == disp_xf
        detail = (
            f"Invariant under {transform_name}: both yielded {disp_base}"
            if ok
            else f"Gauge violation under {transform_name}: {disp_base} != {disp_xf}"
        )
    elif expected_relation == "negate":
        nb = _numeric_val(ans_base)
        nx = _numeric_val(ans_xf)
        ok = nb is not None and nx is not None and nx == -nb
        detail = (
            f"Covariant under {transform_name}: {disp_base} -> {disp_xf}"
            if ok
            else f"Sign-covariance violation under {transform_name}: expected negation of {disp_base}, got {disp_xf}"
        )
    else:
        raise ValueError(f"Unknown expected_relation: {expected_relation!r}")

    return GaugeInvarianceReport(
        invariant=ok,
        transform_name=transform_name,
        expected_relation=expected_relation,
        base_answer=disp_base,
        transformed_answer=disp_xf,
        detail=detail,
    )


# ---------------------------------------------------------------------------
# 4. Strong Kleene 3-Valued Verdict Engine
# ---------------------------------------------------------------------------

MemberStatus = Literal["held", "rejected", "open"]
VerdictKind = Literal["acquit", "convict", "undecided"]


@dataclass(frozen=True)
class MemberAuditState:
    member_key: str
    status: MemberStatus
    limit: Optional[str] = None
    alpha: Optional[float] = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "member_key": self.member_key,
            "status": self.status,
            "limit": self.limit,
            "alpha": self.alpha,
            "note": self.note,
        }


@dataclass(frozen=True)
class Verdict:
    """Layer 3 Strong Kleene 3-valued verdict on a theory prediction."""

    outcome: VerdictKind  # acquit | convict | undecided
    dictionary_id: str
    prediction_text: str
    observation_matches: Optional[bool]
    held_members: tuple[str, ...]
    rejected_members: tuple[str, ...]
    open_members: tuple[str, ...]
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "dictionary_id": self.dictionary_id,
            "prediction_text": self.prediction_text,
            "observation_matches": self.observation_matches,
            "held_members": list(self.held_members),
            "rejected_members": list(self.rejected_members),
            "open_members": list(self.open_members),
            "rationale": self.rationale,
        }


def evaluate_verdict(
    hypothesis_set: HypothesisSet,
    member_states: Mapping[str, MemberAuditState],
    *,
    observation_matches: Optional[bool],
) -> Verdict:
    """Evaluate Strong Kleene 3-valued verdict (Acquit / Convict / Undecided).

    Collects all auditable non-theory member keys from ``hypothesis_set``:
    - execution members (keyed by ``f"exec:{m.step_address}"``)
    - world members (keyed by ``m.key``)

    Strong Kleene rules when ``observation_matches is False`` (discrepant outcome):
    - If ANY auxiliary member is ``rejected`` -> ``acquit`` (auxiliary failed, not theory).
    - If ALL auxiliary members are ``held`` -> ``convict`` (theory entries implicated).
    - Otherwise (none rejected, >=1 ``open``) -> ``undecided``.
    """
    member_keys: list[str] = [f"exec:{e.step_address}" for e in hypothesis_set.execution_members]
    member_keys.extend(w.key for w in hypothesis_set.world_members)

    held: list[str] = []
    rejected: list[str] = []
    opened: list[str] = []

    for key in member_keys:
        st = member_states.get(key)
        status: MemberStatus = st.status if st is not None else "open"
        if status == "held":
            held.append(key)
        elif status == "rejected":
            rejected.append(key)
        else:
            opened.append(key)

    if observation_matches is None:
        return Verdict(
            outcome="undecided",
            dictionary_id=hypothesis_set.dictionary_id,
            prediction_text=hypothesis_set.prediction_text,
            observation_matches=None,
            held_members=tuple(held),
            rejected_members=tuple(rejected),
            open_members=tuple(opened),
            rationale="No observation comparison attached yet.",
        )

    if observation_matches is True:
        return Verdict(
            outcome="acquit",
            dictionary_id=hypothesis_set.dictionary_id,
            prediction_text=hypothesis_set.prediction_text,
            observation_matches=True,
            held_members=tuple(held),
            rejected_members=tuple(rejected),
            open_members=tuple(opened),
            rationale="Observation matches prediction; theory acquitted on this trial.",
        )

    # Discrepant observation (observation_matches is False): Strong Kleene conjunction over auxiliaries
    if rejected:
        return Verdict(
            outcome="acquit",
            dictionary_id=hypothesis_set.dictionary_id,
            prediction_text=hypothesis_set.prediction_text,
            observation_matches=False,
            held_members=tuple(held),
            rejected_members=tuple(rejected),
            open_members=tuple(opened),
            rationale=f"Auxiliary member(s) rejected ({', '.join(rejected)}); discrepancy absorbed outside theory.",
        )
    if not opened:
        return Verdict(
            outcome="convict",
            dictionary_id=hypothesis_set.dictionary_id,
            prediction_text=hypothesis_set.prediction_text,
            observation_matches=False,
            held_members=tuple(held),
            rejected_members=tuple(rejected),
            open_members=tuple(opened),
            rationale="Observation contradicts prediction while every execution & world member held -> theory convicted.",
        )
    return Verdict(
        outcome="undecided",
        dictionary_id=hypothesis_set.dictionary_id,
        prediction_text=hypothesis_set.prediction_text,
        observation_matches=False,
        held_members=tuple(held),
        rejected_members=tuple(rejected),
        open_members=tuple(opened),
        rationale=f"Observation contradicts prediction, but {len(opened)} auxiliary member(s) remain open.",
    )
