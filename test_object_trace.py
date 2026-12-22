"""A trace run by the evaluator: acts, corrections, the record, and old examples.

Contract of specs/2026-12-22-objects-by-need.md, sections 5.3 to 5.6.
"""

from __future__ import annotations

from collections import Counter
import json
import random

import pytest

from correction_demo import build_correction_demo, build_demo_simulator as correction_simulator
from demand import Responder, Trace
from hypothesis_set import build_hypothesis_set
import member_list_demo
from object_trace import EVALUATOR, ObjectTrace
from object_trace_demo import ANSWERS, QUESTION, build_demo, build_theory, chosen_entries, work
from prediction_set import Classification, OpenedObject, Recovery, build_prediction_set
from vd_compiler.theory import Theory, parse_value


CAN = Responder("person", "Can")
AI = Responder("ai", "assistant")
CALC = Responder("tool", "calculator")

KINDS = """
record PointParticle(p): position
record MaterialObject(p) extends PointParticle: mass, set, haze
record Photon(p) extends PointParticle: energy
"""


def start(dictionary, question, kinds=KINDS, **options):
    return ObjectTrace(Theory("test", dictionary, kinds), question, **options)


def claims(result, ids=None):
    """Steps by what they say, without their numbers."""
    return Counter(
        (c.kind, c.evidence.stimulus, c.evidence.response, c.statement)
        for c in result.predictions if ids is None or c.id in ids
    )


def at(trace, text):
    """The one place whose wording or demand reads ``text``."""
    found = [p.place for p in trace.places().values() if p.text == text]
    assert len(found) == 1, (text, [p.text for p in trace.places().values()])
    return found[0]


# ── The shared core's examples, unchanged ───────────────────────────


def springs(obj, order=None):
    theory = Theory.from_instance(member_list_demo.build_demo_simulator().instance)
    trace = ObjectTrace(theory, f"inertial-acceleration_{obj}")
    demo = member_list_demo
    values = {}
    for call, value in demo.SUPPLIED.items():
        index, = theory.compiled.spelled.fitting(call)
        values[theory.compiled.spelled.text(index, call)] = value

    class Answers(dict):
        def __contains__(self, wording):
            return wording.replace("{", "").replace("}", "") in values or wording in demo.RESPONSES

        def __getitem__(self, wording):
            plain = wording.replace("{", "").replace("}", "")
            return values.get(plain) or demo.RESPONSES[wording]

    # A definition such as "supplied stiffness of s" names its own headword.
    own_names = {call.split("_")[0] for call in demo.SUPPLIED if "_" in call}
    work(trace, Answers(), order=order, leave=own_names,
         supplied={f"contribution_{obj}": f"contribution_{obj}_{demo.MEMBERS[obj]}"})
    trace.issue()
    return trace


@pytest.mark.parametrize("obj", ["A", "B"])
def test_the_springs_give_the_same_record_as_the_old_trace(obj):
    new = springs(obj).prediction_set()
    old = build_prediction_set(member_list_demo.trace_object(member_list_demo.build_demo_simulator(), obj))
    assert new.result == old.result
    assert claims(new) == claims(old)
    assert claims(new, new.issued[-1].prediction_ids) == claims(old, old.issued[-1].prediction_ids)
    theirs, ours = build_hypothesis_set(old), build_hypothesis_set(new)
    assert Counter((m.kind, m.statement) for m in ours.members) == Counter((m.kind, m.statement) for m in theirs.members)
    assert ours.counts() == theirs.counts()
    assert new.objects == ()


def test_the_correction_example_gives_the_same_record_as_the_old_trace():
    trace = ObjectTrace(Theory.from_instance(correction_simulator().instance), "force_cart_0")
    trace.open()
    product = "root/h0/E0"
    for part, value in (("0", "2 kg"), ("1", "5 m/s^2")):
        trace.open(product, part)
        inner = f"{product}/h{part}/E{int(part) + 1}"
        trace.leave(inner)
        trace.answer(inner, value)
    wrong = trace.answer(product, "12 N")
    trace.answer("root", "Prediction: 12 N")
    assert trace.text == "Prediction: 12 N"
    trace.reopen(wrong)
    assert trace.text == "{{2 kg} times {5 m/s^2}}"
    trace.answer(product, "10 N")
    trace.answer("root", "Prediction: 10 N")
    new, old = trace.prediction_set(), build_correction_demo()[-1].prediction_set
    assert new.result == old.result == "Prediction: 10 N"
    assert claims(new) == claims(old)
    assert claims(new, new.current_prediction_ids) == claims(old, old.current_prediction_ids)
    assert claims(new, new.historical_prediction_ids) == claims(old, old.historical_prediction_ids)


def test_an_underscore_wording_is_what_the_shared_core_makes_of_it():
    """Every entry of the examples, for every call the entries themselves make."""
    for simulator in (member_list_demo.build_demo_simulator(), correction_simulator()):
        spelled = Theory.from_instance(simulator.instance).compiled.spelled
        calls = {h for e in simulator.instance.entries for h in simulator.analyse(e.definition).headwords}
        for call in calls:
            assert spelled.fitting(call) == tuple(simulator.entry_indexes(call))
            for index in spelled.fitting(call):
                text = simulator.instantiated_entry_text(index, call)
                mine, theirs = spelled.read(text), simulator.analyse(text)
                assert [h.spelling for h in mine.holes] == theirs.headwords
                assert mine.template.split("□") == list(theirs.residual.latent)


def test_a_bare_headword_of_an_underscore_dictionary_is_a_demand_each_time():
    """The object is only in the prose there, so two mentions can be about two things."""
    theory = Theory("two carts", [("net-force", "the total push"), ("gap", "x")], writing="underscores")
    trace = ObjectTrace(theory, "the net-force of cart A minus the net-force of cart B")
    trace.open("root", "0")
    trace.open("root", "1")
    trace.answer("root/h0/E0", "3 N")
    assert trace.text == "the {3 N} of cart A minus the {the total push} of cart B"
    trace.answer("root/h1/E0", "5 N")
    assert trace.text == "the {3 N} of cart A minus the {5 N} of cart B"


def test_only_a_fuller_call_can_be_supplied():
    trace = ObjectTrace(Theory.from_instance(member_list_demo.build_demo_simulator().instance), "contribution_A")
    for wrong in ("20 N", "contribution_A", "haze_A", "contribution_A_[] plus one"):
        with pytest.raises(ValueError, match="fuller call"):
            trace.supply("root", wrong)
    trace.supply("root", "contribution_A_[]", by=CAN)
    assert trace.text == "{the zero vector}"
    supplied = [c for c in trace.prediction_set().predictions if c.kind == "supplied_input"]
    assert [(c.evidence.stimulus, c.evidence.response, c.by) for c in supplied] == [
        ("contribution_A", "contribution_A_[]", CAN)
    ]


def test_the_springs_with_real_objects():
    trace = build_demo()
    result = trace.prediction_set()
    slipped, right = result.issued
    assert (slipped.result, right.result) == ("{{-223/10 m/s^2}}"[1:-1], "{-23/10 m/s^2}")
    assert [(o.kind, o.name) for o in right.objects] == [("MaterialObject", "A"), ("PointParticle", "A")]
    # Prototype 2's own calculator gets the same from the same dictionary.
    from vd_compiler import AutoHandler, run_program
    from object_trace_demo import SPRINGS
    from fractions import Fraction as F
    auto = run_program(SPRINGS.read_text(encoding="utf-8"), [QUESTION], handler=AutoHandler(
        choices={"inertial-acceleration": "corner", "net-force": "force-sum"},
        wall_answers={
            "supplied list of active interactions on A": parse_value("[A:spring:s1,R:spring:s2,A:gravity:A]"),
            "supplied haze vector on A": 0, "supplied inertial mass of A": 2,
            "supplied gravitational mass of A": 2, "supplied stiffness of s1": 20,
            "supplied stiffness of s2": 10, "supplied displacement of s1 from relaxed length": -1,
            "supplied displacement of s2 from relaxed length": F(-1, 2),
            "supplied gravitational field strength of Earth": F(49, 5),
        }), name="springs")
    assert auto.record.questions[0].answer_display == "-23/10"
    # The slip is in the first result's set and not in the second's.
    members = [{m.statement for m in build_hypothesis_set(result, i.id).members} for i in result.issued]
    slip = "What is meant by '{20 N/m} times {-1 m}' is not the same as what is meant by '20 N'."
    assert slip in members[0] and slip not in members[1]


# ── Objects ─────────────────────────────────────────────────────────


FORCE = """
block = new MaterialObject('A')
net-force(MaterialObject(p)) := haze(p) plus contribution(p, 0)
contribution(p, n) = if the-number-of(set(p)) > n then impressed-force(n, p) + contribution(p, n + 1) else the-zero-vector
the-number-of(s) := the number of members in s
the-zero-vector := the zero vector
impressed-force(n, p) := the impressed force of member n
set(MaterialObject(p)) := the interactions of p
haze(MaterialObject(p)) := the haze on p
"""
FORCE_ANSWERS = {
    "the interactions of {MaterialObject(A)}": "[A:spring:s1,A:gravity:A]",
    "the haze on {MaterialObject(A)}": "0 N",
    "the number of members in {[A:spring:s1,A:gravity:A]}": "2",
    "{2} is greater than 0": "true",
    "{2} is greater than {1}": "true",
    "{2} is greater than {2}": "false",
    "0 plus 1": "1",
    "{1} plus 1": "2",
    "the impressed force of member 0": "20 N",
    "the impressed force of member {1}": "-5 N",
    "the zero vector": "0 N",
    "{-5 N} plus {0 N}": "-5 N",
    "{20 N} plus {-5 N}": "15 N",
    "{0 N} plus {15 N}": "15 N",
}


def test_the_contribution_sum_in_its_ruled_form():
    """One definition, a counter and a condition, with every step answered."""
    trace = work(start(FORCE, "net-force(block)"), FORCE_ANSWERS)
    assert trace.text == "{15 N}"
    trace.issue()
    members = {m.statement for m in build_hypothesis_set(trace.prediction_set()).members}
    # Putting in the zero vector is a step with a right and a wrong.
    assert "What is meant by '{2} is greater than {2}' is not the same as what is meant by 'false'." in members
    # So is the number after n.
    assert "What is meant by '{1} plus 1' is not the same as what is meant by '2'." in members


@pytest.mark.parametrize("seed", range(12))
def test_the_order_of_work_does_not_matter(seed):
    first = work(start(FORCE, "net-force(block)"), FORCE_ANSWERS)
    other = work(start(FORCE, "net-force(block)"), FORCE_ANSWERS, order=random.Random(seed))
    assert first.places() == other.places()
    for trace in (first, other):
        trace.issue()
    one, two = first.prediction_set(), other.prediction_set()
    assert claims(one, one.issued[0].prediction_ids) == claims(two, two.issued[0].prediction_ids)
    assert set(one.objects) == set(two.objects)
    assert {(s.place, s.value, frozenset(s.used_at)) for s in one.shared} == {
        (s.place, s.value, frozenset(s.used_at)) for s in two.shared
    }


@pytest.mark.parametrize("seed", range(6))
def test_the_order_of_work_does_not_matter_for_the_springs(seed):
    first, other = springs("A"), springs("A", random.Random(seed))
    assert first.places() == other.places()
    one, two = first.prediction_set(), other.prediction_set()
    assert one.result == two.result
    assert claims(one, one.issued[0].prediction_ids) == claims(two, two.issued[0].prediction_ids)


@pytest.mark.parametrize("seed", range(6))
def test_the_order_of_work_does_not_matter_for_the_springs_with_objects(seed):
    theory = build_theory()
    first, other = (
        work(ObjectTrace(theory, QUESTION), ANSWERS, choices=chosen_entries(theory), order=order)
        for order in (None, random.Random(seed))
    )
    assert first.places() == other.places() and first.text == other.text
    one, two = first.prediction_set(), other.prediction_set()
    assert one.current_prediction_ids and one.objects and one.shared
    assert claims(one, one.current_prediction_ids) == claims(two, two.current_prediction_ids)
    assert {(o.place, frozenset(o.recoveries)) for o in one.objects} == {
        (o.place, frozenset(o.recoveries)) for o in two.objects
    }
    assert {(s.place, s.value, frozenset(s.used_at)) for s in one.shared} == {
        (s.place, s.value, frozenset(s.used_at)) for s in two.shared
    }


def test_an_object_is_opened_when_something_is_wanted_of_it():
    dictionary = """
A = new MaterialObject('A')
mass(MaterialObject(p)) := the mass of p
heavy(p) := whether p is heavy, by its mass(p)
"""
    trace = start(dictionary, "heavy(A)")
    trace.open()
    assert trace.text == "{whether A is heavy, by its mass(A)}"
    assert trace.prediction_set().objects == ()
    # Asked for its mass, and only then.
    trace.open("root/h0/E3", "mass(A)")
    opened, = trace.prediction_set().objects
    assert (opened.kind, opened.name) == ("MaterialObject", "A")
    assert {(r.place, r.what, r.detail) for r in opened.recoveries} == {
        ("root/h0/E3", "slot", "mass"), ("A/E1.mass", "kind", "MaterialObject"), ("A/E1.mass/E2", "shown", ""),
    }


def test_an_object_shown_in_a_list_or_as_the_result_was_recovered_from():
    trace = start("A = new MaterialObject('A')\nb := bee\npair = [A, b]\nf := the whole of pair\n", "f, A")
    trace.open("root", "f")
    trace.open("f/E4")
    trace.open("f/E4", "A")
    opened, = trace.prediction_set().objects
    assert [(r.place, r.what) for r in opened.recoveries] == [("f/E4", "shown")]
    trace.open("root", "A")
    opened, = trace.prediction_set().objects
    assert [(r.place, r.what) for r in opened.recoveries] == [("f/E4", "shown"), ("root", "shown")]


def test_an_object_is_recovered_from_where_it_is_shown_and_not_where_it_is_passed_on():
    trace = start("A = new MaterialObject('A')\nsame := A\nf := see same\n", "f")
    trace.open()
    trace.open("f/E3")
    trace.open("same/E2")
    opened, = trace.prediction_set().objects
    assert [(r.place, r.what) for r in opened.recoveries] == [("f/E3", "shown")]
    trace = start("A = new MaterialObject('A')\npair = [A]\nsame := pair\nf := see same\n", "f")
    trace.open()
    trace.open("f/E4")
    trace.open("same/E3", "pair")
    trace.open("same/E3", "A")
    assert trace.text == "{see {{[{MaterialObject(A)}]}}}"
    opened, = trace.prediction_set().objects
    assert [(r.place, r.what) for r in opened.recoveries] == [("f/E4", "shown")]
    # The question is where an object that is the whole answer is shown.
    trace = start("A = new MaterialObject('A')\n", "A")
    trace.open()
    opened, = trace.prediction_set().objects
    assert [(r.place, r.what) for r in opened.recoveries] == [("root", "shown")]


def test_opening_a_member_leaves_the_list_a_list():
    dictionary = """
light = new Photon('light')
mine = [light]
ours := mine
tot([]) := none
tot([m|r]) := done
"""
    trace = start(dictionary, "tot(ours)")
    trace.open()
    trace.open("ours/E3")
    assert trace.text == "{done}"
    trace.open("ours/E3", "light")
    assert trace.text == "{done}"


def test_what_a_name_reads_as_later_does_not_put_the_object_in_history():
    trace = start("who := the block\nbody = new MaterialObject(who)\nf := see body\n", "f")
    trace.open()
    trace.open("f/E3")
    trace.open("f/E3", "who")
    trace.answer("who/E1", "Bob")
    result = trace.prediction_set()
    assert trace.set_aside == {} and result.objects_in_history == ()
    assert ("name", "Bob") in {(r.what, r.detail) for r in result.objects[0].recoveries}


def test_nothing_is_recovered_from_a_slot_until_an_entry_is_chosen():
    dictionary = """
A = new MaterialObject('A')
mass(MaterialObject(p)) [scale] := by scale
mass(MaterialObject(p)) [count] := by count
g(0) := none
g(n) := some
"""
    trace = start(dictionary, "g(A.mass)")
    trace.open()
    whats = lambda: {r.what for o in trace.prediction_set().objects for r in o.recoveries}  # noqa: E731
    assert "slot" not in whats()
    trace.choose("A/E1.mass", 2)
    assert "slot" in whats()


def test_an_object_that_only_ruled_an_entry_out_is_told_apart():
    dictionary = """
light = new Photon('light')
bends(MaterialObject(p)) := pulled off its line
bends(x) := not pulled
"""
    trace = start(dictionary, "bends(light)")
    trace.open()
    trace.issue()
    opened, = trace.prediction_set().issued[0].objects
    assert opened.only_ruled_out
    view = build_hypothesis_set(trace.prediction_set())
    assert "opened only to rule out an entry" in view.render()
    assert view.to_dict()["objects"][0]["only_ruled_out"] is True


def test_an_object_whose_slot_ruled_an_entry_out_is_told_apart_too():
    dictionary = """
A = new MaterialObject('A', mass = 5)
bends(MaterialObject(p, mass = 0)) := like light
bends(x) := not pulled
"""
    trace = start(dictionary, "bends(A)")
    trace.open()
    trace.issue()
    opened, = trace.prediction_set().issued[0].objects
    assert {r.what for r in opened.recoveries} == {"kind", "slot", "ruled-out"} and opened.only_ruled_out


def test_opened_objects_are_listed_apart_from_the_members():
    trace = start("A = new MaterialObject('A')\nmass(MaterialObject(p)) := the mass of p\n", "mass(A)")
    trace.open()
    trace.answer("A/E1.mass/E2", "2 kg")
    trace.issue()
    view = build_hypothesis_set(trace.prediction_set())
    assert [(o.kind, o.name) for o in view.objects] == [("MaterialObject", "A")]
    assert len(view.members) == 1 and "MaterialObject(A)" in view.members[0].statement
    assert "Objects opened on the way (1)" in view.render()
    assert view.to_dict()["objects"][0]["kind"] == "MaterialObject"


def test_the_hypothesis_set_of_an_old_trace_is_as_it_was():
    view = build_hypothesis_set(build_prediction_set(
        member_list_demo.trace_object(member_list_demo.build_demo_simulator(), "A")
    ))
    assert "objects" not in view.to_dict()
    assert "Objects opened" not in view.render()


def test_a_question_can_make_the_object():
    trace = start("mass(MaterialObject(p)) := the mass of p\n", "mass(new MaterialObject('A'))")
    trace.open()
    assert trace.text == "{the mass of {MaterialObject(A)}}"


def test_a_photon_has_no_mass():
    trace = start("light = new Photon('light')\nmass(MaterialObject(p)) := the mass of p\n", "mass(light)")
    trace.open()
    assert "mass requires MaterialObject, got Photon" in trace.text
    assert trace.is_complete
    trace.issue()
    assert trace.prediction_set().issued[0].objects[0].only_ruled_out


def test_the_name_and_the_members_shown_are_dealt_with_like_headwords():
    dictionary = """
who := the thing on the spring
body = new MaterialObject(who)
m1 := first
m2 := second
pair = [m1, m2]
all := pair and body
"""
    trace = start(dictionary, "all")
    trace.open()
    place = "all/E6"
    trace.open(place, "pair")
    trace.open(place, "body")
    assert trace.places()[place].text == "{[m1,m2]} and {MaterialObject(who)}"
    assert not trace.is_complete
    trace.open(place, "m2")
    trace.leave(place, "m1", "who")
    assert trace.places()[place].text == "{[{m1},{second}]} and {MaterialObject({who})}"
    assert trace.is_complete
    trace.answer(place, "{m1} and the rest")
    with pytest.raises(ValueError, match="headwords"):
        trace.answer(place, "{m1} and {who}")


def test_each_object_of_a_wording_has_its_own_name_to_deal_with():
    dictionary = """
who := the block
other := the wall
b1 = new MaterialObject(who)
b2 = new MaterialObject(other)
near := true
f = b1 + (if near then b2 else b1)
"""
    trace = start(dictionary, "f")
    trace.open()
    trace.open("f/E6", "b1")
    assert [(p.name, p.text) for p in trace.places()["f/E6"].closed] == [("0.name", "who"), ("1.name", "other")]
    trace.open("f/E6", "who")
    assert trace.places()["f/E6"].text == "{MaterialObject({the block})} plus {MaterialObject(other)}"


def test_a_headword_left_without_braces_is_refused():
    trace = start("m := mass\nf := the m of it\n", "f")
    trace.open()
    trace.leave("f/E2")
    with pytest.raises(ValueError, match="braces"):
        trace.answer("f/E2", "its m")
    trace.answer("f/E2", "its {m}")


def test_a_call_no_entry_fits_is_left_and_not_opened():
    """With underscores the spelling tells whether an entry fits."""
    theory = Theory("t", [("sum_[]", "nothing"), ("f", "the sum_A of it")], writing="underscores")
    trace = ObjectTrace(theory, "f")
    trace.open()
    before = trace.to_dict()
    with pytest.raises(ValueError, match="no entry fits 'sum_A'"):
        trace.open("root/h0/E1")
    assert trace.to_dict() == before
    trace.leave("root/h0/E1")
    assert trace.is_complete


def test_with_underscores_if_is_a_word_like_any_other():
    entries = [("street", "if rain then wet otherwise dry"), ("rain", "it rains"), ("wet", "w"), ("dry", "d")]
    trace = ObjectTrace(Theory("t", entries, writing="underscores"), "street")
    trace.open()
    assert [p.text for p in trace.places()["root/h0/E0"].closed] == ["rain", "wet", "dry"]


def test_a_sign_in_the_text_is_not_a_place_for_a_headword():
    entries = [("m", "first"), ("f", "a □ b of m")]
    for theory in (Theory("t", entries, writing="underscores"), Theory("t", "m := first\nf := a □ b of m\n")):
        trace = ObjectTrace(theory, "f")
        trace.open()
        assert trace.text == "{a □ b of m}"
        place = next(p.place for p in trace.to_do())
        trace.open(place)
        assert trace.text == "{a □ b of {first}}"


def test_a_headword_may_be_called_root():
    trace = start("root := the start\nf := twice root\n", "f")
    trace.open()
    trace.open("f/E2", "root")
    trace.answer("root()/E1", "1")
    assert trace.text == "{twice {1}}"


def test_a_list_built_step_by_step_is_shown_step_by_step():
    trace = start("from(n) = [n | from(n + 1)]\nq := from(1)\n", "q")
    trace.open()
    trace.open("q/E2")
    assert trace.places()["q/E2"].text == "{[1|from(1 plus 1)]}"
    trace.open("q/E2", "from(1 plus 1)")
    assert trace.places()["q/E2"].text == "{[1,1 plus 1|from(1 plus 1 plus 1)]}"
    trace.open("q/E2", "1 plus 1")
    assert trace.places()["q/E2"].text == "{[1,{1 plus 1}|from(1 plus 1 plus 1)]}"


def test_a_hyphen_joins_and_a_minus_sign_does_not():
    entries = [("time", "the clock"), ("f", "the real-time value \u2212time")]
    by_brackets = start("".join(f"{h} := {d}\n" for h, d in entries), "f")
    by_underscores = ObjectTrace(Theory("t", entries, writing="underscores"), "f")
    for trace in (by_brackets, by_underscores):
        trace.open()
        wording, = [p for p in trace.places().values() if "real" in p.text and p.place != "root"]
        assert [part.text for part in wording.closed] == ["time"]


# ── Answers and their form ──────────────────────────────────────────


def test_a_match_waits_for_the_answer_it_needs():
    trace = start("g(0) := nothing left\ng(n) := n remain\ncount := the number of members\n", "g(count)")
    trace.open()
    # Not "g(n)" because the wording is not 0: its form is not known yet.
    assert trace.text == "g(count)"
    assert [(p.place, p.needed) for p in trace.to_do()] == [("count/E3", True)]
    trace.answer("count/E3", "0")
    assert trace.places()["root/h0"].candidates == (1, 2)
    trace.choose("root/h0", 1)
    assert trace.text == "{nothing left}"


def test_an_answer_that_is_a_list_can_be_matched():
    trace = start("total([]) := none\ntotal([m|r]) := m and total(r)\nset := the members\n", "total(set)")
    trace.open()
    trace.answer("set/E3", "[A:x,R:y]")
    assert trace.text == "{A:x and total([R:y])}"
    trace.open("root/h0/E2")
    trace.open("root/h0/E2/h1/E2")
    assert trace.text == "{A:x and {R:y and {none}}}"


def test_a_headword_left_unexpanded_has_no_form():
    trace = start("g(0) := zero\ng(n) := other\ncount := the number of things here\nthings := x\n", "g(count)")
    trace.open()
    trace.leave("count/E3")
    trace.answer("count/E3", "as many as {things}")
    assert trace.text == "g(count)" and [p.place for p in trace.to_do()] == ["count/E3"]
    trace.answer("count/E3", "7")
    assert trace.text == "{other}"


def test_the_names_inside_a_list_are_not_headwords():
    trace = start("gravity := pull\nset := the members\n", "set")
    trace.open()
    trace.answer("set/E2", "[A:gravity:A]")
    with pytest.raises(ValueError, match="gravity"):
        trace.answer("set/E2", "gravity and more")


def test_both_arguments_that_are_waited_for_can_be_worked_on():
    for entries in ("t(0, y) := one\nt(x, 0) := two\n", "t(x, 0) := two\nt(0, y) := one\n"):
        trace = start("a := first\nb := second\n" + entries, "t(a, b)")
        trace.open()
        assert {(p.text, p.needed) for p in trace.to_do()} == {("first", True), ("second", True)}


def test_a_condition_is_answered_with_true_or_false():
    trace = start("h := height\nfall = if h > 0 then drop else rest\ndrop := it drops\nrest := it rests\n", "fall")
    trace.open()
    trace.open("fall/E2/h0", "h")
    assert trace.text == "{if {height} is greater than 0 then drop otherwise rest}"
    condition = trace.answer("fall/E2/h0", "yes")
    assert [p.place for p in trace.to_do()] == ["fall/E2/h0"]
    trace.answer("fall/E2/h0", "true")
    assert trace.text == "{it drops}"
    trace.reopen(condition)
    trace.answer("fall/E2/h0", "false")
    assert trace.text == "{it rests}"


def test_a_condition_that_can_have_no_answer_stops_there():
    trace = start("A = new MaterialObject('A')\nf(MaterialObject(p)) = if p.mass then 1 else 2\n", "f(A)")
    trace.open()
    assert trace.is_complete and trace.to_do() == ()
    assert trace.text == "<open:unknown_form: A.mass>"


def test_a_counter_that_matches_as_it_is_written_needs_no_answer():
    trace = start("count := 0\ng(0) := none\ng([m|r]) := some\n", "g(count)")
    trace.open()
    assert trace.text == "{none}"
    assert all(c.kind != "meaning_preservation" for c in trace.prediction_set().predictions)


def test_the_next_value_of_a_counter_can_be_supplied():
    """A person does n + 1, with a call written with underscores as well."""
    entries = [("sum_n", "the part at n plus sum_n"), ("f", "sum_0")]
    trace = ObjectTrace(Theory("t", entries, writing="underscores"), "f")
    trace.open()
    trace.open("root/h0/E1")
    trace.supply("root/h0/E1/h0/E0", "sum_1")
    assert trace.text == "{{the part at 0 plus {the part at 1 plus sum_1}}}"
    said, = [c for c in trace.prediction_set().predictions if c.kind == "supplied_input"]
    assert (said.evidence.stimulus, said.evidence.response) == ("sum_0", "sum_1")


def test_a_supplied_call_is_shown_while_its_entry_is_not_chosen():
    entries = [("mass_p", "what the scale says of p"), ("mass_p", "the count of p"), ("f", "the mass")]
    trace = ObjectTrace(Theory("t", entries, writing="underscores"), "f")
    trace.open()
    trace.supply("root/h0/E2", "mass_A")
    assert trace.text == "{the mass_A}"
    trace.choose("root/h0/E2/h0", 0)
    assert trace.text == "{the {what the scale says of A}}"


def test_two_answers_in_a_row_are_both_behind_the_result():
    trace = start("f := 2 kg times 5 m/s^2 plus 3 N\n", "f")
    trace.open()
    trace.answer("f/E1", "12 N plus 3 N")
    trace.answer("f/E1", "15 N")
    trace.issue()
    members = [m.statement for m in build_hypothesis_set(trace.prediction_set()).members]
    assert members == [
        "What is meant by '2 kg times 5 m/s^2 plus 3 N' is not the same as what is meant by '12 N plus 3 N'.",
        "What is meant by '12 N plus 3 N' is not the same as what is meant by '15 N'.",
    ]


def test_a_wording_can_be_answered_over_one_that_is_not():
    """The braces spec leaves the order of reduction free."""
    trace = start("force = mass * acc\nmass := the reading\nacc := the second derivative\n", "force")
    trace.open()
    trace.open("force/E1", "mass")
    trace.open("force/E1", "acc")
    trace.answer("force/E1", "10 N")
    assert trace.text == "{10 N}"
    # Answering inside changes the wording it was given for.
    trace.answer("mass/E2", "2 kg")
    assert trace.text == "{{2 kg} times {the second derivative}}"


# ── Corrections ─────────────────────────────────────────────────────


def test_correcting_the_members_sets_their_forces_aside():
    """The wording of a force does not show which list led to it."""
    trace = work(start(FORCE, "net-force(block)"), FORCE_ANSWERS)
    given = next(n for n, act in trace.standing().items() if act.text == "[A:spring:s1,A:gravity:A]")
    trace.reopen(given)
    trace.answer(at(trace, "the interactions of {MaterialObject(A)}"), "[A:gravity:A,A:spring:s1]")
    texts = [act.text for act in trace.standing().values() if act.kind == "answer"]
    assert "20 N" not in texts and "-5 N" not in texts
    # What did not rest on the list still stands.
    assert "0 N" in texts and trace.places()[at(trace, "the haze on {MaterialObject(A)}")].answers == ("0 N",)


def test_an_answer_does_not_pass_from_one_object_to_another():
    dictionary = """
body [a] = new MaterialObject('A')
body [b] = new Photon('A')
position(PointParticle(p)) := where it is
"""
    trace = start(dictionary, "position(body)")
    trace.open()
    chosen = trace.choose("body", 1)
    trace.answer(at(trace, "where it is"), "at 3 m")
    trace.reopen(chosen)
    trace.choose("body", 2)
    assert trace.text == "{where it is}"
    result = trace.prediction_set()
    assert [o.kind for o in result.objects] == ["Photon", "PointParticle"]
    assert "MaterialObject" in {o.kind for o in result.objects_in_history}


def test_a_choice_is_not_kept_for_entries_nobody_compared():
    trace = start("law(x, 1) := first\nlaw(1, y) := second\nlaw(2, y) := third\nk := the case\n", "law(k, 1)")
    trace.open()
    one = trace.answer("k/E4", "1")
    trace.choose("root/h0", 1)
    trace.reopen(one)
    trace.answer("k/E4", "2")
    place = trace.places()["root/h0"]
    assert (place.candidates, place.chosen) == ((1, 3), None)


def test_what_was_done_inside_a_value_goes_with_it():
    """A member of a list is there because of the headword that was opened."""
    trace = start("m := first\npair = [m]\nother := the rest\nf := pair and other\n", "f")
    trace.open()
    opened = trace.open("f/E4", "pair")
    left = trace.leave("f/E4")
    assert trace.places()["f/E4"].text == "{[{m}]} and {other}"
    back = trace.reopen(opened)
    # The two were left in one act, so it goes as a whole.
    assert trace.set_aside == {opened: back, left: back}
    trace.open("f/E4", "pair")
    assert trace.places()["f/E4"].text == "{[m]} and other" and not trace.is_complete


def test_leaving_a_member_rests_on_the_answer_that_made_it_one():
    trace = start("m := first\nn := second\npick(1) = [m]\npick(2) = [n]\nk := 1\n", "pick(k)")
    trace.open()
    answer = trace.answer("k/E5", "2")
    trace.leave("root", "n")
    trace.reopen(answer)
    assert trace.text == "{[m]}" and not trace.is_complete


def test_what_was_done_in_the_rest_of_a_list_goes_with_it():
    trace = start("from(n) = [n | from(n + 1)]\nq := from(1)\n", "q")
    trace.open()
    trace.open("q/E2")
    rest = trace.open("q/E2", "from(1 plus 1)")
    trace.open("q/E2", "1 plus 1")
    trace.reopen(rest)
    assert trace.set_aside == {2: 4, 3: 4}
    trace.open("q/E2", "from(1 plus 1)")
    assert trace.places()["q/E2"].text == "{[1,1 plus 1|from(1 plus 1 plus 1)]}"


@pytest.mark.parametrize("again", ["[A:y,A:x]", "[A:x,A:y]"])
def test_a_new_answer_sets_aside_what_was_done_under_the_former_one(again):
    """Also when it says the same: it was given again for a reason of its own."""
    dictionary = """
total([]) := none
total([m|r]) := force(m) and total(r)
force(A:x) := the force of this member
set := the members
"""
    trace = start(dictionary, "total(set)")
    trace.open()
    first = trace.answer("set/E4", "[A:x,A:y]")
    trace.open("root/h0/E2", "0")
    trace.answer("root/h0/E2/h0/E3", "20 N")
    second = trace.answer("set/E4", again)
    assert trace.set_aside == {2: second, 3: second} and first in trace.standing()
    assert "20 N" not in trace.text
    # Nothing comes back by itself.
    trace.reopen(second)
    assert trace.text == "{force(A:x) and total([A:y])}"


def test_a_place_reached_in_two_ways_stays_while_one_of_them_stands():
    trace = start("k := the case\nf := k\ng := k\nq := f or g\n", "q")
    trace.open()
    trace.open("q/E4", "f")
    one = trace.open("f/E2")
    trace.open("q/E4", "g")
    two = trace.open("g/E3")
    answer = trace.answer("k/E1", "7")
    trace.reopen(one)
    assert answer in trace.standing() and trace.text == "{{k} or {{7}}}"
    trace.reopen(two)
    assert answer not in trace.standing()


def test_current_steps_rest_on_current_steps_only():
    dictionary = """
A = new MaterialObject('A')
mass(MaterialObject(p)) := the mass of p
q := A by mass(A)
"""
    trace = start(dictionary, "q")
    trace.open()
    opened = trace.open("q/E3", "A", by=CAN)
    trace.open("q/E3", "mass(A)")
    trace.answer("A/E1.mass/E2", "2 kg")
    trace.reopen(opened)
    result = trace.prediction_set()
    current = set(result.current_prediction_ids)
    assert all(set(c.evidence.dependencies) <= current for c in result.predictions if c.id in current)
    # What made the object is behind what was read from it.
    made, = [c.id for c in result.predictions if c.evidence.stimulus == "A"]
    read, = [c for c in result.predictions if c.evidence.stimulus == "A.mass"]
    assert made in read.evidence.dependencies


@pytest.mark.parametrize("last, stands", [(3, "x1"), (2, "x")])
def test_of_repeated_answers_one_can_be_taken_back(last, stands):
    trace = start("f := the reading\n", "f")
    trace.open()
    for text in ("x", "x", "y"):
        trace.answer("f/E1", text)
    trace.reopen(last)
    assert trace.text == "{x}"
    assert sorted(n for n in trace.standing()) == list(range(last))
    trace.reopen(1)
    assert trace.text == "{the reading}" and list(trace.standing()) == [0]


def test_a_known_mistake_does_not_come_back():
    trace = start("force = mass * acc\nmass := the reading\nacc := the second derivative\n", "force")
    trace.open()
    trace.open("force/E1", "mass")
    trace.open("force/E1", "acc")
    trace.answer("acc/E3", "5 m/s^2")
    two = trace.answer("mass/E2", "2 kg")
    trace.answer("force/E1", "12 N")
    trace.reopen(two)
    three = trace.answer("mass/E2", "3 kg")
    trace.reopen(three)
    trace.answer("mass/E2", "2 kg")
    assert trace.text == "{{2 kg} times {5 m/s^2}}"
    assert "12 N" in {c.evidence.response for c in trace.prediction_set().predictions}


def test_an_issued_result_keeps_what_it_rested_on():
    dictionary = """
A = new MaterialObject('A')
force(p) := mass(p) by five
mass(MaterialObject(p)) [scale] := the mass of p by scale
mass(MaterialObject(p)) [count] := the mass of p by count
"""
    trace = start(dictionary, "force(A)")
    trace.open()
    trace.open("root/h0/E2")
    chosen = trace.choose("A/E1.mass", 3)
    trace.answer(at(trace, "the mass of {MaterialObject(A)} by scale"), "2")
    trace.issue()
    before = trace.prediction_set().issued[0]
    trace.reopen(chosen)
    trace.choose("A/E1.mass", 4)
    trace.answer(at(trace, "the mass of {MaterialObject(A)} by count"), "3")
    trace.issue()
    result = trace.prediction_set()
    assert result.issued[0] == before
    ids = {c.id for c in result.predictions}
    assert set(before.prediction_ids) <= ids
    first, second = (build_hypothesis_set(result, i.id) for i in result.issued)
    assert {t.entry_index for t in first.theory} == {1, 2, 3}
    assert {t.entry_index for t in second.theory} == {1, 2, 4}


def test_an_earlier_state_can_be_worked_from_again_without_losing_history():
    trace = start("f := the reading\n", "f")
    trace.open()
    numbers = []
    for text in ("1 N", "2 N", "3 N"):
        numbers.append(trace.answer("f/E1", text))
        if text != "3 N":
            trace.reopen(numbers[-1])
    said = [c.evidence.response for c in trace.prediction_set().predictions if c.kind == "meaning_preservation"]
    assert said == ["1 N", "2 N", "3 N"]
    assert trace.set_aside == {1: 2, 3: 4}
    with pytest.raises(ValueError, match="does not stand"):
        trace.reopen(numbers[0])


# ── Refusals change nothing ─────────────────────────────────────────


def test_a_value_never_answers_a_bare_headword():
    trace = start("f := mass by acc\nmass := m\nacc := a\n", "f")
    with pytest.raises(ValueError, match="still has headwords"):
        trace.answer("root", "10 N")
    trace.open()
    with pytest.raises(ValueError, match="mass, acc"):
        trace.answer("f/E1", "10 N")


def test_a_loop_is_refused_and_can_be_left():
    trace = start("a := b plus one\nb := a plus one\n", "a")
    trace.open()
    trace.open("a/E1")
    before = trace.to_dict()
    with pytest.raises(ValueError, match="need itself"):
        trace.open("b/E2")
    assert trace.to_dict() == before
    trace.leave("b/E2")
    assert trace.text == "{{{a} plus one} plus one}"


def test_too_deep_is_not_called_a_loop():
    trace = start("d(n) = d(n)\nq := d(1)\n", "q", max_depth=20)
    trace.open()
    before = trace.to_dict()
    with pytest.raises(RuntimeError, match="more than 20 entries"):
        trace.open("q/E2")
    assert trace.to_dict() == before
    # The limit is part of what is saved.
    assert ObjectTrace.from_dict(json.loads(json.dumps(before))).max_depth == 20


@pytest.mark.parametrize("act, message", [
    (lambda t: t.open("nowhere"), "no place"),
    (lambda t: t.open("root", "7"), "not closed there"),
    (lambda t: t.answer("root", "  "), "needs some text"),
    (lambda t: t.choose("root", 1), "is a wording"),
    (lambda t: t.reopen(5), "does not stand"),
    (lambda t: t.issue(), "open headwords"),
    (lambda t: t.supply("root", "f(1)"), "brackets"),
])
def test_what_cannot_be_done_is_refused(act, message):
    trace = start("f := x\n", "f")
    before = trace.to_dict()
    with pytest.raises(ValueError, match=message):
        act(trace)
    assert trace.to_dict() == before


# ── The record ──────────────────────────────────────────────────────


def test_who_answered():
    dictionary = """
A = new MaterialObject('A')
mass(MaterialObject(p)) [scale] := the mass of p by scale
mass(MaterialObject(p)) [count] := the mass of p by count
"""
    trace = start(dictionary, "mass(A)", by=CAN)
    trace.open(by=CAN)
    trace.choose("A/E1.mass", 2, by=AI)
    trace.answer("A/E1.mass/E2", "2 kg", by=CALC)
    trace.issue(by=CAN)
    result = trace.prediction_set()
    said = {(c.kind, c.evidence.stimulus): c.by for c in result.predictions}
    assert said == {
        ("normalization", "mass(A)"): CAN,
        # Nobody asked for A: the entries for mass need to know what it is.
        ("entry_application", "A"): EVALUATOR,
        ("entry_application", "A.mass"): AI,
        ("meaning_preservation", "the mass of {MaterialObject(A)} by scale"): CALC,
    }
    assert result.issued[0].by == CAN
    assert build_hypothesis_set(result).answered_by() == {"AI 'assistant'": 1, "tool 'calculator'": 1}


COUNTED = """
A := the body
g(0) := nothing
g([]) := empty
count := the number
mass(p) [scale] := by scale
mass(p) [count] := by count
q := g(count) of mass(A) by count
"""


def by_whom(trace, kind="entry_application"):
    result = trace.prediction_set()
    return {c.evidence.stimulus: c.by for c in result.predictions
            if c.kind == kind and c.id in result.current_prediction_ids}


@pytest.mark.parametrize("opened_first", [True, False])
def test_a_step_is_by_whoever_opened_it_also_when_it_had_to_wait(opened_first):
    trace = start(COUNTED, "q")
    trace.open(by=CAN)
    steps = [lambda: trace.open("q/E7", "count", by=AI), lambda: trace.answer("count/E4", "0", by=AI),
             lambda: trace.open("q/E7", "g(count)", by=CAN)]
    if opened_first:
        steps.reverse()
        steps[1:] = [steps[2], steps[1]]
    for step in steps:
        step()
    assert by_whom(trace)["g(count)"] == CAN
    # Asked for nothing but g(count), the evaluator opens the count to match it.
    assert by_whom(trace)["count"] == (EVALUATOR if opened_first else AI)


def test_an_entry_that_fits_for_another_reason_is_another_step():
    trace = start("g(0) := nothing\ng(n) := n left\nk := the count\n", "g(k)")
    trace.open()
    trace.answer("k/E3", "7")
    trace.answer("k/E3", "8")
    result = trace.prediction_set()
    before, after = [c for c in result.predictions if c.evidence.stimulus == "g(k)" and c.kind == "entry_application"]
    assert before.id in result.historical_prediction_ids and after.id in result.current_prediction_ids
    assert set(before.evidence.dependencies) < set(after.evidence.dependencies)


def test_a_choice_made_again_is_by_whoever_made_it_again():
    trace = start(COUNTED, "q")
    trace.open()
    trace.open("q/E7", "mass(A)", by=CAN)
    choice = trace.choose("q/E7/h1", 5, by=CAN)
    trace.reopen(choice)
    trace.choose("q/E7/h1", 5, by=AI)
    assert by_whom(trace)["mass(A)"] == AI
    every = [c.by for c in trace.prediction_set().predictions if c.evidence.stimulus == "mass(A)"]
    assert every == [CAN, AI]


def test_an_answer_rests_on_the_entries_its_objects_came_through():
    dictionary = """
A = new MaterialObject('A')
same := A
weigh(MaterialObject(p)) := weigh what is called p
"""
    trace = start(dictionary, "weigh(same)")
    trace.open()
    trace.open("same/E2")
    trace.answer("root/h0/E3", "5 kg")
    by_id = {c.id: c for c in trace.prediction_set().predictions}
    answer, = [c for c in by_id.values() if c.kind == "meaning_preservation"]
    assert {by_id[i].evidence.stimulus for i in answer.evidence.dependencies} == {"A", "same"}


def test_what_one_step_rested_on():
    trace = work(start(FORCE, "net-force(block)"), FORCE_ANSWERS)
    result = trace.prediction_set()
    by_id = {c.id: c for c in result.predictions}
    total = next(c for c in result.predictions if c.evidence.stimulus == "{20 N} plus {-5 N}")
    behind = {by_id[i].evidence.response for i in total.evidence.dependencies}
    assert {"20 N", "-5 N", "false"} <= behind and "15 N" not in behind


def test_a_value_opened_twice_is_answered_once():
    trace = start("m := the mass\nf := m and m\n", "f")
    trace.open()
    trace.open("f/E2", "0")
    trace.open("f/E2", "1")
    trace.answer("m/E1", "2 kg")
    assert trace.places()["f/E2"].text == "{2 kg} and {2 kg}"
    assert sum(c.kind == "meaning_preservation" for c in trace.prediction_set().predictions) == 1
    # Used at one place, twice.
    assert trace.prediction_set().shared == ()


def test_a_value_used_at_more_than_one_place_is_listed_with_its_users():
    trace = start("m := the mass\nf := m\ng := half of m\nq := f and g and m\n", "q")
    trace.open()
    for part in "012":
        trace.open("q/E4", part)
    trace.open("f/E2")
    trace.open("g/E3")
    trace.answer("m/E1", "2 kg")
    used, = trace.prediction_set().shared
    assert (used.place, used.value, set(used.used_at)) == ("m/E1", "2 kg", {"q/E4", "f/E2", "g/E3"})


def test_what_the_contribution_sum_worked_out_once():
    trace = work(start(FORCE, "net-force(block)"), FORCE_ANSWERS)
    trace.issue()
    shared = trace.prediction_set().shared
    assert trace.prediction_set().issued[0].shared == shared
    assert [(s.value, len(s.used_at)) for s in shared] == [("[A:spring:s1,A:gravity:A]", 3), ("1", 3)]
    assert shared[0].place == "block/E1.set/E7"
    assert all(place in trace.places() or place.endswith("a1") for s in shared for place in s.used_at)


def test_classifications_are_added_and_unknown_ones_refused():
    trace = start("f := x\n", "f")
    trace.open()
    noted = trace.prediction_set({"P1": Classification("law")})
    assert noted.predictions[1].classification.category == "law"
    with pytest.raises(ValueError, match="P9"):
        trace.prediction_set({"P9": Classification("law")})


@pytest.mark.parametrize("make", [
    lambda: springs("A"),
    lambda: work(start(FORCE, "net-force(block)", by=CAN), FORCE_ANSWERS),
])
def test_saving_and_loading(make):
    trace = make()
    last = max(n for n, act in trace.standing().items() if act.kind == "answer")
    trace.reopen(last, by=CAN)
    saved = json.loads(json.dumps(trace.to_dict()))
    assert ObjectTrace.from_dict(saved).to_dict() == saved
    changed = json.loads(json.dumps(saved))
    changed["record"]["predictions"][3]["statement"] = "something else"
    with pytest.raises(ValueError, match="does not give the saved record"):
        ObjectTrace.from_dict(changed)
    changed = json.loads(json.dumps(saved))
    changed["theory"]["kinds"] += "record Extra(x): size\n"
    with pytest.raises(ValueError, match="kinds_id"):
        ObjectTrace.from_dict(changed)


# ── The theory in its two parts ─────────────────────────────────────


def test_the_two_parts_refuse_each_others_lines():
    with pytest.raises(ValueError, match="kept apart"):
        Theory("t", "record M(p): mass\nmass(M(p)) := x\n")
    with pytest.raises(ValueError, match="not a kind"):
        Theory("t", "f := x\n", "mass(p) := x\n")


def test_each_part_has_its_own_identity():
    one = Theory("t", "f := x\n", "record M(p): mass\n")
    other_kinds = Theory("t", "f := x\n", "record M(p): mass, charge\n")
    assert one.dictionary_id == other_kinds.dictionary_id and one.kinds_id != other_kinds.kinds_id
    commented = Theory("t", "f := x\n", "# the kinds\nrecord M(p):  mass\n")
    assert one.kinds_id == commented.kinds_id
    assert Theory.from_vd("record M(p): mass\nf := x\n", "t").kinds_id == one.kinds_id


@pytest.mark.parametrize("text", [
    "[]", "[A:spring:s1,R:spring:s2]", "0", "-4", "007", "-0", "3 N", "1/2", "true", "10:30", "[a, b]", "x",
])
def test_a_value_reads_back_as_it_was_written(text):
    from vd_compiler.terms import display_term
    assert display_term(parse_value(text)) == text


# ── A part taken out of a value ─────────────────────────────────────


@pytest.mark.parametrize("dictionary, question, answer, reads", [
    ("set := the members\nfirst([h|t]) = h\n", "first(set) kg", "[2,3]", "{2} kg"),
    ("set := the members\nafter([h|t]) = t\nsee(x) := look at x\n", "see(after(set))", "[1,2]", "{look at {[2]}}"),
    ("set := the member\nin(T:x) = x\n", "in(set) kg", "T:5", "{5} kg"),
    ("set := the members\nfirst([h|t]) = h\nf = if first(set) then 1 else 2\n", "say f", "[yes,no]",
     "say {if {yes} then 1 otherwise 2}"),
])
def test_a_part_of_an_answer_reads_as_that_part(dictionary, question, answer, reads):
    trace = start(dictionary, question)
    trace.open()
    while "set/E1" not in trace.places():
        place = trace.to_do()[0]
        trace.open(place.place, place.closed[0].name)
    trace.answer("set/E1", answer)
    while trace.to_do() and trace.to_do()[0].closed:
        place = trace.to_do()[0]
        trace.open(place.place, place.closed[0].name)
    assert trace.text == reads
    if "if" not in reads:
        trace.issue()
        assert trace.prediction_set().issued[0].result == reads


def test_a_part_of_a_list_that_is_written_as_a_definition_reads_as_that_part():
    trace = start("set := [1,2]\nfirst([h|t]) = h\nall([h|t]) := all of h\nsame = set\n", "first(set) by same")
    trace.open("root", "0")
    trace.open("root", "1")
    assert trace.text == "{1} by {[1,2]}"


def test_a_slot_over_an_object_that_is_not_known_yet_waits_for_it():
    kinds = KINDS + "record Free(p) extends PointParticle: motion\n"
    trace = start("b := some particle\nA = new MaterialObject('A', base = b)\n", "A.position", kinds)
    trace.open()
    assert trace.text == "A.position" and not trace.is_complete
    assert [p.place for p in trace.to_do()] == ["b/E1"]
    with pytest.raises(ValueError):
        trace.issue()
    trace = start("""
c := it is free
b = if c then new Free('B', position = 5) else new PointParticle('B', position = 6)
A = new MaterialObject('A', base = b)
at(p) := at p.position
""", "at(A)", kinds)
    trace.open()
    trace.open("root/h0/E4", "A.position")
    assert trace.text == "{at A.position}"
    trace.answer("c/E1", "false")
    assert trace.text == "{at {6}}" and trace.is_complete


# ── What an act on a part rests on ──────────────────────────────────


@pytest.mark.parametrize("dictionary, part", [
    ("f = [a | pick(k)]\npick(1) = [b]\npick(2) = [c]\n", "pick(k)"),
    ("f = [a, pick(k)]\npick(1) = [b]\npick(2) = [c]\n", "pick(k)"),
    ("f = [a, T:pick(k)]\npick(1) = [b]\npick(2) = [c]\n", "pick(k)"),
])
@pytest.mark.parametrize("deal", ["open", "leave"])
def test_what_was_done_to_a_member_goes_when_what_gave_the_member_changes(dictionary, part, deal):
    trace = start(dictionary + "k := the case\na := one\nb := two\nc := three\n", "f")
    trace.open()
    trace.open("root", part)
    trace.answer("k/E4", "1")
    kept = trace.leave("root", "a")
    done = getattr(trace, deal)("root", "b")
    changed = trace.answer("k/E4", "2")
    assert trace.set_aside == {done: changed}
    assert kept in trace.standing()
    assert "c" in trace.text and "{c}" not in trace.text and not trace.is_complete


@pytest.mark.parametrize("rest", ["A:c", "new MaterialObject(c)"])
def test_an_act_can_be_taken_back_when_the_rest_of_a_list_is_not_a_list(rest):
    trace = start(f"l = [a | b]\nb = {rest}\na := one\nc := two\n", "l")
    trace.open()
    second = trace.open("root", "b")
    third = trace.open("root", "c")
    trace.reopen(second)
    assert set(trace.set_aside) == {second, third}
    assert trace.text == "{[a|b]}"


def test_using_a_list_does_not_rest_on_what_was_done_where_it_is_shown():
    trace = start("members := pair\npair = [m0]\nf([h|t]) := the start\nm0 := first\n", "f(members)")
    trace.open()
    trace.open("members/E1", "0")
    entry = [c.id for c in trace.prediction_set().predictions if c.evidence.stimulus == "f(members)"]
    looked = trace.open("members/E1", "m0")
    result = trace.prediction_set()
    assert [c.id for c in result.predictions if c.evidence.stimulus == "f(members)"] == entry
    assert entry[0] in result.current_prediction_ids
    trace.answer("root/h0/E3", "ok")
    inside = trace.answer("m0/E4", "1")
    trace.reopen(looked)
    assert set(trace.set_aside) == {looked, inside} and trace.text == "{ok}"


def test_using_a_list_does_not_rest_on_what_was_done_where_another_wording_shows_it():
    trace = start("members := pair\npair = [m0]\nf([h|t]) := the start\ng := see members\nm0 := first\nq := f(members) and g\n", "q")
    trace.open()
    trace.open("q/E6", "0")
    trace.open("q/E6", "1")
    trace.open("members/E1")
    trace.open("g/E4")
    trace.answer("q/E6/h0/E3", "ok")
    looked = trace.open("members/E1", "m0")
    trace.answer("m0/E5", "1")
    said = trace.answer("g/E4", "seen")
    behind = {c.evidence.response: set(c.evidence.dependencies) for c in trace.prediction_set().predictions}
    opened = {c.id for c in trace.prediction_set().predictions if c.evidence.stimulus == "m0"}
    assert behind["seen"] & opened and not behind["ok"] & opened
    trace.reopen(looked)
    assert said in trace.set_aside and "{ok}" in trace.text


def test_using_a_member_does_not_rest_on_how_another_wording_shows_it():
    trace = start("""
l = [m0]
m0 := pair
pair = [x]
x := first
g([[h|t]|u]) := deep
say := see l
r := about g(l)
""", "r by say")
    trace.open("root", "0")
    trace.open("root", "1")
    trace.open("r/E7")
    trace.open("m0/E2")
    trace.open("say/E6")
    trace.open("say/E6", "m0")
    trace.leave("m0/E2", "x")
    trace.answer("r/E7", "used")
    trace.answer("say/E6", "shown")
    by_id = {c.id: c for c in trace.prediction_set().predictions}
    left, = [c.id for c in by_id.values() if "left unexpanded" in c.statement]
    rests = {c.evidence.response: c.evidence.dependencies for c in by_id.values()}
    assert left in rests["shown"] and left not in rests["used"]
    assert "m0" in {by_id[i].evidence.stimulus for i in rests["used"]}


def test_using_a_wording_that_was_answered_rests_on_the_answer():
    trace = start("m := n\nn := x\nf([h|t]) := the start\n", "f(m)")
    trace.open()
    trace.leave("m/E1")
    trace.answer("m/E1", "[A:x]")
    by_id = {c.id: c for c in trace.prediction_set().predictions}
    entry = [c for c in by_id.values() if c.evidence.stimulus == "f(m)"][-1]
    assert "[A:x]" in {by_id[i].evidence.response for i in entry.evidence.dependencies}


def test_an_answer_rests_on_what_was_done_inside_what_it_was_shown():
    trace = start("members := pair\npair = [m0]\nm0 := first\nq := see members\n", "q")
    trace.open()
    trace.open("q/E4")
    trace.open("members/E1")
    trace.open("members/E1", "m0")
    trace.answer("m0/E3", "1")
    said = trace.answer("q/E4", "seen")
    again = trace.answer("m0/E3", "1")
    assert trace.set_aside == {said: again}


def test_a_result_that_is_a_list_rests_on_what_was_done_with_its_members():
    trace = start("l = [a]\na := x\n", "l")
    trace.open()
    trace.leave("root", "a")
    trace.issue()
    result = trace.prediction_set()
    left, = [c.id for c in result.predictions if c.kind == "unexpanded_reading" or "left unexpanded" in c.statement]
    assert left in result.issued[0].prediction_ids and left in result.current_prediction_ids


def test_a_condition_that_cannot_be_settled_names_the_value_as_it_is_written():
    trace = start("n := thing\nl = [n, 1]\nfirst([h|t]) := see h\nsure = if l then 1 else 2\n", "first(l) by sure")
    trace.open("root", "0")
    trace.open("root/h0/E3")
    trace.open("root", "1")
    assert "<open:unknown_form: [n,1]>" in trace.text


def test_an_answer_rests_on_the_object_whose_slot_it_was_shown():
    trace = start("w := weight\nA = new MaterialObject('A', mass = 5, set = w)\nsee(MaterialObject(p, mass = m)) := look at m\nsay(MaterialObject(p, set = m)) := look at m\n", "see(A) by say(A)")
    trace.open("root", "0")
    trace.answer("root/h0/E3", "a view")
    trace.open("root", "1")
    trace.open("root/h1/E4")
    trace.answer("root/h1/E4", "another")
    by_id = {c.id: c for c in trace.prediction_set().predictions}
    behind = {
        c.evidence.response: {by_id[i].evidence.stimulus for i in c.evidence.dependencies} for c in by_id.values()
    }
    assert "A" in behind["a view"]
    assert {"A", "w"} <= behind["another"]


def test_everything_that_read_a_slot_goes_when_what_it_was_made_over_changes():
    # Whether q may stand under o is told only by what q was made over.
    trace = start("""
c := it is light
w := a word
q = new Y('q', base = if c then new P('k') else new P('j'), y = 7)
o = new M('o', base = q)
a(7) := first w
b(7) := second w
""", "see a(o.y) next b(o.y)", """
record R(p): r
record P(p) extends R: x
record M(p) extends P: m
record Y(p) extends R: y
""")
    trace.open("root", "0")
    trace.answer("c/E1", "true")
    trace.open("root", "1")
    result = trace.prediction_set()
    rests = {c.evidence.stimulus: c.evidence.dependencies for c in result.predictions if c.kind == "entry_application"}
    assert rests["a(o.y)"] == rests["b(o.y)"] != ()
    done = {trace.leave(place, "w") for place in ("root/h0/E5", "root/h1/E6")}
    again = trace.answer("c/E1", "true")
    assert done <= set(trace.set_aside) and {trace.set_aside[n] for n in done} == {again}


# ── What an object and a value were used for ────────────────────────


def test_an_object_that_a_fitting_entry_used_is_not_only_ruled_out():
    source = "A = new MaterialObject('A')\nf(0, MaterialObject(p)) := one\nf(x, 0) := two\n"
    trace = start(source, "f(0, A) by f(A, 0)")
    trace.open("root", "0")
    trace.open("root", "1")
    used, = trace.prediction_set().objects
    assert not used.only_ruled_out
    assert {r.place for r in used.recoveries} == {"root/h0", "root/h1"}
    trace = start(source, "f(A, 0) by f(A, 0)")
    trace.open("root", "0")
    assert trace.prediction_set().objects[0].only_ruled_out


@pytest.mark.parametrize("written, place, value", [
    ("k = 7\n", "k/E1", "7"), ("k := 7\n", "k/E1", "7"), ("k = [1,2]\n", "k/E1", "[1,2]"), ("k = T:1\n", "k/E1", "T:1"),
])
def test_a_value_written_as_a_definition_is_shared_however_it_is_written(written, place, value):
    trace = start(written + "f := see k\ng := by k\n", "f by g")
    trace.open("root", "0")
    trace.open("root", "1")
    trace.open("f/E2")
    trace.open("g/E3")
    shared, = trace.prediction_set().shared
    assert (shared.place, shared.value, set(shared.used_at)) == (place, value, {"f/E2", "g/E3"})


def test_a_list_given_to_a_slot_is_shared_and_a_number_written_as_an_argument_is_not():
    trace = start("""
A = new MaterialObject('A', set = [1,2])
count([h|t]) := how many
first([h|t]) := the first
near(n) := near n
u := count(A.set) and near(2)
v := first(A.set) and near(2)
""", "u by v")
    trace.open("root", "0")
    trace.open("root", "1")
    for place in ("u/E5", "v/E6"):
        trace.open(place, "0")
        trace.open(place, "1")
    assert [(s.value, s.used_at) for s in trace.prediction_set().shared if s.value != "2"] == [
        ("[1,2]", ("u/E5/h0", "v/E6/h0")),
    ]
    assert "2" not in {s.value for s in trace.prediction_set().shared}


def test_two_demands_of_one_wording_are_two_places():
    trace = start("k := those\ncount([h|t]) := one\nfirst([h|t]) := two\n", "count(k) by first(k)")
    trace.open("root", "0")
    trace.open("root", "1")
    trace.answer("k/E1", "[A:x]")
    shared, = trace.prediction_set().shared
    assert (shared.place, shared.value, shared.used_at) == ("k/E1", "[A:x]", ("root/h0", "root/h1"))


@pytest.mark.parametrize("name, closed", [
    ("A:m", ("A:m",)), ("[m]", ("[m]",)), ("'z'", ()), ("[1,T:2]", ()), ("m", ("m",)),
])
def test_a_name_with_a_headword_in_it_is_dealt_with_before_a_result(name, closed):
    trace = start("m := the second\nbody(x) = new MaterialObject(x)\n", f"body({name})")
    trace.open()
    assert tuple(part.text for part in trace.places()["root"].closed) == closed
    assert trace.is_complete == (not closed)
    if closed:
        with pytest.raises(ValueError):
            trace.issue()


# ── Promises that had no test ───────────────────────────────────────


def test_true_is_not_the_number_one():
    trace = start("g(1) := one\ng(n) := other\nk := the case\n", "g(k)")
    trace.open()
    trace.answer("k/E3", "true")
    assert trace.text == "{other}"


def test_what_has_no_value_is_reported_before_what_waits():
    entries = "f(0, 0) := x\nf(m, n) := y\n", "f(0, n) := x\nf(m, 0) := y\n"
    outcomes = []
    for text in entries:
        trace = start("A = new MaterialObject('A')\nk := the case\n" + text, "f(k, A.mass)")
        trace.open()
        outcomes.append(trace.is_complete)
    # In the first, the second argument is looked at only once the first fits.
    assert outcomes == [False, True]


def test_what_was_done_on_a_side_rests_on_the_condition():
    trace = start("c := whether\nf = if c then p(1) else 2\np(n) := one\n", "f")
    trace.open()
    trace.answer("c/E1", "true")
    done = trace.answer("f/E2/h1/E3", "1")
    again = trace.answer("c/E1", "true")
    assert trace.set_aside == {done: again}


def test_reading_a_slot_that_was_given_rests_on_the_object():
    trace = start("A = new MaterialObject('A', mass = 5)\n", "A.mass")
    trace.open()
    result = trace.prediction_set()
    assert [(o.kind, o.name) for o in result.objects] == [("MaterialObject", "A")]
    assert {c.evidence.stimulus for c in result.predictions if c.id in result.current_prediction_ids} == {"A.mass", "A"}


def test_what_is_done_with_a_part_rests_on_the_answer_that_gave_the_whole():
    trace = start("first([h|t]) := see h\nout(T:x) := see x\nset := the members\ntag := the one\n", "first(set) by out(tag)")
    trace.open("root", "0")
    trace.open("root", "1")
    trace.answer("set/E3", "[a,b]")
    trace.answer("tag/E4", "T:c")
    trace.answer("root/h0/E1", "x")
    trace.answer("root/h1/E2", "y")
    by_id = {c.id: c for c in trace.prediction_set().predictions}
    behind = {c.evidence.response: {by_id[i].evidence.response for i in c.evidence.dependencies} for c in by_id.values()}
    assert "[a,b]" in behind["x"] and "T:c" in behind["y"]


def test_an_argument_opened_to_match_it_is_shown_open():
    trace = start("k := 0\nsay(x) := the x\nsay([]) := empty\n", "say(k)")
    trace.open()
    assert trace.text == "{the {0}}" and trace.is_complete


def test_an_entry_that_cannot_be_told_yet_is_not_recorded_as_ruled_out():
    trace = start("""
A = new MaterialObject('A')
mass(MaterialObject(p)) := the mass
k(MaterialObject(p, mass = 0)) := x
k(p) := y
""", "k(A)")
    trace.open()
    assert trace.text == "k(A)"
    assert "ruled-out" not in {r.what for o in trace.prediction_set().objects for r in o.recoveries}


def test_an_object_to_be_made_over_that_is_not_chosen_yet_is_waited_for():
    trace = start("""
b [one] = new PointParticle('B')
b [two] = new Free('B')
A = new MaterialObject('A', base = b)
k(Free(p)) := free
k(p) := any
""", "k(A)", KINDS + "record Free(p) extends PointParticle: motion\n")
    trace.open()
    assert [p.place for p in trace.to_do()] == ["b"] and trace.text == "k(A)"
    trace.choose("b", 2)
    assert trace.places()["root/h0"].candidates == (4, 5)


def test_a_step_is_by_the_first_of_those_who_opened_it():
    trace = start("""
A = new MaterialObject('A')
haze(MaterialObject(p)) := the haze
mass(MaterialObject(p, haze = 0)) := none
f(p) := see p.mass
g(p) := see p.mass
q := f(A) and g(A)
""", "q")
    trace.open()
    trace.open("q/E6", "0")
    trace.open("q/E6", "1")
    trace.open("q/E6/h0/E4", by=CAN)
    trace.answer("A/E1.haze/E2", "0")
    trace.open("q/E6/h1/E5", by=AI)
    trace.answer("A/E1.haze/E2", "0")
    steps = [c for c in trace.prediction_set().predictions if c.evidence.stimulus == "A.mass"]
    assert [c.by for c in steps] == [CAN, CAN]


def test_a_recovery_that_was_set_aside_from_an_object_that_is_still_open():
    trace = start("A = new MaterialObject('A')\ns(p) := see p.mass and p\n", "s(A)")
    trace.open()
    trace.open("root/h0/E2", "A")
    slot = trace.open("root/h0/E2", "A.mass")
    trace.reopen(slot)
    old, = trace.prediction_set().objects_in_history
    assert [(r.what, r.detail) for r in old.recoveries] == [("slot", "mass")]


def refused(trace, match, act, *args):
    before = trace.to_dict()
    with pytest.raises(ValueError, match=match):
        getattr(trace, act)(*args)
    assert trace.to_dict() == before


def test_each_refusal_says_why_and_changes_nothing():
    with pytest.raises(ValueError, match="needs a question"):
        start("f := x\n", "  ")
    trace = start("m [a] := one\nm [b] := two\nf := m and m\n", "m, f")
    trace.open("root", "m")
    refused(trace, "does not fit", "choose", "m", 3)
    trace.choose("m", 1)
    refused(trace, "reopen that first", "choose", "m", 2)
    trace.open("root", "f")
    refused(trace, "not enough to tell", "open", "f/E3", "m")
    refused(trace, "named twice", "leave", "f/E3", "0", "0")
    with pytest.raises(TypeError):
        trace.open("f/E3", "0", "1")  # one part at a time, and who does it is named
    trace.leave("f/E3")
    refused(trace, "nothing is closed", "leave", "f/E3")
    trace = start("A = new PointParticle('A')\n", "A.mass")
    trace.open()
    refused(trace, "has no value", "answer", "root", "5")


def test_a_supplied_call_must_be_fuller_and_fit_an_entry():
    trace = ObjectTrace(Theory("t", [("mass_p", "of p"), ("f", "the mass_A")], writing="underscores"), "f")
    trace.open()
    refused(trace, "fuller call", "supply", "root/h0/E1", "mass")
    trace = ObjectTrace(Theory("t", [("sum_[]", "nothing"), ("f", "the sum of it")], writing="underscores"), "f")
    trace.open()
    refused(trace, "no entry fits", "supply", "root/h0/E1", "sum_A")


@pytest.mark.parametrize("dictionary, act", [
    ("m [a] = m\nm [b] := two\n", ("choose", "m", 1)),
    ("m = if c then m else 2\nc := whether\n", ("answer", "c/E2", "true")),
])
def test_what_would_need_itself_can_be_left_once_it_is_closed_again(dictionary, act):
    trace = start(dictionary, "m")
    opened = trace.open()
    refused(trace, "set aside the act that opened it first", *act)
    trace.reopen(opened)
    trace.leave()
    assert trace.text == "{m}" and trace.is_complete


def test_an_issue_and_a_reopening_cannot_be_set_aside():
    trace = start("f := x\n", "f")
    opened = trace.open()
    refused(trace, "does not stand", "reopen", trace.issue())
    refused(trace, "does not stand", "reopen", trace.reopen(opened))


def test_a_changed_dictionary_or_another_version_is_not_loaded():
    trace = start("f := x\nunused := y\n", "f")
    trace.open()
    saved = json.loads(json.dumps(trace.to_dict()))
    saved["theory"]["dictionary"] += "another := z\n"
    with pytest.raises(ValueError, match="dictionary_id"):
        ObjectTrace.from_dict(saved)
    with pytest.raises(ValueError, match="version 1"):
        ObjectTrace.from_dict({**trace.to_dict(), "version": 2})


def test_what_a_kind_extends_is_part_of_the_kinds():
    one = Theory("t", "f := x\n", "record P(p): a\nrecord M(p) extends P: b\n")
    two = Theory("t", "f := x\n", "record P(p): a\nrecord M(p): b\n")
    assert one.kinds_id != two.kinds_id


def test_the_record_is_schema_8_and_says_whether_the_trace_is_complete():
    trace = start("f := x\n", "f")
    assert trace.prediction_set().to_dict()["schema_version"] == 8
    assert not trace.prediction_set().trace_complete
    trace.open()
    assert trace.prediction_set().trace_complete


def test_only_ruled_out_means_all_of_it_and_at_that_place():
    ruled = Recovery("a", "ruled-out", "M", "E1")

    def only(*others):
        return OpenedObject("o", "P", "A", (ruled, *others)).only_ruled_out

    assert only() and only(Recovery("a", "kind", "P", "E1"))
    assert not only(Recovery("b", "slot", "mass"))
    assert not only(Recovery("b", "slot", "mass", "E1"))
    assert not only(Recovery("a", "kind", "P", "E2"))


def test_the_objects_listed_are_those_of_the_issued_result():
    trace = start("body [a] = new MaterialObject('A')\nbody [b] = new Photon('L')\nf := see body\n", "f")
    trace.open()
    trace.open("f/E3")
    for number in (1, 2):
        chosen = trace.choose("body", number)
        trace.issue()
        if number == 1:
            trace.reopen(chosen)
    result = trace.prediction_set()
    kinds = [[o.kind for o in build_hypothesis_set(result, i).objects] for i in ("I0", "I1")]
    assert kinds == [["MaterialObject"], ["Photon"]]


def test_each_object_says_what_was_recovered():
    from hypothesis_set import _recovery_text
    said = {what: _recovery_text(Recovery("a", what, "d", "E1")) for what in (
        "kind", "ruled-out", "not-kind", "base", "slot", "no-slot", "name", "shown")}
    assert said == {
        "kind": "that it is a d, for E1", "ruled-out": "that it is not d, ruling out E1",
        "not-kind": "that it is not a d, which it had to be",
        "base": "the more general object it is made over, d", "slot": "its d", "no-slot": "that it has no d",
        "name": "its name, d", "shown": "shown in a wording",
    }
    assert _recovery_text(Recovery("a", "kind", "d")) == "that it is a d"


# ── What has no value, and what only shows it ───────────────────────


NO_VALUE = """
members := pair
pair = [m0, 1]
m0 = light.mass
light = new Photon('L')
f([h|t]) := the start
"""


def test_a_member_without_a_value_does_not_take_the_list_from_what_only_used_it():
    trace = start(NO_VALUE, "f(members)")
    trace.open()
    trace.open("members/E1")
    trace.answer(at(trace, "the start"), "ok")
    trace.open("members/E1", "m0")
    assert (trace.text, trace.set_aside) == ("{ok}", {})
    shows = trace.places()["members/E1"]
    assert shows.text == "{[{N/A (Photon(L) does not carry field 'mass')},1]}" and shows.stopped.startswith("N/A")
    with pytest.raises(ValueError, match="has no value"):
        trace.answer("members/E1", "a pair")


def test_a_result_that_is_a_list_has_no_value_when_a_member_opened_in_it_has_none():
    trace = start(NO_VALUE, "pair")
    trace.open()
    trace.open("root", "0.0")
    assert trace.text == "N/A (Photon(L) does not carry field 'mass')" and trace.is_complete


def test_a_wording_that_stopped_is_not_ready():
    trace = start(NO_VALUE + "k := m0\n", "see k by members")
    trace.open("root", "0")
    trace.open("k/E6")
    trace.open("root", "1")
    trace.open("members/E1")
    trace.open("members/E1", "m0")
    stopped = {p.place for p in trace.places().values() if p.stopped}
    assert stopped == {"root", "k/E6", "members/E1"}
    assert not any(trace.places()[place].ready for place in stopped)


@pytest.mark.parametrize("answer, missing", [("5", True), ("[2]", False)])
def test_a_result_that_stopped_rests_on_what_stopped_it(answer, missing):
    trace = start("l := pair\npair = [1 | b]\nb := the others\n", "see l")
    trace.open()
    trace.open("l/E1")
    trace.open("l/E1", "b")
    said = trace.answer("b/E3", answer)
    trace.issue()
    issued, = trace.prediction_set().issued
    assert ("not_a_list" in issued.result) is missing
    assert trace._claim_of_act[said] in issued.prediction_ids
    assert any("the others" in m.statement for m in build_hypothesis_set(trace.prediction_set(), "I0").members)


def test_a_result_without_a_value_lists_the_object_that_stopped_it():
    trace = start(NO_VALUE, "see members")
    trace.open()
    trace.open("members/E1")
    trace.open("members/E1", "m0")
    trace.issue()
    issued, = trace.prediction_set().issued
    assert issued.result.startswith("N/A") and [o.kind for o in issued.objects] == ["Photon"]
    assert len(issued.prediction_ids) == 5


@pytest.mark.parametrize("opened", [False, True])
def test_using_a_list_does_not_rest_on_the_name_of_a_member_that_is_only_shown(opened):
    trace = start("""
l := pair
pair = [body]
body [one] = new MaterialObject(who)
body [two] = new MaterialObject('B')
who := the block
f([h|t]) := the start
""", "f(l)")
    trace.open()
    trace.open("l/E1")
    trace.open("l/E1", "body")
    chosen = trace.choose("body", 3)
    if opened:
        trace.open("l/E1", "who")
    said = trace.answer("root/h0/E6", "ok")
    trace.issue()
    issued, = trace.prediction_set().issued
    assert issued.objects == ()
    trace.reopen(chosen)
    assert trace.text == "{ok}" and said not in trace.set_aside


@pytest.mark.parametrize("question", ["f(l) by l", "l by f(l)"])
def test_a_list_both_used_and_shown_is_relied_on_as_it_is_shown(question):
    trace = start("l := pair\npair = [A]\nA = new Photon(who)\nwho := the lamp\nf([h|t]) := the start\n", question)
    while closed := [p for p in trace.places().values() if p.kind == "wording" and p.closed]:
        trace.open(closed[0].place, closed[0].closed[0].name)
    trace.issue()
    obj, = trace.prediction_set().issued[0].objects
    assert {(r.place, r.what) for r in obj.recoveries} == {("root", "shown"), ("l/E1", "name")}


def test_a_value_shown_in_a_list_is_not_used_by_a_result_that_only_used_the_list():
    trace = start("l := pair\npair = [m0]\nm0 := the first\nf([h|t]) := the start\n", "f(l) by m0")
    trace.open("root", "0")
    trace.open("root", "1")
    trace.open("l/E1")
    trace.open("l/E1", "m0")
    trace.issue()
    result = trace.prediction_set()
    assert [(s.place, s.used_at) for s in result.shared] == [("m0/E3", ("l/E1", "root"))]
    assert result.issued[0].shared == ()


def test_the_wording_a_condition_waits_for_is_what_is_needed():
    trace = start("c := whether\ne := c\nf = if c then 1 else 2\nd = if e then 1 else 2\n", "see f by d")
    trace.open("root", "0")
    trace.open("root", "1")
    assert {p.place: p.needed for p in trace.to_do()} == {"c/E1": True, "e/E2": True}
    assert trace.text == "see {if {whether} then 1 otherwise 2} by {if {c} then 1 otherwise 2}"


def test_an_object_that_is_open_is_not_in_the_history_when_the_result_does_not_rest_on_it():
    trace = start("m0 = new Photon('A')\npair = [m0]\nmembers := pair\nf([h|t]) := the start\n", "f(members)")
    trace.open()
    trace.open("members/E3")
    opened = trace.open("members/E3", "m0")
    trace.issue()
    result = trace.prediction_set()
    assert [o.kind for o in result.objects] == ["Photon"] and result.objects_in_history == ()
    assert result.issued[0].objects == ()
    trace.reopen(opened)
    result = trace.prediction_set()
    assert result.objects == () and [o.kind for o in result.objects_in_history] == ["Photon"]


def test_a_value_used_at_two_places_is_shared_also_when_the_result_does_not_rest_on_both():
    trace = start("w := weight\nm0 := by w\npair = [m0]\nmembers := pair\nf([h|t]) := the w here\n", "f(members)")
    trace.open()
    trace.open("members/E4")
    trace.open("root/h0/E5")
    trace.open("members/E4", "m0")
    trace.open("m0/E2")
    trace.issue()
    result = trace.prediction_set()
    assert [(s.place, set(s.used_at)) for s in result.shared] == [("w/E1", {"m0/E2", "root/h0/E5"})]
    assert result.issued[0].shared == ()


@pytest.mark.parametrize("given, entries, users", [
    ("mass = 5", "f(MaterialObject(p, mass = m)) := see m\ng(MaterialObject(p, mass = m)) := by m\n",
     ("root/h0/E2", "root/h1/E3")),
    ("mass = 5", "f(MaterialObject(p, mass = 5)) := heavy\ng(MaterialObject(p, mass = 5)) := thick\n",
     ("root/h0", "root/h1")),
    ("set = [1, 2]", "f(MaterialObject(p, set = [h|t])) := some\ng(MaterialObject(p, set = [h|t])) := more\n",
     ("root/h0", "root/h1")),
    ("base = new PointParticle('B'), position = 5",
     "f(MaterialObject(p, position = 5)) := here\ng(MaterialObject(p, position = 5)) := there\n",
     ("root/h0", "root/h1")),
])
def test_a_value_given_to_a_slot_is_shared_however_the_slot_is_read(given, entries, users):
    trace = start(f"A = new MaterialObject('A', {given})\n{entries}", "f(A) by g(A)")
    trace.open("root", "0")
    trace.open("root", "1")
    shared, = trace.prediction_set().shared
    assert (shared.value, shared.used_at) == (given.rpartition("= ")[2].replace(" ", ""), users)


def test_what_took_a_member_out_of_an_answered_list_used_the_answer():
    trace = start("head([h|t]) = h\nl := the pair\nh = head(l)\nf := of h\n", "see h by f")
    trace.open("root", "0")
    trace.open("root", "1")
    trace.open("f/E4")
    trace.answer("l/E2", "[5,6]")
    assert trace.text == "see {5} by {of {5}}"
    shared, = trace.prediction_set().shared
    assert (shared.place, shared.value) == ("l/E2", "[5,6]") and {"root", "f/E4"} <= set(shared.used_at)


# ── Entries and questions of every form ─────────────────────────────


@pytest.mark.parametrize("mark", ["", " [wall]", " [entail]"])
def test_an_entry_is_a_wording_whatever_its_label(mark):
    trace = start(f"k := the case\nf{mark} := so k\n", "f")
    trace.open()
    assert trace.text == "{so k}" and not trace.is_complete
    trace.open("f/E2")
    trace.answer("f/E2", "done")
    assert trace.text == "{done}"
    assert EVALUATOR not in {c.by for c in trace.prediction_set().predictions}


@pytest.mark.parametrize("mark", ["", " [wall]", " [entail]"])
def test_an_entry_that_is_only_a_headword_passes_its_value_on_whatever_its_label(mark):
    trace = start(f"A = new MaterialObject('A')\nb{mark} := A\nf{mark} := j\nj := the thing\n"
                  "of(MaterialObject(p)) := it\n", "b by of(b) by f by j")
    while closed := [p for p in trace.places().values() if p.kind == "wording" and p.closed]:
        trace.open(closed[0].place, closed[0].closed[0].name)
    result = trace.prediction_set()
    assert [(s.place, s.used_at) for s in result.shared] == [
        ("b/E2", ("root/h1", "root")), ("j/E4", ("f/E3", "root"))]
    assert {(r.place, r.what) for r in result.objects[0].recoveries} == {("root/h1", "kind"), ("root", "shown")}


@pytest.mark.parametrize("question", ["if c then a otherwise b", "if c then a else b"])
def test_a_question_can_be_a_conditional(question):
    trace = start("c := whether\na := one\nb := two\n", question)
    assert trace.places()["root"].kind == "wording" and not trace.is_complete
    trace.answer("c/E1", "false")
    trace.issue()
    assert trace.prediction_set().issued[0].result == "two"


@pytest.mark.parametrize("name", ["p", "[p]", "R:p"])
def test_a_name_that_holds_an_object_with_a_closed_name_is_closed(name):
    trace = start(f"who := the thing\nA = new MaterialObject(who)\nwrap(MaterialObject(p)) = new Photon({name})\n"
                  "same(MaterialObject(q)) = q\nshut(q) = new Photon(same(q))\n", "wrap(A)")
    trace.open()
    assert not trace.is_complete
    with pytest.raises(ValueError, match="still has open headwords"):
        trace.issue()
    while trace.places()["root"].closed:
        trace.open("root", trace.places()["root"].closed[0].name)
    assert "{the thing}" in trace.text and trace.is_complete


def test_an_entry_that_names_a_slot_is_not_used_before_the_object_is_known():
    trace = start("""
A = new MaterialObject('A', base = b)
b [light] = new Photon('B')
b [bare] = new PointParticle('B')
g(MaterialObject(p, energy = x)) := it has energy
""", "g(A)")
    trace.open()
    assert not trace.is_complete and [(p.place, p.kind) for p in trace.to_do()] == [("b", "choice")]
    trace.choose("b", 2)
    assert trace.text == "{it has energy}"


@pytest.mark.parametrize("entry, reads", [
    ("each([h|t]) := now f(h)", "now {f(5)}"),
    ("each([h|t]) = [f(h)]", "{[{f(5)}]}"),
    ("each([h|t]) := now g(f(h))", "now {g(f(5))}"),
    ("each([h|t]) = on(f(h))\non(x) := now g(x)", "now {g(f(5))}"),
])
def test_an_answer_rests_on_the_answer_whose_value_a_headword_left_in_it_names(entry, reads):
    trace = start(f"l := the list\n{entry}\nf(x) := the pull of x\ng(x) := twice x\n", "see each(l)")
    trace.open()
    first = trace.answer("l/E1", "[5]")
    place = ("root/h0/E2/E3" if "on(x)" in entry else "root/h0/E2") if ":=" in entry else "root"
    trace.leave(place, "0" if ":=" in entry else "0.0")
    assert (reads if ":=" in entry else f"see {reads}") == trace.places()[place].text
    said = trace.answer(place, "done")
    claim = {c.id: c for c in trace.prediction_set().predictions}[trace._claim_of_act[said]]
    assert trace._claim_of_act[first] in claim.evidence.dependencies


def test_an_answer_does_not_rest_on_what_a_headword_left_in_it_comes_to():
    trace = start("l := the number\nof(0) := none\nof(x) := now g(x)\ng(x) := twice x\n", "see of(l)")
    trace.open()
    trace.answer("l/E1", "5")
    trace.leave("root/h0/E3", "0")
    said = trace.answer("root/h0/E3", "done")
    assert trace.places()["root/h0/E3"].text == "now {g(l)}"
    claim = {c.id: c for c in trace.prediction_set().predictions}[trace._claim_of_act[said]]
    assert len(claim.evidence.dependencies) == 1  # that g(l) is left unexpanded


def test_a_name_that_holds_an_object_with_a_plain_name_is_plain():
    trace = start("A = new MaterialObject('A')\nlit(MaterialObject(p)) = new Photon(p)\n", "lit(A)")
    trace.open()
    assert trace.text == "{Photon(MaterialObject(A))}" and trace.is_complete


def test_the_side_of_a_conditional_is_opened_by_the_evaluator():
    trace = start("l := pair\npair = [if c then k else z]\nc = true\nk = 7\nz = 8\n", "see l", by=CAN)
    trace.open(by=CAN)
    trace.open("l/E1", by=CAN)
    trace.open("l/E1", by=CAN)
    by = {c.evidence.stimulus: c.by for c in trace.prediction_set().predictions if c.kind == "entry_application"}
    assert by == {"l": CAN, "pair": CAN, "c": EVALUATOR, "k": EVALUATOR}


def test_an_answer_that_cannot_be_read_says_how_to_write_it():
    trace = start("g(x) := the pull of x\nf := the law\n", "f")
    trace.open()
    with pytest.raises(ValueError, match="written in backticks"):
        trace.answer("f/E2", "g(t) = 9")
    trace.answer("f/E2", "`g(t)` = 9")
    assert trace.text == "{`g(t)` = 9}"
