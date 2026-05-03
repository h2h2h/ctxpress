"""Prompt cache hit/miss summary for the latest turn."""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static

from ctxpress.observe.events import CacheHint, TokenUsage
from ctxpress.tui.format_utils import fmt_pct, fmt_tokens, horizontal_bar


class CachePanel(Static):
    DEFAULT_CSS = """
    CachePanel {
        height: 5;
        border: round $primary;
        padding: 0 1;
    }
    """

    def __init__(self) -> None:
        super().__init__("", id="cache-panel")
        self.border_title = "Prompt Cache"
        self._usage: TokenUsage | None = None
        self._hint = CacheHint()

    def update_usage(self, usage: TokenUsage | None, hint: CacheHint) -> None:
        self._usage = usage
        self._hint = hint
        self._redraw()

    def on_mount(self) -> None:
        self._redraw()

    def _redraw(self) -> None:
        u = self._usage
        if u is None:
            line = Text()
            line.append(
                "No usage reported yet. ",
                style="dim",
            )
            if self._hint.expects_cache:
                line.append(
                    f"(client set {self._hint.breakpoints} cache_control "
                    "breakpoints)",
                    style="cyan dim",
                )
            self.update(line)
            return

        # Anthropic accounting: input_tokens is the *fresh* (uncached) input.
        # Cache creation and cache read are reported separately. The total
        # prompt size is the sum of all three.
        hit = u.cache_read_input_tokens
        create = u.cache_creation_input_tokens
        fresh = u.input_tokens
        total_in = max(1, hit + create + fresh)

        bar_hit = horizontal_bar(hit, total_in, width=24)
        bar_create = horizontal_bar(create, total_in, width=24)
        bar_miss = horizontal_bar(fresh, total_in, width=24)

        l1 = Text()
        l1.append("✓ Hit    ", style="bold green")
        l1.append(bar_hit, style="green")
        l1.append(f"  {fmt_tokens(hit):>7}  {fmt_pct(hit, total_in):>6}")

        l2 = Text()
        l2.append("⊕ Create ", style="bold yellow")
        l2.append(bar_create, style="yellow")
        l2.append(
            f"  {fmt_tokens(create):>7}  {fmt_pct(create, total_in):>6}"
        )

        l3 = Text()
        l3.append("✗ Fresh  ", style="bold red")
        l3.append(bar_miss, style="red")
        l3.append(f"  {fmt_tokens(fresh):>7}  {fmt_pct(fresh, total_in):>6}")

        self.update(Text("\n").join([l1, l2, l3]))
