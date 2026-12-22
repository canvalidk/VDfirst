"""VD Core IR (9 pure functional nodes) and lowering pass from DictionaryLog.

All surface constructs — wording bodies (``:=``), structured expressions (``=``),
binary operators, conditionals, walls, and smart record constructors — lower into
this single target-independent Core IR.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal, Optional, Sequence, Union, Protocol

from .syntax import (
    DictionaryLog,
    EAtom,
    EBinOp,
    ECall,
    ECons,
    EField,
    EIdent,
    EIf,
    ELit,
    EList,
    ENewRecord,
    EResidue,
    ETag,
    EUnaryNeg,
    Entry,
    Expr,
    Pattern,
    RecordDecl,
    parse_dictionary,
    parse_expr,
)
from .terms import BOX, Atom, Scalar, Term


# ---------------------------------------------------------------------------
# 9-Node Core IR
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Lit:
    value: Term
    spelling: str = ""


@dataclass(frozen=True)
class Var:
    name: str
    spelling: str = ""


@dataclass(frozen=True)
class Call:
    stem: str
    args: tuple["IR", ...]
    spelling: str = ""


@dataclass(frozen=True)
class Residue:
    template: str
    holes: tuple["IR", ...]
    is_wall: bool = False
    is_entail: bool = False
    entry_id: str = ""
    spelling: str = ""


@dataclass(frozen=True)
class Construct:
    kind: Literal["tag", "list", "cons"]
    parts: tuple["IR", ...]
    tag: Optional[str] = None
    spelling: str = ""


@dataclass(frozen=True)
class MakeRecord:
    """Smart constructor node producing a lazy RecordValue at WHNF."""

    ctor: str
    obj_id: "IR"
    base: Optional["IR"] = None
    field_overrides: tuple[tuple[str, "IR"], ...] = ()
    spelling: str = ""


@dataclass(frozen=True)
class FieldAccess:
    """WHNF-forcing field projection on a RecordValue."""

    target: "IR"
    field: str
    expected_ctor: Optional[str] = None
    spelling: str = ""


@dataclass(frozen=True)
class Branch:
    """Lazy conditional lowered through R('if □ then □ otherwise □', ...)."""

    guard: "IR"
    then_br: "IR"
    else_br: "IR"
    spelling: str = ""


@dataclass(frozen=True)
class Assert:
    """Constraint / check wrapper (reserved for Phase 3 constraint store)."""

    constraint: "IR"
    label: str
    body: "IR"
    spelling: str = ""


IR = Union[Lit, Var, Call, Residue, Construct, MakeRecord, FieldAccess, Branch, Assert]


# ---------------------------------------------------------------------------
# Compiled Dictionary Artifact
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CompiledEntry:
    index: int
    stem: str
    label: str
    role: str
    patterns: tuple[Pattern, ...]
    arity: int
    is_wall: bool
    ir_body: IR
    raw_entry: Entry
    source_line: int

    @property
    def entry_id(self) -> str:
        return f"E{self.index}"


class SpelledEntries(Protocol):
    """How a dictionary written with underscores answers a call.

    Its arguments are spellings, not expressions, so nothing is opened to find
    which entries fit, and the definition is read after they are put in.
    """

    def fitting(self, call: str) -> tuple[int, ...]: ...

    def bindings(self, index: int, call: str) -> tuple[tuple[str, str], ...]: ...

    def text(self, index: int, call: str) -> str: ...

    def read(self, text: str) -> "Residue": ...


@dataclass(frozen=True)
class CompiledDictionary:
    dictionary_id: str
    name: str
    edition: str
    content_hash: str
    source: str
    records: dict[str, RecordDecl]
    entries_by_stem: dict[str, tuple[CompiledEntry, ...]]
    entries_by_index: dict[int, CompiledEntry]
    # Set for a dictionary whose calls are answered by their spelling alone.
    spelled: Optional["SpelledEntries"] = None

    def record_chain(self, ctor: str) -> tuple[RecordDecl, ...]:
        """Return [base, ..., ctor] for a layered record hierarchy."""
        chain: list[RecordDecl] = []
        cur: Optional[str] = ctor
        while cur is not None:
            decl = self.records[cur]
            chain.append(decl)
            cur = decl.extends
        chain.reverse()
        return tuple(chain)

    def all_fields_of(self, ctor: str) -> tuple[str, ...]:
        names: list[str] = []
        for decl in self.record_chain(ctor):
            for fname in decl.fields:
                if fname not in names:
                    names.append(fname)
        return tuple(names)


# ---------------------------------------------------------------------------
# Lowering: Surface Expr & Wording -> Core IR
# ---------------------------------------------------------------------------

_BINOP_TEMPLATES: dict[str, str] = {
    "+": "□ plus □",
    "-": "□ minus □",
    "*": "□ times □",
    "/": "□ divided by □",
    "==": "□ equals □",
    "!=": "□ does not equal □",
    "<": "□ is less than □",
    "<=": "□ is at most □",
    ">": "□ is greater than □",
    ">=": "□ is at least □",
    "and": "□ and □",
    "or": "□ or □",
}

# As in the shared core's tokeniser, a hyphen joins: ``real-time`` does not name
# ``time``. A dash or a minus sign does not.
_DELIM_CHARS = set(" \t\r\n.,;:!?()[]{}|/'\"`+*=<>\u2013\u2014\u2212\u25a1")


def _is_start_boundary(text: str, index: int) -> bool:
    if index < 0 or index >= len(text):
        return True
    # '|' introduces a pipe-plural suffix (e.g. point-particle|s), so text
    # immediately after '|' is a grammatical suffix, never a fresh headword/var.
    if text[index] == "|":
        return False
    return text[index] in _DELIM_CHARS


def _is_boundary(text: str, index: int) -> bool:
    if index < 0 or index >= len(text):
        return True
    return text[index] in _DELIM_CHARS


def _find_matching_paren(text: str, open_pos: int) -> int:
    depth = 0
    in_quote: Optional[str] = None
    for i in range(open_pos, len(text)):
        ch = text[i]
        if in_quote:
            if ch == in_quote and text[i - 1] != "\\":
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
    raise ValueError(f"Unmatched '(' in wording: {text!r}")


def _lower_expr(
    expr: Expr,
    bound: frozenset[str],
    arities: dict[str, int],
    records: dict[str, RecordDecl],
    entry_id: str,
    *,
    allow_bare_atom: bool = False,
) -> IR:
    if isinstance(expr, ELit):
        return Lit(Scalar(expr.value), spelling=repr(expr.value))
    if isinstance(expr, EAtom):
        return Lit(Atom(expr.name), spelling=expr.name)
    if isinstance(expr, EIdent):
        if expr.name in bound:
            return Var(expr.name, spelling=expr.name)
        if expr.name in arities and arities[expr.name] == 0:
            return Call(expr.name, (), spelling=expr.name)
        if allow_bare_atom:
            return Lit(Atom(expr.name), spelling=expr.name)
        raise ValueError(f"Unbound identifier {expr.name!r} in {entry_id or 'query'}")
    if isinstance(expr, ECall):
        if expr.stem not in arities:
            raise ValueError(f"Unknown headword call {expr.stem!r} in {entry_id or 'query'}")
        expected = arities[expr.stem]
        if len(expr.args) != expected:
            raise ValueError(
                f"Wrong arity for {expr.stem!r}: expected {expected}, got {len(expr.args)}"
            )
        lowered_args = tuple(
            _lower_expr(a, bound, arities, records, entry_id, allow_bare_atom=False)
            for a in expr.args
        )
        arg_text = ", ".join(a.spelling for a in lowered_args)
        return Call(expr.stem, lowered_args, spelling=f"{expr.stem}({arg_text})")
    if isinstance(expr, EField):
        target = _lower_expr(expr.target, bound, arities, records, entry_id)
        return FieldAccess(
            target=target,
            field=expr.field_name,
            spelling=f"{target.spelling}.{expr.field_name}",
        )
    if isinstance(expr, ETag):
        # Inside tagged values (e.g. A:spring:s1), unbound identifiers are nominal Atoms.
        inner = _lower_expr(expr.value, bound, arities, records, entry_id, allow_bare_atom=True)
        return Construct(
            kind="tag",
            tag=expr.tag,
            parts=(inner,),
            spelling=f"{expr.tag}:{inner.spelling}",
        )
    if isinstance(expr, EList):
        items = tuple(
            _lower_expr(item, bound, arities, records, entry_id, allow_bare_atom=False)
            for item in expr.items
        )
        return Construct(
            kind="list",
            parts=items,
            spelling="[" + ", ".join(i.spelling for i in items) + "]",
        )
    if isinstance(expr, ECons):
        hd = _lower_expr(expr.head, bound, arities, records, entry_id)
        tl = _lower_expr(expr.tail, bound, arities, records, entry_id)
        return Construct(kind="cons", parts=(hd, tl), spelling=f"[{hd.spelling}|{tl.spelling}]")
    if isinstance(expr, EBinOp):
        tmpl = _BINOP_TEMPLATES[expr.op]
        lhs = _lower_expr(expr.left, bound, arities, records, entry_id)
        rhs = _lower_expr(expr.right, bound, arities, records, entry_id)
        return Residue(
            template=tmpl,
            holes=(lhs, rhs),
            is_wall=False,
            entry_id=entry_id,
            spelling=f"({lhs.spelling} {expr.op} {rhs.spelling})",
        )
    if isinstance(expr, EUnaryNeg):
        inner = _lower_expr(expr.operand, bound, arities, records, entry_id)
        return Residue(
            template="the negative of □",
            holes=(inner,),
            is_wall=False,
            entry_id=entry_id,
            spelling=f"-{inner.spelling}",
        )
    if isinstance(expr, EIf):
        cond = _lower_expr(expr.cond, bound, arities, records, entry_id)
        thn = _lower_expr(expr.then_expr, bound, arities, records, entry_id)
        els = _lower_expr(expr.else_expr, bound, arities, records, entry_id)
        return Branch(
            guard=cond,
            then_br=thn,
            else_br=els,
            spelling=f"if {cond.spelling} then {thn.spelling} else {els.spelling}",
        )
    if isinstance(expr, EResidue):
        holes = tuple(_lower_expr(h, bound, arities, records, entry_id) for h in expr.holes)
        return Residue(
            template=expr.template,
            holes=holes,
            is_wall=False,
            entry_id=entry_id,
            spelling=expr.template,
        )
    if isinstance(expr, ENewRecord):
        if expr.ctor not in records:
            raise ValueError(f"Unknown record constructor {expr.ctor!r} in {entry_id or 'query'}")
        obj_id = _lower_expr(expr.obj_id, bound, arities, records, entry_id, allow_bare_atom=True)
        base = (
            _lower_expr(expr.base, bound, arities, records, entry_id)
            if expr.base is not None
            else None
        )
        valid_fields = _all_record_fields(expr.ctor, records)
        overrides: list[tuple[str, IR]] = []
        for fname, fval in expr.field_overrides:
            if fname not in valid_fields:
                raise ValueError(f"Record {expr.ctor!r} has no field {fname!r}")
            overrides.append((fname, _lower_expr(fval, bound, arities, records, entry_id)))
        return MakeRecord(
            ctor=expr.ctor,
            obj_id=obj_id,
            base=base,
            field_overrides=tuple(overrides),
            spelling=f"new {expr.ctor}({obj_id.spelling})",
        )
    raise TypeError(f"Unsupported expr: {expr!r}")


def _all_record_fields(ctor: str, records: dict[str, RecordDecl]) -> set[str]:
    out: set[str] = set()
    cur: Optional[str] = ctor
    while cur is not None:
        decl = records[cur]
        out.update(decl.fields)
        cur = decl.extends
    return out


_FIELD_CHAIN_RE = re.compile(r"(?:\.[A-Za-z_][A-Za-z0-9_-]*)+")


def _lower_wording(
    wording: str,
    bound: frozenset[str],
    arities: dict[str, int],
    records: dict[str, RecordDecl],
    entry_id: str,
    is_wall: bool,
    is_entail: bool = False,
) -> Residue:
    """Longest-match headword/parameter/call scanner for ``:=`` wording bodies.

    - Backtick-escaped spans (`` `mass` ``) stay inert literal text.
    - Pipe-plurals (``point-particle|s``) match ``point-particle`` at the ``|``
      delimiter boundary and preserve ``|s`` in the residual text.
    - Bound parameters take precedence over bare headwords.
    - Explicit calls ``headword(args)`` and field chains ``p.mass`` become one hole.
    """
    # Longest-first candidate names: bound vars + declared headwords
    candidates = sorted(set(bound) | set(arities.keys()), key=len, reverse=True)

    out_chunks: list[str] = []
    holes: list[IR] = []
    i = 0
    n = len(wording)

    while i < n:
        # Backtick escape: keep inner text literal without scanning for headwords.
        if wording[i] == "`":
            end_bt = wording.find("`", i + 1)
            if end_bt == -1:
                raise ValueError(f"Unterminated backtick escape in {entry_id}: {wording!r}")
            out_chunks.append(wording[i + 1 : end_bt].replace("□", BOX))
            i = end_bt + 1
            continue

        matched = False
        if _is_start_boundary(wording, i - 1):
            for name in candidates:
                end = i + len(name)
                if wording[i:end] != name:
                    continue
                # Case 1: explicit call ``name(...)``
                if end < n and wording[end] == "(" and name in arities:
                    close = _find_matching_paren(wording, end)
                    call_text = wording[i : close + 1]
                    # Check optional trailing .field chain
                    m_fc = _FIELD_CHAIN_RE.match(wording, close + 1)
                    if m_fc:
                        call_text = wording[i : m_fc.end()]
                        end_expr = m_fc.end()
                    else:
                        end_expr = close + 1
                    ir_node = _lower_expr(
                        parse_expr(call_text), bound, arities, records, entry_id
                    )
                    holes.append(ir_node)
                    out_chunks.append("□")
                    i = end_expr
                    matched = True
                    break
                # Case 2: field access chain on a bound parameter ``p.field``
                if name in bound and end < n and wording[end] == ".":
                    m_fc = _FIELD_CHAIN_RE.match(wording, end)
                    if m_fc and _is_boundary(wording, m_fc.end()):
                        chain_text = wording[i : m_fc.end()]
                        ir_node = _lower_expr(
                            parse_expr(chain_text), bound, arities, records, entry_id
                        )
                        holes.append(ir_node)
                        out_chunks.append("□")
                        i = m_fc.end()
                        matched = True
                        break
                # Case 3: standalone bound parameter or zero-arg headword (delimiter boundary)
                if _is_boundary(wording, end):
                    if name in bound:
                        holes.append(Var(name, spelling=name))
                        out_chunks.append("□")
                        i = end
                        matched = True
                        break
                    if name in arities and arities[name] == 0:
                        holes.append(Call(name, (), spelling=name))
                        out_chunks.append("□")
                        i = end
                        matched = True
                        break
        if not matched:
            out_chunks.append(BOX if wording[i] == "□" else wording[i])
            i += 1

    return Residue(
        template="".join(out_chunks),
        holes=tuple(holes),
        is_wall=is_wall,
        is_entail=is_entail,
        entry_id=entry_id,
        spelling=wording,
    )


def compile_dictionary(
    source_or_log: Union[str, DictionaryLog],
    *,
    name: str = "unnamed",
    edition: str = "draft",
) -> CompiledDictionary:
    """Compile a ``.vd`` source string or ``DictionaryLog`` into a ``CompiledDictionary``."""
    log = (
        parse_dictionary(source_or_log, name=name, edition=edition)
        if isinstance(source_or_log, str)
        else source_or_log
    )
    arities: dict[str, int] = {e.headword: e.arity for e in log.entries}

    by_stem_mut: dict[str, list[CompiledEntry]] = {}
    by_index: dict[int, CompiledEntry] = {}

    for entry in log.entries:
        bound = frozenset(entry.bound_names)
        if entry.syntax == "=":
            assert entry.expr_body is not None
            ir_body = _lower_expr(
                entry.expr_body, bound, arities, log.records, entry.entry_id
            )
        else:
            ir_body = _lower_wording(
                entry.raw_body,
                bound,
                arities,
                log.records,
                entry.entry_id,
                entry.is_wall,
                is_entail=(entry.role == "entail"),
            )
        compiled = CompiledEntry(
            index=entry.index,
            stem=entry.headword,
            label=entry.label,
            role=entry.role,
            patterns=entry.patterns,
            arity=entry.arity,
            is_wall=entry.is_wall,
            ir_body=ir_body,
            raw_entry=entry,
            source_line=entry.source_line,
        )
        by_stem_mut.setdefault(entry.headword, []).append(compiled)
        by_index[entry.index] = compiled

    return CompiledDictionary(
        dictionary_id=log.dictionary_id,
        name=log.name,
        edition=log.edition,
        content_hash=log.content_hash(),
        source=log.source,
        records=dict(log.records),
        entries_by_stem={k: tuple(v) for k, v in by_stem_mut.items()},
        entries_by_index=by_index,
    )


def compile_query(compiled: CompiledDictionary, query_text: str) -> IR:
    """Compile a single query expression against a ``CompiledDictionary``."""
    cleaned = query_text.strip()
    if cleaned.startswith("call "):
        cleaned = cleaned[5:].strip()
    arities = {stem: entries[0].arity for stem, entries in compiled.entries_by_stem.items()}
    expr = parse_expr(cleaned)
    return _lower_expr(expr, frozenset(), arities, compiled.records, entry_id="query")


def lower_text(compiled: CompiledDictionary, text: str) -> Residue:
    """Text as a wording of no entry: its headwords become holes, the rest stays."""
    arities = {stem: entries[0].arity for stem, entries in compiled.entries_by_stem.items()}
    return _lower_wording(text, frozenset(), arities, compiled.records, "", False)
