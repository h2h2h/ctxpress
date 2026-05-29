from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ctxpress.config import MemoryRelationConfig, MemorySegmentationConfig
from ctxpress.memory.canonical_turns import canonical_turn_content_hash
from ctxpress.memory.embeddings import HashingEmbeddingProvider
from ctxpress.memory.llm import MemoryLLMProviderResponseError
from ctxpress.memory.models import (
    BoundaryCandidate,
    BoundaryDecision,
    CanonicalTurn,
    EmbeddingRecord,
    TurnTopicSignal,
)
from ctxpress.memory.segmentation import (
    MemoryEventBuilder,
    _boundary_edge_scores,
    _candidate_id,
    _decision_id,
    _render_topic_prompt,
)
from ctxpress.observe.events import PayloadAnalysis, RequestEnd, RequestStart
from ctxpress.store.memory import MemoryStore
from ctxpress.store.sqlite import SqliteStore, WriteAheadStore


class FakeMemoryLLM:
    provider = "fake"
    model = "fake-memory"
    model_key = "fake:fake-memory"

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def complete_json(self, prompt: str, *, system: str, max_tokens: int = 512):
        self.calls.append({"prompt": prompt, "system": system, "max_tokens": max_tokens})
        if "compact retrieval topic" in prompt:
            current_prompt = prompt.split("[Current Conversation]", 1)[-1]
            if "熟悉 ctxpress" in current_prompt:
                return {
                    "topic": "ctxpress project familiarization",
                    "keywords": ["ctxpress"],
                    "facts": [
                        {
                            "subject": "user",
                            "verb": "wants",
                            "object": "ctxpress project inspection",
                            "what": "The user wants ctxpress inspected before refactor planning.",
                            "fact_type": "task_state",
                            "confidence": 0.86,
                            "importance": 0.72,
                        }
                    ],
                }
            return {
                "topic": "memory retrieval and assembly design",
                "keywords": ["retrieval", "assembly"],
                "facts": [
                    {
                        "subject": "user",
                        "verb": "is discussing",
                        "object": "memory retrieval assembly",
                        "what": "The user is designing memory retrieval and context assembly behavior.",
                        "fact_type": "project_state",
                    }
                ],
            }
        if "Consolidate durable facts" in prompt:
            if "熟悉 ctxpress" in prompt:
                return {
                    "facts": [
                        {
                            "subject": "user",
                            "verb": "wants",
                            "object": "ctxpress project inspection",
                            "what": "The user wants ctxpress inspected before refactor planning.",
                            "fact_type": "task_state",
                            "confidence": 0.9,
                            "importance": 0.78,
                            "source_turn_ids": ["turn-1"],
                        }
                    ]
                }
            return {"facts": []}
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


class FailingEventFactsLLM(FakeMemoryLLM):
    async def complete_json(self, prompt: str, *, system: str, max_tokens: int = 512):
        if "Consolidate durable facts" in prompt:
            self.calls.append({"prompt": prompt, "system": system, "max_tokens": max_tokens})
            raise MemoryLLMProviderResponseError("invalid event facts JSON")
        return await super().complete_json(prompt, system=system, max_tokens=max_tokens)


@pytest.fixture
def store(tmp_path: Path):
    sqlite = SqliteStore(tmp_path / "memory.db")
    yield sqlite
    sqlite.close()


def _record_provider_turn(
    store: WriteAheadStore,
    *,
    request_id: str,
    session_id: str,
    raw_body: dict,
    response_text: str = "",
    response_tool_call_count: int = 0,
    response_tool_names: tuple[str, ...] = (),
    timestamp: float = 0.0,
) -> None:
    store.handle(
        RequestStart(
            request_id=request_id,
            timestamp=timestamp,
            session_id=session_id,
            upstream_url="http://example.test/v1/chat/completions",
            format="openai-chat",
            model=str(raw_body.get("model") or "deepseek-chat"),
            is_streaming=False,
            payload_analysis=PayloadAnalysis(
                total_tokens=0,
                system_tokens=0,
                tool_definitions_tokens=0,
                history_messages_tokens=0,
                current_message_tokens=0,
                history_message_count=0,
            ),
            raw_body=raw_body,
        )
    )
    store.handle(
        RequestEnd(
            request_id=request_id,
            timestamp=timestamp + 0.1,
            duration_ms=100.0,
            status_code=200,
            response_text=response_text,
            response_text_chars=len(response_text),
            response_preview=response_text[:500],
            response_tool_call_count=response_tool_call_count,
            response_tool_names=response_tool_names,
        )
    )


@pytest.mark.asyncio
async def test_memory_event_builder_skips_open_tool_call_provider_requests(
    store: SqliteStore,
) -> None:
    store.write_canonical_turn(
        CanonicalTurn(
            turn_id="req-tool-call",
            session_id="sess-tool-loop",
            turn_index=0,
            timestamp=1.0,
            request_id="req-tool-call",
            user_text="帮我定位 pytest 失败原因",
            tool_outline="tool_use pytest (call_1)",
            metadata={
                "memory_kind": "provider_request",
                "logical_turn_status": "open_tool_call",
                "response_tool_call_count": 1,
            },
        )
    )
    store.write_canonical_turn(
        CanonicalTurn(
            turn_id="req-final",
            session_id="sess-tool-loop",
            turn_index=1,
            timestamp=2.0,
            request_id="req-final",
            user_text="帮我定位 pytest 失败原因",
            assistant_text="失败来自 fixture 初始化顺序。",
            tool_outline="tool_use pytest (call_1)\ntool_result FAILED tests/test_user.py (call_1)",
            metadata={
                "memory_kind": "logical_turn",
                "logical_turn_status": "closed",
                "logical_turn_key": "0:pytest",
            },
        )
    )

    llm = FakeMemoryLLM()
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=8),
        llm_provider=llm,
    )

    processed = await builder.process_session("sess-tool-loop")

    assert [signal.turn_id for signal in processed.signals] == ["req-final"]
    topic_calls = [
        call for call in llm.calls if "compact retrieval topic" in str(call.get("prompt") or "")
    ]
    assert len(topic_calls) == 1
    event = processed.events[0]
    assert store.list_memory_event_turn_ids(event.event_id) == ("req-final",)


@pytest.mark.asyncio
async def test_memory_event_builder_skips_legacy_tool_only_history_turns(
    store: SqliteStore,
) -> None:
    legacy_hist = CanonicalTurn(
        turn_id="hist-tool-only",
        session_id="sess-tool-history",
        turn_index=0,
        timestamp=1.0,
        request_id="hist-tool-only",
        user_text="Search Kog'Maw lore.",
        tool_outline="tool_use webfetch (call_1)\ntool_result Kog'Maw biography (call_1)",
        metadata={"history_sync": True},
    )
    final_turn = CanonicalTurn(
        turn_id="req-final-history",
        session_id="sess-tool-history",
        turn_index=1,
        timestamp=2.0,
        request_id="req-final-history",
        user_text="Search Kog'Maw lore.",
        assistant_text="Kog'Maw is a Void creature from Icathia.",
        tool_outline=legacy_hist.tool_outline,
        metadata={
            "memory_kind": "logical_turn",
            "logical_turn_status": "closed",
            "logical_turn_key": "0:kogmaw",
        },
    )
    store.write_canonical_turn(replace(legacy_hist, content_hash=canonical_turn_content_hash(legacy_hist)))
    store.write_canonical_turn(replace(final_turn, content_hash=canonical_turn_content_hash(final_turn)))

    llm = FakeMemoryLLM()
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=8),
        llm_provider=llm,
    )

    processed = await builder.process_session("sess-tool-history")

    assert [signal.turn_id for signal in processed.signals] == ["req-final-history"]
    assert len(processed.events) == 1
    assert store.list_memory_event_turn_ids(processed.events[0].event_id) == (
        "req-final-history",
    )


@pytest.mark.asyncio
async def test_memory_event_builder_archives_subagent_child_events(
    tmp_path: Path,
) -> None:
    sqlite = SqliteStore(tmp_path / "subagent.db")
    store = WriteAheadStore(MemoryStore(), sqlite, warmup_events=100)
    try:
        parent_delegate_raw = {
            "model": "deepseek-chat",
            "tools": [{"type": "function", "function": {"name": "task", "parameters": {}}}],
            "messages": [{"role": "user", "content": "Research ctxpress architecture"}],
        }
        _record_provider_turn(
            store,
            request_id="parent-delegate",
            session_id="sess-parent",
            raw_body=parent_delegate_raw,
            response_tool_call_count=1,
            response_tool_names=("task",),
            timestamp=1.0,
        )

        child_prompt = "Investigate ctxpress memory pipeline"
        child_raw = {
            "model": "deepseek-chat",
            "tools": [{"type": "function", "function": {"name": "Read", "parameters": {}}}],
            "messages": [
                {"role": "user", "content": child_prompt},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call_read",
                            "type": "function",
                            "function": {"name": "Read", "arguments": "{}"},
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_read",
                    "content": "memory builder reads canonical turns",
                },
            ],
        }
        _record_provider_turn(
            store,
            request_id="child-final",
            session_id="sess-child",
            raw_body=child_raw,
            response_text="Child found that memory events are built from canonical turns.",
            timestamp=2.0,
        )

        builder = MemoryEventBuilder(
            store=store,
            embedding_provider=HashingEmbeddingProvider(dim=8),
            llm_provider=None,
            clock=lambda: 10.0,
        )
        child_result = await builder.process_session("sess-child")

        assert len(child_result.events) == 1
        assert [
            event.event_id
            for event in store.list_memory_events("sess-child")
            if event.lifecycle_state == "active"
        ] == [child_result.events[0].event_id]

        child_result_text = (
            "task_id: child\n<task_result>"
            "Child found that memory events are built from canonical turns."
            "</task_result>"
        )
        parent_final_raw = {
            "model": "deepseek-chat",
            "tools": [{"type": "function", "function": {"name": "task", "parameters": {}}}],
            "messages": [
                {"role": "user", "content": "Research ctxpress architecture"},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call_task",
                            "type": "function",
                            "function": {
                                "name": "task",
                                "arguments": f'{{"prompt": "{child_prompt}"}}',
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_task",
                    "content": child_result_text,
                },
            ],
        }
        _record_provider_turn(
            store,
            request_id="parent-final",
            session_id="sess-parent",
            raw_body=parent_final_raw,
            response_text="The memory pipeline currently builds MemoryEvents from canonical turns.",
            timestamp=3.0,
        )

        parent_result = await builder.process_session("sess-parent")

        assert len(parent_result.events) == 1
        assert store.list_memory_event_turn_ids(parent_result.events[0].event_id) == (
            "parent-final",
        )
        parent_turn = store.get_canonical_turn("parent-final")
        assert parent_turn is not None
        assert "tool_result task:" in parent_turn.tool_outline
        assert "memory events are built from canonical turns" in parent_turn.tool_outline
        assert [
            event.event_id
            for event in store.list_memory_events("sess-child")
            if event.lifecycle_state == "active"
        ] == []
        archived_child_events = [
            event for event in store.list_memory_events("sess-child") if event.lifecycle_state == "archived"
        ]
        assert [event.status for event in archived_child_events] == ["superseded"]
    finally:
        store.close()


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

    llm = FakeMemoryLLM()
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=32),
        llm_provider=llm,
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
    first_anchor = store.get_boundary_anchor(events[0].boundary_anchor_id)
    first_raw = store.get_raw_event_context_ref(events[0].raw_context_ref_id)
    assert first_summary is not None
    assert "inspect ctxpress" in first_summary.text
    assert first_anchor is not None
    assert "retrieval design" in first_anchor.text
    assert events[1].boundary_anchor_id is None
    assert first_raw is not None
    assert first_raw.payload_refs == ("payload:req-1",)
    assert store.get_embedding_record(first_summary.embedding_ref) is not None
    event_fact_calls = [
        call for call in llm.calls if "Consolidate durable facts" in str(call.get("prompt") or "")
    ]
    other_calls = [call for call in llm.calls if call not in event_fact_calls]
    assert {call["max_tokens"] for call in event_fact_calls} == {4096}
    assert {call["max_tokens"] for call in other_calls} == {1024}

    active_facts = store.list_fact_records(session_id="sess-1", status="active")
    candidate_facts = store.list_fact_records(session_id="sess-1", status="candidate")
    superseded_facts = store.list_fact_records(session_id="sess-1", status="superseded")
    assert len(active_facts) == 1
    assert active_facts[0].source_turn_ids == ("turn-1",)
    assert "before refactor planning" in active_facts[0].what
    retrieval_index = store.get_event_retrieval_index(events[0].event_id)
    assert retrieval_index is not None
    assert retrieval_index.summary_id == first_summary.summary_id
    assert retrieval_index.source_fact_ids == (active_facts[0].fact_id,)
    assert store.get_embedding_record(retrieval_index.embedding_ref) is not None
    assert any(fact.source_turn_ids == ("turn-2",) for fact in candidate_facts)
    assert any(fact.superseded_by == active_facts[0].fact_id for fact in superseded_facts)

    rerun = await builder.process_session("sess-1")
    assert len(rerun.events) == 2
    assert len(store.list_boundary_candidates("sess-1")) == 1


@pytest.mark.asyncio
async def test_event_fact_consolidation_falls_back_to_turn_candidates(store: SqliteStore) -> None:
    turn1 = CanonicalTurn(
        turn_id="turn-1",
        session_id="sess-facts-fallback",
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
        session_id="sess-facts-fallback",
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
    llm = FailingEventFactsLLM()
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=32),
        llm_provider=llm,
        segmentation=MemorySegmentationConfig(mi_quantile=0.35, boundary_threshold=0.75),
        clock=lambda: 10.0,
    )

    await builder.process_session("sess-facts-fallback")

    active_facts = store.list_fact_records(session_id="sess-facts-fallback", status="active")
    superseded_facts = store.list_fact_records(session_id="sess-facts-fallback", status="superseded")
    assert len(active_facts) == 1
    assert active_facts[0].source_turn_ids == ("turn-1",)
    assert "before refactor planning" in active_facts[0].what
    assert active_facts[0].content_hash != "hash-turn-1"
    assert any(fact.superseded_by == active_facts[0].fact_id for fact in superseded_facts)


@pytest.mark.asyncio
async def test_accepted_boundary_remains_sticky_when_it_falls_out_of_top_rank(
    store: SqliteStore,
) -> None:
    turns = tuple(
        CanonicalTurn(
            turn_id=f"turn-{index}",
            session_id="sess-sticky-boundary",
            turn_index=index,
            timestamp=float(index),
            user_text=f"topic {index}",
            assistant_text=f"answer {index}",
            content_hash=f"hash-{index}",
        )
        for index in range(4)
    )
    signals: list[TurnTopicSignal] = []
    for index, vector in enumerate(
        (
            (1.0, 0.0, 0.5),
            (0.0, 1.0, 0.5),
            (0.2, 0.3, 0.9),
            (0.9, 0.1, 0.2),
        )
    ):
        embedding_ref = f"emb-sticky-{index}"
        store.write_embedding_record(
            EmbeddingRecord(
                embedding_ref=embedding_ref,
                provider="test",
                model="test",
                dims=len(vector),
                vector=vector,
                text_hash=f"hash-emb-{index}",
                created_at=1.0,
            )
        )
        signals.append(
            TurnTopicSignal(
                signal_id=f"signal-{index}",
                turn_id=turns[index].turn_id,
                topic=f"topic {index}",
                keywords=(f"keyword-{index}",),
                embedding_ref=embedding_ref,
                prompt_version="test",
                content_hash=turns[index].content_hash,
            )
        )

    sticky_candidate_id = _candidate_id(
        "sess-sticky-boundary",
        "turn-1",
        "turn-2",
    )
    store.write_boundary_candidate(
        BoundaryCandidate(
            candidate_id=sticky_candidate_id,
            session_id="sess-sticky-boundary",
            left_turn_id="turn-1",
            right_turn_id="turn-2",
            mi_score=0.9,
            quantile_threshold=0.9,
            candidate_reason="hybrid_boundary_score",
            state="superseded",
            created_at=1.0,
        )
    )
    store.write_boundary_decision(
        BoundaryDecision(
            decision_id=_decision_id(sticky_candidate_id),
            candidate_id=sticky_candidate_id,
            high_label="Topic_Shift",
            high_prob=0.95,
            low_label="Continuation",
            low_prob=0.05,
            boundary_probability=0.95,
            accepted=True,
            model="fake",
            prompt_version="older-boundary-version",
            created_at=1.0,
        )
    )

    llm = FakeMemoryLLM()
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=8),
        llm_provider=llm,
        segmentation=MemorySegmentationConfig(mi_quantile=0.34, boundary_threshold=0.75),
        clock=lambda: 10.0,
    )

    candidates, _decisions, boundary_right_turns = await builder._decide_boundaries(
        session_id="sess-sticky-boundary",
        turns=turns,
        signals=tuple(signals),
    )

    assert "turn-2" in boundary_right_turns
    assert store.list_boundary_candidates("sess-sticky-boundary")[0].state == "accepted"
    assert any(candidate.candidate_id == sticky_candidate_id for candidate in candidates)


@pytest.mark.asyncio
async def test_open_event_summary_refresh_is_throttled_until_interval(
    store: SqliteStore,
) -> None:
    llm = FakeMemoryLLM()
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=32),
        llm_provider=llm,
        segmentation=MemorySegmentationConfig(
            mi_quantile=0.35,
            boundary_threshold=1.0,
            event_summary_refresh_turn_interval=3,
        ),
        clock=lambda: 10.0,
    )

    store.write_canonical_turn(
        CanonicalTurn(
            turn_id="turn-1",
            session_id="sess-throttle",
            turn_index=0,
            timestamp=1.0,
            request_id="req-1",
            user_text="Discuss memory retrieval.",
            assistant_text="We covered coarse recall.",
            content_hash="hash-turn-1",
        )
    )
    await builder.process_session("sess-throttle")
    assert _summary_call_count(llm) == 1

    store.write_canonical_turn(
        CanonicalTurn(
            turn_id="turn-2",
            session_id="sess-throttle",
            turn_index=1,
            timestamp=2.0,
            request_id="req-2",
            user_text="Continue memory retrieval.",
            assistant_text="We covered fine rerank.",
            content_hash="hash-turn-2",
        )
    )
    await builder.process_session("sess-throttle")
    assert _summary_call_count(llm) == 1

    store.write_canonical_turn(
        CanonicalTurn(
            turn_id="turn-3",
            session_id="sess-throttle",
            turn_index=2,
            timestamp=3.0,
            request_id="req-3",
            user_text="Continue memory retrieval again.",
            assistant_text="We covered assembly.",
            content_hash="hash-turn-3",
        )
    )
    await builder.process_session("sess-throttle")
    assert _summary_call_count(llm) == 2


@pytest.mark.asyncio
async def test_open_event_closure_forces_final_summary_and_boundary_anchor(
    store: SqliteStore,
) -> None:
    llm = FakeMemoryLLM()
    store.write_canonical_turn(
        CanonicalTurn(
            turn_id="turn-1",
            session_id="sess-close",
            turn_index=0,
            timestamp=1.0,
            request_id="req-1",
            user_text="先熟悉 ctxpress 项目，之后我们讨论重构计划",
            assistant_text="我阅读了项目结构和关键模块。",
            content_hash="hash-turn-1",
        )
    )
    open_builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=32),
        llm_provider=llm,
        segmentation=MemorySegmentationConfig(boundary_threshold=1.0),
        clock=lambda: 10.0,
    )
    await open_builder.process_session("sess-close")
    assert _summary_call_count(llm) == 1
    first_event = store.list_memory_events("sess-close")[0]
    assert first_event.status == "open"
    assert first_event.boundary_anchor_id is None

    store.write_canonical_turn(
        CanonicalTurn(
            turn_id="turn-2",
            session_id="sess-close",
            turn_index=1,
            timestamp=2.0,
            request_id="req-2",
            user_text="without HITL 时 Assembly 怎么决定放什么、放多深、放哪里？",
            assistant_text="讨论了 retrieval 后按预算贪心组装上下文。",
            content_hash="hash-turn-2",
        )
    )
    closing_builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=32),
        llm_provider=llm,
        segmentation=MemorySegmentationConfig(boundary_threshold=0.75),
        clock=lambda: 11.0,
    )

    await closing_builder.process_session("sess-close")

    events = store.list_memory_events("sess-close")
    assert [event.status for event in events] == ["closed", "open"]
    assert _summary_call_count(llm) == 3
    assert events[0].boundary_anchor_id is not None
    assert store.get_boundary_anchor(events[0].boundary_anchor_id) is not None


@pytest.mark.asyncio
async def test_stable_closed_event_is_preserved_when_tail_changes(
    store: SqliteStore,
) -> None:
    llm = FakeMemoryLLM()
    turn1 = CanonicalTurn(
        turn_id="turn-1",
        session_id="sess-stable",
        turn_index=0,
        timestamp=1.0,
        request_id="req-1",
        user_text="先熟悉 ctxpress 项目，之后我们讨论重构计划",
        assistant_text="我阅读了项目结构和关键模块。",
        content_hash="hash-turn-1",
    )
    turn2 = CanonicalTurn(
        turn_id="turn-2",
        session_id="sess-stable",
        turn_index=1,
        timestamp=2.0,
        request_id="req-2",
        user_text="without HITL 时 Assembly 怎么决定放什么？",
        assistant_text="讨论了 retrieval 后按预算贪心组装上下文。",
        content_hash="hash-turn-2",
    )
    store.write_canonical_turn(turn1)
    store.write_canonical_turn(turn2)
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=32),
        llm_provider=llm,
        segmentation=MemorySegmentationConfig(boundary_threshold=0.75),
        relations=MemoryRelationConfig(enabled=False),
        clock=lambda: 10.0,
    )

    await builder.process_session("sess-stable")
    first_event = store.list_memory_events("sess-stable")[0]
    assert first_event.status == "closed"
    assert store.list_memory_event_turn_ids(first_event.event_id) == ("turn-1",)

    store.write_canonical_turn(
        CanonicalTurn(
            turn_id="turn-3",
            session_id="sess-stable",
            turn_index=2,
            timestamp=3.0,
            request_id="req-3",
            user_text="继续讨论 Assembly 细节",
            assistant_text="继续保留在 tail event 中。",
            content_hash="hash-turn-3",
        )
    )
    stable_builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=32),
        llm_provider=llm,
        segmentation=MemorySegmentationConfig(boundary_threshold=1.0),
        relations=MemoryRelationConfig(enabled=False),
        clock=lambda: 11.0,
    )

    result = await stable_builder.process_session("sess-stable")

    events = store.list_memory_events("sess-stable")
    assert events[0].event_id == first_event.event_id
    assert events[0].created_at == first_event.created_at
    assert events[0].status == "closed"
    assert store.list_memory_event_turn_ids(events[0].event_id) == ("turn-1",)
    assert store.list_memory_event_turn_ids(events[1].event_id) == ("turn-2", "turn-3")
    assert [event.event_id for event in result.events] == [event.event_id for event in events]


@pytest.mark.asyncio
async def test_closed_event_relation_is_written_when_later_event_closes(
    store: SqliteStore,
) -> None:
    llm = FakeMemoryLLM()
    for index, user_text in enumerate(
        (
            "先熟悉 ctxpress 项目，之后我们讨论重构计划",
            "without HITL 时 Assembly 怎么决定放什么、放多深、放哪里？",
            "再切到另一个 MemoryEvent 话题",
        ),
        start=1,
    ):
        store.write_canonical_turn(
            CanonicalTurn(
                turn_id=f"turn-{index}",
                session_id="sess-relation",
                turn_index=index - 1,
                timestamp=float(index),
                request_id=f"req-{index}",
                user_text=user_text,
                assistant_text=f"answer {index}",
                content_hash=f"hash-turn-{index}",
            )
        )
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=32),
        llm_provider=llm,
        segmentation=MemorySegmentationConfig(mi_quantile=1.0, boundary_threshold=0.75),
        relations=MemoryRelationConfig(
            enabled=True,
            weak_threshold=0.0,
            llm_threshold=0.0,
            auto_apply_threshold=1.0,
        ),
        clock=lambda: 10.0,
    )

    await builder.process_session("sess-relation")

    relations = store.list_memory_event_relations(session_id="sess-relation")
    assert len(relations) == 1
    assert relations[0].status == "verified"
    assert relations[0].source_event_id == store.list_memory_events("sess-relation")[1].event_id
    assert relations[0].target_event_id == store.list_memory_events("sess-relation")[0].event_id


@pytest.mark.asyncio
async def test_memory_event_builder_dedupes_shifted_equivalent_history_turns(
    store: SqliteStore,
) -> None:
    live = CanonicalTurn(
        turn_id="turn-live",
        session_id="sess-dedupe",
        turn_index=1,
        timestamp=1.0,
        request_id="turn-live",
        user_text="How should I learn calculus?",
        assistant_text="Start with limits and derivatives.",
        source_refs=("src-live",),
    )
    history = CanonicalTurn(
        turn_id="hist-duplicate",
        session_id="sess-dedupe",
        turn_index=0,
        timestamp=2.0,
        request_id="hist-duplicate",
        user_text="How should I learn calculus?",
        assistant_text="Start with limits and derivatives.",
        source_refs=("src-history-user", "src-history-assistant"),
        metadata={"history_sync": True},
    )
    next_turn = CanonicalTurn(
        turn_id="turn-next",
        session_id="sess-dedupe",
        turn_index=2,
        timestamp=3.0,
        request_id="turn-next",
        user_text="How should I learn Go?",
        assistant_text="Start with the rules and life-and-death problems.",
    )
    for turn in (live, history, next_turn):
        store.write_canonical_turn(replace(turn, content_hash=canonical_turn_content_hash(turn)))
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=16),
        llm_provider=None,
        segmentation=MemorySegmentationConfig(boundary_threshold=1.0),
        clock=lambda: 4.0,
    )

    result = await builder.process_session("sess-dedupe")

    assert [signal.turn_id for signal in result.signals] == ["turn-live", "turn-next"]
    assert len(result.events) == 1
    assert store.list_memory_event_turn_ids(result.events[0].event_id) == (
        "turn-live",
        "turn-next",
    )


def test_topic_signal_prompt_uses_recurrent_context_and_current_text() -> None:
    previous_turn = CanonicalTurn(
        turn_id="turn-prev",
        session_id="sess-1",
        turn_index=0,
        timestamp=0.5,
        request_id="req-prev",
        user_text="我们先讨论英雄联盟的祖安设定。",
        assistant_text="祖安是皮尔特沃夫下方的污染城市。",
        content_hash="hash-prev",
        created_at=0.5,
    )
    previous_signal = TurnTopicSignal(
        signal_id="signal-prev",
        turn_id="turn-prev",
        topic="Zaun lore",
        keywords=("Zaun", "League of Legends"),
        content_hash="hash-prev",
        created_at=0.5,
    )
    turn = CanonicalTurn(
        turn_id="turn-topic",
        session_id="sess-1",
        turn_index=1,
        timestamp=1.0,
        request_id="req-topic",
        user_text="介绍英雄联盟 图奇 的背景故事",
        assistant_text="图奇是来自祖安下水道的变异老鼠。",
        tool_outline="read file /tmp/example.md",
        content_hash="hash-topic",
        created_at=1.0,
    )

    prompt = _render_topic_prompt(
        turn,
        6000,
        previous_turn=previous_turn,
        previous_signal=previous_signal,
    )

    assert "ES-Mem-style recurrent extraction strategy" in prompt
    assert "[Previous Conversation]" in prompt
    assert "User: 我们先讨论英雄联盟的祖安设定。" in prompt
    assert "[Previous Conversation's Topic and Keywords]" in prompt
    assert "topic: Zaun lore" in prompt
    assert "keywords: Zaun, League of Legends" in prompt
    assert "[Current Conversation]" in prompt
    assert "Full canonical text:" in prompt
    assert "\nUser:\n" not in prompt
    assert "\nAssistant:\n" not in prompt
    assert "Tool outline:" not in prompt
    assert "User: 介绍英雄联盟 图奇 的背景故事" in prompt
    assert "Assistant: 图奇是来自祖安下水道的变异老鼠。" in prompt
    assert "Tools: read file /tmp/example.md" in prompt
    assert '"facts"' in prompt
    assert "Allowed fact_type values" in prompt


def test_hybrid_boundary_score_combines_mi_and_keyword_overlap() -> None:
    signals = (
        TurnTopicSignal(
            signal_id="signal-relativity",
            turn_id="turn-relativity",
            topic="relativity explanation",
            keywords=("relativity", "physics"),
        ),
        TurnTopicSignal(
            signal_id="signal-go",
            turn_id="turn-go",
            topic="go learning plan",
            keywords=("go", "board game", "learning"),
        ),
        TurnTopicSignal(
            signal_id="signal-recipe",
            turn_id="turn-recipe",
            topic="tomato egg recipe",
            keywords=("tomato egg", "recipe", "cooking"),
        ),
        TurnTopicSignal(
            signal_id="signal-noodle",
            turn_id="turn-noodle",
            topic="tomato egg noodle recipe",
            keywords=("tomato egg noodle", "tomato egg", "noodles", "recipe"),
        ),
    )

    scores = _boundary_edge_scores(
        (0.10, 0.40, 0.90),
        signals,
        MemorySegmentationConfig(hybrid_mi_weight=0.70, hybrid_keyword_weight=0.30),
    )

    assert scores[1].mi_boundary_score < scores[0].mi_boundary_score
    assert scores[1].keyword_boundary_score == 1.0
    assert scores[2].keyword_boundary_score < scores[1].keyword_boundary_score
    assert scores[1].hybrid_boundary_score > scores[2].hybrid_boundary_score

    missing_keyword_scores = _boundary_edge_scores(
        (0.10,),
        (
            TurnTopicSignal(signal_id="signal-empty-left", turn_id="turn-empty-left", topic=""),
            TurnTopicSignal(signal_id="signal-empty-right", turn_id="turn-empty-right", topic=""),
        ),
        MemorySegmentationConfig(hybrid_mi_weight=0.70, hybrid_keyword_weight=0.30),
    )
    assert missing_keyword_scores[0].keyword_boundary_score == 0.0


def _summary_call_count(llm: FakeMemoryLLM) -> int:
    return sum(
        1
        for call in llm.calls
        if "Summarize this MemoryEvent" in str(call.get("prompt") or "")
    )
