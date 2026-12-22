# VDfirst

Code-only repository for the Valid Dictionary (VD) engine.

## Contents

- Core engine: `engine.py`
- Parameterized headword calls/instantiation: `application.py`
- Residual machinery: `residual.py`, `definiens.py`
- Simulator inspection layer: `simulator.py`
- REPL inspection and trace loop: `repl.py`
- Trace demand state: `demand.py`
- Trace-derived prediction candidates and classifications: `prediction_set.py`
- Portable live-workbench records and replay: `workbench.py`
- Local website bridge: `workbench_server.py`
- Newton case study: `newton.py`
- Display/visualisation helpers: `display.py`, `viz.py`, `vd_demo.py`
- Project documentation: `docs/`
- Specs archive: `specs/`
- Codex project context shelf: `codex_context/`
- Tests: `test_*.py`

## Setup

```powershell
python -m pip install -r requirements.txt
```

## Running the simulator

```powershell
python run_repl.py
```

Type `help` in the REPL for the command list. Core commands include
`count`, `headwords`, `recall <headword>`, and `trace <text>`. In trace
mode use `expand`, `recall`, `inject`, `flatten`, `return`, `events`,
`worklist`, `goto N` / `go to N`, `state`, `up`, `onward`, `reduce`,
`unreduce`, `fold`, `tidy`, `brace`, `unbrace`, `set`, and `cancel`.
Use `down <pos>` to revisit a settled child calculation for inspection or
correction.

In the text of a trace a bare headword is still to be expanded. Braces stand
round one that has been dealt with: `{mass times acceleration}` is an expanded
headword, with the braces showing where its definition's text begins and ends,
and `{mass}` is a headword left unexpanded on purpose (`flatten`). The braces
are plain text; `unbrace <pos>` takes a pair out as a recorded edit.

A value never answers a bare headword. `expand` shows the definition's text and
offers to replace it before it goes in, so the record says what a value was
given for: the wording of one entry. `inject` takes only a fuller call of the
demanded headword, such as the list of members. See
[the spec](specs/2026-11-15-braces-and-replacement-at-expansion.md).

Use `predictions` to inspect the recorded steps. `classify P5 correct maths`
or `classify P2 parameter input` attaches
your category; it does not verify the claim. `predictions json` prints the
structured export, including before/after evidence and trace addresses.

The projection retains history and selects recorded claims supporting the
current result. The full prediction-set disjunction and semantic checking
remain deferred. See [the worked example](docs/examples/prediction-set.md).

For a self-contained example with two values and one reduction:

```powershell
python prediction_demo.py
python prediction_demo.py > predictions.json
```

For a parameterized call with a deliberately mistaken response, a dependent
report, and a correction that keeps the earlier evidence:

```powershell
python correction_demo.py
python correction_demo.py --json > correction-stages.json
python correction_demo.py --interactive
```

The demo distinguishes current support from history at each stage. Interpreter
responses are scripted and every claim stays unchecked. See the
[correction walkthrough](docs/examples/correction-demo.md) for REPL instructions.

## Structured arguments

An argument may be a list or a tagged value, and several entries may define
one stem with different patterns on an argument's form. The form then decides
which definition can answer a demand:

```powershell
python member_list_demo.py
python member_list_demo.py --steps
python member_list_demo.py --hypotheses
```

The demo runs the contribution recursion over a member-named list for two
blocks joined by springs. Every empty-or-not split and every action-or-reaction
dispatch is forced by form; inputs and arithmetic responses are scripted. See
[the spec](specs/2026-11-12-structured-arguments.md).

`--hypotheses` prints the hypothesis set of the issued result: the prediction,
the theory side, and one member for each step that somebody or something
outside the dictionary answered. It is a view over the record and removes
nothing from it. See [the view's spec](specs/2026-11-12-hypothesis-set-view.md).

## Who answered

The engine calculates nothing: a person, an AI or a tool answers each step, and
the record can say which. A calculator's step is in the hypothesis set like any
other, marked as the calculator's.

```python
trace = Trace.start(sim, "force_cart_0", by=Responder("person"))
with trace.answered_by(Responder("tool", "calculator")):
    trace.reduce_node(node, "10 N", "product")
```

In the REPL, `set by person Can` marks the steps that follow. Unmarked steps say
"not recorded". See [the spec](specs/2026-12-22-who-answered-each-step.md).

## Objects

A theory can have kinds of object, declared apart from its dictionary:

```python
from object_trace import ObjectTrace
from vd_compiler.theory import Theory

theory = Theory(
    "example",
    dictionary="""
        block = new MaterialObject('A')
        mass(MaterialObject(p)) := the mass of p
    """,
    kinds="record MaterialObject(p): mass",
)
trace = ObjectTrace(theory, "mass(block)")
trace.open()                      # {the mass of {MaterialObject(A)}}
trace.answer("block/E1.mass/E2", "2 kg")   # trace.places() lists the places
trace.issue()
trace.prediction_set().objects    # MaterialObject(A), and what was recovered from it
```

An object stays closed until something is recovered from it: its kind, a slot,
its name. The record says which objects a run opened and why, and the hypothesis
set lists them apart from its members. Opening an object is not a claim that can
be wrong. The person answering chooses entries, answers wordings and conditions,
and can set an earlier act aside together with all that rested on it.

`python object_trace_demo.py` works the two hanging springs this way. Dictionaries
written with underscores run unchanged through `Theory.from_instance`. The REPL and
the website still use the earlier trace. See
[the spec](specs/2026-12-22-objects-by-need.md).

## Website workbench and saved records

In this checkout, start the local bridge:

```powershell
python workbench_server.py --port 8765
```

In the VD-website checkout with the workbench changes, run `pnpm dev` and open
**03 Workbench**. Start `force_cart_0`, choose an open hole and definition,
expand it, supply inputs, and record interpreter responses. Reductions can
be reopened without deleting structure or evidence. The root result, current
support, history and exact events update after each operation.

**Download full record** saves the exact dictionary, question/context,
commands, stable frame/event identities, and every result/prediction snapshot.
**Open saved record** displays a local file without an engine connection.
Choose **Validate with local engine** to replay it before continuing. This
checks consistency and digests, not arithmetic, meaning or authorship. All
scientific claims remain unchecked and full prediction coverage stays partial.

The bridge is stateless and binds only `127.0.0.1`. It serves no files, stores
no sessions, and accepts no supplied code. Vite proxies its relative
`/api/workbench` routes. Default website origins are localhost/127.0.0.1 on
ports 5173 and 5174; add `--allow-origin http://127.0.0.1:PORT` for another
local port. Restart the bridge after engine source changes. A different engine
fingerprint prevents continuation of an old record; offline playback remains
available.

For a complete scripted saved-record example:

```powershell
python workbench_demo.py > saved-trace.json
```

The small Python API is `start_record`, `apply_command`, and `validate_record`
from `workbench.py`. See [the versioned record contract](specs/2026-10-24-trace-workbench.md).

## Tests

```powershell
python -m pytest -q
```

Expected baseline: 1,050 passing tests, 1 skipped (with `--ignore=vd_compiler_lab`).
