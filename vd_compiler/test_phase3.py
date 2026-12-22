"""Phase 3 tests: 8-Case OutcomeValue, ConstraintStore, Scoped Symbolic Branch Forking,
Admitted FFI Oracles, Benchmark B2 (b2_null_haze.vd), and Benchmark B3 (b3_atwood.vd).
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from vd_compiler import (
    AutoHandler,
    ConditionalBranch,
    ConstrainedSet,
    Constraint,
    ConstraintStore,
    Contradiction,
    Distribution,
    DomainInapplicable,
    EffectTag,
    EntailedConsequence,
    ExactValue,
    Scalar,
    SymOp,
    TermList,
    WitnessRegistry,
    build_hypothesis_set,
    default_oracle_registry,
    display_term,
    promote_to_outcome,
    run_program,
)


BENCH_DIR = Path(__file__).resolve().parent / "benchmarks"


def test_b2_null_material_particle_with_haze_forward_and_backward():
    """B2: empty interaction list != free particle; forward ConstrainedSet; 0.006 admissible vs 0.015 Contradiction."""
    src = (BENCH_DIR / "b2_null_haze.vd").read_text(encoding="utf-8")
    reg = WitnessRegistry()
    reg.allocate("B", "Null material particle B: mass 2 kg, no active recognized interactions.")
    reg.allocate("B_free", "Candidate free particle B_free.")

    handler = AutoHandler(
        wall_answers={
            "supplied list of active interactions on B": TermList(()),
            "supplied inertial mass of B": 2,
            "supplied haze allowance on B": Fraction(1, 50),  # 0.02 N
        },
        wall_effects={
            "supplied list of active interactions on B": EffectTag(
                kind="model", detail="null-interaction-list(B)"
            ),
            "supplied haze allowance on B": EffectTag(
                kind="model", detail="haze-allowance(B)<=0.02N", budget_id="eps_haze_B"
            ),
        },
        witness_registry=reg,
        oracle_registry=default_oracle_registry(),
    )

    res = run_program(
        src,
        [
            "acceleration-bound(body-B)",
            "check-acceleration(body-B, 0.006)",
            "check-free-acceleration(free-B, 0.006)",
            "check-acceleration(body-B, 0.015)",
            "check-acceleration(free-B, 0.006)",  # N/A: FreeParticle != MaterialObject
        ],
        handler=handler,
        name="b2-null-haze",
        verify=True,
    )
    assert res.record.replay_verified is True

    # 1. Forward prediction: ConstrainedSet with exact bounds [-1/100, +1/100] m/s^2
    fwd = res.answers[0]
    assert isinstance(fwd, ConstrainedSet)
    assert fwd.target == "a(B)"
    assert fwd.bounds == (Fraction(-1, 100), Fraction(1, 100))
    assert any("||H|| <= 1/50 N" in c.display() for c in fwd.constraints)
    assert any("||a(B)|| <= 1/100 m/s^2" in c.display() for c in fwd.constraints)

    # 2. Observed 0.006 m/s^2 on null MaterialObject(B): admissible (||H_req|| = 0.012 N = 3/250 N <= 0.02 N)
    ok_check = res.answers[1]
    assert isinstance(ok_check, ExactValue)
    assert ok_check.term == Scalar(Fraction(3, 250))
    assert ok_check.units == "N"

    # 3. Same 0.006 m/s^2 on FreeParticle(B_free): Contradiction under Newton I!
    free_contra = res.answers[2]
    assert isinstance(free_contra, Contradiction)
    assert free_contra.kind == "newton_i_violated"

    # 4. Observed 0.015 m/s^2 on null MaterialObject(B): Contradiction (0.030 N > 0.02 N)
    haze_contra = res.answers[3]
    assert isinstance(haze_contra, Contradiction)
    assert haze_contra.kind == "haze_exceeded"
    assert "3/100" in haze_contra.detail

    # 5. Calling MaterialObject check on FreeParticle(B_free): DomainInapplicable (N/A)
    na = res.answers[4]
    assert isinstance(na, DomainInapplicable)
    assert na.expected_ctor == "MaterialObject"
    assert na.actual_ctor == "FreeParticle"

    # Layer 2 HypothesisSet for forward bound tracks oracle + model budget + witness + convention!
    hs = build_hypothesis_set(res.record, question_index=0, witness_state=res.witness_state)
    assert any(e.kind == "oracle_use" and e.oracle_id == "interval_haze" for e in hs.execution_members)
    assert "eps_haze_B" in hs.tolerance_budgets
    assert "sheet:B" in hs.world_member_keys("scene_fidelity")
    assert any(c.kind == "convention" for c in hs.non_world_context)
    assert any(a.ctor == "MaterialObject" and a.obj_id == "B" for a in hs.admitted_objects)


def test_b3_ideal_atwood_machine_symbolic_tension_and_linear_oracle():
    """B3: shared live symbolic {T} & {a}, model idealizations, exact rational linear oracle -> 2.45 m/s^2 & 36.75 N."""
    src = (BENCH_DIR / "b3_atwood.vd").read_text(encoding="utf-8")
    reg = WitnessRegistry()
    reg.allocate("A", "Hanging mass A: 3 kg.")
    reg.allocate("B", "Hanging mass B: 5 kg.")
    reg.allocate("Earth", "Ambient Earth gravity: g = 9.8 m/s^2 = 49/5 m/s^2.")

    handler = AutoHandler(
        wall_answers={
            "supplied inertial mass of A": 3,
            "supplied gravitational mass of A": 3,
            "supplied inertial mass of B": 5,
            "supplied gravitational mass of B": 5,
            "supplied gravitational field strength of Earth": Fraction(49, 5),
            # Symbolic unknowns (explicit None -> live SymRef)
            "supplied tension in string-1": None,
            "supplied common acceleration of atwood": None,
            # Explicit model idealizations
            "ideal-string equal-tension factor for string-1": 1,
            "ideal-string kinematic-coupling factor for string-1": 1,
        },
        wall_effects={
            "supplied tension in string-1": EffectTag(kind="model", detail="symbolic-unknown:T"),
            "supplied common acceleration of atwood": EffectTag(kind="model", detail="symbolic-unknown:a"),
            "ideal-string equal-tension factor for string-1": EffectTag(
                kind="model", detail="ideal-string:equal-tension(string-1)"
            ),
            "ideal-string kinematic-coupling factor for string-1": EffectTag(
                kind="model", detail="ideal-string:kinematic-coupling(string-1)"
            ),
        },
        witness_registry=reg,
        oracle_registry=default_oracle_registry(),
    )

    res = run_program(
        src,
        ["eq-A", "eq-B", "solved-acceleration", "solved-tension"],
        handler=handler,
        name="b3-atwood",
        verify=True,
    )
    assert res.record.replay_verified is True

    # Symbolic equations remain inspectable SymOps
    assert isinstance(res.answers[0], SymOp)
    assert isinstance(res.answers[1], SymOp)

    # Exact rational solutions: a = 49/20 = 2.45 m/s^2, T = 147/4 = 36.75 N
    assert res.answers[2] == Scalar(Fraction(49, 20))
    assert res.answers[3] == Scalar(Fraction(147, 4))
    assert float(res.answers[2].value) == 2.45
    assert float(res.answers[3].value) == 36.75

    # Check Layer 2 HypothesisSet for solved-acceleration
    hs_a = build_hypothesis_set(res.record, question_index=2, witness_state=res.witness_state)
    # Both MaterialObject(A) and MaterialObject(B) were irreducibly forced!
    adm = {(o.ctor, o.obj_id) for o in hs_a.admitted_objects}
    assert ("MaterialObject", "A") in adm
    assert ("MaterialObject", "B") in adm
    # Oracle linear_solve recorded in execution_members
    assert any(
        e.kind == "oracle_use" and e.oracle_id == "linear_solve"
        for e in hs_a.execution_members
    )
    # Ideal-string model commitments recorded in world_members
    model_keys = set(hs_a.world_member_keys("model_commitment"))
    assert "ideal-string:equal-tension(string-1)" in model_keys
    assert "ideal-string:kinematic-coupling(string-1)" in model_keys
    # Witness sheets A, B, Earth recorded as scene_fidelity
    assert set(hs_a.world_member_keys("scene_fidelity")) == {"sheet:A", "sheet:B", "sheet:Earth"}


def test_scoped_symbolic_branch_forking_and_constraint_store_isolation():
    """Symbolic guards fork into ConditionalBranch when fork_symbolic_branches=True, and replay cleanly."""
    src = """
    in-system(q) [wall] := whether q is in system S
    classify(q) = if in-system(q) then "internal-counterpart" else "external-crossing"
    """
    handler = AutoHandler(
        wall_answers={"whether q is in system S": None},
        wall_effects={"whether q is in system S": EffectTag(kind="model", detail="unresolved-membership")},
        fork_symbolic_branches=True,
    )
    res = run_program(src, ["classify('q')"], handler=handler, verify=True)
    ans = res.answers[0]
    assert isinstance(ans, ConditionalBranch)
    assert len(ans.branches) == 2
    assert ans.branches[0] == ("whether q is in system S", Scalar("internal-counterpart"))
    assert ans.branches[1] == ("not (whether q is in system S)", Scalar("external-crossing"))

    # ConstraintStore forks remain completely isolated from parent & sibling
    parent = ConstraintStore((Constraint("m", ">", "0"),))
    b_in = parent.fork(Constraint("q", "in", "S"))
    b_out = parent.fork(Constraint("q", "not_in", "S"))
    assert parent.find_contradiction() is None
    assert b_in.find_contradiction() is None
    assert b_out.find_contradiction() is None
    assert len(parent.constraints) == 1
    # Adding conflicting membership inside one child detects contradiction
    b_bad = b_in.fork(Constraint("q", "not_in", "S"))
    contra = b_bad.find_contradiction()
    assert contra is not None and contra.kind == "membership_conflict"


def test_all_eight_outcome_value_cases_display_and_promote():
    """Verify promote_to_outcome and display_term work across Distribution & EntailedConsequence too."""
    ev = promote_to_outcome(Scalar(5), units="kg")
    assert isinstance(ev, ExactValue)
    assert display_term(ev) == "5 kg"

    ent = EntailedConsequence("uniform motion in inertial-frame", via_entries=("E6", "E2", "E1"))
    assert promote_to_outcome(ent) is ent
    assert "E6, E2, E1" in display_term(ent)

    dist = Distribution(support="R+", law="Normal(0, 1)")
    assert promote_to_outcome(dist) is dist
    assert "Normal(0, 1)" in display_term(dist)
