"""Layer 0: Static Structural, Hypergraph, Law-House, Record, and Mode Auditor.

Pure static analysis over a compiled Prototype v2 ``CompiledDictionary`` OR
legacy ``VDfirst`` ``(headword, definition)`` pairs (e.g. ``VD-Newton`` Design 3).

Computes:
- Immutable ``dictionary_id`` (SHA-256 content hash)
- True directed hypergraph ``A -> {B, C, ...}`` (one hyperedge per entry)
- 3-cycle Laws ``{A, B, C}`` where each node has an inward hyperedge using the other two
- 6-entry Law Houses (chimneys, 3 inward corners, outward walls)
- Law degrees per headword, forest / optional R-LAW-05 (unique-November) fan-out,
  and Ramsey / hub-sharing excess
- Record / interface completeness (``entails`` validation, admit producer check)
- Mode / determinism warnings flagging partial or relational entries (such as E10)
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from itertools import combinations
import re
from typing import Any, Optional, Sequence, Union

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
)


@dataclass(frozen=True)
class HyperEdge:
    """One directed hyperedge from a headword entry to its referenced headwords."""

    entry_id: str
    headword: str
    label: str
    role: str
    targets: frozenset[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "headword": self.headword,
            "label": self.label,
            "role": self.role,
            "targets": sorted(self.targets),
        }


@dataclass(frozen=True)
class LawHouse:
    """One detected 3-cycle law and its surrounding house entries."""

    nodes: tuple[str, str, str]
    corner_entries: dict[str, tuple[str, ...]]
    external_entries: dict[str, tuple[str, ...]]
    total_entries_on_nodes: int
    has_three_corners: bool
    has_external_grounding: bool
    is_six_entry_house: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": list(self.nodes),
            "corner_entries": {k: list(v) for k, v in self.corner_entries.items()},
            "external_entries": {k: list(v) for k, v in self.external_entries.items()},
            "total_entries_on_nodes": self.total_entries_on_nodes,
            "has_three_corners": self.has_three_corners,
            "has_external_grounding": self.has_external_grounding,
            "is_six_entry_house": self.is_six_entry_house,
        }


@dataclass(frozen=True)
class ModeWarning:
    """Mode/determinism finding (e.g. partial division or relational E10 mass inference)."""

    entry_id: str
    headword: str
    mode: str  # "partial" | "relational"
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "headword": self.headword,
            "mode": self.mode,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class RecordAuditIssue:
    record_name: str
    severity: str  # "error" | "warning"
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_name": self.record_name,
            "severity": self.severity,
            "message": self.message,
        }


@dataclass(frozen=True)
class StaticAuditReport:
    """Complete Layer 0 static audit artifact for a VD dictionary."""

    dictionary_id: str
    dictionary_name: str
    entry_count: int
    headword_count: int
    hyperedges: tuple[HyperEdge, ...]
    law_houses: tuple[LawHouse, ...]
    law_degrees: dict[str, int]
    ramsey_excess: int
    is_law_forest: bool
    r_law_05_fanout_violations: tuple[str, ...]
    record_issues: tuple[RecordAuditIssue, ...]
    mode_warnings: tuple[ModeWarning, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dictionary_id": self.dictionary_id,
            "dictionary_name": self.dictionary_name,
            "entry_count": self.entry_count,
            "headword_count": self.headword_count,
            "hyperedge_count": len(self.hyperedges),
            "law_houses": [h.to_dict() for h in self.law_houses],
            "law_degrees": dict(self.law_degrees),
            "ramsey_excess": self.ramsey_excess,
            "is_law_forest": self.is_law_forest,
            "r_law_05_fanout_violations": list(self.r_law_05_fanout_violations),
            "record_issues": [i.to_dict() for i in self.record_issues],
            "mode_warnings": [w.to_dict() for w in self.mode_warnings],
        }

    def format_summary(self) -> str:
        lines = [
            f"Layer 0 Static Audit: {self.dictionary_name} ({self.dictionary_id})",
            f"  Entries: {self.entry_count} | Headwords: {self.headword_count} | 3-cycle laws: {len(self.law_houses)}",
            f"  Law forest: {self.is_law_forest} | Ramsey hub excess: {self.ramsey_excess}",
        ]
        for h in self.law_houses:
            tag = "6-entry house" if h.is_six_entry_house else f"{h.total_entries_on_nodes}-entry house"
            lines.append(f"  Law {h.nodes}: {tag}")
        if self.mode_warnings:
            lines.append(f"  Mode warnings ({len(self.mode_warnings)}):")
            for mw in self.mode_warnings:
                lines.append(f"    - [{mw.mode}] {mw.entry_id} ({mw.headword}): {mw.reason}")
        if self.record_issues:
            lines.append(f"  Record issues ({len(self.record_issues)}):")
            for ri in self.record_issues:
                lines.append(f"    - [{ri.severity}] {ri.record_name}: {ri.message}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# IR Walkers for CompiledDictionary
# ---------------------------------------------------------------------------

def _collect_ir_refs(node: IR, known_headwords: frozenset[str], out: set[str]) -> None:
    if isinstance(node, Call):
        if node.stem in known_headwords:
            out.add(node.stem)
        for a in node.args:
            _collect_ir_refs(a, known_headwords, out)
    elif isinstance(node, Residue):
        for h in node.holes:
            _collect_ir_refs(h, known_headwords, out)
    elif isinstance(node, Construct):
        for p in node.parts:
            _collect_ir_refs(p, known_headwords, out)
    elif isinstance(node, MakeRecord):
        _collect_ir_refs(node.obj_id, known_headwords, out)
        if node.base is not None:
            _collect_ir_refs(node.base, known_headwords, out)
        for _, fv in node.field_overrides:
            _collect_ir_refs(fv, known_headwords, out)
    elif isinstance(node, FieldAccess):
        if node.field in known_headwords:
            out.add(node.field)
        _collect_ir_refs(node.target, known_headwords, out)
    elif isinstance(node, Branch):
        _collect_ir_refs(node.guard, known_headwords, out)
        _collect_ir_refs(node.then_br, known_headwords, out)
        _collect_ir_refs(node.else_br, known_headwords, out)
    elif isinstance(node, Assert):
        _collect_ir_refs(node.constraint, known_headwords, out)
        _collect_ir_refs(node.body, known_headwords, out)


def _collect_make_record_ctors(node: IR, out: set[str]) -> None:
    if isinstance(node, MakeRecord):
        out.add(node.ctor)
        if node.base is not None:
            _collect_make_record_ctors(node.base, out)
        for _, fv in node.field_overrides:
            _collect_make_record_ctors(fv, out)
    elif isinstance(node, Call):
        for a in node.args:
            _collect_make_record_ctors(a, out)
    elif isinstance(node, Residue):
        for h in node.holes:
            _collect_make_record_ctors(h, out)
    elif isinstance(node, Construct):
        for p in node.parts:
            _collect_make_record_ctors(p, out)
    elif isinstance(node, FieldAccess):
        _collect_make_record_ctors(node.target, out)
    elif isinstance(node, Branch):
        _collect_make_record_ctors(node.guard, out)
        _collect_make_record_ctors(node.then_br, out)
        _collect_make_record_ctors(node.else_br, out)
    elif isinstance(node, Assert):
        _collect_make_record_ctors(node.body, out)


def _detect_ir_mode_warnings(entry: CompiledEntry) -> list[ModeWarning]:
    warnings: list[ModeWarning] = []

    def walk(node: IR) -> None:
        if isinstance(node, Residue):
            if node.template == "□ divided by □":
                # Division where denominator is a call/var (not nonzero literal) is partial;
                # inertial-mass corner via F/a is specifically relational/partial (0/0!).
                denom = node.holes[1]
                is_nonzero_lit = (
                    isinstance(denom, Lit)
                    and hasattr(denom.value, "value")
                    and isinstance(denom.value.value, (int, float))
                    and denom.value.value != 0
                )
                if not is_nonzero_lit:
                    is_mass_corner = "mass" in entry.stem and entry.role == "corner"
                    mode = "relational" if is_mass_corner else "partial"
                    reason = (
                        "E10-style mass corner divides by acceleration (0/0 is relational: m > 0)"
                        if is_mass_corner
                        else f"division by potentially zero expression {denom.spelling or '□'}"
                    )
                    warnings.append(ModeWarning(entry.entry_id, entry.stem, mode, reason))
            elif node.template in ("mass-from-newton-ii □ □", "mass-estimator-layer1 □ □ □ □"):
                warnings.append(
                    ModeWarning(
                        entry.entry_id,
                        entry.stem,
                        "relational",
                        f"E10 relational mass inference via {node.template!r} (0/0 -> ConstrainedSet m > 0; "
                        f"measured output belongs exclusively in DerivedStore)",
                    )
                )
            elif node.template == "□ equals □" and entry.role in ("corner", "entry"):
                warnings.append(
                    ModeWarning(
                        entry.entry_id,
                        entry.stem,
                        "relational",
                        "symbolic equality constraint (requires solver/oracle to invert)",
                    )
                )
            for h in node.holes:
                walk(h)
        elif isinstance(node, Call):
            for a in node.args:
                walk(a)
        elif isinstance(node, Branch):
            walk(node.guard)
            walk(node.then_br)
            walk(node.else_br)
        elif isinstance(node, Construct):
            for p in node.parts:
                walk(p)
        elif isinstance(node, MakeRecord):
            for _, fv in node.field_overrides:
                walk(fv)
        elif isinstance(node, FieldAccess):
            walk(node.target)
        elif isinstance(node, Assert):
            walk(node.body)

    walk(entry.ir_body)
    return warnings


# ---------------------------------------------------------------------------
# Hypergraph Law-House & Graph Metrics Engine
# ---------------------------------------------------------------------------

def _analyze_hypergraph(
    *,
    dictionary_id: str,
    dictionary_name: str,
    headwords: Sequence[str],
    hyperedges: Sequence[HyperEdge],
    record_issues: Sequence[RecordAuditIssue] = (),
    mode_warnings: Sequence[ModeWarning] = (),
) -> StaticAuditReport:
    edges_by_hw: dict[str, list[HyperEdge]] = {hw: [] for hw in headwords}
    for he in hyperedges:
        edges_by_hw.setdefault(he.headword, []).append(he)

    # 1. Detect all 3-cycle laws {A, B, C} where A->(B,C), B->(A,C), C->(A,B)
    houses: list[LawHouse] = []
    # Restrict search to headwords that have at least one hyperedge with >= 2 targets
    candidates = [
        hw
        for hw in headwords
        if any(len(he.targets - {hw}) >= 2 for he in edges_by_hw.get(hw, ()))
    ]

    for a, b, c in combinations(sorted(candidates), 3):
        a_corners = tuple(
            he.entry_id for he in edges_by_hw[a] if b in he.targets and c in he.targets
        )
        if not a_corners:
            continue
        b_corners = tuple(
            he.entry_id for he in edges_by_hw[b] if a in he.targets and c in he.targets
        )
        if not b_corners:
            continue
        c_corners = tuple(
            he.entry_id for he in edges_by_hw[c] if a in he.targets and b in he.targets
        )
        if not c_corners:
            continue

        corners = {a: a_corners, b: b_corners, c: c_corners}
        corner_ids = set(a_corners) | set(b_corners) | set(c_corners)
        externals: dict[str, tuple[str, ...]] = {}
        for node in (a, b, c):
            externals[node] = tuple(
                he.entry_id for he in edges_by_hw[node] if he.entry_id not in corner_ids
            )
        total_on_nodes = sum(len(edges_by_hw[n]) for n in (a, b, c))
        has_grounding = any(len(v) > 0 for v in externals.values())
        houses.append(
            LawHouse(
                nodes=(a, b, c),
                corner_entries=corners,
                external_entries=externals,
                total_entries_on_nodes=total_on_nodes,
                has_three_corners=True,
                has_external_grounding=has_grounding,
                is_six_entry_house=(total_on_nodes == 6),
            )
        )

    # 2. Law degrees per headword
    law_degrees: dict[str, int] = {hw: 0 for hw in headwords}
    for house in houses:
        for node in house.nodes:
            law_degrees[node] = law_degrees.get(node, 0) + 1

    # 3. Forest check on bipartite incidence graph (terms <-> laws) & Ramsey excess
    # In a bipartite forest with V_active terms + L laws and E_inc = 3*L incidence edges:
    # cycle rank (Betti-1) = E_inc - (V_active + L) + C_components.
    active_terms = [t for t, deg in law_degrees.items() if deg > 0]
    is_forest = _is_bipartite_law_forest(active_terms, houses)
    # Hub-sharing excess: number of extra law incidences beyond degree-1 isolated laws
    ramsey_excess = sum(max(0, deg - 1) for deg in law_degrees.values())

    # 4. Optional R-LAW-05 (unique-November) fan-out check:
    # flags headwords participating in >1 law (fan-out > 1 on law hub).
    r_law_05_violations = tuple(sorted(t for t, deg in law_degrees.items() if deg > 1))

    return StaticAuditReport(
        dictionary_id=dictionary_id,
        dictionary_name=dictionary_name,
        entry_count=len(hyperedges),
        headword_count=len(headwords),
        hyperedges=tuple(hyperedges),
        law_houses=tuple(houses),
        law_degrees={k: v for k, v in sorted(law_degrees.items()) if v > 0},
        ramsey_excess=ramsey_excess,
        is_law_forest=is_forest,
        r_law_05_fanout_violations=r_law_05_violations,
        record_issues=tuple(record_issues),
        mode_warnings=tuple(mode_warnings),
    )


def _is_bipartite_law_forest(active_terms: Sequence[str], houses: Sequence[LawHouse]) -> bool:
    if not houses:
        return True
    adj: dict[str, list[str]] = {}
    for idx, house in enumerate(houses):
        lid = f"__law_{idx}"
        adj.setdefault(lid, [])
        for t in house.nodes:
            adj.setdefault(t, []).append(lid)
            adj[lid].append(t)

    visited: set[str] = set()
    for start in adj:
        if start in visited:
            continue
        stack: list[tuple[str, Optional[str]]] = [(start, None)]
        while stack:
            u, parent = stack.pop()
            if u in visited:
                return False
            visited.add(u)
            for v in adj[u]:
                if v == parent:
                    continue
                if v in visited:
                    return False
                stack.append((v, u))
    return True


# ---------------------------------------------------------------------------
# Public Entry Points: CompiledDictionary & Legacy VDfirst / VD-Newton Adapter
# ---------------------------------------------------------------------------

def audit_compiled_dictionary(
    source_or_compiled: Union[str, CompiledDictionary],
    *,
    name: str = "unnamed",
) -> StaticAuditReport:
    """Run Layer 0 static audit on a Prototype v2 ``CompiledDictionary`` (or ``.vd`` source)."""
    compiled = (
        compile_dictionary(source_or_compiled, name=name)
        if isinstance(source_or_compiled, str)
        else source_or_compiled
    )
    known = frozenset(compiled.entries_by_stem.keys())

    hyperedges: list[HyperEdge] = []
    produced_ctors: set[str] = set()
    mode_warnings: list[ModeWarning] = []

    for idx in sorted(compiled.entries_by_index):
        entry = compiled.entries_by_index[idx]
        refs: set[str] = set()
        _collect_ir_refs(entry.ir_body, known, refs)
        refs.discard(entry.stem)
        hyperedges.append(
            HyperEdge(
                entry_id=entry.entry_id,
                headword=entry.stem,
                label=entry.label,
                role=entry.role,
                targets=frozenset(refs),
            )
        )
        _collect_make_record_ctors(entry.ir_body, produced_ctors)
        mode_warnings.extend(_detect_ir_mode_warnings(entry))

    # Record & interface completeness checks
    record_issues: list[RecordAuditIssue] = []
    for rname, decl in compiled.records.items():
        all_fields = set(compiled.all_fields_of(rname))
        for ef in decl.entails:
            if ef not in all_fields:
                record_issues.append(
                    RecordAuditIssue(
                        record_name=rname,
                        severity="error",
                        message=f"Entailed field {ef!r} is not declared on {rname} or its base chain",
                    )
                )
        if rname not in produced_ctors:
            # Check if a child extends it and is produced (auto-builds base)
            extended_by_produced = any(
                child_decl.extends == rname and child_name in produced_ctors
                for child_name, child_decl in compiled.records.items()
            )
            if not extended_by_produced:
                record_issues.append(
                    RecordAuditIssue(
                        record_name=rname,
                        severity="warning",
                        message=f"Record {rname!r} has no admission/MakeRecord producer entry",
                    )
                )

    return _analyze_hypergraph(
        dictionary_id=compiled.dictionary_id,
        dictionary_name=compiled.name,
        headwords=tuple(compiled.entries_by_stem.keys()),
        hyperedges=hyperedges,
        record_issues=record_issues,
        mode_warnings=mode_warnings,
    )


def _normalize_legacy_stem(raw_hw: str) -> str:
    """Normalize schema-5 parameterized legacy headwords like ``contribution_n`` -> ``contribution``."""
    return raw_hw.split("_", 1)[0].strip()


def audit_legacy_entries(
    entries: Sequence[tuple[str, str]],
    *,
    name: str = "legacy-vd",
) -> StaticAuditReport:
    """Layer 0 static audit directly over ``VDfirst`` / ``VD-Newton`` ``(headword, definition)`` lists."""
    norm_entries: list[tuple[str, str, str]] = [
        (f"E{i}", _normalize_legacy_stem(hw), body)
        for i, (hw, body) in enumerate(entries, 1)
    ]
    headwords = tuple(dict.fromkeys(stem for _, stem, _ in norm_entries))
    sorted_stems = sorted(headwords, key=len, reverse=True)

    canonical = "\n".join(f"{eid}:{hw}:={body}" for eid, hw, body in norm_entries)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    dict_id = f"{name}@{digest[:12]}"

    hyperedges: list[HyperEdge] = []
    mode_warnings: list[ModeWarning] = []

    for eid, hw, body in norm_entries:
        lower_body = body.lower()
        refs: set[str] = set()
        for stem in sorted_stems:
            if stem == hw:
                continue
            # Match stem as whole hyphenated word, allowing _0 / _n schema-5 suffix or |s plural
            pattern = r"(?<![A-Za-z0-9-])" + re.escape(stem.lower()) + r"(?:_[A-Za-z0-9]+|\|[A-Za-z]+)?(?![A-Za-z0-9-])"
            if re.search(pattern, lower_body):
                refs.add(stem)

        hyperedges.append(
            HyperEdge(
                entry_id=eid,
                headword=hw,
                label="legacy",
                role="entry",
                targets=frozenset(refs),
            )
        )

        # Detect E10-style relational / estimator / 0/0 prose entries
        if "mass_estimator" in lower_body or ("two zero vectors" in lower_body and "admit every positive" in lower_body):
            mode_warnings.append(
                ModeWarning(
                    entry_id=eid,
                    headword=hw,
                    mode="relational",
                    reason="Relational/estimator entry (0/0 admits m > 0; measured case invokes mass_estimator -> DerivedStore only)",
                )
            )
        elif "divided by" in lower_body:
            mode_warnings.append(
                ModeWarning(
                    entry_id=eid,
                    headword=hw,
                    mode="partial",
                    reason="Division in definition requires nonzero denominator",
                )
            )

    return _analyze_hypergraph(
        dictionary_id=dict_id,
        dictionary_name=name,
        headwords=headwords,
        hyperedges=hyperedges,
        mode_warnings=mode_warnings,
    )
