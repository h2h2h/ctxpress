"""Event types flowing through the in-process bus.

All events are immutable (frozen dataclasses) — TUI can read them concurrently
with the proxy emitting them, no locks required.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    @property
    def cache_hit_ratio(self) -> float:
        total = self.input_tokens + self.cache_creation_input_tokens + self.cache_read_input_tokens
        if total <= 0:
            return 0.0
        return self.cache_read_input_tokens / total


@dataclass(frozen=True)
class MessageBreakdown:
    role: str
    tokens: int
    char_length: int
    has_cache_control: bool
    preview: str  # first ~200 chars, newlines stripped
    block_kinds: tuple[str, ...] = ()  # e.g. ("text",) or ("tool_use", "text")
    # CC injects metadata as user messages whose body starts with
    # `<system-reminder>` (CLAUDE.md, current date, skill list, MCP delta,
    # memory prefetch results, …). Treat them as a distinct sub-category so
    # the inspector and composition panel can highlight them.
    is_system_reminder: bool = False


@dataclass(frozen=True)
class SystemBlockBreakdown:
    """One element of a multi-block `system` array (Anthropic shape)."""

    index: int
    tokens: int
    char_length: int
    has_cache_control: bool
    preview: str


@dataclass(frozen=True)
class ToolBreakdown:
    name: str
    tokens: int
    has_cache_control: bool
    is_mcp: bool  # CC convention: MCP-installed tools have names like "mcp__..."


@dataclass(frozen=True)
class CacheHint:
    """How many cache_control breakpoints exist in the request body.

    A non-zero count means the client is asking the upstream for prompt-cache
    behavior. This drives the TUI cache panel display.
    """

    breakpoints: int = 0
    expects_cache: bool = False


@dataclass(frozen=True)
class PayloadAnalysis:
    """Static analysis of an inbound request body."""

    total_tokens: int
    system_tokens: int
    tool_definitions_tokens: int
    history_messages_tokens: int
    current_message_tokens: int
    history_message_count: int
    per_message: tuple[MessageBreakdown, ...] = ()
    cache_hint: CacheHint = field(default_factory=CacheHint)
    tool_count: int = 0

    # Sub-category accounting — fully describable as "what's inside the
    # already-counted buckets". Lets the inspector show the granular
    # CC-style breakdown (system-reminders, MCP tools, tool_use vs
    # tool_result blocks within messages, …) without re-parsing the body.
    system_blocks: tuple[SystemBlockBreakdown, ...] = ()
    tools: tuple[ToolBreakdown, ...] = ()
    mcp_tool_count: int = 0
    mcp_tool_tokens: int = 0
    system_reminder_count: int = 0
    system_reminder_tokens: int = 0
    tool_use_block_count: int = 0
    tool_use_tokens: int = 0
    tool_result_block_count: int = 0
    tool_result_tokens: int = 0


class Event:
    """Marker base class for events emitted on the bus."""


@dataclass(frozen=True)
class RequestStart(Event):
    request_id: str
    timestamp: float
    session_id: str
    upstream_url: str
    format: str
    model: str
    is_streaming: bool
    payload_analysis: PayloadAnalysis
    raw_body: dict | None = None


@dataclass(frozen=True)
class RequestEnd(Event):
    request_id: str
    timestamp: float
    duration_ms: float
    status_code: int
    usage: TokenUsage | None = None
    response_text_chars: int = 0
    response_text: str = ""
    response_text_truncated: bool = False
    response_preview: str = ""  # first ~500 chars of assistant text, for inspector
    response_tool_call_count: int = 0
    response_tool_names: tuple[str, ...] = ()
    error: str | None = None


@dataclass(frozen=True)
class SummaryStatusUpdated(Event):
    request_id: str
    session_id: str
    atom_id: str
    content_hash: str
    model_key: str
    status: Literal["missing", "queued", "running", "ready", "stale", "error", "unavailable"]
    source: Literal["cache", "eager", "on_demand", "config"]
    timestamp: float
    summary_text: str | None = None
    error: str | None = None
