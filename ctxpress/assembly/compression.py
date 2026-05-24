"""MemoryEvent compression planning for auto context assembly."""

from __future__ import annotations

import dataclasses
import hashlib
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from ctxpress.hitl.model import ManifestSection
from ctxpress.memory.models import CanonicalTurn, EventSummary, MemoryEvent, RawEventContextRef

if TYPE_CHECKING:
    from ctxpress.config import Config


CompressionDecisionState = Literal["none", "compress", "defer", "blocked"]
CompressionReason = Literal[
    "disabled",
    "below_soft_threshold",
    "cache_warm_defer",
    "cache_cold",
    "hard_budget_force_flush",
    "already_flushed",
    "index_not_ready",
    "no_eligible_events",
]


@dataclass(frozen=True)
class CompressedEventSpan:
    event_id: str
    summary_id: str
    raw_context_ref_id: str
    summary_text: str
    summary_status: str
    replaced_turn_ids: tuple[str, ...]
    overlapped_recent_turn_ids: tuple[str, ...] = ()
    skipped_turn_ids: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()
    original_token_estimate: int = 0
    summary_token_estimate: int = 0
    estimated_tokens_saved: int = 0
    reason: str = "selected"
    summary_hash: str = ""
    first_turn_index: int = 0
    last_turn_index: int = 0

    def as_dict(self) -> dict[str, object]:
        data = dataclasses.asdict(self)
        data["replaced_turn_ids"] = list(self.replaced_turn_ids)
        data["overlapped_recent_turn_ids"] = list(self.overlapped_recent_turn_ids)
        data["skipped_turn_ids"] = list(self.skipped_turn_ids)
        data["source_refs"] = list(self.source_refs)
        return data


@dataclass(frozen=True)
class DeferredEventSpan:
    event_id: str
    summary_id: str | None
    turn_ids: tuple[str, ...]
    reason: str

    def as_dict(self) -> dict[str, object]:
        data = dataclasses.asdict(self)
        data["turn_ids"] = list(self.turn_ids)
        return data


@dataclass(frozen=True)
class CompressionPlan:
    plan_id: str
    request_id: str
    state: CompressionDecisionState
    reason: CompressionReason
    raw_payload_tokens: int
    managed_window_tokens: int
    soft_threshold_tokens: int
    hard_threshold_tokens: int
    cache_age_s: float | None
    cache_ttl_s: int
    recent_full_turn_ids: tuple[str, ...] = ()
    protected_turn_ids: tuple[str, ...] = ()
    compressed_events: tuple[CompressedEventSpan, ...] = ()
    deferred_events: tuple[DeferredEventSpan, ...] = ()
    kept_full_turn_ids: tuple[str, ...] = ()
    metadata: dict[str, object] = field(default_factory=dict)

    @property
    def has_compression(self) -> bool:
        return bool(self.compressed_events)

    def as_dict(self) -> dict[str, object]:
        return {
            "plan_id": self.plan_id,
            "request_id": self.request_id,
            "state": self.state,
            "reason": self.reason,
            "raw_payload_tokens": self.raw_payload_tokens,
            "managed_window_tokens": self.managed_window_tokens,
            "soft_threshold_tokens": self.soft_threshold_tokens,
            "hard_threshold_tokens": self.hard_threshold_tokens,
            "cache_age_s": self.cache_age_s,
            "cache_ttl_s": self.cache_ttl_s,
            "recent_full_turn_ids": list(self.recent_full_turn_ids),
            "protected_turn_ids": list(self.protected_turn_ids),
            "compressed_events": [event.as_dict() for event in self.compressed_events],
            "deferred_events": [event.as_dict() for event in self.deferred_events],
            "kept_full_turn_ids": list(self.kept_full_turn_ids),
            "metadata": dict(self.metadata),
        }


def build_compression_plan(
    *,
    request_id: str,
    session_id: str,
    config: Config,
    store: object | None,
    counter: object,
    raw_payload_tokens: int,
    context_window: int,
    index_state: str,
    visible_history_turn_ids: tuple[str, ...],
    recent_full_turn_ids: tuple[str, ...],
    protected_turn_ids: tuple[str, ...],
    state_store: dict[str, dict[str, Any]] | None = None,
    now: float | None = None,
) -> CompressionPlan:
    now = time.time() if now is None else now
    managed_window = _managed_window(config, context_window)
    soft_ratio = config.auto.compression_soft_threshold
    if soft_ratio is None:
        soft_ratio = config.auto.assembly_threshold
    hard_ratio = max(float(config.auto.compression_hard_threshold), float(soft_ratio))
    soft_tokens = int(managed_window * float(soft_ratio)) if managed_window > 0 else 0
    hard_tokens = int(managed_window * hard_ratio) if managed_window > 0 else 0
    cache_ttl = int(config.auto.compression_cache_ttl_s or 0)
    cache_state = _state_for_session(state_store, session_id)
    last_request_time = _float(cache_state.get("last_request_time"))
    cache_age = now - last_request_time if last_request_time > 0 else None
    cache_is_cold = (
        cache_ttl <= 0
        or (cache_age is not None and cache_age >= cache_ttl)
    )

    base = {
        "compression_path_enabled": config.auto.compression_path_enabled,
        "compression_cache_defer_enabled": config.auto.compression_cache_defer_enabled,
        "cache_known": cache_age is not None,
    }
    if not config.auto.compression_path_enabled:
        return _empty_plan(
            request_id=request_id,
            reason="disabled",
            raw_payload_tokens=raw_payload_tokens,
            managed_window=managed_window,
            soft_tokens=soft_tokens,
            hard_tokens=hard_tokens,
            cache_age=cache_age,
            cache_ttl=cache_ttl,
            recent_full_turn_ids=recent_full_turn_ids,
            protected_turn_ids=protected_turn_ids,
            kept_full_turn_ids=recent_full_turn_ids,
            metadata=base,
        )
    if index_state != "caught_up":
        return _empty_plan(
            request_id=request_id,
            state="blocked",
            reason="index_not_ready",
            raw_payload_tokens=raw_payload_tokens,
            managed_window=managed_window,
            soft_tokens=soft_tokens,
            hard_tokens=hard_tokens,
            cache_age=cache_age,
            cache_ttl=cache_ttl,
            recent_full_turn_ids=recent_full_turn_ids,
            protected_turn_ids=protected_turn_ids,
            kept_full_turn_ids=recent_full_turn_ids,
            metadata={**base, "index_state": index_state},
        )

    eligible = _eligible_compression_events(
        store=store,
        session_id=session_id,
        visible_history_turn_ids=visible_history_turn_ids,
        protected_turn_ids=protected_turn_ids,
        allow_fallback_summaries=config.auto.compression_allow_fallback_summaries,
        counter=counter,
    )
    flushed_events = dict(cache_state.get("flushed_events") or {})
    selected: list[CompressedEventSpan] = []
    deferred: list[DeferredEventSpan] = []
    selected_ids: set[str] = set()
    for event in eligible:
        previous_hash = str(flushed_events.get(event.event_id) or "")
        if previous_hash and previous_hash == event.summary_hash:
            selected.append(dataclasses.replace(event, reason="already_flushed"))
            selected_ids.add(event.event_id)

    allow_new = False
    reason: CompressionReason = "below_soft_threshold"
    if managed_window <= 0:
        reason = "below_soft_threshold"
    elif raw_payload_tokens >= hard_tokens:
        allow_new = True
        reason = "hard_budget_force_flush"
    elif raw_payload_tokens >= soft_tokens:
        if config.auto.compression_cache_defer_enabled and not cache_is_cold:
            reason = "cache_warm_defer"
        else:
            allow_new = True
            reason = "cache_cold"

    if allow_new:
        projected_tokens = raw_payload_tokens - sum(
            event.estimated_tokens_saved for event in selected
        )
        target_tokens = soft_tokens if soft_tokens > 0 else managed_window
        for event in eligible:
            if event.event_id in selected_ids:
                continue
            selected.append(dataclasses.replace(event, reason=reason))
            selected_ids.add(event.event_id)
            projected_tokens -= event.estimated_tokens_saved
            if target_tokens > 0 and projected_tokens <= target_tokens:
                break
    elif reason == "cache_warm_defer":
        for event in eligible:
            if event.event_id in selected_ids:
                continue
            deferred.append(
                DeferredEventSpan(
                    event_id=event.event_id,
                    summary_id=event.summary_id,
                    turn_ids=event.replaced_turn_ids,
                    reason=reason,
                )
            )

    if selected:
        plan_state: CompressionDecisionState = "compress"
        plan_reason = reason if allow_new else "already_flushed"
    elif deferred:
        plan_state = "defer"
        plan_reason = "cache_warm_defer"
    elif not eligible:
        plan_state = "none"
        plan_reason = "no_eligible_events"
    else:
        plan_state = "none"
        plan_reason = reason

    return CompressionPlan(
        plan_id=f"compression:{request_id}",
        request_id=request_id,
        state=plan_state,
        reason=plan_reason,
        raw_payload_tokens=max(0, int(raw_payload_tokens)),
        managed_window_tokens=max(0, int(managed_window)),
        soft_threshold_tokens=max(0, int(soft_tokens)),
        hard_threshold_tokens=max(0, int(hard_tokens)),
        cache_age_s=round(cache_age, 3) if cache_age is not None else None,
        cache_ttl_s=cache_ttl,
        recent_full_turn_ids=recent_full_turn_ids,
        protected_turn_ids=protected_turn_ids,
        compressed_events=tuple(selected),
        deferred_events=tuple(deferred),
        kept_full_turn_ids=recent_full_turn_ids,
        metadata={
            **base,
            "eligible_event_count": len(eligible),
            "flushed_event_count": len(flushed_events),
            "allow_new_compression": allow_new,
        },
    )


def update_compression_state(
    state_store: dict[str, dict[str, Any]] | None,
    *,
    session_id: str,
    plan: CompressionPlan | None,
    now: float | None = None,
) -> None:
    if state_store is None:
        return
    now = time.time() if now is None else now
    state = _state_for_session(state_store, session_id)
    state["last_request_time"] = now
    if plan is None:
        return
    flushed = dict(state.get("flushed_events") or {})
    for event in plan.compressed_events:
        flushed[event.event_id] = event.summary_hash
    state["flushed_events"] = flushed
    state["updated_at"] = now


def compression_manifest_sections(
    plan: CompressionPlan | None,
    counter: object,
) -> list[ManifestSection]:
    if plan is None or not plan.compressed_events:
        return []
    rows: list[str] = []
    refs: list[str] = []
    ids: list[str] = []
    for event in plan.compressed_events:
        refs.extend(event.source_refs)
        ids.append(f"compression:{event.event_id}")
        overlap = ""
        if event.overlapped_recent_turn_ids:
            overlap = (
                " [recent full turns kept: "
                + ", ".join(event.overlapped_recent_turn_ids)
                + "]"
            )
        rows.append(
            f"MemoryEvent {event.event_id} (summary): {event.summary_text}{overlap}"
        )
    text = "\n".join(rows)
    return [
        ManifestSection(
            section="summaries",
            title="Compressed Conversation History",
            text=text,
            card_ids=tuple(ids),
            source_refs=tuple(dict.fromkeys(refs)),
            token_estimate=_count_text(counter, text),
        )
    ]


def _eligible_compression_events(
    *,
    store: object | None,
    session_id: str,
    visible_history_turn_ids: tuple[str, ...],
    protected_turn_ids: tuple[str, ...],
    allow_fallback_summaries: bool,
    counter: object,
) -> tuple[CompressedEventSpan, ...]:
    if (
        store is None
        or not visible_history_turn_ids
        or not hasattr(store, "list_memory_events")
        or not hasattr(store, "get_event_summary")
        or not hasattr(store, "get_raw_event_context_ref")
        or not hasattr(store, "get_canonical_turn")
    ):
        return ()
    visible = set(visible_history_turn_ids)
    protected = set(protected_turn_ids)
    events = [
        event
        for event in store.list_memory_events(session_id) or ()
        if isinstance(event, MemoryEvent)
        and event.lifecycle_state == "active"
        and event.status == "closed"
        and event.summary_id
        and event.raw_context_ref_id
    ]
    candidates: list[CompressedEventSpan] = []
    for event in sorted(events, key=lambda row: (row.event_index, row.event_id)):
        summary = store.get_event_summary(event.summary_id)
        raw_ref = store.get_raw_event_context_ref(event.raw_context_ref_id)
        if not isinstance(summary, EventSummary) or not isinstance(raw_ref, RawEventContextRef):
            continue
        if summary.summary_status != "ready" and not (
            allow_fallback_summaries and summary.summary_status == "fallback"
        ):
            continue
        event_turn_ids = tuple(turn_id for turn_id in raw_ref.canonical_turn_ids if turn_id in visible)
        if not event_turn_ids:
            continue
        replaced_turn_ids = tuple(turn_id for turn_id in event_turn_ids if turn_id not in protected)
        if not replaced_turn_ids:
            continue
        overlapped = tuple(turn_id for turn_id in event_turn_ids if turn_id in protected)
        skipped = tuple(turn_id for turn_id in raw_ref.canonical_turn_ids if turn_id not in visible)
        turns = tuple(
            turn
            for turn_id in replaced_turn_ids
            if isinstance((turn := store.get_canonical_turn(turn_id)), CanonicalTurn)
        )
        if not turns:
            continue
        original_text = "\n\n".join(_turn_text(turn) for turn in turns).strip()
        summary_text = summary.text.strip()
        if not original_text or not summary_text:
            continue
        original_tokens = _count_text(counter, original_text)
        summary_tokens = _count_text(counter, summary_text)
        saved = original_tokens - summary_tokens
        if saved <= 0:
            continue
        first_index = min(turn.turn_index for turn in turns)
        last_index = max(turn.turn_index for turn in turns)
        candidates.append(
            CompressedEventSpan(
                event_id=event.event_id,
                summary_id=summary.summary_id,
                raw_context_ref_id=raw_ref.raw_context_ref_id,
                summary_text=summary_text,
                summary_status=summary.summary_status,
                replaced_turn_ids=replaced_turn_ids,
                overlapped_recent_turn_ids=overlapped,
                skipped_turn_ids=skipped,
                source_refs=raw_ref.source_refs,
                original_token_estimate=original_tokens,
                summary_token_estimate=summary_tokens,
                estimated_tokens_saved=saved,
                reason="eligible",
                summary_hash=summary.content_hash or _sha(summary_text),
                first_turn_index=first_index,
                last_turn_index=last_index,
            )
        )
    return tuple(candidates)


def _empty_plan(
    *,
    request_id: str,
    reason: CompressionReason,
    raw_payload_tokens: int,
    managed_window: int,
    soft_tokens: int,
    hard_tokens: int,
    cache_age: float | None,
    cache_ttl: int,
    recent_full_turn_ids: tuple[str, ...],
    protected_turn_ids: tuple[str, ...],
    kept_full_turn_ids: tuple[str, ...],
    metadata: dict[str, object],
    state: CompressionDecisionState = "none",
) -> CompressionPlan:
    return CompressionPlan(
        plan_id=f"compression:{request_id}",
        request_id=request_id,
        state=state,
        reason=reason,
        raw_payload_tokens=max(0, int(raw_payload_tokens)),
        managed_window_tokens=max(0, int(managed_window)),
        soft_threshold_tokens=max(0, int(soft_tokens)),
        hard_threshold_tokens=max(0, int(hard_tokens)),
        cache_age_s=round(cache_age, 3) if cache_age is not None else None,
        cache_ttl_s=cache_ttl,
        recent_full_turn_ids=recent_full_turn_ids,
        protected_turn_ids=protected_turn_ids,
        kept_full_turn_ids=kept_full_turn_ids,
        metadata=metadata,
    )


def _managed_window(config: Config, context_window: int) -> int:
    managed = int(config.auto.managed_context_window_tokens or 0)
    if managed > 0:
        return managed
    return max(0, int(context_window or 0))


def _state_for_session(
    state_store: dict[str, dict[str, Any]] | None,
    session_id: str,
) -> dict[str, Any]:
    if state_store is None:
        return {}
    return state_store.setdefault(session_id, {})


def _turn_text(turn: CanonicalTurn) -> str:
    parts = [f"Turn {turn.turn_index}"]
    if turn.user_text:
        parts.append(f"User: {turn.user_text}")
    if turn.assistant_text:
        parts.append(f"Assistant: {turn.assistant_text}")
    if turn.tool_outline:
        parts.append(f"Tools: {turn.tool_outline}")
    return "\n".join(parts)


def _count_text(counter: object, text: str) -> int:
    if hasattr(counter, "count_text"):
        return max(0, int(counter.count_text(text)))
    return max(1, len(text) // 4)


def _float(value: object) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
