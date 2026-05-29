"""Materialize new memory AssemblyPlan as provider-safe context manifest."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass

from ctxpress.assembly.models import AssemblyItem, AssemblyPlan, CardDepth, ProjectedCard
from ctxpress.blocks.model import Atom
from ctxpress.hitl.manifest import build_manifest_plan, materialize_manifest_payload
from ctxpress.hitl.model import ManifestPlan, ManifestSection
from ctxpress.hitl.provider_graph import build_provider_graph
from ctxpress.memory.models import CanonicalTurn, EventSummary, MemoryEvent, RawEventContextRef
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.materializer import MaterializedPayload


_TURN_SORT_FALLBACK = 1_000_000_000
_EVENT_BUNDLE_ORDER_HINT = (
    "Events below are ordered chronologically from oldest to newest by MemoryEvent order; "
    "event numbers and turn spans increase over time."
)
_EVENT_BUNDLE_UPDATE_HINT = (
    "When facts conflict, treat later events as possible updates to earlier events unless "
    "the current user request says otherwise."
)


@dataclass(frozen=True)
class AssemblyMaterialization:
    payload: dict
    materialized_payload: MaterializedPayload
    selected_card_ids: tuple[str, ...]
    manifest_plan: ManifestPlan


@dataclass(frozen=True)
class _SelectedMemoryCard:
    item: AssemblyItem
    card: ProjectedCard
    position: int


@dataclass
class _EventBundle:
    event_id: str
    event: MemoryEvent | None
    first_position: int
    selected: list[_SelectedMemoryCard]


def materialize_memory_assembly_plan(
    *,
    raw_payload: dict,
    provider_format: str,
    model: str,
    atoms: list[Atom],
    plan: AssemblyPlan,
    cards: tuple[ProjectedCard, ...],
    counter: TokenCounter,
    store,
) -> AssemblyMaterialization:
    card_by_id = {card.card_id: card for card in cards}
    sections = memory_manifest_sections(plan, card_by_id, counter, store)
    graph = build_provider_graph(raw_payload, provider_format, atoms, model)
    manifest_plan = build_manifest_plan(sections, graph)
    manifest_plan = dataclasses.replace(manifest_plan, wrapper="ctxpress_memory_context")
    if manifest_plan.sections and manifest_plan.insertion == "none":
        raise ValueError("no provider-safe memory manifest insertion slot")

    payload, manifest_metadata = materialize_manifest_payload(
        raw_payload,
        provider_format,
        manifest_plan,
        graph,
        counter,
        request_id=plan.request_id,
        plan_id=plan.plan_id,
    )
    selected_card_ids = tuple(
        item.card_id for item in plan.items if item.depth != "omit" and item.card_id in card_by_id
    )
    raw_json = _stable_json(raw_payload)
    payload_json = _stable_json(payload)
    original_tokens = counter.count_text(raw_json)
    materialized_tokens = int(manifest_metadata.get("token_estimate") or counter.count_text(payload_json))
    materialized = MaterializedPayload(
        materialized_payload_id=str(manifest_metadata["materialized_payload_id"]),
        plan_id=plan.plan_id,
        request_id=plan.request_id,
        provider_format=provider_format,
        payload=payload,
        token_estimate=materialized_tokens,
        plan_hash="sha256:plan:" + _sha(plan.as_dict()),
        original_payload_hash=str(manifest_metadata["original_payload_hash"]),
        materialized_payload_hash=str(manifest_metadata["materialized_payload_hash"]),
        cache_prefix_hash=None,
        changed_paths=tuple(manifest_metadata.get("changed_paths") or ()),
        changed_blocks=selected_card_ids,
        omitted_refs=(),
        diff_summary={
            "original_tokens": original_tokens,
            "materialized_tokens": materialized_tokens,
            "estimated_tokens_saved": max(0, original_tokens - materialized_tokens),
        },
        validation=dict(manifest_metadata.get("validation") or {"status": "ok", "errors": []}),
        fallback={"state": "none", "reason": None, "fallback_payload_hash": None},
        metadata={
            "assembly_mode": plan.mode,
            "generated_by": "auto_memory",
            "manifest_plan": manifest_plan.as_dict(),
            "assembly_plan": plan.as_dict(),
            "selected_card_ids": list(selected_card_ids),
        },
    )
    return AssemblyMaterialization(
        payload=payload,
        materialized_payload=materialized,
        selected_card_ids=selected_card_ids,
        manifest_plan=manifest_plan,
    )


def fallback_memory_materialized_payload(
    *,
    raw_payload: dict,
    provider_format: str,
    plan_id: str,
    request_id: str,
    counter: TokenCounter,
    reason: str,
    trace: dict[str, object] | None = None,
) -> MaterializedPayload:
    raw_json = _stable_json(raw_payload)
    raw_hash = _sha(raw_payload)
    metadata: dict[str, object] = {"generated_by": "auto_memory", "trace": dict(trace or {})}
    if isinstance(trace, dict) and isinstance(trace.get("assembly_plan"), dict):
        metadata["assembly_plan"] = dict(trace["assembly_plan"])
    return MaterializedPayload(
        materialized_payload_id="mat_" + raw_hash,
        plan_id=plan_id,
        request_id=request_id,
        provider_format=provider_format,
        payload=raw_payload,
        token_estimate=counter.count_text(raw_json),
        plan_hash="sha256:plan:" + _sha({"plan_id": plan_id, "fallback_reason": reason}),
        original_payload_hash="sha256:raw:" + raw_hash,
        materialized_payload_hash="sha256:mat:" + raw_hash,
        cache_prefix_hash=None,
        changed_paths=(),
        changed_blocks=(),
        omitted_refs=(),
        diff_summary={
            "original_tokens": counter.count_text(raw_json),
            "materialized_tokens": counter.count_text(raw_json),
            "estimated_tokens_saved": 0,
        },
        validation={"status": "fallback", "errors": [reason]},
        fallback={
            "state": "fallback_transparent",
            "reason": reason,
            "fallback_payload_hash": "sha256:raw:" + raw_hash,
        },
        metadata=metadata,
    )


def memory_manifest_sections(
    plan: AssemblyPlan,
    card_by_id: dict[str, ProjectedCard],
    counter: TokenCounter,
    store,
) -> list[ManifestSection]:
    """Render selected assembly cards into provider-neutral manifest sections."""

    bundles = _event_bundles(plan, card_by_id, store)
    rows: list[str] = []
    refs: list[str] = []
    ids: list[str] = []
    for bundle in sorted(bundles, key=_event_bundle_sort_key):
        bundle_rows, bundle_ids, bundle_refs = _render_event_bundle(bundle, store)
        if not bundle_rows:
            continue
        rows.extend(bundle_rows)
        refs.extend(bundle_refs)
        ids.extend(bundle_ids)

    if not rows:
        return []

    text = "\n".join([_EVENT_BUNDLE_ORDER_HINT, _EVENT_BUNDLE_UPDATE_HINT, *rows])
    return [
        ManifestSection(
            section="summaries",
            title="Relevant Memory Events",
            text=text,
            card_ids=tuple(dict.fromkeys(ids)),
            source_refs=tuple(dict.fromkeys(refs)),
            token_estimate=counter.count_text(text),
        )
    ]


def _event_bundles(
    plan: AssemblyPlan,
    card_by_id: dict[str, ProjectedCard],
    store,
) -> list[_EventBundle]:
    bundles: dict[str, _EventBundle] = {}
    for position, item in enumerate(plan.items):
        if item.depth == "omit":
            continue
        card = card_by_id.get(item.card_id)
        if card is None or card.card_kind == "source_span":
            continue
        event_id = card.origin_event_id.strip()
        event = _memory_event(store, event_id)
        group_id = event.event_id if event is not None else event_id or f"unknown:{position}"
        bundle = bundles.get(group_id)
        if bundle is None:
            bundle = _EventBundle(
                event_id=event.event_id if event is not None else event_id,
                event=event,
                first_position=position,
                selected=[],
            )
            bundles[group_id] = bundle
        bundle.selected.append(_SelectedMemoryCard(item=item, card=card, position=position))
    return list(bundles.values())


def _event_bundle_sort_key(bundle: _EventBundle) -> tuple[int, int, float, str]:
    event = bundle.event
    if event is None:
        return (1, bundle.first_position, 0.0, bundle.event_id)
    return (0, event.event_index, event.start_ts, event.event_id)


def _render_event_bundle(
    bundle: _EventBundle,
    store,
) -> tuple[list[str], list[str], list[str]]:
    rows: list[str] = [f"- {_event_header(bundle, store)}"]
    ids: list[str] = []
    refs: list[str] = []

    summary = _event_summary_text(bundle, store)
    if summary:
        rows.extend(_render_labeled_block("  - Summary:", summary, continuation_indent="    "))

    event_cards = _selected_cards_for_kinds(bundle, {"event"}, store)
    for selected in event_cards:
        ids.append(selected.card.card_id)
        refs.extend(selected.card.source_refs)

    facts = _selected_cards_for_kinds(bundle, {"fact"}, store)
    if facts:
        rows.append("  - Facts:")
        for selected in facts:
            card_rows = _render_selected_card(selected, store, indent="    ")
            if card_rows:
                rows.extend(card_rows)
                ids.append(selected.card.card_id)
                refs.extend(selected.card.source_refs)

    memory_cards = _selected_cards_for_kinds(bundle, {"turn", "segment", "atom"}, store)
    if memory_cards:
        rows.append("  - Turns:")
        for selected in memory_cards:
            card_rows = _render_selected_card(selected, store, indent="    ")
            if card_rows:
                rows.extend(card_rows)
                ids.append(selected.card.card_id)
                refs.extend(selected.card.source_refs)

    tool_cards = _selected_cards_for_kinds(bundle, {"tool_cluster", "tool_evidence"}, store)
    if tool_cards:
        rows.append("  - Tool Evidence:")
        for selected in tool_cards:
            card_rows = _render_selected_card(selected, store, indent="    ")
            if card_rows:
                rows.extend(card_rows)
                ids.append(selected.card.card_id)
                refs.extend(selected.card.source_refs)

    return rows if ids else [], ids, refs


def _event_header(bundle: _EventBundle, store) -> str:
    event = bundle.event
    if event is None:
        event_id = bundle.event_id or "unknown"
        return f"Event unknown: {event_id}"
    span = _event_turn_span(event, store)
    return f"Event {event.event_index}: {event.event_id} [{span}]"


def _event_turn_span(event: MemoryEvent, store) -> str:
    start = _turn(store, event.start_turn_id)
    end = _turn(store, event.end_turn_id)
    if start is not None and end is not None:
        return f"turns {start.turn_index}-{end.turn_index} ({event.start_turn_id} -> {event.end_turn_id})"
    return f"turns {event.start_turn_id} -> {event.end_turn_id}"


def _event_summary_text(bundle: _EventBundle, store) -> str:
    event = bundle.event
    if event is not None and event.summary_id and hasattr(store, "get_event_summary"):
        summary = store.get_event_summary(event.summary_id)
        if isinstance(summary, EventSummary) and summary.text.strip():
            return summary.text.strip()

    for selected in bundle.selected:
        if selected.card.card_kind in {"event", "segment", "atom"} and selected.card.preview_text.strip():
            return selected.card.preview_text.strip()
    for selected in bundle.selected:
        if selected.card.card_kind == "turn" and selected.card.preview_text.strip():
            return selected.card.preview_text.strip()
    return ""


def _selected_cards_for_kinds(
    bundle: _EventBundle,
    kinds: set[str],
    store,
) -> list[_SelectedMemoryCard]:
    selected = [row for row in bundle.selected if row.card.card_kind in kinds]
    return sorted(selected, key=lambda row: _card_chronology_sort_key(row, store))


def _card_chronology_sort_key(selected: _SelectedMemoryCard, store) -> tuple[int, int, str]:
    turn_index = _earliest_backing_turn_index(selected.card, store)
    return (turn_index, selected.position, selected.card.card_id)


def _earliest_backing_turn_index(card: ProjectedCard, store) -> int:
    indexes: list[int] = []
    for turn_id in card.backing_turn_ids:
        turn = _turn(store, turn_id)
        if turn is not None:
            indexes.append(turn.turn_index)
    if indexes:
        return min(indexes)

    event = _memory_event(store, card.origin_event_id)
    if event is not None:
        turn = _turn(store, event.start_turn_id)
        if turn is not None:
            return turn.turn_index
    return _TURN_SORT_FALLBACK


def _render_selected_card(
    selected: _SelectedMemoryCard,
    store,
    *,
    indent: str,
) -> list[str]:
    card = selected.card
    text = _text_for_depth(card, selected.item.depth, store).strip()
    if not text:
        return []
    label = f"{card.title} ({selected.item.depth})"
    return _render_labeled_block(f"{indent}- {label}:", text, continuation_indent=f"{indent}  ")


def _render_labeled_block(label: str, text: str, *, continuation_indent: str) -> list[str]:
    lines = [line.rstrip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return []
    return [f"{label} {lines[0]}", *(f"{continuation_indent}{line}" for line in lines[1:])]


def _memory_event(store, event_id: str) -> MemoryEvent | None:
    if not event_id or not hasattr(store, "get_memory_event"):
        return None
    event = store.get_memory_event(event_id)
    return event if isinstance(event, MemoryEvent) else None


def _text_for_depth(card: ProjectedCard, depth: CardDepth, store) -> str:
    if depth == "stub":
        refs = ", ".join(card.source_refs[:3])
        return f"{card.preview_text}" + (f" [refs: {refs}]" if refs else "")
    if depth in {"summary", "preview", "metadata"}:
        return card.preview_text
    if depth != "full":
        return ""
    if card.card_kind == "fact":
        return card.preview_text
    if card.card_kind in {"tool_cluster", "tool_evidence"}:
        return _tool_cluster_text(card, store) or card.preview_text
    if card.card_kind == "turn":
        return _turn_card_text(card, store) or card.preview_text
    if card.card_kind == "source_span":
        return card.preview_text
    if card.card_kind == "event":
        return card.preview_text
    return _raw_event_text(card.full_text_ref, store) or card.preview_text


def _tool_cluster_text(card: ProjectedCard, store) -> str:
    rows: list[str] = []
    for turn_id in card.backing_turn_ids:
        turn = _turn(store, turn_id)
        if turn is not None and turn.tool_outline.strip():
            rows.append(turn.tool_outline.strip())
    return "\n".join(rows)


def _turn_card_text(card: ProjectedCard, store) -> str:
    rows: list[str] = []
    for turn_id in card.backing_turn_ids:
        turn = _turn(store, turn_id)
        if turn is None:
            continue
        parts = [f"Turn {turn.turn_index}"]
        if turn.user_text:
            parts.append(f"User: {turn.user_text}")
        if turn.assistant_text:
            parts.append(f"Assistant: {turn.assistant_text}")
        if turn.tool_outline:
            parts.append(f"Tools: {turn.tool_outline}")
        rows.append("\n".join(parts))
    return "\n\n".join(rows)


def _raw_event_text(raw_context_ref_id: str | None, store) -> str:
    if not raw_context_ref_id or not hasattr(store, "get_raw_event_context_ref"):
        return ""
    ref = store.get_raw_event_context_ref(raw_context_ref_id)
    if not isinstance(ref, RawEventContextRef):
        return ""
    rows: list[str] = []
    for turn_id in ref.canonical_turn_ids:
        turn = _turn(store, turn_id)
        if turn is None:
            continue
        parts = [f"Turn {turn.turn_index}"]
        if turn.user_text:
            parts.append(f"User: {turn.user_text}")
        if turn.assistant_text:
            parts.append(f"Assistant: {turn.assistant_text}")
        if turn.tool_outline:
            parts.append(f"Tools: {turn.tool_outline}")
        rows.append("\n".join(parts))
    return "\n\n".join(rows)


def _turn(store, turn_id: str) -> CanonicalTurn | None:
    if not hasattr(store, "get_canonical_turn"):
        return None
    turn = store.get_canonical_turn(turn_id)
    return turn if isinstance(turn, CanonicalTurn) else None


def _stable_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha(value: object) -> str:
    raw = value if isinstance(value, str) else _stable_json(value)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
