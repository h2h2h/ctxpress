"""Block data model — atoms, segments, compact groups, raw request refs.

Atom: rule-generated, content-hash identified, the canonical reference unit
for recipes.  Segment: derived UI view over atoms.  CompactGroup: deterministic
fallback segment source used when LLM segments are unavailable or stale.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import NewType

from ctxpress.recipe.model import AtomId, Depth, Level

SegmentId = NewType("SegmentId", str)


class AtomKind(StrEnum):
    SYSTEM_PROMPT = "SYSTEM_PROMPT"
    TOOLS_DEF = "TOOLS_DEF"
    USER_MSG = "USER_MSG"
    ASSISTANT_MSG = "ASSISTANT_MSG"
    TOOL_USE_CLUSTER = "TOOL_USE_CLUSTER"
    FILE_READ_CLUSTER = "FILE_READ_CLUSTER"
    GREP_CLUSTER = "GREP_CLUSTER"
    OTHER = "OTHER"


@dataclass(frozen=True)
class RawRequestRef:
    request_id: str
    json_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class Atom:
    atom_id: AtomId
    content_hash: str
    request_id: str
    conversation_id: str | None
    session_id: str
    position: int
    raw_ref: RawRequestRef
    json_paths: tuple[str, ...] = ()
    kind: AtomKind = AtomKind.OTHER
    tokens: int = 0
    available_levels: frozenset[Level] = frozenset(
        {Level.L0_METADATA, Level.L1_PREVIEW, Level.L3_FULL, Level.L4_STUB}
    )
    summary_l1: str = ""
    protected: bool = False


@dataclass(frozen=True)
class CompactGroup:
    group_id: str
    kind: AtomKind
    position: int
    atom_ids: tuple[AtomId, ...] = ()
    tokens: int = 0
    summary_l1: str = ""
    protected: bool = False


@dataclass(frozen=True)
class Segment:
    segment_id: SegmentId
    session_id: str
    label: str
    position: int
    atom_ids: tuple[AtomId, ...] = ()
    generated_at: float = 0.0
    provider: str = "fallback"
    model: str = "compact-v1"
    manual_locked: bool = False
    status: str = "committed"
    boundary_confidence: float = 1.0
    thread_id: str | None = None
    start_unit_id: str = ""
    end_unit_id: str = ""
    tokens: int = 0
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ContextBlock:
    block_id: str
    block_type: str
    atom_ids: tuple[AtomId, ...]
    source_refs: tuple[str, ...]
    source_spans: tuple[str, ...] = ()
    content_hash: str = ""
    created_from: str = "rule"
    provenance: dict[str, object] = field(default_factory=dict)
    raw_state: str = "available"

    def as_dict(self) -> dict:
        return {
            "block_id": self.block_id,
            "block_type": self.block_type,
            "atom_ids": [str(atom_id) for atom_id in self.atom_ids],
            "source_refs": list(self.source_refs),
            "source_spans": list(self.source_spans),
            "content_hash": self.content_hash,
            "created_from": self.created_from,
            "provenance": dict(self.provenance),
            "raw_state": self.raw_state,
        }


@dataclass(frozen=True)
class BlockDescriptor:
    block_id: str
    title: str
    gist: str
    kind: str
    position: int
    token_cost_by_depth: dict[str, int]
    available_depths: tuple[Depth, ...]
    summary_status: str
    confidence: float | None
    protected: bool
    cache_risk: str
    selected_depth: Depth
    rationale: str
    provenance: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "block_id": self.block_id,
            "title": self.title,
            "gist": self.gist,
            "kind": self.kind,
            "position": self.position,
            "token_cost_by_depth": dict(self.token_cost_by_depth),
            "available_depths": [depth.value for depth in self.available_depths],
            "summary_status": self.summary_status,
            "confidence": self.confidence,
            "protected": self.protected,
            "cache_risk": self.cache_risk,
            "selected_depth": self.selected_depth.value,
            "rationale": self.rationale,
            "provenance": dict(self.provenance),
        }
