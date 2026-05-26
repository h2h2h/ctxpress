"""Inspector read model for the memory/retrieval/assembly pipeline."""

from __future__ import annotations

from ctxpress.config import Config
from ctxpress.memory.canonical_turns import (
    canonical_turn_from_request,
    canonical_turn_semantic_hash,
)
from ctxpress.memory.facts import MEMORY_FACT_FALLBACK_RATIONALE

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
    add_memory = _add_memory_pipeline_trace(materialized)
    assembly = _assembly_pipeline_trace(materialized, assembly_record)
    materialization = _materialization_pipeline_trace(materialized, recipe, turn)
    stages = [
        _stage_summary("canonicalization", canonical),
        _stage_summary("memory", memory),
        _stage_summary("retrieval", retrieval),
        _stage_summary("add_memory", add_memory),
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
        "add_memory": add_memory,
        "assembly": assembly,
        "materialization": materialization,
    }


def _canonicalization_trace(turn, raw: dict | None, store, session_id: str) -> dict:
    stored = _canonical_turn_for_request(store, session_id, turn.request_id)
    source = (
        "store" if stored is not None else "reconstructed" if raw is not None else "unavailable"
    )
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
    topic_signals_by_turn = _topic_signals_by_turn(store, session_id)
    event_rows = []
    for event in active_events[:8]:
        turn_ids = tuple(_memory_event_turn_ids(store, event.event_id))
        summary = _event_summary_trace(store, getattr(event, "summary_id", None))
        anchor = _boundary_anchor_trace(store, getattr(event, "boundary_anchor_id", None))
        raw_context = _raw_event_context_trace(store, getattr(event, "raw_context_ref_id", None))
        event_status = str(getattr(event, "status", "") or "")
        turn_facts_by_id: dict[str, list[dict]] = {}
        if event_status == "closed":
            facts = _memory_event_fact_traces(
                store,
                event,
                raw_context,
                turn_ids,
                statuses={"active", "conflict"},
            )
        else:
            facts = []
            turn_facts_by_id = _memory_event_turn_fact_traces(store, event, turn_ids)
        turns = _memory_event_turn_traces(
            store,
            session_id,
            turn_ids,
            topic_signals_by_turn,
            turn_facts_by_id=turn_facts_by_id,
        )
        event_rows.append(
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
                "turn_ids": list(turn_ids),
                "summary": summary,
                "boundary_anchor": anchor,
                "raw_context": raw_context,
                "facts": facts,
                "turns": turns,
            }
        )
    return {
        "status": "available" if ready_events else "index_missing",
        "enabled": True,
        "completed_turn_count": completed_turns,
        "auto_trigger": "token_pressure",
        "assembly_threshold": config.auto.assembly_threshold,
        "run_after_turns_compat": config.memory.run_after_turns,
        "event_count": len(active_events),
        "ready_event_count": len(ready_events),
        "events": event_rows,
    }


def _retrieval_pipeline_trace(materialized: dict | None) -> dict:
    metadata = _materialized_metadata(materialized)
    candidate_set = _as_dict(metadata.get("candidate_set"))
    candidate_metadata = _as_dict(candidate_set.get("metadata"))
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
    retrieved_turns = candidate_set.get("retrieved_turns")
    event_scores = (
        retrieved_events if isinstance(retrieved_events, list) else trace.get("event_scores")
    )
    turn_scores = retrieved_turns if isinstance(retrieved_turns, list) else trace.get("turn_scores")
    fallback_reason = trace.get("fallback_reason")
    return {
        "status": "fallback" if fallback_reason else "available",
        "query_text_hash": candidate_set.get("query_text_hash") or trace.get("query_text_hash"),
        "query_embedding_model": candidate_set.get("query_embedding_model")
        or trace.get("query_embedding_model"),
        "candidate_card_count": len(candidate_cards)
        if isinstance(candidate_cards, list)
        else int(fallback_trace.get("candidate_card_count") or 0),
        "retrieved_event_count": len(retrieved_events) if isinstance(retrieved_events, list) else 0,
        "retrieved_turn_count": len(retrieved_turns) if isinstance(retrieved_turns, list) else 0,
        "fallback_reason": fallback_reason,
        "event_recall": _event_recall_rows(event_scores),
        "turn_rerank": _turn_rerank_rows(turn_scores),
        "card_projection": _card_projection_trace(candidate_cards, candidate_metadata, trace),
        "trace": trace,
        "top_cards": _top_candidate_cards(candidate_cards),
    }


def _add_memory_pipeline_trace(materialized: dict | None) -> dict:
    metadata = _materialized_metadata(materialized)
    trace = _as_dict(metadata.get("trace"))
    add_memory = _as_dict(trace.get("add_memory"))
    if not add_memory:
        return {"status": "unavailable", "reason": "add_memory_trace_missing"}
    accepted = int(add_memory.get("accepted_card_count") or 0)
    rejected_coverage = int(add_memory.get("rejected_context_coverage_count") or 0)
    rejected_relevance = int(add_memory.get("rejected_low_relevance_count") or 0)
    return {
        "status": "available",
        "candidate_card_count": int(add_memory.get("candidate_card_count") or 0),
        "accepted_card_count": accepted,
        "rejected_low_relevance_count": rejected_relevance,
        "rejected_context_coverage_count": rejected_coverage,
        "rejected_already_visible_count": int(
            add_memory.get("rejected_already_visible_count") or 0
        ),
        "rejected_current_turn_overlap_count": int(
            add_memory.get("rejected_current_turn_overlap_count") or 0
        ),
        "memory_card_min_score": add_memory.get("memory_card_min_score"),
        "context_coverage_filter_enabled": bool(
            add_memory.get("context_coverage_filter_enabled")
        ),
        "context_coverage": _as_dict(add_memory.get("context_coverage")),
        "rejected_context_coverage": [
            dict(row)
            for row in (add_memory.get("rejected_context_coverage") or [])
            if isinstance(row, dict)
        ][:12],
    }


def _assembly_pipeline_trace(materialized: dict | None, assembly_record: dict | None) -> dict:
    metadata = _materialized_metadata(materialized)
    assembly_plan = _as_dict(metadata.get("assembly_plan"))
    trace = _as_dict(metadata.get("trace"))
    candidate_set = _as_dict(metadata.get("candidate_set"))
    candidate_cards = candidate_set.get("candidate_cards")
    candidate_card_rows = candidate_cards if isinstance(candidate_cards, list) else []
    candidate_by_id = {
        str(card.get("card_id") or ""): card
        for card in candidate_card_rows
        if isinstance(card, dict)
    }
    if not assembly_plan:
        assembly_plan = _as_dict(trace.get("assembly_plan"))
    if not assembly_plan and assembly_record:
        assembly_plan = assembly_record
    if not assembly_plan:
        fallback = _materialized_fallback(materialized)
        return {
            "status": "unavailable",
            "reason": fallback.get("reason")
            or trace.get("fallback_reason")
            or "assembly_plan_missing",
        }
    items = [item for item in assembly_plan.get("items") or [] if isinstance(item, dict)]
    selected = [item for item in items if item.get("depth") != "omit"]
    return {
        "status": "available",
        "auto_context_state": _as_dict(trace.get("auto_context_state")),
        "materialization_strategy": metadata.get("materialization_strategy")
        or trace.get("materialization_strategy"),
        "plan_id": assembly_plan.get("plan_id"),
        "mode": assembly_plan.get("mode"),
        "budget": _as_dict(assembly_plan.get("budget")),
        "item_count": len(items),
        "selected_item_count": len(selected),
        "selected_tokens": sum(
            int(item.get("token_cost") or item.get("token_estimate") or 0) for item in selected
        ),
        "items": [_assembly_item_trace(item, candidate_by_id) for item in items[:12]],
        "decision_trace": [
            dict(row)
            for row in (assembly_plan.get("decision_trace") or [])
            if isinstance(row, dict)
        ][:12],
    }


def _assembly_item_trace(item: dict, candidate_by_id: dict[str, dict]) -> dict:
    card_id = str(item.get("card_id") or item.get("block_id") or item.get("item_id") or "")
    card = _as_dict(candidate_by_id.get(card_id))
    provenance = _as_dict(card.get("provenance"))
    origin_event_id = (
        item.get("origin_event_id") or card.get("origin_event_id") or provenance.get("event_id")
    )
    source_refs = item.get("source_refs")
    if not source_refs:
        source_refs = card.get("source_refs")
    return {
        "card_id": card_id,
        "card_kind": item.get("card_kind") or card.get("card_kind"),
        "depth": item.get("depth"),
        "placement": item.get("placement"),
        "token_cost": item.get("token_cost") or item.get("token_estimate"),
        "reason": item.get("reason") or item.get("rationale"),
        "origin_event_id": origin_event_id,
        "title": card.get("title"),
        "preview_text": card.get("preview_text"),
        "source_refs": list(source_refs or ()),
        "backing_turn_ids": list(card.get("backing_turn_ids") or ()),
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
            "hitl_lineage": _recipe_hitl_lineage(recipe),
        }
    fallback = _materialized_fallback(materialized)
    validation = _as_dict(materialized.get("validation"))
    metadata = _materialized_metadata(materialized)
    trace = _as_dict(metadata.get("trace"))
    materialization_strategy = metadata.get("materialization_strategy") or trace.get(
        "materialization_strategy"
    )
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
        "manifest_plan": _as_dict(metadata.get("manifest_plan")),
        "auto_context_state": _as_dict(trace.get("auto_context_state")),
        "materialization_strategy": materialization_strategy,
        "replacement": _replacement_materialization_trace(
            materialized,
            metadata,
            materialization_strategy,
        ),
        "internal_detail_tools": _as_dict(trace.get("internal_detail_tools")),
        "hitl_lineage": _hitl_lineage_trace(metadata, recipe),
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
        if (
            getattr(turn, "request_id", None) == request_id
            or getattr(turn, "turn_id", None) == request_id
        ):
            return turn
    return None


def _completed_memory_turn_count(store, session_id: str, current_request_id: str) -> int:
    from ctxpress.memory.logical_turns import is_closed_logical_turn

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
        and is_closed_logical_turn(turn)
    )


def _memory_event_turn_ids(store, event_id: str) -> tuple[str, ...]:
    if store is None or not hasattr(store, "list_memory_event_turn_ids"):
        return ()
    try:
        turn_ids = tuple(str(turn_id) for turn_id in store.list_memory_event_turn_ids(event_id))
    except Exception:
        return ()
    return _dedupe_memory_event_turn_ids(store, turn_ids)


def _dedupe_memory_event_turn_ids(store, turn_ids: tuple[str, ...]) -> tuple[str, ...]:
    if not turn_ids or store is None or not hasattr(store, "get_canonical_turn"):
        return turn_ids
    rows: list[tuple[str, str | None, bool]] = []
    non_history_hashes: set[str] = set()
    seen_turn_ids: set[str] = set()
    for turn_id in turn_ids:
        if turn_id in seen_turn_ids:
            continue
        seen_turn_ids.add(turn_id)
        try:
            turn = store.get_canonical_turn(turn_id)
        except Exception:
            turn = None
        if turn is None:
            rows.append((turn_id, None, False))
            continue
        semantic_hash = canonical_turn_semantic_hash(turn)
        is_history = bool((getattr(turn, "metadata", {}) or {}).get("history_sync"))
        if not is_history:
            non_history_hashes.add(semantic_hash)
        rows.append((turn_id, semantic_hash, is_history))
    return tuple(
        turn_id
        for turn_id, semantic_hash, is_history in rows
        if not (is_history and semantic_hash in non_history_hashes)
    )


def _event_summary_trace(store, summary_id: str | None) -> dict | None:
    if not summary_id or store is None or not hasattr(store, "get_event_summary"):
        return None
    try:
        summary = store.get_event_summary(summary_id)
    except Exception:
        return None
    if summary is None:
        return None
    text = str(getattr(summary, "text", "") or "")
    return {
        "summary_id": getattr(summary, "summary_id", summary_id),
        "event_id": getattr(summary, "event_id", None),
        "summary_status": getattr(summary, "summary_status", None),
        "keywords": list(getattr(summary, "keywords", ()) or ()),
        "text": text,
        "text_preview": _clip_compare_text(text)[:240],
        "embedding_ref": getattr(summary, "embedding_ref", None),
        "model": getattr(summary, "model", ""),
        "prompt_version": getattr(summary, "prompt_version", ""),
        "content_hash": getattr(summary, "content_hash", ""),
    }


def _boundary_anchor_trace(store, anchor_id: str | None) -> dict | None:
    if not anchor_id or store is None or not hasattr(store, "get_boundary_anchor"):
        return None
    try:
        anchor = store.get_boundary_anchor(anchor_id)
    except Exception:
        return None
    if anchor is None:
        return None
    text = str(getattr(anchor, "text", "") or "")
    return {
        "boundary_anchor_id": getattr(anchor, "boundary_anchor_id", anchor_id),
        "from_event_id": getattr(anchor, "from_event_id", None),
        "to_event_id": getattr(anchor, "to_event_id", None),
        "text": text,
        "text_preview": _clip_compare_text(text)[:240],
        "embedding_ref": getattr(anchor, "embedding_ref", None),
        "boundary_turn_ids": list(getattr(anchor, "boundary_turn_ids", ()) or ()),
        "model": getattr(anchor, "model", ""),
        "prompt_version": getattr(anchor, "prompt_version", ""),
    }


def _raw_event_context_trace(store, raw_context_ref_id: str | None) -> dict | None:
    if not raw_context_ref_id or store is None or not hasattr(store, "get_raw_event_context_ref"):
        return None
    try:
        raw_ref = store.get_raw_event_context_ref(raw_context_ref_id)
    except Exception:
        return None
    if raw_ref is None:
        return None
    turn_ids = _dedupe_memory_event_turn_ids(
        store,
        tuple(str(turn_id) for turn_id in getattr(raw_ref, "canonical_turn_ids", ()) or ()),
    )
    return {
        "raw_context_ref_id": getattr(raw_ref, "raw_context_ref_id", raw_context_ref_id),
        "event_id": getattr(raw_ref, "event_id", None),
        "canonical_turn_ids": list(turn_ids),
        "source_refs": list(getattr(raw_ref, "source_refs", ()) or ()),
        "atom_ids": list(getattr(raw_ref, "atom_ids", ()) or ()),
        "payload_refs": list(getattr(raw_ref, "payload_refs", ()) or ()),
    }


def _topic_signals_by_turn(store, session_id: str) -> dict[str, object]:
    if store is None or not hasattr(store, "list_turn_topic_signals"):
        return {}
    try:
        signals = store.list_turn_topic_signals(session_id) or []
    except Exception:
        return {}
    rows = {}
    for signal in signals:
        turn_id = str(getattr(signal, "turn_id", "") or "")
        if turn_id:
            rows[turn_id] = signal
    return rows


def _memory_event_turn_traces(
    store,
    session_id: str,
    turn_ids: tuple[str, ...],
    topic_signals_by_turn: dict[str, object],
    *,
    turn_facts_by_id: dict[str, list[dict]] | None = None,
) -> list[dict]:
    if not turn_ids:
        return []
    turn_facts_by_id = turn_facts_by_id or {}
    turns_by_id = {}
    if store is not None and hasattr(store, "get_canonical_turn"):
        for turn_id in turn_ids:
            try:
                turn = store.get_canonical_turn(turn_id)
            except Exception:
                turn = None
            if turn is not None:
                turns_by_id[str(getattr(turn, "turn_id", turn_id))] = turn
    if (
        len(turns_by_id) < len(turn_ids)
        and store is not None
        and hasattr(store, "list_canonical_turns")
    ):
        try:
            for turn in store.list_canonical_turns(session_id) or []:
                turn_id = str(getattr(turn, "turn_id", "") or "")
                if turn_id in turn_ids:
                    turns_by_id[turn_id] = turn
        except Exception:
            pass
    rows = []
    for index, turn_id in enumerate(turn_ids):
        turn = turns_by_id.get(turn_id)
        if turn is None:
            rows.append(
                {
                    "turn_id": turn_id,
                    "turn_index": index,
                    "summary": "",
                    "status": "missing",
                    "topic_signal": _topic_signal_trace(topic_signals_by_turn.get(turn_id)),
                    "facts": turn_facts_by_id.get(turn_id, []),
                }
            )
            continue
        rows.append(
            {
                "turn_id": turn_id,
                "turn_index": getattr(turn, "turn_index", index),
                "request_id": getattr(turn, "request_id", ""),
                "conversation_id": getattr(turn, "conversation_id", None),
                "summary": _turn_summary_text(turn),
                "user_text_preview": _clip_compare_text(str(getattr(turn, "user_text", "") or ""))[
                    :240
                ],
                "assistant_text_preview": _clip_compare_text(
                    str(getattr(turn, "assistant_text", "") or "")
                )[:240],
                "tool_outline_preview": _clip_compare_text(
                    str(getattr(turn, "tool_outline", "") or "")
                )[:240],
                "tool_outline_available": bool(
                    str(getattr(turn, "tool_outline", "") or "").strip()
                ),
                "source_refs": list(getattr(turn, "source_refs", ()) or ()),
                "content_hash": getattr(turn, "content_hash", ""),
                "topic_signal": _topic_signal_trace(topic_signals_by_turn.get(turn_id)),
                "facts": turn_facts_by_id.get(turn_id, []),
                "status": "available",
            }
        )
    return rows


def _topic_signal_trace(signal) -> dict:
    if signal is None:
        return {}
    topic = str(getattr(signal, "topic", "") or "")
    topic_text = str(getattr(signal, "topic_text", "") or "")
    return {
        "signal_id": getattr(signal, "signal_id", ""),
        "turn_id": getattr(signal, "turn_id", ""),
        "topic": topic,
        "topic_preview": _clip_compare_text(topic)[:240],
        "keywords": list(getattr(signal, "keywords", ()) or ()),
        "topic_text": topic_text,
        "topic_text_preview": _clip_compare_text(topic_text)[:240],
        "embedding_ref": getattr(signal, "embedding_ref", None),
        "extractor_model": getattr(signal, "extractor_model", ""),
        "prompt_version": getattr(signal, "prompt_version", ""),
        "content_hash": getattr(signal, "content_hash", ""),
    }


def _turn_summary_text(turn) -> str:
    parts = []
    user_text = str(getattr(turn, "user_text", "") or "").strip()
    assistant_text = str(getattr(turn, "assistant_text", "") or "").strip()
    if user_text:
        parts.append(f"User: {user_text}")
    if assistant_text:
        parts.append(f"Assistant: {assistant_text}")
    text = "\n".join(parts) or str(getattr(turn, "tool_outline", "") or "").strip()
    return _clip_compare_text(text)[:320]


def _memory_event_fact_traces(
    store,
    event,
    raw_context: dict | None,
    fallback_turn_ids: tuple[str, ...],
    *,
    statuses: set[str] | None = None,
) -> list[dict]:
    if store is None or not hasattr(store, "list_fact_records"):
        return []
    statuses = statuses or {"active", "candidate", "conflict"}
    try:
        facts = list(store.list_fact_records(session_id=event.session_id) or [])
    except Exception:
        return []
    raw_context = raw_context or {}
    turn_ids = set(raw_context.get("canonical_turn_ids") or fallback_turn_ids)
    source_refs = set(raw_context.get("source_refs") or ())
    rows = []
    for fact in facts:
        status = str(getattr(fact, "status", "") or "")
        if status not in statuses:
            continue
        if getattr(fact, "source_segment_id", None) is not None:
            continue
        if event.conversation_id and getattr(fact, "conversation_id", None) not in {
            event.conversation_id,
            None,
        }:
            continue
        fact_turn_id_list = [str(turn_id) for turn_id in getattr(fact, "source_turn_ids", ()) or ()]
        fact_source_ref_list = [str(ref) for ref in getattr(fact, "source_refs", ()) or ()]
        fact_turn_ids = set(fact_turn_id_list)
        fact_source_refs = set(fact_source_ref_list)
        if (turn_ids or source_refs) and not (
            turn_ids & fact_turn_ids or source_refs & fact_source_refs
        ):
            continue
        fallback = _fact_is_fallback(fact)
        rows.append(
            {
                "fact_id": getattr(fact, "fact_id", ""),
                "subject": getattr(fact, "subject", ""),
                "verb": getattr(fact, "verb", ""),
                "object": getattr(fact, "object", ""),
                "what": getattr(fact, "what", ""),
                "fact_type": getattr(fact, "fact_type", ""),
                "status": status,
                "source": getattr(fact, "source", ""),
                "confidence": getattr(fact, "confidence", None),
                "importance": getattr(fact, "importance", None),
                "source_segment_id": getattr(fact, "source_segment_id", None),
                "source_turn_ids": fact_turn_id_list,
                "source_refs": fact_source_ref_list,
                "content_hash": getattr(fact, "content_hash", ""),
                "rationale": getattr(fact, "rationale", ""),
                "fallback": fallback,
                "consolidation": "fallback" if fallback else "llm",
                "superseded_by": getattr(fact, "superseded_by", None),
            }
        )
    rows.sort(key=lambda row: (str(row.get("fact_type") or ""), str(row.get("fact_id") or "")))
    return rows[:12]


def _fact_is_fallback(fact) -> bool:
    rationale = str(getattr(fact, "rationale", "") or "")
    return rationale.startswith(MEMORY_FACT_FALLBACK_RATIONALE)


def _memory_event_turn_fact_traces(
    store,
    event,
    turn_ids: tuple[str, ...],
) -> dict[str, list[dict]]:
    rows_by_turn: dict[str, list[dict]] = {turn_id: [] for turn_id in turn_ids}
    if not rows_by_turn:
        return {}
    rows = _memory_event_fact_traces(
        store,
        event,
        None,
        turn_ids,
        statuses={"candidate", "conflict"},
    )
    for row in rows:
        for turn_id in row.get("source_turn_ids") or ():
            turn_id = str(turn_id)
            if turn_id in rows_by_turn:
                rows_by_turn[turn_id].append(row)
    return {turn_id: rows for turn_id, rows in rows_by_turn.items() if rows}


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


def _event_recall_rows(rows) -> list[dict]:
    if not isinstance(rows, list):
        return []
    recall = []
    for row in rows[:12]:
        if not isinstance(row, dict):
            continue
        recall.append(
            {
                "event_id": row.get("event_id"),
                "rank": row.get("rank"),
                "event_score": row.get("event_score"),
                "score_boundary": row.get("score_boundary"),
                "score_summary": row.get("score_summary"),
                "expansion_distance": row.get("expansion_distance"),
                "generating_anchor_ids": list(row.get("generating_anchor_ids") or []),
            }
        )
    return recall


def _turn_rerank_rows(rows) -> list[dict]:
    if not isinstance(rows, list):
        return []
    rerank = []
    for row in rows[:12]:
        if not isinstance(row, dict):
            continue
        rerank.append(
            {
                "turn_id": row.get("turn_id"),
                "event_id": row.get("event_id"),
                "rank": row.get("rank"),
                "turn_score": row.get("turn_score"),
                "parent_event_score": row.get("parent_event_score"),
                "semantic_score": row.get("semantic_score"),
                "lexical_score": row.get("lexical_score"),
                "evidence_score": row.get("evidence_score"),
                "score_breakdown": _as_dict(row.get("score_breakdown")),
            }
        )
    return rerank


def _card_projection_trace(candidate_cards, metadata: dict, trace: dict) -> dict:
    projection = metadata.get("card_projection") or trace.get("card_projection")
    cards = candidate_cards if isinstance(candidate_cards, list) else []
    by_kind: dict[str, int] = {}
    turn_scoped = 0
    event_scoped = 0
    for card in cards:
        if not isinstance(card, dict):
            continue
        kind = str(card.get("card_kind") or card.get("kind") or "unknown")
        by_kind[kind] = by_kind.get(kind, 0) + 1
        provenance = _as_dict(card.get("provenance"))
        backing_turn_ids = card.get("backing_turn_ids")
        if provenance.get("turn_id") or (
            isinstance(backing_turn_ids, list) and len(backing_turn_ids) == 1
        ):
            turn_scoped += 1
        else:
            event_scoped += 1
    return {
        "projection": projection,
        "source": metadata.get("source"),
        "candidate_card_count": len(cards),
        "cards_by_kind": by_kind,
        "turn_scoped_card_count": turn_scoped,
        "event_scoped_card_count": event_scoped,
    }


def _replacement_materialization_trace(
    materialized: dict,
    metadata: dict,
    strategy,
) -> dict:
    if strategy != "replacement":
        return {}
    return {
        "strategy": "replacement",
        "mandatory_policy": _as_dict(metadata.get("mandatory_policy")),
        "mandatory_message_indices": list(metadata.get("mandatory_message_indices") or []),
        "materialized_message_indices": list(metadata.get("materialized_message_indices") or []),
        "omitted_refs": list(materialized.get("omitted_refs") or []),
    }


def _hitl_lineage_trace(metadata: dict, recipe) -> dict:
    assembly_plan = _as_dict(metadata.get("assembly_plan"))
    policy = _as_dict(assembly_plan.get("materialization_policy"))
    patch = _as_dict(policy.get("hitl_patch")) or _as_dict(metadata.get("hitl_patch"))
    card_lineage = _as_dict(metadata.get("card_lineage"))
    recipe_lineage = _recipe_hitl_lineage(recipe)
    if not patch and not card_lineage and not recipe_lineage:
        return {}
    selected = list(patch.get("selected_card_ids") or [])
    return {
        **recipe_lineage,
        "draft_id": patch.get("draft_id"),
        "selected_card_ids": selected,
        "selected_card_count": len(selected),
        "card_lineage": _compact_card_lineage(card_lineage, selected),
    }


def _recipe_hitl_lineage(recipe) -> dict:
    if recipe is None:
        return {}
    source = str(getattr(getattr(recipe, "metadata", None), "source", "") or "")
    if not source.startswith("hitl"):
        return {}
    metadata = getattr(recipe, "metadata", None)
    return {
        "recipe_id": getattr(recipe, "recipe_id", None),
        "source": source,
        "apply_status": getattr(metadata, "apply_status", None),
        "materialized_payload_available": isinstance(
            getattr(recipe, "materialized_payload", None),
            dict,
        ),
    }


def _compact_card_lineage(card_lineage: dict, selected_card_ids: list) -> dict:
    if not card_lineage:
        return {}
    keys = selected_card_ids[:8] if selected_card_ids else list(card_lineage)[:8]
    compact = {}
    for card_id in keys:
        row = _as_dict(card_lineage.get(card_id))
        if not row:
            continue
        compact[str(card_id)] = {
            "origin_event_id": row.get("origin_event_id"),
            "source_refs": list(row.get("source_refs") or []),
            "available_depths": list(row.get("available_depths") or []),
            "atom_ids": list(row.get("atom_ids") or []),
        }
    return compact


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
