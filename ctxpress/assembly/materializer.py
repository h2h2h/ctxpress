"""Materialize new memory AssemblyPlan as provider-safe context manifest."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass
from typing import Literal

from ctxpress.assembly.models import AssemblyPlan, CardDepth, ProjectedCard
from ctxpress.blocks.model import Atom
from ctxpress.hitl.manifest import build_manifest_plan, materialize_manifest_payload
from ctxpress.hitl.model import ManifestPlan, ManifestSection
from ctxpress.hitl.provider_graph import build_provider_graph
from ctxpress.memory.models import CanonicalTurn, RawEventContextRef
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.materializer import MaterializedPayload


@dataclass(frozen=True)
class AssemblyMaterialization:
    payload: dict
    materialized_payload: MaterializedPayload
    selected_card_ids: tuple[str, ...]
    manifest_plan: ManifestPlan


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

    grouped: dict[str, list[str]] = {
        "facts": [],
        "summaries": [],
        "tools": [],
        "sources": [],
    }
    refs: dict[str, list[str]] = {key: [] for key in grouped}
    ids: dict[str, list[str]] = {key: [] for key in grouped}
    for item in plan.items:
        if item.depth == "omit":
            continue
        card = card_by_id.get(item.card_id)
        if card is None:
            continue
        key = _section_key(card.card_kind)
        text = _text_for_depth(card, item.depth, store)
        if not text:
            continue
        grouped[key].append(f"{card.title} ({item.depth}): {text}")
        refs[key].extend(card.source_refs)
        ids[key].append(card.card_id)

    titles = {
        "facts": "Retrieved Facts",
        "summaries": "Retrieved Memory",
        "tools": "Retrieved Tool Evidence",
        "sources": "Retrieved Sources",
    }
    sections: list[ManifestSection] = []
    for key in ("facts", "summaries", "tools", "sources"):
        rows = grouped[key]
        if not rows:
            continue
        text = "\n".join(rows)
        sections.append(
            ManifestSection(
                section=key,  # type: ignore[arg-type]
                title=titles[key],
                text=text,
                card_ids=tuple(ids[key]),
                source_refs=tuple(dict.fromkeys(refs[key])),
                token_estimate=counter.count_text(text),
            )
        )
    return sections


def _section_key(kind: str) -> Literal["facts", "summaries", "tools", "sources"]:
    if kind == "fact":
        return "facts"
    if kind in {"tool_cluster", "tool_evidence"}:
        return "tools"
    if kind == "source_span":
        return "sources"
    return "summaries"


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
