from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ctxpress.memory.canonical_turns import (
    canonical_turn_from_request,
    canonical_turn_content_hash,
    canonical_turns_from_visible_history,
)
from ctxpress.memory.embeddings import HashingEmbeddingProvider
from ctxpress.memory.history import (
    memory_index_status,
    sync_visible_history,
    visible_history_turn_ids,
)
from ctxpress.memory.models import (
    BoundaryAnchor,
    CanonicalTurn,
    EventSummary,
    MemoryEvent,
    RawEventContextRef,
)
from ctxpress.memory.logical_turns import logical_turn_key
from ctxpress.memory.segmentation import MemoryEventBuilder
from ctxpress.store.sqlite import SqliteStore


@pytest.fixture
def store(tmp_path: Path):
    sqlite = SqliteStore(tmp_path / "history.db")
    yield sqlite
    sqlite.close()


def test_visible_history_extracts_closed_turns_and_skips_current_user() -> None:
    body = {
        "messages": [
            {"role": "user", "content": "What did we decide?"},
            {"role": "assistant", "content": "We decided to add history sync."},
            {"role": "user", "content": "Implement phase 2 now."},
        ],
    }

    turns = canonical_turns_from_visible_history(
        session_id="sess-history",
        provider_format="anthropic",
        raw_body=body,
        current_request_id="req-current",
        timestamp=10.0,
    )

    assert len(turns) == 1
    turn = turns[0]
    assert turn.turn_id.startswith("hist:")
    assert turn.request_id == turn.turn_id
    assert turn.user_text == "What did we decide?"
    assert turn.assistant_text == "We decided to add history sync."
    assert turn.metadata["history_sync"] is True
    assert turn.metadata["current_request_id"] == "req-current"
    assert turn.metadata["user_turn_index"] == 0
    assert turn.metadata["logical_turn_key"] == turn.metadata["user_turn_key"]
    assert str(turn.metadata["logical_turn_key"]).startswith("0:")
    assert turn.content_hash
    assert visible_history_turn_ids(
        session_id="sess-history",
        provider_format="anthropic",
        raw_body=body,
        current_request_id="req-current",
        timestamp=10.0,
    ) == (turn.turn_id,)


def test_visible_history_keeps_tool_outline_with_owning_turn() -> None:
    body = {
        "messages": [
            {"role": "user", "content": "Read sqlite.py."},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_read",
                        "name": "Read",
                        "input": {"path": "ctxpress/store/sqlite.py"},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_read",
                        "content": "sqlite store source",
                    }
                ],
            },
            {"role": "assistant", "content": "I found the write path."},
            {"role": "user", "content": "Now wire history sync."},
        ],
    }

    (turn,) = canonical_turns_from_visible_history(
        session_id="sess-tools",
        provider_format="anthropic",
        raw_body=body,
        current_request_id="req-current",
    )

    assert turn.user_text == "Read sqlite.py."
    assert turn.assistant_text == "I found the write path."
    assert "tool_use Read (toolu_read)" in turn.tool_outline
    assert "tool_result sqlite store source (toolu_read)" in turn.tool_outline


def test_canonical_turn_from_request_scopes_tools_to_current_logical_turn() -> None:
    body = {
        "messages": [
            {"role": "user", "content": "@explore 介绍这个项目"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_intro",
                        "type": "function",
                        "function": {"name": "task", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_intro",
                "content": "intro task result",
            },
            {"role": "assistant", "content": "项目介绍回答"},
            {"role": "user", "content": "只是压缩吗，涉及 memory retrieval 方面吗"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_memory",
                        "type": "function",
                        "function": {"name": "task", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_memory",
                "content": "memory retrieval task result",
            },
        ],
    }

    turn = canonical_turn_from_request(
        turn_id="req-memory",
        session_id="sess-scope",
        turn_index=1,
        timestamp=1.0,
        provider_format="openai-chat",
        raw_body=body,
    )

    assert turn.user_text == "只是压缩吗，涉及 memory retrieval 方面吗"
    assert "call_memory" in turn.tool_outline
    assert "memory retrieval task result" in turn.tool_outline
    assert "call_intro" not in turn.tool_outline
    assert "intro task result" not in turn.tool_outline


def test_visible_history_skips_in_progress_tool_loop_without_final_assistant() -> None:
    body = {
        "messages": [
            {"role": "user", "content": "Search Kog'Maw lore."},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_search",
                        "type": "function",
                        "function": {"name": "webfetch", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_search",
                "content": "Kog'Maw biography page",
            },
        ],
    }

    turns = canonical_turns_from_visible_history(
        session_id="sess-tool-loop",
        provider_format="openai-chat",
        raw_body=body,
        current_request_id="req-current",
    )

    assert turns == ()


def test_visible_history_skips_current_tool_loop_even_with_assistant_text() -> None:
    body = {
        "messages": [
            {"role": "user", "content": "Investigate memory implementation."},
            {"role": "assistant", "content": "I will inspect the repository."},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call_grep",
                        "type": "function",
                        "function": {"name": "grep", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_grep", "content": "Found 557 matches"},
        ],
    }

    turns = canonical_turns_from_visible_history(
        session_id="sess-tool-loop-with-text",
        provider_format="openai-chat",
        raw_body=body,
        current_request_id="req-current",
    )

    assert turns == ()


def test_sync_visible_history_is_idempotent(store: SqliteStore) -> None:
    body = {
        "messages": [
            {"role": "user", "content": "Old question"},
            {"role": "assistant", "content": "Old answer"},
            {"role": "user", "content": "Current question"},
        ],
    }

    first = sync_visible_history(
        store,
        session_id="sess-sync",
        provider_format="openai-chat",
        raw_body=body,
        current_request_id="req-current",
        timestamp=1.0,
    )
    second = sync_visible_history(
        store,
        session_id="sess-sync",
        provider_format="openai-chat",
        raw_body=body,
        current_request_id="req-current-2",
        timestamp=2.0,
    )

    assert first.state == "caught_up"
    assert len(first.written_turn_ids) == 1
    assert second.written_turn_ids == ()
    assert second.existing_turn_ids == first.visible_turn_ids
    assert [turn.turn_id for turn in store.list_canonical_turns("sess-sync")] == list(
        first.visible_turn_ids
    )


def test_sync_visible_history_reuses_existing_live_turn(store: SqliteStore) -> None:
    live = CanonicalTurn(
        turn_id="req-live",
        session_id="sess-live-history",
        turn_index=0,
        timestamp=1.0,
        request_id="req-live",
        user_text="How should I learn calculus?",
        assistant_text="Start with limits, derivatives, and integrals.",
        source_refs=("src-live",),
    )
    store.write_canonical_turn(replace(live, content_hash=canonical_turn_content_hash(live)))
    body = {
        "messages": [
            {"role": "user", "content": "How should I learn calculus?"},
            {"role": "assistant", "content": "Start with limits, derivatives, and integrals."},
            {"role": "user", "content": "How should I learn Go?"},
        ],
    }

    result = sync_visible_history(
        store,
        session_id="sess-live-history",
        provider_format="openai-chat",
        raw_body=body,
        current_request_id="req-current",
        timestamp=2.0,
    )

    assert result.visible_turn_ids == ("req-live",)
    assert result.existing_turn_ids == ("req-live",)
    assert result.written_turn_ids == ()
    assert [turn.turn_id for turn in store.list_canonical_turns("sess-live-history")] == [
        "req-live"
    ]


def test_sync_visible_history_reuses_live_turn_with_shifted_index(store: SqliteStore) -> None:
    stale_open = CanonicalTurn(
        turn_id="req-held",
        session_id="sess-shifted-history",
        turn_index=0,
        timestamp=1.0,
        request_id="req-held",
        user_text="How do I manage fury?",
        assistant_text="",
        source_refs=("src-held",),
    )
    live = CanonicalTurn(
        turn_id="req-live",
        session_id="sess-shifted-history",
        turn_index=1,
        timestamp=2.0,
        request_id="req-live",
        user_text="How do I manage fury?",
        assistant_text="Spend empowered abilities after crossing 50 fury.",
        source_refs=("src-live",),
    )
    for turn in (stale_open, live):
        store.write_canonical_turn(replace(turn, content_hash=canonical_turn_content_hash(turn)))
    body = {
        "messages": [
            {"role": "user", "content": "How do I manage fury?"},
            {
                "role": "assistant",
                "content": "Spend empowered abilities after crossing 50 fury.",
            },
            {"role": "user", "content": "What about Viktor?"},
        ],
    }

    result = sync_visible_history(
        store,
        session_id="sess-shifted-history",
        provider_format="openai-chat",
        raw_body=body,
        current_request_id="req-current",
        timestamp=3.0,
    )

    assert result.visible_turn_ids == ("req-live",)
    assert result.existing_turn_ids == ("req-live",)
    assert result.written_turn_ids == ()
    assert [turn.turn_id for turn in store.list_canonical_turns("sess-shifted-history")] == [
        "req-held",
        "req-live",
    ]


def test_sync_visible_history_reuses_dirty_live_turn_by_logical_key(
    store: SqliteStore,
) -> None:
    user_text = "只是压缩吗，涉及 memory retrieval 方面吗"
    assistant_text = "Kompact 目前是纯单向压缩代理，没有真正的 memory retrieval 功能。"
    live = CanonicalTurn(
        turn_id="req-memory",
        session_id="sess-dirty-history",
        turn_index=1,
        timestamp=1.0,
        request_id="req-memory",
        user_text=user_text,
        assistant_text=assistant_text,
        tool_outline=(
            "tool_use task (call_intro)\n"
            "tool_result intro task result (call_intro)\n"
            "tool_use task (call_memory)\n"
            "tool_result memory retrieval task result (call_memory)"
        ),
        metadata={
            "logical_turn_key": logical_turn_key(0, user_text),
            "user_turn_key": logical_turn_key(0, user_text),
        },
    )
    store.write_canonical_turn(replace(live, content_hash=canonical_turn_content_hash(live)))
    body = {
        "messages": [
            {"role": "user", "content": user_text},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_memory",
                        "type": "function",
                        "function": {"name": "task", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_memory",
                "content": "memory retrieval task result",
            },
            {"role": "assistant", "content": assistant_text},
            {"role": "user", "content": "接下来讨论 cache。"},
        ],
    }

    result = sync_visible_history(
        store,
        session_id="sess-dirty-history",
        provider_format="openai-chat",
        raw_body=body,
        current_request_id="req-cache",
        timestamp=2.0,
    )

    assert result.visible_turn_ids == ("req-memory",)
    assert result.existing_turn_ids == ("req-memory",)
    assert result.written_turn_ids == ()
    assert [turn.turn_id for turn in store.list_canonical_turns("sess-dirty-history")] == [
        "req-memory"
    ]


@pytest.mark.asyncio
async def test_memory_event_builder_does_not_include_history_duplicate_after_restart_sync(
    store: SqliteStore,
) -> None:
    user_text = "只是压缩吗，涉及 memory retrieval 方面吗"
    assistant_text = "Kompact 目前是纯单向压缩代理，没有真正的 memory retrieval 功能。"
    live = CanonicalTurn(
        turn_id="req-memory",
        session_id="sess-restart-dedupe",
        turn_index=1,
        timestamp=1.0,
        request_id="req-memory",
        user_text=user_text,
        assistant_text=assistant_text,
        tool_outline=(
            "tool_use task (call_intro)\n"
            "tool_result intro task result (call_intro)\n"
            "tool_use task (call_memory)\n"
            "tool_result memory retrieval task result (call_memory)"
        ),
        metadata={
            "logical_turn_key": logical_turn_key(0, user_text),
            "user_turn_key": logical_turn_key(0, user_text),
        },
    )
    store.write_canonical_turn(replace(live, content_hash=canonical_turn_content_hash(live)))
    body = {
        "messages": [
            {"role": "user", "content": user_text},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_memory",
                        "type": "function",
                        "function": {"name": "task", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_memory",
                "content": "memory retrieval task result",
            },
            {"role": "assistant", "content": assistant_text},
            {"role": "user", "content": "接下来讨论 cache。"},
        ],
    }
    sync_visible_history(
        store,
        session_id="sess-restart-dedupe",
        provider_format="openai-chat",
        raw_body=body,
        current_request_id="req-cache",
        timestamp=2.0,
    )
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=16),
        llm_provider=None,
        clock=lambda: 3.0,
    )

    result = await builder.process_session("sess-restart-dedupe")

    assert len(result.events) == 1
    assert store.list_memory_event_turn_ids(result.events[0].event_id) == ("req-memory",)


def test_memory_index_status_requires_ready_event_assets(store: SqliteStore) -> None:
    body = {
        "messages": [
            {"role": "user", "content": "Old question"},
            {"role": "assistant", "content": "Old answer"},
            {"role": "user", "content": "Current question"},
        ],
    }
    synced = sync_visible_history(
        store,
        session_id="sess-index",
        provider_format="anthropic",
        raw_body=body,
        current_request_id="req-current",
        timestamp=1.0,
    )

    indexing = memory_index_status(
        store,
        session_id="sess-index",
        visible_turn_ids=synced.visible_turn_ids,
    )
    assert indexing.state == "indexing"
    assert indexing.reason == "memory_events_missing_or_not_ready"
    assert indexing.missing_event_turn_ids == synced.visible_turn_ids

    (turn_id,) = synced.visible_turn_ids
    _write_ready_event(store, session_id="sess-index", event_id="event-index", turn_ids=(turn_id,))

    ready = memory_index_status(
        store,
        session_id="sess-index",
        visible_turn_ids=synced.visible_turn_ids,
    )
    assert ready.state == "caught_up"
    assert ready.ready_event_ids == ("event-index",)


def test_memory_index_status_allows_open_event_without_boundary_anchor(
    store: SqliteStore,
) -> None:
    turn = CanonicalTurn(
        turn_id="turn-open-event",
        session_id="sess-open-index",
        turn_index=0,
        timestamp=1.0,
        request_id="req-open-event",
        user_text="Open event question.",
        assistant_text="Open event answer.",
        content_hash="hash-open-event",
    )
    store.write_canonical_turn(turn)
    _write_ready_event(
        store,
        session_id="sess-open-index",
        event_id="event-open-index",
        turn_ids=(turn.turn_id,),
        status="open",
        with_anchor=False,
    )

    ready = memory_index_status(
        store,
        session_id="sess-open-index",
        visible_turn_ids=(turn.turn_id,),
    )

    assert ready.state == "caught_up"
    assert ready.ready_event_ids == ("event-open-index",)


@pytest.mark.asyncio
async def test_memory_event_builder_ignores_open_current_turn(store: SqliteStore) -> None:
    closed = CanonicalTurn(
        turn_id="turn-closed",
        session_id="sess-builder",
        turn_index=0,
        timestamp=1.0,
        request_id="req-closed",
        user_text="old user",
        assistant_text="old assistant",
        content_hash="hash-closed",
    )
    open_turn = CanonicalTurn(
        turn_id="turn-open",
        session_id="sess-builder",
        turn_index=1,
        timestamp=2.0,
        request_id="req-open",
        user_text="current user",
        content_hash="hash-open",
    )
    store.write_canonical_turn(closed)
    store.write_canonical_turn(open_turn)
    builder = MemoryEventBuilder(
        store=store,
        embedding_provider=HashingEmbeddingProvider(dim=16),
        llm_provider=None,
        clock=lambda: 3.0,
    )

    result = await builder.process_session("sess-builder")

    assert len(result.events) == 1
    assert store.list_memory_event_turn_ids(result.events[0].event_id) == ("turn-closed",)


def _write_ready_event(
    store: SqliteStore,
    *,
    session_id: str,
    event_id: str,
    turn_ids: tuple[str, ...],
    status: str = "closed",
    with_anchor: bool = True,
) -> None:
    summary_id = f"summary-{event_id}"
    anchor_id = f"anchor-{event_id}"
    raw_id = f"raw-{event_id}"
    store.write_event_summary(
        EventSummary(
            summary_id=summary_id,
            event_id=event_id,
            text="Ready event summary.",
            content_hash="hash-summary",
        )
    )
    if with_anchor:
        store.write_boundary_anchor(
            BoundaryAnchor(
                boundary_anchor_id=anchor_id,
                from_event_id=None,
                to_event_id=event_id,
                text="Ready boundary anchor.",
                boundary_turn_ids=turn_ids,
            )
        )
    store.write_raw_event_context_ref(
        RawEventContextRef(
            raw_context_ref_id=raw_id,
            event_id=event_id,
            canonical_turn_ids=turn_ids,
        )
    )
    store.write_memory_event(
        MemoryEvent(
            event_id=event_id,
            session_id=session_id,
            conversation_id=None,
            event_index=0,
            start_turn_id=turn_ids[0],
            end_turn_id=turn_ids[-1],
            status=status,
            summary_id=summary_id,
            boundary_anchor_id=anchor_id if with_anchor else None,
            raw_context_ref_id=raw_id,
        ),
        turn_ids=turn_ids,
    )
