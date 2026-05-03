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
        height: 9;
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
        self._redraw()

    def on_mount(self) -> None:
        self._redraw()

    def _redraw(self) -> None:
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

        # Trailing meta-info row 1: high-level counts.
        meta = Text()
        meta.append(
            f"  {a.tool_count} tool defs   "
            f"{a.history_message_count} history msgs   "
            f"total {fmt_tokens(a.total_tokens)}",
            style="dim italic",
        )
        lines.append(meta)

        # Trailing meta-info row 2: CC-style sub-buckets — only emit when
        # at least one of them is non-zero so the panel doesn't get noisy
        # for plain OpenAI Chat traffic.
        sub = self._sub_breakdown_line(a)
        if sub is not None:
            lines.append(sub)
        self.update(Text("\n").join(lines))

    @staticmethod
    def _sub_breakdown_line(a: PayloadAnalysis) -> Text | None:
        chunks: list[tuple[str, str, str]] = []  # (label, value, style)
        if a.mcp_tool_count:
            chunks.append(
                (
                    "MCP",
                    f"{a.mcp_tool_count}t {fmt_tokens(a.mcp_tool_tokens)}",
                    "magenta",
                )
            )
        if a.system_reminder_count:
            chunks.append(
                (
                    "<reminder>",
                    f"{a.system_reminder_count}× {fmt_tokens(a.system_reminder_tokens)}",
                    "magenta",
                )
            )
        if a.tool_use_block_count:
            chunks.append(
                (
                    "tool_use",
                    f"{a.tool_use_block_count}× {fmt_tokens(a.tool_use_tokens)}",
                    "yellow",
                )
            )
        if a.tool_result_block_count:
            chunks.append(
                (
                    "tool_result",
                    f"{a.tool_result_block_count}× {fmt_tokens(a.tool_result_tokens)}",
                    "cyan",
                )
            )
        if not chunks:
            return None
        line = Text("  ", style="dim")
        for i, (label, value, style) in enumerate(chunks):
            if i:
                line.append("  ·  ", style="dim")
            line.append(f"{label} ", style=style)
            line.append(value, style="dim")
        return line
