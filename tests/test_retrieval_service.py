from __future__ import annotations

from pathlib import Path

import pytest

from ctxpress.config import MemoryRetrievalConfig
from ctxpress.memory.embeddings import text_sha256
from ctxpress.memory.models import BoundaryAnchor, EmbeddingRecord, EventSummary, MemoryEvent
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
    assert candidates.retrieval_trace is not None
    assert candidates.retrieval_trace.anchor_hits == ()
    assert candidates.retrieval_trace.fallback_reason == "anchor_index_missing_summary_scan"
    assert len(candidates.candidate_cards) == 2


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
            summary_id=summary_id,
            boundary_anchor_id=anchor_id,
            start_ts=float(index),
            end_ts=float(index),
        )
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
