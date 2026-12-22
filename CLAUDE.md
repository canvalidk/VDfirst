# CLAUDE.md

Orientation for Claude working in this code repo.

## What this is

The Valid Dictionary (VD) engine is a research codebase for modelling
dictionary entries, headword-aware tokenisation, dependency graphs, and
law/house detection. Newton mechanics is the primary case study.

This repository is intentionally code-only. Broader theory notes, PDFs,
spreadsheets, and design archives live outside this repo. Treat this repo
as the implementation/test surface.

## Files

- `engine.py` - `VDInstance`, `Tokeniser`, `Entry`, dependency graph,
  three-cycle / law / house detection, structural audits, and
  `analyse(text) -> Definiens`.
- `application.py` - parameterized-headword signatures and calls, arity
  checks, and simultaneous flat partial instantiation.
- `residual.py` - `Residual` type. Positional latent strings + holes.
- `definiens.py` - `Definiens` type. `Residual` paired with parallel
  headwords. Tokeniser output and simulator-facing object.
- `simulator.py` - read-only inspection oracle over a `VDInstance`.
- `demand.py` - demand graph and trace state over immutable `Definiens`
  objects.
- `prediction_set.py` - immutable claim projection and current response support.
- `object_trace.py` - a trace run by the `vd_compiler` evaluator: acts, corrections,
  opened objects. `object_trace_demo.py` works the springs with real objects.
- `vd_compiler/` - the evaluator (prototype 2): `terms.py` cells and values,
  `vm.py` evaluation by need, `ir.py` compiled entries, `theory.py` a dictionary
  and the kinds of object apart.
- `correction_demo.py` - parameterized mistake/reopen/correction walkthrough.
- `workbench.py` - bounded JSON trace records, commands, snapshots and exact replay.
- `workbench_server.py` - stateless loopback-only website bridge.
- `workbench_demo.py` - scripted full-record export for save/reopen examples.
- `repl.py` - command loop for simulator inspection and trace commands.
- `run_repl.py` - launcher for the Newton simulator REPL.
- `newton.py` - Newton case study entries.
- `display.py`, `viz.py` - report rendering and graphviz output.
- `vd_demo.py` - demo entry point.
- `test_*.py` - unit tests. Treat tests as the API contract.

## Current State

- `Residual`, `Definiens`, `Tokeniser.analyse`, `VDInstance.analyse`,
  `Simulator` inspection primitives, demand graph state, trace
  bootstrap, and REPL trace commands are implemented.
- The REPL exposes `help`, `headwords`, `count`, `recall`, `trace`,
  `expand`, `inject`, `flatten`, `return`, `onward`, `events`,
  `worklist`, `goto` / `go to`, `state`, `up`, `cancel`, `reduce`,
  `unreduce`, `fold`, `tidy`, `brace`, `unbrace`, and `set`
  (reduce/replace/cleanup policies).
  `back` was removed per ADR 5 (no severing).
- `run_repl.py` is the Newton simulator entry point.
- Cycle information is implemented: `Demand.ancestor_cycle`, worklist
  cycle suffixes, and the expand revisit warning (exact-string headword
  call match).
- Parameterized headwords are implemented as an explicit prototype:
  underscores introduce positional arguments, one signature is allowed per
  stem, under-application leaves remaining formals visible, over-application
  errors, and expansion instantiates simultaneously before lazy tokenisation.
  See `specs/2026-09-01-vd-parameterized-headwords.md`.
- Reduction is implemented end to end: the `reduced` overlay on
  `Demand` (short-circuit in both render pathways, `unresolve`
  clearing up the ancestor chain) plus the REPL surface — `reduce`,
  `unreduce`, `fold` (post-order sweep), `set reduce <on_settle|off>`,
  and prompt-only on-settle offers (EOF/empty skips; printed output
  unchanged unless an offer is accepted). Decision record: reduction
  spec §13.
- Residual cleanup is implemented end to end: `set_latents` /
  `clean_recall_text` on `Demand` (gap-wise latent edits, headwords
  never in the input), the `tidy` sweep (scopes active | subtree |
  all), prompt-only cleanup offers per `set cleanup
  <on_settled_only|on_every_resolution|off>`, reduce-before-clean
  choreography with masking. Decision record: cleanup spec §11.
- Degree-0 return is implemented: parked gates (focus stays at the
  deepest newly settled frame), `reduce` pops one frame on success,
  `onward` routes to the deepest unresolved ancestor, and
  `Demand.degree` counts open holes in a subtree. `back` is removed;
  committed trace structure is never destroyed (ADR 5, no severing).
- Prediction recording and parameterized calls are integrated. Reduction,
  injection and cleanup preserve frozen evidence. `predictions [json]` exports
  history and current support; `classify` supplies labels without verification.
  `down <pos>` revisits settled children. Reopening or changing a child clears
  consuming reductions up the parent chain while retaining their events.
  See `specs/2026-10-24-prediction-correction.md` and `correction_demo.py`.
- The version-1 workbench protocol can start small traces, expand/recall,
  inject, reduce/reopen and clean literal prose. It stores exact dictionaries,
  questions, commands, events, frame trees and prediction sets. Full replay
  validates all saved snapshots before continuation; scientific claims remain
  unchecked. The optional website bridge is stateless and loopback-only.
  See `specs/2026-10-24-trace-workbench.md`.
- Every step that changes what a trace says is recorded with frozen evidence:
  the starting demand, entry applications and recalls (with the entry, its
  parameter bindings and the other definitions available), headwords left
  unexpanded, supplied inputs, reductions, cleanups and reopenings. The
  prediction set (schema 3) lists every recorded step and prunes nothing;
  organizing and testing the list are separate layers. Use
  `Trace.expand_node` / `Trace.recall_node`, not direct `resolve_*` calls.
  See `specs/2026-11-11-record-every-step.md`.
- The workbench bridge also takes `flatten` and `issue`. Issuing records the root
  result as the trace's answer and freezes what it rested on; nothing is locked,
  and a redo is issued again. Issued results are in `prediction_set.issued`
  (schema 4), apart from the candidates. See
  `specs/2026-11-12-workbench-flatten-and-issue.md`, whose section 10 lists what a
  website client must handle.
- Arguments may be lists (`[a,b]`) or tagged values (`A:x`), and formals may be
  patterns (`[]`, `[h|t]`, `TAG:x`), so several entries can define one stem as
  clauses. An entry answers a call only if the arguments have the form it
  requires; when one entry is left the choice is forced, and the entry step
  records every clause and which fit (schema 5). Prototype: see
  `specs/2026-11-12-structured-arguments.md` and `member_list_demo.py`.
- The text of a trace marks what has been dealt with. A bare headword is still
  to be expanded; `{definition text}` is an expanded one; `{headword}` is one
  left unexpanded (`flatten`). The braces are plain text that nothing reads,
  and `Trace.set_braces_node` (`unbrace` / `brace`) takes a pair out or puts it
  back as a recorded edit. A value never answers a bare headword:
  `Trace.expand_node(..., replacement=...)` applies an entry, leaves the
  headwords still in its text unexpanded, and replaces the text, as three
  recorded steps. `Trace.inject_node` takes only a fuller call of the demanded
  headword. A response may keep a headword left unexpanded by writing it in
  braces (`split_response`, `Demand.instances`). Prediction-set schema 6 adds
  no field; the quoted text follows this convention. Prototype: see
  `specs/2026-11-15-braces-and-replacement-at-expansion.md`, whose section 10
  lists what it leaves open.
- `hypothesis_set.build_hypothesis_set(prediction_set)` is the first piece of
  the organizing layer: for one issued result it sorts the steps it rested on
  into the prediction, the theory side and the members. It reads the record
  and changes nothing. See `specs/2026-11-12-hypothesis-set-view.md`.
- Every step can say who answered it: a person, an AI or a named tool
  (`demand.Responder`; `Trace.start(..., by=)`, `with trace.answered_by(...)`,
  `by` on bridge commands, `set by` in the REPL). The engine still calculates
  nothing and treats every answerer alike. Unmarked means "not recorded",
  never "a person"; do not add a default. Schema 7 adds `by` to candidates
  and issued results, and the hypothesis-set view shows it beside each member.
  Prototype: see `specs/2026-12-22-who-answered-each-step.md`.
- `ObjectTrace` runs a trace on the `vd_compiler` evaluator, which is weak head
  normal form by need. Kinds of object are declared apart from the dictionary
  (`Theory(name, dictionary, kinds)`). An opened object is recorded with what was
  recovered from it (schema 8) and is never a member of the hypothesis set. The
  evaluator opens arguments when a match needs them; it never calculates, never
  answers a condition and never picks among entries that fit. Input against
  worked out is unsettled: do not build it in. The older `Trace` is unchanged and
  still behind the REPL and the website bridge. Prototype: see
  `specs/2026-12-22-objects-by-need.md`, whose section 10 lists what it leaves open.
- Expected test result: 1,050 passing tests and 1 skipped, run with
  `--ignore=vd_compiler_lab` (that folder has its own requirements).
- Next likely work: Design 2.1 interaction integration, richer trace
  presentation such as `tree` or `show <headword>`, and any automated
  compression-on-resolve UX if it is still wanted.

## Conventions

**Tests.** Run:

```powershell
pytest test_*.py
```

All tests are pure unit tests against in-process `VDInstance` objects.

**Imports.** The active test/run flow is flat-module style from the repo
root:

```python
from residual import Residual
from engine import VDInstance
```

Older presentation/demo modules may still have package-style imports.
Do not mix import styles within a module. If converting layout, convert it
deliberately across the repo.

**Mutation discipline.** `VDInstance` is mutable only through `append`,
`append_many`, and `retokenise`. Graph construction, law detection,
audits, and analyses are computed on read. `Residual`, `Definiens`, and
simulator outputs are immutable; `fill` returns new instances.

## Principles

**Append-only log.** Entries are added, never removed or edited in place.
Redefinition creates a new entry; the old one stays.

**Mechanical / residual split.** Tokenisation, graph construction, cycle
detection, law detection, degree computation, and audits do not take
human judgment as input. Human input belongs in the residual/simulator
layer.

**Wall principle.** Human inputs land at walls/peripheral entries, not at
triplets.

**Read-only simulator over engine.** `Simulator` must not mutate
`VDInstance`. Trace state belongs on the simulator side.

## Simulator Roadmap

1. Inspection primitives: done.
2. Input loop + REPL: done for inspection commands.
3. Demand graph + trace state: done in `demand.py`.
4. In-trace commands: `EXPAND`, `RECALL`, `INJECT`, navigation,
   worklist/state display, `goto`, `FLATTEN`, manual `return`, `onward`,
   event display, reduction, cleanup, and policy toggles are done.

Deferred design questions:

- Whether automatic compression-on-resolve belongs in Design 2.1.
- Whether a full `tree` command should display the demand graph.
- How much provenance should appear inline in `state`.
- What the stable taxonomy and fields for typed human-input audit records are.
- Broader REPL save/restore and persistent multi-trace sessions (the workbench
  has a separate bounded, versioned replay protocol).

## Working Pattern

1. Start with `git status`.
2. Run tests before and after implementation.
3. Read tests before changing a module with an existing `test_*.py`.
4. Keep changes tightly scoped.
5. Add or update tests for new behavior.
