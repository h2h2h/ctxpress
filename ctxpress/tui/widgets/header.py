"""Top status header — listen / upstream / counts / runtime."""

from __future__ import annotations

import time

from rich.text import Text
from textual.widgets import Static

from ctxpress.tui.format_utils import fmt_relative


class StatusHeader(Static):
    DEFAULT_CSS = """
    StatusHeader {
        height: 3;
        dock: top;
        background: $primary-background;
        color: $text;
        padding: 0 1;
        border: round $primary;
    }
    """

    def __init__(self, *, listen: str, upstream: str) -> None:
        super().__init__("", id="status-header")
        self._listen = listen
        self._upstream = upstream
        self._sessions = 0
        self._turns = 0
        self._started = time.time()

    def update_counts(self, sessions: int, turns: int) -> None:
        self._sessions = sessions
        self._turns = turns
        self._redraw()

    def on_mount(self) -> None:
        self._redraw()
        self.set_interval(1.0, self._redraw)

    def _redraw(self) -> None:
        runtime = fmt_relative(self._started)
        line1 = Text()
        line1.append("● ", style="bold green")
        line1.append("ctxpress", style="bold")
        line1.append("  ·  proxy ", style="dim")
        line1.append(self._listen, style="cyan")
        line1.append(" → ", style="dim")
        line1.append(self._upstream, style="cyan")
        line1.append(f"   ⏱ {runtime} ", style="dim")
        line2 = Text()
        line2.append("Sessions: ", style="dim")
        line2.append(f"{self._sessions}", style="bold")
        line2.append("   Turns total: ", style="dim")
        line2.append(f"{self._turns}", style="bold")
        self.update(Text("\n").join([line1, line2]))
