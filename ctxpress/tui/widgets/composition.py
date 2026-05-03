"""Per-turn context composition: system / tools / history / current."""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static

from ctxpress.observe.events import PayloadAnalysis
from ctxpress.tui.format_utils import fmt_pct, fmt_tokens, horizontal_bar

_LABELS = (
    ("System Prompt   ", "system_tokens", "magenta"),
    ("Tool Definitions", "tool_definitions_tokens", "blue"),
    ("History Messages", "history_messages_tokens", "cyan"),
    ("Current Message ", "current_message_tokens", "green"),
)

_BAR_WIDTH = 28


class CompositionPanel(Static):
    DEFAULT_CSS = """
    CompositionPanel {
        height: 8;
        border: round $primary;
        padding: 0 1;
    }
    """

    def __init__(self) -> None:
        super().__init__("", id="composition-panel")
        self.border_title = "Composition"
        self._analysis: PayloadAnalysis | None = None

    def update_analysis(self, analysis: PayloadAnalysis | None) -> None:
        self._analysis = analysis
        self._render()

    def on_mount(self) -> None:
        self._render()

    def _render(self) -> None:
        a = self._analysis
        if a is None or a.total_tokens == 0:
            self.update(Text("Waiting for first request…", style="dim"))
            return
        total = max(1, a.total_tokens)
        lines: list[Text] = []
        for label, attr, colour in _LABELS:
            value = getattr(a, attr)
            bar = horizontal_bar(value, total, width=_BAR_WIDTH)
            line = Text()
            line.append(f"{label}  ", style="bold")
            line.append(bar, style=colour)
            line.append(f"  {fmt_tokens(value):>7}", style="bold")
            line.append(f"  {fmt_pct(value, total):>6}", style="dim")
            lines.append(line)

        # Trailing meta-info row.
        meta = Text()
        meta.append(
            f"  {a.tool_count} tool defs   "
            f"{a.history_message_count} history msgs   "
            f"total {fmt_tokens(a.total_tokens)}",
            style="dim italic",
        )
        lines.append(meta)
        self.update(Text("\n").join(lines))
