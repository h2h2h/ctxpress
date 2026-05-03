"""Per-turn inspector modal.

Shows the full breakdown of a single TurnRecord:
  - request meta (format / model / streaming / status / latency)
  - system prompt block-by-block (each with cache_control flag + preview)
  - tool definitions split into MCP vs built-in
  - message stats (system-reminders / tool_use / tool_result counts)
  - per-message preview (200 chars, no full content stored)
  - assistant response preview (first ~500 chars captured during streaming)

Esc closes the modal.

This view is the answer to "show me CC's full context": every piece the
client packed into the request is visible here, with token-level
accounting matching the buckets described in
how-claude-code-works/docs/03-context-engineering.md.
"""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from ctxpress.observe.events import (
    MessageBreakdown,
    PayloadAnalysis,
    SystemBlockBreakdown,
    ToolBreakdown,
)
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
        width: 120;
        max-width: 95%;
        height: 90%;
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
    _render_header(out, t)
    _render_summary(out, t.analysis)
    _render_system_blocks(out, t.analysis)
    _render_tools(out, t.analysis)
    _render_message_stats(out, t.analysis)
    _render_per_message(out, t.analysis)
    _render_response(out, t)
    return out


# ---------------------------------------------------------------------- header


def _render_header(out: Text, t: TurnRecord) -> None:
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


# --------------------------------------------------------------------- summary


def _render_summary(out: Text, a: PayloadAnalysis) -> None:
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
        f"  Tools defs: {a.tool_count}   "
        f"History msgs: {a.history_message_count}   "
        f"Total: {fmt_tokens(a.total_tokens)}\n",
        style="dim",
    )


# --------------------------------------------------------- system / tools / msg


def _render_system_blocks(out: Text, a: PayloadAnalysis) -> None:
    if not a.system_blocks:
        return
    out.append("\nSystem prompt blocks\n", style="bold")
    for blk in a.system_blocks:
        out.append(_render_system_block(blk))


def _render_system_block(blk: SystemBlockBreakdown) -> Text:
    line = Text()
    line.append(f"  [{blk.index:>2}] ", style="dim")
    line.append(f"{fmt_tokens(blk.tokens):>7}t ", style="cyan")
    if blk.has_cache_control:
        line.append("[cache] ", style="green")
    preview = blk.preview if blk.preview else "<empty>"
    line.append(preview, style="dim")
    line.append("\n")
    return line


def _render_tools(out: Text, a: PayloadAnalysis) -> None:
    if not a.tools:
        return
    builtin_count = a.tool_count - a.mcp_tool_count
    builtin_tokens = a.tool_definitions_tokens - a.mcp_tool_tokens
    out.append("\nTools\n", style="bold")
    out.append(
        f"  Built-in:  {builtin_count:>3} tools  {fmt_tokens(builtin_tokens):>8}\n"
    )
    out.append(
        f"  MCP:       {a.mcp_tool_count:>3} tools  {fmt_tokens(a.mcp_tool_tokens):>8}\n"
    )
    # Show top-N tools by token usage.
    ranked = sorted(a.tools, key=lambda t: -t.tokens)[:8]
    for tool in ranked:
        out.append(_render_tool_row(tool))
    if len(a.tools) > 8:
        out.append(f"  …  {len(a.tools) - 8} more tool(s)\n", style="dim")


def _render_tool_row(tool: ToolBreakdown) -> Text:
    line = Text()
    line.append("    ", style="dim")
    line.append(f"{fmt_tokens(tool.tokens):>7}t ", style="cyan")
    if tool.has_cache_control:
        line.append("[cache] ", style="green")
    if tool.is_mcp:
        line.append("[mcp]   ", style="magenta")
    line.append(tool.name, style="bold")
    line.append("\n")
    return line


def _render_message_stats(out: Text, a: PayloadAnalysis) -> None:
    if not a.per_message and not a.system_reminder_count:
        return
    out.append("\nMessage subtotals\n", style="bold")
    out.append(
        f"  <system-reminder>  {a.system_reminder_count:>3} msg   "
        f"{fmt_tokens(a.system_reminder_tokens):>8}\n",
        style="magenta",
    )
    out.append(
        f"  tool_use blocks    {a.tool_use_block_count:>3} blk   "
        f"{fmt_tokens(a.tool_use_tokens):>8}\n",
        style="yellow",
    )
    out.append(
        f"  tool_result blocks {a.tool_result_block_count:>3} blk   "
        f"{fmt_tokens(a.tool_result_tokens):>8}\n",
        style="cyan",
    )


def _render_per_message(out: Text, a: PayloadAnalysis) -> None:
    out.append("\nMessages\n", style="bold")
    if not a.per_message:
        out.append("  (none)\n", style="dim")
        return
    for i, m in enumerate(a.per_message):
        out.append(_render_message(i, m))


def _render_message(idx: int, m: MessageBreakdown) -> Text:
    line = Text()
    line.append(f"  [{idx:>2}] ", style="dim")
    line.append(f"{m.role:>9} ", style="bold")
    line.append(f"{fmt_tokens(m.tokens):>7}t ", style="cyan")
    if m.is_system_reminder:
        line.append("[reminder] ", style="magenta")
    if m.has_cache_control:
        line.append("[cache] ", style="green")
    if m.block_kinds and m.block_kinds != ("text",):
        kinds = ",".join(m.block_kinds)
        line.append(f"({kinds}) ", style="dim")
    preview = m.preview if m.preview else "<empty>"
    line.append(preview, style="dim")
    line.append("\n")
    return line


# -------------------------------------------------------------------- response


def _render_response(out: Text, t: TurnRecord) -> None:
    out.append("\n", style="dim")
    out.append("Response\n", style="bold")
    if t.usage is not None:
        u = t.usage
        out.append(
            f"  output: {fmt_tokens(u.output_tokens):>8}    "
            f"input: {fmt_tokens(u.input_tokens):>8}    "
            f"cache_read: {fmt_tokens(u.cache_read_input_tokens):>8}    "
            f"cache_create: {fmt_tokens(u.cache_creation_input_tokens):>8}\n",
            style="dim",
        )
    else:
        out.append("  upstream usage not reported\n", style="dim italic")
    out.append(f"  text length: {t.response_chars} chars\n", style="dim")
    if t.response_preview:
        out.append("  preview:\n", style="dim")
        for line in _wrap_response(t.response_preview, width=110):
            out.append(f"    {line}\n")
        if t.response_chars > len(t.response_preview):
            out.append(
                f"    … (+{t.response_chars - len(t.response_preview)} more chars)\n",
                style="dim italic",
            )
    else:
        out.append("  (no response preview captured)\n", style="dim italic")


def _wrap_response(text: str, *, width: int) -> list[str]:
    out: list[str] = []
    for source_line in text.splitlines() or [text]:
        if not source_line:
            out.append("")
            continue
        line = source_line
        while len(line) > width:
            out.append(line[:width])
            line = line[width:]
        out.append(line)
    return out
