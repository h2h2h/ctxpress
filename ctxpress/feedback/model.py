"""RFC0006 feedback, semantic, saved recipe, and staged plan models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

JsonDict = dict[str, object]


@dataclass(frozen=True)
class FeedbackEvent:
    event_id: str
    event_type: Literal[
        "edit_summary",
        "confirm_candidate",
        "reject_candidate",
        "save_recipe",
        "stage_plan",
        "apply_staged_plan",
        "discard_staged_plan",
    ]
    request_id: str | None
    session_id: str | None
    conversation_id: str | None
    target_type: Literal["block", "candidate", "plan", "recipe"]
    target_id: str
    target_content_hash: str | None
    actor: Literal["human", "system"] = "human"
    source: Literal["tui", "web", "api"] = "tui"
    payload_before: JsonDict = field(default_factory=dict)
    payload_after: JsonDict = field(default_factory=dict)
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "target_content_hash": self.target_content_hash,
            "actor": self.actor,
            "source": self.source,
            "payload_before": dict(self.payload_before),
            "payload_after": dict(self.payload_after),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class SummaryArtifact:
    summary_id: str
    target_block_id: str
    resolved_atom_ids: tuple[str, ...]
    content_hash: str
    summary_text: str
    source: Literal["human", "llm", "rule"] = "human"
    trust_level: Literal["candidate", "human_verified", "generated"] = "human_verified"
    status: Literal["active", "stale", "superseded", "deleted"] = "active"
    freshness: Literal["fresh", "stale_content", "unknown"] = "fresh"
    created_by: str = "local_user"
    created_at: float = 0.0
    updated_at: float = 0.0
    source_refs: tuple[str, ...] = ()
    request_id: str | None = None
    session_id: str | None = None
    conversation_id: str | None = None

    def as_dict(self) -> JsonDict:
        return {
            "summary_id": self.summary_id,
            "target_block_id": self.target_block_id,
            "resolved_atom_ids": list(self.resolved_atom_ids),
            "content_hash": self.content_hash,
            "summary_text": self.summary_text,
            "source": self.source,
            "trust_level": self.trust_level,
            "status": self.status,
            "freshness": self.freshness,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "source_refs": list(self.source_refs),
            "request_id": self.request_id,
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
        }


@dataclass(frozen=True)
class SemanticCandidate:
    candidate_id: str
    kind: Literal["issue", "decision", "constraint", "fact", "recipe_hint"]
    text: str
    state: Literal["candidate", "confirmed", "rejected", "suppressed", "stale"]
    source: Literal["rule", "llm", "human"]
    confidence: float | None
    target_block_id: str | None
    resolved_atom_ids: tuple[str, ...]
    content_hash: str
    source_refs: tuple[str, ...]
    rationale: str
    created_at: float
    updated_at: float
    request_id: str | None = None
    session_id: str | None = None
    conversation_id: str | None = None
    suppression_key: str | None = None

    def as_dict(self) -> JsonDict:
        return {
            "candidate_id": self.candidate_id,
            "kind": self.kind,
            "text": self.text,
            "state": self.state,
            "source": self.source,
            "confidence": self.confidence,
            "target_block_id": self.target_block_id,
            "resolved_atom_ids": list(self.resolved_atom_ids),
            "content_hash": self.content_hash,
            "source_refs": list(self.source_refs),
            "rationale": self.rationale,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
            "suppression_key": self.suppression_key,
        }


@dataclass(frozen=True)
class SemanticBlock:
    block_id: str
    block_type: Literal["issue", "decision", "constraint", "fact", "recipe"]
    semantic_id: str
    candidate_id: str | None
    text: str
    trust_level: Literal["human_confirmed", "system_rule", "generated_candidate"]
    strength: Literal["note", "guideline", "requirement"]
    status: Literal["active", "stale", "archived"]
    resolved_atom_ids: tuple[str, ...] = ()
    content_hash: str | None = None
    source_refs: tuple[str, ...] = ()
    created_at: float = 0.0
    updated_at: float = 0.0
    request_id: str | None = None
    session_id: str | None = None
    conversation_id: str | None = None

    def as_dict(self) -> JsonDict:
        return {
            "block_id": self.block_id,
            "block_type": self.block_type,
            "semantic_id": self.semantic_id,
            "candidate_id": self.candidate_id,
            "text": self.text,
            "trust_level": self.trust_level,
            "strength": self.strength,
            "status": self.status,
            "resolved_atom_ids": list(self.resolved_atom_ids),
            "content_hash": self.content_hash,
            "source_refs": list(self.source_refs),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
        }


@dataclass(frozen=True)
class FactRecord:
    fact_id: str
    subject: str
    verb: str
    object: str
    what: str
    fact_type: Literal[
        "preference",
        "decision",
        "constraint",
        "project_state",
        "task_state",
        "memory",
    ]
    status: Literal["candidate", "active", "superseded", "conflict", "rejected"]
    source: Literal["llm", "human"]
    confidence: float | None
    importance: float | None
    source_segment_id: str | None
    source_turn_ids: tuple[str, ...]
    source_refs: tuple[str, ...]
    content_hash: str
    rationale: str = ""
    superseded_by: str | None = None
    created_at: float = 0.0
    updated_at: float = 0.0
    request_id: str | None = None
    session_id: str | None = None
    conversation_id: str | None = None

    def as_dict(self) -> JsonDict:
        return {
            "fact_id": self.fact_id,
            "subject": self.subject,
            "verb": self.verb,
            "object": self.object,
            "what": self.what,
            "fact_type": self.fact_type,
            "status": self.status,
            "source": self.source,
            "confidence": self.confidence,
            "importance": self.importance,
            "source_segment_id": self.source_segment_id,
            "source_turn_ids": list(self.source_turn_ids),
            "source_refs": list(self.source_refs),
            "content_hash": self.content_hash,
            "rationale": self.rationale,
            "superseded_by": self.superseded_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
        }


@dataclass(frozen=True)
class FactLink:
    link_id: str
    source_fact_id: str
    target_fact_id: str
    relation: Literal["same_as", "supersedes", "contradicts", "related_to"]
    rationale: str = ""
    confidence: float | None = None
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        return {
            "link_id": self.link_id,
            "source_fact_id": self.source_fact_id,
            "target_fact_id": self.target_fact_id,
            "relation": self.relation,
            "rationale": self.rationale,
            "confidence": self.confidence,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class SavedRecipe:
    saved_recipe_id: str
    name: str
    scope: Literal["conversation", "session", "workspace", "global"]
    status: Literal["active", "paused", "archived"]
    source_plan_id: str | None
    recipe_compat: JsonDict
    selectors: JsonDict = field(default_factory=dict)
    created_by: str = "local_user"
    created_at: float = 0.0
    updated_at: float = 0.0
    request_id: str | None = None
    session_id: str | None = None
    conversation_id: str | None = None
    auto_apply: bool = False

    def as_dict(self) -> JsonDict:
        return {
            "saved_recipe_id": self.saved_recipe_id,
            "name": self.name,
            "scope": self.scope,
            "status": self.status,
            "source_plan_id": self.source_plan_id,
            "recipe_compat": dict(self.recipe_compat),
            "selectors": dict(self.selectors),
            "created_by": self.created_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
            "auto_apply": self.auto_apply,
        }


@dataclass(frozen=True)
class CacheImpact:
    strategy: Literal["cache_safe", "balanced", "freeform"] = "balanced"
    risk: Literal["safe", "breaking", "unknown"] = "unknown"
    frontier_position: int | None = None
    invalidated_cached_tokens: int = 0
    estimated_extra_cost_usd: float | None = None
    crossing_blocks: tuple[str, ...] = ()
    requires_confirmation: bool = False
    confidence: Literal["high", "medium", "low", "unknown"] = "unknown"

    def as_dict(self) -> JsonDict:
        return {
            "strategy": self.strategy,
            "risk": self.risk,
            "frontier_position": self.frontier_position,
            "invalidated_cached_tokens": self.invalidated_cached_tokens,
            "estimated_extra_cost_usd": self.estimated_extra_cost_usd,
            "crossing_blocks": list(self.crossing_blocks),
            "requires_confirmation": self.requires_confirmation,
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class StagedPlan:
    staged_plan_id: str
    plan_id: str
    request_id: str | None
    base_request_id: str
    session_id: str
    conversation_id: str | None
    status: Literal["staged", "applied", "discarded", "expired", "invalid"]
    recipe_compat: JsonDict
    cache_impact: CacheImpact
    created_at: float
    expires_at: float | None = None

    def as_dict(self) -> JsonDict:
        return {
            "staged_plan_id": self.staged_plan_id,
            "plan_id": self.plan_id,
            "request_id": self.request_id,
            "base_request_id": self.base_request_id,
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
            "status": self.status,
            "recipe_compat": dict(self.recipe_compat),
            "cache_impact": self.cache_impact.as_dict(),
            "created_at": self.created_at,
            "expires_at": self.expires_at,
        }
