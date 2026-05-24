from __future__ import annotations

from ctxpress.assembly.compression import build_compression_plan, update_compression_state
from ctxpress.config import Config
from ctxpress.memory.models import CanonicalTurn, EventSummary, MemoryEvent, RawEventContextRef
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.proxy.server import _filter_memory_candidate_cards


class _FakeStore:
    def __init__(self) -> None:
        self.turns: dict[str, CanonicalTurn] = {}
        self.events: list[MemoryEvent] = []
        self.summaries: dict[str, EventSummary] = {}
        self.raw_refs: dict[str, RawEventContextRef] = {}

    def list_memory_events(self, session_id: str):
        return [event for event in self.events if event.session_id == session_id]

    def get_event_summary(self, summary_id: str):
        return self.summaries.get(summary_id)

    def get_raw_event_context_ref(self, raw_context_ref_id: str):
        return self.raw_refs.get(raw_context_ref_id)

    def get_canonical_turn(self, turn_id: str):
        return self.turns.get(turn_id)


def test_compression_plan_compresses_closed_event_but_keeps_recent_overlap() -> None:
    store = _compression_store()
    cfg = Config(
        auto={
            "assembly_threshold": 0.1,
            "memory_recent_full_turns": 1,
            "compression_cache_defer_enabled": False,
        }
    )

    plan = build_compression_plan(
        request_id="req-compress",
        session_id="sess",
        config=cfg,
        store=store,
        counter=EstimateCounter(),
        raw_payload_tokens=500,
        context_window=1000,
        index_state="caught_up",
        visible_history_turn_ids=("turn-1", "turn-2"),
        recent_full_turn_ids=("turn-2",),
        protected_turn_ids=("turn-2",),
        state_store={},
        now=1000.0,
    )

    assert plan.state == "compress"
    assert plan.reason == "cache_cold"
    assert len(plan.compressed_events) == 1
    event = plan.compressed_events[0]
    assert event.replaced_turn_ids == ("turn-1",)
    assert event.overlapped_recent_turn_ids == ("turn-2",)
    assert event.estimated_tokens_saved > 0


def test_compression_plan_defers_new_events_when_cache_is_warm() -> None:
    store = _compression_store()
    cfg = Config(
        auto={
            "assembly_threshold": 0.1,
            "compression_cache_defer_enabled": True,
            "compression_cache_ttl_s": 300,
        }
    )
    state = {"sess": {"last_request_time": 990.0, "flushed_events": {}}}

    plan = build_compression_plan(
        request_id="req-defer",
        session_id="sess",
        config=cfg,
        store=store,
        counter=EstimateCounter(),
        raw_payload_tokens=500,
        context_window=1000,
        index_state="caught_up",
        visible_history_turn_ids=("turn-1", "turn-2"),
        recent_full_turn_ids=(),
        protected_turn_ids=(),
        state_store=state,
        now=1000.0,
    )

    assert plan.state == "defer"
    assert plan.reason == "cache_warm_defer"
    assert not plan.compressed_events
    assert len(plan.deferred_events) == 1


def test_compression_plan_reapplies_already_flushed_event_when_cache_is_warm() -> None:
    store = _compression_store()
    cfg = Config(
        auto={
            "assembly_threshold": 0.1,
            "compression_cache_defer_enabled": False,
        }
    )
    state: dict[str, dict[str, object]] = {}
    first = build_compression_plan(
        request_id="req-first",
        session_id="sess",
        config=cfg,
        store=store,
        counter=EstimateCounter(),
        raw_payload_tokens=500,
        context_window=1000,
        index_state="caught_up",
        visible_history_turn_ids=("turn-1", "turn-2"),
        recent_full_turn_ids=(),
        protected_turn_ids=(),
        state_store=state,
        now=1000.0,
    )
    update_compression_state(state, session_id="sess", plan=first, now=1000.0)

    cfg_warm = Config(
        auto={
            "assembly_threshold": 0.1,
            "compression_cache_defer_enabled": True,
            "compression_cache_ttl_s": 300,
        }
    )
    second = build_compression_plan(
        request_id="req-second",
        session_id="sess",
        config=cfg_warm,
        store=store,
        counter=EstimateCounter(),
        raw_payload_tokens=50,
        context_window=1000,
        index_state="caught_up",
        visible_history_turn_ids=("turn-1", "turn-2"),
        recent_full_turn_ids=(),
        protected_turn_ids=(),
        state_store=state,
        now=1010.0,
    )

    assert second.state == "compress"
    assert second.reason == "already_flushed"
    assert second.compressed_events[0].reason == "already_flushed"


def test_filter_memory_candidate_cards_rejects_low_relevance() -> None:
    cards = (
        {"card_id": "high", "origin_event_id": "event-high", "retrieval_score": 0.8},
        {"card_id": "low", "origin_event_id": "event-low", "retrieval_score": 0.2},
    )

    accepted, rejected = _filter_memory_candidate_cards(cards, min_score=0.5)

    assert [card["card_id"] for card in accepted] == ["high"]
    assert rejected == [
        {
            "card_id": "low",
            "origin_event_id": "event-low",
            "retrieval_score": 0.2,
            "threshold": 0.5,
            "decision": "rejected_low_relevance",
        }
    ]


def _compression_store() -> _FakeStore:
    store = _FakeStore()
    store.turns["turn-1"] = CanonicalTurn(
        turn_id="turn-1",
        session_id="sess",
        turn_index=1,
        timestamp=1.0,
        user_text="Tell me about the original design.",
        assistant_text="Original detailed design answer. " * 50,
        content_hash="hash-1",
    )
    store.turns["turn-2"] = CanonicalTurn(
        turn_id="turn-2",
        session_id="sess",
        turn_index=2,
        timestamp=2.0,
        user_text="Keep this recent question.",
        assistant_text="Keep this recent answer.",
        content_hash="hash-2",
    )
    store.summaries["summary-1"] = EventSummary(
        summary_id="summary-1",
        event_id="event-1",
        text="The event discussed the original design.",
        content_hash="summary-hash-1",
    )
    store.raw_refs["raw-1"] = RawEventContextRef(
        raw_context_ref_id="raw-1",
        event_id="event-1",
        canonical_turn_ids=("turn-1", "turn-2"),
        source_refs=("source:turn-1", "source:turn-2"),
    )
    store.events.append(
        MemoryEvent(
            event_id="event-1",
            session_id="sess",
            conversation_id=None,
            event_index=1,
            start_turn_id="turn-1",
            end_turn_id="turn-2",
            status="closed",
            summary_id="summary-1",
            raw_context_ref_id="raw-1",
        )
    )
    return store
