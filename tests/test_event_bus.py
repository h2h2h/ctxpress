"""EventBus: fan-out, bounded queues, drop-on-full semantics."""

from __future__ import annotations

import pytest

from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import CacheHint, PayloadAnalysis, RequestStart


@pytest.mark.asyncio
async def test_bus_fans_out_to_all_subscribers():
    bus = EventBus()
    a = bus.subscribe()
    b = bus.subscribe()
    ev = _make_start("r1")
    bus.emit(ev)
    assert (await a.get()) is ev
    assert (await b.get()) is ev


@pytest.mark.asyncio
async def test_bus_drops_when_subscriber_is_full():
    bus = EventBus()
    sub = bus.subscribe(maxsize=2)
    bus.emit(_make_start("r1"))
    bus.emit(_make_start("r2"))
    bus.emit(_make_start("r3"))  # this one drops
    assert sub.qsize() == 2
    assert bus.dropped_count == 1


@pytest.mark.asyncio
async def test_unsubscribe_removes_subscriber():
    bus = EventBus()
    sub = bus.subscribe()
    bus.unsubscribe(sub)
    bus.emit(_make_start("r1"))
    assert sub.empty()


def _make_start(rid: str) -> RequestStart:
    return RequestStart(
        request_id=rid,
        timestamp=0.0,
        session_id="s",
        upstream_url="https://api.test/v1/messages",
        format="anthropic",
        model="claude-x",
        is_streaming=True,
        payload_analysis=PayloadAnalysis(
            total_tokens=0,
            system_tokens=0,
            tool_definitions_tokens=0,
            history_messages_tokens=0,
            current_message_tokens=0,
            history_message_count=0,
            cache_hint=CacheHint(),
        ),
    )
