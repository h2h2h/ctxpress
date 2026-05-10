"""Token counting utilities.

Two implementations:
  * TiktokenCounter — uses cl100k_base. Accurate for OpenAI; for Anthropic
    it's a close approximation (the real provider tokenizer is not public).
  * EstimateCounter — char_count // 4 fallback. No external deps.

Both expose the same `count_text` interface. The analyzer normalizes message
content blocks to plain text via `message_to_text` before counting.
"""

from __future__ import annotations

import json
from typing import Protocol


class TokenCounter(Protocol):
    name: str

    def count_text(self, text: str) -> int: ...


class EstimateCounter:
    name = "estimate"

    @staticmethod
    def count_text(text: str) -> int:
        if not text:
            return 0
        # Rough: 1 token ≈ 4 chars. Good enough for ballpark UX.
        return max(1, len(text) // 4)


class TiktokenCounter:
    name = "tiktoken"

    def __init__(self, encoding: str = "cl100k_base") -> None:
        self._encoding_name = encoding
        self._enc = None
        self._fallback = EstimateCounter()

    def _ensure(self):
        if self._enc is None:
            import tiktoken  # imported lazily — keeps cold-start light

            self._enc = tiktoken.get_encoding(self._encoding_name)
        return self._enc

    def count_text(self, text: str) -> int:
        if not text:
            return 0
        try:
            return len(self._ensure().encode(text))
        except Exception:
            return self._fallback.count_text(text)


def build_counter(kind: str) -> TokenCounter:
    if kind == "estimate":
        return EstimateCounter()
    if kind == "tiktoken":
        return TiktokenCounter()
    raise ValueError(f"unknown token counter: {kind}")


# ---------------------------------------------------------------------------
# Helpers used by analyzer to flatten content blocks → plain text.
# ---------------------------------------------------------------------------


def message_to_text(msg: dict) -> tuple[str, tuple[str, ...]]:
    """Return (plain_text, distinct_block_kinds).

    Handles Anthropic-style block lists, OpenAI-style nested content,
    plain string content, and raw strings.
    """
    content = msg.get("content")
    if isinstance(content, str):
        return content, ("text",) if content else ()
    if isinstance(content, list):
        parts: list[str] = []
        kinds: list[str] = []
        for blk in content:
            if isinstance(blk, str):
                parts.append(blk)
                kinds.append("text")
            elif isinstance(blk, dict):
                t = blk.get("type") or "text"
                kinds.append(t)
                if t in ("text", "input_text", "output_text"):
                    parts.append(blk.get("text", "") or "")
                elif t == "tool_use":
                    name = blk.get("name") or ""
                    parts.append(f"<tool_use name={name}>")
                    inp = blk.get("input")
                    if inp is not None:
                        parts.append(_safe_dumps(inp))
                elif t == "tool_result":
                    inner = blk.get("content")
                    if isinstance(inner, str):
                        parts.append(inner)
                    elif isinstance(inner, list):
                        for sub in inner:
                            if isinstance(sub, dict):
                                parts.append(sub.get("text", "") or "")
                            elif isinstance(sub, str):
                                parts.append(sub)
                elif t == "image":
                    parts.append("<image>")
                elif t == "thinking":
                    parts.append(blk.get("thinking", "") or "")
                else:
                    # Unknown block — fall back to JSON so token count includes it.
                    parts.append(_safe_dumps(blk))
        text = "\n".join(p for p in parts if p)
        return text, tuple(dict.fromkeys(kinds))  # dedup, preserve order
    return "", ()


def _safe_dumps(obj) -> str:
    try:
        return json.dumps(obj, ensure_ascii=False, sort_keys=False)
    except (TypeError, ValueError):
        return str(obj)
