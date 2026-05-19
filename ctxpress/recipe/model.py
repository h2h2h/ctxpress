"""Recipe data model — the core abstraction for context assembly.

A Recipe is a declarative "what should go into this request" specification.
Both auto mode and HITL mode produce Recipes; the only difference is *who*
decides the block_levels mapping.

Key invariant: ``block_levels`` keys are always ``AtomId``, never segment IDs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import Literal, NewType

AtomId = NewType("AtomId", str)


class Level(IntEnum):
    L0_METADATA = 0
    L1_PREVIEW = 1
    L2_SUMMARY = 2
    L3_FULL = 3
    L4_STUB = 4


class Depth(StrEnum):
    METADATA = "metadata"
    PREVIEW = "preview"
    SUMMARY = "summary"
    FULL = "full"
    STUB = "stub"
    OMIT = "omit"


def level_to_depth(level: Level) -> Depth:
    return {
        Level.L0_METADATA: Depth.METADATA,
        Level.L1_PREVIEW: Depth.PREVIEW,
        Level.L2_SUMMARY: Depth.SUMMARY,
        Level.L3_FULL: Depth.FULL,
        Level.L4_STUB: Depth.STUB,
    }[level]


def depth_to_level(depth: Depth | str) -> Level:
    depth = Depth(depth)
    if depth == Depth.OMIT:
        raise ValueError("omit has no legacy Recipe level")
    return {
        Depth.METADATA: Level.L0_METADATA,
        Depth.PREVIEW: Level.L1_PREVIEW,
        Depth.SUMMARY: Level.L2_SUMMARY,
        Depth.FULL: Level.L3_FULL,
        Depth.STUB: Level.L4_STUB,
    }[depth]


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
    omitted_atoms: set[AtomId] = field(default_factory=set)
    operations: list[RecipeOp] = field(default_factory=list)
    materialized_payload: dict | None = None


@dataclass(frozen=True)
class AssemblyBudget:
    context_window: int = 0
    target_tokens: int = 0
    protected_budget: int = 0
    recent_budget: int = 0
    active_topic_budget: int = 0
    long_term_budget: int = 0
    manifest_budget: int = 0


@dataclass(frozen=True)
class CachePolicy:
    strategy: str = "cache_safe_until_hard_threshold"
    frontier_position: int | None = None
    max_invalidated_cached_tokens: int = 0


@dataclass(frozen=True)
class AssemblyItem:
    item_id: str
    block_id: str
    resolved_atom_ids: tuple[AtomId, ...]
    source_refs: tuple[str, ...] = ()
    depth: Depth = Depth.FULL
    placement: Literal["original", "prepend", "appendix", "manifest", "omit"] = "original"
    pinned: bool = False
    protected: bool = False
    token_estimate: int = 0
    cache_risk: Literal["safe", "breaking", "unknown"] = "unknown"
    rationale: str = ""
    fallback_depth: Depth = Depth.PREVIEW


@dataclass(frozen=True)
class RecipeCompat:
    block_levels: dict[AtomId, Level] = field(default_factory=dict)
    pinned_atoms: set[AtomId] = field(default_factory=set)
    omitted_atom_ids: tuple[AtomId, ...] = ()

    @classmethod
    def from_items(cls, items: tuple[AssemblyItem, ...]) -> RecipeCompat:
        levels: dict[AtomId, Level] = {}
        pinned: set[AtomId] = set()
        omitted: list[AtomId] = []
        for item in items:
            for atom_id in item.resolved_atom_ids:
                if item.pinned:
                    pinned.add(atom_id)
                if item.depth == Depth.OMIT:
                    omitted.append(atom_id)
                else:
                    levels[atom_id] = depth_to_level(item.depth)
        return cls(block_levels=levels, pinned_atoms=pinned, omitted_atom_ids=tuple(omitted))

    def as_wire(self) -> dict:
        return {
            "block_levels": {
                str(atom_id): level.name for atom_id, level in self.block_levels.items()
            },
            "pinned_atoms": [str(atom_id) for atom_id in sorted(self.pinned_atoms)],
            "omitted_atom_ids": [str(atom_id) for atom_id in self.omitted_atom_ids],
        }


@dataclass(frozen=True)
class AssemblyPlan:
    plan_id: str
    request_id: str
    base_request_id: str
    session_id: str
    conversation_id: str | None
    mode: Literal["cache_safe", "balanced", "freeform"] = "balanced"
    status: Literal["draft", "staged", "approved", "applied", "fallback"] = "draft"
    generated_by: Literal["auto", "hitl_user", "hitl_fallback", "dry_run"] = "auto"
    budget: AssemblyBudget = field(default_factory=AssemblyBudget)
    cache_policy: CachePolicy = field(default_factory=CachePolicy)
    items: tuple[AssemblyItem, ...] = ()
    recipe_compat: RecipeCompat | None = None
    created_at: float = 0.0

    def __post_init__(self) -> None:
        if self.recipe_compat is None:
            object.__setattr__(self, "recipe_compat", RecipeCompat.from_items(self.items))

    def to_recipe(self, *, proposed_at: float | None = None) -> Recipe:
        compat = self.recipe_compat or RecipeCompat.from_items(self.items)
        source: Literal["transparent", "auto", "hitl_user", "hitl_fallback", "dry_run"]
        if self.generated_by == "hitl_user":
            source = "hitl_user"
        elif self.generated_by == "hitl_fallback":
            source = "hitl_fallback"
        elif self.generated_by == "dry_run":
            source = "dry_run"
        else:
            source = "auto"
        return Recipe(
            recipe_id=self.plan_id,
            request_id=self.request_id,
            conversation_id=self.conversation_id,
            session_id=self.session_id,
            base_request_id=self.base_request_id,
            block_levels=dict(compat.block_levels),
            metadata=RecipeMetadata(
                source=source,
                proposed_at=self.created_at if proposed_at is None else proposed_at,
                finalized_at=None,
                estimated_tokens_in=sum(item.token_estimate for item in self.items),
                estimated_tokens_saved=0,
                apply_status="not_applied",
            ),
            pinned_atoms=set(compat.pinned_atoms),
            omitted_atoms=set(compat.omitted_atom_ids),
            operations=[],
        )
