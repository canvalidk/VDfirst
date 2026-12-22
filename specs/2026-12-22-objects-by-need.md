# Objects by need: prototype 2's evaluator runs the trace

- Source: Can, 22 December 2026. "separate is the whole point. thats the full integration im looking for" (kinds of object are declared outside the dictionary); "you are gonna properly implement WHNF instead of your interpretation of it no?"; "Start the branch. do as much as you find well defined."
- Role: production layer (the evaluator and the record), with one addition to the organizing layer (opened objects shown in the hypothesis set).
- Status: Implemented prototype on branch `claude/object-evaluator`. The tests are the contract.
- Related files: `vd_compiler/terms.py`, `vd_compiler/vm.py`, `vd_compiler/ir.py`, `vd_compiler/effects.py`, `vd_compiler/record.py`, `vd_compiler/theory.py`, `object_trace.py`, `prediction_set.py`, `hypothesis_set.py`, `object_trace_demo.py`, `test_objects_by_need.py`, `test_object_trace.py`
- Related specs: `2026-11-11-record-every-step.md`, `2026-11-12-hypothesis-set-view.md`, `2026-11-12-structured-arguments.md`, `2026-11-15-braces-and-replacement-at-expansion.md`, `2026-12-22-who-answered-each-step.md`
- Related ADRs: none.

---

## 1. Purpose

A trace should show which objects it went through because it had to. That needs an evaluator in which an object stays closed until something is recovered from it: weak head normal form (WHNF), evaluated by need. Prototype 2 (`vd_compiler/`) has such an evaluator. The shared core has the record, the hypothesis set and who answered. This segment makes the evaluator run the trace and keeps the shared core's record.

What "there" means is the user's and is not decided by code: an object is there when the correct predicting model was forced to recover information from it in WHNF. The record only says what this run opened and what it recovered.

## 2. Scope

1. A theory is two separate things: a dictionary (headwords and definitions) and the kinds of object.
2. The evaluator is WHNF for objects, lists and tagged values, with nothing opened that was not needed.
3. A person, an AI or a tool answers a trace that the evaluator runs. They can work on any open wording in any order, correct an earlier step, and issue a result.
4. One record, holding what the shared core records and also each object opened, what was recovered from it, and each value that was used at more than one place.
5. The hypothesis set of an issued result lists the opened objects apart from the members.
6. Existing dictionaries written with underscores (`mass_p`) run unchanged and give the record they gave before.

## 3. Non-Goals

- Which kinds exist in Newton, what belongs to each, and which Newton entries should take an object. No Newton entry is changed.
- Input against worked out. Prototype 2 marks an answer to a `[wall]` entry as a different kind of step, and a claim made by an `[entail]` entry as another. The trace here ignores both marks: such an entry is a wording like any other.
- Whether an object opened only to rule out an entry counts as there. It is recorded and labelled as that.
- Where particular objects are introduced. A question may make one (`net-force(new MaterialObject('A'))`), and prototype 2's entries that make one still work.
- The interaction set as an attribute of the particle.
- Replacing the old trace, the REPL or the website bridge. They are untouched.

## 4. What Prototype 2 Did

Found by running it at `3eb7127`. Each now has a test in `test_objects_by_need.py`.

1. Matching on a list opened every member. A tag opened what it wraps.
2. Opening an object opened its name and the object of its more general kind.
3. Every argument that some entry looks at was opened, even when an earlier argument already ruled that entry out.
4. An object opened to rule an entry out was missing from the answer's dependencies.
5. A slot that no entry defines counted as "not 0", so the wrong entry was used for it.
6. `new M('A', base = b, x = 2)` changed `x` inside `b`.
7. A headword without arguments, and an object's slots, were recorded at the place that used them first. Working in another order moved them.
8. A long recursion was reported as a loop, and whether it was could depend on what was opened first.
9. A slot whose headword takes no argument, or more than one, crashed or gave another headword's value.
10. A run in which a headword of a wording had no value could not be checked by doing it again.

Two more, seen in its automatic runner and not carried into the trace: it drops an entry that fits when another is more specific, so the choice is never offered; and it asks only after every headword in a wording has been opened, left to right, so a correction means a new run.

## 5. Behaviour

### 5.1 A theory

`Theory(name, dictionary, kinds)`. The dictionary holds entries only; the kinds hold `record` lines only. Each refuses the other's lines. Each has its own hash. `Theory.from_vd(text)` splits one of prototype 2's files.

A dictionary has one of two writings. One reader per theory reads its entries, the question and the answers.

- *Brackets*: `mass(MaterialObject(p)) := the mass of p`. Prototype 2's. What follows `=` is an expression, and so is a question that can be read as one. Everything else is prose, a wording. In prose a slot is read only from a parameter (`p.mass`), not from a headword (`A.mass`).
- *Underscores*: `mass_p`. `Theory.from_instance(vd_instance)` hands these to the shared core's own code: its tokeniser, its instantiation, its rule for which entries fit. Arguments are spellings and none is opened. A call may leave arguments out. Entries keep their numbers from 0. Only brackets can ask for an object.

### 5.2 WHNF

A *cell* is a value that is known, or a closed expression with a label. Opening a cell evaluates it to its outermost form and keeps the result, so it is evaluated once. A cell's label never changes, whatever has been opened. A value named in a reason, or passed on to a person as it is, reads by its labels too, so that does not depend on what was opened before.

1. A list, a pair `[h|t]` and a tagged value keep their parts in cells.
2. An object keeps its name, its slots and the object of its more general kind in cells.
3. Each entry is matched by itself, its arguments left to right. An argument is opened only if the match reaches it. The order of the entries changes neither what is opened nor what is reported.
4. A match has three outcomes: it fits, it does not fit, or it cannot be told yet. It cannot be told when the argument waits for an answer, has no value, or is something no entry defines. It also cannot be told when it is one of two values and the condition between them is not settled. Then the demand waits, and that entry is not recorded as ruled out.
5. A plain parameter opens nothing. If no entry of a headword looks at the object, `mass(p)` uses the entry as written, even beside a slot `p.mass` that was given. If some entry looks at the object, the object is opened, and if it has that slot the slot answers.
6. The declaration says an object is of a more general kind, so that does not open the general object. Reading a slot that belongs to the general kind does. Naming such a slot (`M(p, position = x)`) does not. A supplied `base` can make an object something its declaration does not say; it is opened when that is asked, and each object asked is recorded. If the `base` cannot be had, or not yet, it cannot be told whether the entry fits, also when the entry only names a slot, and a slot looked for in it waits with it. A `base` of the wrong kind is reported when it is read. What had to be opened and asked to tell its kind is recorded for whoever reads it, the first time or later.
7. A slot asks about the outermost object when the evaluator made the general object itself, and about the supplied object when a `base` was supplied. Giving a slot anew over a supplied `base` is like updating a record: `base` is not changed, and values already defined from the old slot stay as they were.
8. A headword answers for a slot only if it takes the object and nothing else.
9. A step depends on every cell it looked into, whether or not it was open already, and for whatever reason. When something is recovered from an object, the step says what: its kind, that it is not of some kind or form, a slot, that it has no such slot, the object it was made over, its name, or that it was shown in a wording, by itself or in a list. A step that only passes an object on recovers nothing itself.
10. A value that needs itself is a loop, and so is an object that is made over itself, once a slot or a kind is looked for there. The loop is named by all that is in it and not by what led to it, in the same way wherever it is come upon. Which steps and objects are listed behind an answer that is a loop can still depend on where the loop was entered. A list or an object may contain itself: it can be matched and shown, and only asking for the whole of it is a loop.
11. Too many entries inside one another is an error, `TooDeep`, and is never kept as a value. So are a list that has not come to its end after 1,000 members, where all of it is to be printed, a printed value of more than 100,000 parts in all, an object made over more than 1,000 others, and an expression of more than 10,000,000 characters with its arguments written out. What is open already takes no room, so whether the limit is met can depend on what was opened before. No value does.

### 5.3 Places

Every wording and every choice of entry has a place whose name depends only on the dictionary, the question and the entries chosen, never on the order of work. A slot has one place under its object. The question is at `root`; a headword that is itself called `root` is at `root()`. With brackets, a headword without arguments has one place for the whole trace. With underscores each mention has its own, because there the object is often only in the prose: "the net force of cart A minus the net force of cart B" is two demands.

### 5.4 The trace

An `ObjectTrace` is a theory, a question and a log of acts. The state is worked out from the acts that stand, by running the evaluator again after each. The log only grows.

| Act | At | Effect |
|---|---|---|
| `open` | a closed part of a wording | the evaluator opens it |
| `leave` | closed parts, or all of them | they stay unexpanded, in braces |
| `supply` | a call (underscores only) | another call of the same headword, with no fewer arguments, is opened in its place |
| `choose` | a demand that several entries fit | that entry is used |
| `answer` | a wording with every headword dealt with | the wording is replaced |
| `reopen` | an earlier act | it and every act that rested on it are set aside |
| `issue` | the question, with every headword dealt with, or once it can have no value | the result and what it rested on are frozen |

The rules of the braces spec hold. A bare headword is still to be expanded; braces are round one that has been dealt with. A value never answers a bare headword. A response may name only headwords that were left unexpanded, in braces. A closed member of a list, or an object's closed name, shown in a wording is dealt with like a headword. A name is closed if there is anything closed in it, such as a headword in a list. With underscores the spelling alone tells whether an entry fits a call, so opening one that no entry fits is refused and it can be left.

**What a wording is worth.** An answer that is a list, a tagged value, a whole number, or `true` or `false` in the shared core's grammar has that form, and an entry can match on it. The names inside such a value are not headwords. Any other answer is text. A wording that nobody has answered can be shown inside another, and the outer one can be answered first; but its form is not known, so a match on it waits, unless its text is already such a value, as in `count := 0`. So does a match on an answer that still names a headword in braces. A definition that is one headword and nothing else has that headword's value. A part taken out of a value is that part and reads as that part: the first member of an answered list is not the list. When something opened in a wording has no value, the wording has none either. A definition that is one headword still has that headword's value: a list is a list when one of its members has no value.

**The evaluator's own steps.** It opens by itself what is needed for the form of a demand, a condition, the side a condition takes, the object a slot is read from, and a definition written with `=` that is only another headword. That is the need the record is for. A definition written with `:=`, or with underscores, is a wording, so a person opens its headword. An entry step that nobody opened or chose is marked as answered by the tool `evaluator`. Any other entry step is marked with whoever chose the entry, or whoever opened the headword when only one entry fitted. Opening a slot that was given as a headword opens that headword. It is one step for as long as that entry stays in use there and rests on the same steps, and it is by whoever first brought it into use, also when a later act needs it too.

**Conditions.** With brackets, `if c then a else b` after `=` or as a question, and a wording that is only `if c then a otherwise b` with three headwords, takes a side when `c` is answered `true` or `false`. The answer is a step like any other, so taking the wrong side is a member. A condition that is something no entry defines has no answer, and the demand stops there. With underscores "if" is a word like any other, as before. The evaluator never judges a condition and never does arithmetic: the number after n is answered too.

**Corrections.** An act rests on the acts behind the wording it was given for, and on the acts that led to its place: the answers that decided an entry, the choices, the conditions, the headwords opened on the way. A member of a list, or a name, that is shown in a wording is there because of the value it is part of, so an act on it rests on what gave that value, also when it is a member of a member or of a rest that was opened there. What only used a list does not rest on what was done with its members where the list is shown. Setting an act aside sets all of those that rest on it aside. An act on several parts goes as a whole. A place that was reached in two ways keeps its acts while one of them stands, so with brackets what was done at a headword without arguments stays for as long as that headword is reached at all. Answering inside a wording that was already answered changes that wording, so its answer is set aside as well. A new answer over a former one keeps the former one behind it, and sets aside what was done elsewhere because of the former one, also when it says the same. Nothing that was set aside comes back by itself.

**Refusals** change nothing. An act that would make a value need itself is refused. The headword can be left instead; if an answer or a choice led there, the act that opened it has to be set aside first.

### 5.5 The record

`ObjectTrace.prediction_set()` gives the shared core's prediction set with additions, as schema 8. The old trace still gives schema 7.

- `predictions`: the question, entry applications, headwords left unexpanded, supplied calls and answers, each with its evidence and who answered. The evidence of an answer is everything its wording showed: what was opened in it, what was left in it, and the answers whose values are written in what was left. A step is numbered when it first appears and never renumbered or dropped.
- `objects`: each object now opened: its place, kind, name as written, and every recovery from it, with the place that did it, whether or not the result rests on it. `objects_in_history` holds what was opened in work since set aside or replaced.
- `shared`: each value now used at more than one place, with the wordings and demands that used it. Passing a value on is not a use. Two demands in one wording are two places. An object is listed under `objects` and not here. A number, list or tagged value that is written out counts where it is what an entry or a slot is, however the slot is read, and not where it is an argument. A part with no place of its own, such as a member of an answered list, counts as a use of that list.
- `issued`: as before, and the objects and shared values the result rested on, and only those, frozen. A result that has no value rests on what stopped it.

### 5.6 The hypothesis set

Objects are listed apart from the members. Each says what was recovered. One is marked as opened only to rule out an entry when everything recovered from it was for an entry that it then ruled out. None is a way for the result to fail.

## 6. Data Model

- `terms.Cell` is `Term | Thunk`. `TermList(items, rest)`, `Tagged(tag, value)`, `RecordValue(ctor, name, fields, base, ...)` hold cells. `terms.Waiting(place, text)` is a halt that says what has not been answered yet.
- `record.StepRecord.recovered`: `RecoveryRecord(object, what, detail, entry)`. `what` is `kind`, `ruled-out`, `not-kind`, `slot`, `no-slot`, `base`, `name` or `shown`; `entry` is the entry being matched, if it was for that.
- `ir.CompiledDictionary.spelled`: set for underscores; answers which entries fit a call and what their text is.
- `theory.Theory`; `object_trace.Act`, `Part`, `Place`, `ObjectTrace`.
- `prediction_set.StepEvidence`, `Recovery`, `OpenedObject`, `SharedValue`, `IssuedObjectResult`, `ObjectPredictionSet`; `HypothesisSet.objects`.
- Saved form: `{"format": "vd-object-trace", "version": 1, "theory", "question", "by", "max_depth", "acts", "record"}`. Loading does the acts again and refuses if the record differs.
- `vm.verify_replay(compiled, record, max_call_depth, prefers_specific)`: a run of the automatic readers is checked by doing it again with the limits it had.

## 7. API

`ObjectTrace(theory, question, by=None, max_depth=250)`; `.text`, `.is_complete`, `.places()`, `.to_do()`, `.standing()`; `.open(place, part, by)`, `.leave(place, *parts, by)`, `.supply(place, call, part, by)`, `.choose(place, entry, by)`, `.answer(place, text, by)`, `.reopen(act, by)`, `.issue(by)`; `.prediction_set()`; `.to_dict()`, `ObjectTrace.from_dict(data)`. One part is opened at a time, and who acts is given by name (`by=`). Every act returns its number. `reopen` takes that of an act that still stands, other than an `issue` or a `reopen`.

`py -3 object_trace_demo.py` (`--steps`, `--json`) works the two hanging springs with real objects, with a slip that is then corrected.

## 8. Test Contract

`test_objects_by_need.py`: each point of §5.2, and that the order of the entries changes nothing.

`test_object_trace.py`: every act, and each refusal a person can meet; twelve random orders of the contribution sum and six of the springs with objects give the same places, result, support, objects and shared values, and six of the shared core's springs the same places, result and support; corrections; save and load. On the shared core's own dictionaries, unchanged, the springs (both blocks) and the correction example give exactly the claims, wording and support of the old trace. The springs with real objects give the number prototype 2's calculator gives.

Checked outside the test suite, because the dictionary is in another repository: Newton Design 3's cart question on its 30 entries as they are gives the old trace's claims and hypothesis set.

## 9. Provisional Decisions

1. **What rests on a corrected step is set aside, not kept if the wording happens to be the same.** A force's wording does not show which list of members led to it. The cost is that some work is done again. The old trace kept answers beside the corrected one. An answer given again with the same text counts as a correction too.
2. **One meaning per bare headword, with brackets only.** The two writings differ here. With underscores the old behaviour is kept, since Newton's entries need it.
3. **Kinds are written with prototype 2's `record` lines.**
4. **A list needs the shared core's grammar**, so `[a, b]` with a space is text.
5. **A made object's name in the record is as written** (`who`), and what it turned out to be is in the recovery.
6. **An answer is never an object.** Only an entry or the question can give one.

## 10. Open Questions

- Whether an object opened only to rule out an entry is there. Not marked as such: an object that fitted what the entry asks, where another argument then ruled the entry out.
- Whether particular objects belong in the dictionary, in the question or in a third place.
- How an entry that takes an object is written in a dictionary with underscores.
- Not brought over from the old trace: inserting an entry's text without expanding it (`recall`), wording clean-up, taking out braces. The REPL and the website still use the old trace. The command line of `vd_compiler` runs the evaluator with its own automatic and question-by-question readers, not `ObjectTrace`.
