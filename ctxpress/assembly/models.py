"""Assembly-domain models for the new MemoryEvent pipeline."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Literal

JsonDict = dict[str, object]

CardKind = Literal[
    "event",
    "turn",
    "segment",
    "fact",
    "tool_cluster",
    "tool_evidence",
    "source_span",
    "atom",
]
CardDepth = Literal["full", "summary", "preview", "metadata", "stub", "omit"]
Placement = Literal["original", "manifest", "prepend", "appendix", "omit"]


@dataclass(frozen=True)
class ProjectedCard:
    card_id: str
    card_kind: CardKind
    origin_event_id: str
    title: str
    preview_text: str
    full_text_ref: str | None = None
    source_refs: tuple[str, ...] = ()
    backing_turn_ids: tuple[str, ...] = ()
    backing_atom_ids: tuple[str, ...] = ()
    available_depths: tuple[CardDepth, ...] = ()
    token_cost_by_depth: dict[str, int] = field(default_factory=dict)
    retrieval_score: float = 0.0
    score_breakdown: JsonDict = field(default_factory=dict)
    provenance: JsonDict = field(default_factory=dict)
    state: str = "available"

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["source_refs"] = list(self.source_refs)
        data["backing_turn_ids"] = list(self.backing_turn_ids)
        data["backing_atom_ids"] = list(self.backing_atom_ids)
        data["available_depths"] = list(self.available_depths)
        data["token_cost_by_depth"] = dict(self.token_cost_by_depth)
        data["score_breakdown"] = dict(self.score_breakdown)
        data["provenance"] = dict(self.provenance)
        return data


@dataclass(frozen=True)
class AssemblyBudget:
    context_window: int = 0
    reserved_provider_tokens: int = 0
    reserved_current_user_tokens: int = 0
    reserved_recent_context_tokens: int = 0
    safety_margin_tokens: int = 0

    @property
    def available_tokens(self) -> int:
        return max(
            0,
            self.context_window
            - self.reserved_provider_tokens
            - self.reserved_current_user_tokens
            - self.reserved_recent_context_tokens
            - self.safety_margin_tokens,
        )

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["available_tokens"] = self.available_tokens
        return data


@dataclass(frozen=True)
class AssemblyItem:
    card_id: str
    card_kind: CardKind
    depth: CardDepth
    placement: Placement
    token_cost: int
    reason: str
    source_refs: tuple[str, ...] = ()
    origin_event_id: str | None = None

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["source_refs"] = list(self.source_refs)
        return data


@dataclass(frozen=True)
class AssemblyPlan:
    plan_id: str
    request_id: str
    mode: Literal["auto", "hitl"] = "auto"
    items: tuple[AssemblyItem, ...] = ()
    budget: AssemblyBudget = field(default_factory=AssemblyBudget)
    decision_trace: tuple[JsonDict, ...] = ()
    materialization_policy: JsonDict = field(default_factory=dict)

    def as_dict(self) -> JsonDict:
        return {
            "plan_id": self.plan_id,
            "request_id": self.request_id,
            "mode": self.mode,
            "items": [item.as_dict() for item in self.items],
            "budget": self.budget.as_dict(),
            "decision_trace": [dict(row) for row in self.decision_trace],
            "materialization_policy": dict(self.materialization_policy),
        }
