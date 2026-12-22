"""Weak head normal form in the evaluator: what is opened, when, and for what.

Contract of specs/2026-12-22-objects-by-need.md, section 5.2.
"""

from __future__ import annotations

from itertools import permutations

import pytest

from vd_compiler import AutoHandler, compile_dictionary
from vd_compiler.effects import PresentHandler
from vd_compiler.terms import (
    LONGEST_PRINTED, OpenDemand, RecordValue, Scalar, Tagged, TermList, Thunk, TooDeep, display_term, open_cell,
    serialize_term, whole,
)
from vd_compiler.vm import VDMachine


KINDS = """
record PointParticle(p): position
record MaterialObject(p) extends PointParticle: mass, charge
record FreeParticle(p) extends PointParticle: motion
"""


def run(source, *questions):
    """Evaluate, answering each wording ans1, ans2, ... Returns record and wordings."""
    asked = []

    def respond(wording, conditional, wall):
        asked.append(wording)
        return f"ans{len(asked)}"

    machine = VDMachine(compile_dictionary(source), PresentHandler(respond=respond))
    return machine.run(list(questions)).record, asked


def opened(record, question=0):
    """The objects behind an answer, as kind(name)."""
    return {f"{kind}({name})" for _, kind, name in record.questions[question].forced_constructors}


def opened_anywhere(record):
    return {s.value_display for s in record.steps.values() if s.kind == "construct"}


def recoveries(record):
    return [(r.what, r.detail, r.entry) for s in record.steps.values() for r in s.recovered]


def calculated(source, *questions):
    """The answers worked out by the calculator, for dictionaries of numbers."""
    record = VDMachine(compile_dictionary(source), AutoHandler()).run(list(questions)).record
    return [q.answer_display for q in record.questions]


# ── Closed until needed, and opened once ────────────────────────────


def test_an_object_that_nothing_needs_is_not_opened():
    record, asked = run(KINDS + "A = new MaterialObject('A')\nf(x) := a constant\n", "f(A)")
    assert opened_anywhere(record) == set()
    assert asked == ["a constant"]


def test_reading_one_slot_leaves_the_others_closed():
    source = KINDS + """
A = new MaterialObject('A')
mass(MaterialObject(p)) := the mass of p
charge(MaterialObject(p)) := the charge of p
"""
    record, asked = run(source, "mass(A)")
    assert asked == ["the mass of {MaterialObject(A)}"]
    assert opened(record) == {"MaterialObject(A)"}
    assert ("slot", "mass", "") in recoveries(record)
    assert ("slot", "charge", "") not in recoveries(record)


def test_a_slot_used_twice_is_worked_out_once():
    source = KINDS + """
A = new MaterialObject('A')
mass(MaterialObject(p)) := the mass of p
double(p) := mass(p) plus p.mass
"""
    record, asked = run(source, "double(A)")
    assert asked == ["the mass of {MaterialObject(A)}", "{ans1} plus {ans1}"]
    assert sum(s.kind == "construct" for s in record.steps.values()) == 1


def test_a_list_opens_none_of_its_members():
    source = """
m1 := first member
m2 := second member
empty([]) := yes
empty([h|t]) := no
first([h|t]) = h
"""
    _, asked = run(source, "empty([m1, m2])")
    assert asked == ["no"]
    _, asked = run(source, "first([m1, m2])")
    assert asked == ["first member"]


def test_the_rest_of_a_pair_stays_closed():
    source = """
rest-of-it := the rest
m1 := first member
empty([]) := yes
empty([h|t]) := no
"""
    _, asked = run(source, "empty([m1 | rest-of-it])")
    assert asked == ["no"]


def test_a_list_without_end_can_be_matched():
    source = """
from(n) = [n | from(n + 1)]
first([h|t]) = h
second([h|t]) = first(t)
"""
    machine = VDMachine(compile_dictionary(source), AutoHandler())
    assert machine.run(["second(from(1))"]).record.questions[0].answer_display == "2"


def test_a_tag_opens_nothing_it_wraps():
    source = "who := the thing\nside(A:x) := acting\nside(R:x) := reacting\n"
    _, asked = run(source, "side(R:who)")
    assert asked == ["reacting"]


def test_a_printed_answer_shows_its_members():
    _, asked = run("m1 := first member\nset = [m1, 'b']\n", "set")
    assert asked == ["first member"]
    record, _ = run("m1 := first member\nset = [m1, 'b']\n", "set")
    assert record.questions[0].answer_display == "[ans1,b]"
    assert "m1" in record.questions[0].provenance_steps


def test_an_objects_name_stays_closed_until_it_is_read():
    source = KINDS + """
who := the thing on the spring
body = new MaterialObject(who)
mass(MaterialObject(p)) := a mass
label(MaterialObject(p)) := called p
"""
    record, asked = run(source, "mass(body)")
    assert asked == ["a mass"]
    assert opened(record) == {"MaterialObject(who)"}
    record, asked = run(source, "label(body)")
    assert asked == ["the thing on the spring", "called {MaterialObject(ans1)}"]
    assert ("name", "", "") in recoveries(record)


# ── The more general kind ───────────────────────────────────────────


GENERAL = KINDS + """
A = new MaterialObject('A')
mass(MaterialObject(p)) := the mass of p
position(PointParticle(p)) := the position of p
kind(PointParticle(p)) := a particle
"""


def test_the_more_general_object_is_not_opened_with_it():
    record, _ = run(GENERAL, "mass(A)")
    assert opened_anywhere(record) == {"MaterialObject(A)"}


def test_being_of_the_more_general_kind_is_told_by_the_declaration():
    record, _ = run(GENERAL, "kind(A)")
    assert opened_anywhere(record) == {"MaterialObject(A)"}
    assert ("kind", "PointParticle", "E4") in recoveries(record)


def test_a_slot_of_the_more_general_kind_opens_it():
    record, asked = run(GENERAL, "A.position")
    assert opened(record) == {"MaterialObject(A)", "PointParticle(A)"}
    assert asked == ["the position of {MaterialObject(A)}"]


def test_making_an_object_over_another_does_not_change_the_other():
    source = KINDS + """
bare = new PointParticle('A', position = 1)
A = new MaterialObject('A', base = bare, position = 2)
"""
    record, _ = run(source, "A.position", "bare.position", "A.position")
    assert [q.answer_display for q in record.questions] == ["2", "1", "2"]


def test_a_supplied_base_is_opened_only_when_needed():
    source = KINDS + """
A = new MaterialObject('A', base = new FreeParticle('A'))
mass(MaterialObject(p)) := the mass of p
kind(FreeParticle(p)) := free
"""
    record, _ = run(source, "mass(A)")
    assert opened_anywhere(record) == {"MaterialObject(A)"}
    record, _ = run(source, "kind(A)")
    assert opened(record) == {"MaterialObject(A)", "FreeParticle(A)"}


def test_a_supplied_base_of_the_wrong_kind_is_reported_when_it_is_read():
    source = KINDS + "record Wave(w): speed\nA = new MaterialObject('A', base = new Wave('w'))\n"
    record, _ = run(source, "A.position")
    assert "requires base PointParticle, got Wave" in record.questions[0].answer_display
    assert ("not-kind", "PointParticle", "") in recoveries(record)


def test_asking_for_a_slot_the_object_does_not_have():
    record, asked = run(KINDS + "A = new MaterialObject('A')\n", "A.motion")
    assert asked == [] and "does not carry field 'motion'" in record.questions[0].answer_display
    assert recoveries(record) == [("no-slot", "motion", "")]


def test_a_supplied_base_that_cannot_be_had_leaves_the_kind_unknown():
    """It is not taken for a base of some other kind."""
    source = KINDS + """
A = new MaterialObject('A', base = A)
B = new MaterialObject('B', base = B.charge)
kind(FreeParticle(p)) := free
kind(p) := anything
"""
    record, asked = run(source, "kind(A)", "kind(B)")
    assert asked == []
    assert [q.answer_display for q in record.questions] == ["<<loop: A>>", "<open:unknown_form: B.charge>"]


def test_what_a_supplied_base_was_opened_for():
    source = KINDS + """
free = new FreeParticle('B')
bare = new PointParticle('B')
A = new MaterialObject('A', base = free)
C = new MaterialObject('C', base = bare)
kind(FreeParticle(p)) := free
kind(p) := anything
"""
    record, _ = run(source, "kind(A)")
    # Both the object and the one it is made over were asked.
    assert sorted(recoveries(record)) == [("base", "free", "E5")] + [("kind", "FreeParticle", "E5")] * 2
    record, _ = run(source, "kind(C)")
    assert set(recoveries(record)) == {("ruled-out", "FreeParticle", "E5"), ("base", "bare", "E5")}
    assert opened(record) == {"MaterialObject(C)", "PointParticle(B)"}


@pytest.mark.parametrize("order", [("over.speed", "over.position"), ("over.position", "over.speed")])
def test_a_slot_given_over_a_base_has_its_own_place(order):
    """The speed is worked out from the position the base was made with."""
    source = KINDS.replace("position\n", "position, speed\n", 1) + """
over = new MaterialObject('A', base = new PointParticle('A', position = 1), position = 5)
speed(PointParticle(p)) = p.position + 1
"""
    record = VDMachine(compile_dictionary(source), AutoHandler()).run(list(order)).record
    said = {q.question: q.answer_display for q in record.questions}
    assert said == {"over.speed": "2", "over.position": "5"}


def test_which_object_a_slot_asks_about():
    """A base the evaluator makes is part of the object. A supplied one is an object already."""
    source = KINDS + """
A = new MaterialObject('A')
bare = new PointParticle('B')
over = new MaterialObject('B', base = bare)
position(MaterialObject(p)) := a body
position(PointParticle(p)) := a point
"""
    machine = VDMachine(compile_dictionary(source), PresentHandler(
        respond=lambda wording, conditional, wall: wording, choices={"A.position": "E5"},
        pick_callback=lambda stem, entries: "E5",
    ))
    record = machine.run(["A.position", "over.position", "bare.position"]).record
    assert [q.answer_display for q in record.questions] == ["a body", "a point", "a point"]


@pytest.mark.parametrize("order", [("over.speed", "bare.speed"), ("bare.speed", "over.speed")])
def test_giving_a_slot_anew_leaves_the_others_as_they_were(order):
    """Like updating a record: what was worked out from the old value is not worked out again."""
    source = KINDS.replace("position\n", "position, speed\n", 1) + """
bare = new PointParticle('A', position = 1)
over = new MaterialObject('A', base = bare, position = 5)
speed(PointParticle(p)) = p.position + 1
"""
    record = VDMachine(compile_dictionary(source), AutoHandler()).run([*order, "over.position"]).record
    assert [q.answer_display for q in record.questions] == ["2", "2", "5"]


def test_naming_a_slot_of_the_more_general_object_does_not_open_it():
    source = KINDS + """
A = new MaterialObject('A', position = 3)
seen(MaterialObject(p, position = x)) := seen
where(MaterialObject(p, position = x)) := at x
"""
    record, _ = run(source, "seen(A)")
    assert opened_anywhere(record) == {"MaterialObject(A)"}
    record, asked = run(source, "where(A)")
    assert asked == ["at {3}"] and opened(record) == {"MaterialObject(A)", "PointParticle(A)"}


@pytest.mark.parametrize("entry", ["mass := the word mass", "mass(p, t) := the mass of p at t"])
def test_a_headword_that_does_not_take_just_the_object_is_not_its_slot(entry):
    record, asked = run(KINDS + "A = new MaterialObject('A')\n" + entry + "\n", "A.mass")
    assert asked == [] and record.questions[0].answer_display == "A.mass"


# ── Matching ────────────────────────────────────────────────────────


def test_an_argument_is_not_opened_once_the_entry_is_ruled_out():
    source = KINDS + """
A = new MaterialObject('A')
f(A:x, MaterialObject(p)) := first
f(B:x, y) := second
"""
    record, asked = run(source, "f(B:k, A)")
    assert asked == ["second"]
    assert opened_anywhere(record) == set()


def test_the_order_of_the_entries_does_not_change_what_is_opened():
    entries = (
        "f(A:x, MaterialObject(p), y) := one",
        "f(B:x, y, MaterialObject(p)) := two",
        "f(B:x, FreeParticle(p), y) := three",
    )
    seen = set()
    for order in permutations(entries):
        source = KINDS + "A = new MaterialObject('A')\nC = new MaterialObject('C')\n" + "\n".join(order) + "\n"
        record, asked = run(source, "f(B:k, A, C)")
        assert asked == ["two"]
        seen.add(frozenset(opened(record)))
    assert seen == {frozenset({"MaterialObject(A)", "MaterialObject(C)"})}


def test_a_plain_parameter_does_not_open_the_object():
    source = KINDS + "A = new MaterialObject('A')\nmass(p) := a mass\n"
    record, _ = run(source, "mass(A)")
    assert opened_anywhere(record) == set()


@pytest.mark.parametrize("both", ["kind(q) and mass(q)", "mass(q) and kind(q)"])
def test_an_answer_does_not_depend_on_what_was_opened_before(both):
    """An entry with a plain parameter is used as written, even next to a slot that is given."""
    source = KINDS + f"""
A = new MaterialObject('A', mass = 5)
mass(p) := a mass
kind(MaterialObject(p)) := heavy
both(q) := {both}
"""
    _, asked = run(source, "both(A)")
    assert "a mass" in asked


def test_an_object_opened_to_rule_out_an_entry_is_behind_the_answer():
    source = KINDS + """
light = new FreeParticle('light')
kind(MaterialObject(p)) := heavy
kind(p) := anything
"""
    record, asked = run(source, "kind(light)")
    assert asked == ["anything"]
    assert opened(record) == {"FreeParticle(light)"}
    assert recoveries(record) == [("ruled-out", "MaterialObject", "E2")]


def test_a_slot_whose_value_rules_the_entry_out():
    source = KINDS + """
A = new MaterialObject('A', mass = 5)
kind(MaterialObject(p, mass = 0)) := massless
kind(FreeParticle(p, charge = 0)) := free
kind(MaterialObject(p, motion = 0)) := at rest
kind(p) := anything
"""
    record, asked = run(source, "kind(A)")
    assert asked == ["anything"]
    assert recoveries(record) == [
        ("kind", "MaterialObject", "E2"), ("slot", "mass", "E2"), ("ruled-out", "MaterialObject(p, mass=0)", "E2"),
        ("ruled-out", "FreeParticle", "E3"),
        ("kind", "MaterialObject", "E4"), ("no-slot", "motion", "E4"),
        ("ruled-out", "MaterialObject(p, motion=0)", "E4"),
    ]


@pytest.mark.parametrize("entries", permutations((
    "f(x, MaterialObject(p)) := one\n", "f(FreeParticle(p), y) := two\n", "f(MaterialObject(p), y) := three\n",
)))
def test_what_is_reported_does_not_depend_on_the_order_of_the_entries(entries):
    source = KINDS + "record Wave(w): speed\nW = new Wave('w')\n" + "".join(entries)
    record, _ = run(source, "f(W, W)")
    assert record.questions[0].answer_display == "N/A (f requires FreeParticle | MaterialObject, got Wave)"


@pytest.mark.parametrize("both", ["one(q) and two(q)", "two(q) and one(q)"])
def test_whoever_opens_a_slot_recovers_it_also_when_it_is_open(both):
    """Also when it belongs to the more general object and the entry only names it."""
    source = KINDS + f"""
A = new MaterialObject('A', position = 3)
one(0) := none
one(n) := some
two(0) := nil
two(n) := much
both(MaterialObject(p, position = q)) := {both}
"""
    record, _ = run(source, "both(A)")
    users = [s.entry_use.stem for s in record.steps.values()
             if s.entry_use and any(r.what == "slot" for r in s.recovered)]
    assert sorted(users) == ["one", "two"]


@pytest.mark.parametrize("both", ["see(body) and position(body)", "position(body) and see(body)"])
def test_an_opened_object_is_called_the_same_whatever_was_opened_before(both):
    source = KINDS + f"""
who := the thing on the spring
body = new MaterialObject(who)
see(MaterialObject(p)) := see p
position(PointParticle(p)) := a position
both := {both}
"""
    record, _ = run(source, "both", "body", "body.motion")
    assert opened(record) == {"MaterialObject(who)", "PointParticle(who)"}
    assert [q.answer_display for q in record.questions[1:]] == [
        "MaterialObject(who)", "N/A (MaterialObject(who) does not carry field 'motion')",
    ]


def test_an_object_shown_inside_a_list_was_recovered_from():
    source = KINDS + "A = new MaterialObject('A')\npair = [A, b]\nb := bee\nseen := the whole of pair\n"
    record, asked = run(source, "seen")
    assert asked[-1] == "the whole of {[MaterialObject(A),ans1]}"
    assert ("shown", "", "") in recoveries(record)


def test_an_object_where_a_list_is_asked_for_is_opened_and_ruled_out():
    source = KINDS + "A = new MaterialObject('A')\nf([]) := none\nf(x) := other\n"
    record, _ = run(source, "f(A)")
    assert ("ruled-out", "[]", "E2") in recoveries(record)


def test_a_headword_that_only_passes_an_object_on_recovers_nothing_itself():
    source = KINDS + "A = new MaterialObject('A')\nsame := A\nmass(MaterialObject(p)) := a mass\n"
    record, _ = run(source, "mass(same)")
    assert ("shown", "", "") not in recoveries(record)


def test_a_slot_no_entry_defines_neither_fits_nor_fails_to_fit():
    source = KINDS + "A = new MaterialObject('A')\ng(0) := none\ng(n) := some\n"
    record, asked = run(source, "g(A.mass)")
    assert asked == []
    assert record.questions[0].answer_display == "<open:unknown_form: A.mass>"


@pytest.mark.parametrize("entries", permutations(("t(MaterialObject(x), y) := one\n", "t(x, FreeParticle(y)) := two\n")))
def test_the_halt_reported_is_the_first_in_the_call(entries):
    source = KINDS + "L = new FreeParticle('L')\nmass(MaterialObject(p)) := m\nmotion(MaterialObject(p)) := v\n"
    record, _ = run(source + "".join(entries), "t(mass(L), motion(L))")
    assert "mass requires MaterialObject" in record.questions[0].answer_display


def test_a_long_recursion_is_not_called_a_loop():
    source = "d(0) = 0\nd(n) = d(n - 1)\nbig = d(200)\ne(0) = big\ne(n) = e(n - 1)\n"
    # The same value whichever is opened first, and an error in place of a wrong answer.
    assert calculated(source, "d(100) + big") == calculated(source, "big + d(100)") == ["0"]
    with pytest.raises(TooDeep, match="more than 250 entries"):
        calculated(source, "d(300)")
    # What is open already takes no room, so whether the limit is met can depend on the order.
    assert calculated(source, "big + e(100)") == ["0"]
    with pytest.raises(TooDeep, match="more than 250 entries"):
        calculated(source, "e(100) + big")


def test_expressions_nested_too_deep_are_reported_as_that():
    with pytest.raises(TooDeep, match="nested deeper"):
        calculated("d(0) = 0\nd(n) = " + "0 + (" * 30 + "d(n - 1)" + ")" * 30 + "\n", "d(240)")


# ── Values that contain themselves ──────────────────────────────────


ONES = KINDS + """
ones = [1 | ones]
a = [a, 1]
second([x | [y | r]]) = y
A = new MaterialObject('A', base = A)
"""


def test_a_value_that_contains_itself_can_be_matched_and_has_no_whole():
    assert calculated(ONES, "second(ones)", "second(a)") == ["1", "1"]
    record, _ = run(ONES, "a", "ones", "A.position")
    assert [q.answer_display for q in record.questions] == ["<<loop: a>>", "<<loop: ones>>", "<<loop: A>>"]


def test_a_value_that_contains_itself_can_be_shown():
    ring = Thunk("a", lambda: (TermList((ring, Thunk("b", lambda: pytest.fail("opened")))), "here"))
    open_cell(ring)
    assert display_term(open_cell(ring)) == "[[a,b],b]"
    assert serialize_term(open_cell(ring)) == {"$list": [{"$list": [{"$closed": "a"}, {"$closed": "b"}]}, {"$closed": "b"}]}


def test_a_list_without_end_is_given_up_on_when_all_of_it_is_wanted():
    def after(n):
        return Thunk(f"after {n}", lambda: (TermList((Thunk(str(n), lambda: (TermList(()), "x")),), after(n + 1)), "x"))

    with pytest.raises(TooDeep, match=f"more than {LONGEST_PRINTED} members"):
        whole(open_cell(after(0)))


# ── Places ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("wording", ["m and n", "n and m"])
def test_a_headword_without_arguments_has_one_place(wording):
    record, _ = run(f"m := the mass\nn := m again\nq := {wording}\n", "q")
    assert {"m", "n", "q", "m/E1", "n/E2"} <= set(record.steps)


@pytest.mark.parametrize("both", [
    "mass(new MaterialObject('A')) and mass(A)", "mass(A) and mass(new MaterialObject('A'))",
])
def test_two_objects_of_one_name_have_their_own_slots(both):
    source = KINDS + f"A = new MaterialObject('A')\nmass(MaterialObject(p)) := the mass of p\nboth := {both}\n"
    record, asked = run(source, "both")
    assert asked[:2] == ["the mass of {MaterialObject(A)}"] * 2
    made = {s.address for s in record.steps.values() if s.kind == "construct"}
    assert len(made) == 2 and {f"{place}.mass" for place in made} <= set(record.steps)


def test_a_headword_may_be_called_root():
    record, asked = run("root := the start of x\n", "root")
    assert asked == ["the start of x"] and record.questions[0].answer_display == "ans1"


def test_a_sign_in_the_text_is_not_a_place_for_a_value():
    record, asked = run("m := first\nf := a □ b of m\n", "f")
    assert asked == ["first", "a □ b of {ans1}"]


def test_what_is_behind_a_long_derivation_can_be_listed():
    machine = VDMachine(compile_dictionary("d(0) = 0\nd(n) = d(n - 1)\n"), AutoHandler(), max_call_depth=900)
    record = machine.run(["d(600)"]).record
    assert len(record.provenance_cone(record.questions[0].root_step)) > 1200


# ── The cells themselves ────────────────────────────────────────────


def test_a_cell_is_evaluated_once_and_its_label_never_changes():
    calls = []
    cell = Thunk("m1", lambda: (calls.append(1) or TermList(()), "here"))
    assert (cell.label, open_cell(cell), open_cell(cell), cell.label) == ("m1", TermList(()), TermList(()), "m1")
    assert calls == [1]


def test_opening_a_cell_that_is_open_is_still_opening_it():
    seen = []
    cell = Thunk("m1", lambda: (TermList(()), "here"), on_open=lambda c: seen.append(c.label))
    open_cell(cell), open_cell(cell)
    assert seen == ["m1", "m1"]


def test_showing_a_value_opens_nothing():
    cell = Thunk("m1", lambda: pytest.fail("opened"))
    assert display_term(TermList((cell,))) == "[m1]"
    assert display_term(Tagged("A", cell)) == "A:m1"
    assert display_term(RecordValue("M", cell, {}, "here")) == "M(m1)"


def test_whole_opens_what_is_shown_and_gives_back_a_halt():
    halt = OpenDemand("m2", reason="cycle")
    good = Thunk("m1", lambda: (TermList(()), "here"))
    bad = Thunk("m2", lambda: (halt, "here"))
    assert whole(TermList((good,), Thunk("r", lambda: (TermList((good,)), "x")))) == TermList((TermList(()),) * 2)
    assert whole(TermList((good, bad))) is halt
    assert whole(TermList((good,), Thunk("r", lambda: (Tagged("A", good), "x")))).reason == "not_a_list"


# ── An object made over another ─────────────────────────────────────


MORE = KINDS + "record Tracked(p) extends FreeParticle: tag\nrecord Wave(w): height\n"


def by_object(record, question):
    """What each question recovered, and from which object, without the places in the question."""
    cone = record.questions[question].provenance_steps
    return {(r.object, r.what, r.detail, r.entry) for s in cone for r in record.steps[s].recovered}


@pytest.mark.parametrize("base, slot, told", [
    ("new FreeParticle('F')", "mass", "kind"),
    ("new PointParticle('F')", "tag", "not-kind"),
    ("new Wave('F')", "motion", "not-kind"),
])
def test_what_was_asked_of_a_base_is_recovered_by_whoever_reads_it(base, slot, told):
    source = MORE + f"F = {base}\nB = new MaterialObject('B', base = F, mass = 5)\nT = new Tracked('T', base = B)\n"
    record, _ = run(source, "T.motion", "T.motion")
    first, second = by_object(record, 0), by_object(record, 1)
    assert first == second and opened(record, 0) == opened(record, 1)
    assert {"MaterialObject(B)", f"{base[4:-5]}(F)"} <= opened(record, 1)
    kind = "PointParticle" if base.startswith("new Wave") else "FreeParticle"
    assert ("B/E2", told, kind, "") in second or ("F/E1", told, kind, "") in second


@pytest.mark.parametrize("base", [
    "= new FreeParticle('F')", "= new PointParticle('F')", ":= some words", "= 7", "= new Wave('F').height",
])
def test_what_was_asked_of_a_base_does_not_depend_on_the_order_of_the_entries(base):
    entries = ["seen(Wave(p)) [w] := one\n", "seen(MaterialObject(p)) [m] := two\n", "seen(PointParticle(p, position = 1)) [x] := three\n"]
    outcomes = set()
    for order in permutations(entries):
        source = MORE + f"F {base}\nB = new MaterialObject('B', base = F)\nT = new Tracked('T', base = B)\n" + "".join(order)
        record, asked = run(source, "seen(T)")
        lines = {f"E{i}": line for i, line in enumerate(source[source.index("F "):].splitlines(), 1)}
        found = frozenset((o, w, d, lines.get(e, e)) for o, w, d, e in by_object(record, 0))
        outcomes.add((found, record.questions[0].answer_display, frozenset(opened(record))))
    assert len(outcomes) == 1


def test_what_was_asked_of_a_base_is_asked_for_the_entry_that_needed_it():
    source = MORE + """
F = new FreeParticle('F')
B = new MaterialObject('B', base = F)
T = new Tracked('T', base = B)
seen(MaterialObject(p)) := yes
"""
    record, _ = run(source, "seen(T)")
    assert recoveries(record).count(("kind", "FreeParticle", "E4")) == 2
    assert ("base", "F", "E4") in recoveries(record) and ("base", "B", "E4") in recoveries(record)


def test_whoever_reads_a_slot_given_anew_over_a_wrong_base_is_told_so():
    source = MORE + """
record Ion(p) extends MaterialObject: state
B = new MaterialObject('B', base = new Wave('w'))
I = new Ion('I', base = B, position = 1)
"""
    record, _ = run(source, "I.position", "I.position")
    assert by_object(record, 0) == by_object(record, 1)
    assert "PointParticle" in {detail for _, what, detail, _ in by_object(record, 1) if what == "not-kind"}


def test_the_object_whose_slot_ruled_the_entry_out_is_marked_and_not_only_the_one_it_was_asked_of():
    source = KINDS + "A = new MaterialObject('A', position = 7)\nat(MaterialObject(p, position = 0)) := none\nat(p) := some\n"
    record, _ = run(source, "at(A)")
    ruled = {r.object for s in record.steps.values() for r in s.recovered if r.what == "ruled-out"}
    assert ruled == {"A/E1", "A/E1/base/PointParticle"}


@pytest.mark.parametrize("given", ["", ", position = 3"])
def test_an_object_made_over_itself_is_a_loop(given):
    source = KINDS + f"A = new MaterialObject('A', base = A{given})\nfree(FreeParticle(p)) := yes\n"
    assert calculated(source, "A.position", "free(A)") == ["<<loop: A>>"] * 2


def test_two_objects_made_over_each_other_are_a_loop():
    source = KINDS + """
A = new MaterialObject('A', base = B, position = 3)
B = new MaterialObject('B', base = A)
"""
    assert calculated(source, "A.position")[0].startswith("<<loop:")


def test_objects_made_over_one_another_without_end_are_given_up_on():
    source = KINDS + "over(n) = new MaterialObject('A', base = over(n))\n"
    with pytest.raises(TooDeep, match="made over more than"):
        calculated(source, "over(0).position")


def test_the_halt_reported_is_the_same_for_slots_of_different_kinds():
    texts = {
        calculated(KINDS + "A = new MaterialObject('A', base = new FreeParticle('A'))\n" + "".join(order), "t(A)")[0]
        for order in permutations(["t(MaterialObject(p, mass = 1)) = 1\n", "t(FreeParticle(p, motion = 1)) = 2\n"])
    } | {
        calculated(KINDS + "A = new MaterialObject('A')\n" + "".join(order), "t(A)")[0]
        for order in permutations(["t(PointParticle(p, mass = 1)) = 1\n", "t(PointParticle(p, charge = 1)) = 2\n"])
    }
    assert texts == {"<open:unknown_form: A.mass>", "<open:unknown_form: A.charge>"}


# ── What is said does not depend on what was opened before ──────────


@pytest.mark.parametrize("both", [False, True])
def test_a_wording_that_only_passes_a_value_on_is_asked_as_it_is_written(both):
    source = KINDS + "who := the thing\nA = new MaterialObject(who)\nsee(PointParticle(p)) := see p\nsame := A\nl = [who, 1]\nfirst([h|t]) = h\ncopy := l\n"
    earlier = ["see(A)", "first(l)"] if both else []
    _, asked = run(source, *earlier, "same", "copy")
    assert asked[-2:] == ["{MaterialObject(who)}", "{[who,1]}"]


@pytest.mark.parametrize("both", [False, True])
def test_a_reason_names_a_value_as_it_is_written(both):
    source = KINDS + "n := thing\nl = [n, 1]\nfirst([h|t]) = h\n"
    earlier = ["first(l)"] if both else []
    record, _ = run(source, *earlier, "l.mass")
    answer = record.questions[-1]
    assert "from non-record '[n,1]'" in answer.answer_display and "ans" not in str(answer.answer_json)


@pytest.mark.parametrize("first", ["one", "two"])
def test_a_loop_is_not_named_after_what_only_led_to_it(first):
    source = KINDS + "A = new PointParticle('A')\nposition(PointParticle(p)) = p.position\nl = [position(A)]\none([h|t]) = h\ntwo([h|t]) = h\n"
    order = [first] + [q for q in ("one", "two") if q != first]
    assert calculated(source, *(f"{q}(l)" for q in order)) == ["<<loop: A.position>>"] * 2


# ── Runs that are done again to check them ──────────────────────────


def checked(source, question, handler):
    return VDMachine(compile_dictionary(source), handler).run([question], verify=True).record


def test_a_run_in_which_a_headword_of_a_wording_has_no_value_can_be_checked():
    source = KINDS + "A = new PointParticle('A')\ng = A.mass\nf := see g\nw [wall] := see g\n"
    record = checked(source, "f", PresentHandler(respond=lambda *a: "seen"))
    assert record.replay_verified and record.questions[0].answer_display.startswith("N/A")
    record = checked(source, "w", AutoHandler())
    assert record.replay_verified and record.questions[0].answer_display.startswith("N/A")


def test_a_run_that_only_passes_an_opened_object_on_can_be_checked():
    source = KINDS + "who := the thing\nA = new MaterialObject(who)\nsee(PointParticle(p)) := see p\nsame := A\n"
    machine = VDMachine(compile_dictionary(source), PresentHandler(respond=lambda *a: "seen"))
    assert machine.run(["see(A)", "same"], verify=True).record.replay_verified


def test_both_sides_of_an_unsettled_condition_are_shown_whole():
    source = KINDS + "A = new PointParticle('A')\na = 1 + 1\nf(q) = if q == 1 then [a] else [7|[T:a]]\n"
    record = checked(source, "f(A.position)", AutoHandler(fork_symbolic_branches=True))
    assert record.replay_verified
    assert "[2]" in record.questions[0].answer_display and "[7,T:2]" in record.questions[0].answer_display


def test_a_deep_value_can_be_printed_and_a_deep_derivation_explained():
    from vd_compiler.record import explain
    source = "deep(0) = 0\ndeep(n) = [[[deep(n - 1)]]]\ndown(0) = 0\ndown(n) = 0 + down(n - 1)\n"
    assert calculated(source, "deep(200)") == ["[" * 600 + "0" + "]" * 600]
    record = VDMachine(compile_dictionary(source), AutoHandler()).run(["down(249)"]).record
    assert explain(record).count("Because down(") == 250


def test_a_sign_written_as_plain_text_is_text_wherever_it_is_written():
    source = "m := first\nf := the sign `□` stands before m\n"
    assert run(source, "f")[1] == ["first", "the sign □ stands before {ans1}"]
    reader = AutoHandler(custom_residues={"the □ of A": lambda values: Scalar(4)})
    machine = VDMachine(compile_dictionary("f := the □ of A\n"), reader)
    assert machine.run(["f"]).record.questions[0].answer_display == "4"


# ── Promises that had no test ───────────────────────────────────────


def test_a_printed_list_has_at_most_a_thousand_members():
    def upto(n, i=0):
        return Thunk(f"after {i}", lambda: (TermList((Scalar(i),), upto(n, i + 1)) if i < n else TermList(()), "x"))

    assert len(whole(open_cell(upto(LONGEST_PRINTED))).items) == LONGEST_PRINTED
    with pytest.raises(TooDeep):
        whole(open_cell(upto(LONGEST_PRINTED + 1)))


def test_a_cell_that_went_too_deep_is_closed_again():
    def deep():
        raise TooDeep("too deep")

    cell = Thunk("d", deep)
    for _ in range(2):
        with pytest.raises(TooDeep):
            cell.force()


def test_the_object_it_was_made_over_was_asked_for_the_slot_too():
    source = KINDS + "A = new MaterialObject('A', base = new PointParticle('B'))\nmotion(MaterialObject(p)) := none of p\n"
    record, _ = run(source, "motion(A)")
    assert ("no-slot", "motion", "") in recoveries(record)
    assert opened(record) == {"MaterialObject(A)", "PointParticle(B)"}


def test_each_object_that_was_asked_has_no_such_slot():
    source = KINDS + """
A = new MaterialObject('A', base = new PointParticle('B'))
k(PointParticle(p, motion = 0)) := x
k(p) := y
"""
    assert recoveries(run(source, "A.motion")[0]).count(("no-slot", "motion", "")) == 2
    assert recoveries(run(source, "k(A)")[0]).count(("no-slot", "motion", "E2")) == 2


def test_the_slot_answers_when_some_entry_looks_at_the_object():
    source = KINDS + "A = new MaterialObject('A', mass = 5)\nmass(FreeParticle(p)) := of a free one\nmass(p) := a mass\nq := see mass(A)\n"
    assert run(source, "q")[1] == ["see {5}"]


def test_an_object_shown_inside_a_tagged_value_or_an_entailed_sentence_was_recovered_from():
    source = KINDS + "A = new MaterialObject('A')\nt = T:A\nseen := see t\nheavy(p) [entail] := p is heavy\n"
    assert ("shown", "", "") in recoveries(run(source, "seen")[0])
    record = VDMachine(compile_dictionary(source), AutoHandler()).run(["heavy(A)"]).record
    assert ("shown", "", "") in recoveries(record)


def test_each_object_that_was_asked_ruled_the_entry_out():
    source = KINDS + """
bare = new PointParticle('B')
C = new MaterialObject('C', base = bare)
kind(FreeParticle(p)) := free
kind(p) := any
"""
    record, _ = run(source, "kind(C)")
    assert sorted(recoveries(record)) == [("base", "bare", "E3")] + [("ruled-out", "FreeParticle", "E3")] * 2


def test_a_slot_of_a_still_more_general_kind_given_anew():
    source = KINDS + """
record Ion(p) extends MaterialObject: state
body = new MaterialObject('B', position = 1)
ion = new Ion('I', base = body, position = 2)
"""
    assert calculated(source, "ion.position", "body.position") == ["2", "1"]


# ── What cannot be told, asked, checked or printed ──────────────────


@pytest.mark.parametrize("base, said", [
    ("new FreeParticle('B')", "it has a motion"),
    ("new PointParticle('B')", "it has none"),
    ("A.charge", "<open:unknown_form: A.charge>"),
    ("A", "<<loop: A>>"),
    ("new MaterialObject('B', base = 5)", "N/A (MaterialObject requires base PointParticle, got Scalar)"),
])
def test_an_entry_that_names_a_slot_waits_until_it_is_known_whether_there_is_one(base, said):
    source = KINDS + f"""
A = new MaterialObject('A', base = {base})
f(MaterialObject(p, motion = x)) := it has a motion
f(p) := it has none
"""
    machine = VDMachine(
        compile_dictionary(source), PresentHandler(respond=lambda wording, *a: wording), prefers_specific=True,
    )
    assert machine.run(["f(A)"], verify=True).record.questions[0].answer_display == said


@pytest.mark.parametrize("order", [("first(l)", "name(A)", "w"), ("w", "first(l)", "name(A)")])
@pytest.mark.parametrize("mark, value, asked", [
    ("wall", "l", "[2,7]"), ("wall", "A", "2"), ("wall", "m", "[MaterialObject(2),T:MaterialObject(2)]"),
    ("entail", "l", "[2,7]"), ("entail", "A", "2"),
])
def test_what_a_wall_is_asked_and_what_is_entailed_do_not_depend_on_what_was_opened_before(
    mark, value, asked, order,
):
    source = KINDS + f"""
n = 1 + 1
A = new MaterialObject(n)
l = [n, 7]
m = [A, T:A]
first([h|t]) = h
name(MaterialObject(p)) = p
w [{mark}] := {value}
"""
    for reader in (AutoHandler(ask_wall=lambda wording, entry: 5), PresentHandler(respond=lambda *a: Scalar(5))):
        if mark == "entail" and isinstance(reader, PresentHandler):
            continue
        if isinstance(reader, PresentHandler):
            source = source.replace("1 + 1", "2")
        record = VDMachine(compile_dictionary(source), reader).run(list(order), verify=True).record
        step, = [s for s in record.steps.values() if s.template == "□" and s.address.startswith("w/")]
        assert step.stimulus == asked


def test_a_value_that_is_one_of_two_is_not_ruled_out_as_either():
    source = KINDS + """
A = new MaterialObject('A')
f(q) = if q == 1 then 7 else 8
g(7) = 'seven'
g(x) = 'other'
"""
    record = VDMachine(compile_dictionary(source), AutoHandler(fork_symbolic_branches=True)).run(["g(f(A.charge))"])
    assert record.record.questions[0].answer_display.startswith("<open:unknown_form: ConditionalBranch(")


@pytest.mark.parametrize("entries", list(permutations(["t(1, y, z) = 1", "t(x, 1, z) = 2", "t(x, y, 1) = 3"])))
def test_a_loop_is_called_the_same_wherever_it_is_come_upon(entries):
    source = "c = d + 1\nd = e + 1\ne = c + 1\n" + "\n".join(entries) + "\n"
    assert calculated(source, "t(c, d, e)") == ["<<loop: c -> d -> e>>"]
    assert calculated(source, "e", "d", "c") == ["<<loop: c -> d -> e>>"] * 3


@pytest.mark.parametrize("source, loop", [
    ("c = k + d\nd = c + 1\nk = 1\n", "c -> d"),  # k was worked out, and is not in it
    ("c = f(c)\nf(x) = x + 1\n", "c"),
])
def test_a_loop_is_named_by_what_is_in_it_and_nothing_else(source, loop):
    assert calculated(source, "c") == [f"<<loop: {loop}>>"]


def test_a_loop_of_objects_does_not_name_what_only_led_to_it():
    source = KINDS + "".join(
        f"{a} = new MaterialObject('{a}', base = {b})\n" for a, b in ("DA", "AB", "BC", "CB")
    )
    assert calculated(source, "D.position") == ["<<loop: B -> C>>"]


@pytest.mark.parametrize("order", [("A", "B"), ("B", "A")])
def test_a_loop_of_objects_is_called_the_same_wherever_it_is_come_upon(order):
    source = KINDS + "A = new MaterialObject('A', base = B)\nB = new MaterialObject('B', base = A)\n"
    assert calculated(source, *(f"{name}.position" for name in order)) == ["<<loop: A -> B>>"] * 2


@pytest.mark.parametrize("question, options, reader", [
    ("s", {}, {}),
    ("s + 2", {}, {}),
    ("either(A.charge)", {}, {"fork_symbolic_branches": True}),
    ("either(A.charge) + 1", {}, {"fork_symbolic_branches": True}),
    ("inside(A.charge)", {}, {"fork_symbolic_branches": True}),
    ("f([A, s])", {}, {}),
    ("down(300)", {"max_call_depth": 400}, {}),
    ("which(0)", {"prefers_specific": False}, {"choices": {"which": "any"}}),
])
def test_a_run_that_gives_an_answer_can_be_checked(question, options, reader):
    source = KINDS + """
A = new MaterialObject('A')
s = A + 1
f([h|t]) = h == A
B = new MaterialObject('B')
either(q) = if q == 1 then [B, T:B] else A
inside(q) = if q == 1 then either(q) else 0
down(0) = 0
down(n) = down(n - 1)
which(0) = 1
which(n) [any] = 2
"""
    machine = VDMachine(compile_dictionary(source), AutoHandler(**reader), **options)
    assert machine.run([question], verify=True).record.replay_verified


def test_a_run_with_a_value_that_contains_itself_can_be_checked():
    source = "l = [l, 2]\nw := l\nhead([[x|y]|z]) := fine\n"
    machine = VDMachine(compile_dictionary(source), PresentHandler(respond=lambda *a: "yes"))
    assert machine.run(["head(l)", "w"], verify=True).record.replay_verified


@pytest.mark.parametrize("twice", ["z + z", "[z, z]"])
def test_an_expression_that_doubles_at_every_step_is_given_up_on(twice):
    with pytest.raises(TooDeep, match="characters written out") as problem:
        calculated(f"d(0, z) = z\nd(n, z) = d(n - 1, {twice})\n", "d(100, 1)")
    assert len(str(problem.value)) < 500


def test_a_value_with_too_many_parts_in_all_is_not_printed():
    source = "l0 = 1\n" + "".join(f"l{i} = [l{i - 1}, l{i - 1}]\n" for i in range(1, 60))
    assert calculated(source, "l3") == ["[[[1,1],[1,1]],[[1,1],[1,1]]]"]
    with pytest.raises(TooDeep, match="more than 100000 parts"):
        calculated(source, "l59")
