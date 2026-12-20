"""Canonical surface syntax, recursive-descent parser, and append-only DictionaryLog.

Supports:
- Hyphenated VD headwords (e.g. ``net-force-material-object``), pipe-plurals
  (``point-particle|s``), and backtick escapes in ``:=`` wording bodies.
- Multiple complementary entries per headword (chimneys, corners, clauses, walls)
  distinguished by optional ``[label]`` and/or parameter patterns.
- Structured patterns: plain variables, literals, ``[]``, ``[h|t]``, tagged
  values ``A:spring:s``, and WHNF-forcing record patterns ``MaterialObject(p)``.
- Dictionary-owned ``record`` declarations with append-only ``extends`` layering.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
import hashlib
import re
from typing import Any, Literal, Optional, Sequence, Union


# ---------------------------------------------------------------------------
# Pattern AST
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class VarPat:
    name: str


@dataclass(frozen=True)
class LitPat:
    value: Union[bool, int, str]


@dataclass(frozen=True)
class EmptyListPat:
    pass


@dataclass(frozen=True)
class ConsPat:
    head: "Pattern"
    tail: "Pattern"


@dataclass(frozen=True)
class TagPat:
    tag: str
    inner: "Pattern"


@dataclass(frozen=True)
class RecordPat:
    """Matches a RecordValue whose constructor (or layered base) is ``ctor``."""

    ctor: str
    bind_name: Optional[str] = None
    field_pats: tuple[tuple[str, "Pattern"], ...] = ()


Pattern = Union[VarPat, LitPat, EmptyListPat, ConsPat, TagPat, RecordPat]


def pattern_bound_names(pat: Pattern) -> tuple[str, ...]:
    if isinstance(pat, VarPat):
        return (pat.name,)
    if isinstance(pat, (LitPat, EmptyListPat)):
        return ()
    if isinstance(pat, ConsPat):
        return pattern_bound_names(pat.head) + pattern_bound_names(pat.tail)
    if isinstance(pat, TagPat):
        return pattern_bound_names(pat.inner)
    if isinstance(pat, RecordPat):
        names: list[str] = []
        if pat.bind_name:
            names.append(pat.bind_name)
        for _, fp in pat.field_pats:
            names.extend(pattern_bound_names(fp))
        return tuple(names)
    raise TypeError(f"Unknown pattern: {pat!r}")


def pattern_is_scrutinizing(pat: Pattern) -> bool:
    """True if matching this pattern must inspect/force the argument value."""
    return not isinstance(pat, VarPat)


def format_pattern(pat: Pattern) -> str:
    if isinstance(pat, VarPat):
        return pat.name
    if isinstance(pat, LitPat):
        if isinstance(pat.value, bool):
            return "true" if pat.value else "false"
        if isinstance(pat.value, str):
            return repr(pat.value)
        return str(pat.value)
    if isinstance(pat, EmptyListPat):
        return "[]"
    if isinstance(pat, ConsPat):
        return f"[{format_pattern(pat.head)}|{format_pattern(pat.tail)}]"
    if isinstance(pat, TagPat):
        return f"{pat.tag}:{format_pattern(pat.inner)}"
    if isinstance(pat, RecordPat):
        parts = []
        if pat.bind_name:
            parts.append(pat.bind_name)
        for fname, fp in pat.field_pats:
            parts.append(f"{fname}={format_pattern(fp)}")
        return f"{pat.ctor}({', '.join(parts)})"
    raise TypeError(f"Unknown pattern: {pat!r}")


# ---------------------------------------------------------------------------
# Surface Expression AST
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ELit:
    value: Union[bool, int, Fraction, str]


@dataclass(frozen=True)
class EAtom:
    name: str


@dataclass(frozen=True)
class EIdent:
    name: str


@dataclass(frozen=True)
class ECall:
    stem: str
    args: tuple["Expr", ...]


@dataclass(frozen=True)
class EField:
    target: "Expr"
    field_name: str


@dataclass(frozen=True)
class ETag:
    tag: str
    value: "Expr"


@dataclass(frozen=True)
class EList:
    items: tuple["Expr", ...]


@dataclass(frozen=True)
class ECons:
    head: "Expr"
    tail: "Expr"


@dataclass(frozen=True)
class EBinOp:
    op: str
    left: "Expr"
    right: "Expr"


@dataclass(frozen=True)
class EUnaryNeg:
    operand: "Expr"


@dataclass(frozen=True)
class EIf:
    cond: "Expr"
    then_expr: "Expr"
    else_expr: "Expr"


@dataclass(frozen=True)
class EResidue:
    template: str
    holes: tuple["Expr", ...]


@dataclass(frozen=True)
class ENewRecord:
    ctor: str
    obj_id: "Expr"
    base: Optional["Expr"] = None
    field_overrides: tuple[tuple[str, "Expr"], ...] = ()


Expr = Union[
    ELit,
    EAtom,
    EIdent,
    ECall,
    EField,
    ETag,
    EList,
    ECons,
    EBinOp,
    EUnaryNeg,
    EIf,
    EResidue,
    ENewRecord,
]


# ---------------------------------------------------------------------------
# Dictionary Declarations & Append-Only Log
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RecordDecl:
    """Dictionary-owned record constructor declaration."""

    name: str
    id_param: str
    fields: tuple[str, ...]
    extends: Optional[str] = None
    entails: tuple[str, ...] = ()
    source_line: int = 0


@dataclass(frozen=True)
class Entry:
    """One append-only dictionary entry."""

    index: int  # 1-based E1, E2, ...
    headword: str
    label: str
    role: str  # "wall" | "chimney" | "corner" | "clause" | "admit" | "entry"
    patterns: tuple[Pattern, ...]
    syntax: Literal[":=", "="]
    raw_body: str
    raw_line: str
    source_line: int = 0
    expr_body: Optional[Expr] = None

    @property
    def entry_id(self) -> str:
        return f"E{self.index}"

    @property
    def arity(self) -> int:
        return len(self.patterns)

    @property
    def is_wall(self) -> bool:
        return self.role == "wall"

    @property
    def bound_names(self) -> tuple[str, ...]:
        out: list[str] = []
        for pat in self.patterns:
            out.extend(pattern_bound_names(pat))
        return tuple(out)


@dataclass
class DictionaryLog:
    """Append-only Authority Dictionary log."""

    name: str = "unnamed"
    edition: str = "draft"
    entries: list[Entry] = field(default_factory=list)
    records: dict[str, RecordDecl] = field(default_factory=dict)
    source: str = ""

    def append_record(self, decl: RecordDecl) -> None:
        if decl.name in self.records:
            raise ValueError(f"Duplicate record declaration: {decl.name}")
        if decl.extends is not None and decl.extends not in self.records:
            raise ValueError(
                f"Record {decl.name} extends undeclared record {decl.extends} "
                f"(append-only order requires base before extension)"
            )
        self.records[decl.name] = decl

    def append_entry(self, entry: Entry) -> None:
        # Validate arity consistency across entries of the same stem.
        for existing in self.entries:
            if existing.headword == entry.headword:
                if existing.arity != entry.arity:
                    raise ValueError(
                        f"Arity conflict for {entry.headword!r}: "
                        f"E{existing.index} has arity {existing.arity}, "
                        f"E{entry.index} has arity {entry.arity}"
                    )
                if existing.label == entry.label and existing.patterns == entry.patterns:
                    raise ValueError(
                        f"Duplicate label {entry.label!r} with identical patterns "
                        f"for {entry.headword!r} (E{existing.index} and E{entry.index})"
                    )
        self.entries.append(entry)

    def headwords(self) -> tuple[str, ...]:
        seen: dict[str, None] = {}
        for entry in self.entries:
            seen[entry.headword] = None
        return tuple(seen.keys())

    def content_hash(self) -> str:
        canonical = "\n".join(
            [
                f"R:{r.name}({r.id_param}):{r.extends or ''}:{','.join(r.fields)}"
                for r in self.records.values()
            ]
            + [
                f"E{e.index}:{e.headword}({','.join(format_pattern(p) for p in e.patterns)})"
                f"[{e.label}]{e.syntax}{e.raw_body}"
                for e in self.entries
            ]
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @property
    def dictionary_id(self) -> str:
        return f"{self.name}@{self.content_hash()[:12]}"


# ---------------------------------------------------------------------------
# Expression Lexer & Recursive-Descent Parser
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Tok:
    kind: str
    text: str
    pos: int


_KEYWORDS = frozenset({"if", "then", "else", "new", "true", "false", "and", "or"})
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)*")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


def _tokenize_expr(text: str) -> list[_Tok]:
    tokens: list[_Tok] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        # Two-char operators
        if text[i : i + 2] in ("==", "!=", "<=", ">="):
            tokens.append(_Tok("OP", text[i : i + 2], i))
            i += 2
            continue
        # Strings
        if ch in ('"', "'"):
            quote = ch
            j = i + 1
            buf: list[str] = []
            while j < n and text[j] != quote:
                if text[j] == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    buf.append({"n": "\n", "t": "\t", "\\": "\\", '"': '"', "'": "'"}.get(nxt, nxt))
                    j += 2
                else:
                    buf.append(text[j])
                    j += 1
            if j >= n:
                raise ValueError(f"Unterminated string literal at offset {i} in {text!r}")
            kind = "STR" if quote == '"' else "ATOM"
            tokens.append(_Tok(kind, "".join(buf), i))
            i = j + 1
            continue
        # Numbers
        m_num = _NUMBER_RE.match(text, i)
        if m_num:
            tokens.append(_Tok("NUM", m_num.group(), i))
            i = m_num.end()
            continue
        # Identifiers / hyphenated headwords / keywords
        m_id = _IDENT_RE.match(text, i)
        if m_id:
            word = m_id.group()
            kind = "KW" if word in _KEYWORDS else "IDENT"
            tokens.append(_Tok(kind, word, i))
            i = m_id.end()
            continue
        # Single-char tokens
        if ch in "+-*/<>()[].,:=|":
            kind = "OP" if ch in "+-*/<>" else ch
            tokens.append(_Tok(kind, ch, i))
            i += 1
            continue
        raise ValueError(f"Unexpected character {ch!r} at offset {i} in {text!r}")
    tokens.append(_Tok("EOF", "", n))
    return tokens


class _ExprParser:
    def __init__(self, tokens: list[_Tok], source: str) -> None:
        self.tokens = tokens
        self.source = source
        self.pos = 0

    def peek(self, offset: int = 0) -> _Tok:
        idx = min(self.pos + offset, len(self.tokens) - 1)
        return self.tokens[idx]

    def consume(self, kind: Optional[str] = None, text: Optional[str] = None) -> _Tok:
        tok = self.peek()
        if kind is not None and tok.kind != kind:
            raise ValueError(f"Expected {kind}, got {tok.kind}({tok.text!r}) in {self.source!r}")
        if text is not None and tok.text != text:
            raise ValueError(f"Expected {text!r}, got {tok.text!r} in {self.source!r}")
        self.pos += 1
        return tok

    def parse(self) -> Expr:
        expr = self.parse_conditional()
        if self.peek().kind != "EOF":
            tok = self.peek()
            raise ValueError(f"Unexpected trailing token {tok.text!r} in {self.source!r}")
        return expr

    def parse_conditional(self) -> Expr:
        # Prefix form: if cond then a else b
        if self.peek().kind == "KW" and self.peek().text == "if":
            self.consume("KW", "if")
            cond = self.parse_conditional()
            self.consume("KW", "then")
            then_e = self.parse_conditional()
            self.consume("KW", "else")
            else_e = self.parse_conditional()
            return EIf(cond, then_e, else_e)
        expr = self.parse_or()
        # Postfix Python-style form: a if cond else b
        if self.peek().kind == "KW" and self.peek().text == "if":
            self.consume("KW", "if")
            cond = self.parse_or()
            self.consume("KW", "else")
            else_e = self.parse_conditional()
            return EIf(cond, expr, else_e)
        return expr

    def parse_or(self) -> Expr:
        left = self.parse_and()
        while self.peek().kind == "KW" and self.peek().text == "or":
            self.consume("KW", "or")
            right = self.parse_and()
            left = EBinOp("or", left, right)
        return left

    def parse_and(self) -> Expr:
        left = self.parse_comparison()
        while self.peek().kind == "KW" and self.peek().text == "and":
            self.consume("KW", "and")
            right = self.parse_comparison()
            left = EBinOp("and", left, right)
        return left

    def parse_comparison(self) -> Expr:
        left = self.parse_additive()
        if self.peek().kind == "OP" and self.peek().text in ("==", "!=", "<", "<=", ">", ">="):
            op = self.consume("OP").text
            right = self.parse_additive()
            return EBinOp(op, left, right)
        return left

    def parse_additive(self) -> Expr:
        left = self.parse_multiplicative()
        while self.peek().kind == "OP" and self.peek().text in ("+", "-"):
            op = self.consume("OP").text
            right = self.parse_multiplicative()
            left = EBinOp(op, left, right)
        return left

    def parse_multiplicative(self) -> Expr:
        left = self.parse_unary()
        while self.peek().kind == "OP" and self.peek().text in ("*", "/"):
            op = self.consume("OP").text
            right = self.parse_unary()
            left = EBinOp(op, left, right)
        return left

    def parse_unary(self) -> Expr:
        if self.peek().kind == "OP" and self.peek().text == "-":
            self.consume("OP", "-")
            operand = self.parse_unary()
            if isinstance(operand, ELit) and isinstance(operand.value, (int, Fraction)) and not isinstance(operand.value, bool):
                return ELit(-operand.value)
            return EUnaryNeg(operand)
        return self.parse_tagged()

    def parse_tagged(self) -> Expr:
        # Right-associative tag construction: A:spring:s1
        if self.peek().kind == "IDENT" and self.peek(1).kind == ":":
            tag = self.consume("IDENT").text
            self.consume(":")
            inner = self.parse_tagged()
            return ETag(tag, inner)
        return self.parse_postfix()

    def parse_postfix(self) -> Expr:
        expr = self.parse_primary()
        while self.peek().kind == ".":
            self.consume(".")
            fname = self.consume("IDENT").text
            expr = EField(expr, fname)
        return expr

    def parse_primary(self) -> Expr:
        tok = self.peek()
        if tok.kind == "NUM":
            self.consume("NUM")
            if "." in tok.text:
                return ELit(Fraction(tok.text))
            return ELit(int(tok.text))
        if tok.kind == "STR":
            self.consume("STR")
            return ELit(tok.text)
        if tok.kind == "ATOM":
            self.consume("ATOM")
            return EAtom(tok.text)
        if tok.kind == "KW" and tok.text in ("true", "false"):
            self.consume("KW")
            return ELit(tok.text == "true")
        if tok.kind == "KW" and tok.text == "new":
            return self.parse_new_record()
        if tok.kind == "(":
            self.consume("(")
            inner = self.parse_conditional()
            self.consume(")")
            return inner
        if tok.kind == "[":
            return self.parse_list()
        if tok.kind == "IDENT":
            name = self.consume("IDENT").text
            if self.peek().kind == "(":
                self.consume("(")
                args: list[Expr] = []
                if self.peek().kind != ")":
                    args.append(self.parse_conditional())
                    while self.peek().kind == ",":
                        self.consume(",")
                        args.append(self.parse_conditional())
                self.consume(")")
                if name == "R":
                    if not args or not isinstance(args[0], ELit) or not isinstance(args[0].value, (str, int)):
                        raise ValueError(f"R(...) requires a string or integer template first in {self.source!r}")
                    tmpl = str(args[0].value)
                    holes = tuple(args[1:])
                    if tmpl.count("□") != len(holes):
                        raise ValueError(
                            f"Residue hole count ({tmpl.count('□')}) differs from operand count ({len(holes)})"
                        )
                    return EResidue(tmpl, holes)
                return ECall(name, tuple(args))
            return EIdent(name)
        raise ValueError(f"Unexpected token {tok.kind}({tok.text!r}) in {self.source!r}")

    def parse_new_record(self) -> ENewRecord:
        self.consume("KW", "new")
        ctor = self.consume("IDENT").text
        self.consume("(")
        obj_id = self.parse_conditional()
        base: Optional[Expr] = None
        overrides: list[tuple[str, Expr]] = []
        while self.peek().kind == ",":
            self.consume(",")
            key = self.consume("IDENT").text
            self.consume("=")
            val = self.parse_conditional()
            if key == "base":
                base = val
            else:
                overrides.append((key, val))
        self.consume(")")
        return ENewRecord(ctor=ctor, obj_id=obj_id, base=base, field_overrides=tuple(overrides))

    def parse_list(self) -> Expr:
        self.consume("[")
        if self.peek().kind == "]":
            self.consume("]")
            return EList(())
        first = self.parse_conditional()
        if self.peek().kind == "|":
            self.consume("|")
            tail = self.parse_conditional()
            self.consume("]")
            return ECons(first, tail)
        items = [first]
        while self.peek().kind == ",":
            self.consume(",")
            items.append(self.parse_conditional())
        self.consume("]")
        return EList(tuple(items))


def parse_expr(text: str) -> Expr:
    return _ExprParser(_tokenize_expr(text), text).parse()


# ---------------------------------------------------------------------------
# Pattern Parser
# ---------------------------------------------------------------------------

class _PatternParser:
    def __init__(self, tokens: list[_Tok], source: str) -> None:
        self.tokens = tokens
        self.source = source
        self.pos = 0

    def peek(self, offset: int = 0) -> _Tok:
        idx = min(self.pos + offset, len(self.tokens) - 1)
        return self.tokens[idx]

    def consume(self, kind: Optional[str] = None, text: Optional[str] = None) -> _Tok:
        tok = self.peek()
        if kind is not None and tok.kind != kind:
            raise ValueError(f"Expected {kind} in pattern, got {tok.kind}({tok.text!r}) in {self.source!r}")
        if text is not None and tok.text != text:
            raise ValueError(f"Expected {text!r} in pattern, got {tok.text!r} in {self.source!r}")
        self.pos += 1
        return tok

    def parse(self) -> Pattern:
        pat = self.parse_pattern()
        if self.peek().kind != "EOF":
            raise ValueError(f"Trailing token {self.peek().text!r} in pattern {self.source!r}")
        return pat

    def parse_pattern(self) -> Pattern:
        tok = self.peek()
        if tok.kind == "NUM":
            self.consume("NUM")
            if "." in tok.text:
                raise ValueError(f"Float literal patterns are not supported: {tok.text}")
            return LitPat(int(tok.text))
        if tok.kind == "STR":
            self.consume("STR")
            return LitPat(tok.text)
        if tok.kind == "ATOM":
            self.consume("ATOM")
            return LitPat(tok.text)
        if tok.kind == "KW" and tok.text in ("true", "false"):
            self.consume("KW")
            return LitPat(tok.text == "true")
        if tok.kind == "[":
            self.consume("[")
            if self.peek().kind == "]":
                self.consume("]")
                return EmptyListPat()
            head = self.parse_pattern()
            self.consume("|")
            tail = self.parse_pattern()
            self.consume("]")
            return ConsPat(head, tail)
        if tok.kind == "IDENT":
            # Tag pattern: A:x or A:spring:s
            if self.peek(1).kind == ":":
                tag = self.consume("IDENT").text
                self.consume(":")
                inner = self.parse_pattern()
                return TagPat(tag, inner)
            # Record pattern: MaterialObject(p) or MaterialObject(p, inertial-mass=m)
            if self.peek(1).kind == "(":
                ctor = self.consume("IDENT").text
                self.consume("(")
                bind_name: Optional[str] = None
                field_pats: list[tuple[str, Pattern]] = []
                if self.peek().kind != ")":
                    if self.peek().kind == "IDENT" and self.peek(1).kind != "=":
                        bind_name = self.consume("IDENT").text
                        if self.peek().kind == ",":
                            self.consume(",")
                    while self.peek().kind != ")":
                        fname = self.consume("IDENT").text
                        self.consume("=")
                        fpat = self.parse_pattern()
                        field_pats.append((fname, fpat))
                        if self.peek().kind == ",":
                            self.consume(",")
                self.consume(")")
                return RecordPat(ctor=ctor, bind_name=bind_name, field_pats=tuple(field_pats))
            name = self.consume("IDENT").text
            return VarPat(name)
        raise ValueError(f"Invalid pattern starting at {tok.text!r} in {self.source!r}")


def parse_pattern(text: str) -> Pattern:
    return _PatternParser(_tokenize_expr(text), text).parse()


# ---------------------------------------------------------------------------
# Dictionary File Parser (.vd)
# ---------------------------------------------------------------------------

_RECORD_LINE_RE = re.compile(
    r"^record\s+([A-Za-z_][A-Za-z0-9_-]*)\s*\(\s*([A-Za-z_][A-Za-z0-9_-]*)\s*\)"
    r"(?:\s+extends\s+([A-Za-z_][A-Za-z0-9_-]*))?\s*:\s*(.+?)(?:\s+entails\s+(.+))?$"
)

_ENTRY_SPLIT_RE = re.compile(r"^(.+?)\s*(:=|=)\s*(.+)$")
_KNOWN_ROLES = frozenset({"wall", "chimney", "corner", "clause", "admit", "entail"})


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    in_quote: Optional[str] = None
    start = 0
    for i, ch in enumerate(text):
        if in_quote:
            if ch == in_quote and (i == 0 or text[i - 1] != "\\"):
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_entry_header(header: str, line_no: int) -> tuple[str, tuple[Pattern, ...], Optional[str]]:
    """Parse ``headword(pat1, pat2) [label]`` or ``headword [label]``."""
    header = header.strip()
    label: Optional[str] = None
    # Check trailing [label] (must not be confused with empty list [] inside parens)
    if header.endswith("]"):
        lbr = header.rfind("[")
        # Ensure this bracket is outside parentheses
        if lbr != -1 and header[:lbr].count("(") == header[:lbr].count(")"):
            label = header[lbr + 1 : -1].strip()
            if not label:
                raise ValueError(f"Empty entry label on line {line_no}")
            header = header[:lbr].strip()

    # Check parameter list (...)
    if "(" in header:
        if not header.endswith(")"):
            raise ValueError(f"Malformed parameter list on line {line_no}: {header!r}")
        lp = header.index("(")
        stem = header[:lp].strip()
        raw_params = header[lp + 1 : -1].strip()
        patterns = tuple(parse_pattern(p) for p in _split_top_level_commas(raw_params)) if raw_params else ()
    else:
        stem = header
        patterns = ()

    if not _IDENT_RE.fullmatch(stem) or stem in ("R", "new", "record"):
        raise ValueError(f"Invalid headword {stem!r} on line {line_no}")

    # Check uniqueness of bound variable names across patterns
    bound: list[str] = []
    for pat in patterns:
        bound.extend(pattern_bound_names(pat))
    if len(set(bound)) != len(bound):
        raise ValueError(f"Duplicate bound variable in patterns for {stem!r} on line {line_no}")

    return stem, patterns, label


def parse_dictionary(source: str, *, name: str = "unnamed", edition: str = "draft") -> DictionaryLog:
    """Parse an append-only ``.vd`` dictionary source into a ``DictionaryLog``."""
    log = DictionaryLog(name=name, edition=edition, source=source)
    # Track auto-labels per headword so unlabeled entries get unique labels.
    counts_by_stem: dict[str, int] = {}

    for line_no, raw_line in enumerate(source.splitlines(), 1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        # 1. Record declaration
        m_rec = _RECORD_LINE_RE.match(stripped)
        if m_rec:
            rname, id_param, extends, raw_fields, raw_entails = m_rec.groups()
            fields_list = tuple(f.strip() for f in raw_fields.split(",") if f.strip())
            if not fields_list:
                raise ValueError(f"Record {rname!r} must declare at least one field (line {line_no})")
            for f in fields_list:
                if not _IDENT_RE.fullmatch(f):
                    raise ValueError(f"Invalid field name {f!r} in record {rname!r} (line {line_no})")
            entails_list = (
                tuple(e.strip() for e in raw_entails.split(",") if e.strip())
                if raw_entails
                else ()
            )
            for ef in entails_list:
                if not _IDENT_RE.fullmatch(ef):
                    raise ValueError(f"Invalid entailed field {ef!r} in record {rname!r} (line {line_no})")
            log.append_record(
                RecordDecl(
                    name=rname,
                    id_param=id_param,
                    fields=fields_list,
                    extends=extends,
                    entails=entails_list,
                    source_line=line_no,
                )
            )
            continue

        # 2. Entry line
        # Find the first top-level ':=' or '=' (outside quotes/parens/brackets).
        syntax_pos = -1
        syntax_op = ""
        depth = 0
        in_quote: Optional[str] = None
        i = 0
        while i < len(stripped):
            ch = stripped[i]
            if in_quote:
                if ch == in_quote and (i == 0 or stripped[i - 1] != "\\"):
                    in_quote = None
                i += 1
                continue
            if ch in ('"', "'"):
                in_quote = ch
            elif ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
            elif depth == 0:
                if stripped[i : i + 2] == ":=":
                    syntax_pos, syntax_op = i, ":="
                    break
                if ch == "=" and stripped[i : i + 2] != "==" and (i == 0 or stripped[i - 1] not in "!<>:"):
                    syntax_pos, syntax_op = i, "="
                    break
            i += 1
        if syntax_pos == -1:
            raise ValueError(f"Malformed entry on line {line_no}: {stripped!r}")

        header_str = stripped[:syntax_pos].strip()
        body_str = stripped[syntax_pos + len(syntax_op) :].strip()
        if not body_str:
            raise ValueError(f"Empty body on line {line_no}")

        stem, patterns, explicit_label = _parse_entry_header(header_str, line_no)
        counts_by_stem[stem] = counts_by_stem.get(stem, 0) + 1

        if explicit_label is not None:
            label = explicit_label
            role = explicit_label if explicit_label in _KNOWN_ROLES else "entry"
        elif any(pattern_is_scrutinizing(p) for p in patterns):
            label = f"clause_{counts_by_stem[stem]}"
            role = "clause"
        else:
            label = "only" if counts_by_stem[stem] == 1 else f"def_{counts_by_stem[stem]}"
            role = "entry"

        expr_body = parse_expr(body_str) if syntax_op == "=" else None
        entry = Entry(
            index=len(log.entries) + 1,
            headword=stem,
            label=label,
            role=role,
            patterns=patterns,
            syntax=syntax_op,  # type: ignore[arg-type]
            raw_body=body_str,
            raw_line=stripped,
            source_line=line_no,
            expr_body=expr_body,
        )
        log.append_entry(entry)

    # Validate RecordPat references against declared records
    for entry in log.entries:
        for pat in entry.patterns:
            _validate_pattern_records(pat, log, entry.source_line)

    return log


def _validate_pattern_records(pat: Pattern, log: DictionaryLog, line_no: int) -> None:
    if isinstance(pat, RecordPat):
        if pat.ctor not in log.records:
            raise ValueError(f"Undeclared record constructor {pat.ctor!r} in pattern on line {line_no}")
        for _, fp in pat.field_pats:
            _validate_pattern_records(fp, log, line_no)
    elif isinstance(pat, ConsPat):
        _validate_pattern_records(pat.head, log, line_no)
        _validate_pattern_records(pat.tail, log, line_no)
    elif isinstance(pat, TagPat):
        _validate_pattern_records(pat.inner, log, line_no)
