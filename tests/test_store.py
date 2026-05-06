"""MemoryStore: pairing of RequestStart/RequestEnd and per-session aggregation."""

from __future__ import annotations

from ctxpress.observe.events import (
    CacheHint,
    PayloadAnalysis,
    RequestEnd,
    RequestStart,
    TokenUsage,
)
from ctxpress.store.memory import MemoryStore


def _start(rid: str, sid: str, raw_body: dict | None = None) -> RequestStart:
    return RequestStart(
        request_id=rid,
        timestamp=1.0,
        session_id=sid,
        upstream_url="https://api.test/v1/messages",
        format="anthropic",
        model="claude-x",
        is_streaming=True,
        payload_analysis=PayloadAnalysis(
            total_tokens=10,
            system_tokens=4,
            tool_definitions_tokens=2,
            history_messages_tokens=3,
            current_message_tokens=1,
            history_message_count=2,
            cache_hint=CacheHint(),
        ),
        raw_body=raw_body,
    )


def _end(rid: str, *, status: int = 200) -> RequestEnd:
    return RequestEnd(
        request_id=rid,
        timestamp=2.0,
        duration_ms=42.0,
        status_code=status,
        usage=TokenUsage(input_tokens=10, output_tokens=5),
        response_text_chars=100,
    )


def test_store_pairs_start_and_end_into_turn():
    store = MemoryStore()
    store.handle(_start("r1", "s1"))
    store.handle(_end("r1"))

    sessions = store.list_sessions()
    assert len(sessions) == 1
    sess = sessions[0]
    assert sess.session_id == "s1"
    assert sess.turn_count == 1
    assert len(sess.turns) == 1
    turn = sess.turns[0]
    assert turn.usage is not None
    assert turn.usage.output_tokens == 5
    assert turn.duration_ms == 42.0


def test_store_creates_session_on_start_for_immediate_visibility():
    store = MemoryStore()
    store.handle(_start("r1", "s1"))
    # No end yet — session must already be visible to the TUI.
    assert len(store.list_sessions()) == 1
    assert store.total_turns() == 0


def test_store_handles_end_without_start_silently():
    store = MemoryStore()
    store.handle(_end("phantom"))
    assert store.list_sessions() == []
    assert store.total_turns() == 0


def test_store_orders_sessions_by_recency():
    store = MemoryStore()
    store.handle(_start("a", "s1"))
    store.handle(_end("a"))
    older = list(store.list_sessions())[0].last_seen

    end2 = RequestEnd(
        request_id="b",
        timestamp=older + 100.0,
        duration_ms=10.0,
        status_code=200,
    )
    store.handle(_start("b", "s2"))
    store.handle(end2)

    sessions = store.list_sessions()
    assert [s.session_id for s in sessions] == ["s2", "s1"]


def test_store_clear_resets_state():
    store = MemoryStore()
    store.handle(_start("r1", "s1"))
    store.handle(_end("r1"))
    store.clear()
    assert store.list_sessions() == []
    assert store.total_turns() == 0
    assert store.total_requests == 0
    assert store.untracked_requests == 0


def test_store_total_requests_counts_every_start():
    store = MemoryStore()
    store.handle(_start("r1", "s1"))
    store.handle(_start("r2", "s1"))  # second turn in same session
    store.handle(_start("r3", "s2"))
    assert store.total_requests == 3
    assert len(store.list_sessions()) == 2  # only 2 distinct sessions


def test_store_untracked_request_count_is_visible():
    """Diagnostic counter: clients that send non-LLM traffic (or that
    ctxpress couldn't classify) accumulate under the synthetic
    "untracked" session. Surfaced in the TUI header so users can spot
    routing problems even when no real session ever appears."""
    store = MemoryStore()
    store.handle(_start("r1", "untracked"))
    store.handle(_start("r2", "untracked"))
    store.handle(_start("r3", "sess:real"))
    assert store.total_requests == 3
    assert store.untracked_requests == 2


def test_store_raw_body_available_after_turn():
    store = MemoryStore()
    store.handle(_start("r1", "s1", raw_body={"model": "claude-x", "messages": []}))
    store.handle(_end("r1"))
    assert store.get_raw_body("r1") == {"model": "claude-x", "messages": []}


def test_store_raw_body_none_when_no_body():
    store = MemoryStore()
    store.handle(_start("r1", "s1"))
    store.handle(_end("r1"))
    assert store.get_raw_body("r1") is None


def test_store_raw_body_cleared_on_deque_eviction():
    store = MemoryStore(max_turns_per_session=2)
    store.handle(_start("r1", "s1", raw_body={"a": 1}))
    store.handle(_end("r1"))
    store.handle(_start("r2", "s1", raw_body={"b": 2}))
    store.handle(_end("r2"))
    assert store.get_raw_body("r1") == {"a": 1}
    store.handle(_start("r3", "s1", raw_body={"c": 3}))
    store.handle(_end("r3"))
    assert store.get_raw_body("r1") is None
    assert store.get_raw_body("r2") == {"b": 2}
    assert store.get_raw_body("r3") == {"c": 3}


def test_store_raw_body_cleared_on_store_clear():
    store = MemoryStore()
    store.handle(_start("r1", "s1", raw_body={"a": 1}))
    store.handle(_end("r1"))
    store.clear()
    assert store.get_raw_body("r1") is None
