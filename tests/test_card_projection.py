from __future__ import annotations

from pathlib import Path

import pytest

from ctxpress.assembly.models import ProjectedCard
from ctxpress.assembly.projection import CardProjectionService, projected_card_to_context_card
from ctxpress.feedback.model import FactRecord
from ctxpress.memory.models import (
    CanonicalTurn,
    EventSummary,
    MemoryEvent,
    RawEventContextRef,
)
from ctxpress.retrieval.models import CandidateSet, RetrievedCanonicalTurn, RetrievedMemoryEvent
from ctxpress.store.sqlite import SqliteStore


@pytest.fixture
def store(tmp_path: Path):
    sqlite = SqliteStore(tmp_path / "cards.db")
    yield sqlite
    sqlite.close()


def test_memory_event_projects_event_fact_tool_and_source_cards(store: SqliteStore) -> None:
    _write_memory_event_assets(store)
    retrieved = RetrievedMemoryEvent(
        event_id="event-1",
        rank=1,
        event_score=0.91,
        score_boundary=0.8,
        score_summary=0.95,
        generating_anchor_ids=("anchor-1",),
    )
    cards = CardProjectionService(store).project_retrieved_events((retrieved,))
    by_id = {card.card_id: card for card in cards}

    assert {
        "event:event-1",
        "fact:fact-1",
        "tool_cluster:event-1",
    } <= set(by_id)
    source_cards = [card for card in cards if card.card_kind == "source_span"]
    assert len(source_cards) == 1

    event = by_id["event:event-1"]
    assert event.card_kind == "event"
    assert event.available_depths == ("summary", "omit")
    assert event.full_text_ref is None
    assert event.backing_turn_ids == ("turn-1", "turn-2")
    assert event.retrieval_score == pytest.approx(0.91)
    assert event.score_breakdown["score_summary"] == pytest.approx(0.95)
    assert event.provenance["raw_context_ref_id"] == "rawctx-1"

    fact = by_id["fact:fact-1"]
    assert fact.card_kind == "fact"
    assert fact.available_depths == ("full", "stub", "omit")
    assert fact.provenance["fact_type"] == "decision"

    tool = by_id["tool_cluster:event-1"]
    assert tool.card_kind == "tool_cluster"
    assert tool.available_depths == ("full", "stub", "omit")
    assert "summary" not in tool.available_depths
    assert tool.provenance["summary_depth_available"] is False

    source = source_cards[0]
    assert source.card_kind == "source_span"
    assert source.available_depths == ("full", "preview", "stub", "omit")
    assert source.full_text_ref == "source:turn-1:/messages/0"


def test_projection_updates_candidate_set_with_ranked_card_dicts(store: SqliteStore) -> None:
    _write_memory_event_assets(store)
    retrieved = RetrievedMemoryEvent(
        event_id="event-1",
        rank=1,
        event_score=0.91,
        score_boundary=0.8,
        score_summary=0.95,
    )
    candidate_set = CandidateSet(
        request_id="req-1",
        query_text_hash="hash-query",
        query_embedding_model="test:embed",
        retrieved_events=(retrieved,),
        metadata={"source": "es_mem_coarse_to_fine"},
    )

    projected = CardProjectionService(store).project_candidate_set(candidate_set)
    by_id = {card["card_id"]: card for card in projected.candidate_cards}

    assert projected.metadata["card_projection"] == "memory_event_assets_v1"
    assert by_id["event:event-1"]["retrieval_score"] == pytest.approx(0.91)
    assert by_id["event:event-1"]["available_depths"] == [
        "summary",
        "omit",
    ]


def test_projection_uses_turn_scoped_cards_when_retrieved_turns_exist(store: SqliteStore) -> None:
    _write_memory_event_assets(store)
    retrieved_event = RetrievedMemoryEvent(
        event_id="event-1",
        rank=1,
        event_score=0.91,
        score_boundary=0.8,
        score_summary=0.95,
    )
    retrieved_turn = RetrievedCanonicalTurn(
        turn_id="turn-1",
        event_id="event-1",
        rank=1,
        turn_score=0.97,
        parent_event_score=0.91,
        semantic_score=0.8,
        lexical_score=0.5,
        evidence_score=1.0,
        score_breakdown={"normalized_rrf": 1.0},
    )
    candidate_set = CandidateSet(
        request_id="req-1",
        query_text_hash="hash-query",
        query_embedding_model="test:embed",
        retrieved_events=(retrieved_event,),
        retrieved_turns=(retrieved_turn,),
        metadata={"source": "es_mem_coarse_to_fine"},
    )

    projected = CardProjectionService(store).project_candidate_set(candidate_set)
    by_id = {card["card_id"]: card for card in projected.candidate_cards}

    assert projected.metadata["card_projection"] == "memory_turn_assets_v2"
    assert "event:event-1" in by_id
    assert "turn:event-1:turn-1" in by_id
    assert "fact:fact-1" in by_id
    assert any(card["card_kind"] == "tool_evidence" for card in projected.candidate_cards)
    assert any(card["card_kind"] == "source_span" for card in projected.candidate_cards)
    assert "tool_cluster:event-1" not in by_id
    assert by_id["turn:event-1:turn-1"]["retrieval_score"] == pytest.approx(0.97)
    assert by_id["turn:event-1:turn-1"]["available_depths"] == [
        "full",
        "summary",
        "preview",
        "stub",
        "omit",
    ]
    assert by_id["turn:event-1:turn-1"]["full_text_ref"] == "turn:turn-1"
    assert by_id["fact:fact-1"]["score_breakdown"]["turn_score"] == pytest.approx(0.97)
    assert by_id["fact:fact-1"]["backing_turn_ids"] == ["turn-1"]


def test_path_b_projects_event_facts_even_when_source_turn_not_reranked(
    store: SqliteStore,
) -> None:
    _write_memory_event_assets(store)
    retrieved_event = RetrievedMemoryEvent(
        event_id="event-1",
        rank=1,
        event_score=0.80,
        score_boundary=0.7,
        score_summary=0.9,
    )
    retrieved_turn = RetrievedCanonicalTurn(
        turn_id="turn-2",
        event_id="event-1",
        rank=1,
        turn_score=0.95,
        parent_event_score=0.80,
        semantic_score=0.9,
        lexical_score=0.0,
        evidence_score=0.0,
    )
    candidate_set = CandidateSet(
        request_id="req-event-fact",
        query_text_hash="hash-query",
        query_embedding_model="test:embed",
        retrieved_events=(retrieved_event,),
        retrieved_turns=(retrieved_turn,),
        metadata={"source": "es_mem_coarse_to_fine"},
    )

    projected = CardProjectionService(store).project_candidate_set(
        candidate_set,
        query_text="projected cards assembly unit",
    )
    by_id = {card["card_id"]: card for card in projected.candidate_cards}

    assert projected.metadata["card_projection"] == "memory_turn_assets_v2"
    assert by_id["event:event-1"]["provenance"]["projection"] == "event_parent"
    assert by_id["event:event-1"]["provenance"]["role"] == "parent_context"
    assert "fact:fact-1" in by_id
    assert by_id["fact:fact-1"]["provenance"]["projection_sources"] == ["event"]
    assert by_id["fact:fact-1"]["score_breakdown"]["fact_scoring_enabled"] is True
    assert by_id["fact:fact-1"]["score_breakdown"]["fact_relevance"] > 0.0


def test_fact_independent_scoring_blends_bm25_parent_and_quality(store: SqliteStore) -> None:
    _write_memory_event_assets(store)
    retrieved_event = RetrievedMemoryEvent(
        event_id="event-1",
        rank=1,
        event_score=0.80,
        score_boundary=0.7,
        score_summary=0.9,
    )
    candidate_set = CandidateSet(
        request_id="req-fact-score",
        query_text_hash="hash-query",
        query_embedding_model="test:embed",
        retrieved_events=(retrieved_event,),
        metadata={"source": "es_mem_coarse_to_fine"},
    )

    projected = CardProjectionService(store).project_candidate_set(
        candidate_set,
        query_text="totally unrelated banana query",
    )
    fact = next(card for card in projected.candidate_cards if card["card_id"] == "fact:fact-1")

    assert fact["retrieval_score"] == pytest.approx(0.285)
    assert fact["score_breakdown"]["fact_semantic_score"] == pytest.approx(0.0)
    assert fact["score_breakdown"]["fact_bm25_score"] == pytest.approx(0.0)
    assert fact["score_breakdown"]["parent_score"] == pytest.approx(0.80)
    assert fact["score_breakdown"]["fact_quality"] == pytest.approx(0.85)


def test_fact_independent_scoring_uses_semantic_scores_from_metadata(
    store: SqliteStore,
) -> None:
    _write_memory_event_assets(store)
    retrieved_event = RetrievedMemoryEvent(
        event_id="event-1",
        rank=1,
        event_score=0.80,
        score_boundary=0.7,
        score_summary=0.9,
    )
    candidate_set = CandidateSet(
        request_id="req-fact-semantic-score",
        query_text_hash="hash-query",
        query_embedding_model="test:embed",
        retrieved_events=(retrieved_event,),
        metadata={
            "source": "es_mem_coarse_to_fine",
            "fact_semantic_scores": {"fact-1": 0.60},
        },
    )

    projected = CardProjectionService(store).project_candidate_set(
        candidate_set,
        query_text="totally unrelated banana query",
    )
    fact = next(card for card in projected.candidate_cards if card["card_id"] == "fact:fact-1")

    assert fact["retrieval_score"] == pytest.approx(
        0.65 * 0.60 + 0.25 * 0.80 + 0.10 * 0.85
    )
    assert fact["score_breakdown"]["fact_semantic_score"] == pytest.approx(0.60)
    assert fact["score_breakdown"]["fact_bm25_score"] == pytest.approx(0.0)


def test_projected_card_adapter_is_compatible_with_hitl_context_card(store: SqliteStore) -> None:
    _write_memory_event_assets(store)
    cards = CardProjectionService(store).project_retrieved_events(
        (
            RetrievedMemoryEvent(
                event_id="event-1",
                rank=1,
                event_score=0.91,
                score_boundary=0.8,
                score_summary=0.95,
            ),
        )
    )
    card = next(card for card in cards if card.card_id == "event:event-1")

    dto = projected_card_to_context_card(card)

    assert dto.kind == "segment"
    assert dto.collection_id == "summaries"
    assert dto.representation_options == ("summary", "remove")
    assert dto.metadata["origin_event_id"] == "event-1"
    assert dto.metadata["available_depths"] == ["summary", "omit"]
    assert dto.retrieval["score"] == pytest.approx(0.91)


def test_projected_card_adapter_handles_phase_zero_card_kinds() -> None:
    turn = projected_card_to_context_card(
        ProjectedCard(
            card_id="turn:event-1:turn-1",
            card_kind="turn",
            origin_event_id="event-1",
            title="Turn 1 summary",
            preview_text="Discussed memory retrieval.",
            available_depths=("summary", "stub", "omit"),
            token_cost_by_depth={"summary": 18, "stub": 4, "omit": 0},
            retrieval_score=0.88,
            provenance={"logical_kind": "turn_summary"},
        )
    )
    tool = projected_card_to_context_card(
        ProjectedCard(
            card_id="tool_evidence:event-1:turn-1:read",
            card_kind="tool_evidence",
            origin_event_id="event-1",
            title="read_file evidence",
            preview_text="read_file src/auth.py",
            available_depths=("summary", "full", "stub", "omit"),
            token_cost_by_depth={"summary": 12, "full": 48, "stub": 4, "omit": 0},
            retrieval_score=0.77,
        )
    )

    assert turn.kind == "turn"
    assert turn.collection_id == "summaries"
    assert turn.representation_options == ("summary", "remove")
    assert tool.kind == "tool_evidence"
    assert tool.collection_id == "tools"
    assert tool.representation_options == ("add", "remove")


def test_source_span_cards_require_recoverable_source_refs(store: SqliteStore) -> None:
    _write_memory_event_assets(store, source_refs=())
    cards = CardProjectionService(store).project_retrieved_events(
        (
            RetrievedMemoryEvent(
                event_id="event-1",
                rank=1,
                event_score=0.91,
                score_boundary=0.8,
                score_summary=0.95,
            ),
        )
    )

    assert all(card.card_kind != "source_span" for card in cards)


def _write_memory_event_assets(
    store: SqliteStore,
    *,
    source_refs: tuple[str, ...] = ("source:turn-1:/messages/0",),
) -> None:
    turn1 = CanonicalTurn(
        turn_id="turn-1",
        session_id="sess",
        conversation_id="conv",
        turn_index=0,
        timestamp=1.0,
        request_id="req-1",
        user_text="讨论 retrieval cards",
        assistant_text="需要 event/fact/tool/source cards。",
        tool_outline="tool_use Read -> tool_result ctxpress/retrieval/service.py",
        source_refs=source_refs,
        content_hash="hash-turn-1",
    )
    turn2 = CanonicalTurn(
        turn_id="turn-2",
        session_id="sess",
        conversation_id="conv",
        turn_index=1,
        timestamp=2.0,
        request_id="req-2",
        user_text="继续实现 phase 5",
        assistant_text="投影 candidate cards。",
        source_refs=source_refs,
        content_hash="hash-turn-2",
    )
    raw_ref = RawEventContextRef(
        raw_context_ref_id="rawctx-1",
        event_id="event-1",
        canonical_turn_ids=("turn-1", "turn-2"),
        source_refs=source_refs,
        payload_refs=("payload:req-1", "payload:req-2"),
    )
    summary = EventSummary(
        summary_id="summary-1",
        event_id="event-1",
        text="Phase 5 projects retrieved MemoryEvents into cards.",
        keywords=("phase5", "cards"),
        summary_status="ready",
    )
    fact = FactRecord(
        fact_id="fact-1",
        subject="ctxpress",
        verb="uses",
        object="projected cards",
        what="ctxpress uses projected cards as the shared Auto/HITL assembly unit.",
        fact_type="decision",
        status="active",
        source="llm",
        confidence=0.8,
        importance=0.9,
        source_segment_id=None,
        source_turn_ids=("turn-1",),
        source_refs=source_refs,
        content_hash="hash-fact-1",
        session_id="sess",
        conversation_id="conv",
    )
    event = MemoryEvent(
        event_id="event-1",
        session_id="sess",
        conversation_id="conv",
        event_index=0,
        start_turn_id="turn-1",
        end_turn_id="turn-2",
        start_ts=1.0,
        end_ts=2.0,
        summary_id="summary-1",
        raw_context_ref_id="rawctx-1",
    )
    store.write_canonical_turn(turn1)
    store.write_canonical_turn(turn2)
    store.write_raw_event_context_ref(raw_ref)
    store.write_event_summary(summary)
    store.write_fact_record(fact)
    store.write_memory_event(event, turn_ids=("turn-1", "turn-2"))
