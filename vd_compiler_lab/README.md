# Can two substitutions give us a VD evaluator?

This folder is a standalone compiler experiment. It runs independently of the VDfirst engine in the parent directory. From this folder, try a [saved explanation](force-trace.json) with Python 3.10 or later. Compiling a new question and running the tests also require [Go Jsonnet](https://github.com/google/go-jsonnet/releases/tag/v0.22.0) on `PATH` or the `JSONNET` environment variable set to its executable path.

```sh
python compile_vd.py --explain-trace force-trace.json
python compile_vd.py --scene force.jsonnet B.net_force --explain
python verify.py
```

**Yes for a first-order lazy language, under explicit assumptions about the reader.** The compiler can leave argument binding, suspension, sharing, recursion and return to an existing runtime. When the runtime demands a call, a picker selects a definition. When it encounters an operation, a reader interprets a residue with lazy holes.

The interesting requirement is that the reader can decide **which holes to demand**. With all operands evaluated in advance, the recursive factorial entry would call itself even at zero.

## Calling R

[R](R.libsonnet) is an ordinary Jsonnet function. You can use it inside a host expression without running the compiler.

```jsonnet
local R = import 'R.libsonnet';
local echo = { interpret(text, holes): text };
[
  R(0),                              // numeric 0 from the default reader
  R(0, reader=echo),                 // the string "0"
  R('2') * 3,                        // native multiplication
  R('□ times □', [R('2'), R('3')]), // multiplication via the reader
]
```

Each demanded call passes the wording and its lazy operands to the reader once. Zero holes means the reader can respond immediately. The returned value goes directly to the caller, even if the response is identical to the original string. The default reader recognises unsigned decimal integers, a single pass-through hole and the operations in [reader.libsonnet](reader.libsonnet). Unknown wording produces an explicit error when demanded.

The lab supports two ways of writing bodies together in [one dictionary](words.vd).

```text
two := 2
three := 3
product := two times three
double(x) := x times two
dozen() = double(product())
```

With `:=` the entire body is wording. The compiler replaces parameters, zero-argument headwords and simple calls such as `mass(p)` with holes. Parameters take precedence over bare headwords. It then generates one call to R, including for `two` and `three`. This initial syntax trims surrounding whitespace and reserves □ for generated holes. Use the existing `=` expression syntax for nested calls. Ordinary literals there retain their host meaning. A definition can opt in explicitly with `f() = R(0)`. In the expression syntax, pass each hole as a separate argument, as in `R("□ times □", 2, 3)`. The compiler collects them in the array used by Jsonnet.

## Calling a definition that needs input

The [input example](inputs.vd) contains three entries.

```text
two = input()
three = input()
product = two times three
```

Run `.\run.ps1 --dictionary inputs.vd 'call product'` in this folder. The question can also be written as `product` or `product()`. A sample session follows.

```text
two = 2
three = 3
call product = 6
```

Bare `name = wording` works like `name := wording`, with the special declaration `name = input()` for a named external value. You can also write `name() = input()`. Use `input()` as the whole body of a definition. Enter a number, a double-quoted string, `true` or `false`. A name such as `two` places no constraint on the answer.

The reader for multiplication demands both operands. An input is requested only on first demand and shared by name across all questions in one run. A fresh run starts with fresh bindings. Add `--trace` to see the supplied answers in separate `input` events and multiplication in a `reduce` event.

The Python driver handles terminal I/O. It reruns the pure Jsonnet expression with the accumulated answers after each request and retains the successful run's trace. Only the final trace is shown, so the cost of replay grows with the number of distinct inputs. To replay an example without prompting, use `execute(program, inputs={"two": 2, "three": 3})` in Python.

## Using one definition for several objects

[The particle example](particles.vd) uses a label such as `"A"` to identify a particle. The parameter `p` carries that identity to both calls.

```text
mass(p) = input()
acceleration(p) = input()
net_force(p) := acceleration(p) times mass(p)
```

```powershell
.\run.ps1 --dictionary particles.vd 'net_force("A")' 'net_force("B")' 'net_force("A")' --trace
```

Supply 3 and 2 for A, then −2 and 5 for B (type `-2` for the negative value). The three answers are 6, −10 and 6. Each `read` event names the full input call. The first read of each distinct call also produces an `input` event. Equal measurements for different particles still have separate records. Labels, units and physical assumptions are supplied by the example. The compiler does not check them.

This example assumes a single axis, frame and instant. To let acceleration vary with time, define `acceleration(p, t) = input()` and `net_force(p, t) := acceleration(p, t) times mass(p)`. Now `net_force("A", 1)` and `net_force("A", 2)` share the mass while demanding two accelerations.

## Declaring objects and inspecting their attributes

[particles.jsonnet](particles.jsonnet) defines a scene for [particles.vd](particles.vd). Both objects use one constructor and one force definition.

```jsonnet
{
  A: Particle(mass=2, acceleration=input()),
  B: Particle(mass=5, acceleration=-2),
}
```

The dictionary's `acceleration(p) = input()` requests external information. The scene specifies how to answer it for each particle. A's answer comes from the user the first time it is needed. B's is already in the scene. The `{ source: 'derived' }` marker on net force refers to the existing computation in the dictionary. A scene cannot replace that computation with an input value.

The compiler builds one [lazy Jsonnet record](https://jsonnet.org/ref/language.html#object) per object. `B.net_force`, `net_force(B)` and `net_force("B")` share its force field. Reading a field can demand other fields on the same object. The trace distinguishes `given` and `input` events and records completed attributes. The sheet combines those results with the declarations for fields that were never demanded.

From this folder, try these commands in order.

```powershell
.\run.ps1 --scene particles.jsonnet --sheet all
.\run.ps1 --scene particles.jsonnet 'B.net_force' --sheet B
.\run.ps1 --scene particles.jsonnet 'A.net_force' 'net_force(A)' --sheet A
.\run.ps1 --scene particles.jsonnet --sheet all --fill --save-sheet my-particles.md
```

1. Inspect [both sheets before evaluation](particles-before.md). No prompts or calculations run.
2. Compute B's force of −10 N without asking about A.
3. Ask for A's force twice. Enter 3 once for an acceleration of 3 m/s². Both answers are 6 N.
4. Start a fresh run that evaluates every declared field and writes the sheets to Markdown. Enter 3 again to reproduce [the filled example](particles-filled.md). Numbers in the example are in kg, m/s² and N.

Use `--dictionary` to specify a different dictionary. Otherwise a scene selects the sibling file with the same stem and a `.vd` extension. The standalone dictionary still accepts undeclared particle labels when run without a scene.

**Scope.** The constructor determines which attributes to list. Different objects of the same kind must expose the same fields. Each field currently corresponds to a one-argument headword whose definitions agree on whether it needs external input. Properties with extra arguments such as time still require an explicit call. A sheet is a report for a single run. Its derived rows retain their status and should never be reused as independent observations.

## Leaving a value symbolic

The [symbolic example](symbolic.jsonnet) uses the same [Particle constructor](particle.libsonnet) and force definition as the previous example.

```jsonnet
{
  A: Particle(mass=2, acceleration=input()),
  B: Particle(mass=5),
  C: Particle(mass=5, acceleration=-2),
}
```

| Declaration | Behaviour on first demand |
| --- | --- |
| `input()` | Request an answer and share it across this run. |
| Omitted or `null` | Keep the qualified name, e.g. `B.acceleration`, as a symbol. |
| A supplied scalar, including zero | Use the given value. |
| A derived field | Follow its entry, preserving unresolved operands. |

Run this from the lab folder to reproduce the [example sheets](particles-symbolic.md).

```powershell
.\run.ps1 --dictionary particles.vd --scene symbolic.jsonnet 'B.acceleration' 'B.net_force' 'C.net_force' --sheet all --save-sheet particles-symbolic.md
```

B's force displays as `B.acceleration × 5`. The trace records a `symbol` event containing a structured reference. The reader keeps the operation and its operands together. A quoted string such as `"B.acceleration"` remains ordinary text. Set B's acceleration in the scene or rerun the compiled program with `execute(program, inputs={'acceleration("B")': 0})` to obtain a numeric result.

The default applies to declared external attributes. The constructor emits `null` for omitted measurements. A sparse record can also inherit the names of external fields from other instances of the same kind. An unknown headword or spelling error still fails. The default VD reader preserves arithmetic and comparisons symbolically. If an unresolved condition controls a branch, evaluation stops before choosing either branch. Native mode requires concrete values.

## Presenting the computation to a reader

Use `--present` to send each demanded R call to a reader. The ordinary definition picker still selects the entry. The [presenting reader](present.libsonnet) fills the holes in order and asks for replacement text. It uses the same procedure for numbers, unknown attributes and unfamiliar wording.

```powershell
.\run.ps1 --dictionary particles.vd --scene symbolic.jsonnet 'B.net_force' 'B.net_force * 2' --present --trace
```

For example, supplying the two replies below produces the following exchange.

```text
B.acceleration times 5 -> 5a_B
5a_B times 2 -> 10a_B
```

The trace records the wording and reply at each occurrence as a `response`. The two replacements are the reader's claims. The program passes the response on as text without evaluating it as code or checking the algebra. A spelling such as `a_B` has no automatic binding to `B.acceleration`. The original attribute and the chosen notation both remain visible in the trace.

In Python, pass `present=True` to `compile_program` and supply `execute(program, respond=callback)`. The callback receives the wording and a boolean indicating a conditional. It returns nonempty text. External facts still enter via the separate `ask` callback. The driver replays earlier answers to reach each new demand.

For the standard conditional, only the condition is filled at first. Reply `:then` or `:else` to request one branch, or supply a replacement directly. The current presenting reader requests all operands for other residues. The CLI takes replies from the terminal. No external model is called.

## Asking why after a call

From this folder, run the [force definition](force.vd) with [B's measurements](force.jsonnet).

```powershell
.\run.ps1 --scene force.jsonnet 'B.net_force' --explain
```

```text
B.net_force = 15
  Because B.net_force = B.mass * B.acceleration.
    B.mass = 5 (given in the scene).
    B.acceleration = 3 (given in the scene).
  Therefore B.net_force = 5 times 3.
  The reader took “5 times 3” to mean “15”.
```

The same explanation works with a human reader. In the first command below, answer `15` at the prompt. The next two commands read the file alone. You can also open the [saved example](force-trace.json) with `--explain-trace force-trace.json`.

```powershell
.\run.ps1 --scene force.jsonnet 'B.net_force' --present --explain --save-trace my-run.json
.\run.ps1 --explain-trace my-run.json
.\run.ps1 --explain-trace my-run.json --why B.mass
```

The last question gives `B.mass = 5` because the scene supplied that value. For a derived attribute, the explanation follows its defining calculation. You can also pass a specific key from `steps` to `--why`. An attribute or step that was never reached has no recorded explanation.

The [puck example](puck-trace.json) illustrates [question normalisation](https://github.com/canvalidk/VD-docs/blob/main/Core/vd_dictionary_question_answering.md). A puck with zero net force is seen to accelerate. The reader distinguished the acceleration seen in the observation frame from the puck's inertial acceleration. The first call asks whether the two agree. The second adds a translating, nonrotating frame assumption to calculate one possible explanation. Run `python compile_vd.py --explain-trace puck-trace.json` to inspect both. The trace starts with the calls chosen by the reader. The compiler does not yet translate the original English question into those calls.

Each successful VD command records the run in memory. Use `--save-trace` to keep the record after the command exits. The JSON contains the dictionary text, questions, reader name, supplied facts and replies, so treat it as you would the original inputs. Use `--trace` for the lower-level event stream. Native mode remains a comparison run.

The [record and explanation code](derivation.py) follows [VDfirst's distinction between recording, organizing and checking steps](https://github.com/canvalidk/VDfirst/blob/main/specs/2026-11-11-record-every-step.md). This lab has its own JSON format.

* Each question points to its root step. Each call records the available labels, chosen entry and line, actual expressions, and the values demanded. A shared field points back to one calculation. Two separate calls with identical wording can have different replies.
* Each residue records its template, hole positions, references to the operands used and the resulting value. With `--present`, the exact wording and reply are saved. For an automatic reader, the displayed wording is assembled from the template and demanded operands. A conditional records which branches were requested. An unused hole has no step or value.
* Only the successful evaluation contributes steps. Replays to collect inputs and reader responses leave no duplicate evidence. The explanation follows the recorded calls and substitutions, even if an answer was wrong. It does not check arithmetic, the measurements, or the reader's reasons for a choice.

In Python, use `compile_program(..., record=True)`, then `values, events = execute(program, ...)` and `record = build_record(events)`. Call `explain(record)` or `explain(record, why="B.mass")`. The Python compiler keeps recording optional for comparison and performance tests.

## Run it

From this folder in PowerShell, try

```powershell
.\run.ps1 'multiply(6,7)' 'triangle(10)' 'factorial(5)'
.\run.ps1 --dictionary words.vd 'two' 'product' 'dozen()' --trace
.\run.ps1 'R(0)' 'R("0")' '0' '"0"' --trace
.\run.ps1 'factorial(5)' --pick multiply=addition
.\run.ps1 'factorial(0)' --trace
.\run.ps1 'factorial(3)' --mode native --emit
.\run.ps1 'factorial(3)' --mode vd --emit
.\run.ps1 --dictionary by_definition.vd --reader by_definition.libsonnet 'factorial(5)' --trace
.\run.ps1 --verify
```

The first run prints 42, 55 and 120. The repeated-addition example also reaches 120. The last runs all lab tests. On other systems use `python compile_vd.py` with the same arguments and `python verify.py` for the tests. Go Jsonnet is installed separately.

## What changes between the two translations?

[The compiler](compile_vd.py) parses one small expression language. It emits source for [Jsonnet](https://jsonnet.org/ref/language.html), a lazy functional language. Both translations run on the stock Go Jsonnet 0.22.0 interpreter. Python does no program arithmetic during compilation.

| Source | Native translation | VD translation |
| --- | --- | --- |
| A call to `multiply(a,b)` | Call a function with one body selected before execution. | Call a function whose body selects a lazy field using `pick(word, arguments, labels)`. |
| `a * b` | Use the host multiplication operator. | Use `interpret("□ times □", [a, b])`. |
| `t if c else f` | Use the host conditional. | Use `interpret("if □ then □ otherwise □", [c, t, f])`. The reader requests the condition and just one branch. |
| A parameter referenced twice | Host passes one lazy argument. | Same host binding. The two references share the result. |

See [the entries](arithmetic.vd) and [the two reader functions](reader.libsonnet). The arithmetic operators in the source abbreviate fixed wordings. To use arbitrary wording, write `R("one less than □", n)` and define its interpretation in a reader. Each square corresponds to a specific expression. The host keeps each expression suspended until the reader requests that position.

In [the second factorial dictionary](by_definition.vd), the [picker](by_definition.libsonnet) inspects the argument at each call and chooses a base or recursive definition. The body contains no conditional. At input 5 the choices are positive five times and zero once. It uses the same compiler as the arithmetic examples.

## What the evidence shows

The tests in [verify.py](verify.py) cover R directly and compare both translations on their shared expression language. The arithmetic suite compared **472 combinations** with independent Python answers, then compared the complete sequences of **97,266 observed events** between translations. It repeated the value checks with instrumentation disabled.

| Inputs | Definition choices | Cases |
| --- | --- | ---: |
| Both factors from 0 to 10 | Direct or repeated addition | 242 |
| Triangle index from 0 to 50 | Recursive or formula, each with either multiplication choice | 204 |
| Factorial argument from 0 to 12 | Either multiplication choice | 26 |

For each policy the two translations agreed on the value, chosen body labels, demands for individual operands, reduction starts and returned scalar values. A source position such as `factorial[only]/2` means the third operand of the body. The same position can occur repeatedly in a recursive trace. The comparison uses these source positions. The VD derivation record additionally distinguishes individual invocations and preserves the dictionary text.

The other tests include mutual recursion, strings, an unused infinite recursion, a shared argument evaluated once, ambiguous picks, unknown residues, malformed inputs and a machine translation.

### A counterexample to comparing answers alone

Both multiplication definitions return zero for `multiply(0, 9)`. Direct multiplication demands 9. Repeated addition sees a zero count and never asks for the second operand. Replace 9 by `1 / 0` and the difference becomes observable even without a trace.

| Question | Direct | Repeated addition |
| --- | --- | --- |
| `multiply(0, 1 / 0)` | Division by zero | 0 |

This holds in both translations. Two definitions can agree for every pair of natural numbers yet differ on a partially defined input. Recording which definition answered a question therefore matters even in elementary arithmetic.

## Why the correspondence generalises

Fix a dictionary and a choice of one definition per name. Consider closed, well-formed programs in the common source fragment with scalar results. Assume a picker that selects that same body without forcing extra arguments, a reader that requests the same operands in the same order and performs the same operations, and a host that preserves the same lazy sharing. Assume enough resources to complete the run.

**Claim.** For a finite successful evaluation, either translation has a matching evaluation in the other with the same result and the same source-level events. Internal work taken by the reader and picker is hidden.

**Argument by induction on the finite evaluation derivation.**

1. Literals return unchanged. A parameter refers to the corresponding suspended or already computed argument on each side. On first demand its evaluation is a smaller derivation, and subsequent demands reuse the result.
2. At a call, the picker selects the same body as the native translation. Arguments keep their caller bindings. The selected body has a smaller evaluation derivation even when it calls the same name recursively.
3. At an operation, the reader demands the corresponding operands in order. Apply the induction hypothesis to each demand. The primitive receives equal values and produces the same answer. For a conditional the condition agrees first, so both runs demand the same branch. The other branch requires no induction hypothesis.

Each case works in either direction. This establishes a way to embed ordinary deterministic evaluation in the two-operation model. An arbitrary reader may demand more information, make a different choice or give a wrong answer. The argument gives no automatic guarantee for such a reader.

## Can it express general computation?

[The counter translator](counters.py) gives a separate argument about expressiveness. An ideal version with unbounded exact natural numbers and unlimited evaluation resources can simulate a [universal two-counter machine](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.FSCD.2022.16). The construction uses only named calls, argument passing, a zero test, a lazy conditional, increment and decrement.

Give each instruction its own headword `pc_i(x, y)`. An increment calls its successor with one counter increased. A conditional decrement calls its zero target unchanged or its positive target with that counter decreased. A halt returns the first counter. For example, moving the second counter into the first gives

```text
pc0(x, y) = pc2(x, y) if y == 0 else pc1(x, y - 1)
pc1(x, y) = pc0(x + 1, y)
pc2(x, y) = x
```

At each instruction boundary, the two arguments denote the two counter values. Each generated body advances to exactly the next machine configuration, with no demand for the other branch. Induction on the machine steps preserves that correspondence. The only way to finish is to reach a halt. This translation works for arbitrary finite programs in that instruction set. A single fixed definition per instruction already suffices.

**Limits.** This is a mathematical expressiveness argument. The executable uses finite Jsonnet numbers, finite stack and a 30-second process timeout. The examples assume natural-number inputs. The source fragment supports first-order named calls, scalar literals, arithmetic, equality, less-than, conditionals and explicit residues. The readers are executable Jsonnet code. Natural-language understanding, human interaction and the wider VD theory have not been demonstrated here.
