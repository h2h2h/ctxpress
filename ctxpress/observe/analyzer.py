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
    SystemBlockBreakdown,
    ToolBreakdown,
)
from ctxpress.observe.tokens import TokenCounter, message_to_text
from ctxpress.proxy.formats.base import PayloadFormat

_PREVIEW_LEN = 200
_SYSTEM_BLOCK_PREVIEW_LEN = 160
_SYSTEM_REMINDER_OPEN = "<system-reminder>"
_MCP_TOOL_PREFIX = "mcp__"


class PayloadAnalyzer:
    def __init__(self, counter: TokenCounter) -> None:
        self._counter = counter

    # ------------------------------------------------------------------ public

    def analyze(self, body: dict, fmt: PayloadFormat) -> PayloadAnalysis:
        # ------- system -------
        system_blocks_raw = self._extract_system_blocks(body, fmt)
        system_blocks: list[SystemBlockBreakdown] = []
        system_text_total = 0
        for idx, (text, has_cache) in enumerate(system_blocks_raw):
            tokens = self._counter.count_text(text)
            system_text_total += tokens
            system_blocks.append(
                SystemBlockBreakdown(
                    index=idx,
                    tokens=tokens,
                    char_length=len(text),
                    has_cache_control=has_cache,
                    preview=_preview(text, _SYSTEM_BLOCK_PREVIEW_LEN),
                )
            )

        # ------- tools -------
        tool_descs: list[ToolBreakdown] = []
        tool_definitions_tokens = 0
        mcp_tool_count = 0
        mcp_tool_tokens = 0
        for tool in fmt.extract_tools(body):
            t_breakdown = self._tool_breakdown(tool)
            tool_descs.append(t_breakdown)
            tool_definitions_tokens += t_breakdown.tokens
            if t_breakdown.is_mcp:
                mcp_tool_count += 1
                mcp_tool_tokens += t_breakdown.tokens

        # ------- messages -------
        per_msg: list[MessageBreakdown] = []
        sys_role = fmt.system_message_role()
        sys_reminder_count = 0
        sys_reminder_tokens = 0
        tool_use_blocks_count = 0
        tool_use_tokens = 0
        tool_result_blocks_count = 0
        tool_result_tokens = 0

        for msg in fmt.extract_messages(body):
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            # OpenAI-style system role is already counted in system_text.
            if sys_role and role == sys_role:
                continue
            text, kinds = message_to_text(msg)
            tokens = self._counter.count_text(text)
            preview = _preview(text, _PREVIEW_LEN)
            is_reminder = _looks_like_system_reminder(text)
            if is_reminder:
                sys_reminder_count += 1
                sys_reminder_tokens += tokens
            # Count tool_use / tool_result blocks (Anthropic block-array shape).
            tu_count, tu_tokens, tr_count, tr_tokens = self._block_subtotals(msg)
            tool_use_blocks_count += tu_count
            tool_use_tokens += tu_tokens
            tool_result_blocks_count += tr_count
            tool_result_tokens += tr_tokens

            per_msg.append(
                MessageBreakdown(
                    role=str(role) if role is not None else "unknown",
                    tokens=tokens,
                    char_length=len(text),
                    has_cache_control=self._has_cache_control(msg),
                    preview=preview,
                    block_kinds=kinds,
                    is_system_reminder=is_reminder,
                )
            )

        # "Current" = last user message (regardless of system-reminder).
        current_idx = self._last_user_index(per_msg)
        current_tokens = (
            per_msg[current_idx].tokens if current_idx is not None else 0
        )
        history_tokens = sum(
            m.tokens for i, m in enumerate(per_msg) if i != current_idx
        )
        history_count = len(per_msg) - (1 if current_idx is not None else 0)

        cache_hint = self._scan_cache_hint(body, fmt)

        total = (
            system_text_total
            + tool_definitions_tokens
            + history_tokens
            + current_tokens
        )

        return PayloadAnalysis(
            total_tokens=total,
            system_tokens=system_text_total,
            tool_definitions_tokens=tool_definitions_tokens,
            history_messages_tokens=history_tokens,
            current_message_tokens=current_tokens,
            history_message_count=history_count,
            per_message=tuple(per_msg),
            cache_hint=cache_hint,
            tool_count=len(tool_descs),
            system_blocks=tuple(system_blocks),
            tools=tuple(tool_descs),
            mcp_tool_count=mcp_tool_count,
            mcp_tool_tokens=mcp_tool_tokens,
            system_reminder_count=sys_reminder_count,
            system_reminder_tokens=sys_reminder_tokens,
            tool_use_block_count=tool_use_blocks_count,
            tool_use_tokens=tool_use_tokens,
            tool_result_block_count=tool_result_blocks_count,
            tool_result_tokens=tool_result_tokens,
        )

    # ----------------------------------------------------------- internals

    def _extract_system_blocks(
        self, body: dict, fmt: PayloadFormat
    ) -> list[tuple[str, bool]]:
        """Return (text, has_cache_control) per system block.

        Anthropic: top-level `system` is either str or list of {type:text,text,
        cache_control?}. We expose the list shape natively; for str shape we
        return a single block.
        OpenAI Chat: there's no separate system array; we collapse all
        role==system messages into one synthetic block.
        """
        if fmt.name == "anthropic":
            sys = body.get("system")
            if isinstance(sys, str):
                return [(sys, False)] if sys else []
            if isinstance(sys, list):
                out: list[tuple[str, bool]] = []
                for blk in sys:
                    if isinstance(blk, dict):
                        text = blk.get("text") or ""
                        if not text and "type" in blk:
                            # Unknown system block type — JSON fallback.
                            try:
                                text = json.dumps(
                                    blk, ensure_ascii=False, sort_keys=False
                                )
                            except (TypeError, ValueError):
                                text = str(blk)
                        out.append(
                            (text, bool(blk.get("cache_control")))
                        )
                    elif isinstance(blk, str):
                        out.append((blk, False))
                return out
            return []
        # OpenAI-shaped: pull system text from extract_system; we lose
        # per-block granularity but that format doesn't have it anyway.
        text = fmt.extract_system(body) or ""
        return [(text, False)] if text else []

    def _tool_breakdown(self, tool) -> ToolBreakdown:
        if not isinstance(tool, dict):
            return ToolBreakdown(name="?", tokens=0, has_cache_control=False, is_mcp=False)
        name = _tool_name_for_display(tool)
        try:
            payload = json.dumps(tool, ensure_ascii=False, sort_keys=False)
        except (TypeError, ValueError):
            payload = str(tool)
        return ToolBreakdown(
            name=name,
            tokens=self._counter.count_text(payload),
            has_cache_control=bool(tool.get("cache_control")),
            is_mcp=name.startswith(_MCP_TOOL_PREFIX),
        )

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

    def _block_subtotals(self, msg: dict) -> tuple[int, int, int, int]:
        """For one message, return (tool_use_count, tool_use_tokens,
        tool_result_count, tool_result_tokens)."""
        tu_count = tu_tokens = tr_count = tr_tokens = 0
        content = msg.get("content")
        if not isinstance(content, list):
            return tu_count, tu_tokens, tr_count, tr_tokens
        for blk in content:
            if not isinstance(blk, dict):
                continue
            t = blk.get("type")
            if t == "tool_use":
                tu_count += 1
                # Tokens estimate: name + input json
                inp = blk.get("input")
                inp_text = (
                    json.dumps(inp, ensure_ascii=False)
                    if inp is not None
                    else ""
                )
                tu_tokens += self._counter.count_text(
                    f"<tool_use:{blk.get('name','')}>{inp_text}"
                )
            elif t == "tool_result":
                tr_count += 1
                inner = blk.get("content")
                if isinstance(inner, str):
                    tr_tokens += self._counter.count_text(inner)
                elif isinstance(inner, list):
                    for sub in inner:
                        if isinstance(sub, dict):
                            tr_tokens += self._counter.count_text(
                                sub.get("text", "") or ""
                            )
                        elif isinstance(sub, str):
                            tr_tokens += self._counter.count_text(sub)
        return tu_count, tu_tokens, tr_count, tr_tokens

    def _scan_cache_hint(
        self, body: dict, fmt: PayloadFormat
    ) -> CacheHint:
        breakpoints = 0

        sys = body.get("system")
        if isinstance(sys, list):
            for blk in sys:
                if isinstance(blk, dict) and blk.get("cache_control"):
                    breakpoints += 1

        for tool in fmt.extract_tools(body):
            if isinstance(tool, dict) and tool.get("cache_control"):
                breakpoints += 1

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


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _preview(text: str, n: int) -> str:
    if not text:
        return ""
    return text[:n].replace("\n", " ").replace("\r", " ")


def _looks_like_system_reminder(text: str) -> bool:
    if not text:
        return False
    # Tolerate leading whitespace / quoting artifacts.
    head = text.lstrip()[:64]
    return _SYSTEM_REMINDER_OPEN in head


def _tool_name_for_display(tool: dict) -> str:
    fn = tool.get("function")
    if isinstance(fn, dict):
        name = fn.get("name")
        if isinstance(name, str):
            return name
    name = tool.get("name")
    if isinstance(name, str):
        return name
    return "?"
