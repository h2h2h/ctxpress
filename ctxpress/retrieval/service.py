"""Coarse-to-fine MemoryEvent retrieval."""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from ctxpress.assembly.projection import CardProjectionService
from ctxpress.config import MemoryRelationConfig, MemoryRetrievalConfig
from ctxpress.memory.embeddings import (
    EmbeddingProvider,
    cosine_similarity,
    make_embedding_record,
    text_sha256,
)
from ctxpress.memory.models import (
    BoundaryAnchor,
    EmbeddingRecord,
    EventSummary,
    FactRevision,
    MemoryEvent,
    MemoryEventRelation,
)
from ctxpress.retrieval.models import (
    AnchorHit,
    CandidateSet,
    FactResolutionHit,
    RelationExpansionHit,
    RetrievalTrace,
    RetrievedMemoryEvent,
)


@dataclass(frozen=True)
class _CandidateScore:
    event: MemoryEvent
    score_context: float
    score_summary: float
    generating_anchor_ids: tuple[str, ...]
    expansion_distance: int


class MemoryRetrievalService:
    """Retrieve relevant MemoryEvents for the current canonical user message."""

    def __init__(
        self,
        *,
        store,
        embedding_provider: EmbeddingProvider,
        config: MemoryRetrievalConfig | None = None,
        relation_config: MemoryRelationConfig | None = None,
        clock=None,
    ) -> None:
        self.store = store
        self.embedding_provider = embedding_provider
        self.config = config or MemoryRetrievalConfig()
        self.relation_config = relation_config or MemoryRelationConfig()
        self.card_projector = CardProjectionService(store)
        self._clock = clock

    async def retrieve(
        self,
        *,
        request_id: str,
        session_id: str,
        query_text: str,
        conversation_id: str | None = None,
        protected_turn_ids: Sequence[str] = (),
    ) -> CandidateSet:
        if hasattr(self.store, "flush"):
            await asyncio.to_thread(self.store.flush)

        query_record = await self._embed_query(query_text)
        query_hash = query_record.text_hash
        all_events = tuple(
            self.store.list_memory_events(session_id) if hasattr(self.store, "list_memory_events") else (),
        )
        events = _eligible_events(
            all_events,
            conversation_id=conversation_id,
        )
        open_turn_seeds = _open_event_turn_seeds(
            self.store,
            _eligible_open_events(all_events, conversation_id=conversation_id),
            protected_turn_ids=set(str(turn_id) for turn_id in protected_turn_ids),
        )
        if not events and not open_turn_seeds:
            return self._empty_candidates(
                request_id=request_id,
                query_hash=query_hash,
                fallback_reason="memory_event_index_missing",
            )

        anchor_hits = self._scan_anchors(query_record.vector, events)
        if anchor_hits:
            scores = self._expand_and_rerank(query_record.vector, events, anchor_hits)
            fallback_reason = None
        elif not events and open_turn_seeds:
            scores = []
            fallback_reason = "closed_event_index_missing_open_turn_scan"
        else:
            scores = self._summary_scan(query_record.vector, events)
            fallback_reason = "anchor_index_missing_summary_scan" if scores else "retrieval_index_missing"

        direct_retrieved = self._rank_scores(scores)
        retrieved, relation_expansions = self._expand_related_events(
            direct_retrieved,
            events,
        )
        fact_resolutions = self._fact_resolution_trace(retrieved)
        retrieved_turns = ()
        if self.config.turn_rerank_enabled or open_turn_seeds:
            from ctxpress.retrieval.turn_rerank import rerank_turns

            retrieved_turns = await rerank_turns(
                store=self.store,
                embedding_provider=self.embedding_provider,
                config=self.config,
                query_text=query_text,
                query_vector=query_record.vector,
                retrieved_events=tuple(retrieved) if self.config.turn_rerank_enabled else (),
                additional_candidates=tuple(open_turn_seeds),
            )
        trace = RetrievalTrace(
            query_text_hash=query_hash,
            query_embedding_model=self.embedding_provider.model_key,
            anchor_top_k=self.config.anchor_top_k,
            expansion_window=self.config.expansion_window,
            fusion_alpha=self.config.fusion_alpha,
            anchor_hits=tuple(anchor_hits),
            event_scores=tuple(retrieved),
            turn_scores=tuple(retrieved_turns),
            relation_expansions=tuple(relation_expansions),
            fact_resolutions=tuple(fact_resolutions),
            fallback_reason=fallback_reason,
        )
        candidate_set = CandidateSet(
            request_id=request_id,
            query_text_hash=query_hash,
            query_embedding_model=self.embedding_provider.model_key,
            retrieved_events=tuple(retrieved),
            retrieved_turns=tuple(retrieved_turns),
            candidate_cards=(),
            retrieval_trace=trace,
            metadata={
                "source": "es_mem_coarse_to_fine",
                "session_id": session_id,
                "conversation_id": conversation_id,
                "turn_rerank_enabled": self.config.turn_rerank_enabled,
                "closed_event_retrieval": True,
                "relation_expansion_enabled": self.relation_config.enabled,
                "relation_expansion_count": len(relation_expansions),
                "fact_resolution_count": len(fact_resolutions),
                "open_event_turn_candidates": len(open_turn_seeds),
                "protected_turn_ids": list(str(turn_id) for turn_id in protected_turn_ids),
            },
        )
        return self.card_projector.project_candidate_set(candidate_set)

    async def _embed_query(self, query_text: str) -> EmbeddingRecord:
        vector = (await self.embedding_provider.embed([query_text]))[0]
        record = make_embedding_record(
            text=query_text,
            vector=vector,
            provider=self.embedding_provider.provider,
            model=self.embedding_provider.model,
        )
        if hasattr(self.store, "get_embedding_record"):
            existing = self.store.get_embedding_record(record.embedding_ref)
            if isinstance(existing, EmbeddingRecord):
                return existing
        if hasattr(self.store, "write_embedding_record"):
            self.store.write_embedding_record(record)
        return record

    def _scan_anchors(
        self,
        query_vector: Sequence[float],
        events: Sequence[MemoryEvent],
    ) -> list[AnchorHit]:
        hits: list[AnchorHit] = []
        for event in events:
            anchor = self._anchor_for_event(event)
            if anchor is None:
                continue
            vector = self._embedding_vector(anchor.embedding_ref)
            if not vector:
                continue
            hits.append(
                AnchorHit(
                    boundary_anchor_id=anchor.boundary_anchor_id,
                    from_event_id=anchor.from_event_id,
                    to_event_id=anchor.to_event_id,
                    score_boundary=_similarity(query_vector, vector),
                )
            )
        hits.sort(key=lambda hit: (-hit.score_boundary, hit.boundary_anchor_id))
        return hits[: self.config.anchor_top_k]

    def _expand_and_rerank(
        self,
        query_vector: Sequence[float],
        events: Sequence[MemoryEvent],
        anchor_hits: Sequence[AnchorHit],
    ) -> list[_CandidateScore]:
        event_by_id = {event.event_id: event for event in events}
        event_index_by_id = {event.event_id: event.event_index for event in events}
        active: dict[str, dict[str, object]] = {}
        for hit in anchor_hits:
            anchor_event = event_by_id.get(hit.to_event_id)
            if anchor_event is None:
                continue
            anchor_index = anchor_event.event_index
            for event in events:
                distance = abs(event.event_index - anchor_index)
                if distance > self.config.expansion_window:
                    continue
                state = active.setdefault(
                    event.event_id,
                    {
                        "score_context": 0.0,
                        "generating_anchor_ids": [],
                        "expansion_distance": distance,
                    },
                )
                if hit.score_boundary > float(state["score_context"]):
                    state["score_context"] = hit.score_boundary
                if distance < int(state["expansion_distance"]):
                    state["expansion_distance"] = distance
                anchor_ids = state["generating_anchor_ids"]
                if isinstance(anchor_ids, list) and hit.boundary_anchor_id not in anchor_ids:
                    anchor_ids.append(hit.boundary_anchor_id)

        scores: list[_CandidateScore] = []
        for event_id, state in active.items():
            event = event_by_id[event_id]
            scores.append(
                _CandidateScore(
                    event=event,
                    score_context=float(state["score_context"]),
                    score_summary=self._summary_score(query_vector, event),
                    generating_anchor_ids=tuple(str(v) for v in state["generating_anchor_ids"]),
                    expansion_distance=int(state["expansion_distance"]),
                )
            )
        scores.sort(key=lambda score: event_index_by_id.get(score.event.event_id, 0))
        return scores

    def _summary_scan(
        self,
        query_vector: Sequence[float],
        events: Sequence[MemoryEvent],
    ) -> list[_CandidateScore]:
        scores: list[_CandidateScore] = []
        for event in events:
            score_summary = self._summary_score(query_vector, event)
            if score_summary <= 0.0:
                continue
            scores.append(
                _CandidateScore(
                    event=event,
                    score_context=0.0,
                    score_summary=score_summary,
                    generating_anchor_ids=(),
                    expansion_distance=0,
                )
            )
        return scores

    def _rank_scores(self, scores: Sequence[_CandidateScore]) -> list[RetrievedMemoryEvent]:
        rows: list[tuple[float, _CandidateScore]] = []
        for score in scores:
            event_score = (
                self.config.fusion_alpha * score.score_summary
                + (1.0 - self.config.fusion_alpha) * score.score_context
            )
            rows.append((event_score, score))
        rows.sort(
            key=lambda row: (
                -row[0],
                row[1].expansion_distance,
                row[1].event.event_index,
                row[1].event.event_id,
            )
        )
        retrieved: list[RetrievedMemoryEvent] = []
        for rank, (event_score, score) in enumerate(rows[: self.config.event_top_k], start=1):
            retrieved.append(
                RetrievedMemoryEvent(
                    event_id=score.event.event_id,
                    rank=rank,
                    event_score=event_score,
                    score_boundary=score.score_context,
                    score_summary=score.score_summary,
                    generating_anchor_ids=score.generating_anchor_ids,
                    expansion_distance=score.expansion_distance,
                )
            )
        return retrieved

    def _expand_related_events(
        self,
        direct_events: Sequence[RetrievedMemoryEvent],
        eligible_events: Sequence[MemoryEvent],
    ) -> tuple[list[RetrievedMemoryEvent], list[RelationExpansionHit]]:
        if (
            not self.relation_config.enabled
            or not direct_events
            or self.relation_config.max_total_related_events <= 0
            or not hasattr(self.store, "list_memory_event_relations")
        ):
            return list(direct_events), []
        event_by_id = {event.event_id: event for event in eligible_events}
        rows: dict[str, RetrievedMemoryEvent] = {event.event_id: event for event in direct_events}
        expansions: list[RelationExpansionHit] = []
        related_count = 0
        for seed in direct_events:
            if related_count >= self.relation_config.max_total_related_events:
                break
            relations = self._relations_for_seed(seed.event_id)
            per_seed = 0
            for relation in relations:
                if per_seed >= self.relation_config.max_related_events_per_seed:
                    break
                if related_count >= self.relation_config.max_total_related_events:
                    break
                related_event_id = (
                    relation.target_event_id
                    if relation.source_event_id == seed.event_id
                    else relation.source_event_id
                )
                if related_event_id not in event_by_id or related_event_id == seed.event_id:
                    continue
                weight = _relation_type_weight(relation.relation_type)
                if weight <= 0.0:
                    continue
                propagated = max(
                    0.0,
                    seed.event_score
                    * max(0.0, relation.confidence)
                    * weight,
                )
                if propagated <= 0.0:
                    continue
                expansions.append(
                    RelationExpansionHit(
                        relation_id=relation.relation_id,
                        seed_event_id=seed.event_id,
                        related_event_id=related_event_id,
                        relation_type=relation.relation_type,
                        relation_confidence=relation.confidence,
                        propagated_score=propagated,
                    )
                )
                existing = rows.get(related_event_id)
                if existing is None or propagated > existing.event_score:
                    rows[related_event_id] = RetrievedMemoryEvent(
                        event_id=related_event_id,
                        rank=0,
                        event_score=propagated,
                        score_boundary=0.0,
                        score_summary=0.0,
                        generating_anchor_ids=(),
                        expansion_distance=seed.expansion_distance,
                        retrieval_origin="relation_expansion",
                        relation_id=relation.relation_id,
                        related_from_event_id=seed.event_id,
                        relation_type=relation.relation_type,
                        relation_confidence=relation.confidence,
                    )
                per_seed += 1
                related_count += 1
        ranked = sorted(
            rows.values(),
            key=lambda event: (
                -event.event_score,
                0 if event.retrieval_origin == "direct" else 1,
                event.expansion_distance,
                event_by_id.get(event.event_id).event_index if event.event_id in event_by_id else 0,
                event.event_id,
            ),
        )
        limit = self.config.event_top_k + self.relation_config.max_total_related_events
        ranked = [
            dataclasses.replace(event, rank=rank)
            for rank, event in enumerate(ranked[:limit], start=1)
        ]
        return ranked, expansions

    def _relations_for_seed(self, event_id: str) -> list[MemoryEventRelation]:
        relations = []
        for relation in (
            self.store.list_memory_event_relations(source_event_id=event_id, status="verified")
            or []
        ):
            if isinstance(relation, MemoryEventRelation) and relation.relation_type != "unrelated":
                relations.append(relation)
        for relation in (
            self.store.list_memory_event_relations(target_event_id=event_id, status="verified")
            or []
        ):
            if isinstance(relation, MemoryEventRelation) and relation.relation_type != "unrelated":
                relations.append(relation)
        relations.sort(
            key=lambda relation: (
                -relation.confidence,
                -relation.relation_score,
                relation.relation_id,
            )
        )
        return relations

    def _fact_resolution_trace(
        self,
        retrieved_events: Sequence[RetrievedMemoryEvent],
    ) -> list[FactResolutionHit]:
        if not hasattr(self.store, "list_fact_revisions"):
            return []
        relation_ids = {
            event.relation_id
            for event in retrieved_events
            if getattr(event, "relation_id", None)
        }
        hits: dict[str, FactResolutionHit] = {}
        for relation_id in relation_ids:
            if relation_id is None:
                continue
            for revision in self.store.list_fact_revisions(
                relation_id=relation_id,
                status="active",
            ) or ():
                if not isinstance(revision, FactRevision):
                    continue
                hits[revision.revision_id] = FactResolutionHit(
                    revision_id=revision.revision_id,
                    relation_id=revision.relation_id,
                    old_fact_id=revision.old_fact_id,
                    new_fact_id=revision.new_fact_id,
                    operation=revision.operation,
                    status=revision.status,
                    confidence=revision.confidence,
                )
        return sorted(hits.values(), key=lambda hit: hit.revision_id)

    def _summary_score(self, query_vector: Sequence[float], event: MemoryEvent) -> float:
        summary = self._summary_for_event(event)
        if summary is None:
            return 0.0
        vector = self._embedding_vector(summary.embedding_ref)
        if not vector:
            return 0.0
        return _similarity(query_vector, vector)

    def _anchor_for_event(self, event: MemoryEvent) -> BoundaryAnchor | None:
        if not event.boundary_anchor_id or not hasattr(self.store, "get_boundary_anchor"):
            return None
        anchor = self.store.get_boundary_anchor(event.boundary_anchor_id)
        return anchor if isinstance(anchor, BoundaryAnchor) else None

    def _summary_for_event(self, event: MemoryEvent) -> EventSummary | None:
        if not event.summary_id or not hasattr(self.store, "get_event_summary"):
            return None
        summary = self.store.get_event_summary(event.summary_id)
        return summary if isinstance(summary, EventSummary) else None

    def _embedding_vector(self, embedding_ref: str | None) -> tuple[float, ...]:
        if not embedding_ref or not hasattr(self.store, "get_embedding_record"):
            return ()
        record = self.store.get_embedding_record(embedding_ref)
        if not isinstance(record, EmbeddingRecord):
            return ()
        return record.vector

    def _empty_candidates(
        self,
        *,
        request_id: str,
        query_hash: str,
        fallback_reason: str,
    ) -> CandidateSet:
        trace = RetrievalTrace(
            query_text_hash=query_hash,
            query_embedding_model=self.embedding_provider.model_key,
            anchor_top_k=self.config.anchor_top_k,
            expansion_window=self.config.expansion_window,
            fusion_alpha=self.config.fusion_alpha,
            fallback_reason=fallback_reason,
        )
        return CandidateSet(
            request_id=request_id,
            query_text_hash=query_hash,
            query_embedding_model=self.embedding_provider.model_key,
            retrieved_events=(),
            candidate_cards=(),
            retrieval_trace=trace,
            metadata={"source": "es_mem_coarse_to_fine"},
        )


def _eligible_events(
    events: Iterable[MemoryEvent],
    *,
    conversation_id: str | None,
) -> tuple[MemoryEvent, ...]:
    active = [
        event
        for event in events
        if event.lifecycle_state == "active" and getattr(event, "status", "open") == "closed"
    ]
    if conversation_id is None:
        return tuple(active)
    exact = [event for event in active if event.conversation_id == conversation_id]
    if exact:
        return tuple(exact)
    return tuple(event for event in active if event.conversation_id is None)


def _eligible_open_events(
    events: Iterable[MemoryEvent],
    *,
    conversation_id: str | None,
) -> tuple[MemoryEvent, ...]:
    active = [
        event
        for event in events
        if event.lifecycle_state == "active" and getattr(event, "status", "open") == "open"
    ]
    if conversation_id is None:
        return tuple(active)
    exact = [event for event in active if event.conversation_id == conversation_id]
    if exact:
        return tuple(exact)
    return tuple(event for event in active if event.conversation_id is None)


def _open_event_turn_seeds(
    store,
    open_events: Sequence[MemoryEvent],
    *,
    protected_turn_ids: set[str],
):
    from ctxpress.memory.models import CanonicalTurn, RawEventContextRef
    from ctxpress.retrieval.turn_rerank import TurnRerankSeed

    if not all(
        hasattr(store, method)
        for method in ("get_raw_event_context_ref", "get_canonical_turn")
    ):
        return ()
    seeds = []
    for event in open_events:
        if not event.raw_context_ref_id:
            continue
        raw_ref = store.get_raw_event_context_ref(event.raw_context_ref_id)
        if not isinstance(raw_ref, RawEventContextRef):
            continue
        parent = RetrievedMemoryEvent(
            event_id=event.event_id,
            rank=999_999,
            event_score=0.0,
            score_boundary=0.0,
            score_summary=0.0,
        )
        for turn_id in raw_ref.canonical_turn_ids:
            if str(turn_id) in protected_turn_ids:
                continue
            turn = store.get_canonical_turn(turn_id)
            if not isinstance(turn, CanonicalTurn) or not _turn_is_closed(turn):
                continue
            seeds.append(
                TurnRerankSeed(
                    turn=turn,
                    event=event,
                    parent=parent,
                    source="open_event_unprotected",
                )
            )
    return tuple(seeds)


def _turn_is_closed(turn) -> bool:
    metadata = getattr(turn, "metadata", {}) or {}
    memory_kind = str(metadata.get("memory_kind") or "")
    logical_status = str(metadata.get("logical_turn_status") or "")
    if memory_kind == "provider_request":
        return False
    if logical_status in {"pending_response", "open_tool_call", "empty_response", "aborted"}:
        return False
    try:
        response_tool_call_count = int(metadata.get("response_tool_call_count") or 0)
    except (TypeError, ValueError):
        response_tool_call_count = 0
    if response_tool_call_count > 0:
        return False
    if metadata.get("history_sync") and not str(
        getattr(turn, "assistant_text", "") or ""
    ).strip():
        return False
    if memory_kind == "logical_turn":
        return bool(str(getattr(turn, "assistant_text", "") or "").strip())
    return bool(
        str(getattr(turn, "assistant_text", "") or "").strip()
        or str(getattr(turn, "tool_outline", "") or "").strip()
    )


def _similarity(left: Sequence[float], right: Sequence[float]) -> float:
    return max(0.0, cosine_similarity(left, right))


def _relation_type_weight(relation_type: str) -> float:
    return {
        "preference_update": 1.00,
        "fact_correction": 1.00,
        "fact_refinement": 0.95,
        "conflict": 0.90,
        "same_topic_continuation": 0.85,
        "background_context": 0.65,
        "duplicate": 0.30,
        "unrelated": 0.0,
    }.get(str(relation_type), 0.50)


def query_text_hash(text: str) -> str:
    return text_sha256(text)
