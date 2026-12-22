"""Pass 4: Lazy Call-by-Need Thunk + Algebraic-Effect Virtual Machine.

Executes a ``CompiledDictionary`` under any ``EffectHandler`` (automatic,
interactive ``PresentHandler``, or pure Option-A ``ReplayHandler``) with:
- Call-by-need sharing for arguments, zero-arg entries, and lazy record fields.
- Cycle detection (``<<loop>>`` -> ``OpenDemand(reason="cycle")``).
- Pattern-directed ``Pick`` (scrutinizing only patterned argument positions).
- WHNF constructor-forcing on ``RecordValue`` patterns and field projections,
  putting object admission steps irreducibly inside the causal provenance cone.
- Built-in Option-A replay equivalence verification (``verify_replay``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional, Sequence, Union

from .effects import AutoHandler, EffectHandler, ReplayHandler, ReplayMismatchError
from .ir import (
    Assert,
    Branch,
    Call,
    CompiledDictionary,
    CompiledEntry,
    Construct,
    FieldAccess,
    IR,
    Lit,
    MakeRecord,
    Residue,
    Var,
    compile_dictionary,
    compile_query,
)
from .record import DerivationRecord, EffectTag, EntryUseRecord, QuestionOutcome, StepRecord
from .syntax import (
    ConsPat,
    EmptyListPat,
    LitPat,
    Pattern,
    RecordPat,
    TagPat,
    VarPat,
    pattern_is_scrutinizing,
)
from .terms import (
    Atom,
    DomainInapplicable,
    OpenDemand,
    RecordValue,
    Scalar,
    SymOp,
    SymRef,
    Tagged,
    Term,
    TermList,
    Thunk,
    display_term,
    is_halt,
    serialize_term,
)


@dataclass(frozen=True)
class RunResult:
    """Result of executing one or more queries against a compiled dictionary."""

    answers: tuple[Term, ...]
    record: DerivationRecord
    witness_state: Optional[Any] = None


class _MatchFailure(Exception):
    def __init__(self, *, ctor_mismatch: Optional[tuple[str, str]] = None) -> None:
        self.ctor_mismatch = ctor_mismatch


class VDMachine:
    """In-process lazy call-by-need evaluator over VD Core IR."""

    def __init__(
        self,
        compiled: CompiledDictionary,
        handler: EffectHandler,
        *,
        max_call_depth: int = 250,
    ) -> None:
        self.compiled = compiled
        self.handler = handler
        self.max_call_depth = max_call_depth
        self._steps: dict[str, StepRecord] = {}
        self._step_order: list[str] = []
        self._zero_arg_cache: dict[str, Thunk] = {}
        self._field_address_counts: dict[str, int] = {}
        self._active_calls: list[str] = []

    def _record_step(self, step: StepRecord) -> str:
        if step.address in self._steps:
            raise RuntimeError(f"Duplicate runtime step address: {step.address!r}")
        self._steps[step.address] = step
        self._step_order.append(step.address)
        return step.address

    def _unique_field_address(self, base_key: str) -> str:
        count = self._field_address_counts.get(base_key, 0)
        self._field_address_counts[base_key] = count + 1
        return base_key if count == 0 else f"{base_key}#{count}"

    def run(
        self,
        questions: Sequence[str],
        *,
        verify: bool = False,
    ) -> RunResult:
        answers: list[Term] = []
        q_outcomes: list[QuestionOutcome] = []

        for idx, q_text in enumerate(questions):
            ir_q = compile_query(self.compiled, q_text)
            addr = f"root/q{idx}"
            val, root_step = self._eval(ir_q, env={}, address=addr)
            answers.append(val)
            q_outcomes.append(
                QuestionOutcome(
                    question=q_text,
                    root_step=root_step,
                    answer_display=display_term(val),
                    answer_json=serialize_term(val),
                    provenance_steps=(),
                    forced_constructors=(),
                )
            )

        # Freeze Option-B witness registry (if attached) into immutable Option-A W_final.
        witness_state: Optional[Any] = None
        witness_snapshot: Optional[dict[str, Any]] = None
        wreg = getattr(self.handler, "witness_registry", None)
        if wreg is not None:
            witness_state = wreg.freeze()
            witness_snapshot = witness_state.to_dict()

        # Build draft record so provenance cones & forced constructors can be computed cleanly.
        draft = DerivationRecord(
            version=2,
            dictionary_id=self.compiled.dictionary_id,
            dictionary_name=self.compiled.name,
            content_hash=self.compiled.content_hash,
            source=self.compiled.source,
            handler_name=self.handler.name,
            questions=tuple(q_outcomes),
            steps=dict(self._steps),
            step_order=tuple(self._step_order),
            replay_verified=False,
            witness_snapshot=witness_snapshot,
        )
        enriched_outcomes = tuple(
            QuestionOutcome(
                question=q.question,
                root_step=q.root_step,
                answer_display=q.answer_display,
                answer_json=q.answer_json,
                provenance_steps=draft.provenance_cone(q.root_step),
                forced_constructors=draft.forced_constructors_for(q.root_step),
            )
            for q in q_outcomes
        )
        record = DerivationRecord(
            version=2,
            dictionary_id=draft.dictionary_id,
            dictionary_name=draft.dictionary_name,
            content_hash=draft.content_hash,
            source=draft.source,
            handler_name=draft.handler_name,
            questions=enriched_outcomes,
            steps=draft.steps,
            step_order=draft.step_order,
            replay_verified=False,
            witness_snapshot=witness_snapshot,
        )

        if verify:
            verify_replay(self.compiled, record)
            record = DerivationRecord(
                version=record.version,
                dictionary_id=record.dictionary_id,
                dictionary_name=record.dictionary_name,
                content_hash=record.content_hash,
                source=record.source,
                handler_name=record.handler_name,
                questions=record.questions,
                steps=record.steps,
                step_order=record.step_order,
                replay_verified=True,
                witness_snapshot=witness_snapshot,
            )

        return RunResult(answers=tuple(answers), record=record, witness_state=witness_state)

    # ------------------------------------------------------------------
    # Core IR Evaluation
    # ------------------------------------------------------------------

    def _make_thunk(
        self,
        ir_node: IR,
        env: Mapping[str, Thunk],
        address: str,
    ) -> Thunk:
        captured_env = dict(env)

        def compute() -> tuple[Term, Optional[str]]:
            val, step_id = self._eval(ir_node, captured_env, address)
            return val, step_id

        return Thunk(label=ir_node.spelling or address, compute=compute)

    def _eval(
        self,
        node: IR,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        if isinstance(node, Lit):
            step = StepRecord(
                address=address,
                kind="literal",
                expression=node.spelling or display_term(node.value),
                value_display=display_term(node.value),
                value_json=serialize_term(node.value),
            )
            return node.value, self._record_step(step)

        if isinstance(node, Var):
            thunk = env[node.name]
            val, origin, was_cached = thunk.force()
            deps = (origin,) if origin is not None else ()
            step = StepRecord(
                address=address,
                kind="link" if was_cached and origin is not None else "parameter",
                expression=node.name,
                value_display=display_term(val),
                value_json=serialize_term(val),
                dependencies=deps,
                target_step=origin if was_cached else None,
            )
            return val, self._record_step(step)

        if isinstance(node, Construct):
            return self._eval_construct(node, env, address)

        if isinstance(node, MakeRecord):
            return self._eval_make_record(node, env, address)

        if isinstance(node, FieldAccess):
            return self._eval_field_access(node, env, address)

        if isinstance(node, Call):
            return self._eval_call(node, env, address)

        if isinstance(node, Branch):
            res = Residue(
                template="if □ then □ otherwise □",
                holes=(node.guard, node.then_br, node.else_br),
                is_wall=False,
                entry_id="",
                spelling=node.spelling,
            )
            return self._eval_residue(res, env, address)

        if isinstance(node, Residue):
            return self._eval_residue(node, env, address)

        if isinstance(node, Assert):
            # Phase 1 passthrough; Phase 3 wires into ConstraintStore.
            return self._eval(node.body, env, address)

        raise TypeError(f"Unsupported IR node: {node!r}")

    def _eval_construct(
        self,
        node: Construct,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        deps: list[str] = []
        vals: list[Term] = []
        for idx, part in enumerate(node.parts):
            v, step_id = self._eval(part, env, f"{address}/c{idx}")
            deps.append(step_id)
            if is_halt(v):
                return v, self._record_step(
                    StepRecord(
                        address=address,
                        kind="halt",
                        expression=node.spelling,
                        value_display=display_term(v),
                        value_json=serialize_term(v),
                        dependencies=tuple(deps),
                    )
                )
            vals.append(v)

        if node.kind == "tag":
            assert node.tag is not None
            result: Term = Tagged(node.tag, vals[0])
        elif node.kind == "list":
            result = TermList(tuple(vals))
        elif node.kind == "cons":
            hd, tl = vals
            if not isinstance(tl, TermList):
                raise ValueError(f"Cons tail must be a list, got {display_term(tl)!r}")
            result = TermList((hd, *tl.items))
        else:
            raise ValueError(f"Unknown Construct kind: {node.kind!r}")

        step = StepRecord(
            address=address,
            kind="literal",
            expression=node.spelling,
            value_display=display_term(result),
            value_json=serialize_term(result),
            dependencies=tuple(deps),
        )
        return result, self._record_step(step)

    def _eval_make_record(
        self,
        node: MakeRecord,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        decl = self.compiled.records[node.ctor]
        deps: list[str] = []

        # 1. Force object ID
        id_val, id_step = self._eval(node.obj_id, env, f"{address}/id")
        deps.append(id_step)
        if is_halt(id_val):
            return id_val, self._record_step(
                StepRecord(
                    address=address,
                    kind="halt",
                    expression=node.spelling,
                    value_display=display_term(id_val),
                    value_json=serialize_term(id_val),
                    dependencies=tuple(deps),
                )
            )
        if isinstance(id_val, Scalar) and isinstance(id_val.value, str):
            obj_id = id_val.value
        elif isinstance(id_val, Atom):
            obj_id = id_val.name
        else:
            obj_id = display_term(id_val)

        # 2. Construct layered base record if `extends` is declared
        base_rec: Optional[RecordValue] = None
        base_was_auto = False
        if decl.extends is not None:
            if node.base is not None:
                bval, bstep = self._eval(node.base, env, f"{address}/base")
                deps.append(bstep)
                if is_halt(bval):
                    return bval, self._record_step(
                        StepRecord(
                            address=address,
                            kind="halt",
                            expression=node.spelling,
                            value_display=display_term(bval),
                            value_json=serialize_term(bval),
                            dependencies=tuple(deps),
                        )
                    )
                if not isinstance(bval, RecordValue) or not bval.has_ctor(decl.extends):
                    actual = bval.ctor if isinstance(bval, RecordValue) else type(bval).__name__
                    na = DomainInapplicable(
                        headword=node.ctor,
                        args=(obj_id,),
                        expected_ctor=decl.extends,
                        actual_ctor=actual,
                        reason=f"{node.ctor} requires base {decl.extends}, got {actual}",
                    )
                    return na, self._record_step(
                        StepRecord(
                            address=address,
                            kind="halt",
                            expression=node.spelling,
                            value_display=display_term(na),
                            value_json=serialize_term(na),
                            dependencies=tuple(deps),
                        )
                    )
                base_rec = bval
            else:
                # Auto-construct layered base record with the same obj_id
                base_ir = MakeRecord(
                    ctor=decl.extends,
                    obj_id=Lit(Atom(obj_id), spelling=obj_id),
                    spelling=f"new {decl.extends}({obj_id})",
                )
                bval, bstep = self._eval_make_record(base_ir, env, f"{address}/base/{decl.extends}")
                deps.append(bstep)
                assert isinstance(bval, RecordValue)
                base_rec = bval
                base_was_auto = True

        # 3. Allocate lazy Thunk slots for every declared field on this record
        override_map = dict(node.field_overrides)
        captured_env = dict(env)
        fields_dict: dict[str, Thunk] = {}
        inherited_entails = base_rec.entailed_fields if base_rec is not None else ()
        all_entails = tuple(dict.fromkeys([*inherited_entails, *decl.entails]))
        record_val = RecordValue(
            ctor=node.ctor,
            obj_id=obj_id,
            fields=fields_dict,
            admission_step=address,
            base=base_rec,
            entailed_fields=all_entails,
            _field_order=decl.fields,
        )
        # Open-recursion self binding: auto-constructed base layers dispatch inherited
        # fields with `self` bound to the outermost extended RecordValue.
        if base_rec is not None and base_was_auto:
            base_rec.retarget_self(record_val)

        # Propagate overrides targeting base fields into the base record if freshly built
        if base_rec is not None:
            for fname, f_ir in override_map.items():
                if fname not in decl.fields:
                    found = base_rec.lookup_field(fname)
                    if found is not None:
                        target_base = base_rec
                        while target_base is not None and fname not in target_base.fields:
                            target_base = target_base.base
                        if target_base is not None:
                            f_addr = self._unique_field_address(f"{obj_id}.{fname}")
                            target_base.fields[fname] = self._make_thunk(f_ir, captured_env, f_addr)

        for fname in decl.fields:
            f_addr = self._unique_field_address(f"{obj_id}.{fname}")
            if fname in override_map:
                fields_dict[fname] = self._make_thunk(override_map[fname], captured_env, f_addr)
            elif fname in self.compiled.entries_by_stem:
                # Default lazy field dispatches through Pick(fname, [self_record])!
                # This lets a headword carry BOTH triplet corners AND walls on the same record.
                def _make_dispatch_thunk(
                    _fname: str = fname,
                    _faddr: str = f_addr,
                    _rec: RecordValue = record_val,
                ) -> Thunk:
                    def compute() -> tuple[Term, Optional[str]]:
                        dyn_self = _rec._self_box[0]
                        self_thunk = Thunk(
                            label=f"{dyn_self.ctor}({dyn_self.obj_id})",
                            compute=lambda: (dyn_self, dyn_self.admission_step),
                        )
                        self_thunk.state = "forced"
                        self_thunk.value = dyn_self
                        self_thunk.origin_step = dyn_self.admission_step
                        val, sid = self._eval_stem_call(
                            stem=_fname,
                            arg_thunks=(self_thunk,),
                            arg_spellings=(dyn_self.obj_id,),
                            call_expr=f"{dyn_self.obj_id}.{_fname}",
                            address=_faddr,
                            bypass_field_cache=True,
                        )
                        return val, sid

                    return Thunk(label=f"{_rec.obj_id}.{_fname}", compute=compute)

                fields_dict[fname] = _make_dispatch_thunk()
            else:
                # Field declared on record without a dictionary headword yet -> symbolic SymRef
                sym = SymRef(name=f"{obj_id}.{fname}", step_id=address)
                fields_dict[fname] = Thunk(
                    label=f"{obj_id}.{fname}",
                    compute=lambda _s=sym, _a=address: (_s, _a),
                )

        step = StepRecord(
            address=address,
            kind="construct",
            expression=node.spelling or f"new {node.ctor}({obj_id})",
            value_display=display_term(record_val),
            value_json=serialize_term(record_val),
            dependencies=tuple(deps),
            ctor=node.ctor,
            obj_id=obj_id,
            allocated_fields=record_val.all_field_names(),
            admission_steps=record_val.all_admission_steps(),
        )
        return record_val, self._record_step(step)

    def _eval_field_access(
        self,
        node: FieldAccess,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        # Step 1 (Irreducible WHNF): force target expression to a RecordValue!
        target_val, target_step = self._eval(node.target, env, f"{address}/obj")
        if is_halt(target_val):
            return target_val, self._record_step(
                StepRecord(
                    address=address,
                    kind="halt",
                    expression=node.spelling,
                    value_display=display_term(target_val),
                    value_json=serialize_term(target_val),
                    dependencies=(target_step,),
                )
            )
        if not isinstance(target_val, RecordValue):
            na = DomainInapplicable(
                headword=node.field,
                args=(display_term(target_val),),
                expected_ctor=node.expected_ctor or "Record",
                actual_ctor=type(target_val).__name__,
                reason=f"Cannot project field {node.field!r} from non-record {display_term(target_val)!r}",
            )
            return na, self._record_step(
                StepRecord(
                    address=address,
                    kind="halt",
                    expression=node.spelling,
                    value_display=display_term(na),
                    value_json=serialize_term(na),
                    dependencies=(target_step,),
                )
            )

        found = target_val.lookup_field(node.field)
        if found is None:
            na = DomainInapplicable(
                headword=node.field,
                args=(target_val.obj_id,),
                expected_ctor=node.expected_ctor or f"Record with field {node.field}",
                actual_ctor=target_val.ctor,
                reason=f"{target_val.ctor}({target_val.obj_id}) does not carry field {node.field!r}",
            )
            return na, self._record_step(
                StepRecord(
                    address=address,
                    kind="halt",
                    expression=node.spelling,
                    value_display=display_term(na),
                    value_json=serialize_term(na),
                    dependencies=(target_step,),
                    admission_steps=target_val.all_admission_steps(),
                )
            )

        field_thunk, adm_steps = found
        val, origin, was_cached = field_thunk.force()
        deps_list = [target_step]
        if origin is not None and origin not in deps_list:
            deps_list.append(origin)
        step = StepRecord(
            address=address,
            kind="field",
            expression=node.spelling,
            value_display=display_term(val),
            value_json=serialize_term(val),
            dependencies=tuple(deps_list),
            target_step=origin if was_cached else None,
            admission_steps=adm_steps,
        )
        return val, self._record_step(step)

    def _eval_call(
        self,
        node: Call,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        # Zero-arg calls share their lazy thunk per run (matching call-by-need semantics).
        if not node.args:
            cached_thunk = self._zero_arg_cache.get(node.stem)
            if cached_thunk is not None:
                val, origin, was_cached = cached_thunk.force()
                if was_cached and origin is not None:
                    step = StepRecord(
                        address=address,
                        kind="link",
                        expression=node.spelling or node.stem,
                        value_display=display_term(val),
                        value_json=serialize_term(val),
                        dependencies=(origin,),
                        target_step=origin,
                    )
                    return val, self._record_step(step)
                if isinstance(val, OpenDemand) and val.reason == "cycle":
                    return val, self._record_step(
                        StepRecord(
                            address=address,
                            kind="halt",
                            expression=node.spelling or node.stem,
                            value_display=display_term(val),
                            value_json=serialize_term(val),
                        )
                    )

            def _compute_zero() -> tuple[Term, Optional[str]]:
                v, sid = self._eval_stem_call(
                    stem=node.stem,
                    arg_thunks=(),
                    arg_spellings=(),
                    call_expr=node.spelling or node.stem,
                    address=address,
                    bypass_field_cache=False,
                )
                return v, sid

            thunk = Thunk(label=node.stem, compute=_compute_zero)
            self._zero_arg_cache[node.stem] = thunk
            val, origin, _ = thunk.force()
            assert origin is not None
            return val, origin

        arg_thunks = tuple(
            self._make_thunk(arg, env, f"{address}/a{i}")
            for i, arg in enumerate(node.args)
        )
        arg_spellings = tuple(arg.spelling or f"arg{i}" for i, arg in enumerate(node.args))
        return self._eval_stem_call(
            stem=node.stem,
            arg_thunks=arg_thunks,
            arg_spellings=arg_spellings,
            call_expr=node.spelling or node.stem,
            address=address,
            bypass_field_cache=False,
        )

    def _eval_stem_call(
        self,
        *,
        stem: str,
        arg_thunks: tuple[Thunk, ...],
        arg_spellings: tuple[str, ...],
        call_expr: str,
        address: str,
        bypass_field_cache: bool,
    ) -> tuple[Term, str]:
        clauses = self.compiled.entries_by_stem.get(stem)
        if not clauses:
            od = OpenDemand(residual=call_expr, open_holes=(stem,), reason="missing_entry")
            return od, self._record_step(
                StepRecord(
                    address=address,
                    kind="halt",
                    expression=call_expr,
                    value_display=display_term(od),
                    value_json=serialize_term(od),
                )
            )

        # If this is a 1-arg call and the argument is (or evaluates to when scrutinized) a
        # RecordValue that owns `stem` as a field thunk, share that field thunk directly!
        if not bypass_field_cache and len(arg_thunks) == 1:
            needs_scrutiny = any(pattern_is_scrutinizing(c.patterns[0]) for c in clauses)
            arg0 = arg_thunks[0]
            if arg0.state == "forced" or needs_scrutiny:
                v0, s0, _ = arg0.force()
                if is_halt(v0):
                    return v0, self._record_step(
                        StepRecord(
                            address=address,
                            kind="halt",
                            expression=call_expr,
                            value_display=display_term(v0),
                            value_json=serialize_term(v0),
                            dependencies=(s0,) if s0 else (),
                        )
                    )
                if isinstance(v0, RecordValue):
                    found_field = v0.lookup_field(stem)
                    if found_field is not None:
                        f_thunk, adm_steps = found_field
                        f_val, f_origin, f_cached = f_thunk.force()
                        if isinstance(f_val, OpenDemand) and f_val.reason == "cycle":
                            cycle_od = OpenDemand(
                                residual=call_expr,
                                open_holes=(call_expr,),
                                reason="cycle",
                                cycle_path=(*self._active_calls, f"{v0.obj_id}.{stem}"),
                            )
                            return cycle_od, self._record_step(
                                StepRecord(
                                    address=address,
                                    kind="halt",
                                    expression=call_expr,
                                    value_display=display_term(cycle_od),
                                    value_json=serialize_term(cycle_od),
                                    admission_steps=adm_steps,
                                )
                            )
                        deps_l = [d for d in (s0, f_origin) if d is not None]
                        step = StepRecord(
                            address=address,
                            kind="link",
                            expression=call_expr,
                            value_display=display_term(f_val),
                            value_json=serialize_term(f_val),
                            dependencies=tuple(dict.fromkeys(deps_l)),
                            target_step=f_origin,
                            admission_steps=adm_steps,
                        )
                        return f_val, self._record_step(step)

        # Pattern-match clauses (lazily: force only positions where >=1 clause scrutinizes!).
        matching: list[tuple[CompiledEntry, dict[str, Thunk], list[str], list[str]]] = []
        ctor_mismatches: list[tuple[str, str]] = []
        scrutinize_positions = {
            pos
            for clause in clauses
            for pos, pat in enumerate(clause.patterns)
            if pattern_is_scrutinizing(pat)
        }
        forced_args: dict[int, tuple[Term, Optional[str]]] = {}
        for pos in sorted(scrutinize_positions):
            v, sid, _ = arg_thunks[pos].force()
            if is_halt(v):
                return v, self._record_step(
                    StepRecord(
                        address=address,
                        kind="halt",
                        expression=call_expr,
                        value_display=display_term(v),
                        value_json=serialize_term(v),
                        dependencies=(sid,) if sid else (),
                    )
                )
            forced_args[pos] = (v, sid)

        for clause in clauses:
            bindings_env: dict[str, Thunk] = {}
            clause_deps: list[str] = []
            clause_admissions: list[str] = []
            try:
                for pos, pat in enumerate(clause.patterns):
                    if isinstance(pat, VarPat):
                        bindings_env[pat.name] = arg_thunks[pos]
                    else:
                        arg_val, arg_sid = forced_args[pos]
                        if arg_sid is not None and arg_sid not in clause_deps:
                            clause_deps.append(arg_sid)
                        self._match_pattern(
                            pat, arg_val, arg_sid, bindings_env, clause_deps, clause_admissions
                        )
                matching.append((clause, bindings_env, clause_deps, clause_admissions))
            except _MatchFailure as mf:
                if mf.ctor_mismatch is not None:
                    ctor_mismatches.append(mf.ctor_mismatch)

        if not matching:
            if ctor_mismatches:
                expected_ctors = " | ".join(dict.fromkeys(exp for exp, _ in ctor_mismatches))
                actual_ctor = ctor_mismatches[0][1]
                na = DomainInapplicable(
                    headword=stem,
                    args=tuple(
                        display_term(forced_args[i][0]) if i in forced_args else arg_spellings[i]
                        for i in range(len(arg_thunks))
                    ),
                    expected_ctor=expected_ctors,
                    actual_ctor=actual_ctor,
                    reason=f"{stem} requires {expected_ctors}, got {actual_ctor}",
                )
                dep_ids = tuple(
                    dict.fromkeys(sid for _, sid in forced_args.values() if sid is not None)
                )
                adm_ids = tuple(
                    dict.fromkeys(
                        a
                        for v, _ in forced_args.values()
                        if isinstance(v, RecordValue)
                        for a in v.all_admission_steps()
                    )
                )
                return na, self._record_step(
                    StepRecord(
                        address=address,
                        kind="halt",
                        expression=call_expr,
                        value_display=display_term(na),
                        value_json=serialize_term(na),
                        dependencies=dep_ids,
                        admission_steps=adm_ids,
                    )
                )
            od = OpenDemand(
                residual=call_expr,
                open_holes=(stem,),
                reason="no_matching_clause",
            )
            return od, self._record_step(
                StepRecord(
                    address=address,
                    kind="halt",
                    expression=call_expr,
                    value_display=display_term(od),
                    value_json=serialize_term(od),
                )
            )

        # Filter to maximally specific matching clauses: e.g. LitPat(0) shadows VarPat(n),
        # while equal-specificity law-house alternatives ([corner] vs [wall]) all survive to Pick.
        if len(matching) > 1:
            maximal = [
                m
                for m in matching
                if not any(
                    self._clause_strictly_more_specific(other[0], m[0])
                    for other in matching
                    if other[0].index != m[0].index
                )
            ]
            if maximal:
                matching = maximal

        matching_entries = tuple(m[0] for m in matching)
        chosen_entry, pick_effect = self.handler.pick(
            address=address,
            stem=stem,
            all_clauses=clauses,
            matching_clauses=matching_entries,
        )
        chosen_tuple = next(m for m in matching if m[0].index == chosen_entry.index)
        _, chosen_env, chosen_deps, chosen_admissions = chosen_tuple

        if len(matching_entries) > 1:
            choice_kind = "judged"
        elif len(clauses) > 1:
            choice_kind = "forced"
        else:
            choice_kind = "only"

        if len(self._active_calls) >= self.max_call_depth:
            cycle_od = OpenDemand(
                residual=call_expr,
                open_holes=(call_expr,),
                reason="cycle",
                cycle_path=(*self._active_calls[-8:], call_expr),
            )
            return cycle_od, self._record_step(
                StepRecord(
                    address=address,
                    kind="halt",
                    expression=call_expr,
                    value_display=display_term(cycle_od),
                    value_json=serialize_term(cycle_od),
                )
            )

        body_addr = f"{address}/{chosen_entry.entry_id}"
        self._active_calls.append(call_expr)
        try:
            result_val, body_step = self._eval(chosen_entry.ir_body, chosen_env, body_addr)
        finally:
            self._active_calls.pop()

        # Record bound parameter summaries (only values already forced — NEVER force unused params!).
        binding_pairs: list[tuple[str, str]] = []
        for pname, pthunk in chosen_env.items():
            if pthunk.state == "forced" and pthunk.value is not None:
                binding_pairs.append((pname, display_term(pthunk.value)))
            else:
                binding_pairs.append((pname, f"<unforced:{pthunk.label}>"))

        eu = EntryUseRecord(
            index=chosen_entry.index,
            stem=stem,
            label=chosen_entry.label,
            role=chosen_entry.role,
            entry_line=chosen_entry.raw_entry.raw_line,
            source_line=chosen_entry.source_line,
            all_clauses=tuple((c.index, c.label) for c in clauses),
            matching_candidates=tuple((c.index, c.label) for c in matching_entries),
            choice_kind=choice_kind,
            bindings=tuple(binding_pairs),
        )
        all_deps = list(dict.fromkeys([*chosen_deps, body_step]))
        step = StepRecord(
            address=address,
            kind="call",
            expression=call_expr,
            value_display=display_term(result_val),
            value_json=serialize_term(result_val),
            dependencies=tuple(all_deps),
            effect=pick_effect,
            entry_use=eu,
            admission_steps=tuple(dict.fromkeys(chosen_admissions)),
        )
        return result_val, self._record_step(step)

    def _match_pattern(
        self,
        pat: Pattern,
        val: Term,
        val_step: Optional[str],
        out_env: dict[str, Thunk],
        out_deps: list[str],
        out_admissions: list[str],
    ) -> None:
        if isinstance(pat, VarPat):
            t = Thunk(label=pat.name, compute=lambda _v=val, _s=val_step: (_v, _s))
            t.state = "forced"
            t.value = val
            t.origin_step = val_step
            out_env[pat.name] = t
            return

        if isinstance(pat, LitPat):
            if isinstance(val, Scalar) and type(val.value) is type(pat.value) and val.value == pat.value:
                return
            if isinstance(val, Atom) and isinstance(pat.value, str) and val.name == pat.value:
                return
            raise _MatchFailure()

        if isinstance(pat, EmptyListPat):
            if isinstance(val, TermList) and val.is_empty:
                return
            raise _MatchFailure()

        if isinstance(pat, ConsPat):
            if isinstance(val, TermList) and not val.is_empty:
                self._match_pattern(pat.head, val.items[0], val_step, out_env, out_deps, out_admissions)
                self._match_pattern(
                    pat.tail, TermList(val.items[1:]), val_step, out_env, out_deps, out_admissions
                )
                return
            raise _MatchFailure()

        if isinstance(pat, TagPat):
            if isinstance(val, Tagged) and val.tag == pat.tag:
                self._match_pattern(pat.inner, val.value, val_step, out_env, out_deps, out_admissions)
                return
            raise _MatchFailure()

        if isinstance(pat, RecordPat):
            if not isinstance(val, RecordValue):
                raise _MatchFailure(ctor_mismatch=(pat.ctor, type(val).__name__))
            if not val.has_ctor(pat.ctor):
                raise _MatchFailure(ctor_mismatch=(pat.ctor, val.ctor))
            # Irreducibly record the record's admission steps in the call's dependencies!
            for adm in val.all_admission_steps():
                if adm not in out_admissions:
                    out_admissions.append(adm)
            if pat.bind_name:
                t = Thunk(
                    label=f"{val.ctor}({val.obj_id})",
                    compute=lambda _v=val, _s=val.admission_step: (_v, _s),
                )
                t.state = "forced"
                t.value = val
                t.origin_step = val.admission_step
                out_env[pat.bind_name] = t
            for fname, fpat in pat.field_pats:
                found = val.lookup_field(fname)
                if found is None:
                    raise _MatchFailure(ctor_mismatch=(f"{pat.ctor}.{fname}", val.ctor))
                fthunk, f_adms = found
                for adm in f_adms:
                    if adm not in out_admissions:
                        out_admissions.append(adm)
                if isinstance(fpat, VarPat):
                    out_env[fpat.name] = fthunk
                else:
                    fval, fsid, _ = fthunk.force()
                    if fsid is not None and fsid not in out_deps:
                        out_deps.append(fsid)
                    self._match_pattern(fpat, fval, fsid, out_env, out_deps, out_admissions)
            return

        raise TypeError(f"Unknown pattern: {pat!r}")

    def _ctor_extends_or_eq(self, child: str, base: str) -> bool:
        cur: Optional[str] = child
        while cur is not None:
            if cur == base:
                return True
            decl = self.compiled.records.get(cur)
            cur = decl.extends if decl is not None else None
        return False

    def _pattern_at_least_as_specific(self, a: Pattern, b: Pattern) -> bool:
        if isinstance(b, VarPat):
            return True
        if isinstance(a, VarPat):
            return False
        if isinstance(a, LitPat) and isinstance(b, LitPat):
            return type(a.value) is type(b.value) and a.value == b.value
        if isinstance(a, EmptyListPat) and isinstance(b, EmptyListPat):
            return True
        if isinstance(a, ConsPat) and isinstance(b, ConsPat):
            return self._pattern_at_least_as_specific(a.head, b.head) and self._pattern_at_least_as_specific(
                a.tail, b.tail
            )
        if isinstance(a, TagPat) and isinstance(b, TagPat):
            return a.tag == b.tag and self._pattern_at_least_as_specific(a.inner, b.inner)
        if isinstance(a, RecordPat) and isinstance(b, RecordPat):
            if not self._ctor_extends_or_eq(a.ctor, b.ctor):
                return False
            a_fields = dict(a.field_pats)
            for fname, bfpat in b.field_pats:
                if fname not in a_fields:
                    return False
                if not self._pattern_at_least_as_specific(a_fields[fname], bfpat):
                    return False
            return True
        return False

    def _clause_strictly_more_specific(self, a: CompiledEntry, b: CompiledEntry) -> bool:
        if len(a.patterns) != len(b.patterns):
            return False
        a_ge_b = all(self._pattern_at_least_as_specific(pa, pb) for pa, pb in zip(a.patterns, b.patterns))
        if not a_ge_b:
            return False
        b_ge_a = all(self._pattern_at_least_as_specific(pb, pa) for pa, pb in zip(a.patterns, b.patterns))
        return not b_ge_a

    def _eval_residue(
        self,
        node: Residue,
        env: Mapping[str, Thunk],
        address: str,
    ) -> tuple[Term, str]:
        hole_cache: dict[int, tuple[Term, str]] = {}
        hole_deps: list[str] = []
        hole_admissions: list[str] = []

        def make_hole_fn(idx: int, hole_ir: IR) -> Callable[[], Term]:
            def force_hole() -> Term:
                if idx in hole_cache:
                    return hole_cache[idx][0]
                val, step_id = self._eval(hole_ir, env, f"{address}/h{idx}")
                hole_cache[idx] = (val, step_id)
                if step_id not in hole_deps:
                    hole_deps.append(step_id)
                if isinstance(val, RecordValue):
                    for adm in val.all_admission_steps():
                        if adm not in hole_admissions:
                            hole_admissions.append(adm)
                return val

            return force_hole

        hole_fns = [make_hole_fn(i, h) for i, h in enumerate(node.holes)]
        hole_spellings = [h.spelling or f"h{i}" for i, h in enumerate(node.holes)]

        # Declarative [entail] entry: force holes, gather upstream entries & WHNF admissions,
        # and emit a first-class EntailedConsequence without external I/O.
        if node.is_entail:
            from .effects import render_template
            from .outcomes import EntailedConsequence

            filled: dict[int, str] = {}
            upstream_entries: list[str] = []
            upstream_witness: list[str] = []
            for idx, fn in enumerate(hole_fns):
                val = fn()
                if is_halt(val):
                    stim = render_template(node.template, filled)
                    step = StepRecord(
                        address=address,
                        kind="halt",
                        expression=node.spelling or node.template,
                        value_display=display_term(val),
                        value_json=serialize_term(val),
                        dependencies=tuple(hole_deps),
                        stimulus=stim,
                        template=node.template,
                        forced_holes=tuple(range(idx + 1)),
                        admission_steps=tuple(hole_admissions),
                    )
                    return val, self._record_step(step)
                if isinstance(val, EntailedConsequence):
                    filled[idx] = val.proposition
                    upstream_entries.extend(val.via_entries)
                    upstream_witness.extend(val.witness_steps)
                elif isinstance(val, RecordValue):
                    filled[idx] = val.obj_id
                elif isinstance(val, Atom):
                    filled[idx] = val.name
                else:
                    filled[idx] = display_term(val)

            prop = render_template(node.template, filled)
            via_entries = tuple(dict.fromkeys([e for e in (node.entry_id, *upstream_entries) if e]))
            witness_steps = tuple(dict.fromkeys([address, *hole_admissions, *upstream_witness]))
            ent = EntailedConsequence(
                proposition=prop,
                witness_steps=witness_steps,
                via_entries=via_entries,
            )
            step = StepRecord(
                address=address,
                kind="residue",
                expression=node.spelling or node.template,
                value_display=display_term(ent),
                value_json=serialize_term(ent),
                dependencies=tuple(hole_deps),
                effect=EffectTag(kind="pure", detail="entailment"),
                stimulus=prop,
                template=node.template,
                forced_holes=tuple(range(len(hole_fns))),
                admission_steps=tuple(hole_admissions),
            )
            return ent, self._record_step(step)

        outcome = self.handler.reduce(
            address=address,
            template=node.template,
            hole_thunks=hole_fns,
            hole_spellings=hole_spellings,
            is_wall=node.is_wall,
            entry_id=node.entry_id,
        )

        if node.is_wall:
            step_kind = "wall"
        elif outcome.branch_chosen is not None:
            step_kind = "branch"
        else:
            step_kind = "residue"

        step = StepRecord(
            address=address,
            kind=step_kind,
            expression=node.spelling or node.template,
            value_display=display_term(outcome.value),
            value_json=serialize_term(outcome.value),
            dependencies=tuple(hole_deps),
            effect=outcome.effect,
            stimulus=outcome.stimulus,
            reply=outcome.reply_text,
            template=node.template,
            forced_holes=outcome.forced_holes,
            branch_chosen=outcome.branch_chosen,
            admission_steps=tuple(hole_admissions),
        )
        return outcome.value, self._record_step(step)


def verify_replay(compiled: CompiledDictionary, record: DerivationRecord) -> bool:
    """Re-execute ``record.questions`` under a read-only Option-A ReplayHandler.

    Raises ``ReplayMismatchError`` if any step address, candidate set, stimulus,
    or final answer diverges. Returns ``True`` when replay matches bit-for-bit.
    """
    replay_vm = VDMachine(compiled, ReplayHandler(record))
    replay_result = replay_vm.run([q.question for q in record.questions], verify=False)
    for orig_q, new_q in zip(record.questions, replay_result.record.questions):
        if orig_q.answer_display != new_q.answer_display:
            raise ReplayMismatchError(
                f"Replay answer mismatch for {orig_q.question!r}: "
                f"recorded {orig_q.answer_display!r}, got {new_q.answer_display!r}"
            )
    return True


def run_program(
    source_or_compiled: Union[str, CompiledDictionary],
    questions: Sequence[str],
    *,
    handler: Optional[EffectHandler] = None,
    name: str = "unnamed",
    edition: str = "draft",
    verify: bool = True,
) -> RunResult:
    """Convenience entry point: compile (if needed), execute, and replay-verify."""
    compiled = (
        compile_dictionary(source_or_compiled, name=name, edition=edition)
        if isinstance(source_or_compiled, str)
        else source_or_compiled
    )
    active_handler = handler if handler is not None else AutoHandler()
    vm = VDMachine(compiled, active_handler)
    return vm.run(questions, verify=verify)
