"""Phase 5 tests: Layer 0 Static Audits (hypergraph, 6-entry houses, degrees, mode check,
VD-Newton Design 3 bridge), Benchmark B5 (resting book 0/0 + E10 mass estimator),
Layer 3 Audit Harness (sheet-blind re-probe, confluence, gauge invariance, Strong Kleene Verdict),
Optional Jsonnet Emitter, and CLI / Workbench Adapter.
"""

from __future__ import annotations

from fractions import Fraction
import importlib.util
import json
from pathlib import Path
import pytest

from vd_compiler import (
    Atom,
    AutoHandler,
    ConstrainedSet,
    DerivedStore,
    DerivedWriteBackError,
    EffectTag,
    JsonnetEmissionError,
    MemberAuditState,
    PresentHandler,
    Scalar,
    Tagged,
    TermList,
    WitnessRegistry,
    audit_compiled_dictionary,
    audit_confluence,
    audit_gauge_invariance,
    audit_legacy_entries,
    audit_sheet_blind_reprobe,
    build_hypothesis_set,
    compile_dictionary,
    default_oracle_registry,
    emit_jsonnet,
    evaluate_verdict,
    run_program,
    run_workbench_request,
)
from vd_compiler.cli import main as cli_main


BENCH_DIR = Path(__file__).resolve().parent / "benchmarks"
NEWTON_D3_PATH = Path(__file__).resolve().parents[2] / "VD-Newton" / "09_design_3" / "newton_design_3.py"


# ---------------------------------------------------------------------------
# 1. Benchmark B5 — Resting Book (0/0) & Measured (F, a) E10 Mass Estimator
# ---------------------------------------------------------------------------

def test_b5_resting_book_zero_over_zero_and_noisy_mass_estimator_derived_store():
    """B5: Layer 0 flags E10 relational; 0/0 -> ConstrainedSet(m > 0); unforced mass thunk;
    noisy mass_estimator_layer1 -> DerivedStore only (blocked from WitnessRegistry).
    """
    src = (BENCH_DIR / "b5_mass_e10.vd").read_text(encoding="utf-8")
    compiled = compile_dictionary(src, name="b5-mass-e10")

    # Layer 0 static audit: detects the 6-entry Newton II house AND flags E10 inertial-mass as relational!
    l0 = audit_compiled_dictionary(compiled)
    house_nodes = {h.nodes for h in l0.law_houses}
    assert ("inertial-acceleration", "inertial-mass", "net-force") in house_nodes
    newton_house = next(h for h in l0.law_houses if h.nodes == ("inertial-acceleration", "inertial-mass", "net-force"))
    assert newton_house.is_six_entry_house is True
    assert any(
        w.headword == "inertial-mass" and w.mode == "relational"
        for w in l0.mode_warnings
    )

    # Part A: Resting book (only acceleration demanded -> inertial-mass stays unforced lazy thunk!)
    reg_rest = WitnessRegistry()
    reg_rest.allocate("book", "Book resting on level table: a = 0 m/s^2, net force = 0 N.")
    h_rest_lazy = AutoHandler(
        choices={"inertial-acceleration": "wall", "net-force": "wall", "inertial-mass": "corner"},
        wall_answers={
            "supplied inertial acceleration of book": 0,
            "supplied net force on book": 0,
        },
        witness_registry=reg_rest,
        oracle_registry=default_oracle_registry(),
    )
    res_lazy = run_program(compiled, ["resting-book.inertial-acceleration"], handler=h_rest_lazy, verify=True)
    assert res_lazy.answers == (Scalar(0),)
    # MaterialObject(book) forced to WHNF, while book.inertial-mass remained UNFORCED!
    assert any(c == "MaterialObject" and o == "book" for _, c, o in res_lazy.record.questions[0].forced_constructors)
    assert "book.inertial-mass" not in res_lazy.record.steps

    # Part B: Exact 0/0 mass query -> ConstrainedSet(m > 0), compatible with density 5 +- 0.5 kg
    reg_00 = WitnessRegistry()
    reg_00.allocate("book", "Book resting on table: exact F = 0, a = 0.")
    h_00 = AutoHandler(
        choices={"inertial-acceleration": "wall", "net-force": "wall", "inertial-mass": "corner"},
        wall_answers={
            "supplied inertial acceleration of book": 0,
            "supplied net force on book": 0,
        },
        witness_registry=reg_00,
        oracle_registry=default_oracle_registry(),
    )
    res_00 = run_program(compiled, ["inertial-mass(resting-book)"], handler=h_00, verify=True)
    cs_00 = res_00.answers[0]
    assert isinstance(cs_00, ConstrainedSet)
    assert cs_00.bounds == (Fraction(0), None)
    # Independent density band [4.5, 5.5] lies strictly inside (0, infinity)
    assert cs_00.bounds[0] is not None and Fraction(9, 2) > cs_00.bounds[0]

    # Part C: Noisy push measurement -> mass_estimator_layer1 -> DerivedStore (blocked from WitnessRegistry!)
    reg_push = WitnessRegistry()
    reg_push.allocate("pushed-book", "Push trial: F = 10 +- 0.5 N, a = 2 +- 0.1 m/s^2.")
    h_push = AutoHandler(
        choices={"inertial-acceleration": "wall", "net-force": "wall"},
        wall_answers={
            "supplied net force on pushed-book": 10,
            "supplied force uncertainty of pushed-book": Fraction(1, 2),
            "supplied inertial acceleration of pushed-book": 2,
            "supplied acceleration uncertainty of pushed-book": Fraction(1, 10),
        },
        witness_registry=reg_push,
        oracle_registry=default_oracle_registry(),
    )
    res_push = run_program(compiled, ["estimate-mass(pushed-book)"], handler=h_push, verify=True)
    est = res_push.answers[0]
    assert isinstance(est, ConstrainedSet)
    assert est.cost_curve is not None
    assert est.cost_curve["m_hat"] == "5"
    assert est.cost_curve["derived_only"] is True
    assert est.bounds is not None and est.bounds[0] is not None and est.bounds[1] is not None
    assert est.bounds[0] < Fraction(5) < est.bounds[1]

    # Store E10 estimate in DerivedStore and verify WitnessRegistry rejects write-back!
    dstore = DerivedStore()
    binding = dstore.store(
        binding_id="e10-pushed-book-1",
        target="inertial-mass(pushed-book)",
        value_display=res_push.record.questions[0].answer_display,
        value_json=res_push.record.questions[0].answer_json,
        source_trace_id="trace-b5-push",
        source_dictionary_id=compiled.dictionary_id,
        validity="intact pushed-book trial interval",
        provenance_steps=res_push.record.questions[0].provenance_steps,
    )
    fresh_reg = WitnessRegistry()
    with pytest.raises(DerivedWriteBackError):
        fresh_reg.allocate("pushed-book-e10", binding)


# ---------------------------------------------------------------------------
# 2. Layer 0 Static Audit on Real VD-Newton Design 3 (newton_design_3.py)
# ---------------------------------------------------------------------------

def test_layer0_static_audit_on_vd_newton_design_3():
    """Audit the real VD-Newton/09_design_3/newton_design_3.py dictionary end-to-end."""
    if not NEWTON_D3_PATH.exists():
        pytest.skip(f"VD-Newton Design 3 not found at {NEWTON_D3_PATH}")

    # Load NEWTON_ENTRIES without requiring legacy root module import side-effects
    text = NEWTON_D3_PATH.read_text(encoding="utf-8")
    ns: dict[str, object] = {}
    # Extract everything up to `def build_newton_instance`
    entries_src = text.split("def build_newton_instance", 1)[0].replace(
        "from engine import VDInstance", ""
    )
    exec(entries_src, ns)
    newton_entries = ns["NEWTON_ENTRIES"]
    assert isinstance(newton_entries, list) and len(newton_entries) == 30

    report = audit_legacy_entries(newton_entries, name="Newton-Design-3")
    house_nodes = {h.nodes for h in report.law_houses}

    # Must find all 3 core Newton Design 3 law-houses!
    assert ("free-particle", "inertial-frame", "uniform-motion") in house_nodes
    assert (
        "inertial-acceleration-material-object",
        "inertial-mass-material-object",
        "net-force-material-object",
    ) in house_nodes
    assert ("contribution", "haze", "net-force-material-object") in house_nodes
    assert len(report.law_houses) == 3

    # Newton I is a complete 6-entry house (E1-E6)
    n1 = next(h for h in report.law_houses if h.nodes == ("free-particle", "inertial-frame", "uniform-motion"))
    assert n1.is_six_entry_house is True

    # net-force-material-object is the degree-2 hub between Newton II and Force-Sum!
    assert report.law_degrees["net-force-material-object"] == 2
    assert report.ramsey_excess == 1
    assert report.is_law_forest is True
    assert report.r_law_05_fanout_violations == ("net-force-material-object",)

    # E10 (inertial-mass-material-object) flagged as relational!
    assert any(
        w.headword == "inertial-mass-material-object" and w.mode == "relational"
        for w in report.mode_warnings
    )


def test_layer0_record_entails_audit_catches_undeclared_entailed_field():
    src = """
    record Ghost(g): position entails nonexistent-field
    make-ghost(id) = new Ghost(id)
    """
    report = audit_compiled_dictionary(src, name="bad-record")
    assert any(
        i.record_name == "Ghost" and i.severity == "error" and "nonexistent-field" in i.message
        for i in report.record_issues
    )


# ---------------------------------------------------------------------------
# 3. Layer 3 Audits: Sheet-Blind Re-Probe, Confluence, Gauge Invariance, Verdict
# ---------------------------------------------------------------------------

def test_layer3_sheet_blind_reprobe_passes_honest_and_catches_dishonest_pure_step():
    src = "double(x) = x + x"

    # Honest run passes sheet-blind re-probe
    res_ok = run_program(src, ["double(7)"], verify=True)
    rep_ok = audit_sheet_blind_reprobe(res_ok.record)
    assert rep_ok.passed is True
    assert rep_ok.checked_steps == 1

    # Dishonest human PresentHandler replying "16" to "{7} plus {7}" is caught!
    bad_handler = PresentHandler(respond=lambda stim, is_c, is_w: "16", braced=True)
    res_bad = run_program(src, ["double(7)"], handler=bad_handler, verify=True)
    rep_bad = audit_sheet_blind_reprobe(res_bad.record)
    assert rep_bad.passed is False
    assert len(rep_bad.failures) == 1
    assert rep_bad.failures[0].recorded_display == "16"
    assert rep_bad.failures[0].reprobed_display == "14"


def test_layer3_confluence_passes_consistent_and_catches_non_confluent_entries():
    src_good = """
    multiply(a, b) [direct] = a * b
    multiply(a, b) [addition] = if a == 0 then 0 else b + multiply(a - 1, b)
    """
    conf_ok = audit_confluence(
        src_good,
        "multiply(4, 6)",
        AutoHandler(choices={"multiply": "direct"}),
        AutoHandler(choices={"multiply": "addition"}),
    )
    assert conf_ok.confluent is True
    assert conf_ok.answer_a == "24"

    # Planted non-confluent bug in a buggy dictionary
    src_buggy = """
    force(p) [way-a] = 10
    force(p) [way-b] = 12
    """
    conf_bad = audit_confluence(
        src_buggy,
        "force('A')",
        AutoHandler(choices={"force": "way-a"}),
        AutoHandler(choices={"force": "way-b"}),
    )
    assert conf_bad.confluent is False


def test_layer3_gauge_invariance_list_permutation_and_axis_flip_on_b1():
    """B1 passes both list-permutation invariance (equal) and axis-sign-flip covariance (negate)."""
    src = (BENCH_DIR / "b1_springs.vd").read_text(encoding="utf-8")

    def make_walls(*, flip_axis: bool = False, reverse_list: bool = False):
        sign = -1 if flip_axis else 1
        items = [
            Tagged("A", Tagged("spring", Atom("s1"))),
            Tagged("A", Tagged("spring", Atom("s2"))),
            Tagged("A", Tagged("gravity", Atom("A"))),
        ]
        if reverse_list:
            items.reverse()
        return {
            "supplied list of active interactions on A": TermList(tuple(items)),
            "supplied inertial mass of A": 1,
            "supplied gravitational mass of A": 1,
            "supplied stiffness of s1": 25,
            "supplied displacement of s1 from relaxed length": sign * Fraction(-1, 2),
            "supplied stiffness of s2": 10,
            "supplied displacement of s2 from relaxed length": sign * Fraction(1, 2),
            "supplied gravitational field strength of Earth": sign * Fraction(49, 5),
            "supplied haze vector on A": 0,
        }

    base_h = AutoHandler(
        choices={"inertial-acceleration": "corner", "net-force": "force-sum"},
        wall_answers=make_walls(),
    )
    perm_h = AutoHandler(
        choices={"inertial-acceleration": "corner", "net-force": "force-sum"},
        wall_answers=make_walls(reverse_list=True),
    )
    flip_h = AutoHandler(
        choices={"inertial-acceleration": "corner", "net-force": "force-sum"},
        wall_answers=make_walls(flip_axis=True),
    )

    rep_perm = audit_gauge_invariance(
        src,
        "inertial-acceleration(body-A)",
        base_h,
        perm_h,
        transform_name="interaction-list-reverse",
        expected_relation="equal",
    )
    assert rep_perm.invariant is True

    rep_flip = audit_gauge_invariance(
        src,
        "inertial-acceleration(body-A)",
        base_h,
        flip_h,
        transform_name="1D-axis-sign-flip",
        expected_relation="negate",
    )
    assert rep_flip.invariant is True
    assert rep_flip.base_answer == "-23/10"
    assert rep_flip.transformed_answer == "23/10"


def test_layer3_strong_kleene_three_valued_verdict():
    src = """
    mass(p) [wall] := supplied mass of p
    accel(p) [wall] := supplied accel of p
    force(p) = mass(p) * accel(p)
    """
    reg = WitnessRegistry()
    reg.allocate("A", "Body A: mass 2 kg, accel 3 m/s^2.")
    handler = AutoHandler(
        wall_answers={"supplied mass of A": 2, "supplied accel of A": 3},
        witness_registry=reg,
    )
    res = run_program(src, ["force('A')"], handler=handler, verify=True)
    hs = build_hypothesis_set(res.record, question_index=0, witness_state=res.witness_state)

    # 1. No observation -> undecided
    v_none = evaluate_verdict(hs, {}, observation_matches=None)
    assert v_none.outcome == "undecided"

    # 2. Matching observation -> acquit
    v_match = evaluate_verdict(hs, {}, observation_matches=True)
    assert v_match.outcome == "acquit"

    # 3. Discrepant observation + members still open -> undecided
    v_open = evaluate_verdict(hs, {}, observation_matches=False)
    assert v_open.outcome == "undecided"
    assert len(v_open.open_members) > 0

    # 4. Discrepant observation + sheet:A rejected -> acquit (world sheet takes the blame!)
    v_rej = evaluate_verdict(
        hs,
        {"sheet:A": MemberAuditState("sheet:A", "rejected", note="scale uncalibrated")},
        observation_matches=False,
    )
    assert v_rej.outcome == "acquit"
    assert "sheet:A" in v_rej.rejected_members

    # 5. Discrepant observation + ALL execution & world members held -> convict (theory implicated!)
    all_held = {f"exec:{e.step_address}": MemberAuditState(f"exec:{e.step_address}", "held") for e in hs.execution_members}
    for w in hs.world_members:
        all_held[w.key] = MemberAuditState(w.key, "held", limit="n=50", alpha=0.01)
    v_conv = evaluate_verdict(hs, all_held, observation_matches=False)
    assert v_conv.outcome == "convict"
    assert v_conv.open_members == ()
    assert v_conv.rejected_members == ()


# ---------------------------------------------------------------------------
# 4. Optional Jsonnet Emitter & CLI / Workbench Bridge
# ---------------------------------------------------------------------------

def test_optional_pure_fragment_jsonnet_emitter():
    src = """
    multiply(a, b) [direct] = a * b
    multiply(a, b) [addition] = if a == 0 then 0 else b + multiply(a - 1, b)
    double(x) = multiply(2, x)
    """
    js = emit_jsonnet(src, name="pure-arith")
    assert "function(pick, R)" in js
    assert 'pick("multiply"' in js
    assert 'R("if □ then □ otherwise □"' in js
    assert 'R("□ times □"' in js

    # Non-pure record entries clearly signal boundary of pure Jsonnet fragment
    with pytest.raises(JsonnetEmissionError):
        emit_jsonnet("record Box(x): val\nmake-box(id) = new Box(id)")


def test_cli_and_workbench_json_bridge(capsys):
    b6 = BENCH_DIR / "b6_photon.vd"
    rc_audit = cli_main(["audit", str(b6), "--json"])
    assert rc_audit == 0
    audit_json = json.loads(capsys.readouterr().out)
    assert audit_json["dictionary_name"] == "b6_photon"

    rc_run = cli_main(["run", str(b6), "uniform-motion(photon)", "--explain", "--hypothesis"])
    assert rc_run == 0
    out_txt = capsys.readouterr().out
    assert "Entailed(uniform motion of photon in inertial-frame" in out_txt
    assert "Admitted FreeParticle(photon)" in out_txt

    # Workbench JSON bridge returns Layers 0-3 in one JSON-serializable envelope
    payload = {
        "source": b6.read_text(encoding="utf-8"),
        "name": "workbench-b6",
        "questions": ["uniform-motion(photon)", "inertial-acceleration-material-object(photon)"],
    }
    resp = run_workbench_request(payload)
    # Round-trip through json.dumps to guarantee pure JSON serializability
    encoded = json.dumps(resp, ensure_ascii=False)
    decoded = json.loads(encoded)
    assert len(decoded["answers"]) == 2
    assert decoded["answers"][0].startswith("Entailed(")
    assert decoded["answers"][1].startswith("N/A (")
    assert decoded["layer1_derivation"]["replay_verified"] is True
    assert decoded["layer3_sheet_blind_audit"]["passed"] is True
