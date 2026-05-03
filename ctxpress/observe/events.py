"""Event types flowing through the in-process bus.

All events are immutable (frozen dataclasses) — TUI can read them concurrently
with the proxy emitting them, no locks required.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    @property
    def cache_hit_ratio(self) -> float:
        total = self.cache_creation_input_tokens + self.cache_read_input_tokens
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


@dataclass(frozen=True)
class RequestEnd(Event):
    request_id: str
    timestamp: float
    duration_ms: float
    status_code: int
    usage: TokenUsage | None = None
    response_text_chars: int = 0
    error: str | None = None
