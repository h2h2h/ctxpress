"""SSE bypass parser & usage accumulator.

The proxy forwards upstream bytes verbatim to the client. In parallel, this
module parses the same byte stream just to extract:
  * Anthropic / OpenAI usage deltas (input/output/cache tokens)
  * Cumulative response text length (NOT content — privacy)

Parser is deliberately lenient: any malformed event is silently skipped.
A failure here must NEVER affect what the client sees.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass

from ctxpress.observe.events import TokenUsage


@dataclass
class _SSEEvent:
    event: str
    data: bytes


class SSEParser:
    """Incremental SSE parser. Feed raw chunks, get back parsed events."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, chunk: bytes) -> Iterator[_SSEEvent]:
        if chunk:
            self._buf.extend(chunk)

        while True:
            sep, sep_len = _find_event_boundary(self._buf)
            if sep == -1:
                return
            block = bytes(self._buf[:sep])
            del self._buf[: sep + sep_len]
            ev = _parse_block(block)
            if ev is not None:
                yield ev


def _find_event_boundary(buf: bytearray) -> tuple[int, int]:
    # SSE spec: events end with a blank line. Accept both \n\n and \r\n\r\n.
    idx = buf.find(b"\n\n")
    idx_crlf = buf.find(b"\r\n\r\n")
    if idx == -1 and idx_crlf == -1:
        return -1, 0
    if idx == -1:
        return idx_crlf, 4
    if idx_crlf == -1:
        return idx, 2
    if idx_crlf < idx:
        return idx_crlf, 4
    return idx, 2


def _parse_block(block: bytes) -> _SSEEvent | None:
    event = ""
    data_lines: list[bytes] = []
    for raw_line in block.split(b"\n"):
        line = raw_line.rstrip(b"\r")
        if not line:
            continue
        if line.startswith(b":"):
            # Comment
            continue
        if line.startswith(b"event:"):
            event = line[len(b"event:") :].strip().decode("utf-8", "replace")
        elif line.startswith(b"data:"):
            payload = line[len(b"data:") :]
            if payload.startswith(b" "):
                payload = payload[1:]
            data_lines.append(payload)
    if not data_lines and not event:
        return None
    return _SSEEvent(event=event, data=b"\n".join(data_lines))


# ---------------------------------------------------------------------------
# UsageAccumulator: format-aware extraction of usage + response text length.
# ---------------------------------------------------------------------------


_RESPONSE_PREVIEW_MAX_CHARS = 500
_RESPONSE_TEXT_MAX_CHARS = 200_000


class UsageAccumulator:
    def __init__(
        self,
        format_name: str,
        *,
        response_text_max_chars: int = _RESPONSE_TEXT_MAX_CHARS,
    ) -> None:
        self._fmt = format_name
        self._response_text_max_chars = max(0, int(response_text_max_chars))
        self._anthropic_input = 0
        self._output = 0
        self._cache_create = 0
        self._cache_read = 0
        self._text_chars = 0
        self._preview_buf: list[str] = []
        self._preview_len = 0
        self._response_buf: list[str] = []
        self._response_len = 0
        self._response_truncated = False
        self._tool_call_keys: set[str] = set()
        self._tool_names: set[str] = set()
        # OpenAI-compatible raw fields — deferred until snapshot().
        self._oai_prompt_total = 0
        self._oai_cache_hit = 0
        self._oai_cache_miss: int | None = None

    def feed_event(self, ev: _SSEEvent) -> None:
        if not ev.data:
            return
        try:
            obj = json.loads(ev.data)
        except (ValueError, json.JSONDecodeError):
            return
        if not isinstance(obj, dict):
            return
        if self._fmt == "anthropic":
            self._feed_anthropic(ev.event, obj)
        elif self._fmt == "openai-chat":
            self._feed_openai_chat(obj)

    def feed_full_response(self, body: dict) -> None:
        if not isinstance(body, dict):
            return
        if self._fmt == "anthropic":
            self._merge_anthropic_usage(body.get("usage"))
            content = body.get("content")
            if isinstance(content, list):
                for index, blk in enumerate(content):
                    if isinstance(blk, dict) and blk.get("type") == "text":
                        text = blk.get("text", "") or ""
                        self._text_chars += len(text)
                        self._capture_text(text)
                    elif isinstance(blk, dict) and blk.get("type") == "tool_use":
                        self._capture_tool_call(
                            str(blk.get("id") or index),
                            str(blk.get("name") or ""),
                        )
        elif self._fmt == "openai-chat":
            self._merge_openai_usage(body.get("usage"))
            choices = body.get("choices")
            if isinstance(choices, list):
                for c in choices:
                    if not isinstance(c, dict):
                        continue
                    msg = c.get("message") or {}
                    content = msg.get("content")
                    if isinstance(content, str):
                        self._text_chars += len(content)
                        self._capture_text(content)
                    self._capture_openai_tool_calls(msg.get("tool_calls"))

    # ----------------------------------------------------------- anthropic

    def _feed_anthropic(self, event_type: str, obj: dict) -> None:
        msg = obj.get("message")
        if isinstance(msg, dict):
            self._merge_anthropic_usage(msg.get("usage"))
        self._merge_anthropic_usage(obj.get("usage"))
        content_block = obj.get("content_block")
        if isinstance(content_block, dict) and content_block.get("type") == "tool_use":
            self._capture_tool_call(
                str(content_block.get("id") or ""),
                str(content_block.get("name") or ""),
            )
        delta = obj.get("delta")
        if isinstance(delta, dict):
            t = delta.get("text")
            if isinstance(t, str):
                self._text_chars += len(t)
                self._capture_text(t)

    def _merge_anthropic_usage(self, usage) -> None:
        if not isinstance(usage, dict):
            return
        if (v := usage.get("input_tokens")) is not None:
            self._anthropic_input = max(self._anthropic_input, _as_int(v))
        if (v := usage.get("output_tokens")) is not None:
            self._output = max(self._output, _as_int(v))
        if (v := usage.get("cache_creation_input_tokens")) is not None:
            self._cache_create = max(self._cache_create, _as_int(v))
        if (v := usage.get("cache_read_input_tokens")) is not None:
            self._cache_read = max(self._cache_read, _as_int(v))

    # ----------------------------------------------------------- openai

    def _feed_openai_chat(self, obj: dict) -> None:
        choices = obj.get("choices")
        if isinstance(choices, list):
            for c in choices:
                if not isinstance(c, dict):
                    continue
                delta = c.get("delta") or {}
                content = delta.get("content")
                if isinstance(content, str):
                    self._text_chars += len(content)
                    self._capture_text(content)
                self._capture_openai_tool_calls(delta.get("tool_calls"))
        self._merge_openai_usage(obj.get("usage"))

    def _merge_openai_usage(self, usage) -> None:
        if not isinstance(usage, dict):
            return
        if (v := usage.get("prompt_tokens")) is not None:
            self._oai_prompt_total = max(self._oai_prompt_total, _as_int(v))
        if (v := usage.get("completion_tokens")) is not None:
            self._output = max(self._output, _as_int(v))
        # DeepSeek-style explicit cache miss/hit.
        miss = usage.get("prompt_cache_miss_tokens")
        if miss is not None:
            self._oai_cache_miss = max(self._oai_cache_miss or 0, _as_int(miss))
        hit = usage.get("prompt_cache_hit_tokens")
        if hit is not None:
            self._oai_cache_hit = max(self._oai_cache_hit, _as_int(hit))
        # OpenAI-style prompt_tokens_details.cached_tokens.
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            cached = details.get("cached_tokens")
            if cached is not None:
                self._oai_cache_hit = max(self._oai_cache_hit, _as_int(cached))

    # ----------------------------------------------------------- finalize

    def snapshot(self) -> TokenUsage:
        if self._fmt == "openai-chat":
            input_tokens = self._resolve_openai_input()
            cache_read = self._oai_cache_hit
        else:
            input_tokens = self._anthropic_input
            cache_read = self._cache_read
        return TokenUsage(
            input_tokens=input_tokens,
            output_tokens=self._output,
            cache_creation_input_tokens=self._cache_create,
            cache_read_input_tokens=cache_read,
        )

    def _resolve_openai_input(self) -> int:
        if self._oai_cache_miss is not None:
            return self._oai_cache_miss
        if self._oai_prompt_total > 0 and self._oai_cache_hit > 0:
            return max(self._oai_prompt_total - self._oai_cache_hit, 0)
        return self._oai_prompt_total

    @property
    def text_chars(self) -> int:
        return self._text_chars

    @property
    def preview(self) -> str:
        # Buffered as separate fragments to avoid quadratic concat in hot path.
        return "".join(self._preview_buf)

    @property
    def response_text(self) -> str:
        return "".join(self._response_buf)

    @property
    def response_text_truncated(self) -> bool:
        return self._response_truncated

    @property
    def tool_call_count(self) -> int:
        return len(self._tool_call_keys)

    @property
    def tool_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tool_names))

    def _capture_tool_call(self, key: str, name: str = "") -> None:
        key = key.strip() or f"tool:{len(self._tool_call_keys)}"
        self._tool_call_keys.add(key)
        if name.strip():
            self._tool_names.add(name.strip())

    def _capture_openai_tool_calls(self, tool_calls: object) -> None:
        if not isinstance(tool_calls, list):
            return
        for index, call in enumerate(tool_calls):
            if not isinstance(call, dict):
                continue
            function = call.get("function")
            name = str(function.get("name") or "") if isinstance(function, dict) else ""
            self._capture_tool_call(str(call.get("id") or index), name)

    def _capture_text(self, fragment: str) -> None:
        self._capture_preview(fragment)
        self._capture_response_text(fragment)

    def _capture_preview(self, fragment: str) -> None:
        if self._preview_len >= _RESPONSE_PREVIEW_MAX_CHARS or not fragment:
            return
        remaining = _RESPONSE_PREVIEW_MAX_CHARS - self._preview_len
        if len(fragment) <= remaining:
            self._preview_buf.append(fragment)
            self._preview_len += len(fragment)
        else:
            self._preview_buf.append(fragment[:remaining])
            self._preview_len += remaining

    def _capture_response_text(self, fragment: str) -> None:
        if not fragment:
            return
        if self._response_text_max_chars <= 0:
            self._response_truncated = True
            return
        if self._response_len >= self._response_text_max_chars:
            self._response_truncated = True
            return
        remaining = self._response_text_max_chars - self._response_len
        if len(fragment) <= remaining:
            self._response_buf.append(fragment)
            self._response_len += len(fragment)
        else:
            self._response_buf.append(fragment[:remaining])
            self._response_len += remaining
            self._response_truncated = True


def _as_int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0
