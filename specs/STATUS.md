# Spec Status

This file tracks which specs are active, historical, or only exploratory.

## Maturity Labels

- Sketch: rough idea, useful for thinking, allowed to be wrong.
- Draft: coherent proposal, not yet committed as an implementation target.
- Accepted: agreed target for upcoming implementation.
- Implemented: code and tests exist; tests are the current contract.
- Superseded: kept for history, no longer current.

## Active Specs

| Spec | Status | Role |
|---|---|---|
| `2026-05-28-lazy-vd-language-draft.md` | Draft | North-star design for lazy evaluator/programming-language behaviour. |
| `2026-09-01-vd-parameterized-headwords.md` | Implemented prototype | Underscore calls and flat partial instantiation; replaceable arity/binding band-aids recorded explicitly. |

## Implemented Historical Specs

| Spec | Status | Role |
|---|---|---|
| `2026-05-08-simulator-mvp.md` | Implemented | Base simulator inspection layer. |
| `2026-05-12-simulator-repl.md` | Implemented | Phase 2 inspection REPL. |
| `2026-05-12-simulator-demand.md` | Implemented | Demand graph and trace state. |
| `2026-05-12-simulator-intrace.md` | Implemented | Trace-mode REPL commands. |
| `2026-05-13-simulator-polish.md` | Mostly implemented | Polish pass; some compression automation deferred. |
| `2026-05-28-simulator-role-cleanup-segment-1.md` | Implemented | Behaviour-preserving cleanup of recall/expand/inject roles. |
| `2026-05-28-trace-flatten-events-segment.md` | Implemented | Trace-level `FLATTEN`, backtick escapes, first event history, and manual return. |
| `2026-06-10-vd-cycle-info.md` | Implemented | Trace cycle information without blocking expansion; exact-string match key. |
| `2026-06-10-vd-reduction.md` | Implemented | Backwards-pass reduction overlays plus reduce/unreduce/fold REPL surface; resolutions in spec §13. |
| `2026-06-10-vd-residual-cleanup.md` | Implemented | Residual prose cleanup: gap-wise latent edits, tidy sweep, prompt-only offers; resolutions in spec §11. |
| `2026-06-11-vd-degree0-return.md` | Implemented | Degree-0 return: parked gates, reduce pops a frame, `onward`, `back` removed per ADR 5. |
| `2026-10-20-prediction-set-segment.md` | Implemented | Frozen response evidence, trace-derived prediction candidates, explicit categories and JSON export. |
| `2026-10-24-prediction-correction.md` | Implemented | Parameterized prediction traces, current recorded support, consumer invalidation and correction demo. |
| `2026-10-24-trace-workbench.md` | Implemented prototype | Versioned JSON records, exact command replay, frame/result/prediction snapshots and local website bridge. |
| `2026-11-12-hypothesis-set-view.md` | Implemented prototype | Organizing layer: the hypothesis set of one issued result as a view over the prediction set. |
| `2026-11-12-structured-arguments.md` | Implemented prototype | List and tagged arguments, clause patterns on formals, choice of definition forced by form and recorded as such (schema 5); member-list demo. |
| `2026-11-12-workbench-flatten-and-issue.md` | Implemented prototype | Bridge commands `flatten` and `issue`; issued results listed apart from candidates (schema 4); client notes for the website. |
| `2026-11-11-record-every-step.md` | Implemented | Evidence for every trace-changing step (question, entry application, recall, unexpanded headword, reopening); the projection lists every step unpruned (schema 3). |
| `2026-11-15-braces-and-replacement-at-expansion.md` | Implemented prototype | Bare headword still to expand, braces round one dealt with; braces removable by a recorded edit; a value replaces a definition's text at expansion; `inject` takes a fuller call only; responses may keep a headword left unexpanded (schema 6). |
| `2026-12-22-who-answered-each-step.md` | Implemented prototype | `by` on every recorded step: a person, an AI or a named tool, or not recorded (schema 7); shown beside each member of the hypothesis set. |
| `2026-12-22-objects-by-need.md` | Implemented prototype | Prototype 2's evaluator, made proper WHNF, runs the trace: a theory is a dictionary and the kinds of object apart; the record says which objects were opened and what was recovered (schema 8); shown in the hypothesis set apart from the members. |

## Next Likely Spec Segments

- Revisit parameterized-headword overloading/binding after representative use.
- Richer audit records.
- Typed human-input commands.
- Richer trace presentation such as `tree` or `show <headword>`.
- Newton proof-trace integration once a representative problem is chosen.
