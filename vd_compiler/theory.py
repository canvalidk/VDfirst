"""A theory in its two parts: a dictionary, and the kinds of object.

The dictionary holds headwords and their definitions. The kinds say which kinds
of object there are and which slots each has. Neither may hold lines of the
other, and each has its own hash. See ``specs/2026-12-22-objects-by-need.md``.

A dictionary comes in one of two writings, and each is read by its own rules,
for its entries, for the question and for the answers alike:

- *brackets*, prototype 2's: ``mass(MaterialObject(p)) := the mass of p``;
- *underscores*, the shared core's: ``mass_p``. It is read by the shared core
  itself (its tokeniser, its instantiation, its rule for which entries fit), so
  its wordings are the ones it always had. Only brackets can ask for an object.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping, Sequence, Union

from application import HeadwordCall, HeadwordSignature, list_items, tagged_value
from engine import VDInstance
from simulator import Simulator

from .ir import (
    IR, Call, CompiledDictionary, CompiledEntry, Lit, Residue, compile_dictionary,
    compile_query, lower_text,
)
from .syntax import Entry, parse_dictionary
from .terms import BOX, Atom, Scalar, Tagged, Term, TermList
from .vm import CONDITIONAL


WRITINGS = ("brackets", "underscores")
_KIND_LINE = re.compile(r"^\s*record\s")
_WHOLE_NUMBER = re.compile(r"-?(?:0|[1-9]\d*)")


def _is_line(line: str) -> bool:
    return bool(line.strip()) and not line.strip().startswith("#")


class Theory:
    """A dictionary and the kinds of object, compiled together and kept apart."""

    def __init__(
        self,
        name: str,
        dictionary: Union[str, Sequence[tuple[str, str]]],
        kinds: str = "",
        *,
        writing: str = "brackets",
    ) -> None:
        if writing not in WRITINGS:
            raise ValueError(f"unknown writing {writing!r}; use one of {', '.join(WRITINGS)}")
        for number, line in enumerate(kinds.splitlines(), 1):
            if _is_line(line) and not _KIND_LINE.match(line):
                raise ValueError(f"line {number} of the kinds is not a kind of object: {line.strip()!r}")
        self.name = name
        self.kinds = kinds
        self.writing = writing
        self.dictionary: Union[str, tuple[tuple[str, str], ...]]
        if writing == "brackets":
            if not isinstance(dictionary, str):
                raise TypeError("a dictionary written with brackets is given as text")
            for number, line in enumerate(dictionary.splitlines(), 1):
                if _KIND_LINE.match(line):
                    raise ValueError(
                        f"line {number} of the dictionary declares a kind of object; "
                        f"kinds are kept apart from the dictionary: {line.strip()!r}"
                    )
            self.dictionary = dictionary
            self.compiled = compile_dictionary(kinds.rstrip("\n") + "\n" + dictionary, name=name)
        else:
            if isinstance(dictionary, str):
                raise TypeError("a dictionary written with underscores is given as (headword, definition) pairs")
            self.dictionary = tuple((headword, definition) for headword, definition in dictionary)
            self.compiled = _compile_underscores(name, self.dictionary, kinds, self.dictionary_id)

    @classmethod
    def from_vd(cls, text: str, name: str = "unnamed") -> "Theory":
        """Split one of prototype 2's files, which hold both parts, into the two."""
        lines = text.splitlines()
        return cls(
            name,
            "\n".join(line for line in lines if not _KIND_LINE.match(line)) + "\n",
            "\n".join(line for line in lines if _KIND_LINE.match(line)) + "\n",
        )

    @classmethod
    def from_instance(cls, instance: VDInstance, kinds: str = "") -> "Theory":
        """A shared-core dictionary, unchanged, with any kinds beside it."""
        pairs = tuple((entry.headword, entry.definition) for entry in instance.entries)
        return cls(instance.name, pairs, kinds, writing="underscores")

    # ── Identity ────────────────────────────────────────────────────

    @property
    def dictionary_id(self) -> str:
        return _digest([self.writing, self.dictionary])

    @property
    def kinds_id(self) -> str:
        return _digest([
            [decl.name, decl.id_param, decl.extends, list(decl.fields), list(decl.entails)]
            for decl in self.compiled.records.values()
        ])

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "writing": self.writing,
            "dictionary": self.dictionary if isinstance(self.dictionary, str)
            else [list(pair) for pair in self.dictionary],
            "dictionary_id": self.dictionary_id,
            "kinds": self.kinds,
            "kinds_id": self.kinds_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Theory":
        dictionary = data["dictionary"]
        theory = cls(
            data["name"],
            dictionary if isinstance(dictionary, str) else [tuple(pair) for pair in dictionary],
            data["kinds"],
            writing=data["writing"],
        )
        for part in ("dictionary_id", "kinds_id"):
            if data[part] != getattr(theory, part):
                raise ValueError(f"the saved {part} does not match the saved theory")
        return theory

    # ── Reading entries and text ────────────────────────────────────

    def headword_line(self, index: int) -> tuple[str, str]:
        """Entry ``index`` as authored: its headword and its definition."""
        entry = self.compiled.entries_by_index[index].raw_entry
        if not isinstance(self.dictionary, str):
            return self.dictionary[index]
        return _authored_headword(entry.raw_line), entry.raw_body

    def read(self, text: str) -> Residue:
        """Text with its headwords as holes, such as an answer."""
        if self.compiled.spelled is not None:
            return self.compiled.spelled.read(text)
        return lower_text(self.compiled, text)

    def read_question(self, text: str) -> Residue:
        """A question: a wording, whose headwords are then dealt with.

        With brackets it may also be one expression, such as ``A.mass`` or
        ``mass(new MaterialObject('A'))``, or a conditional.
        """
        if self.compiled.spelled is None:
            try:
                return Residue("□", (compile_query(self.compiled, text),), spelling=text)
            except (ValueError, SyntaxError):
                pass
            wording = self.read(text)
            if wording.template == CONDITIONAL:
                return Residue("□", (wording,), spelling=text)
            return wording
        return self.read(text)

    def other_headwords(self, answer: str, left: Sequence[str]) -> list[str]:
        """The headwords an answer names, apart from those of ``left`` in braces.

        A list or tagged value is one value: the names inside it are not headwords.
        """
        if has_form(parse_value(answer)):
            return []
        rest = answer
        for headword in sorted(left, key=len, reverse=True):
            rest = rest.replace("{" + headword + "}", " ")
        try:
            return sorted({hole.spelling for hole in self.read(rest).holes})
        except (ValueError, SyntaxError) as problem:
            raise ValueError(
                f"{answer!r} names a headword in a way that cannot be read ({problem}); "
                "plain text that reads like a headword is written in backticks"
            ) from problem

    def fuller_call(self, demanded: str, supplied: str) -> Call:
        """``supplied`` as another call of the demanded headword, with no fewer arguments.

        Such as the list of members, or the next value of a counter. Only for a
        dictionary with underscores.
        """
        if self.compiled.spelled is None:
            raise ValueError("a call written with brackets has all its arguments, so none can be supplied")
        found = self.read(supplied)
        if found.template == "□":
            call = found.holes[0]
            asked = HeadwordCall.parse(demanded)
            if (
                isinstance(call, Call) and call.stem == asked.stem
                and call.spelling != demanded and len(call.args) >= asked.arity
            ):
                return call
        raise ValueError(
            f"{supplied!r} is not a fuller call of {demanded!r}; a value goes in through "
            "a definition: open the headword and answer its wording"
        )


# ── Dictionaries written with underscores ───────────────────────────


class _Spelled:
    """The shared core's answers to the evaluator's questions about a call."""

    def __init__(self, instance: VDInstance) -> None:
        self._simulator = Simulator(instance)

    def fitting(self, call: str) -> tuple[int, ...]:
        return tuple(self._simulator.entry_indexes(call))

    def bindings(self, index: int, call: str) -> tuple[tuple[str, str], ...]:
        return tuple(self._simulator.entry_use(index, call).bindings)

    def text(self, index: int, call: str) -> str:
        return self._simulator.instantiated_entry_text(index, call)

    def read(self, text: str) -> Residue:
        found = self._simulator.analyse(text)
        latents = [chunk.replace("□", BOX) for chunk in found.residual.latent]
        holes: list[IR] = []
        for headword in found.headwords:
            call = HeadwordCall.parse(headword)
            holes.append(Call(
                call.stem, tuple(Lit(Atom(actual), spelling=actual) for actual in call.actuals),
                spelling=headword,
            ))
        return Residue("□".join(latents), tuple(holes), spelling=text)


def _compile_underscores(
    name: str, pairs: Sequence[tuple[str, str]], kinds: str, dictionary_id: str,
) -> CompiledDictionary:
    instance = VDInstance(name)
    instance.append_many(list(pairs))
    spelled = _Spelled(instance)
    by_stem: dict[str, list[CompiledEntry]] = {}
    by_index: dict[int, CompiledEntry] = {}
    # Entries keep the shared core's numbers, which start at 0.
    for index, (headword, definition) in enumerate(pairs):
        signature = HeadwordSignature.parse(headword)
        entry = CompiledEntry(
            index=index, stem=signature.stem, label=f"E{index}", role="entry", patterns=(),
            arity=signature.arity, is_wall=False, ir_body=spelled.read(definition),
            raw_entry=Entry(
                index=index, headword=signature.stem, label=f"E{index}", role="entry", patterns=(),
                syntax=":=", raw_body=definition, raw_line=f"{headword} := {definition}", source_line=index,
            ),
            source_line=index,
        )
        by_stem.setdefault(signature.stem, []).append(entry)
        by_index[index] = entry
    return CompiledDictionary(
        dictionary_id=f"{name}@{dictionary_id[:12]}", name=name, edition="draft",
        content_hash=dictionary_id, source=json.dumps(list(pairs), ensure_ascii=False),
        records=dict(parse_dictionary(kinds, name=name).records),
        entries_by_stem={stem: tuple(entries) for stem, entries in by_stem.items()},
        entries_by_index=by_index, spelled=spelled,
    )


# ── Values ──────────────────────────────────────────────────────────


def parse_value(text: str) -> Term:
    """What a text is to the evaluator.

    A list (``[A:x,R:y]``), a tagged value, a whole number and true or false
    have a form that an entry can match on. Everything else is text. A value
    always reads back exactly as it was written.
    """
    items = list_items(text)
    if items is not None:
        return TermList(tuple(parse_value(item) for item in items))
    tagged = tagged_value(text)
    if tagged is not None:
        return Tagged(tagged[0], parse_value(tagged[1]))
    if _WHOLE_NUMBER.fullmatch(text) and text != "-0":
        return Scalar(int(text))
    if text in ("true", "false"):
        return Scalar(text == "true")
    return Scalar(text)


def has_form(term: Term) -> bool:
    """Whether a value read from text is more than text."""
    return not (isinstance(term, Scalar) and isinstance(term.value, str))


def _authored_headword(line: str) -> str:
    """The part of an entry line before its ``:=`` or ``=``."""
    depth, quote = 0, ""
    for i, ch in enumerate(line):
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0 and (line.startswith(":=", i) or ch == "="):
            return line[:i].strip()
    return line.strip()


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()
