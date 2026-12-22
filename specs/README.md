# VDfirst Specs Archive

This folder stores the simulator specs used to guide implementation.
They are preserved as design/history documents, not as the sole source
of current behavior. When behavior and a spec differ, the tests and
current code are the implementation contract.

## Files

- `STATUS.md` - current maturity/status map for active and historical specs.
- `SPEC_TEMPLATE.md` - template for future specs.
- `2026-05-08-simulator-mvp.md` - base simulator inspection layer.
- `2026-05-12-simulator-repl.md` - phase 2 inspection REPL.
- `2026-05-12-simulator-demand.md` - phase 3 demand graph and trace state.
- `2026-05-12-simulator-intrace.md` - phase 4 trace-mode REPL commands.
- `2026-05-13-simulator-polish.md` - pre-handoff polish pass.
- `2026-05-28-lazy-vd-language-draft.md` - draft design for evolving
  the simulator toward lazy evaluator/programming-language behaviour.
- `2026-05-28-simulator-role-cleanup-segment-1.md` - manageable first
  cleanup spec for clarifying simulator command/function roles.
- `2026-05-28-trace-flatten-events-segment.md` - implemented segment
  adding trace-level `FLATTEN`, tokeniser escapes, and event history.
- `2026-06-10-vd-residual-cleanup.md` - draft backwards-pass residual
  prose cleanup spec for settled trace text.
- `2026-06-10-vd-reduction.md` - draft backwards-pass reduction overlay
  spec for settled demand nodes.
- `2026-06-10-vd-cycle-info.md` - draft trace cycle-information surface.
- `2026-09-01-vd-parameterized-headwords.md` - implemented prototype for
  underscore function calls and flat partial instantiation.
- `2026-10-20-prediction-set-segment.md` - recorded responses, classifications,
  and prediction candidate export.
- `2026-10-24-prediction-correction.md` - integrated parameterized traces,
  current recorded support, and mistake/correction demo.
- `2026-10-24-trace-workbench.md` - portable replayable records, local HTTP
  bridge and live website workbench boundary.
- `2026-11-12-hypothesis-set-view.md` - the hypothesis set of an issued result,
  as a view that sorts the record and removes nothing.
- `2026-11-12-structured-arguments.md` - list and tagged arguments, clause
  patterns, and choice of definition by the form of an argument.
- `2026-11-12-workbench-flatten-and-issue.md` - bridge commands for leaving a
  headword unexpanded and for issuing a result; what a website client must handle.
- `2026-11-11-record-every-step.md` - every trace-changing step recorded with
  evidence and listed unpruned; production kept apart from organizing and testing.
- `2026-11-15-braces-and-replacement-at-expansion.md` - braces round every
  headword that has been dealt with; a value replaces a definition's text and
  is never typed at a headword; what a website client must handle.
- `2026-12-22-who-answered-each-step.md` - every step can say whether a person,
  an AI or a named tool answered it; the hypothesis set shows it.
- `2026-12-22-objects-by-need.md` - objects opened by need to weak head normal
  form, kinds declared apart from the dictionary, and a trace that records which
  objects a run opened and what it recovered from them.
