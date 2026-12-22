"""Phase 4 tests: Record `entails` declarations, first-class [entail] entries,
Benchmark B4 (Cup & Earth: entailment + scoped ConditionalBranch + lazy sheet:Earth allocation),
and Benchmark B6 (Free Photon: EntailedConsequence vs DomainInapplicable N/A).
"""

from __future__ import annotations

from pathlib import Path

from vd_compiler import (
    Atom,
    AutoHandler,
    ConditionalBranch,
    DomainInapplicable,
    EffectTag,
    EntailedConsequence,
    WitnessRegistry,
    build_hypothesis_set,
    compile_dictionary,
    run_program,
)


BENCH_DIR = Path(__file__).resolve().parent / "benchmarks"


def test_b4_cup_earth_unresolved_counterpart_entailments_and_scoped_branch():
    """B4 (unresolved q): Gravity admission entails activation + counterpart, and forks scoped ConditionalBranch."""
    src = (BENCH_DIR / "b4_cup_earth.vd").read_text(encoding="utf-8")
    compiled = compile_dictionary(src, name="b4-cup-earth")
    assert compiled.records["Gravity"].entails == ("activation-condition", "counterpart-exists")

    reg = WitnessRegistry()
    reg.allocate("cup", "Ceramic cup sitting on table inside system S = {cup}.")
    reg.allocate("g_cup", "Downward gravitational interaction acting on cup.")

    handler = AutoHandler(
        wall_answers={
            "supplied gravitational counterpart of g_cup": None,  # unresolved q -> SymRef
            "whether supplied gravitational counterpart of g_cup is in system S": None,
        },
        wall_effects={
            "supplied gravitational counterpart of g_cup": EffectTag(
                kind="witness", sheets=("g_cup",), detail="unresolved-counterpart"
            ),
            "whether supplied gravitational counterpart of g_cup is in system S": EffectTag(
                kind="model", detail="system-membership-unresolved"
            ),
        },
        witness_registry=reg,
        fork_symbolic_branches=True,
    )

    res = run_program(
        compiled,
        [
            "g-cup.activation-condition",
            "g-cup.counterpart-exists",
            "g-cup.system-closure",
        ],
        handler=handler,
        verify=True,
    )
    assert res.record.replay_verified is True

    # 1. activation-condition entailed AND forces BOTH Gravity(g_cup) and MaterialObject(cup) to WHNF!
    act = res.answers[0]
    assert isinstance(act, EntailedConsequence)
    assert "gravitational activation holds between cup" in act.proposition
    ctors_0 = {(c, o) for _, c, o in res.record.questions[0].forced_constructors}
    assert ("Gravity", "g_cup") in ctors_0
    assert ("MaterialObject", "cup") in ctors_0

    # 2. counterpart-exists entailed
    cpart = res.answers[1]
    assert isinstance(cpart, EntailedConsequence)
    assert "reciprocal counterpart exists for g_cup" in cpart.proposition

    # 3. system-closure forks scoped ConditionalBranch (q in S vs q not in S)
    closure = res.answers[2]
    assert isinstance(closure, ConditionalBranch)
    assert len(closure.branches) == 2
    prop_in, out_in = closure.branches[0]
    prop_out, out_out = closure.branches[1]
    assert "is in system S" in prop_in
    assert prop_out.startswith("not (")
    assert isinstance(out_in, EntailedConsequence)
    assert "internal counterpart" in out_in.proposition
    assert isinstance(out_out, EntailedConsequence)
    assert "not mechanically closed" in out_out.proposition


def test_b4_cup_earth_lazy_option_b_earth_allocation_and_option_a_replay():
    """B4 (resolved Earth): lazily allocates sheet:Earth under Option B, selects external branch, replays Option A."""
    src = (BENCH_DIR / "b4_cup_earth.vd").read_text(encoding="utf-8")
    reg = WitnessRegistry()
    reg.allocate("cup", "Ceramic cup inside S = {cup}.")
    reg.allocate("g_cup", "Gravitational interaction on cup whose counterpart is Earth.")
    assert "Earth" not in reg

    lazy_allocs: list[str] = []

    def allocate_on_demand(sheet_id: str, stimulus: str) -> str:
        lazy_allocs.append(sheet_id)
        return f"Peripheral sheet for {sheet_id}: external gravitating body outside S = {{cup}}."

    handler = AutoHandler(
        wall_answers={
            "supplied gravitational counterpart of g_cup": Atom("Earth"),
            "whether Earth is in system S": False,
        },
        witness_registry=reg,
        on_missing_sheet=allocate_on_demand,
        fork_symbolic_branches=True,
    )

    res = run_program(
        src,
        ["g-cup.activation-condition", "g-cup.system-closure"],
        handler=handler,
        name="b4-cup-earth-resolved",
        verify=True,
    )
    assert res.record.replay_verified is True
    assert lazy_allocs == ["Earth"]
    assert res.witness_state is not None
    assert set(res.witness_state.pages.keys()) == {"cup", "g_cup", "Earth"}
    # Monotonic Option-B allocation log ends with Earth's allocation
    assert res.witness_state.events[-1].op == "allocate"
    assert res.witness_state.events[-1].obj_id == "Earth"

    # External branch selected cleanly (NOT a ConditionalBranch!)
    closure = res.answers[1]
    assert isinstance(closure, EntailedConsequence)
    assert "crossing interaction; S is not mechanically closed" in closure.proposition

    # Layer 2 HypothesisSet cites both sheet:g_cup and newly allocated sheet:Earth!
    hs = build_hypothesis_set(res.record, question_index=1, witness_state=res.witness_state)
    assert {"sheet:g_cup", "sheet:Earth"} <= set(hs.world_member_keys("scene_fidelity"))


def test_b6_free_photon_entailed_uniform_motion_vs_domain_inapplicable():
    """B6: photon entails uniform motion via full Newton I chain, and returns N/A on MaterialObject queries."""
    src = (BENCH_DIR / "b6_photon.vd").read_text(encoding="utf-8")
    res = run_program(
        src,
        [
            "uniform-motion(photon)",
            "photon.uniform-motion",
            "inertial-acceleration-material-object(photon)",
            "photon.inertial-mass",
        ],
        name="b6-photon",
        verify=True,
    )
    assert res.record.replay_verified is True

    # 1. uniform-motion(photon) -> EntailedConsequence with full 3-entry Newton I chain!
    um = res.answers[0]
    assert isinstance(um, EntailedConsequence)
    assert "uniform motion of photon in inertial-frame" in um.proposition
    assert len(um.via_entries) == 3  # uniform-motion -> free-particle-law -> inertial-frame-axiom
    # FreeParticle(photon) is irreducibly forced in the provenance cone. That it is a
    # PointParticle is told by its declaration, so that object stays closed.
    ctors = {(c, o) for _, c, o in res.record.questions[0].forced_constructors}
    assert ("FreeParticle", "photon") in ctors
    assert ("PointParticle", "photon") not in ctors
    assert ("MaterialObject", "photon") not in ctors

    # 2. photon.uniform-motion shares the exact same EntailedConsequence
    assert res.answers[1] == um

    # 3. MaterialObject queries return clean DomainInapplicable (N/A)
    na_acc = res.answers[2]
    assert isinstance(na_acc, DomainInapplicable)
    assert na_acc.headword == "inertial-acceleration-material-object"
    assert na_acc.expected_ctor == "MaterialObject"
    assert na_acc.actual_ctor == "FreeParticle"

    na_mass = res.answers[3]
    assert isinstance(na_mass, DomainInapplicable)
    assert na_mass.headword == "inertial-mass"
    assert na_mass.actual_ctor == "FreeParticle"

    # Layer 2 HypothesisSet for uniform-motion(photon) has zero fallible witness sheets!
    hs = build_hypothesis_set(res.record, question_index=0)
    assert hs.world_member_keys("scene_fidelity") == ()
    assert len(hs.theory_steps) >= 3
