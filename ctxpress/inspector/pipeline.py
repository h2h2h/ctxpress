"""Inspector read model for the memory/retrieval/assembly pipeline."""

from __future__ import annotations

from ctxpress.config import Config
from ctxpress.memory.canonical_turns import canonical_turn_from_request

_COMPARE_TEXT_LIMIT = 1200


def build_pipeline_trace_for_turn(
    turn,
    raw: dict | None,
    store,
    config: Config,
    session_id: str,
) -> dict:
    materialized = _latest_materialized_payload_record(store, turn.request_id)
    assembly_record = _latest_assembly_plan_record(store, turn.request_id)
    recipe = _recipe_for_request(store, turn.request_id)
    canonical = _canonicalization_trace(turn, raw, store, session_id)
    memory = _memory_pipeline_trace(store, config, session_id, turn.request_id)
    retrieval = _retrieval_pipeline_trace(materialized)
    assembly = _assembly_pipeline_trace(materialized, assembly_record)
    materialization = _materialization_pipeline_trace(materialized, recipe, turn)
    stages = [
        _stage_summary("canonicalization", canonical),
        _stage_summary("memory", memory),
        _stage_summary("retrieval", retrieval),
        _stage_summary("assembly", assembly),
        _stage_summary("materialization", materialization),
    ]
    return {
        "version": "pipeline_trace_v1",
        "request_id": turn.request_id,
        "session_id": session_id,
        "stages": stages,
        "canonicalization": canonical,
        "memory": memory,
        "retrieval": retrieval,
        "assembly": assembly,
        "materialization": materialization,
    }


def _canonicalization_trace(turn, raw: dict | None, store, session_id: str) -> dict:
    stored = _canonical_turn_for_request(store, session_id, turn.request_id)
    source = "store" if stored is not None else "reconstructed" if raw is not None else "unavailable"
    canonical = stored
    if canonical is None and raw is not None:
        canonical = canonical_turn_from_request(
            turn_id=turn.request_id,
            session_id=session_id,
            turn_index=0,
            timestamp=turn.timestamp,
            provider_format=turn.format,
            raw_body=raw,
            request_id=turn.request_id,
        )
    if canonical is None:
        return {
            "status": "unavailable",
            "source": source,
            "reason": "raw_request_unavailable",
            "provider_format": turn.format,
        }
    return {
        "status": "available",
        "source": source,
        "turn_id": canonical.turn_id,
        "turn_index": canonical.turn_index,
        "content_hash": canonical.content_hash,
        "provider_format": turn.format,
        "user_text_preview": _clip_compare_text(canonical.user_text)[:240],
        "assistant_text_available": bool(canonical.assistant_text.strip()),
        "tool_outline_available": bool(canonical.tool_outline.strip()),
        "source_refs": list(canonical.source_refs),
    }


def _memory_pipeline_trace(store, config: Config, session_id: str, request_id: str) -> dict:
    if not config.memory.enabled:
        return {"status": "disabled", "enabled": False}
    completed_turns = _completed_memory_turn_count(store, session_id, request_id)
    events = []
    if store is not None and hasattr(store, "list_memory_events"):
        try:
            events = list(store.list_memory_events(session_id) or [])
        except Exception:
            events = []
    active_events = [
        event for event in events if getattr(event, "lifecycle_state", "active") == "active"
    ]
    ready_events = [
        event
        for event in active_events
        if getattr(event, "summary_id", None) and getattr(event, "raw_context_ref_id", None)
    ]
    return {
        "status": "available" if ready_events else "index_missing",
        "enabled": True,
        "completed_turn_count": completed_turns,
        "run_after_turns": config.memory.run_after_turns,
        "event_count": len(active_events),
        "ready_event_count": len(ready_events),
        "events": [
            {
                "event_id": event.event_id,
                "event_index": event.event_index,
                "status": event.status,
                "lifecycle_state": event.lifecycle_state,
                "start_turn_id": event.start_turn_id,
                "end_turn_id": event.end_turn_id,
                "summary_id": event.summary_id,
                "boundary_anchor_id": event.boundary_anchor_id,
                "raw_context_ref_id": event.raw_context_ref_id,
                "turn_ids": list(_memory_event_turn_ids(store, event.event_id)),
            }
            for event in active_events[:8]
        ],
    }


def _retrieval_pipeline_trace(materialized: dict | None) -> dict:
    metadata = _materialized_metadata(materialized)
    candidate_set = _as_dict(metadata.get("candidate_set"))
    trace = _as_dict(candidate_set.get("retrieval_trace"))
    fallback_trace = _as_dict(metadata.get("trace"))
    if not trace:
        trace = _as_dict(fallback_trace.get("retrieval"))
    if not candidate_set and not trace:
        fallback = _materialized_fallback(materialized)
        return {
            "status": "unavailable",
            "reason": fallback.get("reason")
            or fallback_trace.get("fallback_reason")
            or "retrieval_trace_missing",
        }
    candidate_cards = candidate_set.get("candidate_cards")
    retrieved_events = candidate_set.get("retrieved_events")
    fallback_reason = trace.get("fallback_reason") or fallback_trace.get("fallback_reason")
    return {
        "status": "fallback" if fallback_reason else "available",
        "query_text_hash": candidate_set.get("query_text_hash") or trace.get("query_text_hash"),
        "query_embedding_model": candidate_set.get("query_embedding_model")
        or trace.get("query_embedding_model"),
        "candidate_card_count": len(candidate_cards)
        if isinstance(candidate_cards, list)
        else int(fallback_trace.get("candidate_card_count") or 0),
        "retrieved_event_count": len(retrieved_events) if isinstance(retrieved_events, list) else 0,
        "fallback_reason": fallback_reason,
        "trace": trace,
        "top_cards": _top_candidate_cards(candidate_cards),
    }


def _assembly_pipeline_trace(materialized: dict | None, assembly_record: dict | None) -> dict:
    metadata = _materialized_metadata(materialized)
    assembly_plan = _as_dict(metadata.get("assembly_plan"))
    trace = _as_dict(metadata.get("trace"))
    if not assembly_plan:
        assembly_plan = _as_dict(trace.get("assembly_plan"))
    if not assembly_plan and assembly_record:
        assembly_plan = assembly_record
    if not assembly_plan:
        fallback = _materialized_fallback(materialized)
        return {
            "status": "unavailable",
            "reason": fallback.get("reason") or trace.get("fallback_reason") or "assembly_plan_missing",
        }
    items = [item for item in assembly_plan.get("items") or [] if isinstance(item, dict)]
    selected = [item for item in items if item.get("depth") != "omit"]
    return {
        "status": "available",
        "plan_id": assembly_plan.get("plan_id"),
        "mode": assembly_plan.get("mode"),
        "budget": _as_dict(assembly_plan.get("budget")),
        "item_count": len(items),
        "selected_item_count": len(selected),
        "selected_tokens": sum(
            int(item.get("token_cost") or item.get("token_estimate") or 0) for item in selected
        ),
        "items": [
            {
                "card_id": item.get("card_id") or item.get("block_id") or item.get("item_id"),
                "card_kind": item.get("card_kind"),
                "depth": item.get("depth"),
                "placement": item.get("placement"),
                "token_cost": item.get("token_cost") or item.get("token_estimate"),
                "reason": item.get("reason") or item.get("rationale"),
            }
            for item in items[:12]
        ],
        "decision_trace": [
            dict(row)
            for row in (assembly_plan.get("decision_trace") or [])
            if isinstance(row, dict)
        ][:12],
    }


def _materialization_pipeline_trace(materialized: dict | None, recipe, turn) -> dict:
    if not materialized:
        if recipe is None:
            return {"status": "none", "reason": "materialized_payload_missing"}
        return {
            "status": str(recipe.metadata.apply_status),
            "recipe_id": recipe.recipe_id,
            "source": recipe.metadata.source,
            "reason": "recipe_without_materialized_trace",
        }
    fallback = _materialized_fallback(materialized)
    validation = _as_dict(materialized.get("validation"))
    return {
        "status": str(fallback.get("state") or validation.get("status") or "available"),
        "materialized_payload_id": materialized.get("materialized_payload_id"),
        "plan_id": materialized.get("plan_id"),
        "provider_format": materialized.get("provider_format") or turn.format,
        "token_estimate": materialized.get("token_estimate"),
        "diff_summary": _as_dict(materialized.get("diff_summary")),
        "changed_paths": list(materialized.get("changed_paths") or []),
        "changed_blocks": list(materialized.get("changed_blocks") or []),
        "validation": validation,
        "fallback": fallback,
        "manifest_plan": _as_dict(_materialized_metadata(materialized).get("manifest_plan")),
        "payload_hash": materialized.get("materialized_payload_hash"),
    }


def _stage_summary(name: str, detail: dict) -> dict:
    status = str(detail.get("status") or "unknown")
    return {
        "stage": name,
        "status": status,
        "ok": status in {"available", "ok", "applied", "none"},
        "reason": detail.get("reason") or detail.get("fallback_reason"),
    }


def _canonical_turn_for_request(store, session_id: str, request_id: str):
    if store is None or not hasattr(store, "list_canonical_turns"):
        return None
    try:
        turns = store.list_canonical_turns(session_id)
    except Exception:
        return None
    for turn in turns:
        if getattr(turn, "request_id", None) == request_id or getattr(turn, "turn_id", None) == request_id:
            return turn
    return None


def _completed_memory_turn_count(store, session_id: str, current_request_id: str) -> int:
    if store is None or not hasattr(store, "list_canonical_turns"):
        return 0
    try:
        turns = store.list_canonical_turns(session_id)
    except Exception:
        return 0
    return sum(
        1
        for turn in turns
        if getattr(turn, "request_id", None) != current_request_id
        and bool(str(getattr(turn, "assistant_text", "") or "").strip())
    )


def _memory_event_turn_ids(store, event_id: str) -> tuple[str, ...]:
    if store is None or not hasattr(store, "list_memory_event_turn_ids"):
        return ()
    try:
        return tuple(str(turn_id) for turn_id in store.list_memory_event_turn_ids(event_id))
    except Exception:
        return ()


def _latest_materialized_payload_record(store, request_id: str) -> dict | None:
    if store is None or not hasattr(store, "list_materialized_payload_records"):
        return None
    try:
        rows = store.list_materialized_payload_records(request_id=request_id, limit=1)
    except Exception:
        return None
    return rows[0] if rows else None


def _latest_assembly_plan_record(store, request_id: str) -> dict | None:
    if store is None or not hasattr(store, "list_assembly_plan_records"):
        return None
    try:
        rows = store.list_assembly_plan_records(request_id=request_id, limit=1)
    except Exception:
        return None
    return rows[0] if rows else None


def _recipe_for_request(store, request_id: str):
    if store is not None and hasattr(store, "get_recipe_for_request"):
        return store.get_recipe_for_request(request_id)
    return None


def _materialized_metadata(materialized: dict | None) -> dict:
    if not isinstance(materialized, dict):
        return {}
    return _as_dict(materialized.get("metadata"))


def _materialized_fallback(materialized: dict | None) -> dict:
    if not isinstance(materialized, dict):
        return {}
    return _as_dict(materialized.get("fallback"))


def _top_candidate_cards(candidate_cards) -> list[dict]:
    if not isinstance(candidate_cards, list):
        return []
    rows = []
    for card in candidate_cards[:8]:
        if not isinstance(card, dict):
            continue
        rows.append(
            {
                "card_id": card.get("card_id"),
                "card_kind": card.get("card_kind"),
                "origin_event_id": card.get("origin_event_id"),
                "retrieval_score": card.get("retrieval_score"),
                "available_depths": list(card.get("available_depths") or []),
            }
        )
    return rows


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _clip_compare_text(text: str) -> str:
    if len(text) <= _COMPARE_TEXT_LIMIT:
        return text
    return text[:_COMPARE_TEXT_LIMIT].rstrip() + "\n..."
