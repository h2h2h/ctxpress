"""Visible payload history sync and memory index readiness helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ctxpress.memory.canonical_turns import (
    canonical_turn_semantic_hash,
    canonical_turns_from_visible_history,
)

MemoryIndexState = Literal["unavailable", "indexing", "caught_up", "failed"]


@dataclass(frozen=True)
class HistorySyncResult:
    state: MemoryIndexState
    visible_turn_ids: tuple[str, ...] = ()
    written_turn_ids: tuple[str, ...] = ()
    existing_turn_ids: tuple[str, ...] = ()
    reason: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "visible_turn_ids": list(self.visible_turn_ids),
            "written_turn_ids": list(self.written_turn_ids),
            "existing_turn_ids": list(self.existing_turn_ids),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class MemoryIndexStatus:
    state: MemoryIndexState
    visible_turn_ids: tuple[str, ...] = ()
    missing_canonical_turn_ids: tuple[str, ...] = ()
    missing_event_turn_ids: tuple[str, ...] = ()
    not_ready_event_ids: tuple[str, ...] = ()
    ready_event_ids: tuple[str, ...] = ()
    reason: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "visible_turn_ids": list(self.visible_turn_ids),
            "missing_canonical_turn_ids": list(self.missing_canonical_turn_ids),
            "missing_event_turn_ids": list(self.missing_event_turn_ids),
            "not_ready_event_ids": list(self.not_ready_event_ids),
            "ready_event_ids": list(self.ready_event_ids),
            "reason": self.reason,
        }


def sync_visible_history(
    store,
    *,
    session_id: str,
    provider_format: str,
    raw_body: dict | None,
    current_request_id: str,
    conversation_id: str | None = None,
    timestamp: float = 0.0,
) -> HistorySyncResult:
    if not _store_supports_history_sync(store):
        return HistorySyncResult(
            state="unavailable",
            reason="store_missing_history_sync_methods",
        )
    turns = canonical_turns_from_visible_history(
        session_id=session_id,
        provider_format=provider_format,
        raw_body=raw_body,
        current_request_id=current_request_id,
        conversation_id=conversation_id,
        timestamp=timestamp,
    )
    written: list[str] = []
    existing: list[str] = []
    visible: list[str] = []
    for turn in turns:
        previous = _matching_existing_turn(store, session_id=session_id, turn=turn)
        if previous is not None:
            visible.append(previous.turn_id)
            existing.append(previous.turn_id)
            continue
        store.write_canonical_turn(turn)
        visible.append(turn.turn_id)
        written.append(turn.turn_id)
    return HistorySyncResult(
        state="caught_up",
        visible_turn_ids=tuple(visible),
        written_turn_ids=tuple(written),
        existing_turn_ids=tuple(existing),
    )


def visible_history_turn_ids(
    *,
    session_id: str,
    provider_format: str,
    raw_body: dict | None,
    current_request_id: str,
    conversation_id: str | None = None,
    timestamp: float = 0.0,
) -> tuple[str, ...]:
    return tuple(
        turn.turn_id
        for turn in canonical_turns_from_visible_history(
            session_id=session_id,
            provider_format=provider_format,
            raw_body=raw_body,
            current_request_id=current_request_id,
            conversation_id=conversation_id,
            timestamp=timestamp,
        )
    )


def memory_index_status(
    store,
    *,
    session_id: str,
    visible_turn_ids: tuple[str, ...],
) -> MemoryIndexStatus:
    if not _store_supports_index_status(store):
        return MemoryIndexStatus(
            state="unavailable",
            visible_turn_ids=visible_turn_ids,
            reason="store_missing_index_methods",
        )
    if not visible_turn_ids:
        return MemoryIndexStatus(
            state="caught_up",
            visible_turn_ids=(),
            reason="no_visible_history_turns",
        )

    missing_canonical = tuple(
        turn_id for turn_id in visible_turn_ids if store.get_canonical_turn(turn_id) is None
    )
    if missing_canonical:
        return MemoryIndexStatus(
            state="indexing",
            visible_turn_ids=visible_turn_ids,
            missing_canonical_turn_ids=missing_canonical,
            reason="canonical_turns_missing",
        )

    ready_event_ids: list[str] = []
    not_ready_event_ids: list[str] = []
    turn_to_ready_event: dict[str, str] = {}
    events = [
        event
        for event in store.list_memory_events(session_id)
        if getattr(event, "lifecycle_state", "active") == "active"
    ]
    for event in events:
        turn_ids = tuple(store.list_memory_event_turn_ids(event.event_id))
        if _event_ready(store, event):
            ready_event_ids.append(event.event_id)
            for turn_id in turn_ids:
                turn_to_ready_event[turn_id] = event.event_id
        else:
            not_ready_event_ids.append(event.event_id)
    missing_event_turn_ids = tuple(
        turn_id for turn_id in visible_turn_ids if turn_id not in turn_to_ready_event
    )
    if missing_event_turn_ids:
        return MemoryIndexStatus(
            state="indexing",
            visible_turn_ids=visible_turn_ids,
            missing_event_turn_ids=missing_event_turn_ids,
            not_ready_event_ids=tuple(not_ready_event_ids),
            ready_event_ids=tuple(ready_event_ids),
            reason="memory_events_missing_or_not_ready",
        )
    return MemoryIndexStatus(
        state="caught_up",
        visible_turn_ids=visible_turn_ids,
        not_ready_event_ids=tuple(not_ready_event_ids),
        ready_event_ids=tuple(ready_event_ids),
    )


def _event_ready(store, event) -> bool:
    summary_id = getattr(event, "summary_id", None)
    raw_ref_id = getattr(event, "raw_context_ref_id", None)
    boundary_anchor_id = getattr(event, "boundary_anchor_id", None)
    if not summary_id or not raw_ref_id:
        return False
    if hasattr(store, "get_event_summary") and store.get_event_summary(summary_id) is None:
        return False
    if (
        hasattr(store, "get_raw_event_context_ref")
        and store.get_raw_event_context_ref(raw_ref_id) is None
    ):
        return False
    if getattr(event, "status", "open") == "closed" and not boundary_anchor_id:
        return False
    if not boundary_anchor_id:
        return True
    return not (
        hasattr(store, "get_boundary_anchor")
        and store.get_boundary_anchor(boundary_anchor_id) is None
    )


def _store_supports_history_sync(store) -> bool:
    return bool(
        store is not None
        and hasattr(store, "get_canonical_turn")
        and hasattr(store, "write_canonical_turn")
    )


def _matching_existing_turn(store, *, session_id: str, turn):
    previous = store.get_canonical_turn(turn.turn_id)
    if previous is not None and getattr(previous, "content_hash", "") == turn.content_hash:
        return previous
    if not hasattr(store, "list_canonical_turns"):
        return None
    if _is_history_sync_turn(turn):
        previous = _matching_existing_logical_turn(
            store,
            session_id=session_id,
            turn=turn,
        )
        if previous is not None:
            return previous
    semantic_hash = canonical_turn_semantic_hash(turn)
    candidates: list[tuple[int, int, float, object]] = []
    incoming_is_history = _is_history_sync_turn(turn)
    for existing in store.list_canonical_turns(session_id) or ():
        if getattr(existing, "turn_id", "") == turn.turn_id:
            continue
        if canonical_turn_semantic_hash(existing) != semantic_hash:
            continue
        existing_index = getattr(existing, "turn_index", None)
        index_delta = (
            abs(int(existing_index) - int(turn.turn_index))
            if isinstance(existing_index, int)
            else 1_000_000
        )
        if existing_index == turn.turn_index:
            candidates.append((0, _history_match_rank(existing), index_delta, existing))
            continue
        if incoming_is_history and not _is_history_sync_turn(existing):
            candidates.append((1, _history_match_rank(existing), index_delta, existing))
    if not candidates:
        return None
    candidates.sort(
        key=lambda item: (
            item[0],
            item[1],
            item[2],
            float(getattr(item[3], "timestamp", 0.0) or 0.0),
        )
    )
    return candidates[0][3]


def _matching_existing_logical_turn(store, *, session_id: str, turn):
    incoming_key = _logical_turn_key(turn)
    if not incoming_key:
        return None
    candidates: list[tuple[float, object]] = []
    for existing in store.list_canonical_turns(session_id) or ():
        if getattr(existing, "turn_id", "") == getattr(turn, "turn_id", ""):
            continue
        if _is_history_sync_turn(existing):
            continue
        if _logical_turn_key(existing) != incoming_key:
            continue
        if str(getattr(existing, "user_text", "") or "") != str(
            getattr(turn, "user_text", "") or ""
        ):
            continue
        if str(getattr(existing, "assistant_text", "") or "") != str(
            getattr(turn, "assistant_text", "") or ""
        ):
            continue
        candidates.append((float(getattr(existing, "timestamp", 0.0) or 0.0), existing))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _logical_turn_key(turn) -> str:
    metadata = getattr(turn, "metadata", {}) or {}
    if not isinstance(metadata, dict):
        return ""
    return str(metadata.get("logical_turn_key") or metadata.get("user_turn_key") or "")


def _is_history_sync_turn(turn) -> bool:
    metadata = getattr(turn, "metadata", {}) or {}
    return bool(metadata.get("history_sync"))


def _history_match_rank(turn) -> int:
    return 1 if _is_history_sync_turn(turn) else 0


def _store_supports_index_status(store) -> bool:
    return bool(
        store is not None
        and hasattr(store, "get_canonical_turn")
        and hasattr(store, "list_memory_events")
        and hasattr(store, "list_memory_event_turn_ids")
    )
