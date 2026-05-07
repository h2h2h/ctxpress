"""Block data model — atoms, atom kinds, compact groups, raw request refs.

Atom: rule-generated, content-hash identified, the canonical reference unit
for recipes.  CompactGroup: visual-only folding of consecutive same-kind atoms
for UI readability (Phase 2 stand-in for Phase 3 LLM segments).

No Segment model in M1 — Phase 2 uses CompactGroup, not true LLM segments.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ctxpress.recipe.model import AtomId, Level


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
