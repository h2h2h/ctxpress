from __future__ import annotations

from pathlib import Path

import pytest

from ctxpress.config import MemorySegmentationConfig
from ctxpress.memory.embeddings import HashingEmbeddingProvider
from ctxpress.memory.models import CanonicalTurn
from ctxpress.memory.segmentation import MemoryEventBuilder
from ctxpress.store.sqlite import SqliteStore


class FakeMemoryLLM:
    provider = "fake"
    model = "fake-memory"
    model_key = "fake:fake-memory"

    async def complete_json(self, prompt: str, *, system: str, max_tokens: int = 512):
        if "compact retrieval topic" in prompt:
            if "熟悉 ctxpress" in prompt:
                return {"topic": "ctxpress project familiarization", "keywords": ["ctxpress"]}
            return {
                "topic": "memory retrieval and assembly design",
                "keywords": ["retrieval", "assembly"],
            }
        if "right turn begins a new MemoryEvent" in prompt:
            return {
                "high_label": "Topic_Shift",
                "high_prob": 0.94,
                "low_label": "New_Task",
                "low_prob": 0.88,
            }
        if "Summarize this MemoryEvent" in prompt:
            if "熟悉 ctxpress" in prompt:
                return {"summary": "User asked the assistant to inspect ctxpress.", "keywords": ["ctxpress"]}
            return {
                "summary": "User discussed memory retrieval and assembly behavior.",
                "keywords": ["retrieval", "assembly"],
            }
        if "boundary anchor" in prompt:
            return {"anchor": "Topic shifted from project familiarization to retrieval design."}
        return {}


@pytest.fixture
def store(tmp_path: Path):
    sqlite = SqliteStore(tmp_path / "memory.db")
    yield sqlite
    sqlite.close()


@pytest.mark.asyncio
async def test_memory_event_builder_creates_signals_boundaries_and_events(store: SqliteStore) -> None:
    turn1 = CanonicalTurn(
        turn_id="turn-1",
        session_id="sess-1",
        conversation_id="conv-1",
        turn_index=0,
        timestamp=1.0,
        request_id="req-1",
        user_text="先熟悉 ctxpress 项目，之后我们讨论重构计划",
        assistant_text="我阅读了项目结构和关键模块。",
        content_hash="hash-turn-1",
        created_at=1.0,
    )
    turn2 = CanonicalTurn(
        turn_id="turn-2",
        session_id="sess-1",
        conversation_id="conv-1",
        turn_index=1,
        timestamp=2.0,
        request_id="req-2",
        user_text="without HITL 时 Assembly 怎么决定放什么、放多深、放哪里？",
        assistant_text="讨论了 retrieval 后按预算贪心组装上下文。",
        content_hash="hash-turn-2",
        created_at=2.0,
    )
    store.write_canonical_turn(turn1)
    store.write_canonical_turn(turn2)

    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=32),
        llm_provider=FakeMemoryLLM(),
        segmentation=MemorySegmentationConfig(mi_quantile=0.35, boundary_threshold=0.75),
        clock=lambda: 10.0,
    )

    result = await builder.process_session("sess-1")

    assert [signal.turn_id for signal in result.signals] == ["turn-1", "turn-2"]
    assert len(result.candidates) == 1
    assert result.candidates[0].state == "accepted"
    assert result.decisions[0].accepted is True

    events = store.list_memory_events("sess-1")
    assert len(events) == 2
    assert [event.status for event in events] == ["closed", "open"]
    assert store.list_memory_event_turn_ids(events[0].event_id) == ("turn-1",)
    assert store.list_memory_event_turn_ids(events[1].event_id) == ("turn-2",)

    first_summary = store.get_event_summary(events[0].summary_id)
    second_anchor = store.get_boundary_anchor(events[1].boundary_anchor_id)
    first_raw = store.get_raw_event_context_ref(events[0].raw_context_ref_id)
    assert first_summary is not None
    assert "inspect ctxpress" in first_summary.text
    assert second_anchor is not None
    assert "retrieval design" in second_anchor.text
    assert first_raw is not None
    assert first_raw.payload_refs == ("payload:req-1",)
    assert store.get_embedding_record(first_summary.embedding_ref) is not None

    rerun = await builder.process_session("sess-1")
    assert len(rerun.events) == 2
    assert len(store.list_boundary_candidates("sess-1")) == 1
