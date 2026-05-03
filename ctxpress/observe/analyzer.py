"""Payload analyzer.

Given a parsed request body and its format adapter, produces a PayloadAnalysis
with token-level breakdown of system / tools / history / current message,
plus per-message detail and cache_control hints.

Pure functions — no I/O, no state. Safe to call from anywhere.
"""

from __future__ import annotations

import json

from ctxpress.observe.events import (
    CacheHint,
    MessageBreakdown,
    PayloadAnalysis,
)
from ctxpress.observe.tokens import TokenCounter, message_to_text
from ctxpress.proxy.formats.base import PayloadFormat

_PREVIEW_LEN = 200


class PayloadAnalyzer:
    def __init__(self, counter: TokenCounter) -> None:
        self._counter = counter

    # ------------------------------------------------------------------ public

    def analyze(self, body: dict, fmt: PayloadFormat) -> PayloadAnalysis:
        system_text = fmt.extract_system(body) or ""
        tools = fmt.extract_tools(body)
        messages = fmt.extract_messages(body)

        system_tokens = self._counter.count_text(system_text)

        tool_count = len(tools)
        tool_definitions_tokens = sum(self._tool_tokens(t) for t in tools)

        per_msg: list[MessageBreakdown] = []
        sys_role = fmt.system_message_role()
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            # For OpenAI-style formats, role==system was already captured in
            # `system_text`; don't double-count.
            if sys_role and msg.get("role") == sys_role:
                continue
            text, kinds = message_to_text(msg)
            tokens = self._counter.count_text(text)
            preview = (
                text[:_PREVIEW_LEN].replace("\n", " ").replace("\r", " ")
                if text
                else ""
            )
            per_msg.append(
                MessageBreakdown(
                    role=str(msg.get("role", "unknown")),
                    tokens=tokens,
                    char_length=len(text),
                    has_cache_control=self._has_cache_control(msg),
                    preview=preview,
                    block_kinds=kinds,
                )
            )

        # "Current" = last user message in the list. Everything else is history.
        current_idx = self._last_user_index(per_msg)
        current_tokens = (
            per_msg[current_idx].tokens if current_idx is not None else 0
        )
        history_tokens = sum(
            m.tokens for i, m in enumerate(per_msg) if i != current_idx
        )
        history_count = len(per_msg) - (1 if current_idx is not None else 0)

        cache_hint = self._scan_cache_hint(body, fmt, system_text)

        total = (
            system_tokens
            + tool_definitions_tokens
            + history_tokens
            + current_tokens
        )

        return PayloadAnalysis(
            total_tokens=total,
            system_tokens=system_tokens,
            tool_definitions_tokens=tool_definitions_tokens,
            history_messages_tokens=history_tokens,
            current_message_tokens=current_tokens,
            history_message_count=history_count,
            per_message=tuple(per_msg),
            cache_hint=cache_hint,
            tool_count=tool_count,
        )

    # ----------------------------------------------------------- internals

    def _tool_tokens(self, tool: dict) -> int:
        # Tool descriptions add up surprisingly fast (CC ships ~14 tools at
        # ~12K tokens). Estimate from a stable JSON projection.
        try:
            payload = json.dumps(tool, ensure_ascii=False, sort_keys=False)
        except (TypeError, ValueError):
            payload = str(tool)
        return self._counter.count_text(payload)

    @staticmethod
    def _last_user_index(per_msg: list[MessageBreakdown]) -> int | None:
        for i in range(len(per_msg) - 1, -1, -1):
            if per_msg[i].role == "user":
                return i
        return None

    @staticmethod
    def _has_cache_control(msg: dict) -> bool:
        if msg.get("cache_control"):
            return True
        content = msg.get("content")
        if isinstance(content, list):
            for blk in content:
                if isinstance(blk, dict) and blk.get("cache_control"):
                    return True
        return False

    def _scan_cache_hint(
        self, body: dict, fmt: PayloadFormat, system_text: str
    ) -> CacheHint:
        breakpoints = 0

        # System (Anthropic): top-level system list with cache_control.
        sys = body.get("system")
        if isinstance(sys, list):
            for blk in sys:
                if isinstance(blk, dict) and blk.get("cache_control"):
                    breakpoints += 1

        # Tools (Anthropic): each tool may carry cache_control.
        for tool in fmt.extract_tools(body):
            if isinstance(tool, dict) and tool.get("cache_control"):
                breakpoints += 1

        # Messages: any block with cache_control.
        for msg in fmt.extract_messages(body):
            if not isinstance(msg, dict):
                continue
            if msg.get("cache_control"):
                breakpoints += 1
                continue
            content = msg.get("content")
            if isinstance(content, list):
                for blk in content:
                    if isinstance(blk, dict) and blk.get("cache_control"):
                        breakpoints += 1

        return CacheHint(breakpoints=breakpoints, expects_cache=breakpoints > 0)
