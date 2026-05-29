from __future__ import annotations

from pathlib import Path

import pytest

from ctxpress.config import MemoryRetrievalConfig
from ctxpress.feedback.model import FactRecord
from ctxpress.memory.embeddings import text_sha256
from ctxpress.memory.facts import fact_search_text
from ctxpress.memory.models import (
    BoundaryAnchor,
    CanonicalTurn,
    EmbeddingRecord,
    EventRetrievalIndex,
    EventSummary,
    FactRevision,
    MemoryEvent,
    MemoryEventRelation,
    RawEventContextRef,
)
from ctxpress.retrieval.service import MemoryRetrievalService
from ctxpress.store.sqlite import SqliteStore


class MapEmbeddingProvider:
    provider = "test"
    model = "map-embedding"
    model_key = "test:map-embedding"

    def __init__(self, vectors: dict[str, tuple[float, ...]]) -> None:
        self.vectors = vectors

    async def embed(self, texts):
        return [self.vectors.get(text, (0.0, 0.0)) for text in texts]


@pytest.fixture
def store(tmp_path: Path):
    sqlite = SqliteStore(tmp_path / "retrieval.db")
    yield sqlite
    sqlite.close()


@pytest.mark.asyncio
async def test_retrieval_expands_anchor_interval_and_reranks_by_summary(
    store: SqliteStore,
) -> None:
    _write_event(store, index=0, anchor_vec=(0.0, 1.0), summary_vec=(0.2, 0.98))
    _write_event(store, index=1, anchor_vec=(1.0, 0.0), summary_vec=(0.6, 0.8))
    _write_event(store, index=2, anchor_vec=(0.0, 1.0), summary_vec=(1.0, 0.0))
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider({"current retrieval question": (1.0, 0.0)}),
        config=MemoryRetrievalConfig(
            anchor_top_k=1,
            expansion_window=1,
            fusion_alpha=0.70,
            event_top_k=3,
        ),
    )

    candidates = await service.retrieve(
        request_id="req-1",
        session_id="sess",
        conversation_id="conv",
        query_text="current retrieval question",
    )

    assert [event.event_id for event in candidates.retrieved_events] == [
        "event-2",
        "event-1",
        "event-0",
    ]
    assert candidates.retrieved_events[0].rank == 1
    assert candidates.retrieved_events[0].score_summary == pytest.approx(1.0)
    assert candidates.retrieved_events[0].score_boundary == pytest.approx(1.0)
    assert candidates.retrieved_events[0].expansion_distance == 1
    assert candidates.retrieved_events[0].generating_anchor_ids == ("anchor-1",)
    assert [card["origin_event_id"] for card in candidates.candidate_cards] == [
        "event-2",
        "event-1",
        "event-0",
    ]
    assert candidates.candidate_cards[0]["card_kind"] == "event"
    assert candidates.metadata["card_projection"] == "memory_event_assets_v1"

    trace = candidates.retrieval_trace
    assert trace is not None
    assert [hit.boundary_anchor_id for hit in trace.anchor_hits] == ["anchor-1"]
    assert trace.anchor_top_k == 1
    assert trace.expansion_window == 1
    assert trace.fusion_alpha == 0.70
    assert trace.fallback_reason is None


@pytest.mark.asyncio
async def test_retrieval_falls_back_to_summary_scan_when_anchors_missing(
    store: SqliteStore,
) -> None:
    _write_event(store, index=0, anchor_vec=None, summary_vec=(0.1, 0.99))
    _write_event(store, index=1, anchor_vec=None, summary_vec=(1.0, 0.0))
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider({"summary only query": (1.0, 0.0)}),
        config=MemoryRetrievalConfig(anchor_top_k=10, expansion_window=3, fusion_alpha=0.70),
    )

    candidates = await service.retrieve(
        request_id="req-2",
        session_id="sess",
        conversation_id="conv",
        query_text="summary only query",
    )

    assert [event.event_id for event in candidates.retrieved_events] == ["event-1", "event-0"]
    assert candidates.retrieved_events[0].score_boundary == 0.0


@pytest.mark.asyncio
async def test_retrieval_uses_event_retrieval_index_before_summary_embedding(
    store: SqliteStore,
) -> None:
    _write_event(store, index=0, anchor_vec=None, summary_vec=(0.0, 1.0))
    store.write_embedding_record(_embedding("emb:index-0", (1.0, 0.0)))
    store.write_event_retrieval_index(
        EventRetrievalIndex(
            event_id="event-0",
            summary_id="summary-0",
            content_hash="hash-event-0",
            source_fact_ids=("fact-threadpool",),
            retrieval_text_hash="hash-index-0",
            embedding_ref="emb:index-0",
            created_at=1.0,
            updated_at=2.0,
        )
    )
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider({"threadpool query": (1.0, 0.0)}),
        config=MemoryRetrievalConfig(anchor_top_k=10, expansion_window=3, fusion_alpha=0.70),
    )

    candidates = await service.retrieve(
        request_id="req-index",
        session_id="sess",
        conversation_id="conv",
        query_text="threadpool query",
    )

    assert [event.event_id for event in candidates.retrieved_events] == ["event-0"]
    event = candidates.retrieved_events[0]
    assert event.score_summary == pytest.approx(1.0)
    assert event.retrieval_index_used is True
    assert event.retrieval_text_hash == "hash-index-0"
    assert event.source_fact_count == 1
    assert event.candidate_origin == "retrieval_index"
    assert candidates.retrieval_trace is not None
    assert candidates.retrieval_trace.anchor_hits == ()
    assert candidates.retrieval_trace.fallback_reason == "anchor_index_missing_summary_scan"
    assert len(candidates.candidate_cards) == 1


@pytest.mark.asyncio
async def test_retrieval_computes_fact_semantic_scores_for_projection(
    store: SqliteStore,
) -> None:
    turn = CanonicalTurn(
        turn_id="turn-fact-semantic",
        session_id="sess",
        conversation_id="conv",
        turn_index=0,
        timestamp=1.0,
        request_id="req-turn-fact-semantic",
        user_text="Discuss loan paperwork.",
        assistant_text="The pre-approval limit is recorded.",
        content_hash="hash-turn-fact-semantic",
    )
    _write_turn_event(
        store,
        index=0,
        event_id="event-fact-semantic",
        summary_vec=(1.0, 0.0),
        turns=(turn,),
    )
    fact = FactRecord(
        fact_id="fact-semantic",
        subject="Wells Fargo mortgage",
        verb="has pre-approval amount",
        object="$400,000",
        what="The Wells Fargo mortgage pre-approval amount is $400,000.",
        fact_type="memory",
        status="active",
        source="llm",
        confidence=0.9,
        importance=0.9,
        source_segment_id=None,
        source_turn_ids=("turn-fact-semantic",),
        source_refs=(),
        content_hash="hash-fact-semantic",
        session_id="sess",
        conversation_id="conv",
    )
    store.write_fact_record(fact)
    fact_text = fact_search_text((fact,))
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider(
            {
                "mortgage approval amount query": (1.0, 0.0),
                fact_text: (1.0, 0.0),
            }
        ),
        config=MemoryRetrievalConfig(anchor_top_k=10, expansion_window=3, fusion_alpha=0.70),
    )

    candidates = await service.retrieve(
        request_id="req-fact-semantic",
        session_id="sess",
        conversation_id="conv",
        query_text="mortgage approval amount query",
    )

    assert candidates.metadata["fact_semantic_scores"]["fact-semantic"] == pytest.approx(1.0)
    fact_card = next(
        card for card in candidates.candidate_cards if card["card_id"] == "fact:fact-semantic"
    )
    assert fact_card["score_breakdown"]["fact_semantic_score"] == pytest.approx(1.0)


@pytest.mark.asyncio
async def test_retrieval_returns_trace_when_memory_index_missing(store: SqliteStore) -> None:
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider({"no index query": (1.0, 0.0)}),
    )

    candidates = await service.retrieve(
        request_id="req-3",
        session_id="sess",
        query_text="no index query",
    )

    assert candidates.retrieved_events == ()
    assert candidates.candidate_cards == ()
    assert candidates.retrieval_trace is not None
    assert candidates.retrieval_trace.fallback_reason == "memory_event_index_missing"
    assert candidates.query_text_hash == text_sha256("no index query")


@pytest.mark.asyncio
async def test_retrieval_limits_expansion_to_requested_conversation(store: SqliteStore) -> None:
    _write_event(
        store,
        index=0,
        event_id="event-a",
        conversation_id="conv-a",
        anchor_vec=(1.0, 0.0),
        summary_vec=(1.0, 0.0),
    )
    _write_event(
        store,
        index=1,
        event_id="event-b",
        conversation_id="conv-b",
        anchor_vec=(1.0, 0.0),
        summary_vec=(1.0, 0.0),
    )
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider({"conversation query": (1.0, 0.0)}),
        config=MemoryRetrievalConfig(anchor_top_k=10, expansion_window=3),
    )

    candidates = await service.retrieve(
        request_id="req-4",
        session_id="sess",
        conversation_id="conv-a",
        query_text="conversation query",
    )

    assert [event.event_id for event in candidates.retrieved_events] == ["event-a"]


@pytest.mark.asyncio
async def test_turn_rerank_expands_top_events_into_ranked_turns(store: SqliteStore) -> None:
    _write_turn_event(
        store,
        index=0,
        event_id="event-parent-high",
        summary_vec=(0.8, 0.6),
        turns=(
            CanonicalTurn(
                turn_id="turn-unrelated",
                session_id="sess",
                conversation_id="conv",
                turn_index=0,
                timestamp=1.0,
                request_id="req-unrelated",
                user_text="Discuss deployment weather",
                assistant_text="No auth persistence details here.",
                content_hash="hash-unrelated",
            ),
        ),
    )
    _write_turn_event(
        store,
        index=1,
        event_id="event-parent-lower",
        summary_vec=(0.7, 0.7),
        turns=(
            CanonicalTurn(
                turn_id="turn-match",
                session_id="sess",
                conversation_id="conv",
                turn_index=1,
                timestamp=2.0,
                request_id="req-match",
                user_text="How should auth persistence work?",
                assistant_text="Auth persistence belongs in the memory history sync.",
                content_hash="hash-match",
            ),
        ),
    )
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider(
            {
                "auth persistence question": (1.0, 0.0),
                "User: Discuss deployment weather\nAssistant: No auth persistence details here.": (
                    0.0,
                    1.0,
                ),
                (
                    "User: How should auth persistence work?\n"
                    "Assistant: Auth persistence belongs in the memory history sync."
                ): (1.0, 0.0),
            }
        ),
        config=MemoryRetrievalConfig(
            anchor_top_k=10,
            expansion_window=1,
            event_top_k=2,
            turn_rerank_enabled=True,
            turn_top_k=4,
        ),
    )

    candidates = await service.retrieve(
        request_id="req-turn-rerank",
        session_id="sess",
        conversation_id="conv",
        query_text="auth persistence question",
    )

    assert [event.event_id for event in candidates.retrieved_events] == [
        "event-parent-high",
        "event-parent-lower",
    ]
    assert [turn.turn_id for turn in candidates.retrieved_turns] == [
        "turn-match",
        "turn-unrelated",
    ]
    assert candidates.retrieved_turns[0].parent_event_score < candidates.retrieved_events[0].event_score
    assert candidates.retrieved_turns[0].turn_score != pytest.approx(
        candidates.retrieved_turns[1].turn_score
    )
    assert candidates.retrieval_trace is not None
    assert candidates.retrieval_trace.turn_scores == candidates.retrieved_turns
    assert candidates.metadata["card_projection"] == "memory_turn_assets_v2"
    assert candidates.candidate_cards[0]["card_id"] == "turn:event-parent-lower:turn-match"
    assert candidates.candidate_cards[0]["card_kind"] == "turn"


@pytest.mark.asyncio
async def test_turn_rerank_uses_typed_evidence_for_tool_and_path_queries(
    store: SqliteStore,
) -> None:
    _write_turn_event(
        store,
        index=0,
        event_id="event-tools",
        summary_vec=(1.0, 0.0),
        turns=(
            CanonicalTurn(
                turn_id="turn-tool",
                session_id="sess",
                conversation_id="conv",
                turn_index=0,
                timestamp=1.0,
                request_id="req-tool",
                user_text="Inspect retrieval implementation.",
                assistant_text="The retrieval service owns event recall.",
                tool_outline="tool_use Read (toolu_1)\ntool_result ctxpress/retrieval/service.py",
                source_refs=("source:turn-tool:/messages/1/content/0",),
                content_hash="hash-tool",
            ),
            CanonicalTurn(
                turn_id="turn-plain",
                session_id="sess",
                conversation_id="conv",
                turn_index=1,
                timestamp=2.0,
                request_id="req-plain",
                user_text="Discuss service objects.",
                assistant_text="No tool output was needed.",
                content_hash="hash-plain",
            ),
        ),
    )
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider(
            {
                "Read ctxpress/retrieval/service.py": (1.0, 0.0),
                "User: Inspect retrieval implementation.\nAssistant: The retrieval service owns event recall.": (
                    0.0,
                    1.0,
                ),
                "User: Discuss service objects.\nAssistant: No tool output was needed.": (0.0, 1.0),
            }
        ),
        config=MemoryRetrievalConfig(turn_rerank_enabled=True, turn_top_k=2),
    )

    candidates = await service.retrieve(
        request_id="req-tool-query",
        session_id="sess",
        conversation_id="conv",
        query_text="Read ctxpress/retrieval/service.py",
    )

    assert candidates.retrieved_turns[0].turn_id == "turn-tool"
    assert candidates.retrieved_turns[0].evidence_score > 0.0
    assert candidates.retrieved_turns[0].lexical_score == 0.0


@pytest.mark.asyncio
async def test_turn_rerank_uses_fact_text_for_lexical_and_evidence_scores(
    store: SqliteStore,
) -> None:
    _write_turn_event(
        store,
        index=0,
        event_id="event-facts",
        summary_vec=(1.0, 0.0),
        turns=(
            CanonicalTurn(
                turn_id="turn-fact",
                session_id="sess",
                conversation_id="conv",
                turn_index=0,
                timestamp=1.0,
                request_id="req-fact",
                user_text="Discuss previous implementation notes.",
                assistant_text="The relevant state was captured separately.",
                content_hash="hash-fact",
            ),
            CanonicalTurn(
                turn_id="turn-other",
                session_id="sess",
                conversation_id="conv",
                turn_index=1,
                timestamp=2.0,
                request_id="req-other",
                user_text="Discuss unrelated UI polish.",
                assistant_text="No durable retrieval state here.",
                content_hash="hash-other",
            ),
        ),
    )
    store.write_fact_record(
        FactRecord(
            fact_id="fact-auth-persistence",
            subject="ctxpress",
            verb="uses",
            object="auth persistence handoff",
            what="Auth persistence handoff belongs to memory retrieval context assembly.",
            fact_type="project_state",
            status="active",
            source="llm",
            confidence=0.9,
            importance=0.8,
            source_segment_id=None,
            source_turn_ids=("turn-fact",),
            source_refs=(),
            content_hash="fact-hash",
            created_at=3.0,
            updated_at=3.0,
            session_id="sess",
            conversation_id="conv",
        )
    )
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider(
            {
                "auth persistence handoff": (1.0, 0.0),
                (
                    "User: Discuss previous implementation notes.\n"
                    "Assistant: The relevant state was captured separately."
                ): (0.0, 1.0),
                "User: Discuss unrelated UI polish.\nAssistant: No durable retrieval state here.": (
                    0.0,
                    1.0,
                ),
            }
        ),
        config=MemoryRetrievalConfig(turn_rerank_enabled=True, turn_top_k=2),
    )

    candidates = await service.retrieve(
        request_id="req-fact-query",
        session_id="sess",
        conversation_id="conv",
        query_text="auth persistence handoff",
    )

    assert candidates.retrieved_turns[0].turn_id == "turn-fact"
    assert candidates.retrieved_turns[0].lexical_score > 0.0
    assert candidates.retrieved_turns[0].evidence_score > 0.0
    assert candidates.retrieved_turns[0].score_breakdown["fact_score"] > 0.0
    assert candidates.retrieved_turns[0].score_breakdown["fact_count"] == 1


@pytest.mark.asyncio
async def test_retrieval_uses_closed_events_and_unprotected_open_event_turns(
    store: SqliteStore,
) -> None:
    _write_turn_event(
        store,
        index=0,
        event_id="event-closed",
        summary_vec=(0.9, 0.1),
        turns=(
            CanonicalTurn(
                turn_id="turn-closed",
                session_id="sess",
                conversation_id="conv",
                turn_index=0,
                timestamp=1.0,
                request_id="req-closed",
                user_text="Closed event talked about auth persistence.",
                assistant_text="The closed event answer is available for retrieval.",
                content_hash="hash-closed",
            ),
        ),
        status="closed",
    )
    _write_turn_event(
        store,
        index=1,
        event_id="event-open",
        summary_vec=(0.0, 1.0),
        turns=(
            CanonicalTurn(
                turn_id="turn-open-old",
                session_id="sess",
                conversation_id="conv",
                turn_index=1,
                timestamp=2.0,
                request_id="req-open-old",
                user_text="Open event older detail about retrieval.",
                assistant_text="This older open turn should be reranked.",
                content_hash="hash-open-old",
            ),
            CanonicalTurn(
                turn_id="turn-open-protected",
                session_id="sess",
                conversation_id="conv",
                turn_index=2,
                timestamp=3.0,
                request_id="req-open-protected",
                user_text="Recent protected detail about retrieval.",
                assistant_text="This protected turn is already in the full window.",
                content_hash="hash-open-protected",
            ),
        ),
        status="open",
    )
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider(
            {
                "open retrieval detail": (1.0, 0.0),
                (
                    "User: Open event older detail about retrieval.\n"
                    "Assistant: This older open turn should be reranked."
                ): (1.0, 0.0),
                (
                    "User: Closed event talked about auth persistence.\n"
                    "Assistant: The closed event answer is available for retrieval."
                ): (0.8, 0.2),
            }
        ),
        config=MemoryRetrievalConfig(turn_rerank_enabled=True, turn_top_k=5),
    )

    candidates = await service.retrieve(
        request_id="req-open-rerank",
        session_id="sess",
        conversation_id="conv",
        query_text="open retrieval detail",
        protected_turn_ids=("turn-open-protected",),
    )

    assert [event.event_id for event in candidates.retrieved_events] == ["event-closed"]
    assert {turn.turn_id for turn in candidates.retrieved_turns} == {
        "turn-open-old",
        "turn-closed",
    }
    assert "turn-open-protected" not in [
        turn.turn_id for turn in candidates.retrieved_turns
    ]
    by_turn = {turn.turn_id: turn for turn in candidates.retrieved_turns}
    assert by_turn["turn-open-old"].score_breakdown["candidate_source"] == "open_event_unprotected"
    assert candidates.metadata["open_event_turn_candidates"] == 1
    assert candidates.metadata["card_projection"] == "memory_turn_assets_v2"


@pytest.mark.asyncio
async def test_retrieval_expands_verified_relation_and_resolves_current_fact(
    store: SqliteStore,
) -> None:
    _write_turn_event(
        store,
        index=0,
        event_id="event-old",
        summary_vec=(1.0, 0.0),
        turns=(
            CanonicalTurn(
                turn_id="turn-old",
                session_id="sess",
                conversation_id="conv",
                turn_index=0,
                timestamp=1.0,
                request_id="req-old",
                user_text="Discuss run_after_turns as the memory trigger.",
                assistant_text="run_after_turns controls full-session memory rebuilds.",
                content_hash="hash-old",
            ),
        ),
    )
    _write_turn_event(
        store,
        index=1,
        event_id="event-new",
        summary_vec=(0.0, 1.0),
        turns=(
            CanonicalTurn(
                turn_id="turn-new",
                session_id="sess",
                conversation_id="conv",
                turn_index=1,
                timestamp=2.0,
                request_id="req-new",
                user_text="Revise closed event handling.",
                assistant_text="closed MemoryEvents stay stable; run_after_turns is compatibility metadata.",
                content_hash="hash-new",
            ),
        ),
    )
    store.write_fact_record(
        FactRecord(
            fact_id="fact-old-trigger",
            subject="ctxpress memory",
            verb="uses",
            object="run_after_turns",
            what="run_after_turns is the primary memory rebuild trigger.",
            fact_type="project_state",
            status="superseded",
            source="llm",
            confidence=0.8,
            importance=0.7,
            source_segment_id=None,
            source_turn_ids=("turn-old",),
            source_refs=(),
            content_hash="fact-old-hash",
            superseded_by="fact-new-trigger",
            created_at=1.0,
            updated_at=3.0,
            session_id="sess",
            conversation_id="conv",
        )
    )
    store.write_fact_record(
        FactRecord(
            fact_id="fact-new-trigger",
            subject="ctxpress memory",
            verb="treats",
            object="run_after_turns",
            what="run_after_turns is compatibility metadata; closed MemoryEvents remain stable.",
            fact_type="project_state",
            status="active",
            source="llm",
            confidence=0.9,
            importance=0.8,
            source_segment_id=None,
            source_turn_ids=("turn-new",),
            source_refs=(),
            content_hash="fact-new-hash",
            created_at=2.0,
            updated_at=3.0,
            session_id="sess",
            conversation_id="conv",
        )
    )
    store.write_memory_event_relation(
        MemoryEventRelation(
            relation_id="rel-new-updates-old",
            source_event_id="event-new",
            target_event_id="event-old",
            session_id="sess",
            conversation_id="conv",
            relation_type="fact_refinement",
            relation_score=0.9,
            summary_similarity=0.8,
            tag_overlap_score=0.7,
            structured_overlap_score=0.0,
            confidence=0.9,
            status="verified",
            created_at=3.0,
            updated_at=3.0,
        )
    )
    store.write_fact_revision(
        FactRevision(
            revision_id="frev-trigger",
            relation_id="rel-new-updates-old",
            old_fact_id="fact-old-trigger",
            new_fact_id="fact-new-trigger",
            operation="supersede",
            confidence=0.9,
            status="active",
            created_at=3.0,
            updated_at=3.0,
        )
    )
    service = MemoryRetrievalService(
        store=store,
        embedding_provider=MapEmbeddingProvider({"run_after_turns trigger": (1.0, 0.0)}),
        config=MemoryRetrievalConfig(anchor_top_k=10, expansion_window=1, event_top_k=2),
    )

    candidates = await service.retrieve(
        request_id="req-relation",
        session_id="sess",
        conversation_id="conv",
        query_text="run_after_turns trigger",
    )

    assert [event.event_id for event in candidates.retrieved_events] == [
        "event-old",
        "event-new",
    ]
    related = candidates.retrieved_events[1]
    assert related.retrieval_origin == "relation_expansion"
    assert related.relation_id == "rel-new-updates-old"
    assert related.relation_type == "fact_refinement"
    assert candidates.retrieval_trace is not None
    assert [hit.related_event_id for hit in candidates.retrieval_trace.relation_expansions] == [
        "event-new"
    ]
    assert [hit.revision_id for hit in candidates.retrieval_trace.fact_resolutions] == [
        "frev-trigger"
    ]
    card_ids = {card["card_id"] for card in candidates.candidate_cards}
    assert "fact:fact-new-trigger" in card_ids
    assert "fact:fact-old-trigger" not in card_ids


def _write_event(
    store: SqliteStore,
    *,
    index: int,
    anchor_vec: tuple[float, ...] | None,
    summary_vec: tuple[float, ...],
    event_id: str | None = None,
    conversation_id: str = "conv",
) -> None:
    event_id = event_id or f"event-{index}"
    summary_id = f"summary-{index}"
    anchor_id = f"anchor-{index}" if anchor_vec is not None else None
    summary_ref = f"emb:summary-{index}"
    store.write_embedding_record(_embedding(summary_ref, summary_vec))
    store.write_event_summary(
        EventSummary(
            summary_id=summary_id,
            event_id=event_id,
            text=f"summary {index}",
            embedding_ref=summary_ref,
        )
    )
    if anchor_vec is not None and anchor_id is not None:
        anchor_ref = f"emb:anchor-{index}"
        store.write_embedding_record(_embedding(anchor_ref, anchor_vec))
        store.write_boundary_anchor(
            BoundaryAnchor(
                boundary_anchor_id=anchor_id,
                from_event_id=f"event-{index - 1}" if index else None,
                to_event_id=event_id,
                text=f"anchor {index}",
                embedding_ref=anchor_ref,
            )
        )
    store.write_memory_event(
        MemoryEvent(
            event_id=event_id,
            session_id="sess",
            conversation_id=conversation_id,
            event_index=index,
            start_turn_id=f"turn-{index}",
            end_turn_id=f"turn-{index}",
            status="closed",
            summary_id=summary_id,
            boundary_anchor_id=anchor_id,
            start_ts=float(index),
            end_ts=float(index),
        )
    )


def _write_turn_event(
    store: SqliteStore,
    *,
    index: int,
    event_id: str,
    summary_vec: tuple[float, ...],
    turns: tuple[CanonicalTurn, ...],
    status: str = "closed",
) -> None:
    summary_id = f"summary-{event_id}"
    raw_id = f"rawctx-{event_id}"
    summary_ref = f"emb:summary-{event_id}"
    store.write_embedding_record(_embedding(summary_ref, summary_vec))
    store.write_event_summary(
        EventSummary(
            summary_id=summary_id,
            event_id=event_id,
            text=f"summary {event_id}",
            embedding_ref=summary_ref,
        )
    )
    for turn in turns:
        store.write_canonical_turn(turn)
    store.write_raw_event_context_ref(
        RawEventContextRef(
            raw_context_ref_id=raw_id,
            event_id=event_id,
            canonical_turn_ids=tuple(turn.turn_id for turn in turns),
            source_refs=tuple(ref for turn in turns for ref in turn.source_refs),
        )
    )
    store.write_memory_event(
        MemoryEvent(
            event_id=event_id,
            session_id="sess",
            conversation_id="conv",
            event_index=index,
            start_turn_id=turns[0].turn_id,
            end_turn_id=turns[-1].turn_id,
            status=status,
            summary_id=summary_id,
            raw_context_ref_id=raw_id,
            start_ts=turns[0].timestamp,
            end_ts=turns[-1].timestamp,
        ),
        turn_ids=tuple(turn.turn_id for turn in turns),
    )


def _embedding(ref: str, vector: tuple[float, ...]) -> EmbeddingRecord:
    return EmbeddingRecord(
        embedding_ref=ref,
        provider="test",
        model="map-embedding",
        dims=len(vector),
        vector=vector,
        text_hash=ref,
    )
