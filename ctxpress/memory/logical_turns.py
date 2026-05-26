"""Shared helpers for logical user turns.

Provider requests are often finer grained than the user-facing turn: a single
user request can produce several model/tool loops. These helpers keep the
memory pipeline and TUI grouping on the same logical-turn key.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

_SYSTEM_REMINDER_RE = re.compile(
    r"\s*<system-reminder\b[^>]*>.*?</system-reminder>\s*",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class LogicalUserTurn:
    index: int
    text: str
    key: str


def current_user_turn(
    messages: list[object],
    *,
    system_role: str | None = None,
) -> LogicalUserTurn | None:
    """Return the latest ordinary user message in a provider message list."""

    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        if system_role and role == system_role:
            continue
        if role != "user" or is_tool_result_only_user_message(message):
            continue
        text = user_intent_text(message.get("content")).strip()
        if not text or text.startswith("<system-reminder>"):
            continue
        return LogicalUserTurn(index=index, text=text, key=logical_turn_key(index, text))
    return None


def logical_turn_key(index: int, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:16]
    return f"{index}:{digest}"


def user_turn_metadata(
    messages: list[object],
    *,
    system_role: str | None = None,
) -> dict[str, object]:
    turn = current_user_turn(messages, system_role=system_role)
    if turn is None:
        return {}
    return {
        "user_turn_key": turn.key,
        "user_turn_index": turn.index,
        "user_turn_message_count": len(messages),
        "user_turn_summary": turn.text,
        "logical_turn_key": turn.key,
    }


def payload_starts_logical_turn(
    raw_body: dict | None,
    *,
    system_role: str | None = None,
) -> bool:
    """Whether this payload is positioned at a new user logical-turn boundary."""

    body = raw_body if isinstance(raw_body, dict) else {}
    messages = body.get("messages")
    message_list = messages if isinstance(messages, list) else []
    turn = current_user_turn(message_list, system_role=system_role)
    if turn is None:
        return False
    return _last_relevant_message_index(message_list, system_role=system_role) == turn.index


def is_tool_result_only_user_message(message: dict) -> bool:
    content = message.get("content")
    if not isinstance(content, list) or not content:
        return False
    return all(
        isinstance(block, dict) and block.get("type") == "tool_result" for block in content
    )


def user_intent_text(content: Any) -> str:
    if isinstance(content, str):
        return clean_user_intent_text(content)
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str) and block.strip():
                cleaned = clean_user_intent_text(block)
                if cleaned:
                    parts.append(cleaned)
                continue
            if not isinstance(block, dict):
                continue
            block_type = str(block.get("type") or "")
            if block_type in {"text", "input_text", "output_text"} and isinstance(
                block.get("text"),
                str,
            ):
                cleaned = clean_user_intent_text(str(block["text"]))
                if cleaned:
                    parts.append(cleaned)
        return "\n".join(part for part in parts if part)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return clean_user_intent_text(str(content["text"]))
    return ""


def clean_user_intent_text(text: str) -> str:
    """Remove client-injected system reminders from user-visible intent text."""

    if not text:
        return ""
    cleaned = _SYSTEM_REMINDER_RE.sub("\n", text)
    start = cleaned.lower().find("<system-reminder")
    if start >= 0:
        cleaned = cleaned[:start]
    return cleaned.strip()


def is_closed_logical_turn(turn: object) -> bool:
    metadata = getattr(turn, "metadata", {}) or {}
    memory_kind = str(metadata.get("memory_kind") or "")
    logical_status = str(metadata.get("logical_turn_status") or "")
    request_kind = str(metadata.get("request_kind") or "")
    if request_kind == "auxiliary":
        return False
    if memory_kind in {"provider_request", "observation_only"}:
        return False
    if logical_status in {
        "pending_response",
        "open_tool_call",
        "empty_response",
        "aborted",
        "auxiliary",
        "ignored",
    }:
        return False
    try:
        response_tool_call_count = int(metadata.get("response_tool_call_count") or 0)
    except (TypeError, ValueError):
        response_tool_call_count = 0
    if response_tool_call_count > 0:
        return False
    assistant_text = str(getattr(turn, "assistant_text", "") or "").strip()
    if metadata.get("history_sync") and not assistant_text:
        return False
    if memory_kind == "logical_turn":
        return bool(assistant_text)
    return bool(assistant_text or str(getattr(turn, "tool_outline", "") or "").strip())


def _last_relevant_message_index(
    messages: list[object],
    *,
    system_role: str | None,
) -> int | None:
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        if system_role and role == system_role:
            continue
        return index
    return None
