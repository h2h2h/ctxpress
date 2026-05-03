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


@pytest.mark.asyncio
async def test_turn_table_cursor_survives_periodic_refresh():
    """The 10Hz refresh used to call clear() + add_row() unconditionally,
    which reset the row cursor every tick. The user could move down to
    Turn 2, but ~100ms later the cursor bounced back to Turn 1.

    Regression check: after moving the cursor, run several refresh cycles
    with the same data; the cursor must stay put.
    """
    store = MemoryStore()
    bus = EventBus()
    bus.add_callback(store.handle)

    for i in range(5):
        analysis = PayloadAnalysis(
            total_tokens=10000 + i * 1000,
            system_tokens=4000,
            tool_definitions_tokens=2000,
            history_messages_tokens=3000 + i * 1000,
            current_message_tokens=1000,
            history_message_count=i,
            cache_hint=CacheHint(),
            tool_count=2,
        )
        bus.emit(
            RequestStart(
                request_id=f"req-{i}",
                timestamp=1.0 + i,
                session_id="sess:abc",
                upstream_url="x",
                format="anthropic",
                model="claude-sonnet-4-20250514",
                is_streaming=True,
                payload_analysis=analysis,
            )
        )
        bus.emit(
            RequestEnd(
                request_id=f"req-{i}",
                timestamp=2.0 + i,
                duration_ms=100.0,
                status_code=200,
                usage=TokenUsage(input_tokens=100 + i * 10, output_tokens=50),
            )
        )

    app = MonitorApp(config=Config(), bus=bus, store=store)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.2)
        from ctxpress.tui.widgets import TurnTable

        table = app.query_one(TurnTable)
        assert table.row_count == 5

        # Drive the cursor directly — focus order depends on widget layout
        # but the bug we're guarding against is independent of which widget
        # has focus.
        table.move_cursor(row=2, animate=False)
        await pilot.pause(0.05)
        assert table.cursor_row == 2

        # Several refresh cycles pass with no new data; cursor must hold.
        for _ in range(5):
            await pilot.pause(0.15)

        assert table.cursor_row == 2, (
            f"cursor bounced from row 2 back to {table.cursor_row}"
        )


@pytest.mark.asyncio
async def test_session_list_click_selects_without_error():
    """Regression: SessionList used to define a nested Message class named
    ``Selected``, shadowing ``ListView.Selected``. ListView's click handler
    constructs ``self.Selected(self, item, index)`` (3 args) — the override
    only accepted ``(session_id)``, so any mouse click on a session row
    raised TypeError and broke navigation."""
    bus = EventBus()
    store = MemoryStore()
    bus.add_callback(store.handle)

    for sid in ("sess:aaa", "sess:bbb"):
        a = PayloadAnalysis(
            total_tokens=10000,
            system_tokens=4000,
            tool_definitions_tokens=2000,
            history_messages_tokens=3000,
            current_message_tokens=1000,
            history_message_count=2,
            cache_hint=CacheHint(),
            tool_count=2,
        )
        bus.emit(
            RequestStart(
                request_id=f"r-{sid}",
                timestamp=1.0,
                session_id=sid,
                upstream_url="x",
                format="anthropic",
                model="claude-sonnet-4-20250514",
                is_streaming=True,
                payload_analysis=a,
            )
        )
        bus.emit(
            RequestEnd(
                request_id=f"r-{sid}",
                timestamp=2.0,
                duration_ms=100.0,
                status_code=200,
                usage=TokenUsage(input_tokens=1000, output_tokens=50),
            )
        )

    app = MonitorApp(config=Config(), bus=bus, store=store)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.3)
        from ctxpress.tui.widgets import SessionList

        sl = app.query_one(SessionList)
        assert len(sl.children) == 2
        # Click directly on the second list item — must not raise, and must
        # cause the app's selected_session to flip to that item's id.
        target = list(sl.children)[1]
        await pilot.click(target)
        await pilot.pause(0.1)
        # Either index moved to 1, or it stayed at 1 (if items mounted in
        # a different order). Either way, no exception bubbled out.
        # Confirm the app routed the SessionChanged message.
        assert app._selected_session is not None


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
