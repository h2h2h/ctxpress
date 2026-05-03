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
        # Cache of the request_ids currently rendered (most-recent-first).
        # Used so that the periodic TUI refresh can skip the expensive
        # clear+re-add (which also resets the row cursor and prevented users
        # from navigating past the first row).
        self._turn_ids: tuple[str, ...] = ()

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

        new_ids = tuple(t.request_id for t in reversed(turns))
        if new_ids == self._turn_ids:
            # No change — nothing to repaint, and (importantly) we leave the
            # user's row cursor where it is.
            return

        # Save the request_id under the cursor so we can restore it after
        # rebuild — even if a new turn just arrived and shifted everything
        # down by one row.
        previously_selected = self._cursor_request_id()

        self.clear()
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
        self._turn_ids = new_ids

        if previously_selected and previously_selected in new_ids:
            try:
                self.move_cursor(
                    row=new_ids.index(previously_selected), animate=False
                )
            except Exception:
                pass

    def _cursor_request_id(self) -> str | None:
        if self.row_count == 0:
            return None
        try:
            row = self.cursor_row or 0
            key = self.coordinate_to_cell_key((row, 0)).row_key
            return key.value
        except Exception:
            return None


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
