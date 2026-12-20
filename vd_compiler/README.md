# VD Compiler — Prototype v2 (`vd_compiler/`)

Standalone, pure-Python 3.10+ multi-pass compiler, lazy call-by-need algebraic-effect VM, and 4-layer audit harness for Valid Dictionary (VD) theories.

## Architecture

1. **Surface Syntax & Append-Only Log** (`syntax.py`, `terms.py`):
   - Hyphenated VD headwords, pipe-plurals (`point-particle|s`), backtick escapes (`` `spring` ``), and multiple complementary entries per headword (`[chimney]`, `[corner]`, `[clause]`, `[wall]`, `[admit]`, `[entail]`).
   - Structured patterns: literals, `[]`, `[h|t]`, nested tags (`A:spring:s`), and WHNF-forcing record patterns (`MaterialObject(p)`).
   - First-class Haskell-style lazy `RecordValue`s (`record` declarations with append-only `extends` and `entails`) where demanding any field irreducibly forces the object's admission constructor to WHNF in the trace's causal provenance cone while keeping sibling fields unforced.
2. **9-Node Core IR & Lazy Call-by-Need VM** (`ir.py`, `vm.py`, `effects.py`):
   - `Lit`, `Var`, `Call`, `Residue`, `Construct`, `MakeRecord`, `FieldAccess`, `Branch`, `Assert`.
   - Call-by-need sharing, cycle detection (`<<loop>>`), open-recursion layered records, and three pluggable handlers: `AutoHandler`, interactive schema-6 `PresentHandler`, and read-only Option-A `ReplayHandler` (`verify_replay`).
3. **Witness Stores, 8-Case Outcomes & Admitted Oracles** (`witness.py`, `outcomes.py`, `oracles.py`):
   - Monotonic Option-B `WitnessRegistry` (`allocate` / `append` -> frozen Option-A `W_final`) strictly separated from `DerivedStore` (raises `DerivedWriteBackError` on any attempt to write derived outputs such as E10 mass estimates into `WitnessRegistry`).
   - Closed 8-case algebraic `OutcomeValue`: `ExactValue`, `ConstrainedSet`, `ConditionalBranch`, `EntailedConsequence`, `Distribution`, `DomainInapplicable` (`N/A`), `Contradiction`, `OpenDemand`.
   - Dossier-admitted pure-Python rational oracles (`interval_haze`, `linear_solve`, `mass_estimator_layer1`).
4. **4-Layer Output & Audit Envelope** (`static_audit.py`, `record.py`, `hypothesis.py`, `audit.py`):
   - **Layer 0 (`static_audit.py`):** Directed hypergraph `A -> {B, C, ...}`, 3-cycle laws, 6-entry houses, law degrees, forest/R-LAW-05 fan-out, Ramsey excess, record completeness, and mode/determinism warnings (plus direct adapter for `VD-Newton` Design 3).
   - **Layer 1 (`record.py`):** Address-keyed frozen `DerivationRecord`, WHNF forced constructors, and offline `explain(..., why=...)`.
   - **Layer 2 (`hypothesis.py`):** Pure `HypothesisSet` projection separating `pure`, `witness` (deduplicated per-sheet `scene_fidelity` + `stipulated` context), `model` (shared tolerance budgets), `convention`, `oracle`, `derived`, and `random`.
   - **Layer 3 (`audit.py`):** Sheet-blind re-probe, confluence audit, gauge-invariance check (list permutation & axis flip), and Strong Kleene 3-valued `Verdict` (`acquit` / `convict` / `undecided`).
5. **Bridges** (`emit_jsonnet.py`, `cli.py`):
   - Optional pure-fragment `function(pick, R)` Jsonnet emitter, CLI (`python -m vd_compiler.cli`), and JSON workbench bridge (`run_workbench_request`).

## Benchmarks (`benchmarks/`)

- `b1_springs.vd` — Two hanging springs + gravity (`-23/10`, `-24/5`), shared `sheet:s2`, `EffectTag` separation.
- `b2_null_haze.vd` — Null material particle with haze vs. `FreeParticle` (`ConstrainedSet`, `0.006` admissible vs `0.015` `Contradiction`).
- `b3_atwood.vd` — Ideal Atwood machine with live symbolic `{T}`, `{a}` and exact rational `linear_solve` (`49/20`, `147/4`).
- `b4_cup_earth.vd` — Cup & Earth (`Gravity` `entails`, scoped `ConditionalBranch`, lazy Option-B `sheet:Earth` allocation).
- `b5_mass_e10.vd` — Resting book (`0/0` -> `ConstrainedSet m > 0`, unforced mass thunk) and noisy `mass_estimator_layer1` (`DerivedStore` guard).
- `b6_photon.vd` — Free photon (`EntailedConsequence` for `uniform-motion` vs. `DomainInapplicable` `N/A` for `MaterialObject` queries).

## Quick Commands

```powershell
# Run Prototype v2 test suite
python -m pytest vd_compiler/ -v

# Layer 0 static audit
python -m vd_compiler.cli audit vd_compiler/benchmarks/b5_mass_e10.vd

# Run with offline explain() and Layer 2 HypothesisSet
python -m vd_compiler.cli run vd_compiler/benchmarks/b6_photon.vd "uniform-motion(photon)" --explain --hypothesis
```
