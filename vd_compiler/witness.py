"""Peripheral opaque WitnessRegistry (Option B -> frozen Option A W_final)
and strictly separated DerivedStore (E10 write-back guard).

Key invariants:
- Witness pages are opaque prose keyed by bare ObjID (never parsed by the VM).
- WitnessRegistry is strictly monotonic: allocate/append only, never overwrite
  or delete; calling ``freeze()`` locks ``W_final`` for Option-A replay.
- Derived results (such as E10 mass estimates) live ONLY in DerivedStore and
  raise ``DerivedWriteBackError`` if anything attempts to write them into
  WitnessRegistry as raw witness testimony.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Literal, Optional

from .record import EffectTag


class DerivedWriteBackError(TypeError):
    """Raised when derived output (e.g. an E10 mass estimate) is written into WitnessRegistry."""


class FrozenWitnessError(RuntimeError):
    """Raised when attempting to mutate a frozen WitnessRegistry (W_final)."""


@dataclass(frozen=True)
class WitnessPage:
    """One opaque peripheral prose sheet keyed by nominal ObjID."""

    obj_id: str
    chunks: tuple[str, ...]
    stipulated: bool = False

    @property
    def text(self) -> str:
        return "\n".join(self.chunks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "obj_id": self.obj_id,
            "chunks": list(self.chunks),
            "stipulated": self.stipulated,
        }


@dataclass(frozen=True)
class WitnessEvent:
    """One monotonic Option-B allocation/append event recorded before freezing."""

    seq: int
    op: Literal["allocate", "append"]
    obj_id: str
    text: str
    stipulated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "op": self.op,
            "obj_id": self.obj_id,
            "text": self.text,
            "stipulated": self.stipulated,
        }


@dataclass(frozen=True)
class DerivedBinding:
    """A derived value persisted outside WitnessRegistry with full trace lineage."""

    binding_id: str
    target: str
    value_display: str
    value_json: Any
    source_trace_id: str
    source_dictionary_id: str
    validity: str
    provenance_steps: tuple[str, ...] = ()
    effect: EffectTag = field(default_factory=lambda: EffectTag(kind="derived"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "binding_id": self.binding_id,
            "target": self.target,
            "value_display": self.value_display,
            "value": self.value_json,
            "source_trace_id": self.source_trace_id,
            "source_dictionary_id": self.source_dictionary_id,
            "validity": self.validity,
            "provenance_steps": list(self.provenance_steps),
            "effect": self.effect.to_dict(),
        }


@dataclass(frozen=True)
class FrozenWitnessState:
    """Immutable W_final snapshot audited by Option-A replay and Layer 2 HypothesisSet."""

    pages: dict[str, WitnessPage]
    events: tuple[WitnessEvent, ...]
    content_hash: str

    def is_stipulated(self, obj_id: str) -> bool:
        page = self.pages.get(obj_id)
        return page.stipulated if page is not None else False

    def get(self, obj_id: str) -> Optional[WitnessPage]:
        return self.pages.get(obj_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "content_hash": self.content_hash,
            "pages": {k: self.pages[k].to_dict() for k in sorted(self.pages)},
            "events": [e.to_dict() for e in self.events],
        }


def _reject_derived_payload(payload: Any, *, source_effect: Optional[EffectTag] = None) -> None:
    """Hard runtime guard forbidding derived values from entering WitnessRegistry."""
    if isinstance(payload, DerivedBinding):
        raise DerivedWriteBackError(
            f"Cannot write DerivedBinding {payload.binding_id!r} ({payload.target}) "
            f"into WitnessRegistry; derived values belong exclusively in DerivedStore."
        )
    if source_effect is not None and source_effect.kind == "derived":
        raise DerivedWriteBackError(
            f"Cannot write value with EffectTag(kind='derived') into WitnessRegistry "
            f"({source_effect.detail}); keep derived persistence in DerivedStore."
        )
    if isinstance(payload, dict) and payload.get("effect", {}).get("kind") == "derived":
        raise DerivedWriteBackError(
            "Cannot write serialized derived payload into WitnessRegistry."
        )


class WitnessRegistry:
    """Mutable Option-B peripheral witness sheet registry that freezes into Option-A W_final."""

    def __init__(self) -> None:
        self._pages: dict[str, WitnessPage] = {}
        self._events: list[WitnessEvent] = []
        self._frozen: bool = False
        self._touched: list[str] = []

    @property
    def is_frozen(self) -> bool:
        return self._frozen

    def __contains__(self, obj_id: str) -> bool:
        return obj_id in self._pages

    def sheet_ids(self) -> tuple[str, ...]:
        return tuple(self._pages.keys())

    def touched_sheets(self) -> tuple[str, ...]:
        return tuple(self._touched)

    def allocate(
        self,
        obj_id: str,
        text: Any,
        *,
        stipulated: bool = False,
        source_effect: Optional[EffectTag] = None,
    ) -> WitnessPage:
        """Allocate a brand-new opaque witness sheet for ``obj_id`` (monotonic Option B)."""
        if self._frozen:
            raise FrozenWitnessError(f"WitnessRegistry is frozen; cannot allocate {obj_id!r}")
        _reject_derived_payload(text, source_effect=source_effect)
        if not isinstance(text, str):
            raise TypeError(f"Witness page content must be opaque prose str, got {type(text).__name__}")
        if obj_id in self._pages:
            raise ValueError(
                f"Witness sheet {obj_id!r} already allocated (monotonic registry forbids overwrite; "
                f"use append() to add new facts)."
            )
        page = WitnessPage(obj_id=obj_id, chunks=(text,), stipulated=stipulated)
        self._pages[obj_id] = page
        self._events.append(
            WitnessEvent(
                seq=len(self._events),
                op="allocate",
                obj_id=obj_id,
                text=text,
                stipulated=stipulated,
            )
        )
        return page

    def append(
        self,
        obj_id: str,
        text: Any,
        *,
        source_effect: Optional[EffectTag] = None,
    ) -> WitnessPage:
        """Monotonically append additional prose to an existing opaque witness sheet."""
        if self._frozen:
            raise FrozenWitnessError(f"WitnessRegistry is frozen; cannot append to {obj_id!r}")
        _reject_derived_payload(text, source_effect=source_effect)
        if not isinstance(text, str):
            raise TypeError(f"Witness append content must be opaque prose str, got {type(text).__name__}")
        if obj_id not in self._pages:
            raise KeyError(f"Cannot append to unallocated witness sheet {obj_id!r}")
        old = self._pages[obj_id]
        updated = WitnessPage(
            obj_id=old.obj_id,
            chunks=(*old.chunks, text),
            stipulated=old.stipulated,
        )
        self._pages[obj_id] = updated
        self._events.append(
            WitnessEvent(
                seq=len(self._events),
                op="append",
                obj_id=obj_id,
                text=text,
                stipulated=old.stipulated,
            )
        )
        return updated

    def read(self, obj_id: str) -> Optional[WitnessPage]:
        """Read an opaque witness page by bare ObjID and record the touch."""
        page = self._pages.get(obj_id)
        if page is not None and obj_id not in self._touched:
            self._touched.append(obj_id)
        return page

    def freeze(self) -> FrozenWitnessState:
        """Lock this registry and return immutable ``W_final`` with SHA-256 digest."""
        self._frozen = True
        canonical = json.dumps(
            {
                "pages": {k: self._pages[k].to_dict() for k in sorted(self._pages)},
                "events": [e.to_dict() for e in self._events],
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return FrozenWitnessState(
            pages=dict(self._pages),
            events=tuple(self._events),
            content_hash=digest,
        )


class DerivedStore:
    """Strictly separate store for cross-trace derived results (e.g. E10 mass estimates).

    Entries here ALWAYS carry ``EffectTag(kind="derived")`` when consumed and can
    never be written back into ``WitnessRegistry``.
    """

    def __init__(self) -> None:
        self._bindings: dict[str, DerivedBinding] = {}

    def store(
        self,
        *,
        binding_id: str,
        target: str,
        value_display: str,
        value_json: Any,
        source_trace_id: str,
        source_dictionary_id: str,
        validity: str,
        provenance_steps: tuple[str, ...] = (),
    ) -> DerivedBinding:
        if binding_id in self._bindings:
            raise ValueError(f"Derived binding {binding_id!r} already exists (append-only store)")
        eff = EffectTag(
            kind="derived",
            detail=f"{binding_id}@{source_trace_id} ({validity})",
        )
        binding = DerivedBinding(
            binding_id=binding_id,
            target=target,
            value_display=value_display,
            value_json=value_json,
            source_trace_id=source_trace_id,
            source_dictionary_id=source_dictionary_id,
            validity=validity,
            provenance_steps=provenance_steps,
            effect=eff,
        )
        self._bindings[binding_id] = binding
        return binding

    def get(self, binding_id: str) -> Optional[DerivedBinding]:
        return self._bindings.get(binding_id)

    def find_by_target(self, target: str) -> tuple[DerivedBinding, ...]:
        return tuple(b for b in self._bindings.values() if b.target == target)

    def all_bindings(self) -> tuple[DerivedBinding, ...]:
        return tuple(self._bindings.values())

    def to_dict(self) -> dict[str, Any]:
        return {bid: b.to_dict() for bid, b in self._bindings.items()}
