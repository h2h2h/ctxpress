"""DTOs for MemoryEvent retrieval.

Retrieval returns candidates and trace data. It does not decide physical depth
or materialize provider payloads.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

JsonDict = dict[str, object]


@dataclass(frozen=True)
class AnchorHit:
    boundary_anchor_id: str
    from_event_id: str | None
    to_event_id: str
    score_boundary: float

    def as_dict(self) -> JsonDict:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class RetrievedMemoryEvent:
    event_id: str
    rank: int
    event_score: float
    score_boundary: float
    score_summary: float
    generating_anchor_ids: tuple[str, ...] = ()
    expansion_distance: int = 0
    retrieval_origin: str = "direct"
    relation_id: str | None = None
    related_from_event_id: str | None = None
    relation_type: str | None = None
    relation_confidence: float = 0.0
    retrieval_index_used: bool = False
    retrieval_text_hash: str = ""
    source_fact_count: int = 0
    candidate_origin: str = "anchor_window"

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["generating_anchor_ids"] = list(self.generating_anchor_ids)
        return data


@dataclass(frozen=True)
class RelationExpansionHit:
    relation_id: str
    seed_event_id: str
    related_event_id: str
    relation_type: str
    relation_confidence: float
    propagated_score: float

    def as_dict(self) -> JsonDict:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class FactResolutionHit:
    revision_id: str
    relation_id: str
    old_fact_id: str | None
    new_fact_id: str | None
    operation: str
    status: str
    confidence: float

    def as_dict(self) -> JsonDict:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class RetrievedCanonicalTurn:
    turn_id: str
    event_id: str
    rank: int
    turn_score: float
    parent_event_score: float
    semantic_score: float
    lexical_score: float
    evidence_score: float
    score_breakdown: JsonDict = field(default_factory=dict)

    def as_dict(self) -> JsonDict:
        data = dataclasses.asdict(self)
        data["score_breakdown"] = dict(self.score_breakdown)
        return data


@dataclass(frozen=True)
class RetrievalTrace:
    query_text_hash: str
    query_embedding_model: str
    anchor_top_k: int
    expansion_window: int
    fusion_alpha: float
    anchor_hits: tuple[AnchorHit, ...] = ()
    event_scores: tuple[RetrievedMemoryEvent, ...] = ()
    turn_scores: tuple[RetrievedCanonicalTurn, ...] = ()
    relation_expansions: tuple[RelationExpansionHit, ...] = ()
    fact_resolutions: tuple[FactResolutionHit, ...] = ()
    fallback_reason: str | None = None

    def as_dict(self) -> JsonDict:
        return {
            "query_text_hash": self.query_text_hash,
            "query_embedding_model": self.query_embedding_model,
            "anchor_top_k": self.anchor_top_k,
            "expansion_window": self.expansion_window,
            "fusion_alpha": self.fusion_alpha,
            "anchor_hits": [hit.as_dict() for hit in self.anchor_hits],
            "event_scores": [event.as_dict() for event in self.event_scores],
            "turn_scores": [turn.as_dict() for turn in self.turn_scores],
            "relation_expansions": [hit.as_dict() for hit in self.relation_expansions],
            "fact_resolutions": [hit.as_dict() for hit in self.fact_resolutions],
            "fallback_reason": self.fallback_reason,
        }


@dataclass(frozen=True)
class CandidateSet:
    request_id: str
    query_text_hash: str
    query_embedding_model: str
    retrieved_events: tuple[RetrievedMemoryEvent, ...] = ()
    retrieved_turns: tuple[RetrievedCanonicalTurn, ...] = ()
    candidate_cards: tuple[JsonDict, ...] = ()
    retrieval_trace: RetrievalTrace | None = None
    metadata: JsonDict = field(default_factory=dict)

    def as_dict(self) -> JsonDict:
        return {
            "request_id": self.request_id,
            "query_text_hash": self.query_text_hash,
            "query_embedding_model": self.query_embedding_model,
            "retrieved_events": [event.as_dict() for event in self.retrieved_events],
            "retrieved_turns": [turn.as_dict() for turn in self.retrieved_turns],
            "candidate_cards": [dict(card) for card in self.candidate_cards],
            "retrieval_trace": self.retrieval_trace.as_dict()
            if self.retrieval_trace is not None
            else None,
            "metadata": dict(self.metadata),
        }
