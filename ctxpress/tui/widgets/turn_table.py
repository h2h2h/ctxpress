"""Per-session recent turns table."""

from __future__ import annotations

from textual.widgets import DataTable

from ctxpress.observe.events import TokenUsage
from ctxpress.store.memory import TurnRecord
from ctxpress.tui.format_utils import (
    fmt_clock,
    fmt_duration_ms,
    fmt_pct,
    fmt_tokens,
)


class TurnTable(DataTable):
    DEFAULT_CSS = """
    TurnTable {
        border: round $primary;
        height: 1fr;
    }
    """

    def __init__(self) -> None:
        super().__init__(id="turn-table", zebra_stripes=True, cursor_type="row")
        self.border_title = "Recent Turns"
        self._initialized = False

    def on_mount(self) -> None:
        if self._initialized:
            return
        self.add_columns(
            "#",
            "Time",
            "Model",
            "In",
            "Out",
            "Cache hit",
            "Status",
            "Δt",
        )
        self._initialized = True

    def update_turns(self, turns: list[TurnRecord]) -> None:
        if not self._initialized:
            self.on_mount()
        self.clear()
        # Most recent first.
        for i, t in enumerate(reversed(turns), 1):
            self.add_row(
                str(i),
                fmt_clock(t.timestamp),
                _truncate(t.model, 22),
                fmt_tokens(_in_tokens(t)),
                fmt_tokens(_out_tokens(t)),
                _cache_hit_str(t.usage),
                _status_str(t),
                fmt_duration_ms(t.duration_ms),
                key=t.request_id,
            )


def _in_tokens(t: TurnRecord) -> int:
    if t.usage and t.usage.input_tokens:
        return t.usage.input_tokens
    return t.analysis.total_tokens


def _out_tokens(t: TurnRecord) -> int:
    if t.usage and t.usage.output_tokens:
        return t.usage.output_tokens
    return 0


def _cache_hit_str(usage: TokenUsage | None) -> str:
    if usage is None or usage.input_tokens <= 0:
        return "—"
    hit = usage.cache_read_input_tokens
    return fmt_pct(hit, usage.input_tokens)


def _status_str(t: TurnRecord) -> str:
    if t.error:
        return f"err:{t.status_code}"
    return str(t.status_code)


def _truncate(s: str, width: int) -> str:
    if len(s) <= width:
        return s
    return s[: width - 1] + "…"
