"""Per-turn inspector modal.

Shows full breakdown of a single TurnRecord:
  - request meta (format / model / streaming / status / latency)
  - token composition with cache_control flags per message
  - per-message preview (200 chars, no full content)

Esc closes the modal.
"""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from ctxpress.observe.events import MessageBreakdown
from ctxpress.store.memory import TurnRecord
from ctxpress.tui.format_utils import (
    fmt_clock,
    fmt_duration_ms,
    fmt_pct,
    fmt_tokens,
)


class TurnInspector(ModalScreen[None]):
    DEFAULT_CSS = """
    TurnInspector {
        align: center middle;
    }
    TurnInspector > VerticalScroll {
        width: 110;
        max-width: 90%;
        height: 80%;
        background: $panel;
        border: thick $primary;
        padding: 1 2;
    }
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Close"),
        Binding("q", "dismiss", "Close"),
    ]

    def __init__(self, turn: TurnRecord) -> None:
        super().__init__()
        self._turn = turn

    def compose(self) -> ComposeResult:
        yield VerticalScroll(Static(_render(self._turn), id="inspector-body"))

    def action_dismiss(self) -> None:  # type: ignore[override]
        self.dismiss(None)


def _render(t: TurnRecord) -> Text:
    out = Text()
    # ---- header ----
    out.append("─ Inspector · ", style="bold")
    out.append(f"{t.format}/{t.model or '?'}\n", style="cyan bold")
    out.append(
        f"  request_id: {t.request_id}    {fmt_clock(t.timestamp)}    "
        f"{fmt_duration_ms(t.duration_ms)}\n",
        style="dim",
    )
    out.append(
        f"  status: {t.status_code}    streaming: {t.is_streaming}    "
        f"upstream: {t.upstream_url}\n\n",
        style="dim",
    )
    if t.error:
        out.append(f"  error: {t.error}\n\n", style="red")

    # ---- composition summary ----
    a = t.analysis
    total = max(1, a.total_tokens)
    out.append("Token composition\n", style="bold")
    for label, value in (
        ("System Prompt   ", a.system_tokens),
        ("Tool Definitions", a.tool_definitions_tokens),
        ("History Messages", a.history_messages_tokens),
        ("Current Message ", a.current_message_tokens),
    ):
        out.append(
            f"  {label}  {fmt_tokens(value):>8}  "
            f"({fmt_pct(value, total):>6})\n"
        )
    out.append(
        f"  Tools defs: {a.tool_count}    "
        f"History msgs: {a.history_message_count}    "
        f"Total: {fmt_tokens(a.total_tokens)}\n",
        style="dim",
    )

    # ---- usage from upstream ----
    if t.usage is not None:
        u = t.usage
        out.append("\nUpstream usage\n", style="bold")
        out.append(
            f"  input:  {fmt_tokens(u.input_tokens):>8}    "
            f"output: {fmt_tokens(u.output_tokens):>8}\n"
        )
        out.append(
            f"  cache_read: {fmt_tokens(u.cache_read_input_tokens):>8}    "
            f"cache_create: {fmt_tokens(u.cache_creation_input_tokens):>8}    "
            f"hit ratio: {u.cache_hit_ratio*100:.1f}%\n"
        )
    else:
        out.append("\nUpstream usage: not reported\n", style="dim italic")

    out.append(f"\nResponse text length: {t.response_chars} chars\n", style="dim")

    # ---- per-message ----
    out.append("\nMessages\n", style="bold")
    if not a.per_message:
        out.append("  (none)\n", style="dim")
    else:
        for i, m in enumerate(a.per_message):
            out.append(_render_message(i, m))
    return out


def _render_message(idx: int, m: MessageBreakdown) -> Text:
    line = Text()
    line.append(f"  [{idx:>2}] ", style="dim")
    line.append(f"{m.role:>9} ", style="bold")
    line.append(f"{fmt_tokens(m.tokens):>7}t ", style="cyan")
    if m.has_cache_control:
        line.append("[cache] ", style="green")
    if m.block_kinds and m.block_kinds != ("text",):
        kinds = ",".join(m.block_kinds)
        line.append(f"({kinds}) ", style="magenta")
    preview = m.preview if m.preview else "<empty>"
    line.append(preview, style="dim")
    line.append("\n")
    return line
