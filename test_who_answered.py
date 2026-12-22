"""Every recorded step can say who answered it; nothing is assumed when it does not."""

import json
from threading import Thread
from urllib.request import Request, urlopen

import pytest

from correction_demo import build_demo_simulator
from demand import Responder, Trace
from hypothesis_set import build_hypothesis_set
from member_list_demo import build_demo_simulator as member_list_simulator, trace_object
from prediction_set import build_prediction_set
from repl import REPL
from workbench import RecordError, apply_command, start_record, validate_record
from workbench_server import WorkbenchServer

CAN = Responder("person", "Can")
AI = Responder("ai", "assistant")
CALCULATOR = Responder("tool", "calculator")

DICTIONARY = {"name": "weights", "entries": [
    ["weight", "mass times gravity"], ["mass", "the quantity of matter"], ["gravity", "the local field"],
]}


def mixed_trace() -> Trace:
    """A person asks and gives the values, an AI applies the entry, a calculator multiplies."""
    sim = build_demo_simulator()
    trace = Trace.start(sim, "force_cart_0", by=CAN)                            # 0
    with trace.answered_by(AI):
        trace.expand_node(sim, trace.root, 0, 0, "apply E0")                    # 1
    calculation = trace.root.children()[0]
    for pos, text in enumerate(("2 kg", "5 m/s^2")):                            # 2-4, 5-7
        entry = sim.entry_indexes(calculation.headword_at(pos))[0]
        trace.expand_node(sim, calculation, pos, entry, "value", replacement=text)
    with trace.answered_by(CALCULATOR):
        trace.reduce_node(calculation, "10 N", "product")                       # 8
    trace.issue("the answer")                                                   # 9
    return trace


# --- who can answer -----------------------------------------------------------


def test_a_responder_is_a_person_an_ai_or_a_named_tool():
    assert [r.label() for r in (Responder("person"), CAN, AI, CALCULATOR)] == [
        "person", "person 'Can'", "AI 'assistant'", "tool 'calculator'",
    ]
    with pytest.raises(ValueError, match="unknown responder kind 'engine'"):
        Responder("engine")
    for name in ("", "  "):
        with pytest.raises(ValueError, match="a tool needs a name"):
            Responder("tool", name)
    with pytest.raises(ValueError, match="must be text"):
        Responder("person", None)


# --- the record ---------------------------------------------------------------


def test_each_step_carries_who_answered_it_and_a_value_carries_it_on_all_its_steps():
    assert [event.by for event in mixed_trace().events] == (
        [CAN, AI] + [CAN] * 6 + [CALCULATOR, CAN]
    )


def test_nothing_is_assumed_when_nobody_is_named():
    record = build_prediction_set(trace_object(member_list_simulator(), "A"))
    assert {claim.by for claim in record.predictions} == {None}
    assert record.issued[0].by is None


def test_the_earlier_responder_comes_back_even_after_a_refusal():
    sim = build_demo_simulator()
    trace = Trace.start(sim, "force_cart_0", by=CAN)
    with pytest.raises(ValueError):
        with trace.answered_by(AI):
            trace.expand_node(sim, trace.root, 0, 2, "E2 does not define it")
    assert trace.responder == CAN and len(trace.events) == 1
    with trace.answered_by(None):
        trace.flatten_node(trace.root, [0], "left")
    assert trace.events[-1].by is None and trace.responder == CAN


def test_every_kind_of_step_is_marked():
    sim = build_demo_simulator()
    trace = Trace.start(sim, "force_cart_0 and mass_cart", by=AI)
    trace.expand_node(sim, trace.root, 0, 0, "expand")
    child = trace.root.children()[0]
    trace.flatten_node(child, [0, 1], "flatten")
    trace.clean_node(child, ["", " multiplied by ", ""], "clean")
    trace.set_braces_node(child, 0, False, "braces")
    trace.reduce_node(child, "10 N", "reduce")
    trace.unreduce_node(child, "reopen")
    trace.recall_node(sim, trace.root, 1, 1, "recall")
    trace.clean_recall(trace.root, 1, "the mass", "clean the recall")
    trace.issue("issue")
    assert {event.kind for event in trace.events} == {
        "trace", "expand", "flatten", "clean", "reduce", "unreduce", "recall", "issue",
    }
    assert {event.by for event in trace.events} == {AI}


def test_who_answered_changes_nothing_else_in_the_record():
    def strip(value):
        if isinstance(value, dict):
            return {key: strip(item) for key, item in value.items() if key != "by"}
        return [strip(item) for item in value] if isinstance(value, list) else value

    def run(by):
        trace = Trace.start(sim, "force_cart_0", by=by)
        trace.expand_node(sim, trace.root, 0, 0, "apply E0")
        trace.flatten_node(trace.root.children()[0], [0, 1], "left")
        trace.reduce_node(trace.root, "10 N", "worked")
        trace.issue("the answer")
        return build_prediction_set(trace).to_dict()

    sim = build_demo_simulator()
    plain, marked = run(None), run(CALCULATOR)
    assert plain != marked
    assert strip(plain) == strip(marked)


def test_the_prediction_set_exports_who_answered():
    data = build_prediction_set(mixed_trace()).to_dict()
    assert data["schema_version"] == 7
    by = {claim["id"]: claim["by"] for claim in data["predictions"]}
    assert by["P0"] == {"kind": "person", "name": "Can"}
    assert by["P1"] == {"kind": "ai", "name": "assistant"}
    assert by["P8"] == {"kind": "tool", "name": "calculator"}
    assert data["issued"][0]["by"] == {"kind": "person", "name": "Can"}
    assert any("not that a person answered" in line for line in data["limitations"])


# --- the hypothesis set ---------------------------------------------------------


def test_a_calculators_step_is_a_member_like_any_other_and_says_it_was_the_calculator():
    view = build_hypothesis_set(build_prediction_set(mixed_trace()))
    by_step = {member.of: member for member in view.members}
    assert by_step["P8"].kind == "substitution" and by_step["P8"].by == CALCULATOR
    assert by_step["P8"].statement == (
        "What is meant by '{2 kg} times {5 m/s^2}' is not the same as what is meant by '10 N'."
    )
    assert view.answered_by() == {"person 'Can'": 4, "tool 'calculator'": 1}
    assert view.issued_by == CAN
    assert view.theory[0].by == AI
    text = view.render()
    assert "is not the same as what is meant by '10 N'.  [tool 'calculator']" in text
    assert "Members by who answered: person 'Can' 4, tool 'calculator' 1" in text
    data = view.to_dict()
    assert data["answered_by"] == view.answered_by()
    assert json.loads(view.to_json()) == data


def test_the_view_says_when_who_answered_is_missing_for_some_or_for_all():
    sim = build_demo_simulator()
    trace = Trace.start(sim, "mass_cart")
    trace.expand_node(sim, trace.root, 0, 1, "value", replacement="2 kg")       # reading, substitution
    with trace.answered_by(CALCULATOR):
        trace.reduce_node(trace.root, "2000 g", "converted")
    trace.issue("the answer")
    some = build_hypothesis_set(build_prediction_set(trace))
    assert some.answered_by() == {"not recorded": 2, "tool 'calculator'": 1}
    assert some.render().count("[not recorded]") == 2
    none = build_hypothesis_set(build_prediction_set(trace_object(member_list_simulator(), "A")))
    assert none.answered_by() == {"not recorded": 24}
    assert "Who answered was not recorded for any member." in none.render()
    assert "[" + "not recorded]" not in none.render()


# --- the saved record and the bridge ----------------------------------------------


def person(**fields):
    return {"frame_id": "F", "by": {"kind": "person", "name": "Can"}, **fields}


def test_a_command_says_who_answered_and_the_record_replays():
    record = start_record(DICTIONARY, "weight", by={"kind": "person", "name": "Can"})
    assert record["question"]["by"] == {"kind": "person", "name": "Can"}
    record = apply_command(record, person(operation="expand", position=0, entry_index=0))
    for position in (0, 1):
        record = apply_command(record, {
            "operation": "flatten", "frame_id": "F/0", "position": position, "by": {"kind": "ai"},
        })
    record = apply_command(record, {
        "operation": "reduce", "frame_id": "F/0", "response": "20 N",
        "by": {"kind": "tool", "name": "calculator"},
    })
    record = apply_command(record, {"operation": "issue", "frame_id": "F"})
    assert [event["by"] for event in record["events"]] == [
        {"kind": "person", "name": "Can"}, {"kind": "person", "name": "Can"},
        {"kind": "ai", "name": ""}, {"kind": "ai", "name": ""},
        {"kind": "tool", "name": "calculator"}, None,
    ]
    assert validate_record(record) == record
    assert record["snapshots"][-1]["prediction_set"]["issued"][0]["by"] is None


def test_who_asked_does_not_carry_over_to_the_commands():
    record = start_record(DICTIONARY, "weight", by={"kind": "person"})
    record = apply_command(record, {"operation": "flatten", "frame_id": "F", "position": 0})
    assert [event["by"] for event in record["events"]] == [{"kind": "person", "name": ""}, None]
    assert "by" not in start_record(DICTIONARY, "weight")["question"]


@pytest.mark.parametrize("by, message", [
    ({"kind": "engine"}, "unknown responder kind"),
    ({"kind": "tool"}, "a tool needs a name"),
    ({"name": "Can"}, "by is missing required fields"),
    ({"kind": "person", "sure": True}, "by has unsupported fields"),
    ({"kind": "person", "name": "x" * 129}, "at most 128 characters"),
    ("person", "by is missing required fields"),
    (None, "by is missing required fields"),
])
def test_a_malformed_by_is_refused(by, message):
    record = start_record(DICTIONARY, "weight")
    with pytest.raises(RecordError, match=message):
        apply_command(record, {"operation": "flatten", "frame_id": "F", "position": 0, "by": by})


def test_changing_who_answered_in_a_saved_record_is_caught():
    record = start_record(DICTIONARY, "weight")
    record = apply_command(record, person(operation="flatten", position=0))
    record["events"][1]["by"] = {"kind": "ai", "name": ""}
    with pytest.raises(RecordError, match="digest mismatch"):
        validate_record(record)


def test_the_bridge_takes_by_at_the_start_and_on_a_command():
    server = WorkbenchServer(port=0)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        def post(route, body):
            request = Request(
                f"http://127.0.0.1:{server.server_address[1]}/api/workbench/{route}",
                data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"},
            )
            with urlopen(request, timeout=10) as reply:
                return json.load(reply)["record"]

        record = post("start", {"dictionary": DICTIONARY, "demand": "weight", "by": {"kind": "person"}})
        record = post("command", {
            "record": record, "command": person(operation="flatten", position=0),
        })
        assert [event["by"]["name"] for event in record["events"]] == ["", "Can"]
    finally:
        server.shutdown()
        server.server_close()


# --- the REPL -------------------------------------------------------------------


def drive(sim, lines):
    out, feed = [], iter(lines)

    def read(_prompt):
        try:
            return next(feed)
        except StopIteration:
            raise EOFError from None

    repl = REPL(sim, input_fn=read, print_fn=lambda *args: out.append(" ".join(map(str, args))))
    repl.run()
    return repl, out


def test_the_repl_marks_steps_once_told_who_is_answering():
    repl, out = drive(build_demo_simulator(), [
        "set replace off", "set reduce off", "set by person Can B", "trace force_cart_0", "expand 0",
        "set by tool calculator", "flatten all", "set by off", "predictions",
    ])
    assert "answering: person 'Can B'." in out and "answering: not recorded." in out
    steps = [event for event in repl.trace.events if event.change is not None]
    assert [event.by for event in steps] == [
        Responder("person", "Can B"), Responder("person", "Can B"), CALCULATOR,
    ]
    assert any(line.startswith("P1 ") and line.endswith("[by person 'Can B']") for line in out)


def test_the_repl_assumes_nobody_and_refuses_an_unknown_responder():
    repl, out = drive(build_demo_simulator(), [
        "trace mass_cart", "set by engine", "set by tool", "set by", "flatten all", "predictions",
    ])
    assert out.count("usage: set by <person|ai|tool> [name], or set by off") == 2
    assert "a tool needs a name, such as 'calculator'" in out
    assert {event.by for event in repl.trace.events} == {None}
    assert not any("[by " in line for line in out)
