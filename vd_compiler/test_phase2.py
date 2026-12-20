"""Phase 2 tests: WitnessRegistry (Option B -> Option A W_final), DerivedStore E10 guard,
typed EffectTag separation, Layer 2 HypothesisSet, and Benchmark B1 (b1_springs.vd).
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
import pytest

from vd_compiler import (
    Atom,
    AutoHandler,
    DerivedStore,
    DerivedWriteBackError,
    EffectTag,
    FrozenWitnessError,
    Scalar,
    Tagged,
    TermList,
    WitnessRegistry,
    build_hypothesis_set,
    run_program,
)


BENCH_DIR = Path(__file__).resolve().parent / "benchmarks"


def _tag_spring(role: str, sid: str) -> Tagged:
    return Tagged(role, Tagged("spring", Atom(sid)))


def _tag_gravity(role: str, target: str) -> Tagged:
    return Tagged(role, Tagged("gravity", Atom(target)))


def _build_b1_registry(*, stipulate_earth: bool = False) -> WitnessRegistry:
    reg = WitnessRegistry()
    reg.allocate("A", "Body A: inertial & gravitational mass 1 kg; hung from ceiling via s1, attached below to s2.")
    reg.allocate("B", "Body B: inertial & gravitational mass 1 kg; suspended from A via s2.")
    reg.allocate("s1", "Spring s1: stiffness 25 N/m, displacement -1/2 m from relaxed length (stretched upward).")
    reg.allocate("s2", "Spring s2: stiffness 10 N/m, displacement +1/2 m from relaxed length (pulls A down, B up).")
    reg.allocate("Earth", "Ambient Earth gravitational field strength 49/5 m/s^2 downward.", stipulated=stipulate_earth)
    return reg


def _build_b1_handler(reg: WitnessRegistry) -> AutoHandler:
    wall_answers = {
        "supplied list of active interactions on A": TermList((
            _tag_spring("A", "s1"),
            _tag_spring("A", "s2"),
            _tag_gravity("A", "A"),
        )),
        "supplied list of active interactions on B": TermList((
            _tag_spring("R", "s2"),
            _tag_gravity("A", "B"),
        )),
        "supplied inertial mass of A": 1,
        "supplied gravitational mass of A": 1,
        "supplied inertial mass of B": 1,
        "supplied gravitational mass of B": 1,
        "supplied stiffness of s1": 25,
        "supplied displacement of s1 from relaxed length": Fraction(-1, 2),
        "supplied stiffness of s2": 10,
        "supplied displacement of s2 from relaxed length": Fraction(1, 2),
        "supplied gravitational field strength of Earth": Fraction(49, 5),
        "supplied haze vector on A": 0,
        "supplied haze vector on B": 0,
    }
    wall_effects = {
        "supplied list of active interactions on A": EffectTag(
            kind="model", detail="interaction-completeness(A)"
        ),
        "supplied list of active interactions on B": EffectTag(
            kind="model", detail="interaction-completeness(B)"
        ),
        "supplied haze vector on A": EffectTag(
            kind="model", detail="haze-allowance(A)", budget_id="eps_haze"
        ),
        "supplied haze vector on B": EffectTag(
            kind="model", detail="haze-allowance(B)", budget_id="eps_haze"
        ),
    }
    return AutoHandler(
        choices={
            "inertial-acceleration": "corner",
            "net-force": "force-sum",
        },
        wall_answers=wall_answers,
        wall_effects=wall_effects,
        witness_registry=reg,
    )


def test_b1_two_hanging_springs_exact_answers_and_hypothesis_set():
    """B1 produces exact -23/10 and -24/5, shares sheet:s2, and cleanly separates EffectTags in Layer 2."""
    src = (BENCH_DIR / "b1_springs.vd").read_text(encoding="utf-8")
    reg = _build_b1_registry(stipulate_earth=False)
    handler = _build_b1_handler(reg)

    res = run_program(
        src,
        ["inertial-acceleration(body-A)", "inertial-acceleration(body-B)"],
        handler=handler,
        name="b1-springs",
        verify=True,
    )
    assert res.answers == (Scalar(Fraction(-23, 10)), Scalar(Fraction(-24, 5)))
    assert res.record.replay_verified is True
    assert res.witness_state is not None
    assert reg.is_frozen is True
    assert set(reg.touched_sheets()) == {"A", "B", "s1", "s2", "Earth"}

    # Layer 2 projection for Body A
    hs_a = build_hypothesis_set(res.record, question_index=0, witness_state=res.witness_state)
    assert hs_a.is_upper_bound_only is True
    assert hs_a.observation_side_attached is False
    assert hs_a.replay_verified is True
    assert hs_a.witness_hash == res.witness_state.content_hash

    # Admitted objects for A include MaterialObject(A) & PointParticle(A), NOT B!
    adm_a = {(o.ctor, o.obj_id) for o in hs_a.admitted_objects}
    assert ("MaterialObject", "A") in adm_a
    assert ("PointParticle", "A") in adm_a
    assert ("MaterialObject", "B") not in adm_a

    # World members cleanly separate deduplicated per-sheet scene_fidelity vs model commitments
    fidelity_a = set(hs_a.world_member_keys("scene_fidelity"))
    assert fidelity_a == {"sheet:A", "sheet:s1", "sheet:s2", "sheet:Earth"}
    # Each sheet appears ONCE even though s1, s2, A are read multiple times!
    fidelity_a_list = hs_a.world_member_keys("scene_fidelity")
    assert len(fidelity_a_list) == len(set(fidelity_a_list))
    s2_member = next(m for m in hs_a.world_members if m.key == "sheet:s2")
    assert len(s2_member.step_addresses) == 2  # stiffness(s2) + displacement(s2)

    models_a = set(hs_a.world_member_keys("model_commitment"))
    assert models_a == {"interaction-completeness(A)", "haze-allowance(A)"}
    assert "eps_haze" in hs_a.tolerance_budgets

    # Non-world context contains convention ('the zero vector' -> 0), NOT in world_members
    assert any(c.kind == "convention" and "zero-vector" in c.detail for c in hs_a.non_world_context)
    # Execution members contain pure_substitution, witness_reading, and judged_choice
    exec_kinds = {e.kind for e in hs_a.execution_members}
    assert {"pure_substitution", "witness_reading", "judged_choice"} <= exec_kinds

    # Layer 2 projection for Body B: cites shared sheet:s2 and sheet:Earth, NOT sheet:s1 or sheet:A!
    hs_b = build_hypothesis_set(res.record, question_index=1, witness_state=res.witness_state)
    fidelity_b = set(hs_b.world_member_keys("scene_fidelity"))
    assert fidelity_b == {"sheet:B", "sheet:s2", "sheet:Earth"}
    assert "sheet:s1" not in fidelity_b
    assert "sheet:A" not in fidelity_b

    # Summary text renders cleanly
    summary = hs_a.format_summary()
    assert "inertial-acceleration(body-A) = -23/10" in summary
    assert "sheet:s2" in summary


def test_stipulated_witness_sheet_excluded_from_fallible_scene_fidelity():
    """Stipulated sheets move into non_world_context rather than fallible scene_fidelity."""
    src = (BENCH_DIR / "b1_springs.vd").read_text(encoding="utf-8")
    reg = _build_b1_registry(stipulate_earth=True)
    handler = _build_b1_handler(reg)

    res = run_program(src, ["inertial-acceleration(body-B)"], handler=handler, verify=True)
    hs_b = build_hypothesis_set(res.record, question_index=0, witness_state=res.witness_state)

    fidelity_b = set(hs_b.world_member_keys("scene_fidelity"))
    assert fidelity_b == {"sheet:B", "sheet:s2"}
    assert "sheet:Earth" not in fidelity_b
    assert any(c.kind == "stipulated_sheet" and c.detail == "sheet:Earth" for c in hs_b.non_world_context)


def test_witness_registry_monotonic_option_b_and_freeze_immutability():
    """WitnessRegistry supports monotonic allocate/append, lazy allocation on demand, and locks on freeze."""
    src = """
    field-strength(e) [wall] := supplied gravitational field strength of e
    double-g(e) = field-strength(e) + field-strength(e)
    """
    reg = WitnessRegistry()
    allocated_lazily: list[str] = []

    def lazy_alloc(sheet_id: str, stimulus: str) -> str:
        allocated_lazily.append(sheet_id)
        return f"Lazily allocated sheet for {sheet_id} triggered by: {stimulus}"

    handler = AutoHandler(
        wall_answers={"supplied gravitational field strength of Earth": Fraction(49, 5)},
        witness_registry=reg,
        on_missing_sheet=lazy_alloc,
    )
    res = run_program(src, ["double-g('Earth')"], handler=handler, verify=True)
    assert res.answers == (Scalar(Fraction(98, 5)),)
    assert allocated_lazily == ["Earth"]
    assert res.witness_state is not None
    assert len(res.witness_state.events) == 1
    assert res.witness_state.events[0].op == "allocate"
    assert res.witness_state.events[0].obj_id == "Earth"

    # Attempting to allocate or append after freeze raises FrozenWitnessError
    with pytest.raises(FrozenWitnessError):
        reg.allocate("Mars", "Late page")
    with pytest.raises(FrozenWitnessError):
        reg.append("Earth", "Late line")


def test_derived_store_e10_write_back_guard_and_derived_effect_tracking():
    """DerivedStore outputs CANNOT be written into WitnessRegistry; reusing them tags EffectTag('derived')."""
    reg = WitnessRegistry()
    reg.allocate("book", "Book on table: measured net force and acceleration during push.")

    dstore = DerivedStore()
    mass_binding = dstore.store(
        binding_id="e10-book-mass-1",
        target="inertial-mass(book)",
        value_display="5",
        value_json=5,
        source_trace_id="trace-push-001",
        source_dictionary_id="newton@abc123",
        validity="interval [t0, t1]; intact object",
        provenance_steps=("root/q0",),
    )

    # Hard guard 1: passing DerivedBinding to WitnessRegistry.allocate/append raises DerivedWriteBackError!
    with pytest.raises(DerivedWriteBackError):
        reg.allocate("book-derived", mass_binding)
    with pytest.raises(DerivedWriteBackError):
        reg.append("book", mass_binding)
    # Hard guard 2: passing plain text stamped with EffectTag(kind="derived") also raises!
    with pytest.raises(DerivedWriteBackError):
        reg.append("book", "mass is 5 kg", source_effect=mass_binding.effect)

    # Reusing the DerivedBinding in a new trace tags it as 'derived' -> WorldMember('derived_persistence')!
    src = """
    inertial-mass(p) [wall] := supplied inertial mass of p
    accel(p)         [wall] := supplied acceleration of p
    net-force(p)            = inertial-mass(p) * accel(p)
    """
    handler = AutoHandler(
        wall_answers={
            "supplied inertial mass of book": mass_binding,
            "supplied acceleration of book": 3,
        },
        witness_registry=reg,
        derived_store=dstore,
    )
    res = run_program(src, ["net-force('book')"], handler=handler, verify=True)
    assert res.answers == (Scalar(15),)
    hs = build_hypothesis_set(res.record, question_index=0, witness_state=res.witness_state)

    # Derived mass appears as derived_persistence, NOT as a witness reading!
    derived_wms = [m for m in hs.world_members if m.kind == "derived_persistence"]
    assert len(derived_wms) == 1
    assert "e10-book-mass-1@trace-push-001" in derived_wms[0].key
    # Only the acceleration reading cites witness sheet:book
    witness_readings = [e for e in hs.execution_members if e.kind == "witness_reading"]
    assert len(witness_readings) == 1
    assert "acceleration" in witness_readings[0].description
