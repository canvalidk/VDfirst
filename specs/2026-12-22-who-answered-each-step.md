# Who answered each step

- Source: Can, 21 December 2026, naming three products (a faithful engine that holds the hypothesis-set machinery, an AI version with a calculator, a website), and 22 December ("Start the branch") to the proposal that the first two share this engine and differ in who answers.
- Role: production layer. One new field on every recorded step. The hypothesis-set view reads it.
- Status: Implemented prototype. The tests are the contract.
- Related files: `demand.py`, `prediction_set.py`, `hypothesis_set.py`, `workbench.py`, `workbench_server.py`, `repl.py`, `test_who_answered.py`
- Related specs: `2026-11-11-record-every-step.md`, `2026-11-12-hypothesis-set-view.md`, `2026-11-15-braces-and-replacement-at-expansion.md`
- Related ADRs: none.

---

## 1. Purpose

The engine calculates nothing. Whatever stands on the right of a step was answered by somebody or something outside it. The record did not say by whom, and the hypothesis-set view assumed a person.

With this field a trace answered by a person at every step and a trace that used a calculator are the same kind of record. The shortcut is not hidden: its step is in the hypothesis set like any other, marked as the calculator's.

## 2. Scope

1. Every recorded step can say who answered it: a person, an AI, or a named tool.
2. When nobody says, the record says "not recorded".
3. The prediction set, the hypothesis-set view, the saved record, the bridge and the REPL carry it.

## 3. Non-Goals

- A calculator, an AI, or any other thing that answers. None is in this engine.
- Restricting who may answer. The engine accepts the same steps from everyone.
- Checking who really answered. The field is a report, not a signature.
- Trusting some answerers more than others. That belongs to testing the set.
- Telling a supplied value from a worked step (see §10).

## 4. Current Behaviour

Before this segment no step said who answered. The view's wording said "a person supplied" and "chosen by a person" for every step.

## 5. Proposed Behaviour

1. `Trace.responder` is who is answering now. Every step recorded while it is set carries it, whatever its kind. `Trace.start(..., by=...)` sets it, and it stays until changed.
2. `with trace.answered_by(responder):` sets it for a block and puts the earlier one back afterwards, also when a step in the block is refused.
3. A value given at expansion is up to three steps, and all of them carry the same responder.
4. A member's statement does not depend on who answered. "What is meant by '{2 kg} times {5 m/s^2}' is not the same as what is meant by '10 N'" is the same claim from a person and from a calculator. The view adds the responder beside it.
5. The view counts members by who answered. If some steps are marked and others are not, the unmarked ones say "not recorded". If none is marked, it says so once.
6. In a saved record each command says for itself who answered it. Nothing carries over from the command before or from the starting question.
7. The REPL assumes nobody. `set by person Can` marks the steps that follow, in this trace and later ones.

## 6. Data Model

- `demand.Responder(kind, name="")`; `kind` is `person`, `ai` or `tool`; a tool must have a name. `label()` gives `person 'Can'`, `AI 'assistant'`, `tool 'calculator'`.
- `TraceEvent.by`, `Prediction.by`, `IssuedResult.by`, `TheoryStep.by`, `Member.by`, `HypothesisSet.issued_by`: a `Responder` or `None`.
- `HypothesisSet.answered_by()`; `answered_by` in its exported data.
- `PredictionSet.schema_version` is 7. It adds `by` to every candidate and every issued result, and one line to `limitations`. Everything else is as in version 6.
- Saved record: an optional `by` on each command and on `question`, as `{"kind": ..., "name": ...}`. The record format stays version 1.

## 7. Commands / API

`Trace.start(sim, text, by=None)`, `Trace.answered_by(responder)`; `start_record(dictionary, demand, context='', by=None)`; an optional `by` on every bridge command and on `/api/workbench/start`; REPL `set by <person|ai|tool> [name]` and `set by off`.

## 8. Test Contract

`test_who_answered.py`: the three kinds and the refusals; every kind of step is marked; a value is marked on all its steps; nothing is assumed when nobody is named; the earlier responder returns after a refusal; apart from `by` the record is identical whoever answers; a calculator's step is a member and says it was the calculator; missing answers are reported; commands, replay, malformed `by`, the bridge and the REPL.

## 9. Provisional Decisions

Prototype choices, to be thought about later. None is settled.

1. **Three kinds.** `tool` covers a calculator, an estimator or any other program. Its name says which.
2. **Unmarked is "not recorded", never "a person".** The scripted demos stay unmarked, since nobody answered them.
3. **One responder per step.** When an AI hands a product to a calculator, the step is the calculator's. That the AI chose to ask it is not recorded.
4. **An entry step is marked with whoever chose the entry.** The entry's text still comes from the dictionary.
5. **The faithful version is not enforced.** A run answered only by people can be recognised from its record; the engine does not refuse the others.
6. **The view's wording is neutral.** "Chosen by a person" became "chosen among several that fit".

## 10. Open Questions

- **Supplied against worked.** `2 kg` for a mass and `10 N` for a product are both substitutions. Who answered does not separate them: a person may do both. The direction given for this is witness sheets (`2026-11-15-braces-and-replacement-at-expansion.md` §10 has the problem).
- **Checking a tool once.** A calculator's sums could be admitted together after one check, where a person's are checked one at a time. That is a rule for testing the set.
- **Where the hypothesis set reaches the website.** The bridge still sends prediction sets only.
- **Schema numbers.** A build of 21 November for witness sheets also called its output schema 7. It is on no branch of this repository. If it is brought in, it needs the next number.

## 11. For the website

- Accept `schema_version` 7 and the new `by` on candidates, issued results, events, commands and `question`. `null` means not recorded.
- Send `by` with each command. The Workshop is used by a person, so `{"kind": "person"}` is the natural value, but it is the page that says so, not the engine.
- Records made by an earlier engine stay readable and cannot be continued.
- `tests/fixtures/workbench-*.json` need regenerating.
