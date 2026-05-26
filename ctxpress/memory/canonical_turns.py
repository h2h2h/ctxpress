"""CanonicalTurn extraction from provider payloads.

Phase 2 keeps this as a shadow-write helper: request-path behavior is unchanged,
but completed requests gain a normalized turn record for later MemoryEvent work.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any

from ctxpress.memory.logical_turns import current_user_turn, logical_turn_key, user_intent_text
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
    current_turn = current_user_turn(message_list)
    if current_turn is not None:
        user_text = current_turn.text
        user_paths = (f"/messages/{current_turn.index}",)
        user_turn_meta = {
            "user_turn_index": current_turn.index,
            "user_turn_key": current_turn.key,
            "logical_turn_key": current_turn.key,
        }
        tool_outline, tool_paths = _tool_outline(
            message_list,
            start_index=current_turn.index,
        )
    else:
        user_text, user_paths, user_turn_meta = "", (), {}
        tool_outline, tool_paths = "", ()
    source_refs = tuple(
        source_ref_id_for_path(turn_id, path)
        for path in dict.fromkeys([*user_paths, *tool_paths])
    )
    metadata = {
        "provider_format": provider_format,
        "message_count": len(message_list),
        **user_turn_meta,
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


def canonical_turns_from_visible_history(
    *,
    session_id: str,
    provider_format: str,
    raw_body: dict | None,
    current_request_id: str,
    conversation_id: str | None = None,
    timestamp: float = 0.0,
    created_at: float | None = None,
) -> tuple[CanonicalTurn, ...]:
    """Extract closed historical user/assistant turns visible in a payload.

    The current open user turn is intentionally skipped. This is used when a
    client attaches ctxpress after a conversation has already accumulated
    history in its outbound payload.
    """

    body = raw_body if isinstance(raw_body, dict) else {}
    messages = body.get("messages")
    message_list = messages if isinstance(messages, list) else []
    groups = _closed_history_turn_groups(message_list)
    turns: list[CanonicalTurn] = []
    for turn_index, group in enumerate(groups):
        turn_id = _history_turn_id(
            session_id=session_id,
            conversation_id=conversation_id,
            provider_format=provider_format,
            turn_index=turn_index,
            group=group,
        )
        source_refs = tuple(
            source_ref_id_for_path(turn_id, path)
            for path in dict.fromkeys(group["source_paths"])
        )
        metadata = {
            "provider_format": provider_format,
            "message_count": len(message_list),
            "history_sync": True,
            "current_request_id": current_request_id,
            "message_start_index": group["start_index"],
            "message_end_index": group["end_index"],
            **_history_user_turn_metadata(group),
        }
        turn = CanonicalTurn(
            turn_id=turn_id,
            session_id=session_id,
            turn_index=turn_index,
            timestamp=timestamp + (turn_index * 0.000001),
            request_id=turn_id,
            conversation_id=conversation_id,
            user_text=str(group["user_text"]),
            assistant_text=str(group["assistant_text"]),
            tool_outline=str(group["tool_outline"]),
            source_refs=source_refs,
            metadata=metadata,
            created_at=timestamp if created_at is None else created_at,
        )
        turns.append(replace(turn, content_hash=canonical_turn_content_hash(turn)))
    return tuple(turns)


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


def canonical_turn_semantic_hash(turn: CanonicalTurn) -> str:
    payload = {
        "user_text": turn.user_text,
        "assistant_text": turn.assistant_text,
        "tool_outline": turn.tool_outline,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _closed_history_turn_groups(messages: list[object]) -> tuple[dict[str, object], ...]:
    groups: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    current_user = current_user_turn(messages)
    tool_names_by_id = _tool_names_by_id(messages)
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        user_text = user_intent_text(message.get("content"))
        if role == "user" and user_text:
            if _is_closed_history_group(current) and not _is_current_history_group(
                current, current_user
            ):
                groups.append(current)
            current = {
                "start_index": index,
                "end_index": index,
                "user_text": user_text,
                "assistant_parts": [],
                "tool_rows": [],
                "source_paths": [f"/messages/{index}"],
            }
            continue
        if current is None:
            continue
        current["end_index"] = index
        if role == "assistant":
            text = _content_text(message.get("content"))
            if text:
                current["assistant_parts"].append(text)  # type: ignore[index, union-attr]
                current["source_paths"].append(f"/messages/{index}")  # type: ignore[index, union-attr]
        for row, path in _message_tool_outline(message, index, tool_names_by_id):
            current["tool_rows"].append(row)  # type: ignore[index, union-attr]
            current["source_paths"].append(path)  # type: ignore[index, union-attr]
    if _is_closed_history_group(current) and not _is_current_history_group(current, current_user):
        groups.append(current)
    return tuple(_finalize_history_group(group) for group in groups)


def _is_closed_history_group(group: dict[str, object] | None) -> bool:
    if group is None:
        return False
    return bool(group.get("assistant_parts"))


def _is_current_history_group(group: dict[str, object] | None, current_user) -> bool:
    if group is None or current_user is None:
        return False
    start_index = group.get("start_index")
    if not isinstance(start_index, int):
        return False
    return start_index == int(current_user.index)


def _finalize_history_group(group: dict[str, object]) -> dict[str, object]:
    return {
        "start_index": group["start_index"],
        "end_index": group["end_index"],
        "user_text": group["user_text"],
        "assistant_text": "\n".join(str(part) for part in group["assistant_parts"]),
        "tool_outline": "\n".join(str(row) for row in group["tool_rows"]),
        "source_paths": tuple(str(path) for path in group["source_paths"]),
    }


def _history_user_turn_metadata(group: dict[str, object]) -> dict[str, object]:
    start_index = group.get("start_index")
    if not isinstance(start_index, int):
        return {}
    key = logical_turn_key(start_index, str(group.get("user_text") or ""))
    return {
        "user_turn_index": start_index,
        "user_turn_key": key,
        "logical_turn_key": key,
    }


def _history_turn_id(
    *,
    session_id: str,
    conversation_id: str | None,
    provider_format: str,
    turn_index: int,
    group: dict[str, object],
) -> str:
    payload = {
        "session_id": session_id,
        "conversation_id": conversation_id,
        "provider_format": provider_format,
        "turn_index": turn_index,
        "user_text": group["user_text"],
        "assistant_text": group["assistant_text"],
        "tool_outline": group["tool_outline"],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "hist:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _user_intent_text(content: Any) -> str:
    return user_intent_text(content)


def _message_tool_outline(
    message: dict,
    message_index: int,
    tool_names_by_id: dict[str, str] | None = None,
) -> tuple[tuple[str, str], ...]:
    rows: list[tuple[str, str]] = []
    tool_names_by_id = tool_names_by_id or {}
    content = message.get("content")
    if isinstance(content, list):
        for block_index, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            block_type = str(block.get("type") or "")
            path = f"/messages/{message_index}/content/{block_index}"
            if block_type == "tool_use":
                name = str(block.get("name") or "tool")
                tool_id = str(block.get("id") or "")
                rows.append((_join_tool_bits("tool_use", name, tool_id), path))
            elif block_type == "tool_result":
                tool_id = str(block.get("tool_use_id") or "")
                tool_name = tool_names_by_id.get(tool_id, "")
                text = _content_text(block.get("content"))
                preview = _clip(text, _tool_result_preview_limit(tool_name, text))
                label = f"{tool_name}: {preview}" if _is_task_tool_result(tool_name, text) else preview
                rows.append((_join_tool_bits("tool_result", label, tool_id), path))
    elif isinstance(content, dict):
        block_type = str(content.get("type") or "")
        if block_type in {"tool_use", "tool_result"}:
            label = str(content.get("name") or content.get("tool_use_id") or block_type)
            rows.append((_join_tool_bits(block_type, label, ""), f"/messages/{message_index}/content"))

    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list):
        for call_index, call in enumerate(tool_calls):
            if not isinstance(call, dict):
                continue
            function = call.get("function")
            name = ""
            if isinstance(function, dict):
                name = str(function.get("name") or "")
            tool_id = str(call.get("id") or "")
            rows.append(
                (
                    _join_tool_bits("tool_use", name or "tool", tool_id),
                    f"/messages/{message_index}/tool_calls/{call_index}",
                )
            )
    if str(message.get("role") or "") == "tool":
        tool_id = str(message.get("tool_call_id") or "")
        tool_name = tool_names_by_id.get(tool_id, "")
        text = _content_text(content)
        preview = _clip(text, _tool_result_preview_limit(tool_name, text))
        label = f"{tool_name}: {preview}" if _is_task_tool_result(tool_name, text) else preview
        rows.append((_join_tool_bits("tool_result", label, tool_id), f"/messages/{message_index}"))
    return tuple((row, path) for row, path in rows if row)


def _tool_outline(
    messages: list[object],
    *,
    start_index: int = 0,
) -> tuple[str, tuple[str, ...]]:
    rows: list[str] = []
    paths: list[str] = []
    tool_names_by_id = _tool_names_by_id(messages)
    start = min(max(0, int(start_index)), len(messages))
    for message_index in range(start, len(messages)):
        message = messages[message_index]
        if not isinstance(message, dict):
            continue
        for row, path in _message_tool_outline(message, message_index, tool_names_by_id):
            rows.append(row)
            paths.append(path)
    return "\n".join(row for row in rows if row), tuple(paths)


def _tool_names_by_id(messages: list[object]) -> dict[str, str]:
    names: dict[str, str] = {}
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                tool_id = str(block.get("id") or "")
                name = str(block.get("name") or "")
                if tool_id and name:
                    names[tool_id] = name
        tool_calls = message.get("tool_calls")
        if isinstance(tool_calls, list):
            for call in tool_calls:
                if not isinstance(call, dict):
                    continue
                tool_id = str(call.get("id") or "")
                function = call.get("function")
                name = str(function.get("name") or "") if isinstance(function, dict) else ""
                if tool_id and name:
                    names[tool_id] = name
    return names


def _tool_result_preview_limit(tool_name: str, text: str) -> int:
    if _is_task_tool_result(tool_name, text):
        return 1200
    return 160


def _is_task_tool_result(tool_name: str, text: str) -> bool:
    return tool_name == "task" or _looks_like_task_result(text)


def _looks_like_task_result(text: str) -> bool:
    lowered = text.lower()
    return "<task_result>" in lowered or lowered.startswith("task_id:")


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
