"""TUI smoke tests via Textual's headless test harness.

Catches regressions like overriding Textual-internal method names (e.g.
naming a custom redraw method `_render` clobbers `Widget._render` and the
compositor sees None — causing `'NoneType' object has no attribute
'render_strips'`).
"""

from __future__ import annotations

import inspect

import pytest

from ctxpress.config import Config
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import (
    CacheHint,
    PayloadAnalysis,
    RequestEnd,
    RequestStart,
    TokenUsage,
)
from ctxpress.store.memory import MemoryStore
from ctxpress.tui.app import MonitorApp
from ctxpress.tui.widgets import (
    BudgetBar,
    CachePanel,
    CompositionPanel,
    SessionList,
    StatusHeader,
    TurnTable,
)


@pytest.mark.asyncio
async def test_monitor_app_mounts_and_renders_idle():
    """Empty store: app must mount and render without errors."""
    app = MonitorApp(config=Config(), bus=EventBus(), store=MemoryStore())
    async with app.run_test() as pilot:
        await pilot.pause(0.3)
        # Widget tree is sane.
        assert app.query_one(StatusHeader) is not None
        assert app.query_one(SessionList) is not None
        assert app.query_one(BudgetBar) is not None
        assert app.query_one(CompositionPanel) is not None
        assert app.query_one(CachePanel) is not None
        assert app.query_one(TurnTable) is not None


@pytest.mark.asyncio
async def test_monitor_app_renders_after_a_turn_arrives():
    """Push a synthetic RequestStart+RequestEnd and let the TUI redraw."""
    store = MemoryStore()
    bus = EventBus()
    bus.add_callback(store.handle)

    analysis = PayloadAnalysis(
        total_tokens=12000,
        system_tokens=4000,
        tool_definitions_tokens=2000,
        history_messages_tokens=5000,
        current_message_tokens=1000,
        history_message_count=3,
        cache_hint=CacheHint(breakpoints=1, expects_cache=True),
        tool_count=2,
    )
    bus.emit(
        RequestStart(
            request_id="r1",
            timestamp=1.0,
            session_id="sys:abc123",
            upstream_url="https://api.test/v1/messages",
            format="anthropic",
            model="claude-sonnet-4",
            is_streaming=True,
            payload_analysis=analysis,
        )
    )
    bus.emit(
        RequestEnd(
            request_id="r1",
            timestamp=2.0,
            duration_ms=500.0,
            status_code=200,
            usage=TokenUsage(
                input_tokens=12000,
                output_tokens=80,
                cache_read_input_tokens=10000,
                cache_creation_input_tokens=500,
            ),
            response_text_chars=200,
        )
    )

    app = MonitorApp(config=Config(), bus=bus, store=store)
    async with app.run_test() as pilot:
        await pilot.pause(0.3)
        # After the periodic refresh hit, BudgetBar/Composition/etc. show data.
        composition = app.query_one(CompositionPanel)
        assert composition._analysis is not None
        assert composition._analysis.total_tokens == 12000
        cache = app.query_one(CachePanel)
        assert cache._usage is not None
        assert cache._usage.cache_read_input_tokens == 10000
        table = app.query_one(TurnTable)
        assert table.row_count == 1


def test_no_widget_overrides_textual_internals():
    """Custom widgets must not override Textual-internal method names.

    `Widget._render` is what the compositor calls to obtain a Visual; if a
    subclass defines its own `_render`, the compositor receives whatever the
    subclass returns (typically None) and crashes inside `render_strips`.
    """
    forbidden = {"_render", "_compose", "_on_mount"}
    for cls in (
        StatusHeader,
        BudgetBar,
        CachePanel,
        CompositionPanel,
        SessionList,
        TurnTable,
    ):
        own = {
            name
            for name, member in cls.__dict__.items()
            if inspect.isfunction(member)
        }
        clobbered = own & forbidden
        assert not clobbered, (
            f"{cls.__name__} overrides Textual-internal method(s): {clobbered}"
        )
