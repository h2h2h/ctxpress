"""Read-only internal memory detail tools scoped to an assembled context."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ctxpress.assembly.models import ProjectedCard
from ctxpress.memory.models import CanonicalTurn, EventSummary, MemoryEvent

TOOL_LIST_EVENTS = "ctxpress_list_events"
TOOL_LIST_TURNS = "ctxpress_list_turns"
TOOL_FULL_TEXT_RETRIEVAL = "ctxpress_full_text_retrieval"
INTERNAL_MEMORY_TOOL_NAMES = (
    TOOL_LIST_EVENTS,
    TOOL_LIST_TURNS,
    TOOL_FULL_TEXT_RETRIEVAL,
)

_MAX_LIST_EVENTS = 80
_MAX_LIST_TURNS = 120
_DEFAULT_RESULT_CHARS = 12_000


@dataclass(frozen=True)
class MemoryDetailScope:
    session_id: str
    event_ids: tuple[str, ...] = ()
    turn_ids: tuple[str, ...] = ()
    event_turn_ids: dict[str, tuple[str, ...]] = field(default_factory=dict)
    event_summaries: dict[str, str] = field(default_factory=dict)
    turns: dict[str, CanonicalTurn] = field(default_factory=dict)
    large_history: bool = False

    @property
    def available(self) -> bool:
        return bool(self.turn_ids)

    @property
    def tool_names(self) -> tuple[str, ...]:
        if self.large_history:
            return INTERNAL_MEMORY_TOOL_NAMES
        return (TOOL_LIST_TURNS, TOOL_FULL_TEXT_RETRIEVAL)


@dataclass(frozen=True)
class InternalToolResult:
    tool_use_id: str
    name: str
    output: dict[str, object]


def build_memory_detail_scope(
    *,
    store,
    session_id: str,
    cards: tuple[ProjectedCard, ...],
    selected_card_ids: tuple[str, ...],
    turn_list_threshold: int,
) -> MemoryDetailScope:
    if store is None or not hasattr(store, "get_canonical_turn"):
        return MemoryDetailScope(session_id=session_id)

    selected = set(selected_card_ids)
    selected_cards = [card for card in cards if card.card_id in selected]
    event_ids: list[str] = []
    turn_ids: list[str] = []
    for card in selected_cards:
        if card.origin_event_id:
            event_ids.append(card.origin_event_id)
        turn_ids.extend(card.backing_turn_ids)
        if card.card_kind == "event" and card.origin_event_id:
            turn_ids.extend(_event_turn_ids(store, card.origin_event_id))

    event_ids = list(dict.fromkeys(event_ids))
    event_turn_ids: dict[str, tuple[str, ...]] = {}
    for event_id in event_ids:
        ids = tuple(dict.fromkeys((*_event_turn_ids(store, event_id), *turn_ids)))
        scoped_ids = tuple(turn_id for turn_id in ids if turn_id in set(turn_ids) or not turn_ids)
        event_turn_ids[event_id] = scoped_ids or tuple(_event_turn_ids(store, event_id))
        turn_ids.extend(event_turn_ids[event_id])

    turn_ids = list(dict.fromkeys(turn_ids))
    turns: dict[str, CanonicalTurn] = {}
    for turn_id in turn_ids:
        turn = store.get_canonical_turn(turn_id)
        if isinstance(turn, CanonicalTurn) and turn.session_id == session_id:
            turns[turn_id] = turn

    filtered_event_turn_ids: dict[str, tuple[str, ...]] = {}
    for event_id, ids in event_turn_ids.items():
        scoped = tuple(turn_id for turn_id in ids if turn_id in turns)
        if scoped:
            filtered_event_turn_ids[event_id] = scoped
    if not filtered_event_turn_ids and turns:
        filtered_event_turn_ids["all"] = tuple(turns)

    event_summaries = {
        event_id: _event_summary_text(store, event_id)
        for event_id in filtered_event_turn_ids
        if event_id != "all"
    }
    scoped_turn_ids = tuple(turn_id for turn_id in turn_ids if turn_id in turns)
    return MemoryDetailScope(
        session_id=session_id,
        event_ids=tuple(event_id for event_id in event_ids if event_id in filtered_event_turn_ids),
        turn_ids=scoped_turn_ids,
        event_turn_ids=filtered_event_turn_ids,
        event_summaries=event_summaries,
        turns=turns,
        large_history=len(scoped_turn_ids) > max(0, int(turn_list_threshold)),
    )


def execute_memory_detail_tool(
    scope: MemoryDetailScope,
    *,
    tool_use_id: str,
    name: str,
    arguments: dict[str, object] | None,
    max_chars: int = _DEFAULT_RESULT_CHARS,
) -> InternalToolResult:
    arguments = arguments or {}
    if name not in scope.tool_names:
        output = {"error": "not_available"}
    elif name == TOOL_LIST_EVENTS:
        output = _list_events(scope)
    elif name == TOOL_LIST_TURNS:
        output = _list_turns(scope, arguments)
    elif name == TOOL_FULL_TEXT_RETRIEVAL:
        output = _full_text_retrieval(scope, arguments, max_chars=max_chars)
    else:
        output = {"error": "not_found"}
    return InternalToolResult(tool_use_id=tool_use_id, name=name, output=output)


def internal_tool_result_json(result: InternalToolResult) -> str:
    return json.dumps(result.output, ensure_ascii=False, sort_keys=True)


def _list_events(scope: MemoryDetailScope) -> dict[str, object]:
    events: list[dict[str, object]] = []
    for event_id in scope.event_ids[:_MAX_LIST_EVENTS]:
        turn_ids = scope.event_turn_ids.get(event_id, ())
        events.append(
            {
                "event_id": event_id,
                "summary": _clip(scope.event_summaries.get(event_id) or event_id, 600),
                "turn_count": len(turn_ids),
            }
        )
    return {"events": events, "truncated": len(scope.event_ids) > _MAX_LIST_EVENTS}


def _list_turns(scope: MemoryDetailScope, arguments: dict[str, object]) -> dict[str, object]:
    event_id = str(arguments.get("event_id") or "").strip()
    if scope.large_history and not event_id:
        return {"error": "event_id_required"}
    if event_id:
        turn_ids = scope.event_turn_ids.get(event_id)
        if not turn_ids:
            return {"error": "not_found"}
    else:
        turn_ids = scope.turn_ids

    rows: list[dict[str, object]] = []
    for turn_id in tuple(turn_ids)[:_MAX_LIST_TURNS]:
        turn = scope.turns.get(turn_id)
        if turn is None:
            continue
        rows.append(
            {
                "turn_id": turn.turn_id,
                "summary": _turn_summary(turn),
                "has_tools": bool(turn.tool_outline.strip()),
            }
        )
    return {"turns": rows, "truncated": len(turn_ids) > _MAX_LIST_TURNS}


def _full_text_retrieval(
    scope: MemoryDetailScope,
    arguments: dict[str, object],
    *,
    max_chars: int,
) -> dict[str, object]:
    turn_id = str(arguments.get("turn_id") or "").strip()
    if not turn_id:
        return {"error": "not_found"}
    if turn_id not in set(scope.turn_ids):
        return {"error": "not_found"}
    turn = scope.turns.get(turn_id)
    if turn is None:
        return {"error": "not_found"}
    content = _turn_full_text(turn)
    if not content:
        return {"error": "not_available"}
    truncated = bool(turn.metadata.get("assistant_truncated"))
    if max_chars >= 0 and len(content) > max_chars:
        content = content[:max(0, max_chars)].rstrip()
        truncated = True
    return {"turn_id": turn_id, "content": content, "truncated": truncated}


def _event_turn_ids(store, event_id: str) -> tuple[str, ...]:
    if not hasattr(store, "list_memory_event_turn_ids"):
        return ()
    try:
        return tuple(str(turn_id) for turn_id in store.list_memory_event_turn_ids(event_id))
    except Exception:
        return ()


def _event_summary_text(store, event_id: str) -> str:
    event = _memory_event(store, event_id)
    if event is None or not event.summary_id or not hasattr(store, "get_event_summary"):
        return event_id
    try:
        summary = store.get_event_summary(event.summary_id)
    except Exception:
        return event_id
    if isinstance(summary, EventSummary) and summary.text.strip():
        return summary.text.strip()
    return event_id


def _memory_event(store, event_id: str) -> MemoryEvent | None:
    if not hasattr(store, "get_memory_event"):
        return None
    try:
        event = store.get_memory_event(event_id)
    except Exception:
        return None
    return event if isinstance(event, MemoryEvent) else None


def _turn_summary(turn: CanonicalTurn) -> str:
    parts = []
    if turn.user_text:
        parts.append(f"User: {turn.user_text}")
    if turn.assistant_text:
        parts.append(f"Assistant: {turn.assistant_text}")
    if not parts and turn.tool_outline:
        parts.append("Tools: " + turn.tool_outline)
    return _clip("\n".join(parts), 600)


def _turn_full_text(turn: CanonicalTurn) -> str:
    parts = []
    if turn.user_text:
        parts.append(f"User: {turn.user_text}")
    if turn.assistant_text:
        parts.append(f"Assistant: {turn.assistant_text}")
    if turn.tool_outline:
        parts.append(f"Tools:\n{turn.tool_outline}")
    if not parts:
        return ""
    return "\n".join((f"Turn {turn.turn_index}", *parts))


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."
