"""Phase 1 tests: Core IR, Lazy Call-by-Need VM, Pattern Clauses, Haskell-style
Lazy Records with WHNF Constructor-Forcing, Mixed Law-Houses, PresentHandler,
and Option-A Replay Verification.
"""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction
import pytest

from vd_compiler import (
    Atom,
    AutoHandler,
    DomainInapplicable,
    EffectTag,
    OpenDemand,
    PresentHandler,
    RecordValue,
    ReplayMismatchError,
    Scalar,
    SymOp,
    SymRef,
    Tagged,
    TermList,
    compile_dictionary,
    display_term,
    explain,
    parse_dictionary,
    run_program,
    verify_replay,
)


# ---------------------------------------------------------------------------
# 1. Expressiveness, Recursion, Pattern Clauses, and Laziness / Sharing
# ---------------------------------------------------------------------------

def test_arithmetic_factorial_and_mutual_recursion():
    src = """
    triangle(0) = 0
    triangle(n) = n + triangle(n - 1)

    factorial(0) = 1
    factorial(n) = n * factorial(n - 1)

    even(0) = true
    even(n) = odd(n - 1)
    odd(0) = false
    odd(n) = even(n - 1)
    """
    res = run_program(
        src,
        ["triangle(5)", "factorial(6)", "even(4)", "even(5)", "odd(5)"],
        name="arith",
        verify=True,
    )
    assert res.answers == (
        Scalar(15),
        Scalar(720),
        Scalar(True),
        Scalar(False),
        Scalar(True),
    )
    assert res.record.replay_verified is True

    # Confirm factorial(0) used forced choice (LitPat(0) shadowed VarPat(n))
    fact_base_steps = [
        s
        for s in res.record.steps.values()
        if s.entry_use is not None and s.entry_use.stem == "factorial" and s.value_display == "1"
    ]
    assert any(s.entry_use is not None and s.entry_use.choice_kind == "forced" for s in fact_base_steps)


def test_call_by_need_sharing_and_non_strictness():
    """first(twice(mark(7)), forever()) forces mark(7) ONCE and never touches forever()."""
    calls: list[int] = []

    def mark_fn(args):
        val = args[0]
        assert isinstance(val, Scalar) and isinstance(val.value, int)
        calls.append(val.value)
        return Scalar(val.value + 1)

    src = """
    first(x, y) = x
    twice(x) = x + x
    mark(x) = R("mark □", x)
    forever = forever
    """
    handler = AutoHandler(custom_residues={"mark □": mark_fn})
    res = run_program(src, ["first(twice(mark(7)), forever)"], handler=handler, verify=True)
    assert res.answers == (Scalar(16),)
    assert calls == [7], f"mark(7) should be evaluated once (call-by-need), got {calls}"
    # Confirm there is a link step sharing x inside twice(x)
    assert any(s.kind == "link" and s.expression == "x" for s in res.record.steps.values())
    # Confirm forever was never entered
    assert not any(
        s.entry_use is not None and s.entry_use.stem == "forever"
        for s in res.record.steps.values()
    )


def test_two_way_multiply_direct_vs_addition_lazy_zero():
    """multiply(0, 1/0) halts with division_by_zero under [direct], but yields 0 under [addition]."""
    src = """
    multiply(a, b) [direct] = a * b
    multiply(0, b) [addition_base] = 0
    multiply(a, b) [addition] = if a == 0 then 0 else b + multiply(a - 1, b)
    """
    # Using equal-specificity clauses on (a, b):
    src_choice = """
    multiply(a, b) [direct] = a * b
    multiply(a, b) [addition] = if a == 0 then 0 else b + multiply(a - 1, b)
    """
    res_direct = run_program(
        src_choice,
        ["multiply(0, 1 / 0)"],
        handler=AutoHandler(choices={"multiply": "direct"}),
        verify=True,
    )
    assert isinstance(res_direct.answers[0], OpenDemand)
    assert res_direct.answers[0].reason == "division_by_zero"

    res_add = run_program(
        src_choice,
        ["multiply(0, 1 / 0)"],
        handler=AutoHandler(choices={"multiply": "addition"}),
        verify=True,
    )
    assert res_add.answers == (Scalar(0),)
    # And confirm 1/0 was never forced in [addition]!
    assert not any(s.template == "□ divided by □" for s in res_add.record.steps.values())


def test_list_and_tagged_patterns_and_wording_scanner():
    """Tagged forces A:spring:s1 / R:spring:s2, cons list recursion, backtick escapes, pipe-plurals."""
    src = """
    zero-vector := the zero vector
    sum-forces([]) = zero-vector
    sum-forces([m|rest]) = mechanism-force(m) + sum-forces(rest)

    mechanism-force(A:spring:s) = spring-force(s)
    mechanism-force(R:spring:s) = -spring-force(s)
    spring-force(s) [wall] := the spring force of `spring` s on point-particle|s
    """
    handler = AutoHandler(
        wall_answers={
            "the spring force of spring s1 on point-particle|s": 10,
            "the spring force of spring s2 on point-particle|s": 4,
        }
    )
    res = run_program(
        src,
        ["sum-forces([A:spring:s1, R:spring:s2])"],
        handler=handler,
        name="springs-mini",
        verify=True,
    )
    assert res.answers == (Scalar(6),)
    # Confirm zero-vector carried a convention EffectTag, while spring-force carried witness EffectTag
    conv_steps = [s for s in res.record.steps.values() if s.effect.kind == "convention"]
    wit_steps = [s for s in res.record.steps.values() if s.effect.kind == "witness"]
    assert len(conv_steps) == 1
    assert len(wit_steps) == 2
    assert {s.effect.sheets for s in wit_steps} == {("s1",), ("s2",)}


# ---------------------------------------------------------------------------
# 2. Mixed Six-Entry Law-Houses + Cycle Detection (<<loop>>)
# ---------------------------------------------------------------------------

NEWTON_HOUSE_VD = """
record PointParticle(p): position, velocity, inertial-acceleration
record MaterialObject(p) extends PointParticle: inertial-mass, net-force
record FreeParticle(p) extends PointParticle: uniform-motion

admit-material-object(id) [admit] = new MaterialObject(id)
admit-free-particle(id) [admit] = new FreeParticle(id)

part-A = admit-material-object('A')
photon-1 = admit-free-particle('photon')

net-force(MaterialObject(p)) [corner] = inertial-mass(p) * inertial-acceleration(p)
net-force(MaterialObject(p)) [wall] := the net force on p

inertial-acceleration(MaterialObject(p)) [corner] = net-force(p) / inertial-mass(p)
inertial-acceleration(MaterialObject(p)) [wall] := the inertial acceleration of p

inertial-mass(MaterialObject(p)) [corner] = net-force(p) / inertial-acceleration(p)
inertial-mass(MaterialObject(p)) [wall] := the inertial mass of p

velocity(PointParticle(p)) [wall] := the velocity of p
uniform-motion(FreeParticle(p)) [wall] := whether p moves uniformly
"""


def test_mixed_law_house_allows_corner_and_wall_on_same_headword():
    """Fixes GPT object_sheets blocker: same headword holds BOTH [corner] and [wall]."""
    # Derive net-force via [corner], using [wall] for mass and acceleration
    handler = AutoHandler(
        choices={
            "net-force": "corner",
            "inertial-mass": "wall",
            "inertial-acceleration": "wall",
        },
        wall_answers={
            "the inertial mass of A": 3,
            "the inertial acceleration of A": 4,
        },
    )
    res = run_program(NEWTON_HOUSE_VD, ["net-force(part-A)"], handler=handler, name="newton", verify=True)
    assert res.answers == (Scalar(12),)

    # Now invert the EXACT SAME dictionary: derive inertial-acceleration via [corner] from [wall] F and m!
    handler_inv = AutoHandler(
        choices={
            "inertial-acceleration": "corner",
            "net-force": "wall",
            "inertial-mass": "wall",
        },
        wall_answers={
            "the net force on A": 15,
            "the inertial mass of A": 6,
        },
    )
    res_inv = run_program(
        NEWTON_HOUSE_VD,
        ["inertial-acceleration(part-A)"],
        handler=handler_inv,
        name="newton",
        verify=True,
    )
    assert res_inv.answers == (Scalar(Fraction(5, 2)),)


def test_law_house_cycle_detection_returns_open_demand_loop():
    """Picking [corner] on both net-force and inertial-acceleration yields <<loop>> cleanly."""
    handler = AutoHandler(
        choices={
            "net-force": "corner",
            "inertial-acceleration": "corner",
            "inertial-mass": "wall",
        },
        wall_answers={"the inertial mass of A": 2},
    )
    res = run_program(NEWTON_HOUSE_VD, ["net-force(part-A)"], handler=handler, verify=True)
    ans = res.answers[0]
    assert isinstance(ans, OpenDemand)
    assert ans.reason == "cycle"
    assert "<<loop:" in display_term(ans)


# ---------------------------------------------------------------------------
# 3. Haskell-Style Lazy Records & Computationally Irreducible Causality
# ---------------------------------------------------------------------------

def test_haskell_record_whnf_admission_irreducible_and_sibling_fields_stay_lazy():
    """Demanding inertial-mass(part-A) or part-A.inertial-mass MUST force MaterialObject(A)
    into the causal provenance cone while leaving net-force and inertial-acceleration unforced.
    """
    handler = AutoHandler(
        choices={"inertial-mass": "wall"},
        wall_answers={"the inertial mass of A": 5},
    )
    res = run_program(
        NEWTON_HOUSE_VD,
        ["part-A.inertial-mass"],
        handler=handler,
        name="newton-causality",
        verify=True,
    )
    assert res.answers == (Scalar(5),)

    q0 = res.record.questions[0]
    # 1. MaterialObject(A) is irreducibly in forced_constructors. Its layered base
    #    PointParticle(A) stays closed: inertial-mass is a slot of MaterialObject.
    ctor_pairs = [(ctor, oid) for _, ctor, oid in q0.forced_constructors]
    assert ctor_pairs == [("MaterialObject", "A")]
    place = q0.forced_constructors[0][0]

    # 2. Every forced constructor address lies inside the causal provenance cone of root_step!
    for step_addr, _, _ in q0.forced_constructors:
        assert step_addr in q0.provenance_steps

    # 3. Sibling fields (net-force, inertial-acceleration, velocity, position) were NEVER forced!
    # A slot's place is under the place of its object.
    assert f"{place}.net-force" not in res.record.steps
    assert not any("PointParticle" in address for address in res.record.steps)
    # Only A's inertial-mass was forced!
    assert f"{place}.inertial-mass" in res.record.steps

    # 4. Offline explain() surfaces the forced WHNF object admission
    text = explain(res.record)
    assert "Admitted MaterialObject(A)" in text
    assert "Admitted objects forced to WHNF" in text


def test_field_projection_and_headword_call_share_same_lazy_thunk():
    """Calling BOTH part-A.inertial-mass and inertial-mass(part-A) evaluates the wall only ONCE."""
    wall_hits = 0

    def ask(stim: str, entry_id: str):
        nonlocal wall_hits
        wall_hits += 1
        assert stim == "the inertial mass of A"
        return 7

    handler = AutoHandler(choices={"inertial-mass": "wall"}, ask_wall=ask)
    res = run_program(
        NEWTON_HOUSE_VD,
        ["part-A.inertial-mass + inertial-mass(part-A)"],
        handler=handler,
        verify=True,
    )
    assert res.answers == (Scalar(14),)
    assert wall_hits == 1, f"Expected single shared wall evaluation, got {wall_hits}"


def test_layered_extends_projection_forces_both_derived_and_base_admissions():
    """Demanding part-A.velocity traverses MaterialObject -> PointParticle and forces both."""
    handler = AutoHandler(wall_answers={"the velocity of A": 10})
    res = run_program(
        NEWTON_HOUSE_VD,
        ["part-A.velocity"],
        handler=handler,
        verify=True,
    )
    assert res.answers == (Scalar(10),)
    q0 = res.record.questions[0]
    ctor_pairs = [(ctor, oid) for _, ctor, oid in q0.forced_constructors]
    assert ("PointParticle", "A") in ctor_pairs
    assert ("MaterialObject", "A") in ctor_pairs


def test_free_particle_photon_returns_domain_inapplicable_for_mass_and_force():
    """FreeParticle('photon') answers uniform-motion, but returns N/A on inertial-mass / net-force."""
    handler = AutoHandler(
        choices={"inertial-mass": "wall", "net-force": "corner"},
        wall_answers={"whether photon moves uniformly": True},
    )
    res = run_program(
        NEWTON_HOUSE_VD,
        [
            "uniform-motion(photon-1)",
            "inertial-mass(photon-1)",
            "photon-1.inertial-mass",
            "net-force(photon-1)",
        ],
        handler=handler,
        verify=True,
    )
    assert res.answers[0] == Scalar(True)
    for idx in (1, 2, 3):
        ans = res.answers[idx]
        assert isinstance(ans, DomainInapplicable), f"Query {idx} should be N/A, got {ans!r}"
        assert ans.actual_ctor == "FreeParticle"


def test_record_field_overrides_and_pattern_destructuring():
    """new MaterialObject('B', inertial-mass=9) and MaterialObject(p, inertial-mass=m) matching."""
    src = """
    record MaterialObject(p): inertial-mass, net-force
    make-obj(id) = new MaterialObject(id, inertial-mass=9)
    double-mass(MaterialObject(p, inertial-mass=m)) = m + m
    """
    res = run_program(src, ["double-mass(make-obj('B'))"], verify=True)
    assert res.answers == (Scalar(18),)
    q0 = res.record.questions[0]
    assert any(c == "MaterialObject" and o == "B" for _, c, o in q0.forced_constructors)
    assert "B.net-force" not in res.record.steps


# ---------------------------------------------------------------------------
# 4. PresentHandler (Schema-6 Braces, Verbatim Replies, :then/:else, Replay)
# ---------------------------------------------------------------------------

def test_present_handler_braces_wrong_reply_branch_directive_and_repeated_zero_arg():
    """PresentHandler keeps verbatim wrong reply '16', handles :then/:else as branch choices,
    gives distinct replies to repeated R(0), and passes Option-A replay.
    """
    src = """
    double(x) = x + x
    choose(n) = if n == 0 then 100 else 200
    two-zeros = R(0) + R(0)
    """
    prompts: list[tuple[str, bool, bool]] = []
    # 1. double(7): "{7} plus {7}" -> deliberately wrong "16" (never second-guessed!)
    # 2. choose(0): "{0} equals {0}" -> "true", then "if {true} then □ otherwise □" -> ":then"
    # 3. two-zeros: first R(0) -> "3", second R(0) -> "4", then "{3} plus {4}" -> "7"
    scripted = iter(["16", "true", ":then", "3", "4", "7"])

    def respond(stim: str, is_cond: bool, is_wall: bool):
        prompts.append((stim, is_cond, is_wall))
        return next(scripted)

    handler = PresentHandler(respond=respond, braced=True)
    res = run_program(src, ["double(7)", "choose(0)", "two-zeros"], handler=handler, verify=True)
    assert res.answers == (Scalar("16"), Scalar(100), Scalar("7"))
    assert res.record.replay_verified is True

    # Verify exact schema-6 braced prompts
    assert prompts[0] == ("{7} plus {7}", False, False)
    assert prompts[1] == ("{0} equals {0}", False, False)
    assert prompts[2] == ("if {true} then □ otherwise □", True, False)
    assert prompts[3] == ("0", False, False)
    assert prompts[4] == ("0", False, False)
    assert prompts[5] == ("{3} plus {4}", False, False)

    # Confirm :then was recorded as a branch step, not a meaning replacement
    branch_steps = [s for s in res.record.steps.values() if s.kind == "branch"]
    assert len(branch_steps) == 1
    assert branch_steps[0].branch_chosen == "then"
    assert branch_steps[0].reply == ":then"


def test_replay_detects_tampered_stimulus_or_answer():
    """verify_replay MUST raise ReplayMismatchError if a recorded stimulus or answer is tampered."""
    src = """
    net-force(p) [wall] := the net force on p
    twice-force(p) = net-force(p) + net-force(p)
    """
    compiled = compile_dictionary(src, name="tamper")
    handler = AutoHandler(wall_answers={"the net force on A": 5})
    res = run_program(compiled, ["twice-force('A')"], handler=handler, verify=True)
    assert res.answers == (Scalar(10),)

    # Tamper with the recorded answer
    tampered_q = replace(res.record.questions[0], answer_display="999")
    tampered_record = replace(res.record, questions=(tampered_q,))
    with pytest.raises(ReplayMismatchError, match="answer mismatch"):
        verify_replay(compiled, tampered_record)

    # Tamper with a recorded wall stimulus
    wall_addr = next(addr for addr, s in res.record.steps.items() if s.kind == "wall")
    bad_steps = dict(res.record.steps)
    bad_steps[wall_addr] = replace(bad_steps[wall_addr], stimulus="the net force on B")
    tampered_stim_record = replace(res.record, steps=bad_steps)
    with pytest.raises(ReplayMismatchError, match="Stimulus drift"):
        verify_replay(compiled, tampered_stim_record)


# ---------------------------------------------------------------------------
# 5. Symbolic Propagation, Unresolved Conditions, and Offline explain(why=...)
# ---------------------------------------------------------------------------

def test_symbolic_propagation_and_unresolved_branch():
    """Explicit None from wall yields SymRef -> SymOp; branching on symbolic guard yields OpenDemand."""
    src = """
    mass(p) [wall] := the mass of p
    accel(p) [wall] := the acceleration of p
    force(p) = mass(p) * accel(p)
    moving(p) = if accel(p) == 0 then 0 else 1
    """
    handler = AutoHandler(
        wall_answers={
            "the mass of B": 4,
            "the acceleration of B": None,  # deliberately omitted -> symbolic
        }
    )
    res = run_program(src, ["force('B')", "moving('B')"], handler=handler, verify=True)
    f_ans, m_ans = res.answers
    assert isinstance(f_ans, SymOp)
    assert display_term(f_ans) == "4 × the acceleration of B"
    assert isinstance(m_ans, OpenDemand)
    assert m_ans.reason == "unresolved_condition"

    # Offline explain with why=<specific step address>
    q0_root = res.record.questions[0].root_step
    trace_txt = explain(res.record, why=q0_root)
    assert "4 × the acceleration of B" in trace_txt
    assert "Wall [witness" in trace_txt


def test_parse_validation_rejects_bad_append_only_record_order_and_arity_conflict():
    with pytest.raises(ValueError, match="append-only order"):
        parse_dictionary("record Child(x) extends Parent: a\nrecord Parent(x): b")

    with pytest.raises(ValueError, match="Arity conflict"):
        parse_dictionary("f(x) = x\nf(x, y) = x + y")
