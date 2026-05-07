"""Recipe data model — the core abstraction for context assembly.

A Recipe is a declarative "what should go into this request" specification.
Both auto mode and HITL mode produce Recipes; the only difference is *who*
decides the block_levels mapping.

Key invariant: ``block_levels`` keys are always ``AtomId``, never segment IDs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Literal, NewType

AtomId = NewType("AtomId", str)


class Level(IntEnum):
    L0_METADATA = 0
    L1_PREVIEW = 1
    L2_SUMMARY = 2
    L3_FULL = 3
    L4_STUB = 4


@dataclass(frozen=True)
class RecipeMetadata:
    source: Literal["transparent", "auto", "hitl_user", "hitl_fallback", "dry_run"]
    proposed_at: float
    finalized_at: float | None
    estimated_tokens_in: int
    estimated_tokens_saved: int
    apply_status: Literal["not_applied", "applied", "fallback_transparent"]


@dataclass(frozen=True)
class RecipeOp:
    op: Literal["SET_LEVEL", "REORDER", "DROP"]
    atom_id: AtomId
    args: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Recipe:
    recipe_id: str
    request_id: str
    conversation_id: str | None
    session_id: str
    base_request_id: str
    block_levels: dict[AtomId, Level]
    metadata: RecipeMetadata
    pinned_atoms: set[AtomId] = field(default_factory=set)
    operations: list[RecipeOp] = field(default_factory=list)
