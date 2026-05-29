"""Domain models for the MemoryEvent pipeline.

These models are intentionally passive. Phase 1 introduces the persistence
contract without changing request-path behavior.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Literal

JsonDict = dict[str, object]

MemoryEventStatus = Literal["open", "closed", "provisional", "superseded"]
MemoryEventLifecycle = Literal["active", "archived", "deleted"]
BoundaryCandidateState = Literal["candidate", "accepted", "rejected", "superseded"]
SummaryStatus = Literal["pending", "ready", "fallback", "stale", "failed"]
MemoryEventRelationType = Literal[
    "same_topic_continuation",
    "background_context",
    "fact_refinement",
    "preference_update",
    "fact_correction",
    "conflict",
    "duplicate",
    "unrelated",
]
MemoryEventRelationStatus = Literal["candidate", "verified", "rejected", "requires_review"]
FactRevisionOperation = Literal[
    "confirm",
    "refine",
    "supersede",
    "contradict",
    "deprecate",
    "derive",
]
FactRevisionStatus = Literal["active", "requires_review", "rejected"]


@dataclass(frozen=True)
class EmbeddingRecord:
    embedding_ref: str
    provider: str
    model: str
    dims: int
    vector: tuple[float, ...] = ()
    text_hash: str = ""
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["vector"] = list(self.vector)
        return data


@dataclass(frozen=True)
class CanonicalTurn:
    turn_id: str
    session_id: str
    turn_index: int
    timestamp: float
    request_id: str = ""
    conversation_id: str | None = None
    response_id: str | None = None
    user_text: str = ""
    assistant_text: str = ""
    tool_outline: str = ""
    source_refs: tuple[str, ...] = ()
    content_hash: str = ""
    metadata: JsonDict = field(default_factory=dict)
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["source_refs"] = list(self.source_refs)
        data["metadata"] = dict(self.metadata)
        return data


@dataclass(frozen=True)
class TurnTopicSignal:
    signal_id: str
    turn_id: str
    topic: str
    keywords: tuple[str, ...] = ()
    topic_text: str = ""
    embedding_ref: str | None = None
    extractor_model: str = ""
    prompt_version: str = ""
    content_hash: str = ""
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["keywords"] = list(self.keywords)
        return data


@dataclass(frozen=True)
class BoundaryCandidate:
    candidate_id: str
    session_id: str
    left_turn_id: str
    right_turn_id: str
    mi_score: float
    quantile_threshold: float
    candidate_reason: str = "low_topic_coherence"
    state: BoundaryCandidateState = "candidate"
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class BoundaryDecision:
    decision_id: str
    candidate_id: str
    high_label: str
    high_prob: float
    low_label: str
    low_prob: float
    boundary_probability: float
    accepted: bool
    model: str = ""
    prompt_version: str = ""
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class MemoryEvent:
    event_id: str
    session_id: str
    conversation_id: str | None
    event_index: int
    start_turn_id: str
    end_turn_id: str
    start_ts: float = 0.0
    end_ts: float = 0.0
    status: MemoryEventStatus = "open"
    lifecycle_state: MemoryEventLifecycle = "active"
    summary_id: str | None = None
    boundary_anchor_id: str | None = None
    raw_context_ref_id: str | None = None
    created_at: float = 0.0
    updated_at: float = 0.0

    def as_dict(self) -> JsonDict:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class BoundaryAnchor:
    boundary_anchor_id: str
    from_event_id: str | None
    to_event_id: str
    text: str
    embedding_ref: str | None = None
    boundary_turn_ids: tuple[str, ...] = ()
    model: str = ""
    prompt_version: str = ""
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["boundary_turn_ids"] = list(self.boundary_turn_ids)
        return data


@dataclass(frozen=True)
class EventSummary:
    summary_id: str
    event_id: str
    text: str
    keywords: tuple[str, ...] = ()
    embedding_ref: str | None = None
    summary_status: SummaryStatus = "ready"
    model: str = ""
    prompt_version: str = ""
    content_hash: str = ""
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["keywords"] = list(self.keywords)
        return data


@dataclass(frozen=True)
class EventRetrievalIndex:
    event_id: str
    summary_id: str
    content_hash: str
    source_fact_ids: tuple[str, ...] = ()
    retrieval_text_hash: str = ""
    embedding_ref: str | None = None
    created_at: float = 0.0
    updated_at: float = 0.0

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["source_fact_ids"] = list(self.source_fact_ids)
        return data


@dataclass(frozen=True)
class RawEventContextRef:
    raw_context_ref_id: str
    event_id: str
    canonical_turn_ids: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()
    atom_ids: tuple[str, ...] = ()
    payload_refs: tuple[str, ...] = ()
    created_at: float = 0.0

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["canonical_turn_ids"] = list(self.canonical_turn_ids)
        data["source_refs"] = list(self.source_refs)
        data["atom_ids"] = list(self.atom_ids)
        data["payload_refs"] = list(self.payload_refs)
        return data


@dataclass(frozen=True)
class MemoryEventRelation:
    relation_id: str
    source_event_id: str
    target_event_id: str
    session_id: str
    conversation_id: str | None = None
    relation_type: MemoryEventRelationType = "same_topic_continuation"
    direction: str = "newer_updates_prior"
    relation_score: float = 0.0
    summary_similarity: float = 0.0
    tag_overlap_score: float = 0.0
    structured_overlap_score: float = 0.0
    confidence: float = 0.0
    status: MemoryEventRelationStatus = "candidate"
    rationale: str = ""
    model: str = ""
    prompt_version: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def as_dict(self) -> JsonDict:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class FactRevision:
    revision_id: str
    relation_id: str
    old_fact_id: str | None
    new_fact_id: str | None
    operation: FactRevisionOperation
    confidence: float = 0.0
    status: FactRevisionStatus = "active"
    rationale: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def as_dict(self) -> JsonDict:
        return dataclasses.asdict(self)
