"""CanonicalTurn extraction from provider payloads.

Phase 2 keeps this as a shadow-write helper: request-path behavior is unchanged,
but completed requests gain a normalized turn record for later MemoryEvent work.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any

from ctxpress.memory.models import CanonicalTurn
from ctxpress.observe.sources import source_ref_id_for_path


def canonical_turn_from_request(
    *,
    turn_id: str,
    session_id: str,
    turn_index: int,
    timestamp: float,
    provider_format: str,
    raw_body: dict | None,
    request_id: str | None = None,
    conversation_id: str | None = None,
    created_at: float | None = None,
) -> CanonicalTurn:
    body = raw_body if isinstance(raw_body, dict) else {}
    messages = body.get("messages")
    message_list = messages if isinstance(messages, list) else []
    user_text, user_paths = _current_user_text(message_list)
    tool_outline, tool_paths = _tool_outline(message_list)
    source_refs = tuple(
        source_ref_id_for_path(turn_id, path)
        for path in dict.fromkeys([*user_paths, *tool_paths])
    )
    metadata = {
        "provider_format": provider_format,
        "message_count": len(message_list),
    }
    turn = CanonicalTurn(
        turn_id=turn_id,
        session_id=session_id,
        turn_index=turn_index,
        timestamp=timestamp,
        request_id=request_id or turn_id,
        conversation_id=conversation_id,
        user_text=user_text,
        tool_outline=tool_outline,
        source_refs=source_refs,
        metadata=metadata,
        created_at=timestamp if created_at is None else created_at,
    )
    return replace(turn, content_hash=canonical_turn_content_hash(turn))


def canonical_turn_with_response(
    turn: CanonicalTurn,
    *,
    assistant_text: str,
    response_id: str | None = None,
    response_preview: str | None = None,
    response_text_chars: int | None = None,
    response_text_truncated: bool = False,
) -> CanonicalTurn:
    metadata = dict(turn.metadata)
    if response_preview is not None:
        metadata["assistant_preview"] = response_preview
    if response_text_chars is not None:
        metadata["assistant_full_chars"] = max(0, int(response_text_chars))
    metadata["assistant_truncated"] = bool(response_text_truncated)
    updated = replace(
        turn,
        assistant_text=assistant_text,
        response_id=response_id or turn.response_id,
        metadata=metadata,
    )
    return replace(updated, content_hash=canonical_turn_content_hash(updated))


def canonical_turn_content_hash(turn: CanonicalTurn) -> str:
    payload = {
        "user_text": turn.user_text,
        "assistant_text": turn.assistant_text,
        "tool_outline": turn.tool_outline,
        "source_refs": list(turn.source_refs),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _current_user_text(messages: list[object]) -> tuple[str, tuple[str, ...]]:
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        text = _content_text(message.get("content"))
        if not text:
            continue
        return text, (f"/messages/{index}",)
    return "", ()


def _tool_outline(messages: list[object]) -> tuple[str, tuple[str, ...]]:
    rows: list[str] = []
    paths: list[str] = []
    for message_index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, list):
            for block_index, block in enumerate(content):
                if not isinstance(block, dict):
                    continue
                block_type = str(block.get("type") or "")
                if block_type == "tool_use":
                    name = str(block.get("name") or "tool")
                    tool_id = str(block.get("id") or "")
                    rows.append(_join_tool_bits("tool_use", name, tool_id))
                    paths.append(f"/messages/{message_index}/content/{block_index}")
                elif block_type == "tool_result":
                    tool_id = str(block.get("tool_use_id") or "")
                    preview = _clip(_content_text(block.get("content")), 160)
                    rows.append(_join_tool_bits("tool_result", preview, tool_id))
                    paths.append(f"/messages/{message_index}/content/{block_index}")
        elif isinstance(content, dict):
            block_type = str(content.get("type") or "")
            if block_type in {"tool_use", "tool_result"}:
                label = str(content.get("name") or content.get("tool_use_id") or block_type)
                rows.append(_join_tool_bits(block_type, label, ""))
                paths.append(f"/messages/{message_index}/content")
    return "\n".join(row for row in rows if row), tuple(paths)


def _join_tool_bits(kind: str, label: str, identifier: str) -> str:
    bits = [kind]
    if label:
        bits.append(label)
    if identifier:
        bits.append(f"({identifier})")
    return " ".join(bits)


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                if block.strip():
                    parts.append(block.strip())
            elif isinstance(block, dict):
                block_type = str(block.get("type") or "")
                if block_type == "text" and isinstance(block.get("text"), str):
                    parts.append(str(block["text"]).strip())
                elif block_type == "tool_result":
                    text = _content_text(block.get("content"))
                    if text:
                        parts.append(text)
        return "\n".join(part for part in parts if part)
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return str(content["text"]).strip()
        if isinstance(content.get("content"), str):
            return str(content["content"]).strip()
    return ""


def _clip(text: str, limit: int) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    return clean[: max(0, limit - 3)].rstrip() + "..."
