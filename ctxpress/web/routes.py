"""REST API routes for the Web UI backend."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ctxpress import budget as budget_mod
from ctxpress.config import Config
from ctxpress.inspector.pipeline import build_pipeline_trace_for_turn
from ctxpress.observe.bus import EventBus
from ctxpress.store.sqlite import _scrub_secrets

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/_api")


@dataclass(frozen=True)
class _BlockContext:
    descriptor: object
    block: object
    source_refs: tuple
    raw_payload: dict | None
    provider_format: str
    atoms: list
    atom: object | None
    atom_ids: tuple = ()
    request_id: str = ""
    session_id: str = ""
    conversation_id: str | None = None
    summaries: dict | None = None


def _log_background_segment_result(task: asyncio.Task) -> None:
    try:
        task.result()
    except asyncio.CancelledError:
        return
    except Exception:
        _log.warning("background segmentation refresh failed", exc_info=True)


def register_health_routes(app, config: Config, bus: EventBus, store) -> None:
    @app.get("/_api/health")
    async def health() -> dict:
        from ctxpress.version import __version__

        store_path = ""
        if hasattr(store, "_sqlite"):
            store_path = str(store._sqlite.path)
        elif hasattr(store, "_path"):
            store_path = str(store._path)
        return {
            "status": "ok",
            "version": __version__,
            "uptime_seconds": time.time() - _START_TIME,
            "proxy_listening": f"{config.listen.host}:{config.listen.port}",
            "upstream_default": config.upstream.url,
            "store_path": store_path,
        }


def register_api_routes(app, bus: EventBus, store, config: Config) -> None:
    cw_cfg = config.context_window

    @app.get("/_api/sessions")
    async def list_sessions() -> dict:
        sessions = store.list_sessions()
        result = []
        for s in sessions:
            last_turn = None
            if s.turns:
                t = s.turns[-1]
                last_turn = {
                    "request_id": t.request_id,
                    "input_tokens": t.usage.input_tokens if t.usage else 0,
                    "output_tokens": t.usage.output_tokens if t.usage else 0,
                    "cache_hit_ratio": t.usage.cache_hit_ratio if t.usage else 0.0,
                }
            result.append(
                {
                    "session_id": s.session_id,
                    "first_seen": s.first_seen,
                    "last_seen": s.last_seen,
                    "turn_count": s.turn_count,
                    "fmt": s.format,
                    "model": s.model,
                    "last_turn": last_turn,
                }
            )
        return {"sessions": result, "total_count": len(result)}

    @app.get("/_api/sessions/{session_id}/turns")
    async def list_turns(session_id: str, limit: int = 50, before: int | None = None) -> dict:
        sess = store.get_session(session_id)
        if sess is None:
            return JSONResponse({"error": "session not found", "code": "not_found"}, 404)
        all_turns = list(sess.turns)
        base_index = sess.turn_count - len(all_turns)
        indexed = [(base_index + i, t) for i, t in enumerate(all_turns)]
        if before is not None:
            indexed = [(idx, t) for idx, t in indexed if idx < before]
        page = indexed[-limit:] if limit < len(indexed) else indexed
        result = [
            {
                "turn_id": t.request_id,
                "turn_index": idx,
                "request_id": t.request_id,
                "timestamp": t.timestamp,
                "duration_ms": t.duration_ms,
                "model": t.model,
                "input_tokens": t.usage.input_tokens if t.usage else 0,
                "output_tokens": t.usage.output_tokens if t.usage else 0,
                "status_code": t.status_code,
                "cache_hit_ratio": t.usage.cache_hit_ratio if t.usage else 0.0,
            }
            for idx, t in page
        ]
        has_more = len(indexed) > len(page)
        resp: dict = {
            "session_id": session_id,
            "turns": result,
            "has_more": has_more,
        }
        if has_more and page:
            resp["next_before"] = page[0][0]
        return resp

    @app.get("/_api/turns/{turn_id}")
    async def get_turn(turn_id: str) -> dict:
        for sess in store.list_sessions():
            for t in sess.turns:
                if t.request_id == turn_id:
                    used = budget_mod.used_tokens(t, t.analysis)
                    cw = budget_mod.context_window(t, cw_cfg)
                    return {
                        "turn_id": t.request_id,
                        "session_id": sess.session_id,
                        "turn_index": sess.turns.index(t) if t in sess.turns else 0,
                        "format": t.format,
                        "model": t.model,
                        "stream": t.is_streaming,
                        "budget": {
                            "used_tokens": used,
                            "context_window": cw,
                            "used_source": budget_mod.used_source(t),
                            "context_window_source": budget_mod.context_window_source(t, cw_cfg),
                        },
                        "analysis": {
                            "total_tokens": t.analysis.total_tokens,
                            "is_estimate": True,
                            "system_tokens": t.analysis.system_tokens,
                            "tool_definitions_tokens": t.analysis.tool_definitions_tokens,
                            "history_messages_tokens": t.analysis.history_messages_tokens,
                            "current_message_tokens": t.analysis.current_message_tokens,
                            "history_message_count": t.analysis.history_message_count,
                            "cache_hint": {
                                "creation_blocks": t.analysis.cache_hint.breakpoints,
                                "read_blocks": 0,
                            },
                        },
                        "usage": {
                            "input_tokens": t.usage.input_tokens if t.usage else 0,
                            "output_tokens": t.usage.output_tokens if t.usage else 0,
                            "cache_creation_input_tokens": t.usage.cache_creation_input_tokens
                            if t.usage
                            else 0,
                            "cache_read_input_tokens": t.usage.cache_read_input_tokens
                            if t.usage
                            else 0,
                        },
                    }
        return JSONResponse({"error": "turn not found", "code": "not_found"}, 404)

    @app.get("/_api/turns/{turn_id}/messages")
    async def get_turn_messages(turn_id: str) -> dict:
        turn = None
        session_id = ""
        for sess in store.list_sessions():
            for t in sess.turns:
                if t.request_id == turn_id:
                    turn = t
                    session_id = sess.session_id
                    break
            if turn:
                break
        if turn is None:
            return JSONResponse({"error": "turn not found", "code": "not_found"}, 404)
        raw = _get_raw_request(store, turn_id)
        return _build_inspector_response(turn, raw, store, config, session_id)

    @app.get("/_api/turns/{turn_id}/inspector")
    async def get_turn_context_inspector(turn_id: str) -> dict:
        found = _find_turn(store, turn_id)
        if found is None:
            return JSONResponse({"error": "turn not found", "code": "not_found"}, 404)
        turn, session_id = found
        raw = _get_raw_request(store, turn_id)
        return _build_turn_context_inspector(turn, raw, store, config, session_id)

    @app.get("/_api/turns/{turn_id}/atoms")
    async def get_turn_atoms(turn_id: str) -> dict:
        turn = None
        sess_fmt = ""
        sess_model = ""
        sess_id = ""
        for sess in store.list_sessions():
            for t in sess.turns:
                if t.request_id == turn_id:
                    turn = t
                    sess_fmt = sess.format
                    sess_model = t.model
                    sess_id = sess.session_id
                    break
            if turn:
                break
        if turn is None:
            return JSONResponse({"error": "turn not found", "code": "not_found"}, 404)
        raw = _get_raw_request(store, turn_id)
        if raw is None:
            return JSONResponse(
                {"error": "raw request not available for this turn", "code": "no_raw_request"},
                404,
            )
        from ctxpress.blocks.compact import build_compact_view
        from ctxpress.blocks.grouper import group_atoms
        from ctxpress.observe.tokens import build_counter

        counter = build_counter(config.token_counter.type)
        atoms = group_atoms(raw, sess_fmt, turn_id, sess_id, counter)
        summaries = _summary_map_for_atoms(store, atoms, config)
        compact_groups = build_compact_view(atoms)
        segment_view = _segment_view_for_atoms(store, sess_id, atoms, compact_groups)
        atom_list = [_serialize_atom(a, summaries=summaries, config=config) for a in atoms]
        return {
            "turn_id": turn_id,
            "request_id": turn_id,
            "session_id": sess_id,
            "format": sess_fmt,
            "model": sess_model,
            "view_mode": segment_view["view_mode"],
            "atoms": atom_list,
            "segments": segment_view["segments"],
            "segment_status": segment_view["segment_status"],
            "compact_groups": [_serialize_compact_group(g) for g in compact_groups],
            "totals": {
                "atom_count": len(atom_list),
                "segment_count": len(segment_view["segments"]),
                "group_count": len(compact_groups),
                "total_tokens": sum(a.tokens for a in atoms),
            },
        }

    @app.get("/_api/tui/overview")
    async def tui_overview() -> dict:
        sessions = store.list_sessions()
        pending = _pending_entries(app)
        return {
            "proxy": {
                "status": "running",
                "listen": f"{config.listen.host}:{config.listen.port}",
                "upstream": config.upstream.url,
            },
            "counters": {
                "active_sessions": len(sessions),
                "requests_per_minute": 0.0,
                "pending_hitl": len(pending),
                "errors_5m": _recent_error_count(store, within_seconds=300),
            },
            "summary_workers": {
                "enabled": config.blocks.summarizer.enabled,
                "queued": _summary_worker_count(app, "queued"),
                "running": _summary_worker_count(app, "running"),
                "budget_state": "ok",
            },
        }

    @app.get("/_api/tui/context-cache")
    async def tui_context_cache() -> dict:
        latest = _latest_turn(store)
        if latest is None:
            return _empty_tui_context_cache()
        turn, session_id = latest
        used = budget_mod.used_tokens(turn, turn.analysis)
        cw = budget_mod.context_window(turn, cw_cfg)
        cache_read = turn.usage.cache_hit_ratio if turn.usage else 0.0
        feedback_counts = _feedback_counts(store, request_id=turn.request_id, session_id=session_id)
        return {
            "window": {
                "used_tokens": used,
                "context_window": cw,
                "usage_ratio": round(used / cw, 4) if cw > 0 else 0.0,
                "growth_tokens_per_minute": 0,
            },
            "cache": {
                "read_ratio": cache_read,
                "frontier_position": turn.analysis.system_tokens
                + turn.analysis.tool_definitions_tokens,
                "risk": "safe" if turn.analysis.cache_hint.expects_cache else "cache_risk_unknown",
                "confidence": "high" if turn.analysis.cache_hint.expects_cache else "unknown",
            },
            "mix": {
                "protected": turn.analysis.system_tokens + turn.analysis.tool_definitions_tokens,
                "recent": turn.analysis.current_message_tokens,
                "active_topic": turn.analysis.history_messages_tokens,
                "memory": 0,
                "manifest": 0,
            },
            "outside": {
                "omitted_recoverable_tokens": 0,
                "staged_plan_count": feedback_counts["staged_plan_count"],
                "saved_recipe_count": feedback_counts["saved_recipe_count"],
                "semantic_artifact_count": feedback_counts["semantic_artifact_count"],
            },
            "selected_session_id": session_id,
            "selected_request_id": turn.request_id,
        }

    @app.get("/_api/tui/requests")
    async def tui_requests(
        selected_request_id: str | None = None,
        selected_conversation_id: str | None = None,
    ) -> dict:
        build_context = _TuiSnapshotBuildContext(store)
        requested_turn_id = selected_request_id
        pending = _pending_entries(app)
        pending_ids = {p["request_id"] for p in pending}
        rows: list[dict] = []
        latest_id = selected_request_id
        for entry in pending:
            row = _pending_tui_request_row(app, entry)
            rows.append(row)
            if latest_id is None or latest_id not in pending_ids:
                latest_id = row["request_id"]
        for sess in store.list_sessions():
            for turn in reversed(sess.turns):
                if turn.request_id in pending_ids:
                    continue
                if latest_id is None:
                    latest_id = turn.request_id
                rows.append(
                    {
                        "request_id": turn.request_id,
                        "session_id": sess.session_id,
                        "conversation_id": None,
                        "client": "proxy",
                        "state": "hitl_pending" if turn.request_id in pending_ids else "completed",
                        "model": turn.model,
                        "tokens": turn.analysis.total_tokens,
                        "cache_read_ratio": turn.usage.cache_hit_ratio if turn.usage else 0.0,
                        "plan_state": _plan_state_for_request(store, turn.request_id),
                        "summary": _turn_summary(turn),
                        "timestamp": turn.timestamp,
                        "started_at": turn.timestamp,
                        "selected": turn.request_id == latest_id,
                    }
                )
        for row in rows:
            row["selected"] = row["request_id"] == latest_id

        conversations = _tui_conversation_rows(store, rows, build_context=build_context)
        if selected_conversation_id is None and latest_id:
            selected_conversation_id = _conversation_id_for_turn(conversations, latest_id, rows)
        if selected_conversation_id is None and conversations:
            selected_conversation_id = conversations[0]["conversation_id"]
        turns, turn_tree, selected_lineage_edges = _tui_selected_conversation_details(
            store,
            conversations,
            selected_conversation_id,
            build_context=build_context,
        )
        selected_turn_id = requested_turn_id
        if selected_turn_id is None or not any(t["request_id"] == selected_turn_id for t in turns):
            selected_conv = next(
                (
                    conv
                    for conv in conversations
                    if conv["conversation_id"] == selected_conversation_id
                ),
                {},
            )
            selected_turn_id = selected_conv.get("selected_turn_id") or (
                turns[0]["request_id"] if turns else latest_id
            )
        for conv in conversations:
            conv["selected"] = conv["conversation_id"] == selected_conversation_id
            if conv["selected"]:
                conv["selected_turn_id"] = selected_turn_id
                conv["turns"] = turns
                conv["turn_tree"] = turn_tree
                conv["lineage_edges"] = selected_lineage_edges
            conv.pop("_pending_turns", None)
            conv.pop("_lineage_edges", None)
        for turn in turns:
            turn["selected"] = turn["request_id"] == selected_turn_id
        return {
            "requests": rows[:100],
            "conversations": conversations[:100],
            "turns": turns[:100],
            "turn_tree": turn_tree[:100],
            "selected_request_id": selected_turn_id,
            "selected_turn_id": selected_turn_id,
            "selected_conversation_id": selected_conversation_id,
        }

    @app.get("/_api/tui/hitl-review/{request_id}")
    async def tui_hitl_review(request_id: str) -> dict:
        review = _pending_review(app, request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        _queue_tui_on_demand_summaries_once(app, review)
        return _tui_hitl_review_dto(review, config, app)

    @app.get("/_api/tui/hitl-context/{request_id}")
    async def tui_hitl_context(request_id: str) -> dict:
        review = _pending_review(app, request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        _queue_tui_on_demand_summaries_once(app, review)
        await _ensure_tui_semantic_enrichment(app, review)
        await _ensure_hitl_memory_context(app, store, config, review)
        draft = _hitl_context_saved_draft(app, request_id, config)
        return _hitl_context_ide_dto(app, store, config, review, draft)

    @app.get("/_api/tui/hitl-context/{request_id}/events")
    async def tui_hitl_context_events(
        request_id: str,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict:
        review = _pending_review(app, request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        await _ensure_tui_semantic_enrichment(app, review)
        await _ensure_hitl_memory_context(app, store, config, review)
        return _hitl_memory_events_dto(
            app,
            store,
            review,
            cursor=cursor,
            limit=limit,
        )

    @app.get("/_api/tui/hitl-context/{request_id}/events/{event_id}/cards")
    async def tui_hitl_context_event_cards(request_id: str, event_id: str) -> dict:
        review = _pending_review(app, request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        await _ensure_tui_semantic_enrichment(app, review)
        await _ensure_hitl_memory_context(app, store, config, review)
        try:
            return _hitl_memory_event_cards_dto(app, store, config, review, event_id)
        except KeyError:
            return JSONResponse({"error": "memory event not found", "code": "event_not_found"}, 404)

    @app.post("/_api/tui/hitl-context/{request_id}/draft")
    async def tui_hitl_context_draft(request_id: str, body: dict):
        review = _pending_review(app, request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        await _ensure_tui_semantic_enrichment(app, review)
        await _ensure_hitl_memory_context(app, store, config, review)
        try:
            draft = _hitl_context_draft_from_body(app, request_id, body, config)
        except ValueError as exc:
            return JSONResponse({"error": str(exc), "code": "invalid_draft"}, 400)
        _hitl_context_save_draft(app, draft)
        return _hitl_context_ide_dto(app, store, config, review, draft)

    @app.post("/_api/tui/hitl-context/{request_id}/compile")
    async def tui_hitl_context_compile(request_id: str, body: dict):
        review = _pending_review(app, request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        await _ensure_tui_semantic_enrichment(app, review)
        await _ensure_hitl_memory_context(app, store, config, review)
        try:
            draft = _hitl_context_draft_from_body(app, request_id, body, config)
        except ValueError as exc:
            return JSONResponse({"error": str(exc), "code": "invalid_draft"}, 400)
        compile_result = _compile_hitl_context(app, store, config, review, draft)
        return compile_result.as_dict()

    @app.post("/_api/tui/hitl-context/{request_id}/release")
    async def tui_hitl_context_release(request_id: str, body: dict):
        if not config.hitl.enabled:
            return JSONResponse(
                {"error": "HITL is not enabled. Set hitl.enabled=true.", "code": "hitl_disabled"},
                403,
            )
        review = _pending_review(app, request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        await _ensure_tui_semantic_enrichment(app, review)
        await _ensure_hitl_memory_context(app, store, config, review)
        try:
            draft = _hitl_context_draft_from_body(app, request_id, body, config)
        except ValueError as exc:
            return JSONResponse({"error": str(exc), "code": "invalid_draft"}, 400)
        compile_result = _compile_hitl_context(app, store, config, review, draft)
        if compile_result.status == "error" or compile_result.preview_payload is None:
            return JSONResponse(
                {
                    "error": "logical draft compile failed",
                    "code": "compile_failed",
                    "compile_result": compile_result.as_dict(),
                },
                400,
            )
        from ctxpress.recipe.model import Level, Recipe, RecipeMetadata

        recipe_id = "recipe:hitl_context:" + _short_hash(request_id, draft.draft_id)
        recipe = Recipe(
            recipe_id=recipe_id,
            request_id=request_id,
            conversation_id=review.conversation_id,
            session_id=review.session_id,
            base_request_id=request_id,
            block_levels={atom.atom_id: Level.L3_FULL for atom in review.atoms},
            metadata=RecipeMetadata(
                source="hitl_user",
                proposed_at=review.proposed_recipe.metadata.proposed_at,
                finalized_at=time.time(),
                estimated_tokens_in=int(
                    compile_result.token_summary.get("compiled_tokens")
                    or sum(atom.tokens for atom in review.atoms)
                ),
                estimated_tokens_saved=0,
                apply_status="not_applied",
            ),
            materialized_payload=compile_result.preview_payload,
        )
        coordinator = getattr(app.state, "coordinator", None)
        if coordinator is None or not hasattr(coordinator, "release"):
            return JSONResponse(
                {"error": "HITL coordinator unavailable", "code": "hitl_unavailable"}, 503
            )
        ok = coordinator.release(request_id, recipe)
        if not ok:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        _hitl_context_save_draft(app, draft)
        return {
            "status": "released",
            "request_id": request_id,
            "recipe_id": recipe_id,
            "compile_result": compile_result.as_dict(),
        }

    @app.get("/_api/tui/blocks/{block_id}")
    async def tui_block_detail(block_id: str, request_id: str | None = None) -> dict:
        found = _find_block_context(app, store, config, block_id, request_id=request_id)
        if found is None:
            return JSONResponse({"error": "block not found", "code": "not_found"}, 404)
        descriptor = found.descriptor
        block = found.block
        source_refs = found.source_refs
        depth_texts = _depth_texts_for_block_context(found)
        data = descriptor.as_dict()
        data.update(
            {
                "source_refs": list(block.source_refs),
                "source_ref_details": [ref.as_dict() for ref in source_refs],
                "raw_state": block.raw_state,
                "content_hash": block.content_hash,
                "resolved_atom_ids": [str(atom_id) for atom_id in block.atom_ids],
                "depth_texts": depth_texts,
                "source_text": depth_texts.get("full", ""),
                "source_text_available": bool(depth_texts.get("full")),
                **_feedback_fields_for_block(store, found),
            }
        )
        return data

    @app.put("/_api/tui/blocks/{block_id}/summary")
    async def tui_edit_summary(block_id: str, body: dict):
        request_id = str(body.get("request_id") or "")
        found = _find_block_context(app, store, config, block_id, request_id=request_id or None)
        if found is None:
            return JSONResponse({"error": "block not found", "code": "not_found"}, 404)
        if not _feedback_store_has(store, "write_summary_artifact", "write_feedback_event"):
            return JSONResponse(
                {"error": "feedback store unavailable", "code": "feedback_store_unavailable"},
                503,
            )

        target_hash = body.get("target_content_hash")
        if not target_hash:
            return JSONResponse(
                {"error": "target_content_hash is required", "code": "missing_freshness_guard"},
                400,
            )
        if str(target_hash) != found.block.content_hash:
            return JSONResponse(
                {"error": "target content hash is stale", "code": "stale_target"},
                409,
            )
        summary_text = str(body.get("summary_text") or "").strip()
        if not summary_text:
            return JSONResponse(
                {"error": "summary_text is required", "code": "invalid_summary"}, 400
            )

        from ctxpress.feedback.model import SummaryArtifact

        now = time.time()
        prior = None
        if hasattr(store, "get_effective_summary_artifact"):
            prior = store.get_effective_summary_artifact(block_id, found.block.content_hash)
        summary_id = "summary:human:" + _short_hash(block_id, found.block.content_hash)
        artifact = SummaryArtifact(
            summary_id=summary_id,
            target_block_id=block_id,
            resolved_atom_ids=tuple(str(atom_id) for atom_id in found.atom_ids),
            content_hash=found.block.content_hash,
            summary_text=summary_text,
            source="human",
            trust_level="human_verified",
            status="active",
            freshness="fresh",
            created_by=str(body.get("created_by") or "local_user"),
            created_at=getattr(prior, "created_at", now) or now,
            updated_at=now,
            source_refs=tuple(found.block.source_refs),
            request_id=found.request_id or request_id or None,
            session_id=found.session_id or None,
            conversation_id=found.conversation_id,
        )
        store.write_summary_artifact(artifact)
        event = _record_feedback_event(
            store,
            event_type="edit_summary",
            request_id=found.request_id or request_id or None,
            session_id=found.session_id or None,
            conversation_id=found.conversation_id,
            target_type="block",
            target_id=block_id,
            target_content_hash=found.block.content_hash,
            payload_before=prior.as_dict() if hasattr(prior, "as_dict") else {},
            payload_after=artifact.as_dict(),
            source=str(body.get("source") or "tui"),
        )
        return {
            "status": "ok",
            "summary_artifact": artifact.as_dict(),
            "feedback_event_id": event.event_id,
        }

    @app.post("/_api/tui/semantic-candidates/{candidate_id}/confirm")
    async def tui_confirm_semantic_candidate(candidate_id: str, body: dict):
        result = _confirm_semantic_candidate(store, candidate_id, body)
        if isinstance(result, JSONResponse):
            return result
        return result

    @app.post("/_api/tui/semantic-candidates/{candidate_id}/reject")
    async def tui_reject_semantic_candidate(candidate_id: str, body: dict):
        result = _reject_semantic_candidate(store, candidate_id, body)
        if isinstance(result, JSONResponse):
            return result
        return result

    @app.get("/_api/tui/recipes")
    async def tui_saved_recipes(
        scope: str | None = None,
        status: str | None = "active",
        session_id: str | None = None,
        conversation_id: str | None = None,
    ) -> dict:
        if not hasattr(store, "list_saved_recipes"):
            return {"saved_recipes": [], "total_count": 0}
        recipes = store.list_saved_recipes(
            scope=scope,
            status=status,
            session_id=session_id,
            conversation_id=conversation_id,
        )
        return {
            "saved_recipes": [_as_artifact_dict(recipe) for recipe in recipes],
            "total_count": len(recipes),
        }

    @app.post("/_api/tui/recipes")
    async def tui_save_recipe(body: dict):
        if not _feedback_store_has(store, "write_saved_recipe", "write_feedback_event"):
            return JSONResponse(
                {"error": "feedback store unavailable", "code": "feedback_store_unavailable"},
                503,
            )
        from ctxpress.feedback.model import SavedRecipe

        request_id = str(body.get("request_id") or "")
        review = _pending_review(app, request_id) if request_id else None
        now = time.time()
        recipe_compat = _recipe_compat_from_body(body)
        if _recipe_compat_is_empty(recipe_compat) and review is not None:
            recipe_compat = _recipe_compat_from_recipe(review.proposed_recipe)
        if _recipe_compat_is_empty(recipe_compat):
            return JSONResponse(
                {"error": "recipe_compat is required", "code": "invalid_recipe"}, 400
            )

        saved = SavedRecipe(
            saved_recipe_id="saved:" + uuid.uuid4().hex[:12],
            name=str(body.get("name") or f"Recipe {time.strftime('%H:%M:%S')}"),
            scope=str(body.get("scope") or "conversation"),
            status=str(body.get("status") or "paused"),
            source_plan_id=body.get("source_plan_id")
            or body.get("plan_id")
            or getattr(getattr(review, "proposed_recipe", None), "recipe_id", None),
            recipe_compat=recipe_compat,
            selectors=as_dict_or_empty(body.get("selectors")),
            created_by=str(body.get("created_by") or "local_user"),
            created_at=now,
            updated_at=now,
            request_id=request_id or getattr(review, "request_id", None),
            session_id=str(body.get("session_id") or getattr(review, "session_id", "") or "")
            or None,
            conversation_id=body.get("conversation_id") or getattr(review, "conversation_id", None),
            auto_apply=bool(body.get("auto_apply", False)),
        )
        store.write_saved_recipe(saved)
        event = _record_feedback_event(
            store,
            event_type="save_recipe",
            request_id=saved.request_id,
            session_id=saved.session_id,
            conversation_id=saved.conversation_id,
            target_type="recipe",
            target_id=saved.saved_recipe_id,
            target_content_hash=None,
            payload_before={},
            payload_after=saved.as_dict(),
            source=str(body.get("source") or "tui"),
        )
        return {
            "status": "saved",
            "saved_recipe": saved.as_dict(),
            "feedback_event_id": event.event_id,
        }

    @app.get("/_api/tui/staged-plans")
    async def tui_staged_plans(
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = "staged",
    ) -> dict:
        if not hasattr(store, "list_staged_plans"):
            return {"staged_plans": [], "total_count": 0}
        plans = store.list_staged_plans(
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            status=status,
        )
        return {
            "staged_plans": [_as_artifact_dict(plan) for plan in plans],
            "total_count": len(plans),
        }

    @app.post("/_api/hitl/{request_id}/stage")
    async def tui_stage_hitl_plan(request_id: str, body: dict):
        if not config.hitl.enabled:
            return JSONResponse(
                {"error": "HITL is not enabled. Set hitl.enabled=true.", "code": "hitl_disabled"},
                403,
            )
        review = _pending_review(app, request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        if not _feedback_store_has(store, "write_staged_plan", "write_feedback_event"):
            return JSONResponse(
                {"error": "feedback store unavailable", "code": "feedback_store_unavailable"},
                503,
            )
        recipe, error = _build_hitl_recipe_from_body(
            request_id,
            body,
            review,
            config,
            app,
            source="hitl_user",
            apply_status="not_applied",
        )
        if error is not None:
            return error

        from ctxpress.feedback.model import StagedPlan

        cache_impact = _cache_impact_for_recipe(review, recipe, config, store)
        compat = _recipe_compat_from_recipe(recipe)
        staged_plan_id = "stage:" + _short_hash(request_id, json.dumps(compat, sort_keys=True))
        staged = StagedPlan(
            staged_plan_id=staged_plan_id,
            plan_id=str(body.get("plan_id") or recipe.recipe_id),
            request_id=request_id,
            base_request_id=review.request_id,
            session_id=review.session_id,
            conversation_id=review.conversation_id,
            status="staged",
            recipe_compat=compat,
            cache_impact=cache_impact,
            created_at=time.time(),
            expires_at=None,
        )
        store.write_staged_plan(staged)
        event = _record_feedback_event(
            store,
            event_type="stage_plan",
            request_id=request_id,
            session_id=review.session_id,
            conversation_id=review.conversation_id,
            target_type="plan",
            target_id=staged.staged_plan_id,
            target_content_hash=None,
            payload_before={},
            payload_after=staged.as_dict(),
            source=str(body.get("source") or "tui"),
        )
        return {
            "status": "staged",
            "staged_plan": staged.as_dict(),
            "feedback_event_id": event.event_id,
        }

    @app.post("/_api/tui/staged-plans/{staged_plan_id}/apply")
    async def tui_apply_staged_plan(staged_plan_id: str, body: dict):
        if not _feedback_store_has(store, "get_staged_plan", "set_staged_plan_status"):
            return JSONResponse(
                {"error": "feedback store unavailable", "code": "feedback_store_unavailable"},
                503,
            )
        staged = store.get_staged_plan(staged_plan_id)
        if staged is None:
            return JSONResponse({"error": "staged plan not found", "code": "not_found"}, 404)
        if staged.status != "staged":
            return JSONResponse(
                {"error": "staged plan is not staged", "code": "invalid_state"}, 409
            )
        if staged.cache_impact.requires_confirmation and not bool(body.get("cache_impact_ack")):
            return JSONResponse(
                {
                    "error": "cache impact confirmation is required",
                    "code": "cache_impact_confirmation_required",
                },
                409,
            )
        review = _pending_review(app, staged.request_id or staged.base_request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        if staged.base_request_id != review.request_id:
            return JSONResponse(
                {"error": "staged plan target is stale", "code": "stale_target"}, 409
            )
        recipe_body = _body_from_recipe_compat(staged.recipe_compat)
        recipe, error = _build_hitl_recipe_from_body(
            review.request_id,
            recipe_body,
            review,
            config,
            app,
            source="hitl_user",
            apply_status="not_applied",
        )
        if error is not None:
            return error
        coordinator = getattr(app.state, "coordinator", None)
        if coordinator is None or not hasattr(coordinator, "release"):
            return JSONResponse(
                {"error": "HITL coordinator unavailable", "code": "hitl_unavailable"}, 503
            )
        ok = coordinator.release(review.request_id, recipe)
        if not ok:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        store.set_staged_plan_status(staged_plan_id, "applied")
        event = _record_feedback_event(
            store,
            event_type="apply_staged_plan",
            request_id=review.request_id,
            session_id=review.session_id,
            conversation_id=review.conversation_id,
            target_type="plan",
            target_id=staged_plan_id,
            target_content_hash=None,
            payload_before=staged.as_dict(),
            payload_after={**staged.as_dict(), "status": "applied"},
            source=str(body.get("source") or "tui"),
        )
        return {
            "status": "released",
            "request_id": review.request_id,
            "recipe_id": recipe.recipe_id,
            "staged_plan_id": staged_plan_id,
            "feedback_event_id": event.event_id,
        }

    @app.delete("/_api/tui/staged-plans/{staged_plan_id}")
    async def tui_discard_staged_plan(staged_plan_id: str):
        if not _feedback_store_has(store, "get_staged_plan", "set_staged_plan_status"):
            return JSONResponse(
                {"error": "feedback store unavailable", "code": "feedback_store_unavailable"},
                503,
            )
        staged = store.get_staged_plan(staged_plan_id)
        if staged is None:
            return JSONResponse({"error": "staged plan not found", "code": "not_found"}, 404)
        if staged.status == "applied":
            return JSONResponse(
                {"error": "applied staged plan cannot be discarded", "code": "invalid_state"}, 409
            )
        store.set_staged_plan_status(staged_plan_id, "discarded")
        event = _record_feedback_event(
            store,
            event_type="discard_staged_plan",
            request_id=staged.request_id,
            session_id=staged.session_id,
            conversation_id=staged.conversation_id,
            target_type="plan",
            target_id=staged_plan_id,
            target_content_hash=None,
            payload_before=staged.as_dict(),
            payload_after={**staged.as_dict(), "status": "discarded"},
        )
        return {
            "status": "discarded",
            "staged_plan_id": staged_plan_id,
            "feedback_event_id": event.event_id,
        }

    @app.post("/_api/tui/action-preview")
    async def tui_action_preview(body: dict) -> dict:
        request_id = str(body.get("request_id") or "")
        action = str(body.get("action") or "set_depth")
        target_block_id = str(body.get("target_block_id") or "")
        to_depth = str(body.get("to_depth") or "preview")
        from_depth = str(body.get("from_depth") or "full")
        found = _find_block_context(app, store, config, target_block_id, request_id=request_id)
        if not request_id or found is None:
            return JSONResponse({"error": "block not found", "code": "not_found"}, 404)
        descriptor = found.descriptor
        before = descriptor.token_cost_by_depth.get(
            from_depth, descriptor.token_cost_by_depth["full"]
        )
        risk = descriptor.cache_risk
        warnings = []
        if risk == "breaking":
            warnings.append("cache_breaking")
        elif risk == "cache_risk_unknown":
            warnings.append("cache_risk_unknown")
        unavailable_code = _unavailable_action_depth_code(descriptor, to_depth)
        if unavailable_code is None and to_depth == "omit":
            unavailable_code = _unsafe_omit_action_preview_code(found)
        if unavailable_code is not None:
            warnings.append(unavailable_code)
            after = before
            effective_depth = from_depth
            status = "rejected"
            code = unavailable_code
        else:
            after = descriptor.token_cost_by_depth.get(
                to_depth, descriptor.token_cost_by_depth["preview"]
            )
            effective_depth = to_depth
            status = "ok"
            code = None
        return {
            "request_id": request_id,
            "action": action,
            "target_block_id": target_block_id,
            "from_depth": from_depth,
            "to_depth": to_depth,
            "preview": {
                "status": status,
                "code": code,
                "requested_depth": to_depth,
                "effective_depth": effective_depth,
                "tokens_before": before,
                "tokens_after": after,
                "estimated_tokens_saved": max(0, before - after),
                "cache_risk": risk,
                "invalidated_cached_tokens": before if risk == "breaking" else 0,
                "warnings": warnings,
            },
        }

    @app.get("/_api/conversations")
    async def list_conversations() -> dict:
        conversations = _derive_conversations(store)
        return {"conversations": conversations, "total_count": len(conversations)}

    @app.delete("/_api/conversations/{conversation_id}")
    async def delete_conversation(conversation_id: str):
        conversations = _derive_conversations(store)
        match = None
        for conv in conversations:
            if conv["conversation_id"] == conversation_id:
                match = conv
                break
        if match is None:
            return JSONResponse({"error": "conversation not found", "code": "not_found"}, 404)
        store.delete_sessions(match["session_ids"])
        return JSONResponse({"deleted": conversation_id}, 200)

    @app.get("/_api/conversations/{conversation_id}/workspace")
    async def get_conversation_workspace(
        conversation_id: str, session_id: str | None = None
    ) -> dict:
        conversations = _derive_conversations(store)
        conv = None
        for c in conversations:
            if c["conversation_id"] == conversation_id:
                conv = c
                break
        if conv is None:
            return JSONResponse({"error": "conversation not found", "code": "not_found"}, 404)

        target_sid = session_id or conv["primary_session_id"]
        if target_sid not in conv["session_ids"]:
            return JSONResponse(
                {
                    "error": "session_id does not belong to this conversation",
                    "code": "invalid_session",
                },
                400,
            )

        sess = store.get_session(target_sid)
        if sess is None or not sess.turns:
            return JSONResponse(
                {"error": "no completed turns for this session", "code": "no_turns"}, 404
            )

        latest_turn = sess.turns[-1]
        raw = _get_raw_request(store, latest_turn.request_id)
        if raw is None:
            return JSONResponse(
                {"error": "raw request not available", "code": "no_raw_request"}, 404
            )

        from ctxpress.blocks.compact import build_compact_view
        from ctxpress.blocks.grouper import group_atoms
        from ctxpress.observe.tokens import build_counter

        counter = build_counter(config.token_counter.type)
        atoms = group_atoms(
            raw,
            sess.format,
            latest_turn.request_id,
            target_sid,
            counter,
            conversation_id=conversation_id,
        )
        compact_groups = build_compact_view(atoms)
        summaries = _summary_map_for_atoms(store, atoms, config)
        segment_view = _segment_view_for_atoms(store, target_sid, atoms, compact_groups)

        atom_list = [_serialize_atom(a, summaries=summaries, config=config) for a in atoms]
        group_list = [
            {
                "group_id": g.group_id,
                "kind": g.kind,
                "position": g.position,
                "atom_ids": list(g.atom_ids),
                "tokens": g.tokens,
                "summary_l1": g.summary_l1,
                "protected": g.protected,
            }
            for g in compact_groups
        ]

        return {
            "conversation_id": conversation_id,
            "session_id": target_sid,
            "turn_id": latest_turn.request_id,
            "request_id": latest_turn.request_id,
            "format": sess.format,
            "model": latest_turn.model,
            "view_mode": segment_view["view_mode"],
            "atoms": atom_list,
            "segments": segment_view["segments"],
            "segment_status": segment_view["segment_status"],
            "compact_groups": group_list,
            "totals": {
                "atom_count": len(atom_list),
                "segment_count": len(segment_view["segments"]),
                "group_count": len(group_list),
                "total_tokens": sum(a.tokens for a in atoms),
            },
        }

    @app.get("/_api/conversations/{conversation_id}/proposal")
    async def get_conversation_proposal(
        conversation_id: str, session_id: str | None = None
    ) -> dict:
        conversations = _derive_conversations(store)
        conv = None
        for c in conversations:
            if c["conversation_id"] == conversation_id:
                conv = c
                break
        if conv is None:
            return JSONResponse({"error": "conversation not found", "code": "not_found"}, 404)

        target_sid = session_id or conv["primary_session_id"]
        if target_sid not in conv["session_ids"]:
            return JSONResponse(
                {
                    "error": "session_id does not belong to this conversation",
                    "code": "invalid_session",
                },
                400,
            )

        sess = store.get_session(target_sid)
        if sess is None or not sess.turns:
            return JSONResponse(
                {"error": "no completed turns for this session", "code": "no_turns"}, 404
            )

        latest_turn = sess.turns[-1]
        raw = _get_raw_request(store, latest_turn.request_id)
        if raw is None:
            return JSONResponse(
                {"error": "raw request not available", "code": "no_raw_request"}, 404
            )

        from ctxpress.blocks.grouper import group_atoms
        from ctxpress.observe.tokens import build_counter
        from ctxpress.recipe.apply import apply_recipe
        from ctxpress.recipe.cache import safe_rewrite_atom_ids
        from ctxpress.recipe.propose import propose_recipe

        counter = build_counter(config.token_counter.type)
        atoms = group_atoms(
            raw,
            sess.format,
            latest_turn.request_id,
            target_sid,
            counter,
            conversation_id=conversation_id,
        )

        cw = budget_mod.context_window(latest_turn, cw_cfg)
        usage_history = [turn.usage for turn in sess.turns if turn.usage is not None]
        safe_atom_ids = safe_rewrite_atom_ids(
            raw,
            sess.format,
            atoms,
            latest_turn.model,
            usage_history,
        )
        summaries = _summary_map_for_atoms(store, atoms, config)
        levels = propose_recipe(
            atoms,
            cw,
            counter,
            threshold_hard=config.auto.threshold_hard,
            threshold_soft=config.auto.threshold_soft,
            eligible_atom_ids=safe_atom_ids,
            allow_l2_summary=_auto_allow_l2_summary(config),
            l2_summaries=summaries if _auto_allow_l2_summary(config) else {},
        )

        result = apply_recipe(raw, sess.format, atoms, levels, set(), counter, summaries)

        used = sum(a.tokens for a in atoms)
        usage_ratio = used / cw if cw > 0 else 0.0

        levels_str = "".join(f"{k}:{v.name}" for k, v in sorted(levels.items()))
        levels_hash = hashlib.sha256(levels_str.encode()).hexdigest()[:12]

        return {
            "conversation_id": conversation_id,
            "session_id": target_sid,
            "turn_id": latest_turn.request_id,
            "request_id": latest_turn.request_id,
            "format": sess.format,
            "model": latest_turn.model,
            "policy": {
                "threshold_hard": config.auto.threshold_hard,
                "threshold_soft": config.auto.threshold_soft,
                "context_window": cw,
                "usage_ratio": round(usage_ratio, 4),
                "triggered": usage_ratio >= config.auto.threshold_hard,
            },
            "recipe": {
                "recipe_id": f"recipe:auto:{latest_turn.request_id}:{levels_hash}",
                "block_levels": {aid: lev.name for aid, lev in levels.items()},
                "pinned_atoms": [],
                "operations": [],
                "metadata": {
                    "source": "auto",
                    "proposed_at": time.time(),
                    "finalized_at": None,
                    "estimated_tokens_in": result.rewritten_tokens,
                    "estimated_tokens_saved": result.estimated_tokens_saved,
                    "apply_status": "not_applied",
                },
            },
            "preview": {
                "total_original_tokens": result.original_tokens,
                "total_rewritten_tokens": result.rewritten_tokens,
                "estimated_tokens_saved": result.estimated_tokens_saved,
                "changed_atoms": result.changed_atoms,
                "per_atom_diff": [
                    {
                        "atom_id": d.atom_id,
                        "level": d.level.name,
                        "original_tokens": d.original_tokens,
                        "rewritten_tokens": d.rewritten_tokens,
                        "changed": d.changed,
                    }
                    for d in result.per_atom_diff
                ],
            },
        }

    @app.post("/_api/recipes/preview")
    async def preview_recipe(body: dict) -> dict:
        turn_id = body.get("turn_id")
        if not turn_id:
            return JSONResponse({"error": "turn_id is required", "code": "invalid_recipe"}, 400)

        turn = None
        sess_fmt = ""
        sess_id = ""
        for sess in store.list_sessions():
            for t in sess.turns:
                if t.request_id == turn_id:
                    turn = t
                    sess_fmt = sess.format
                    sess_id = sess.session_id
                    break
            if turn:
                break
        if turn is None:
            return JSONResponse({"error": "turn not found", "code": "not_found"}, 404)

        raw = _get_raw_request(store, turn_id)
        if raw is None:
            return JSONResponse(
                {"error": "raw request not available for this turn", "code": "no_raw_request"},
                404,
            )

        from ctxpress.blocks.grouper import group_atoms
        from ctxpress.observe.tokens import build_counter
        from ctxpress.recipe.apply import RecipeApplyError, apply_recipe, validate_operations
        from ctxpress.recipe.model import AtomId, Level

        counter = build_counter(config.token_counter.type)
        atoms = group_atoms(raw, sess_fmt, turn_id, sess_id, counter)
        summaries = _summary_map_for_atoms(store, atoms, config)

        raw_levels = body.get("block_levels", {})
        parsed_levels: dict[AtomId, Level] = {}
        for aid_str, lev_str in raw_levels.items():
            try:
                parsed_levels[AtomId(aid_str)] = Level[lev_str]
            except (KeyError, ValueError):
                return JSONResponse(
                    {"error": f"invalid level '{lev_str}'", "code": "invalid_recipe"}, 400
                )

        operations = body.get("operations", [])
        pinned_raw = body.get("pinned_atoms", [])
        pinned_set = {AtomId(a) for a in pinned_raw}

        try:
            effective = validate_operations(operations, parsed_levels)
        except RecipeApplyError as e:
            return JSONResponse({"error": e.message, "code": e.code}, 400)

        try:
            result = apply_recipe(raw, sess_fmt, atoms, effective, pinned_set, counter, summaries)
        except RecipeApplyError as e:
            return JSONResponse({"error": e.message, "code": e.code}, 400)

        return {
            "turn_id": turn_id,
            "original_tokens": result.original_tokens,
            "rewritten_tokens": result.rewritten_tokens,
            "estimated_tokens_saved": result.estimated_tokens_saved,
            "changed_atoms": result.changed_atoms,
            "per_atom_diff": [
                {
                    "atom_id": d.atom_id,
                    "level": d.level.name,
                    "original_tokens": d.original_tokens,
                    "rewritten_tokens": d.rewritten_tokens,
                    "changed": d.changed,
                }
                for d in result.per_atom_diff
            ],
            "rewritten_request": result.rewritten,
        }


def _build_inspector_response(
    turn,
    raw: dict | None,
    store=None,
    config: Config | None = None,
    session_id: str = "",
) -> dict:
    context = _build_inspector_context(turn, raw)
    response = {
        "turn_id": turn.request_id,
        "metadata": {
            "format": turn.format,
            "model": turn.model,
            "stream": turn.is_streaming,
            "request_id": turn.request_id,
            "timestamp": turn.timestamp,
        },
        **context,
    }
    response.update(_build_rewrite_visibility(turn, raw, store, config, session_id))
    return response


def _build_turn_context_inspector(
    turn,
    raw: dict | None,
    store,
    config: Config,
    session_id: str,
) -> dict:
    context = _build_inspector_context(turn, raw)
    raw_state = "available" if raw is not None else "raw_request_unavailable"
    return {
        "turn_id": turn.request_id,
        "request_id": turn.request_id,
        "session_id": session_id,
        "conversation_id": None,
        "provider_format": turn.format,
        "model": turn.model,
        "stream": turn.is_streaming,
        "timestamp": turn.timestamp,
        "raw_state": raw_state,
        "wire_view": _wire_view_for_context(turn, context, raw_state),
        "composition": _composition_view_for_turn(turn),
        "block_overlay": _block_overlay_for_turn(turn, raw, store, config, session_id),
        "rewrite_view": _rewrite_view_for_turn(turn, raw, store, config, session_id),
        "forwarded_payload_view": _forwarded_payload_view_for_turn(
            turn, raw, store, config, session_id
        ),
        "pipeline_trace": build_pipeline_trace_for_turn(turn, raw, store, config, session_id),
    }


def _wire_view_for_context(turn, context: dict, raw_state: str) -> dict:
    system_blocks = []
    for block in context["system"]["blocks"]:
        path = "/system" if len(context["system"]["blocks"]) == 1 else f"/system/{block['index']}"
        system_blocks.append(
            {
                "index": block["index"],
                "tokens": block["tokens"],
                "cache_control": block["cache_control"],
                "preview": block.get("text", "")[:200],
                "raw_ref": _wire_source_ref_id(turn.request_id, path, raw_state),
            }
        )
    tools = []
    for index, tool in enumerate(context["tools"]):
        tools.append(
            {
                "name": tool["name"],
                "tokens": tool["tokens"],
                "cache_control": tool["cache_control"],
                "is_mcp": tool["is_mcp"],
                "raw_ref": _wire_source_ref_id(turn.request_id, f"/tools/{index}", raw_state),
            }
        )
    messages = []
    for message in context["messages"]:
        path = f"/messages/{message['index']}"
        messages.append(
            {
                "index": message["index"],
                "role": message["role"],
                "tokens": message["tokens"],
                "preview": message["preview"],
                "cache_control": bool(message.get("cache_control")),
                "raw_ref": _wire_source_ref_id(turn.request_id, path, raw_state),
            }
        )
    return {
        "system": {"tokens": context["system"]["tokens"], "blocks": system_blocks},
        "tools": tools,
        "messages": messages,
        "metadata": {
            "upstream_url": turn.upstream_url,
            "content_type": "application/json" if raw_state == "available" else None,
        },
    }


def _wire_source_ref_id(request_id: str, json_path: str, raw_state: str) -> str | None:
    if raw_state != "available":
        return None
    from ctxpress.observe.sources import source_ref_id_for_path

    return source_ref_id_for_path(request_id, json_path)


def _composition_view_for_turn(turn) -> dict:
    analysis = turn.analysis
    usage = turn.usage
    return {
        "total_tokens": analysis.total_tokens,
        "system_tokens": analysis.system_tokens,
        "tool_definitions_tokens": analysis.tool_definitions_tokens,
        "history_messages_tokens": analysis.history_messages_tokens,
        "current_message_tokens": analysis.current_message_tokens,
        "cache_hint": {
            "breakpoints": analysis.cache_hint.breakpoints,
            "expects_cache": analysis.cache_hint.expects_cache,
        },
        "usage": {
            "input_tokens": usage.input_tokens if usage else 0,
            "output_tokens": usage.output_tokens if usage else 0,
            "cache_creation_input_tokens": usage.cache_creation_input_tokens if usage else 0,
            "cache_read_input_tokens": usage.cache_read_input_tokens if usage else 0,
        },
    }


def _block_overlay_for_turn(
    turn,
    raw: dict | None,
    store,
    config: Config,
    session_id: str,
) -> dict:
    if raw is None:
        return {
            "view_mode": "unavailable",
            "blocks": [],
            "state": "raw_request_unavailable",
        }
    from ctxpress.blocks.descriptors import contract_blocks_from_atoms
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.observe.tokens import build_counter

    counter = build_counter(config.token_counter.type)
    atoms = group_atoms(raw, turn.format, turn.request_id, session_id, counter)
    recipe = _get_recipe_for_request(store, turn.request_id)
    selected = dict(recipe.block_levels) if recipe is not None else {}
    summaries = _summary_map_for_atoms(store, atoms, config)
    visibility = _build_rewrite_visibility(turn, raw, store, config, session_id)
    rewritten_payload = visibility.get("rewritten_request")
    if not isinstance(rewritten_payload, dict):
        rewritten_payload = None
    blocks, descriptors, refs, spans = contract_blocks_from_atoms(
        atoms,
        provider_format=turn.format,
        turn_id=turn.request_id,
        summaries=summaries,
        selected_levels=selected,
        raw_available=True,
    )
    descriptors_by_id = {d.block_id: d for d in descriptors}
    refs_by_id = {ref.source_ref_id: ref for ref in refs}
    spans_by_id = {span.source_span_id: span for span in spans}

    def source_span_detail(span_id: str) -> dict | None:
        span = spans_by_id.get(span_id)
        if span is None:
            return None
        detail = span.as_dict()
        raw_value = _resolve_json_path(raw, span.json_path)
        detail["original_source_text"] = _inspector_source_text_for_json_value(raw_value)
        detail["original_source_text_available"] = raw_value is not None
        detail["source_text_origin"] = "raw"
        display_value = raw_value
        if rewritten_payload is not None:
            display_value = _resolve_json_path(rewritten_payload, span.json_path)
            detail["source_text_origin"] = "rewritten"
        if rewritten_payload is not None and display_value is None:
            detail["source_text"] = "[ctxpress omitted from rewritten payload]"
            detail["source_text_available"] = False
        else:
            detail["source_text"] = _inspector_source_text_for_json_value(display_value)
            detail["source_text_available"] = display_value is not None
        detail["source_tree"] = _inspector_source_tree_for_json_value(display_value)
        return detail

    return {
        "view_mode": "atomic",
        "blocks": [
            {
                "block_id": block.block_id,
                "block_type": block.block_type,
                "resolved_atom_ids": [str(atom_id) for atom_id in block.atom_ids],
                "wire_refs": list(block.source_refs),
                "source_spans": list(block.source_spans),
                "source_ref_details": [
                    refs_by_id[ref_id].as_dict()
                    for ref_id in block.source_refs
                    if ref_id in refs_by_id
                ],
                "source_span_details": [
                    detail
                    for span_id in block.source_spans
                    if (detail := source_span_detail(span_id)) is not None
                ],
                "selected_depth": descriptors_by_id[block.block_id].selected_depth.value,
                "summary_status": descriptors_by_id[block.block_id].summary_status,
                "cache_risk": descriptors_by_id[block.block_id].cache_risk,
                "title": descriptors_by_id[block.block_id].title,
                "kind": descriptors_by_id[block.block_id].kind,
                "gist": descriptors_by_id[block.block_id].gist,
                "tokens": descriptors_by_id[block.block_id].token_cost_by_depth.get("full"),
            }
            for block in blocks
        ],
    }


def _rewrite_view_for_turn(
    turn,
    raw: dict | None,
    store,
    config: Config,
    session_id: str,
) -> dict:
    recipe = _get_recipe_for_request(store, turn.request_id)
    if recipe is None:
        return {
            "rewrite_state": "none",
            "applied_plan_id": None,
            "materialized_payload_id": None,
            "original_tokens": turn.analysis.total_tokens,
            "rewritten_tokens": None,
            "changed_blocks": [],
            "fallback_reason": None,
        }
    if recipe.metadata.apply_status == "fallback_transparent":
        return {
            "rewrite_state": "fallback_transparent",
            "applied_plan_id": recipe.recipe_id,
            "materialized_payload_id": None,
            "original_tokens": turn.analysis.total_tokens,
            "rewritten_tokens": turn.analysis.total_tokens,
            "changed_blocks": [],
            "fallback_reason": "transparent payload was sent upstream",
        }
    if raw is None:
        return {
            "rewrite_state": "rewrite_unavailable",
            "applied_plan_id": recipe.recipe_id,
            "materialized_payload_id": None,
            "original_tokens": turn.analysis.total_tokens,
            "rewritten_tokens": None,
            "changed_blocks": _changed_atoms_from_recipe(recipe),
            "fallback_reason": "raw_request_unavailable",
        }
    visibility = _build_rewrite_visibility(turn, raw, store, config, session_id)
    if visibility.get("rewrite_error"):
        return {
            "rewrite_state": "rewrite_unavailable",
            "applied_plan_id": recipe.recipe_id,
            "materialized_payload_id": None,
            "original_tokens": turn.analysis.total_tokens,
            "rewritten_tokens": None,
            "changed_blocks": _changed_atoms_from_recipe(recipe),
            "fallback_reason": visibility["rewrite_error"]["code"],
        }
    diff = visibility.get("rewrite_diff") or {}
    return {
        "rewrite_state": "rewritten",
        "applied_plan_id": recipe.recipe_id,
        "materialized_payload_id": None,
        "original_tokens": diff.get("original_tokens", turn.analysis.total_tokens),
        "rewritten_tokens": diff.get("rewritten_tokens"),
        "changed_blocks": visibility.get("applied_recipe", {}).get("changed_atoms", []),
        "fallback_reason": None,
    }


def _forwarded_payload_view_for_turn(
    turn,
    raw: dict | None,
    store,
    config: Config,
    session_id: str,
) -> dict:
    record = _get_forwarded_payload_record(store, turn.request_id)
    if record is not None:
        payload = record.get("payload")
        return _forwarded_payload_view(
            state="recorded",
            source=str(record.get("source") or "forwarder"),
            provider_format=str(record.get("provider_format") or turn.format),
            payload=payload if isinstance(payload, dict) else None,
            exact=True,
            body_bytes=_safe_int(record.get("body_bytes")),
            payload_hash=record.get("payload_hash"),
            created_at=record.get("created_at"),
            scrubbed=bool(record.get("scrubbed")),
            note=None,
        )

    materialized = _latest_materialized_payload_record_for_routes(store, turn.request_id)
    if materialized is not None and isinstance(materialized.get("payload"), dict):
        return _forwarded_payload_view(
            state="recovered",
            source="materialized_payload",
            provider_format=str(materialized.get("provider_format") or turn.format),
            payload=materialized["payload"],
            exact=True,
            body_bytes=None,
            payload_hash=materialized.get("materialized_payload_hash"),
            created_at=None,
            scrubbed=True,
            note="Recovered from materialized payload persistence.",
        )

    recipe = _get_recipe_for_request(store, turn.request_id)
    if recipe is not None:
        materialized_payload = getattr(recipe, "materialized_payload", None)
        if isinstance(materialized_payload, dict):
            return _forwarded_payload_view(
                state="recovered",
                source="recipe_materialized_payload",
                provider_format=turn.format,
                payload=materialized_payload,
                exact=True,
                body_bytes=None,
                payload_hash=None,
                created_at=getattr(recipe.metadata, "finalized_at", None),
                scrubbed=True,
                note="Recovered from finalized HITL materialized payload.",
            )
        if recipe.metadata.apply_status == "fallback_transparent" and raw is not None:
            return _forwarded_payload_view(
                state="same_as_original",
                source="fallback_transparent",
                provider_format=turn.format,
                payload=raw,
                exact=True,
                body_bytes=None,
                payload_hash=None,
                created_at=getattr(recipe.metadata, "finalized_at", None),
                scrubbed=True,
                note="The original request was forwarded.",
            )
        if recipe.metadata.apply_status == "applied" and raw is not None:
            visibility = _build_rewrite_visibility(turn, raw, store, config, session_id)
            rewritten = visibility.get("rewritten_request")
            if isinstance(rewritten, dict):
                return _forwarded_payload_view(
                    state="reconstructed",
                    source="recipe_reconstruction",
                    provider_format=turn.format,
                    payload=rewritten,
                    exact=False,
                    body_bytes=None,
                    payload_hash=None,
                    created_at=getattr(recipe.metadata, "finalized_at", None),
                    scrubbed=True,
                    note=(
                        "Reconstructed from the applied recipe because this turn predates "
                        "forwarded payload recording."
                    ),
                )

    if raw is not None:
        return _forwarded_payload_view(
            state="same_as_original",
            source="raw_request",
            provider_format=turn.format,
            payload=raw,
            exact=True,
            body_bytes=None,
            payload_hash=None,
            created_at=turn.timestamp,
            scrubbed=True,
            note="No rewrite trace exists; ctxpress forwarded the original request.",
        )
    return {
        "state": "unavailable",
        "source": "none",
        "provider_format": turn.format,
        "payload": None,
        "exact": False,
        "body_bytes": 0,
        "payload_hash": None,
        "created_at": None,
        "scrubbed": False,
        "note": "No raw or forwarded payload record is available for this turn.",
    }


def _forwarded_payload_view(
    *,
    state: str,
    source: str,
    provider_format: str,
    payload: dict | None,
    exact: bool,
    body_bytes: int | None,
    payload_hash: object,
    created_at: object,
    scrubbed: bool,
    note: str | None,
) -> dict:
    computed = _payload_bytes_and_hash(payload)
    return {
        "state": state,
        "source": source,
        "provider_format": provider_format,
        "payload": payload,
        "exact": exact,
        "body_bytes": body_bytes if body_bytes is not None else computed["body_bytes"],
        "payload_hash": str(payload_hash) if payload_hash else computed["payload_hash"],
        "created_at": created_at,
        "scrubbed": scrubbed,
        "note": note,
    }


def _payload_bytes_and_hash(payload: dict | None) -> dict:
    if payload is None:
        return {"body_bytes": 0, "payload_hash": None}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return {
        "body_bytes": len(body),
        "payload_hash": "sha256:" + hashlib.sha256(body).hexdigest(),
    }


def _safe_int(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _get_forwarded_payload_record(store, request_id: str) -> dict | None:
    if store is None or not hasattr(store, "get_forwarded_payload"):
        return None
    try:
        record = store.get_forwarded_payload(request_id)
    except Exception:
        return None
    return record if isinstance(record, dict) else None


def _latest_materialized_payload_record_for_routes(store, request_id: str) -> dict | None:
    if store is None or not hasattr(store, "list_materialized_payload_records"):
        return None
    try:
        rows = store.list_materialized_payload_records(request_id=request_id, limit=1)
    except Exception:
        return None
    row = rows[0] if rows else None
    return row if isinstance(row, dict) else None


def _build_inspector_context(turn, raw: dict | None, analysis=None) -> dict:
    analysis = analysis or turn.analysis
    is_openai = turn.format == "openai-chat"

    system_blocks = _build_system_blocks(analysis, raw, is_openai)
    tools = _build_tools(analysis, raw)
    messages, current_idx = _build_messages(turn.format, analysis, raw)

    return {
        "system": {
            "tokens": analysis.system_tokens,
            "blocks": system_blocks,
        },
        "tools": tools,
        "messages": messages,
        "current_message_index": current_idx,
        "raw_request": raw,
    }


def _build_rewrite_visibility(
    turn,
    raw: dict | None,
    store,
    config: Config | None,
    session_id: str,
) -> dict:
    recipe = _get_recipe_for_request(store, turn.request_id)
    if recipe is None:
        return {}

    changed_atoms = _changed_atoms_from_recipe(recipe)
    applied_recipe = _serialize_applied_recipe(recipe, changed_atoms)
    status = recipe.metadata.apply_status
    if status != "applied":
        return {
            "applied_recipe": _serialize_applied_recipe(recipe, []),
            "rewrite_diff": None,
            "message_diffs": [],
            "rewritten_request": None,
            "rewritten_view": None,
        }

    if raw is None or config is None:
        return {
            "applied_recipe": applied_recipe,
            "rewrite_diff": None,
            "message_diffs": [],
            "rewritten_request": None,
            "rewritten_view": None,
            "rewrite_error": {
                "code": "no_raw_request",
                "message": "Layer 0 raw request is unavailable, so rewritten view cannot be rebuilt.",
            },
        }

    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.observe.analyzer import PayloadAnalyzer
    from ctxpress.observe.tokens import build_counter
    from ctxpress.proxy.formats.detector import get_format
    from ctxpress.recipe.apply import RecipeApplyError, apply_recipe
    from ctxpress.recipe.materializer import materialize_recipe_payload

    counter = build_counter(config.token_counter.type)
    atoms = group_atoms(
        raw,
        turn.format,
        turn.request_id,
        session_id or recipe.session_id,
        counter,
        conversation_id=recipe.conversation_id,
    )
    try:
        summaries = _summary_map_for_atoms(store, atoms, config)
        if recipe.omitted_atoms:
            materialized = materialize_recipe_payload(
                raw,
                turn.format,
                atoms,
                recipe,
                counter,
                summaries,
                omitted_atom_ids=recipe.omitted_atoms,
            )
            if materialized.validation.get("status") != "ok":
                errors = materialized.validation.get("errors") or ["materialization failed"]
                return {
                    "applied_recipe": applied_recipe,
                    "rewrite_diff": None,
                    "message_diffs": [],
                    "rewritten_request": None,
                    "rewritten_view": None,
                    "rewrite_error": {
                        "code": str(errors[0]).split(":", 1)[0],
                        "message": str(errors[0]),
                    },
                }
            rewritten_payload = materialized.payload
            original_tokens = int(materialized.diff_summary.get("original_tokens", 0))
            rewritten_tokens = materialized.token_estimate
            estimated_tokens_saved = int(materialized.diff_summary.get("estimated_tokens_saved", 0))
            changed_atoms = [str(aid) for aid in materialized.changed_blocks]
            per_atom_diff = []
        else:
            result = apply_recipe(
                raw,
                turn.format,
                atoms,
                recipe.block_levels,
                recipe.pinned_atoms,
                counter,
                summaries,
            )
            rewritten_payload = result.rewritten
            original_tokens = result.original_tokens
            rewritten_tokens = result.rewritten_tokens
            estimated_tokens_saved = result.estimated_tokens_saved
            changed_atoms = [str(a) for a in result.changed_atoms]
            per_atom_diff = result.per_atom_diff
    except RecipeApplyError as exc:
        return {
            "applied_recipe": applied_recipe,
            "rewrite_diff": None,
            "message_diffs": [],
            "rewritten_request": None,
            "rewritten_view": None,
            "rewrite_error": {"code": exc.code, "message": exc.message},
        }

    fmt = get_format(turn.format)
    if fmt is None:
        return {
            "applied_recipe": applied_recipe,
            "rewrite_diff": None,
            "message_diffs": [],
            "rewritten_request": None,
            "rewritten_view": None,
            "rewrite_error": {
                "code": "schema_uncertain",
                "message": f"unsupported format for rewritten inspector view: {turn.format}",
            },
        }

    rewritten_analysis = PayloadAnalyzer(counter).analyze(rewritten_payload, fmt)
    rewritten_message_tokens = _message_tokens_by_index(
        turn.format,
        rewritten_payload,
        rewritten_analysis,
    )
    applied_recipe = _serialize_applied_recipe(recipe, changed_atoms)
    message_diffs = _build_message_diffs(
        atoms,
        per_atom_diff,
        rewritten_message_tokens=rewritten_message_tokens,
    )
    return {
        "applied_recipe": applied_recipe,
        "rewrite_diff": {
            "original_tokens": original_tokens,
            "rewritten_tokens": rewritten_tokens,
            "estimated_tokens_saved": estimated_tokens_saved,
            "per_atom_diff": [
                {
                    "atom_id": d.atom_id,
                    "level": d.level.name,
                    "original_tokens": d.original_tokens,
                    "rewritten_tokens": d.rewritten_tokens,
                    "changed": d.changed,
                }
                for d in per_atom_diff
            ],
        },
        "message_diffs": message_diffs,
        "rewritten_request": rewritten_payload,
        "rewritten_view": _build_inspector_context(turn, rewritten_payload, rewritten_analysis),
    }


def _get_recipe_for_request(store, request_id: str):
    if store is not None and hasattr(store, "get_recipe_for_request"):
        return store.get_recipe_for_request(request_id)
    return None


def _changed_atoms_from_recipe(recipe) -> list[str]:
    from ctxpress.recipe.model import Level

    changed = [
        str(aid)
        for aid, level in recipe.block_levels.items()
        if level != Level.L3_FULL and aid not in recipe.pinned_atoms
    ]
    changed.extend(str(aid) for aid in recipe.omitted_atoms)
    return list(dict.fromkeys(changed))


def _serialize_applied_recipe(recipe, changed_atoms: list[str]) -> dict:
    md = recipe.metadata
    return {
        "recipe_id": recipe.recipe_id,
        "source": md.source,
        "apply_status": md.apply_status,
        "estimated_tokens_in": md.estimated_tokens_in,
        "estimated_tokens_saved": md.estimated_tokens_saved,
        "changed_atoms": changed_atoms,
        "omitted_atoms": [str(aid) for aid in sorted(recipe.omitted_atoms)],
    }


def _build_message_diffs(
    atoms, per_atom_diff, rewritten_message_tokens: dict[int, int]
) -> list[dict]:
    diff_by_atom = {d.atom_id: d for d in per_atom_diff if d.changed}
    result: list[dict] = []
    for atom in atoms:
        diff = diff_by_atom.get(atom.atom_id)
        if diff is None:
            continue
        for path in atom.json_paths:
            msg_idx = _message_index_from_path(path)
            if msg_idx is None:
                continue
            result.append(
                {
                    "message_index": msg_idx,
                    "atom_id": diff.atom_id,
                    "level": diff.level.name,
                    "changed": diff.changed,
                    "original_tokens": diff.original_tokens,
                    "rewritten_tokens": rewritten_message_tokens.get(
                        msg_idx,
                        diff.rewritten_tokens,
                    ),
                }
            )
    return result


_COMPARE_TEXT_LIMIT = 1200


def _build_content_diffs(raw: dict, rewritten: dict, atoms, per_atom_diff) -> list[dict]:
    diff_by_atom = {d.atom_id: d for d in per_atom_diff if d.changed}
    rows: list[dict] = []
    for atom in atoms:
        diff = diff_by_atom.get(atom.atom_id)
        if diff is None:
            continue
        original_text = _extract_atom_text(raw, atom)
        rewritten_text = _extract_atom_text(rewritten, atom)
        rows.append(
            {
                "atom_id": str(atom.atom_id),
                "level": diff.level.name,
                "changed": diff.changed,
                "original_text": _clip_compare_text(original_text),
                "rewritten_text": _clip_compare_text(rewritten_text),
                "original_truncated": len(original_text) > _COMPARE_TEXT_LIMIT,
                "rewritten_truncated": len(rewritten_text) > _COMPARE_TEXT_LIMIT,
            }
        )
    return rows


def _extract_atom_text(payload: dict, atom) -> str:
    parts = []
    for path in atom.json_paths:
        target = _resolve_json_path(payload, path)
        text = _display_text_for_json_value(target)
        if text:
            parts.append(text)
    return "\n\n---\n\n".join(parts)


def _resolve_json_path(payload: dict, path: str):
    if not path.startswith("/"):
        return None
    cur = payload
    for raw_part in path.strip("/").split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        elif isinstance(cur, list):
            if not part.isdigit():
                return None
            idx = int(part)
            if idx >= len(cur):
                return None
            cur = cur[idx]
        else:
            return None
    return cur


def _display_text_for_json_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        if value.get("content") is not None:
            return _display_text_for_json_value(value.get("content"))
        if isinstance(value.get("tool_calls"), list):
            return _display_text_for_json_value(value.get("tool_calls"))
        if "text" in value:
            return _display_text_for_json_value(value.get("text"))
        if "input" in value:
            return _display_text_for_json_value(value.get("input"))
        if isinstance(value.get("function"), dict):
            return _display_text_for_json_value(value["function"].get("arguments"))
        return json.dumps(value, ensure_ascii=False, indent=2)
    if isinstance(value, list):
        parts = [_display_text_for_json_value(item) for item in value]
        return "\n".join(part for part in parts if part)
    return json.dumps(value, ensure_ascii=False, indent=2)


def _inspector_source_text_for_json_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2)


def _inspector_source_tree_for_json_value(value) -> list[dict]:
    tools = _inspector_tool_nodes(value)
    if tools:
        return [{"label": "tools", "children": tools}]
    return []


def _inspector_tool_nodes(value) -> list[dict]:
    if isinstance(value, dict):
        for key in ("tools", "tool_calls", "content"):
            nested = value.get(key)
            if isinstance(nested, list):
                nodes = _inspector_tool_nodes(nested)
                if nodes:
                    return nodes
        node = _inspector_tool_node(value, 0)
        return [node] if node is not None else []
    if not isinstance(value, list):
        return []
    nodes = []
    for index, item in enumerate(value):
        if isinstance(item, dict):
            node = _inspector_tool_node(item, index)
            if node is not None:
                nodes.append(node)
    return nodes


def _inspector_tool_node(item: dict, index: int) -> dict | None:
    function = item.get("function") if isinstance(item.get("function"), dict) else {}
    input_schema = item.get("input_schema") if isinstance(item.get("input_schema"), dict) else {}
    name = item.get("name") or function.get("name") or item.get("tool_name")
    if not name and (function or input_schema or item.get("type") in {"function", "tool_use"}):
        name = item.get("id") or f"tool[{index}]"
    if not name:
        return None
    description = item.get("description") or function.get("description")
    schema = input_schema or function.get("parameters")
    node = {"label": str(name)}
    if description:
        node["description"] = str(description)
    if isinstance(schema, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict) and properties:
            node["children"] = [{"label": str(key)} for key in list(properties)[:8]]
    return node


def _clip_compare_text(text: str) -> str:
    if len(text) <= _COMPARE_TEXT_LIMIT:
        return text
    return text[:_COMPARE_TEXT_LIMIT].rstrip() + "\n..."


def _message_tokens_by_index(fmt_name: str, raw: dict | None, analysis) -> dict[int, int]:
    if not raw:
        return {}
    sys_role = "system" if fmt_name == "openai-chat" else None
    raw_msgs = raw.get("messages", [])
    per_msg_idx = 0
    tokens: dict[int, int] = {}
    for i, msg in enumerate(raw_msgs):
        if not isinstance(msg, dict):
            continue
        if sys_role and msg.get("role", "") == sys_role:
            continue
        if per_msg_idx < len(analysis.per_message):
            tokens[i] = analysis.per_message[per_msg_idx].tokens
        per_msg_idx += 1
    return tokens


def _message_index_from_path(path: str) -> int | None:
    prefix = "/messages/"
    if not path.startswith(prefix):
        return None
    rest = path[len(prefix) :]
    if "/" in rest:
        rest = rest.split("/", 1)[0]
    if not rest.isdigit():
        return None
    return int(rest)


def _build_system_blocks(analysis, raw: dict | None, is_openai: bool) -> list[dict]:
    if is_openai and raw:
        sys_msgs = [
            m for m in raw.get("messages", []) if isinstance(m, dict) and m.get("role") == "system"
        ]
        if sys_msgs:
            blocks = []
            for idx, m in enumerate(sys_msgs):
                text = m.get("content", "")
                if isinstance(text, list):
                    text = " ".join(
                        b.get("text", "")
                        for b in text
                        if isinstance(b, dict) and b.get("type") == "text"
                    )
                blocks.append(
                    {
                        "index": idx,
                        "text": text or "",
                        "tokens": analysis.system_blocks[idx].tokens
                        if idx < len(analysis.system_blocks)
                        else 0,
                        "cache_control": False,
                        "raw": m,
                    }
                )
            return blocks
    blocks = []
    for sb in analysis.system_blocks:
        block = {
            "index": sb.index,
            "text": sb.preview,
            "tokens": sb.tokens,
            "cache_control": sb.has_cache_control,
        }
        if raw and isinstance(raw.get("system"), list):
            sys_list = raw["system"]
            if sb.index < len(sys_list) and isinstance(sys_list[sb.index], dict):
                raw_blk = sys_list[sb.index]
                block["raw"] = raw_blk
                block["text"] = raw_blk.get("text", sb.preview)
        elif raw and isinstance(raw.get("system"), str):
            if sb.index == 0:
                block["text"] = raw["system"]
                block["raw"] = {"type": "text", "text": raw["system"]}
        blocks.append(block)
    return blocks


def _build_tools(analysis, raw: dict | None) -> list[dict]:
    tools = []
    for tb in analysis.tools:
        entry: dict = {
            "name": tb.name,
            "tokens": tb.tokens,
            "cache_control": tb.has_cache_control,
            "is_mcp": tb.is_mcp,
        }
        if raw:
            for rt in raw.get("tools", []):
                if isinstance(rt, dict):
                    tname = rt.get("name") or (rt.get("function", {}) or {}).get("name")
                    if tname == tb.name:
                        entry["raw"] = rt
                        break
        tools.append(entry)
    return tools


def _build_messages(fmt_name: str, analysis, raw: dict | None) -> tuple[list[dict], int]:
    if not raw:
        return [], 0
    sys_role = "system" if fmt_name == "openai-chat" else None
    per_msg = analysis.per_message
    per_msg_idx = 0
    raw_msgs = raw.get("messages", [])
    messages = []
    current_idx = 0
    for i, m in enumerate(raw_msgs):
        if not isinstance(m, dict):
            continue
        role = m.get("role", "")
        if sys_role and role == sys_role:
            continue
        full, blocks = _extract_content(m)
        if role == "user":
            current_idx = i
        tokens = 0
        if per_msg_idx < len(per_msg):
            tokens = per_msg[per_msg_idx].tokens
        per_msg_idx += 1
        messages.append(
            {
                "index": i,
                "role": role,
                "tokens": tokens,
                "preview": full[:200],
                "content": full,
                "blocks": blocks,
                "cache_control": m.get("cache_control"),
                "raw": m,
            }
        )
    return messages, current_idx


def _serialize_compact_group(g) -> dict:
    return {
        "group_id": g.group_id,
        "kind": g.kind,
        "position": g.position,
        "atom_ids": list(g.atom_ids),
        "tokens": g.tokens,
        "summary_l1": g.summary_l1,
        "protected": g.protected,
    }


def _segment_view_for_atoms(store, session_id: str, atoms, compact_groups) -> dict:
    from ctxpress.blocks.segmenter import fallback_segments_from_compact_groups

    stored_segments, store_error = _stored_segments(store, session_id)
    if stored_segments and _segments_cover_atoms(stored_segments, atoms):
        atom_map = {a.atom_id: a for a in atoms}
        return {
            "view_mode": "segment",
            "segments": [_serialize_segment(s, atom_map) for s in stored_segments],
            "segment_status": {
                "source": "store",
                "reason": None,
                "stale": False,
            },
        }

    reason = store_error or ("stale_segment" if stored_segments else "no_segment")
    fallback_segments = fallback_segments_from_compact_groups(session_id, compact_groups)
    atom_map = {a.atom_id: a for a in atoms}
    return {
        "view_mode": "compact",
        "segments": [_serialize_segment(s, atom_map) for s in fallback_segments],
        "segment_status": {
            "source": "compact_fallback",
            "reason": reason,
            "stale": reason == "stale_segment",
        },
    }


def _stored_segments(store, session_id: str) -> tuple[list, str | None]:
    if store is None or not hasattr(store, "get_segments"):
        return [], None
    try:
        return list(store.get_segments(session_id) or []), None
    except Exception:
        _log.warning("failed to load segments for session %s", session_id, exc_info=True)
        return [], "store_error"


def _segments_cover_atoms(segments, atoms) -> bool:
    expected = [a.atom_id for a in atoms]
    actual = []
    seen = set()
    for segment in sorted(segments, key=lambda s: s.position):
        for atom_id in segment.atom_ids:
            if atom_id in seen:
                return False
            seen.add(atom_id)
            actual.append(atom_id)
    return actual == expected


def _serialize_segment(segment, atom_map: dict) -> dict:
    segment_atoms = [atom_map[aid] for aid in segment.atom_ids if aid in atom_map]
    return {
        "segment_id": segment.segment_id,
        "label": segment.label,
        "position": segment.position,
        "atom_ids": list(segment.atom_ids),
        "tokens": sum(a.tokens for a in segment_atoms),
        "summary_l1": segment_atoms[0].summary_l1 if segment_atoms else "",
        "protected": any(a.protected for a in segment_atoms),
        "generated_at": segment.generated_at,
        "provider": segment.provider,
        "model": segment.model,
        "manual_locked": segment.manual_locked,
        "status": getattr(segment, "status", "committed"),
        "boundary_confidence": getattr(segment, "boundary_confidence", 1.0),
        "thread_id": getattr(segment, "thread_id", None),
        "start_unit_id": getattr(segment, "start_unit_id", ""),
        "end_unit_id": getattr(segment, "end_unit_id", ""),
        "metadata": dict(getattr(segment, "metadata", {}) or {}),
    }


def register_hitl_routes(app, config: Config, coordinator, latch) -> None:
    @app.get("/_api/hitl/hold-next")
    async def hold_next_status() -> dict:
        t = latch.target
        return {
            "status": latch.status,
            "scope": t.scope if t is not None else "global",
        }

    @app.post("/_api/hitl/hold-next")
    async def hold_next_arm() -> JSONResponse:
        if not config.hitl.enabled:
            return JSONResponse(
                {"error": "HITL is not enabled. Set hitl.enabled=true.", "code": "hitl_disabled"},
                403,
            )
        if not config.hitl.trigger.manual_hold_next:
            return JSONResponse(
                {
                    "error": "Manual hold-next is not enabled. Set hitl.trigger.manual_hold_next=true.",
                    "code": "manual_hold_disabled",
                },
                403,
            )
        latch.arm()
        return {"status": "armed", "scope": "global"}

    @app.delete("/_api/hitl/hold-next")
    async def hold_next_clear() -> dict:
        latch.disarm()
        return {"status": "disarmed", "scope": "global"}

    @app.get("/_api/hitl/pending")
    async def pending_list() -> dict:
        return {"pending": coordinator.snapshot_with_elapsed()}

    @app.get("/_api/hitl/pending/{request_id}")
    async def pending_detail(request_id: str) -> dict:
        review = coordinator.get_review(request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        summary_scheduler = getattr(app.state, "summary_scheduler", None)
        summary_statuses = {}
        if summary_scheduler is not None:
            summary_scheduler.enqueue_on_demand(
                review.raw_body,
                review.atoms,
                review.request_id,
                review.session_id,
            )
            summary_statuses = summary_scheduler.status_for_atoms(review.atoms)
        summaries = _summary_map_from_statuses(summary_statuses)
        if not summaries:
            summaries = _summary_map_for_atoms(
                getattr(app.state, "store", None), review.atoms, config
            )
        segmenter = getattr(app.state, "segmenter", None)
        if segmenter is not None:
            task = asyncio.create_task(
                segmenter.maybe_resegment(review.session_id, review.atoms, force=True)
            )
            task.add_done_callback(_log_background_segment_result)
        segment_view = _segment_view_for_atoms(
            getattr(app.state, "store", None),
            review.session_id,
            review.atoms,
            review.compact_groups,
        )
        cache_warning = _cache_warning_for_atoms(
            review.raw_body or {},
            review.format,
            review.atoms,
            review.model,
            getattr(app.state, "store", None),
            review.session_id,
        )
        elapsed = coordinator.snapshot_with_elapsed()
        elapsed_entry = next((e for e in elapsed if e["request_id"] == request_id), None)
        return {
            "request_id": review.request_id,
            "session_id": review.session_id,
            "conversation_id": review.conversation_id,
            "format": review.format,
            "model": review.model,
            "held_at": elapsed_entry["held_at"] if elapsed_entry else 0.0,
            "elapsed_seconds": elapsed_entry["elapsed_seconds"] if elapsed_entry else 0.0,
            "timeout_seconds": elapsed_entry["timeout_seconds"] if elapsed_entry else 0.0,
            "proposed_recipe": {
                "recipe_id": review.proposed_recipe.recipe_id,
                "block_levels": {
                    str(aid): lev.name for aid, lev in review.proposed_recipe.block_levels.items()
                },
                "metadata": {
                    "source": review.proposed_recipe.metadata.source,
                    "proposed_at": review.proposed_recipe.metadata.proposed_at,
                    "finalized_at": review.proposed_recipe.metadata.finalized_at,
                    "estimated_tokens_in": review.proposed_recipe.metadata.estimated_tokens_in,
                    "estimated_tokens_saved": review.proposed_recipe.metadata.estimated_tokens_saved,
                    "apply_status": review.proposed_recipe.metadata.apply_status,
                },
            },
            "view_mode": segment_view["view_mode"],
            "atoms": [_serialize_atom(a, summaries=summaries, config=config) for a in review.atoms],
            "segments": segment_view["segments"],
            "segment_status": segment_view["segment_status"],
            "summary_statuses": summary_statuses,
            "compact_groups": [_serialize_compact_group(g) for g in review.compact_groups],
            "raw_request": review.raw_body,
            "cache_frontier": cache_warning["frontier"],
            "cache_risks": cache_warning["risks"],
            "preview": review.preview,
        }

    @app.post("/_api/hitl/{request_id}/preview")
    async def hitl_preview(request_id: str, body: dict):
        if not config.hitl.enabled:
            return JSONResponse(
                {"error": "HITL is not enabled. Set hitl.enabled=true.", "code": "hitl_disabled"},
                403,
            )

        review = coordinator.get_review(request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        if review.raw_body is None:
            return JSONResponse(
                {
                    "error": "raw request not available for this pending request",
                    "code": "no_raw_request",
                },
                404,
            )

        from ctxpress.observe.tokens import build_counter
        from ctxpress.recipe.apply import RecipeApplyError, apply_recipe, validate_operations
        from ctxpress.recipe.materializer import materialize_recipe_payload
        from ctxpress.recipe.model import Level, Recipe, RecipeMetadata

        known_atoms = {a.atom_id for a in review.atoms}
        proposed_levels, error = _hitl_parse_level_overrides(
            body, known_atoms, review.proposed_recipe.block_levels
        )
        if error is not None:
            return error

        operations = body.get("operations", [])
        error = _hitl_unknown_operation_response(operations, known_atoms)
        if error is not None:
            return error

        pinned_set, error = _hitl_parse_atom_set(body, ("pinned_atoms",), known_atoms, "pinned")
        if error is not None:
            return error
        omitted_set, error = _hitl_parse_atom_set(
            body, ("omitted_atoms", "omitted_atom_ids"), known_atoms, "omitted"
        )
        if error is not None:
            return error
        error = _hitl_validate_omit(review.raw_body, review.format, review.atoms, omitted_set)
        if error is not None:
            return error

        try:
            effective = validate_operations(operations, proposed_levels)
            for aid in pinned_set:
                effective[aid] = Level.L3_FULL
            counter = build_counter(config.token_counter.type)
            summaries = _pending_summary_map(app, review, config)
            if omitted_set:
                recipe = Recipe(
                    recipe_id=f"recipe:hitl_preview:{request_id}",
                    request_id=request_id,
                    conversation_id=review.conversation_id,
                    session_id=review.session_id,
                    base_request_id=request_id,
                    block_levels=effective,
                    metadata=RecipeMetadata(
                        source="dry_run",
                        proposed_at=time.time(),
                        finalized_at=None,
                        estimated_tokens_in=sum(a.tokens for a in review.atoms),
                        estimated_tokens_saved=0,
                        apply_status="not_applied",
                    ),
                    pinned_atoms=pinned_set,
                    omitted_atoms=omitted_set,
                )
                materialized = materialize_recipe_payload(
                    review.raw_body,
                    review.format,
                    review.atoms,
                    recipe,
                    counter,
                    summaries,
                    omitted_atom_ids=omitted_set,
                )
                if materialized.validation.get("status") != "ok":
                    return _materializer_error_response(materialized.validation)
                return {
                    "request_id": request_id,
                    "status": "ok",
                    "original_tokens": materialized.diff_summary["original_tokens"],
                    "rewritten_tokens": materialized.diff_summary["materialized_tokens"],
                    "estimated_tokens_saved": materialized.diff_summary["estimated_tokens_saved"],
                    "changed_atoms": [str(aid) for aid in materialized.changed_blocks],
                    "omitted_atoms": [str(aid) for aid in sorted(omitted_set)],
                    "validation": materialized.validation,
                    "rewritten_request": materialized.payload,
                }
            result = apply_recipe(
                review.raw_body,
                review.format,
                review.atoms,
                effective,
                pinned_set,
                counter,
                summaries,
            )
        except RecipeApplyError as e:
            return JSONResponse({"error": e.message, "code": e.code}, 400)

        return {
            "request_id": request_id,
            "original_tokens": result.original_tokens,
            "rewritten_tokens": result.rewritten_tokens,
            "estimated_tokens_saved": result.estimated_tokens_saved,
            "changed_atoms": [str(aid) for aid in result.changed_atoms],
            "per_atom_diff": [
                {
                    "atom_id": str(d.atom_id),
                    "level": d.level.name,
                    "original_tokens": d.original_tokens,
                    "rewritten_tokens": d.rewritten_tokens,
                    "changed": d.changed,
                }
                for d in result.per_atom_diff
            ],
            "content_diffs": _build_content_diffs(
                review.raw_body, result.rewritten, review.atoms, result.per_atom_diff
            ),
            "rewritten_request": result.rewritten,
        }

    @app.post("/_api/hitl/{request_id}/release")
    async def hitl_release(request_id: str, body: dict) -> JSONResponse:
        if not config.hitl.enabled:
            return JSONResponse(
                {"error": "HITL is not enabled. Set hitl.enabled=true.", "code": "hitl_disabled"},
                403,
            )

        review = coordinator.get_review(request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)

        from ctxpress.recipe.apply import RecipeApplyError, validate_operations
        from ctxpress.recipe.model import Level, Recipe, RecipeMetadata

        known_atoms = {a.atom_id for a in review.atoms}
        proposed_levels, error = _hitl_parse_level_overrides(
            body, known_atoms, review.proposed_recipe.block_levels
        )
        if error is not None:
            return error

        pinned_set, error = _hitl_parse_atom_set(body, ("pinned_atoms",), known_atoms, "pinned")
        if error is not None:
            return error
        omitted_set, error = _hitl_parse_atom_set(
            body, ("omitted_atoms", "omitted_atom_ids"), known_atoms, "omitted"
        )
        if error is not None:
            return error
        error = _hitl_validate_omit(review.raw_body, review.format, review.atoms, omitted_set)
        if error is not None:
            return error

        operations = body.get("operations", [])
        error = _hitl_unknown_operation_response(operations, known_atoms)
        if error is not None:
            return error
        try:
            effective = validate_operations(operations, proposed_levels)
        except RecipeApplyError as e:
            return JSONResponse({"error": e.message, "code": e.code}, 400)

        for aid in pinned_set:
            effective[aid] = Level.L3_FULL

        summaries = _pending_summary_map(app, review, config)
        for aid, lev in effective.items():
            if lev == Level.L2_SUMMARY and aid not in summaries:
                return JSONResponse(
                    {"error": f"L2 summary missing for atom {aid}", "code": "missing_summary"},
                    400,
                )

        atom_map = {a.atom_id: a for a in review.atoms}
        for aid, lev in effective.items():
            atom = atom_map.get(aid)
            if aid in omitted_set:
                continue
            if atom and atom.protected and lev != Level.L3_FULL:
                return JSONResponse(
                    {
                        "error": f"atom {aid} ({atom.kind}) is protected and cannot be downgraded",
                        "code": "protected_atom",
                    },
                    400,
                )

        preview = review.preview
        est_in = (
            preview["total_original_tokens"]
            if preview and "total_original_tokens" in preview
            else sum(a.tokens for a in review.atoms)
        )
        est_saved = (
            preview["estimated_tokens_saved"]
            if preview and "estimated_tokens_saved" in preview
            else 0
        )

        levels_str = "".join(f"{k}:{v.name}" for k, v in sorted(effective.items()))
        levels_str += "".join(f"|pin:{aid}" for aid in sorted(pinned_set))
        levels_str += "".join(f"|omit:{aid}" for aid in sorted(omitted_set))
        levels_hash = hashlib.sha256(levels_str.encode()).hexdigest()[:12]
        recipe_id = f"recipe:hitl_user:{request_id}:{levels_hash}"

        recipe = Recipe(
            recipe_id=recipe_id,
            request_id=request_id,
            conversation_id=review.conversation_id,
            session_id=review.session_id,
            base_request_id=request_id,
            block_levels=effective,
            metadata=RecipeMetadata(
                source="hitl_user",
                proposed_at=review.proposed_recipe.metadata.proposed_at,
                finalized_at=time.time(),
                estimated_tokens_in=est_in,
                estimated_tokens_saved=est_saved,
                apply_status="not_applied",
            ),
            pinned_atoms=pinned_set,
            omitted_atoms=omitted_set,
            operations=[],
        )

        ok = coordinator.release(request_id, recipe)
        if not ok:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        return JSONResponse(
            {"status": "released", "request_id": request_id, "recipe_id": recipe_id}, 200
        )

    @app.post("/_api/hitl/{request_id}/use-auto")
    async def hitl_use_auto(request_id: str) -> JSONResponse:
        if not config.hitl.enabled:
            return JSONResponse(
                {"error": "HITL is not enabled. Set hitl.enabled=true.", "code": "hitl_disabled"},
                403,
            )

        review = coordinator.get_review(request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)

        ok = coordinator.release(request_id, review.proposed_recipe)
        if not ok:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        return JSONResponse(
            {
                "status": "released",
                "request_id": request_id,
                "recipe_id": review.proposed_recipe.recipe_id,
                "action": "use_auto",
            },
            200,
        )

    @app.post("/_api/hitl/{request_id}/cancel")
    async def hitl_cancel(request_id: str) -> JSONResponse:
        if not config.hitl.enabled:
            return JSONResponse(
                {"error": "HITL is not enabled. Set hitl.enabled=true.", "code": "hitl_disabled"},
                403,
            )

        review = coordinator.get_review(request_id)
        if review is None:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)

        ok = coordinator.cancel(request_id, review.proposed_recipe)
        if not ok:
            return JSONResponse({"error": "request not pending", "code": "not_pending"}, 404)
        return JSONResponse(
            {
                "status": "cancelled",
                "request_id": request_id,
                "recipe_id": review.proposed_recipe.recipe_id,
                "action": "fallback_transparent",
            },
            200,
        )


def mount_ui(app) -> None:
    static_dir = Path(__file__).parent / "static" / "dist"
    if static_dir.is_dir() and any(static_dir.iterdir()):
        from fastapi.staticfiles import StaticFiles

        app.mount("/_ui", StaticFiles(directory=str(static_dir), html=True), name="ui")
    else:

        @app.get("/_ui/{path:path}")
        async def ui_placeholder(path: str = ""):
            return JSONResponse(
                {"status": "unavailable", "message": "Web UI not built yet (Phase 1.5 M3)"},
                503,
            )

        @app.get("/_ui")
        async def ui_root():
            return JSONResponse(
                {"status": "unavailable", "message": "Web UI not built yet (Phase 1.5 M3)"},
                503,
            )


def register_root_redirect(app) -> None:
    from fastapi.responses import RedirectResponse

    @app.get("/")
    async def root_redirect():
        return RedirectResponse(url="/_ui/")


def _find_turn(store, turn_id: str):
    for sess in store.list_sessions():
        for turn in sess.turns:
            if turn.request_id == turn_id:
                return turn, sess.session_id
    return None


def _latest_turn(store):
    best = None
    for sess in store.list_sessions():
        if not sess.turns:
            continue
        turn = sess.turns[-1]
        if best is None or turn.timestamp > best[0].timestamp:
            best = (turn, sess.session_id)
    return best


def _pending_entries(app) -> list[dict]:
    coordinator = getattr(app.state, "coordinator", None)
    if coordinator is None or not hasattr(coordinator, "snapshot_with_elapsed"):
        return []
    return list(coordinator.snapshot_with_elapsed())


class _TuiSnapshotBuildContext:
    def __init__(self, store) -> None:
        self.store = store
        self.raw_by_turn_id: dict[str, dict | None] = {}
        self.raw_request_reads = 0
        self.raw_request_cache_hits = 0

    def raw_request(self, turn_id: str) -> dict | None:
        key = str(turn_id or "")
        if not key:
            return None
        if key in self.raw_by_turn_id:
            self.raw_request_cache_hits += 1
            return self.raw_by_turn_id[key]
        raw = _get_raw_request(self.store, key)
        self.raw_by_turn_id[key] = raw
        self.raw_request_reads += 1
        return raw


def _tui_conversation_rows(
    store,
    flat_rows: list[dict],
    *,
    build_context: _TuiSnapshotBuildContext | None = None,
) -> list[dict]:
    context = build_context or _TuiSnapshotBuildContext(store)
    conversations = []
    for conv in _derive_conversations(store, build_context=context):
        lineage_edges = list(conv.get("lineage_edges") or [])
        conversations.append(
            {
                "conversation_id": conv["conversation_id"],
                "primary_session_id": conv["primary_session_id"],
                "main_session_id": conv["main_session_id"],
                "session_ids": list(conv["session_ids"]),
                "state": _conversation_state_from_meta(conv),
                "request_kind": "auxiliary" if conv["is_auxiliary_only"] else "main",
                "model": conv["model"],
                "tokens": int(conv.get("tokens") or 0),
                "cache_read_ratio": float(conv.get("cache_read_ratio") or 0.0),
                "total_turns": conv["total_turns"],
                "lineage_edge_count": len(lineage_edges),
                "selected_turn_id": _default_turn_id_for_conversation_meta(conv),
                "summary": _conversation_summary_from_meta(conv),
                "started_at": conv.get("first_seen") or 0,
                "last_seen": conv.get("last_seen") or 0,
                "selected": False,
                "sessions": list(conv["sessions"]),
                "_lineage_edges": lineage_edges,
            }
        )
    by_id = {conv["conversation_id"]: conv for conv in conversations}
    for row in flat_rows:
        if row.get("state") != "hitl_pending":
            continue
        conv_id = str(row.get("conversation_id") or f"pending:{row.get('request_id')}")
        turn_row = dict(row)
        turn_row.setdefault("turn_id", turn_row.get("request_id"))
        turn_row.setdefault("turn_index", 0)
        turn_row.setdefault("timestamp", 0)
        turn_row.setdefault("started_at", turn_row.get("timestamp") or 0)
        if conv_id not in by_id:
            conv = {
                "conversation_id": conv_id,
                "primary_session_id": row.get("session_id") or "",
                "main_session_id": row.get("session_id") or "",
                "session_ids": [row.get("session_id") or ""],
                "state": "hitl_pending",
                "request_kind": "pending",
                "model": row.get("model") or "",
                "tokens": int(row.get("tokens") or 0),
                "cache_read_ratio": float(row.get("cache_read_ratio") or 0.0),
                "total_turns": 1,
                "selected_turn_id": row.get("request_id"),
                "summary": row.get("summary") or row.get("request_id") or "",
                "started_at": turn_row.get("started_at") or turn_row.get("timestamp") or 0,
                "last_seen": turn_row.get("timestamp") or turn_row.get("started_at") or 0,
                "selected": False,
                "sessions": [
                    {
                        "session_id": row.get("session_id") or "",
                        "request_kind": "pending",
                        "turn_count": 1,
                        "first_seen": turn_row.get("started_at") or 0,
                        "last_seen": turn_row.get("timestamp") or turn_row.get("started_at") or 0,
                        "last_turn": {"request_id": row.get("request_id")},
                    }
                ],
                "_pending_turns": [turn_row],
            }
            conversations.insert(0, conv)
            by_id[conv_id] = conv
            continue
        conv = by_id[conv_id]
        pending_turns = conv.setdefault("_pending_turns", [])
        if not any(t.get("request_id") == row.get("request_id") for t in pending_turns):
            pending_turns.insert(0, turn_row)
            conv["total_turns"] += 1
            conv["tokens"] += int(row.get("tokens") or 0)
        conv["state"] = "hitl_pending"
        conv["selected_turn_id"] = row.get("request_id")
        conv["last_seen"] = max(
            float(conv.get("last_seen") or 0),
            float(row.get("timestamp") or row.get("started_at") or 0),
        )
    conversations.sort(
        key=lambda c: (c.get("state") == "hitl_pending", _conversation_sort_value(c)),
        reverse=True,
    )
    return conversations


def _tui_conversations(store, flat_rows: list[dict]) -> list[dict]:
    context = _TuiSnapshotBuildContext(store)
    conversations = _tui_conversation_rows(store, flat_rows, build_context=context)
    for conv in conversations:
        turns, turn_tree, lineage_edges = _tui_selected_conversation_details(
            store,
            conversations,
            conv["conversation_id"],
            build_context=context,
        )
        conv["turns"] = turns
        conv["turn_tree"] = turn_tree
        conv["lineage_edges"] = lineage_edges
    return conversations


def _tui_selected_conversation_details(
    store,
    conversations: list[dict],
    conversation_id: str | None,
    *,
    build_context: _TuiSnapshotBuildContext | None = None,
) -> tuple[list[dict], list[dict], list[dict]]:
    if not conversation_id:
        return [], [], []
    context = build_context or _TuiSnapshotBuildContext(store)
    for conv in conversations:
        if conv["conversation_id"] != conversation_id:
            continue
        pending_turns = [dict(row) for row in list(conv.get("_pending_turns") or [])]
        sessions = list(conv.get("sessions") or [])
        turns = _tui_turn_rows_for_sessions(store, sessions, build_context=context)
        if pending_turns:
            known = {str(turn.get("request_id") or "") for turn in turns}
            turns = [row for row in pending_turns if row.get("request_id") not in known] + turns
        lineage_edges = list(conv.get("_lineage_edges") or conv.get("lineage_edges") or [])
        if not lineage_edges:
            lineage_edges = _lineage_edges_for_conversation(conversations, conversation_id)
        return turns, _tui_turn_tree(turns, lineage_edges), lineage_edges
    return [], [], []


def _lineage_edges_for_conversation(conversations: list[dict], conversation_id: str) -> list[dict]:
    for conv in conversations:
        if conv.get("conversation_id") == conversation_id:
            return list(conv.get("_lineage_edges") or conv.get("lineage_edges") or [])
    return []


def _tui_turn_rows_for_sessions(
    store,
    sessions: list[dict],
    *,
    build_context: _TuiSnapshotBuildContext | None = None,
) -> list[dict]:
    context = build_context or _TuiSnapshotBuildContext(store)
    kind_by_session = {s["session_id"]: s.get("request_kind", "unknown") for s in sessions}
    rows = []
    for session_meta in sessions:
        session_id = session_meta["session_id"]
        sess = store.get_session(session_id)
        if sess is None:
            continue
        user_turn_ordinal = 0
        previous_user_turn_key = ""
        previous_user_turn_message_count = 0
        for idx, turn in enumerate(sess.turns):
            raw = context.raw_request(turn.request_id)
            row = _tui_turn_row(
                sess,
                turn,
                idx,
                kind_by_session.get(session_id, "unknown"),
                raw,
            )
            user_turn_key = str(row.get("user_turn_key") or "")
            if user_turn_key:
                message_count = int(row.get("user_turn_message_count") or 0)
                if user_turn_key != previous_user_turn_key or (
                    message_count > 0
                    and previous_user_turn_message_count > 0
                    and message_count <= previous_user_turn_message_count
                ):
                    user_turn_ordinal += 1
                previous_user_turn_key = user_turn_key
                previous_user_turn_message_count = message_count
                row["user_turn_ordinal"] = user_turn_ordinal
                row["user_turn_group_id"] = f"{session_id}:{user_turn_ordinal}:{user_turn_key}"
            else:
                previous_user_turn_key = ""
                previous_user_turn_message_count = 0
            rows.append(row)
    rows.sort(key=lambda r: float(r.get("timestamp") or 0), reverse=True)
    return rows


def _tui_turn_row(sess, turn, turn_index: int, request_kind: str, raw: dict | None) -> dict:
    row = {
        "turn_id": turn.request_id,
        "turn_index": turn_index,
        "request_id": turn.request_id,
        "session_id": sess.session_id,
        "conversation_id": None,
        "request_kind": request_kind,
        "client": "proxy",
        "state": "completed",
        "model": turn.model,
        "tokens": turn.analysis.total_tokens,
        "cache_read_ratio": turn.usage.cache_hit_ratio if turn.usage else 0.0,
        "plan_state": "none",
        "summary": _turn_summary(turn),
        "timestamp": turn.timestamp,
        "started_at": turn.timestamp,
        "selected": False,
    }
    row.update(_tui_user_turn_meta(sess.format, raw))
    return row


def _tui_user_turn_meta(fmt_name: str, raw: dict | None) -> dict:
    if not isinstance(raw, dict):
        return {}
    from ctxpress.observe.tokens import message_to_text
    from ctxpress.proxy.formats.detector import get_format

    fmt = get_format(fmt_name)
    raw_msgs = fmt.extract_messages(raw) if fmt else raw.get("messages", [])
    if not isinstance(raw_msgs, list):
        return {}
    sys_role = fmt.system_message_role() if fmt else None
    current: tuple[int, str] | None = None
    for raw_index, msg in enumerate(raw_msgs):
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "")
        if sys_role and role == sys_role:
            continue
        if role != "user" or _is_tool_result_only_user_message(msg):
            continue
        text, _kinds = message_to_text(msg)
        text = text.strip()
        if not text or text.startswith("<system-reminder>"):
            continue
        current = (raw_index, text)
    if current is None:
        return {}
    raw_index, text = current
    digest = hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:16]
    return {
        "user_turn_key": f"{raw_index}:{digest}",
        "user_turn_index": raw_index,
        "user_turn_message_count": len(raw_msgs),
        "user_turn_summary": text,
    }


def _is_tool_result_only_user_message(msg: dict) -> bool:
    content = msg.get("content")
    if not isinstance(content, list) or not content:
        return False
    return all(isinstance(block, dict) and block.get("type") == "tool_result" for block in content)


def _tui_turn_tree(turns: list[dict], lineage_edges: list[dict]) -> list[dict]:
    tree = _tui_lineage_turn_tree(turns, lineage_edges)
    return _tui_group_model_calls_by_user_turn(tree)


def _tui_lineage_turn_tree(turns: list[dict], lineage_edges: list[dict]) -> list[dict]:
    if not lineage_edges:
        return [dict(turn) for turn in turns]
    rows_by_id = {str(turn.get("request_id")): dict(turn) for turn in turns}
    child_sessions = {
        str(session_id)
        for edge in lineage_edges
        for session_id in list(edge.get("child_session_ids") or [])
    }
    attached_children: set[str] = set()
    for edge in lineage_edges:
        parent_id = str(edge.get("parent_request_id") or "")
        parent = rows_by_id.get(parent_id)
        if parent is None:
            continue
        child_ids = set(str(session_id) for session_id in list(edge.get("child_session_ids") or []))
        children = []
        for turn in turns:
            child_request_id = str(turn.get("request_id") or "")
            if str(turn.get("session_id") or "") not in child_ids or child_request_id == parent_id:
                continue
            children.append(rows_by_id.get(child_request_id, dict(turn)))
        if not children:
            continue
        for child in children:
            child["lineage_role"] = "child"
            child["lineage_parent_request_id"] = parent_id
            child["lineage_label"] = edge.get("label") or "task"
            child["lineage_prompt_preview"] = edge.get("prompt_preview") or ""
            attached_children.add(str(child.get("request_id") or ""))
        parent["lineage_role"] = "parent"
        parent["lineage_label"] = edge.get("label") or "task"
        parent["lineage_prompt_preview"] = edge.get("prompt_preview") or ""
        parent.setdefault("children", []).extend(children)
        rows_by_id[parent_id] = parent
    tree = []
    for turn in turns:
        request_id = str(turn.get("request_id") or "")
        session_id = str(turn.get("session_id") or "")
        if request_id in attached_children or session_id in child_sessions:
            continue
        tree.append(rows_by_id.get(request_id, dict(turn)))
    return tree


def _tui_group_model_calls_by_user_turn(nodes: list[dict]) -> list[dict]:
    prepared = []
    for node in nodes:
        row = dict(node)
        children = [dict(child) for child in list(row.get("children") or [])]
        if children:
            row["children"] = _tui_group_model_calls_by_user_turn(children)
        prepared.append(row)

    group_counts: dict[str, int] = {}
    group_rows: dict[str, list[dict]] = {}
    for row in prepared:
        key = _tui_user_turn_group_key(row)
        if not key:
            continue
        group_counts[key] = group_counts.get(key, 0) + 1
        group_rows.setdefault(key, []).append(row)

    result: list[dict] = []
    emitted: set[str] = set()
    for row in prepared:
        key = _tui_user_turn_group_key(row)
        if not key or group_counts.get(key, 0) <= 1:
            result.append(row)
            continue
        if key in emitted:
            continue
        result.append(_tui_user_turn_group_node(key, group_rows[key]))
        emitted.add(key)
    return result


def _tui_user_turn_group_key(row: dict) -> str:
    if row.get("turn_node_type") == "user_turn":
        return ""
    return str(row.get("user_turn_group_id") or "")


def _tui_user_turn_group_node(group_key: str, rows: list[dict]) -> dict:
    chronological = sorted(
        (dict(row) for row in rows),
        key=lambda row: (float(row.get("timestamp") or 0), int(row.get("turn_index") or 0)),
    )
    latest = max(
        chronological,
        key=lambda row: (float(row.get("timestamp") or 0), int(row.get("turn_index") or 0)),
    )
    first = chronological[0]
    node_id = f"user_turn:{group_key}"
    children = []
    for index, row in enumerate(chronological, start=1):
        child = dict(row)
        child["turn_node_type"] = "model_call"
        child["model_call_index"] = index
        child["model_call_count"] = len(chronological)
        child["parent_user_turn_node_id"] = node_id
        children.append(child)

    node = dict(latest)
    node.update(
        {
            "node_id": node_id,
            "turn_id": node_id,
            "turn_node_type": "user_turn",
            "summary": str(first.get("user_turn_summary") or latest.get("summary") or ""),
            "tokens": sum(int(row.get("tokens") or 0) for row in chronological),
            "cache_read_ratio": _average_cache_ratio(chronological),
            "started_at": min(
                float(row.get("started_at") or row.get("timestamp") or 0) for row in chronological
            ),
            "timestamp": max(float(row.get("timestamp") or 0) for row in chronological),
            "model_call_count": len(chronological),
            "children": children,
        }
    )
    if all(row.get("lineage_role") == "child" for row in chronological):
        node["lineage_role"] = "child"
        for field in ("lineage_parent_request_id", "lineage_label", "lineage_prompt_preview"):
            if first.get(field):
                node[field] = first.get(field)
    return node


def _default_turn_id_for_conversation(conv: dict, turns: list[dict]) -> str | None:
    if not turns:
        return None
    for session_id in (conv.get("main_session_id"), conv.get("primary_session_id")):
        if not session_id:
            continue
        for turn in turns:
            if turn.get("session_id") == session_id:
                return str(turn.get("request_id"))
    return str(turns[0].get("request_id"))


def _default_turn_id_for_conversation_meta(conv: dict) -> str | None:
    for session_id in (conv.get("main_session_id"), conv.get("primary_session_id")):
        if not session_id:
            continue
        for session in list(conv.get("sessions") or []):
            if session.get("session_id") != session_id:
                continue
            last_turn = session.get("last_turn") or {}
            request_id = last_turn.get("request_id")
            if request_id:
                return str(request_id)
    last_turn = conv.get("last_turn") or {}
    if last_turn.get("request_id"):
        return str(last_turn.get("request_id"))
    for session in list(conv.get("sessions") or []):
        last_turn = session.get("last_turn") or {}
        if last_turn.get("request_id"):
            return str(last_turn.get("request_id"))
    return None


def _turns_for_tui_conversation(
    conversations: list[dict], conversation_id: str | None
) -> list[dict]:
    for conv in conversations:
        if conv["conversation_id"] == conversation_id:
            return conv["turns"]
    return []


def _turn_tree_for_tui_conversation(
    conversations: list[dict], conversation_id: str | None
) -> list[dict]:
    for conv in conversations:
        if conv["conversation_id"] == conversation_id:
            return conv.get("turn_tree") or conv["turns"]
    return []


def _conversation_id_for_turn(
    conversations: list[dict],
    turn_id: str,
    flat_rows: list[dict] | None = None,
) -> str | None:
    for conv in conversations:
        if any(t.get("request_id") == turn_id for t in conv.get("turns", [])):
            return str(conv["conversation_id"])
    if flat_rows:
        session_id = ""
        direct_conversation_id = ""
        for row in flat_rows:
            if row.get("request_id") != turn_id:
                continue
            session_id = str(row.get("session_id") or "")
            direct_conversation_id = str(row.get("conversation_id") or "")
            break
        if direct_conversation_id:
            return direct_conversation_id
        if session_id:
            for conv in conversations:
                if session_id in set(str(sid) for sid in list(conv.get("session_ids") or [])):
                    return str(conv["conversation_id"])
    return None


def _conversation_state(turns: list[dict]) -> str:
    if any(t.get("state") == "hitl_pending" for t in turns):
        return "hitl_pending"
    if any(t.get("state") == "upstream_error" for t in turns):
        return "upstream_error"
    return "completed" if turns else "empty"


def _conversation_state_from_meta(conv: dict) -> str:
    if any(bool(session.get("has_error")) for session in list(conv.get("sessions") or [])):
        return "upstream_error"
    return "completed" if int(conv.get("total_turns") or 0) > 0 else "empty"


def _average_cache_ratio(turns: list[dict]) -> float:
    if not turns:
        return 0.0
    return sum(float(t.get("cache_read_ratio") or 0.0) for t in turns) / len(turns)


def _conversation_sort_value(conv: dict) -> float:
    turns = conv.get("turns") or []
    if turns:
        return max(float(t.get("timestamp") or 0.0) for t in turns)
    return float(conv.get("last_seen") or 0.0)


def _conversation_started_at(turns: list[dict]) -> float:
    timestamps = [float(t.get("started_at") or t.get("timestamp") or 0.0) for t in turns]
    timestamps = [value for value in timestamps if value > 0]
    return min(timestamps) if timestamps else 0.0


def _conversation_summary(conv: dict, turns: list[dict]) -> str:
    if turns:
        return str(turns[0].get("summary") or turns[0].get("request_id") or conv["conversation_id"])
    last_turn = conv.get("last_turn") or {}
    return str(last_turn.get("request_id") or conv["conversation_id"])


def _conversation_summary_from_meta(conv: dict) -> str:
    for session in list(conv.get("sessions") or []):
        first_turn = session.get("first_turn") or {}
        summary = first_turn.get("summary")
        if summary:
            return str(summary)
    last_turn = conv.get("last_turn") or {}
    return str(last_turn.get("summary") or last_turn.get("request_id") or conv["conversation_id"])


def _pending_tui_request_row(app, entry: dict) -> dict:
    request_id = str(entry.get("request_id") or "")
    review = _pending_review(app, request_id) if request_id else None
    preview = getattr(review, "preview", None) or {}
    atoms = list(getattr(review, "atoms", []) or [])
    tokens = preview.get("total_original_tokens")
    if tokens is None:
        tokens = sum(getattr(atom, "tokens", 0) for atom in atoms)
    summary = _pending_tui_summary(review, entry)
    return {
        "request_id": request_id,
        "session_id": entry.get("session_id") or getattr(review, "session_id", ""),
        "conversation_id": entry.get("conversation_id") or getattr(review, "conversation_id", None),
        "client": "proxy",
        "state": "hitl_pending",
        "model": getattr(review, "model", ""),
        "tokens": tokens or 0,
        "cache_read_ratio": 0.0,
        "plan_state": "draft",
        "summary": summary,
        "timestamp": entry.get("held_at") or 0,
        "started_at": entry.get("held_at") or 0,
        "selected": False,
    }


def _pending_tui_summary(review, entry: dict) -> str:
    if review is None:
        request_id = str(entry.get("request_id") or "pending")
        return f"HITL pending {request_id}"
    atoms = list(getattr(review, "atoms", []) or [])
    for atom in reversed(atoms):
        preview = getattr(atom, "summary_l1", "")
        if preview:
            return preview
    return f"HITL pending {review.request_id}"


def _pending_review(app, request_id: str):
    coordinator = getattr(app.state, "coordinator", None)
    if coordinator is None or not hasattr(coordinator, "get_review"):
        return None
    return coordinator.get_review(request_id)


def _feedback_store_has(store, *methods: str) -> bool:
    return store is not None and all(hasattr(store, method) for method in methods)


def _as_artifact_dict(value) -> dict:
    if hasattr(value, "as_dict"):
        return value.as_dict()
    return dict(value) if isinstance(value, dict) else {}


def as_dict_or_empty(value) -> dict:
    return value if isinstance(value, dict) else {}


def _short_hash(*parts: object) -> str:
    return hashlib.sha256(
        json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]


def _record_feedback_event(
    store,
    *,
    event_type: str,
    request_id: str | None,
    session_id: str | None,
    conversation_id: str | None,
    target_type: str,
    target_id: str,
    target_content_hash: str | None,
    payload_before: dict,
    payload_after: dict,
    source: str = "tui",
):
    from ctxpress.feedback.model import FeedbackEvent

    event = FeedbackEvent(
        event_id="fb:" + uuid.uuid4().hex[:12],
        event_type=event_type,
        request_id=request_id,
        session_id=session_id,
        conversation_id=conversation_id,
        target_type=target_type,
        target_id=target_id,
        target_content_hash=target_content_hash,
        actor="human",
        source=source if source in {"tui", "web", "api"} else "tui",
        payload_before=payload_before,
        payload_after=payload_after,
        created_at=time.time(),
    )
    store.write_feedback_event(event)
    return event


def _confirm_semantic_candidate(store, candidate_id: str, body: dict):
    if not _feedback_store_has(
        store,
        "get_semantic_candidate",
        "write_semantic_candidate",
        "write_semantic_block",
        "write_feedback_event",
    ):
        return JSONResponse(
            {"error": "feedback store unavailable", "code": "feedback_store_unavailable"},
            503,
        )
    candidate = store.get_semantic_candidate(candidate_id)
    if candidate is None:
        return JSONResponse({"error": "semantic candidate not found", "code": "not_found"}, 404)
    stale = _validate_target_hash(body, getattr(candidate, "content_hash", None))
    if stale is not None:
        return stale
    if candidate.state == "rejected":
        return JSONResponse({"error": "candidate is rejected", "code": "invalid_state"}, 409)
    if candidate.state not in {"candidate", "confirmed"}:
        return JSONResponse({"error": "candidate is not confirmable", "code": "invalid_state"}, 409)

    import dataclasses

    from ctxpress.feedback.model import SemanticBlock

    strength = str(
        body.get("strength")
        or ("guideline" if candidate.kind in {"constraint", "decision"} else "note")
    )
    if strength not in {"note", "guideline", "requirement"}:
        return JSONResponse(
            {"error": "invalid semantic block strength", "code": "invalid_strength"}, 400
        )
    if strength == "requirement" and not bool(body.get("confirm_requirement")):
        return JSONResponse(
            {
                "error": "requirement strength needs explicit confirmation",
                "code": "requirement_confirmation_required",
            },
            400,
        )

    now = time.time()
    updated = dataclasses.replace(candidate, state="confirmed", updated_at=now)
    block_type = "recipe" if candidate.kind == "recipe_hint" else candidate.kind
    semantic = SemanticBlock(
        block_id="sem:" + candidate.candidate_id,
        block_type=block_type,
        semantic_id="semantic:" + candidate.candidate_id,
        candidate_id=candidate.candidate_id,
        text=candidate.text,
        trust_level="human_confirmed",
        strength=strength,
        status="active",
        resolved_atom_ids=tuple(candidate.resolved_atom_ids),
        content_hash=candidate.content_hash,
        source_refs=tuple(candidate.source_refs),
        created_at=now,
        updated_at=now,
        request_id=candidate.request_id,
        session_id=candidate.session_id,
        conversation_id=candidate.conversation_id,
    )
    store.write_semantic_candidate(updated)
    store.write_semantic_block(semantic)
    event = _record_feedback_event(
        store,
        event_type="confirm_candidate",
        request_id=candidate.request_id,
        session_id=candidate.session_id,
        conversation_id=candidate.conversation_id,
        target_type="candidate",
        target_id=candidate.candidate_id,
        target_content_hash=candidate.content_hash,
        payload_before=candidate.as_dict(),
        payload_after={"candidate": updated.as_dict(), "semantic_block": semantic.as_dict()},
        source=str(body.get("source") or "tui"),
    )
    return {
        "status": "confirmed",
        "candidate": updated.as_dict(),
        "semantic_block": semantic.as_dict(),
        "feedback_event_id": event.event_id,
    }


def _reject_semantic_candidate(store, candidate_id: str, body: dict):
    if not _feedback_store_has(
        store, "get_semantic_candidate", "write_semantic_candidate", "write_feedback_event"
    ):
        return JSONResponse(
            {"error": "feedback store unavailable", "code": "feedback_store_unavailable"},
            503,
        )
    candidate = store.get_semantic_candidate(candidate_id)
    if candidate is None:
        return JSONResponse({"error": "semantic candidate not found", "code": "not_found"}, 404)
    stale = _validate_target_hash(body, getattr(candidate, "content_hash", None))
    if stale is not None:
        return stale
    if candidate.state == "confirmed":
        return JSONResponse(
            {"error": "confirmed candidate cannot be rejected", "code": "invalid_state"}, 409
        )

    import dataclasses

    updated = dataclasses.replace(candidate, state="rejected", updated_at=time.time())
    store.write_semantic_candidate(updated)
    event = _record_feedback_event(
        store,
        event_type="reject_candidate",
        request_id=candidate.request_id,
        session_id=candidate.session_id,
        conversation_id=candidate.conversation_id,
        target_type="candidate",
        target_id=candidate.candidate_id,
        target_content_hash=candidate.content_hash,
        payload_before=candidate.as_dict(),
        payload_after=updated.as_dict(),
        source=str(body.get("source") or "tui"),
    )
    return {
        "status": "rejected",
        "candidate": updated.as_dict(),
        "feedback_event_id": event.event_id,
    }


def _validate_target_hash(body: dict, expected_hash: str | None):
    target_hash = body.get("target_content_hash")
    if not target_hash:
        return JSONResponse(
            {"error": "target_content_hash is required", "code": "missing_freshness_guard"},
            400,
        )
    if expected_hash and str(target_hash) != expected_hash:
        return JSONResponse({"error": "target content hash is stale", "code": "stale_target"}, 409)
    return None


def _recipe_compat_from_body(body: dict) -> dict:
    raw_compat = as_dict_or_empty(body.get("recipe_compat"))
    raw_levels = as_dict_or_empty(raw_compat.get("block_levels") or body.get("block_levels"))
    pinned = raw_compat.get("pinned_atoms", body.get("pinned_atoms", []))
    omitted = raw_compat.get(
        "omitted_atom_ids",
        raw_compat.get(
            "omitted_atoms", body.get("omitted_atom_ids", body.get("omitted_atoms", []))
        ),
    )
    operations = raw_compat.get("operations", body.get("operations", []))
    return {
        "block_levels": {str(key): str(value) for key, value in raw_levels.items()},
        "pinned_atoms": [str(item) for item in pinned] if isinstance(pinned, list) else [],
        "omitted_atom_ids": [str(item) for item in omitted] if isinstance(omitted, list) else [],
        "operations": operations if isinstance(operations, list) else [],
    }


def _recipe_compat_is_empty(recipe_compat: dict) -> bool:
    return (
        not recipe_compat.get("block_levels")
        and not recipe_compat.get("pinned_atoms")
        and not recipe_compat.get("omitted_atom_ids")
    )


def _recipe_compat_from_recipe(recipe) -> dict:
    return {
        "block_levels": {
            str(atom_id): getattr(level, "name", str(level))
            for atom_id, level in recipe.block_levels.items()
        },
        "pinned_atoms": [str(atom_id) for atom_id in sorted(recipe.pinned_atoms)],
        "omitted_atom_ids": [str(atom_id) for atom_id in sorted(recipe.omitted_atoms)],
        "operations": [],
    }


def _body_from_recipe_compat(recipe_compat: dict) -> dict:
    return {
        "block_levels": dict(as_dict_or_empty(recipe_compat.get("block_levels"))),
        "pinned_atoms": list(recipe_compat.get("pinned_atoms") or []),
        "omitted_atoms": list(recipe_compat.get("omitted_atom_ids") or []),
        "omitted_atom_ids": list(recipe_compat.get("omitted_atom_ids") or []),
        "operations": list(recipe_compat.get("operations") or []),
    }


def _build_hitl_recipe_from_body(
    request_id: str,
    body: dict,
    review,
    config: Config,
    app,
    *,
    source: str,
    apply_status: str,
):
    from ctxpress.recipe.apply import RecipeApplyError, validate_operations
    from ctxpress.recipe.model import Level, Recipe, RecipeMetadata

    known_atoms = {a.atom_id for a in review.atoms}
    proposed_levels, error = _hitl_parse_level_overrides(
        body, known_atoms, review.proposed_recipe.block_levels
    )
    if error is not None:
        return None, error
    operations = body.get("operations", [])
    error = _hitl_unknown_operation_response(operations, known_atoms)
    if error is not None:
        return None, error
    pinned_set, error = _hitl_parse_atom_set(body, ("pinned_atoms",), known_atoms, "pinned")
    if error is not None:
        return None, error
    omitted_set, error = _hitl_parse_atom_set(
        body, ("omitted_atoms", "omitted_atom_ids"), known_atoms, "omitted"
    )
    if error is not None:
        return None, error
    error = _hitl_validate_omit(review.raw_body, review.format, review.atoms, omitted_set)
    if error is not None:
        return None, error
    try:
        effective = validate_operations(operations, proposed_levels)
    except RecipeApplyError as exc:
        return None, JSONResponse({"error": exc.message, "code": exc.code}, 400)

    for aid in pinned_set:
        effective[aid] = Level.L3_FULL

    summaries = _pending_summary_map(app, review, config)
    for aid, level in effective.items():
        if level == Level.L2_SUMMARY and aid not in summaries:
            return None, JSONResponse(
                {"error": f"L2 summary missing for atom {aid}", "code": "missing_summary"},
                400,
            )

    atom_map = {a.atom_id: a for a in review.atoms}
    for aid, level in effective.items():
        atom = atom_map.get(aid)
        if aid in omitted_set:
            continue
        if atom and atom.protected and level != Level.L3_FULL:
            return None, JSONResponse(
                {
                    "error": f"atom {aid} ({atom.kind}) is protected and cannot be downgraded",
                    "code": "protected_atom",
                },
                400,
            )

    preview = review.preview or {}
    est_in = preview.get("total_original_tokens", sum(a.tokens for a in review.atoms))
    est_saved = preview.get("estimated_tokens_saved", 0)
    compat_key = {
        "levels": {str(aid): level.name for aid, level in effective.items()},
        "pinned": [str(aid) for aid in sorted(pinned_set)],
        "omitted": [str(aid) for aid in sorted(omitted_set)],
    }
    recipe_id = "recipe:hitl_stage:" + _short_hash(request_id, compat_key)
    return (
        Recipe(
            recipe_id=recipe_id,
            request_id=request_id,
            conversation_id=review.conversation_id,
            session_id=review.session_id,
            base_request_id=request_id,
            block_levels=effective,
            metadata=RecipeMetadata(
                source=source,
                proposed_at=review.proposed_recipe.metadata.proposed_at,
                finalized_at=time.time() if apply_status != "not_applied" else None,
                estimated_tokens_in=int(est_in or 0),
                estimated_tokens_saved=int(est_saved or 0),
                apply_status=apply_status,
            ),
            pinned_atoms=pinned_set,
            omitted_atoms=omitted_set,
            operations=[],
        ),
        None,
    )


def _cache_impact_for_recipe(review, recipe, config: Config, store):
    from ctxpress.feedback.model import CacheImpact
    from ctxpress.recipe.cache import analyze_cache_risk

    if review.raw_body is None:
        return CacheImpact(risk="unknown", confidence="unknown", requires_confirmation=True)
    report = analyze_cache_risk(
        review.raw_body,
        review.format,
        review.atoms,
        recipe.block_levels,
        review.model,
        _usage_history_for_session(store, review.session_id),
    )
    risks = list(getattr(report, "operations", []) or [])
    risk = "safe"
    if any(getattr(item, "risk", "") == "breaking" for item in risks):
        risk = "breaking"
    elif any(getattr(item, "risk", "") in {"unknown", "cache_risk_unknown"} for item in risks):
        risk = "unknown"
    costs = [
        getattr(item, "estimated_extra_cost_usd", None)
        for item in risks
        if getattr(item, "estimated_extra_cost_usd", None) is not None
    ]
    return CacheImpact(
        strategy=str(getattr(recipe, "mode", "") or "balanced"),
        risk=risk,
        frontier_position=getattr(getattr(report, "frontier", None), "frontier_position", None),
        invalidated_cached_tokens=sum(
            int(getattr(item, "invalidated_cached_tokens", 0) or 0) for item in risks
        ),
        estimated_extra_cost_usd=sum(costs) if costs else None,
        crossing_blocks=tuple(
            str(getattr(item, "atom_id", ""))
            for item in risks
            if getattr(item, "risk", "") == "breaking"
        ),
        requires_confirmation=risk == "breaking",
        confidence=str(getattr(getattr(report, "frontier", None), "confidence", None) or "unknown"),
    )


def _queue_tui_on_demand_summaries_once(app, review) -> None:
    summary_scheduler = getattr(app.state, "summary_scheduler", None)
    if summary_scheduler is None or not hasattr(summary_scheduler, "enqueue_on_demand"):
        return
    if getattr(review, "raw_body", None) is None:
        return
    request_id = str(getattr(review, "request_id", ""))
    if not request_id:
        return
    queued = getattr(app.state, "tui_on_demand_summary_requests", None)
    if queued is None:
        queued = set()
        app.state.tui_on_demand_summary_requests = queued
    if request_id in queued:
        return
    queued.add(request_id)
    summary_scheduler.enqueue_on_demand(
        review.raw_body,
        review.atoms,
        review.request_id,
        review.session_id,
    )


async def _ensure_tui_semantic_enrichment(app, review) -> None:
    semantic_enricher = getattr(app.state, "semantic_enricher", None)
    if semantic_enricher is None or not hasattr(semantic_enricher, "enrich_review"):
        return
    try:
        await semantic_enricher.enrich_review(review, allow_llm=False)
    except Exception:
        _log.warning("failed to enrich HITL context for %s", review.request_id, exc_info=True)


async def _ensure_hitl_memory_context(app, store, config: Config, review) -> bool:
    if config.hitl.memory_builder_enabled:
        return await _ensure_hitl_memory_browse_context(app, store, config, review)
    request_id = str(getattr(review, "request_id", "") or "")
    if not request_id or _hitl_memory_context(app, request_id) is not None:
        if request_id:
            _set_hitl_memory_index_state(
                app,
                request_id,
                {"state": "ready", "reason": "memory_context_ready"},
            )
        return True
    memory_retrieval = getattr(app.state, "memory_retrieval", None)
    visible_turn_ids = _hitl_sync_visible_memory_history(app, store, config, review)
    if not _hitl_memory_available(config, store, memory_retrieval, review):
        _set_hitl_memory_index_state(
            app,
            request_id,
            {
                "state": "unavailable",
                "reason": _hitl_memory_unavailable_reason(
                    config,
                    store,
                    memory_retrieval,
                    review,
                ),
                "visible_turn_ids": list(visible_turn_ids),
            },
        )
        return False
    completed_turns = _hitl_completed_memory_turn_count(store, review.session_id, request_id)
    if completed_turns < config.memory.run_after_turns:
        _set_hitl_memory_index_state(
            app,
            request_id,
            {
                "state": "indexing",
                "reason": "run_after_turns_not_met",
                "visible_turn_ids": list(visible_turn_ids),
                "completed_turns": completed_turns,
                "run_after_turns": config.memory.run_after_turns,
            },
        )
        return False
    if hasattr(store, "flush"):
        await asyncio.to_thread(store.flush)
    memory_scheduler = getattr(app.state, "memory_scheduler", None)
    if memory_scheduler is not None and hasattr(memory_scheduler, "wait_idle"):
        idle = await memory_scheduler.wait_idle(
            review.session_id,
            timeout_s=config.auto.memory_retrieval_timeout_s,
        )
        if not idle:
            _set_hitl_memory_index_state(
                app,
                request_id,
                {
                    "state": "indexing",
                    "reason": "memory_index_wait_timeout",
                    "visible_turn_ids": list(visible_turn_ids),
                },
            )
            return False
    index_status = _hitl_memory_index_status_for_visible_history(
        store=store,
        session_id=review.session_id,
        visible_turn_ids=visible_turn_ids,
    )
    _set_hitl_memory_index_state(app, request_id, _hitl_index_status_dict(index_status))
    if visible_turn_ids and index_status.state != "caught_up":
        return False
    if not visible_turn_ids and not _hitl_memory_minimum_index_ready(store, review.session_id):
        _set_hitl_memory_index_state(
            app,
            request_id,
            {"state": "indexing", "reason": "memory_minimum_index_missing"},
        )
        return False
    query_text = _hitl_current_user_query_text(review)
    if not query_text:
        return False
    try:
        candidate_set = await memory_retrieval.retrieve(
            request_id=request_id,
            session_id=review.session_id,
            query_text=query_text,
            conversation_id=review.conversation_id,
        )
    except Exception:
        _log.warning("HITL memory retrieval failed for %s", request_id, exc_info=True)
        _set_hitl_memory_index_state(
            app,
            request_id,
            {
                "state": "failed",
                "reason": "memory_retrieval_failed",
                "visible_turn_ids": list(visible_turn_ids),
            },
        )
        return False
    if not candidate_set.candidate_cards:
        return False

    from ctxpress.assembly.greedy import GreedyAssemblyPlanner, projected_cards_from_dicts
    from ctxpress.assembly.hitl_adapter import HitlAssemblyContext

    cards = projected_cards_from_dicts(candidate_set.candidate_cards)
    plan = GreedyAssemblyPlanner().plan_candidate_set(
        candidate_set,
        budget=_hitl_memory_assembly_budget(app, config, review),
        mode="hitl",
    )
    contexts = getattr(app.state, "hitl_memory_contexts", None)
    if contexts is None:
        contexts = {}
        app.state.hitl_memory_contexts = contexts
    contexts[request_id] = HitlAssemblyContext(
        candidate_set=candidate_set,
        base_plan=plan,
        cards=cards,
    )
    _set_hitl_memory_index_state(
        app,
        request_id,
        {
            **_hitl_index_status_dict(index_status),
            "state": "ready",
            "candidate_card_count": len(candidate_set.candidate_cards),
        },
    )
    return True


async def _ensure_hitl_memory_browse_context(app, store, config: Config, review) -> bool:
    request_id = str(getattr(review, "request_id", "") or "")
    if not request_id:
        return False
    existing = _hitl_memory_context(app, request_id)
    if existing is not None and getattr(existing, "source", "") == "browse":
        _set_hitl_memory_index_state(
            app,
            request_id,
            {
                "state": "ready",
                "reason": "memory_browse_context_ready",
                "loaded_card_count": len(getattr(existing, "cards", ()) or ()),
            },
        )
        return True

    visible_turn_ids = _hitl_sync_visible_memory_history(app, store, config, review)
    if not _hitl_memory_browse_available(config, store, review):
        _set_hitl_memory_index_state(
            app,
            request_id,
            {
                "state": "unavailable",
                "reason": _hitl_memory_browse_unavailable_reason(config, store, review),
                "visible_turn_ids": list(visible_turn_ids),
            },
        )
        return False

    if hasattr(store, "flush"):
        await asyncio.to_thread(store.flush)
    ready_events = _hitl_ready_memory_events(store, review.session_id)
    memory_scheduler = getattr(app.state, "memory_scheduler", None)
    if (
        not ready_events
        and memory_scheduler is not None
        and hasattr(memory_scheduler, "wait_idle")
    ):
        try:
            await memory_scheduler.wait_idle(
                review.session_id,
                timeout_s=config.auto.memory_retrieval_timeout_s,
            )
        except Exception:
            _log.warning("HITL memory browse wait failed for %s", request_id, exc_info=True)
        ready_events = _hitl_ready_memory_events(store, review.session_id)

    index_status = _hitl_memory_index_status_for_visible_history(
        store=store,
        session_id=review.session_id,
        visible_turn_ids=visible_turn_ids,
    )
    if not ready_events:
        state = _hitl_index_status_dict(index_status)
        if state.get("state") == "ready":
            state = {"state": "indexing", "reason": "memory_events_missing"}
        _set_hitl_memory_index_state(
            app,
            request_id,
            {**state, "visible_turn_ids": list(visible_turn_ids)},
        )
        return False

    from ctxpress.assembly.hitl_adapter import HitlAssemblyContext

    contexts = getattr(app.state, "hitl_memory_contexts", None)
    if contexts is None:
        contexts = {}
        app.state.hitl_memory_contexts = contexts
    cards = tuple(getattr(existing, "cards", ()) or ())
    budget = _hitl_memory_builder_assembly_budget(app, config, review)
    plan = _hitl_memory_browse_base_plan(request_id, cards, budget)
    contexts[request_id] = HitlAssemblyContext(
        candidate_set=_hitl_memory_browse_candidate_set(request_id, ready_events, cards),
        base_plan=plan,
        cards=cards,
        source="browse",
    )
    _set_hitl_memory_index_state(
        app,
        request_id,
        {
            "state": "ready",
            "reason": "memory_events_available",
            "event_count": len(ready_events),
            "loaded_card_count": len(cards),
            "visible_turn_ids": list(visible_turn_ids),
            "catch_up": _hitl_index_status_dict(index_status),
        },
    )
    return True


def _hitl_memory_context(app, request_id: str):
    contexts = getattr(app.state, "hitl_memory_contexts", None)
    if not isinstance(contexts, dict):
        return None
    return contexts.get(request_id)


def _hitl_memory_available(config: Config, store, memory_retrieval, review) -> bool:
    return bool(
        config.memory.enabled
        and config.auto.memory_retrieval_enabled
        and store is not None
        and memory_retrieval is not None
        and getattr(review, "raw_body", None) is not None
        and hasattr(store, "list_canonical_turns")
        and hasattr(store, "list_memory_events")
    )


def _hitl_memory_unavailable_reason(config: Config, store, memory_retrieval, review) -> str:
    if not config.memory.enabled:
        return "memory_disabled"
    if not config.auto.memory_retrieval_enabled:
        return "memory_retrieval_disabled"
    if store is None:
        return "store_missing"
    if memory_retrieval is None:
        return "memory_retrieval_service_missing"
    if getattr(review, "raw_body", None) is None:
        return "raw_body_missing"
    missing = [
        method
        for method in ("list_canonical_turns", "list_memory_events")
        if not hasattr(store, method)
    ]
    return "store_missing_" + "_".join(missing) if missing else "unknown"


def _hitl_memory_browse_available(config: Config, store, review) -> bool:
    return bool(
        config.memory.enabled
        and store is not None
        and getattr(review, "raw_body", None) is not None
        and all(
            hasattr(store, method)
            for method in (
                "get_canonical_turn",
                "list_memory_events",
                "list_memory_event_turn_ids",
                "get_memory_event",
                "get_event_summary",
                "get_raw_event_context_ref",
            )
        )
    )


def _hitl_memory_browse_unavailable_reason(config: Config, store, review) -> str:
    if not config.memory.enabled:
        return "memory_disabled"
    if store is None:
        return "store_missing"
    if getattr(review, "raw_body", None) is None:
        return "raw_body_missing"
    missing = [
        method
        for method in (
            "get_canonical_turn",
            "list_memory_events",
            "list_memory_event_turn_ids",
            "get_memory_event",
            "get_event_summary",
            "get_raw_event_context_ref",
        )
        if not hasattr(store, method)
    ]
    return "store_missing_" + "_".join(missing) if missing else "unknown"


def _hitl_sync_visible_memory_history(app, store, config: Config, review) -> tuple[str, ...]:
    request_id = str(getattr(review, "request_id", "") or "")
    session_id = str(getattr(review, "session_id", "") or "")
    if not config.memory.enabled or store is None or not request_id or not session_id:
        return ()
    try:
        from ctxpress.memory.history import sync_visible_history

        result = sync_visible_history(
            store,
            session_id=session_id,
            provider_format=str(getattr(review, "format", "") or "unknown"),
            raw_body=getattr(review, "raw_body", None),
            current_request_id=request_id,
            conversation_id=getattr(review, "conversation_id", None),
            timestamp=time.time(),
        )
    except Exception:
        _log.warning("HITL visible history sync failed for %s", request_id, exc_info=True)
        _set_hitl_memory_index_state(
            app,
            request_id,
            {"state": "failed", "reason": "history_sync_failed"},
        )
        return ()

    if result.written_turn_ids:
        memory_scheduler = getattr(app.state, "memory_scheduler", None)
        if memory_scheduler is not None and hasattr(memory_scheduler, "schedule_session"):
            try:
                memory_scheduler.schedule_session(session_id)
            except Exception:
                _log.warning(
                    "HITL memory build scheduling failed for %s",
                    request_id,
                    exc_info=True,
                )
    return result.visible_turn_ids


def _hitl_memory_index_status_for_visible_history(
    *,
    store,
    session_id: str,
    visible_turn_ids: tuple[str, ...],
):
    try:
        from ctxpress.memory.history import memory_index_status

        return memory_index_status(
            store,
            session_id=session_id,
            visible_turn_ids=visible_turn_ids,
        )
    except Exception:
        _log.warning(
            "HITL memory index status failed for session_id=%s",
            session_id,
            exc_info=True,
        )
        from ctxpress.memory.history import MemoryIndexStatus

        return MemoryIndexStatus(
            state="failed",
            visible_turn_ids=visible_turn_ids,
            reason="memory_index_status_failed",
        )


def _hitl_index_status_dict(status) -> dict[str, object]:
    data = status.as_dict()
    if data.get("state") == "caught_up":
        data["state"] = "ready"
    return data


def _set_hitl_memory_index_state(app, request_id: str, state: dict[str, object]) -> None:
    states = getattr(app.state, "hitl_memory_index_states", None)
    if states is None:
        states = {}
        app.state.hitl_memory_index_states = states
    states[request_id] = dict(state)


def _hitl_memory_index_state(app, request_id: str) -> dict[str, object] | None:
    states = getattr(app.state, "hitl_memory_index_states", None)
    if not isinstance(states, dict):
        return None
    state = states.get(request_id)
    return dict(state) if isinstance(state, dict) else None


def _hitl_completed_memory_turn_count(store, session_id: str, current_request_id: str) -> int:
    if store is None or not hasattr(store, "list_canonical_turns"):
        return 0
    return sum(
        1
        for turn in store.list_canonical_turns(session_id)
        if getattr(turn, "request_id", None) != current_request_id
        and bool(str(getattr(turn, "assistant_text", "") or "").strip())
    )


def _hitl_memory_minimum_index_ready(store, session_id: str) -> bool:
    if store is None or not hasattr(store, "list_memory_events"):
        return False
    events = [
        event
        for event in store.list_memory_events(session_id)
        if getattr(event, "lifecycle_state", "active") == "active"
    ]
    for event in events:
        if not getattr(event, "summary_id", None) or not getattr(event, "raw_context_ref_id", None):
            continue
        if hasattr(store, "get_event_summary") and store.get_event_summary(event.summary_id) is None:
            continue
        if (
            hasattr(store, "get_raw_event_context_ref")
            and store.get_raw_event_context_ref(event.raw_context_ref_id) is None
        ):
            continue
        return True
    return False


def _hitl_ready_memory_events(store, session_id: str) -> tuple[object, ...]:
    if store is None or not hasattr(store, "list_memory_events"):
        return ()
    events = [
        event
        for event in store.list_memory_events(session_id)
        if getattr(event, "lifecycle_state", "active") == "active"
    ]
    return tuple(event for event in events if _hitl_memory_event_index_state(store, event) == "ready")


def _hitl_memory_event_index_state(store, event) -> str:
    if getattr(event, "lifecycle_state", "active") != "active":
        return "unavailable"
    summary_id = getattr(event, "summary_id", None)
    raw_ref_id = getattr(event, "raw_context_ref_id", None)
    if not summary_id or not raw_ref_id:
        return "indexing"
    if hasattr(store, "get_event_summary") and store.get_event_summary(summary_id) is None:
        return "indexing"
    if hasattr(store, "get_raw_event_context_ref") and store.get_raw_event_context_ref(raw_ref_id) is None:
        return "indexing"
    boundary_anchor_id = getattr(event, "boundary_anchor_id", None)
    if getattr(event, "status", "open") == "closed" and not boundary_anchor_id:
        return "indexing"
    if not boundary_anchor_id:
        return "ready"
    if (
        boundary_anchor_id
        and hasattr(store, "get_boundary_anchor")
        and store.get_boundary_anchor(boundary_anchor_id) is None
    ):
        return "indexing"
    return "ready"


def _hitl_memory_browse_base_plan(request_id: str, cards: tuple, budget):
    from ctxpress.assembly.models import AssemblyItem, AssemblyPlan

    items = tuple(
        AssemblyItem(
            card_id=card.card_id,
            card_kind=card.card_kind,
            depth="omit",
            placement="omit",
            token_cost=0,
            reason="available for manual HITL selection",
            source_refs=card.source_refs,
            origin_event_id=card.origin_event_id,
        )
        for card in cards
    )
    return AssemblyPlan(
        plan_id=f"plan:hitl_browse:{request_id}",
        request_id=request_id,
        mode="hitl",
        items=items,
        budget=budget,
        materialization_policy={"source": "hitl_memory_browse"},
    )


def _hitl_memory_browse_candidate_set(request_id: str, events: tuple, cards: tuple):
    from ctxpress.retrieval.models import CandidateSet, RetrievedMemoryEvent

    retrieved_events = tuple(
        RetrievedMemoryEvent(
            event_id=str(getattr(event, "event_id", "")),
            rank=index,
            event_score=_hitl_browse_score(index, 0),
            score_boundary=0.0,
            score_summary=0.0,
        )
        for index, event in enumerate(events, start=1)
    )
    return CandidateSet(
        request_id=request_id,
        query_text_hash="hitl_browse",
        query_embedding_model="none",
        retrieved_events=retrieved_events,
        candidate_cards=tuple(card.as_dict() for card in cards),
        metadata={"source": "hitl_memory_browse"},
    )


def _hitl_browse_score(event_index: int, turn_index: int) -> float:
    return max(0.0, 1.0 - (event_index * 0.0001) - (turn_index * 0.000001))


def _hitl_current_user_query_text(review) -> str:
    from ctxpress.memory.canonical_turns import canonical_turn_from_request

    turn = canonical_turn_from_request(
        turn_id=review.request_id,
        session_id=review.session_id,
        turn_index=0,
        timestamp=time.time(),
        provider_format=review.format,
        raw_body=review.raw_body or {},
        request_id=review.request_id,
        conversation_id=review.conversation_id,
    )
    return turn.user_text.strip()


def _hitl_memory_assembly_budget(app, config: Config, review):
    from ctxpress.assembly.models import AssemblyBudget
    from ctxpress.proxy.formats import get_format

    analyzer = getattr(app.state, "analyzer", None)
    fmt = get_format(review.format)
    analysis = None
    if analyzer is not None and fmt is not None and isinstance(review.raw_body, dict):
        try:
            analysis = analyzer.analyze(review.raw_body, fmt)
        except Exception:
            _log.warning("failed to analyze HITL memory payload for %s", review.request_id, exc_info=True)
    safety = config.auto.memory_assembly_safety_margin_tokens
    max_memory = config.auto.memory_assembly_max_tokens
    context_window = config.context_window.default
    if analysis is None:
        reserved_provider = 0
        reserved_current = 0
        reserved_recent = sum(int(getattr(atom, "tokens", 0) or 0) for atom in review.atoms)
        base_window = context_window or reserved_recent + safety + max_memory
    else:
        reserved_provider = analysis.system_tokens + analysis.tool_definitions_tokens
        reserved_current = analysis.current_message_tokens
        reserved_recent = analysis.history_messages_tokens
        base_window = context_window or analysis.total_tokens + safety + max_memory
    available = max(0, base_window - reserved_provider - reserved_current - reserved_recent - safety)
    if available > max_memory:
        base_window = reserved_provider + reserved_current + reserved_recent + safety + max_memory
    return AssemblyBudget(
        context_window=base_window,
        reserved_provider_tokens=reserved_provider,
        reserved_current_user_tokens=reserved_current,
        reserved_recent_context_tokens=reserved_recent,
        safety_margin_tokens=safety,
    )


def _hitl_memory_builder_assembly_budget(app, config: Config, review):
    from ctxpress.assembly.models import AssemblyBudget
    from ctxpress.proxy.formats import get_format

    analyzer = getattr(app.state, "analyzer", None)
    fmt = get_format(review.format)
    analysis = None
    if analyzer is not None and fmt is not None and isinstance(review.raw_body, dict):
        try:
            analysis = analyzer.analyze(review.raw_body, fmt)
        except Exception:
            _log.warning(
                "failed to analyze HITL memory builder payload for %s",
                review.request_id,
                exc_info=True,
            )
    safety = config.auto.memory_assembly_safety_margin_tokens
    context_window = config.context_window.default
    if analysis is None:
        reserved_provider = 0
        reserved_current = sum(int(getattr(atom, "tokens", 0) or 0) for atom in review.atoms[-1:])
        base_window = context_window or sum(int(getattr(atom, "tokens", 0) or 0) for atom in review.atoms)
    else:
        reserved_provider = analysis.system_tokens + analysis.tool_definitions_tokens
        reserved_current = analysis.current_message_tokens
        base_window = context_window or analysis.total_tokens + config.auto.memory_assembly_max_tokens
    return AssemblyBudget(
        context_window=base_window,
        reserved_provider_tokens=reserved_provider,
        reserved_current_user_tokens=reserved_current,
        reserved_recent_context_tokens=0,
        safety_margin_tokens=safety,
    )


def _recent_error_count(store, *, within_seconds: int) -> int:
    cutoff = time.time() - within_seconds
    count = 0
    for sess in store.list_sessions():
        for turn in sess.turns:
            if turn.timestamp >= cutoff and (turn.error or turn.status_code >= 400):
                count += 1
    return count


def _summary_worker_count(app, state: str) -> int:
    scheduler = getattr(app.state, "summary_scheduler", None)
    statuses = getattr(scheduler, "_statuses", {}) if scheduler is not None else {}
    return sum(1 for item in statuses.values() if getattr(item, "status", None) == state)


def _empty_tui_context_cache() -> dict:
    return {
        "window": {
            "used_tokens": 0,
            "context_window": 0,
            "usage_ratio": 0.0,
            "growth_tokens_per_minute": 0,
        },
        "cache": {
            "read_ratio": 0.0,
            "frontier_position": None,
            "risk": "cache_risk_unknown",
            "confidence": "unknown",
        },
        "mix": {"protected": 0, "recent": 0, "active_topic": 0, "memory": 0, "manifest": 0},
        "outside": {
            "omitted_recoverable_tokens": 0,
            "staged_plan_count": 0,
            "saved_recipe_count": 0,
            "semantic_artifact_count": 0,
        },
        "selected_session_id": None,
        "selected_request_id": None,
    }


def _plan_state_for_request(store, request_id: str) -> str:
    if hasattr(store, "list_staged_plans") and store.list_staged_plans(
        request_id=request_id, status="staged"
    ):
        return "staged"
    recipe = _get_recipe_for_request(store, request_id)
    if recipe is None:
        return "none"
    if recipe.metadata.apply_status == "applied":
        return "applied"
    if recipe.metadata.apply_status == "fallback_transparent":
        return "fallback"
    return "draft"


def _feedback_counts(
    store, *, request_id: str | None = None, session_id: str | None = None
) -> dict:
    staged = []
    saved = []
    semantic = []
    summaries = []
    if hasattr(store, "list_staged_plans"):
        staged = store.list_staged_plans(
            request_id=request_id, session_id=session_id, status="staged"
        )
    if hasattr(store, "list_saved_recipes"):
        saved = store.list_saved_recipes(session_id=session_id, status="active")
    if hasattr(store, "list_semantic_blocks"):
        semantic = store.list_semantic_blocks(session_id=session_id, status="active")
    if hasattr(store, "list_summary_artifacts"):
        summaries = store.list_summary_artifacts(
            request_id=request_id,
            session_id=session_id,
            status="active",
        )
    return {
        "staged_plan_count": len(staged),
        "saved_recipe_count": len(saved),
        "semantic_artifact_count": len(semantic) + len(summaries),
    }


def _turn_summary(turn) -> str:
    if turn.analysis.per_message:
        return turn.analysis.per_message[-1].preview
    return turn.response_preview or turn.request_id


def _hitl_context_saved_draft(app, request_id: str, config: Config):
    from ctxpress.hitl.model import LogicalContextDraft

    drafts = getattr(app.state, "hitl_context_drafts", None)
    if drafts is None:
        drafts = {}
        app.state.hitl_context_drafts = drafts
    draft = drafts.get(request_id)
    if draft is not None:
        return draft
    memory_context = _hitl_memory_context(app, request_id)
    if memory_context is not None:
        from ctxpress.assembly.hitl_adapter import logical_draft_from_assembly_plan

        return logical_draft_from_assembly_plan(
            memory_context.base_plan,
            memory_context.cards,
            target_window=config.context_window.default,
        )
    return LogicalContextDraft.initial(
        request_id,
        target_window=config.context_window.default,
    )


def _hitl_context_save_draft(app, draft) -> None:
    drafts = getattr(app.state, "hitl_context_drafts", None)
    if drafts is None:
        drafts = {}
        app.state.hitl_context_drafts = drafts
    drafts[draft.request_id] = draft


def _hitl_memory_events_dto(
    app,
    store,
    review,
    *,
    cursor: str | None,
    limit: int,
) -> dict:
    limit = max(1, min(100, int(limit or 50)))
    start = _safe_int(cursor, 0)
    stored_events = (
        store.list_memory_events(review.session_id)
        if store is not None and hasattr(store, "list_memory_events")
        else []
    )
    events = [
        event
        for event in stored_events
        if getattr(event, "lifecycle_state", "active") == "active"
    ]
    page = events[start : start + limit]
    next_cursor = str(start + limit) if start + limit < len(events) else None
    return {
        "request_id": review.request_id,
        "index_state": _hitl_memory_index_state(app, review.request_id),
        "events": [_hitl_memory_event_row(store, event) for event in page],
        "next_cursor": next_cursor,
    }


def _hitl_memory_event_cards_dto(app, store, config: Config, review, event_id: str) -> dict:
    event = store.get_memory_event(event_id) if store is not None else None
    if event is None or getattr(event, "session_id", None) != review.session_id:
        raise KeyError(event_id)
    cards = _hitl_project_memory_event_cards(store, event)
    _hitl_cache_memory_event_cards(app, store, config, review, cards)
    from ctxpress.assembly.projection import projected_cards_to_context_cards
    from ctxpress.hitl.cards import collections_from_context_cards

    context_cards = projected_cards_to_context_cards(cards)
    return {
        "request_id": review.request_id,
        "event_id": event_id,
        "index_state": _hitl_memory_event_index_state(store, event),
        "card_collections": [
            collection.as_dict() for collection in collections_from_context_cards(context_cards)
        ],
        "cards": [card.as_dict() for card in context_cards],
        "cards_by_family": _hitl_cards_by_family(context_cards),
    }


def _hitl_memory_event_row(store, event) -> dict:
    raw_ref = _hitl_event_raw_ref(store, event)
    turn_ids = (
        raw_ref.canonical_turn_ids
        if raw_ref is not None
        else tuple(store.list_memory_event_turn_ids(event.event_id))
        if hasattr(store, "list_memory_event_turn_ids")
        else ()
    )
    source_refs = raw_ref.source_refs if raw_ref is not None else ()
    turns = tuple(
        turn
        for turn_id in turn_ids
        for turn in (store.get_canonical_turn(turn_id),)
        if turn is not None
    )
    return {
        "event_id": str(getattr(event, "event_id", "")),
        "summary": _hitl_event_summary_text(store, event, turns),
        "turn_count": len(turn_ids),
        "fact_count": _hitl_event_fact_count(store, event, turn_ids, source_refs),
        "tool_count": sum(1 for turn in turns if str(getattr(turn, "tool_outline", "")).strip()),
        "source_span_count": len(source_refs),
        "index_state": _hitl_memory_event_index_state(store, event),
    }


def _hitl_project_memory_event_cards(store, event) -> tuple:
    from ctxpress.assembly.projection import CardProjectionService
    from ctxpress.retrieval.models import RetrievedCanonicalTurn, RetrievedMemoryEvent

    raw_ref = _hitl_event_raw_ref(store, event)
    turn_ids = raw_ref.canonical_turn_ids if raw_ref is not None else ()
    event_rank = max(1, int(getattr(event, "event_index", 0) or 0) + 1)
    retrieved_event = RetrievedMemoryEvent(
        event_id=event.event_id,
        rank=event_rank,
        event_score=_hitl_browse_score(event_rank, 0),
        score_boundary=0.0,
        score_summary=0.0,
    )
    retrieved_turns = tuple(
        RetrievedCanonicalTurn(
            turn_id=turn_id,
            event_id=event.event_id,
            rank=rank,
            turn_score=_hitl_browse_score(event_rank, rank),
            parent_event_score=retrieved_event.event_score,
            semantic_score=0.0,
            lexical_score=0.0,
            evidence_score=0.0,
            score_breakdown={"source": "hitl_memory_browse"},
        )
        for rank, turn_id in enumerate(turn_ids, start=1)
    )
    cards = CardProjectionService(store).project_retrieved_turns(
        (retrieved_event,),
        retrieved_turns,
    )
    return tuple(card for card in cards if card.card_kind != "event")


def _hitl_cache_memory_event_cards(app, store, config: Config, review, cards: tuple) -> None:
    from ctxpress.assembly.hitl_adapter import HitlAssemblyContext

    request_id = review.request_id
    contexts = getattr(app.state, "hitl_memory_contexts", None)
    if contexts is None:
        contexts = {}
        app.state.hitl_memory_contexts = contexts
    existing = contexts.get(request_id)
    existing_cards = tuple(getattr(existing, "cards", ()) or ())
    by_id = {card.card_id: card for card in existing_cards}
    for card in cards:
        by_id[card.card_id] = card
    merged = tuple(
        sorted(
            by_id.values(),
            key=lambda card: (
                -float(getattr(card, "retrieval_score", 0.0) or 0.0),
                _hitl_card_family_rank(getattr(card, "card_kind", "")),
                getattr(card, "card_id", ""),
            ),
        )
    )
    events = _hitl_ready_memory_events(store, review.session_id)
    plan = _hitl_memory_browse_base_plan(
        request_id,
        merged,
        _hitl_memory_builder_assembly_budget(app, config, review),
    )
    contexts[request_id] = HitlAssemblyContext(
        candidate_set=_hitl_memory_browse_candidate_set(request_id, events, merged),
        base_plan=plan,
        cards=merged,
        source="browse",
    )


def _hitl_cards_by_family(cards: tuple) -> dict[str, list[str]]:
    result = {"turn_summary": [], "fact": [], "tool_evidence": [], "source_span": []}
    for card in cards:
        family = _hitl_card_family(card)
        if family in result:
            result[family].append(card.card_id)
    return result


def _hitl_card_family(card) -> str:
    logical = card.metadata.get("provenance", {}).get("logical_kind")
    if logical == "turn_summary":
        return "turn_summary"
    projected = card.metadata.get("projected_card_kind") or card.kind
    if projected == "turn":
        return "turn_summary"
    return str(projected)


def _hitl_card_family_rank(kind: str) -> int:
    return {"turn": 0, "fact": 1, "tool_evidence": 2, "source_span": 3}.get(kind, 99)


def _hitl_event_summary_text(store, event, turns: tuple) -> str:
    summary_id = getattr(event, "summary_id", None)
    if summary_id and hasattr(store, "get_event_summary"):
        summary = store.get_event_summary(summary_id)
        text = str(getattr(summary, "text", "") or "").strip()
        if text:
            return _clip_text(text, 300)
    preview = " ".join(
        part
        for turn in turns[:2]
        for part in (getattr(turn, "user_text", ""), getattr(turn, "assistant_text", ""))
        if part
    )
    return _clip_text(preview or f"MemoryEvent {getattr(event, 'event_index', '')}", 300)


def _hitl_event_raw_ref(store, event):
    raw_ref_id = getattr(event, "raw_context_ref_id", None)
    if not raw_ref_id or not hasattr(store, "get_raw_event_context_ref"):
        return None
    return store.get_raw_event_context_ref(raw_ref_id)


def _hitl_event_fact_count(store, event, turn_ids: tuple[str, ...], source_refs: tuple[str, ...]) -> int:
    if not hasattr(store, "list_fact_records"):
        return 0
    turn_set = set(turn_ids)
    source_set = set(source_refs)
    count = 0
    for fact in store.list_fact_records(session_id=getattr(event, "session_id", "")) or []:
        if getattr(fact, "status", "") not in {"active", "candidate", "conflict"}:
            continue
        if getattr(event, "conversation_id", None) and getattr(fact, "conversation_id", None) not in {
            getattr(event, "conversation_id", None),
            None,
        }:
            continue
        if turn_set & set(getattr(fact, "source_turn_ids", ()) or ()) or source_set & set(
            getattr(fact, "source_refs", ()) or ()
        ):
            count += 1
    return count


def _safe_int(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clip_text(value: str, limit: int) -> str:
    value = " ".join(str(value or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "..."


def _hitl_context_draft_from_body(app, request_id: str, body: dict, config: Config):
    from ctxpress.hitl.model import DraftSelection, LogicalContextDraft

    if "draft" in body and isinstance(body["draft"], dict):
        draft = LogicalContextDraft.from_dict(body["draft"], request_id=request_id)
    elif "selections" in body or "mode" in body or "constraints" in body:
        draft = LogicalContextDraft.from_dict(
            {**body, "request_id": request_id}, request_id=request_id
        )
    elif "selection" in body and isinstance(body["selection"], dict):
        draft = _hitl_context_saved_draft(app, request_id, config)
        draft = draft.with_selection(DraftSelection.from_dict(body["selection"]))
    else:
        draft = _hitl_context_saved_draft(app, request_id, config)
    if draft.constraints.target_window <= 0:
        draft = replace(
            draft,
            constraints=replace(draft.constraints, target_window=config.context_window.default),
        )
    return draft


def _hitl_context_ide_dto(app, store, config: Config, review, draft) -> dict:
    from ctxpress.hitl.model import HitlContextIdeDto
    from ctxpress.observe.tokens import build_counter

    counter = build_counter(config.token_counter.type)
    cards = _hitl_context_cards(app, store, config, review, draft, counter)
    compile_result = _compile_hitl_context(app, store, config, review, draft)
    return HitlContextIdeDto(
        request_id=review.request_id,
        card_collections=cards.collections,
        available_cards=cards.cards,
        draft=draft,
        compile_result=compile_result,
        global_map=_hitl_context_global_map(review, compile_result),
        memory_index=_hitl_memory_index_state(app, review.request_id),
    ).as_dict()


def _compile_hitl_context(app, store, config: Config, review, draft):
    from ctxpress.hitl.compiler import compile_logical_draft
    from ctxpress.observe.tokens import build_counter

    counter = build_counter(config.token_counter.type)
    memory_context = _hitl_memory_context(app, review.request_id)
    if memory_context is not None:
        from ctxpress.assembly.hitl_adapter import compile_memory_hitl_draft

        return compile_memory_hitl_draft(
            raw_payload=review.raw_body or {},
            provider_format=review.format,
            model=review.model,
            atoms=review.atoms,
            base_plan=memory_context.base_plan,
            cards=memory_context.cards,
            draft=draft,
            counter=counter,
            store=store,
            materialization_strategy="replacement"
            if getattr(memory_context, "source", "") == "browse"
            else "manifest",
            mandatory_policy={"recent_complete_turns": 0},
        )
    cards = _hitl_context_cards(app, store, config, review, draft, counter)
    return compile_logical_draft(
        raw_payload=review.raw_body or {},
        provider_format=review.format,
        model=review.model,
        atoms=review.atoms,
        cards=cards,
        draft=draft,
        counter=counter,
    )


def _hitl_context_cards(app, store, config: Config, review, draft, counter):
    from ctxpress.blocks.segmenter import fallback_segments_from_compact_groups
    from ctxpress.hitl.cards import build_context_cards

    memory_context = _hitl_memory_context(app, review.request_id)
    if memory_context is not None:
        from ctxpress.assembly.hitl_adapter import context_cards_from_assembly_plan

        return context_cards_from_assembly_plan(
            memory_context.base_plan,
            memory_context.cards,
            draft=draft,
        )

    summary_statuses = _summary_statuses_for_atoms(app, review.atoms, config)
    summaries = _summary_map_from_statuses(summary_statuses)
    if not summaries:
        summaries = _summary_map_for_atoms(store, review.atoms, config)
    stored_segments, _store_error = _stored_segments(store, review.session_id)
    segments = (
        stored_segments
        if stored_segments and _segments_cover_atoms(stored_segments, review.atoms)
        else fallback_segments_from_compact_groups(review.session_id, review.compact_groups)
    )
    segment_summary_artifacts = _segment_summary_artifacts_for_segments(
        store, segments, review.atoms
    )
    semantic_blocks = []
    if hasattr(store, "list_semantic_blocks"):
        semantic_blocks = store.list_semantic_blocks(session_id=review.session_id, status="active")
    semantic_candidates = []
    if hasattr(store, "list_semantic_candidates"):
        semantic_candidates = store.list_semantic_candidates(
            session_id=review.session_id,
            state="candidate",
        )
    fact_records = []
    if hasattr(store, "list_fact_records"):
        fact_records = [
            fact
            for status in ("active", "candidate", "conflict")
            for fact in store.list_fact_records(session_id=review.session_id, status=status)
        ]
    return build_context_cards(
        request_id=review.request_id,
        session_id=review.session_id,
        conversation_id=review.conversation_id,
        provider_format=review.format,
        raw_body=review.raw_body,
        atoms=review.atoms,
        compact_groups=review.compact_groups,
        segments=segments,
        summaries=summaries,
        summary_statuses=summary_statuses,
        segment_summary_artifacts=segment_summary_artifacts,
        semantic_blocks=semantic_blocks,
        semantic_candidates=semantic_candidates,
        fact_records=fact_records,
        counter=counter,
        draft=draft,
    )


def _segment_summary_artifacts_for_segments(store, segments, atoms) -> dict[str, object]:
    if store is None or not hasattr(store, "list_summary_artifacts"):
        return {}
    from ctxpress.blocks.semantic_enrichment import segment_content_hash

    atom_by_id = {atom.atom_id: atom for atom in atoms}
    artifacts: dict[str, object] = {}
    for segment in segments:
        segment_atoms = [atom_by_id[aid] for aid in segment.atom_ids if aid in atom_by_id]
        if not segment_atoms:
            continue
        content_hash = segment_content_hash(segment_atoms)
        rows = store.list_summary_artifacts(
            target_block_id=str(segment.segment_id),
            content_hash=content_hash,
            status="active",
        )
        if rows:
            artifacts[str(segment.segment_id)] = rows[0]
    return artifacts


def _hitl_context_global_map(review, compile_result) -> dict:
    return {
        "provider_format": review.format,
        "model": review.model,
        "physical": {
            "manifest_insertion": compile_result.manifest_plan.insertion
            if compile_result.manifest_plan
            else "none",
            "timeline": [entry.as_dict() for entry in compile_result.physical_timeline],
        },
        "draft": {
            "mode": compile_result.cache_impact.get("strategy"),
            "status": compile_result.status,
        },
    }


def _tui_hitl_review_dto(review, config: Config, app) -> dict:
    from ctxpress.blocks.compact import build_compact_view
    from ctxpress.blocks.descriptors import (
        context_block_from_atom,
        context_block_from_compact_group,
        descriptor_from_atom,
        descriptor_from_compact_group,
    )

    levels = review.proposed_recipe.block_levels
    summary_statuses = _summary_statuses_for_atoms(app, review.atoms, config)
    summaries = _summary_map_from_statuses(summary_statuses)
    if not summaries:
        summaries = _summary_map_for_atoms(getattr(app.state, "store", None), review.atoms, config)
    atoms_by_id = {atom.atom_id: atom for atom in review.atoms}
    atom_rows = {}
    for atom in review.atoms:
        level = levels.get(atom.atom_id)
        status_entry = summary_statuses.get(str(atom.atom_id), {})
        summary_status, gist = _tui_summary_status_and_gist(
            atom,
            status_entry,
        )
        block, refs, _spans = context_block_from_atom(
            atom,
            provider_format=review.format,
            turn_id=review.request_id,
            raw_available=review.raw_body is not None,
        )
        descriptor = descriptor_from_atom(
            atom,
            selected_level=level or _level_full(),
            summary_text=summaries.get(atom.atom_id),
            summary_status=summary_status,
        )
        row = descriptor.as_dict()
        row.update(
            {
                "block_id": str(atom.atom_id),
                "depth": descriptor.selected_depth.value,
                "kind": str(atom.kind),
                "tokens": atom.tokens,
                "content_hash": atom.content_hash,
                "cache_risk": "cache_risk_unknown",
                "status": summary_status,
                "summary_error": status_entry.get("error"),
                "gist": gist,
                "resolved_atom_ids": [str(atom.atom_id)],
                "source_refs": list(block.source_refs),
                "source_ref_details": [ref.as_dict() for ref in refs],
                "raw_state": block.raw_state,
                "pinned": atom.atom_id in review.proposed_recipe.pinned_atoms,
                "block_type": "atomic",
                "row_type": "atom",
                "children": [],
                "provenance": descriptor.provenance,
            }
        )
        atom_rows[atom.atom_id] = row

    compact_groups = list(
        getattr(review, "compact_groups", None) or build_compact_view(review.atoms)
    )
    block_rows = []
    for group in compact_groups:
        group_atoms = [atoms_by_id[atom_id] for atom_id in group.atom_ids if atom_id in atoms_by_id]
        if not group_atoms:
            continue
        group_level, group_depth = _tui_effective_depth_for_atom_ids(group.atom_ids, levels)
        group_status = _tui_summary_status_rollup(
            [atom_rows[atom.atom_id]["summary_status"] for atom in group_atoms]
        )
        block, refs, _spans = context_block_from_compact_group(
            group,
            atoms_by_id,
            provider_format=review.format,
            turn_id=review.request_id,
            raw_available=review.raw_body is not None,
        )
        descriptor = descriptor_from_compact_group(
            group,
            atoms_by_id,
            selected_level=group_level,
            summaries=summaries,
            summary_status=group_status,
        )
        source_refs = list(block.source_refs)
        children = []
        for atom in group_atoms:
            child = dict(atom_rows[atom.atom_id])
            child["parent_block_id"] = group.group_id
            child["visible_by_default"] = False
            children.append(child)
        row = descriptor.as_dict()
        row.update(
            {
                "block_id": group.group_id,
                "depth": group_depth,
                "selected_depth": group_depth,
                "kind": "episode",
                "episode_kind": str(group.kind),
                "tokens": group.tokens,
                "content_hash": block.content_hash,
                "cache_risk": _tui_cache_risk_rollup(
                    [str(child.get("cache_risk") or "cache_risk_unknown") for child in children]
                ),
                "status": group_status,
                "summary_status": group_status,
                "summary_error": _tui_summary_error_rollup(children),
                "gist": descriptor.gist,
                "resolved_atom_ids": [str(atom_id) for atom_id in group.atom_ids],
                "source_refs": source_refs,
                "source_ref_details": [ref.as_dict() for ref in refs],
                "raw_state": block.raw_state,
                "pinned": all(
                    atom.atom_id in review.proposed_recipe.pinned_atoms for atom in group_atoms
                ),
                "protected": group.protected or any(atom.protected for atom in group_atoms),
                "block_type": "episode",
                "row_type": "episode",
                "child_count": len(children),
                "children": children,
                "provenance": descriptor.provenance,
            }
        )
        block_rows.append(row)
    preview = review.preview or {}
    original = preview.get("total_original_tokens", sum(a.tokens for a in review.atoms))
    rewritten = preview.get("total_rewritten_tokens", original)
    store = getattr(app.state, "store", None)
    staged_plans = []
    if hasattr(store, "list_staged_plans"):
        staged_plans = store.list_staged_plans(request_id=review.request_id, status="staged")
    saved_recipes = []
    if hasattr(store, "list_saved_recipes"):
        saved_recipes = store.list_saved_recipes(session_id=review.session_id, status="active")
    feedback_summary = {
        "summary_artifacts": 0,
        "semantic_candidates": 0,
        "semantic_blocks": 0,
    }
    if hasattr(store, "list_summary_artifacts"):
        feedback_summary["summary_artifacts"] = len(
            store.list_summary_artifacts(request_id=review.request_id, status="active")
        )
    if hasattr(store, "list_semantic_candidates"):
        feedback_summary["semantic_candidates"] = len(
            store.list_semantic_candidates(request_id=review.request_id, state="candidate")
        )
    if hasattr(store, "list_semantic_blocks"):
        feedback_summary["semantic_blocks"] = len(
            store.list_semantic_blocks(session_id=review.session_id, status="active")
        )
    return {
        "request_id": review.request_id,
        "plan_id": review.proposed_recipe.recipe_id,
        "mode": "balanced",
        "budget": {
            "payload_tokens": rewritten,
            "context_window": config.context_window.default,
            "saved_tokens": preview.get("estimated_tokens_saved", 0),
        },
        "cache": {
            "risk": "cache_risk_unknown",
            "invalidated_cached_tokens": 0,
            "estimated_extra_cost_usd": 0.0,
        },
        "blocks": block_rows,
        "atom_blocks": [atom_rows[atom.atom_id] for atom in review.atoms],
        "view_mode": "episode",
        "staged_plans": [_as_artifact_dict(plan) for plan in staged_plans],
        "staged_plan_count": len(staged_plans),
        "saved_recipe_count": len(saved_recipes),
        "cache_impact": _cache_impact_for_recipe(
            review, review.proposed_recipe, config, store
        ).as_dict(),
        "feedback_summary": feedback_summary,
        "actions": {
            "can_apply": True,
            "can_stage": True,
            "can_save_recipe": True,
            "can_fallback_transparent": True,
        },
    }


def _depth_value_for_level(level) -> str:
    from ctxpress.recipe.model import level_to_depth

    return level_to_depth(level).value


def _tui_effective_depth_for_atom_ids(atom_ids, levels: dict) -> tuple[object, str]:
    from ctxpress.recipe.model import Level

    depths = []
    for atom_id in atom_ids:
        depths.append(_depth_value_for_level(levels.get(atom_id) or Level.L3_FULL))
    unique = set(depths)
    if len(unique) == 1 and depths:
        depth = depths[0]
        return levels.get(next(iter(atom_ids), None)) or Level.L3_FULL, depth
    return Level.L3_FULL, "mixed"


def _tui_summary_status_rollup(statuses: list[str]) -> str:
    if not statuses:
        return "summary_missing"
    if all(status == "ready" for status in statuses):
        return "ready"
    for code in (
        "summary_error",
        "summary_unavailable",
        "summary_missing",
        "summary_stale",
        "running",
        "queued",
    ):
        if code in statuses:
            return code
    return statuses[0]


def _tui_summary_error_rollup(children: list[dict]) -> str | None:
    errors = [
        str(child.get("summary_error"))
        for child in children
        if child.get("summary_error") is not None
    ]
    if not errors:
        return None
    if len(errors) == 1:
        return errors[0]
    return f"{len(errors)} child summary errors"


def _tui_cache_risk_rollup(risks: list[str]) -> str:
    if "breaking" in risks:
        return "breaking"
    if "cache_risk_unknown" in risks or "unknown" in risks:
        return "cache_risk_unknown"
    if risks and all(risk == "safe" for risk in risks):
        return "safe"
    return risks[0] if risks else "cache_risk_unknown"


def _hitl_parse_level_overrides(body: dict, known_atoms: set, base_levels: dict):
    from ctxpress.recipe.model import AtomId, Level

    proposed_levels = dict(base_levels)
    raw_levels = body.get("block_levels", {})
    if not isinstance(raw_levels, dict):
        return None, JSONResponse(
            {"error": "block_levels must be an object", "code": "invalid_recipe"}, 400
        )
    for aid_str, lev_str in raw_levels.items():
        aid = AtomId(str(aid_str))
        if aid not in known_atoms:
            return None, JSONResponse(
                {"error": f"unknown atom {aid_str}", "code": "unknown_atom"}, 400
            )
        try:
            proposed_levels[aid] = Level[str(lev_str)]
        except (KeyError, ValueError):
            return None, JSONResponse(
                {"error": f"invalid level '{lev_str}'", "code": "invalid_recipe"},
                400,
            )
    return proposed_levels, None


def _hitl_parse_atom_set(body: dict, keys: tuple[str, ...], known_atoms: set, label: str):
    from ctxpress.recipe.model import AtomId

    result: set[AtomId] = set()
    for key in keys:
        raw = body.get(key, [])
        if raw is None:
            continue
        if not isinstance(raw, list):
            return None, JSONResponse(
                {"error": f"{key} must be a list", "code": "invalid_recipe"},
                400,
            )
        for value in raw:
            aid = AtomId(str(value))
            if aid not in known_atoms:
                return None, JSONResponse(
                    {"error": f"unknown {label} atom {value}", "code": "unknown_atom"},
                    400,
                )
            result.add(aid)
    return result, None


def _hitl_unknown_operation_response(operations: object, known_atoms: set):
    from ctxpress.recipe.model import AtomId

    if not isinstance(operations, list):
        return JSONResponse(
            {"error": "operations must be a list", "code": "invalid_operation"}, 400
        )
    for op in operations:
        if not isinstance(op, dict):
            return JSONResponse(
                {"error": "operation must be an object", "code": "invalid_operation"},
                400,
            )
        if op.get("op") != "SET_LEVEL":
            continue
        op_aid = op.get("atom_id", "")
        if not op_aid or AtomId(str(op_aid)) not in known_atoms:
            return JSONResponse(
                {"error": f"unknown atom {op_aid}", "code": "unknown_atom"},
                400,
            )
    return None


def _hitl_validate_omit(raw_body: dict | None, provider_format: str, atoms, omitted_atoms: set):
    if not omitted_atoms:
        return None
    if raw_body is None:
        return JSONResponse(
            {"error": "raw request not available for omit preview", "code": "no_raw_request"},
            404,
        )
    from ctxpress.recipe.apply import RecipeApplyError
    from ctxpress.recipe.materializer import validate_omit_payload_safety

    try:
        validate_omit_payload_safety(raw_body, provider_format, atoms, omitted_atoms)
    except RecipeApplyError as exc:
        code = "protected_atom" if exc.code == "protected_atom_omit" else exc.code
        return JSONResponse({"error": exc.message, "code": code}, 400)
    return None


def _materializer_error_response(validation: dict):
    errors = validation.get("errors") if isinstance(validation, dict) else []
    message = str(errors[0]) if errors else "materialization failed"
    code = message.split(":", 1)[0] if ":" in message else "invalid_recipe"
    if code == "protected_atom_omit":
        code = "protected_atom"
    return JSONResponse({"error": message, "code": code}, 400)


def _unavailable_action_depth_code(descriptor, to_depth: str) -> str | None:
    available = {depth.value for depth in descriptor.available_depths}
    if to_depth == "omit" and descriptor.protected:
        return "protected_atom"
    if to_depth in available:
        return None
    if to_depth == "summary":
        status = descriptor.summary_status
        if status in {
            "summary_missing",
            "summary_stale",
            "summary_error",
            "summary_unavailable",
        }:
            return status
        if status in {"missing", "stale", "error", "unavailable"}:
            return f"summary_{status}"
    return "depth_unavailable"


def _unsafe_omit_action_preview_code(context: _BlockContext) -> str | None:
    if context.raw_payload is None:
        return "omit_schema_uncertain"
    from ctxpress.recipe.apply import RecipeApplyError
    from ctxpress.recipe.materializer import validate_omit_payload_safety

    try:
        validate_omit_payload_safety(
            context.raw_payload,
            context.provider_format,
            context.atoms,
            context.atom_ids,
        )
    except RecipeApplyError as exc:
        if exc.code == "protected_atom_omit":
            return "protected_atom"
        return exc.code
    return None


def _summary_statuses_for_atoms(app, atoms, config: Config) -> dict[str, dict]:
    summary_scheduler = getattr(app.state, "summary_scheduler", None)
    store = getattr(app.state, "store", None)
    if summary_scheduler is not None and hasattr(summary_scheduler, "status_for_atoms"):
        statuses = summary_scheduler.status_for_atoms(atoms)
        _overlay_human_summary_statuses(statuses, store, atoms, config)
        return statuses

    model_key = _summary_model_key(config)
    statuses: dict[str, dict] = {}
    for atom in atoms:
        record = None
        if store is not None and hasattr(store, "get_summary"):
            record = store.get_summary(atom.content_hash, model_key)
        if record is not None and record.summary_text:
            statuses[str(atom.atom_id)] = {
                "atom_id": str(atom.atom_id),
                "content_hash": atom.content_hash,
                "model_key": model_key,
                "status": "ready",
                "source": "cache",
                "updated_at": record.generated_at,
                "summary_text": record.summary_text,
                "error": None,
            }
        elif not config.blocks.summarizer.enabled:
            statuses[str(atom.atom_id)] = {
                "atom_id": str(atom.atom_id),
                "content_hash": atom.content_hash,
                "model_key": model_key,
                "status": "unavailable",
                "source": "config",
                "updated_at": time.time(),
                "summary_text": None,
                "error": "summarizer disabled",
            }
        else:
            statuses[str(atom.atom_id)] = {
                "atom_id": str(atom.atom_id),
                "content_hash": atom.content_hash,
                "model_key": model_key,
                "status": "missing",
                "source": "config",
                "updated_at": time.time(),
                "summary_text": None,
                "error": None,
            }
    _overlay_human_summary_statuses(statuses, store, atoms, config)
    return statuses


def _overlay_human_summary_statuses(
    statuses: dict[str, dict], store, atoms, config: Config
) -> None:
    if not _human_summaries_enabled(config):
        return
    if store is None or not hasattr(store, "get_effective_summary_for_atom"):
        return
    for atom in atoms:
        artifact = store.get_effective_summary_for_atom(str(atom.atom_id), atom.content_hash)
        if artifact is None:
            continue
        statuses[str(atom.atom_id)] = {
            "atom_id": str(atom.atom_id),
            "content_hash": atom.content_hash,
            "model_key": "human",
            "status": "ready",
            "source": "human",
            "updated_at": artifact.updated_at,
            "summary_text": artifact.summary_text,
            "summary_artifact_id": artifact.summary_id,
            "error": None,
        }


def _tui_summary_status_and_gist(atom, status_entry: dict) -> tuple[str, str]:
    raw_status = str(status_entry.get("status") or "missing")
    summary_text = status_entry.get("summary_text")
    if raw_status == "ready":
        return "ready", summary_text or atom.summary_l1
    aliases = {
        "missing": "summary_missing",
        "stale": "summary_stale",
        "error": "summary_error",
        "unavailable": "summary_unavailable",
    }
    return aliases.get(raw_status, raw_status), atom.summary_l1


def _find_block_context(app, store, config: Config, block_id: str, *, request_id: str | None):
    from ctxpress.blocks.compact import build_compact_view
    from ctxpress.blocks.descriptors import (
        context_block_from_atom,
        context_block_from_compact_group,
        descriptor_from_atom,
        descriptor_from_compact_group,
    )
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.observe.tokens import build_counter

    review = _pending_review(app, request_id) if request_id else None
    if review is not None:
        atoms = review.atoms
        compact_groups = list(getattr(review, "compact_groups", None) or build_compact_view(atoms))
        provider_format = review.format
        turn_id = review.request_id
        session_id = review.session_id
        conversation_id = review.conversation_id
        raw = review.raw_body
        summary_statuses = _summary_statuses_for_atoms(app, atoms, config)
        summaries = _summary_map_from_statuses(summary_statuses)
        if not summaries:
            summaries = _summary_map_for_atoms(getattr(app.state, "store", None), atoms, config)
        selected = review.proposed_recipe.block_levels
    else:
        found = _find_turn(store, request_id) if request_id else _latest_turn(store)
        if found is None:
            return None
        turn, session_id = found
        raw = _get_raw_request(store, turn.request_id)
        if raw is None:
            return None
        counter = build_counter(config.token_counter.type)
        atoms = group_atoms(raw, turn.format, turn.request_id, session_id, counter)
        compact_groups = build_compact_view(atoms)
        provider_format = turn.format
        turn_id = turn.request_id
        conversation_id = None
        summary_statuses = _summary_statuses_for_atoms(app, atoms, config)
        summaries = _summary_map_from_statuses(summary_statuses)
        if not summaries:
            summaries = _summary_map_for_atoms(store, atoms, config)
        recipe = _get_recipe_for_request(store, turn.request_id)
        selected = dict(recipe.block_levels) if recipe is not None else {}
    atoms_by_id = {atom.atom_id: atom for atom in atoms}
    atom_status_by_id: dict[str, str] = {}
    for atom in atoms:
        status_entry = summary_statuses.get(str(atom.atom_id), {})
        summary_status, _gist = _tui_summary_status_and_gist(atom, status_entry)
        atom_status_by_id[str(atom.atom_id)] = summary_status
        if str(atom.atom_id) != block_id:
            continue
        block, refs, _spans = context_block_from_atom(
            atom,
            provider_format=provider_format,
            turn_id=turn_id,
            raw_available=raw is not None,
        )
        descriptor = descriptor_from_atom(
            atom,
            selected_level=selected.get(atom.atom_id) or _level_full(),
            summary_text=summaries.get(atom.atom_id),
            summary_status=summary_status,
        )
        return _BlockContext(
            descriptor=descriptor,
            block=block,
            source_refs=refs,
            raw_payload=raw,
            provider_format=provider_format,
            atoms=atoms,
            atom=atom,
            atom_ids=(atom.atom_id,),
            request_id=turn_id,
            session_id=session_id,
            conversation_id=conversation_id,
            summaries=summaries,
        )
    for group in compact_groups:
        if group.group_id != block_id:
            continue
        group_status = _tui_summary_status_rollup(
            [atom_status_by_id.get(str(atom_id), "summary_missing") for atom_id in group.atom_ids]
        )
        block, refs, _spans = context_block_from_compact_group(
            group,
            atoms_by_id,
            provider_format=provider_format,
            turn_id=turn_id,
            raw_available=raw is not None,
        )
        selected_level, _depth = _tui_effective_depth_for_atom_ids(group.atom_ids, selected)
        descriptor = descriptor_from_compact_group(
            group,
            atoms_by_id,
            selected_level=selected_level,
            summaries=summaries,
            summary_status=group_status,
        )
        return _BlockContext(
            descriptor=descriptor,
            block=block,
            source_refs=refs,
            raw_payload=raw,
            provider_format=provider_format,
            atoms=atoms,
            atom=None,
            atom_ids=tuple(group.atom_ids),
            request_id=turn_id,
            session_id=session_id,
            conversation_id=conversation_id,
            summaries=summaries,
        )
    return None


def _feedback_fields_for_block(store, context: _BlockContext) -> dict:
    block_id = context.block.block_id
    atom_ids = {str(atom_id) for atom_id in context.atom_ids}
    summaries = []
    if hasattr(store, "list_summary_artifacts"):
        by_block = store.list_summary_artifacts(target_block_id=block_id)
        by_hash = store.list_summary_artifacts(content_hash=context.block.content_hash)
        summaries = _dedupe_artifacts([*by_block, *by_hash], "summary_id")

    candidates = []
    if hasattr(store, "list_semantic_candidates"):
        by_block = store.list_semantic_candidates(target_block_id=block_id)
        by_request = store.list_semantic_candidates(request_id=context.request_id)
        candidates = [
            item
            for item in _dedupe_artifacts([*by_block, *by_request], "candidate_id")
            if not atom_ids
            or atom_ids.intersection(str(atom_id) for atom_id in item.resolved_atom_ids)
            or item.target_block_id == block_id
        ]

    semantic_blocks = []
    if hasattr(store, "list_semantic_blocks"):
        rows = store.list_semantic_blocks(session_id=context.session_id, status="active")
        semantic_blocks = [
            item
            for item in rows
            if atom_ids.intersection(str(atom_id) for atom_id in item.resolved_atom_ids)
        ]

    return {
        "summary_artifacts": [_as_artifact_dict(item) for item in summaries],
        "semantic_candidates": [_as_artifact_dict(item) for item in candidates],
        "confirmed_semantic_blocks": [_as_artifact_dict(item) for item in semantic_blocks],
        "feedback_actions": {
            "can_edit_summary": True,
            "can_confirm_candidate": any(
                getattr(item, "state", "") == "candidate" for item in candidates
            ),
            "can_reject_candidate": any(
                getattr(item, "state", "") == "candidate" for item in candidates
            ),
            "can_save_recipe": True,
            "can_stage_plan": True,
        },
    }


def _depth_texts_for_block_context(context: _BlockContext) -> dict[str, str]:
    atoms_by_id = {atom.atom_id: atom for atom in context.atoms}
    selected_atoms = [
        atoms_by_id[atom_id] for atom_id in context.atom_ids if atom_id in atoms_by_id
    ]
    depths = ("full", "summary", "preview", "metadata", "stub", "omit")
    return {
        depth: _join_depth_text(
            _depth_text_for_atom(context, atom, depth) for atom in selected_atoms
        )
        for depth in depths
    }


def _join_depth_text(parts) -> str:
    clean = [str(part).strip() for part in parts if str(part or "").strip()]
    return "\n\n---\n\n".join(clean)


def _depth_text_for_atom(context: _BlockContext, atom, depth: str) -> str:
    if depth == "full":
        return _atom_full_text(context.raw_payload, atom)
    if depth == "omit":
        return ""
    level = _depth_to_level(depth)
    if level is None:
        return ""
    from ctxpress.recipe.apply import RecipeApplyError, replacement_text_for_level

    summary_text = _summary_text_for_atom(context.summaries or {}, atom)
    try:
        return replacement_text_for_level(atom, level, summary_text)
    except RecipeApplyError as exc:
        return f"[ctxpress {depth} unavailable: {exc.code}]"


def _atom_full_text(raw_payload: dict | None, atom) -> str:
    if raw_payload is None:
        return getattr(atom, "summary_l1", "")
    parts = []
    for path in getattr(atom, "json_paths", ()) or ():
        raw_value = _resolve_json_path(raw_payload, path)
        text_value = _display_text_for_json_value(raw_value)
        if text_value:
            parts.append(text_value)
    return "\n\n".join(parts) or getattr(atom, "summary_l1", "")


def _summary_text_for_atom(summaries: dict, atom) -> str | None:
    return summaries.get(atom.atom_id) or summaries.get(str(atom.atom_id))


def _depth_to_level(depth: str):
    from ctxpress.recipe.model import Level

    return {
        "metadata": Level.L0_METADATA,
        "preview": Level.L1_PREVIEW,
        "summary": Level.L2_SUMMARY,
        "stub": Level.L4_STUB,
    }.get(depth)


def _dedupe_artifacts(items: list, key: str) -> list:
    seen = set()
    result = []
    for item in items:
        value = getattr(item, key, None)
        if value in seen:
            continue
        seen.add(value)
        result.append(item)
    return result


def _level_full():
    from ctxpress.recipe.model import Level

    return Level.L3_FULL


def _get_raw_request(store, turn_id: str) -> dict | None:
    raw = None
    if hasattr(store, "get_raw_request"):
        raw = store.get_raw_request(turn_id)
    elif hasattr(store, "get_raw_body"):
        raw = store.get_raw_body(turn_id)
    if raw is not None:
        return _scrub_secrets(raw)
    return None


def _extract_content(msg: dict) -> tuple[str, list[dict]]:
    content = msg.get("content", "")
    if isinstance(content, str):
        return content, [{"type": "text", "text": content}]
    if isinstance(content, list):
        texts = []
        blocks = []
        for b in content:
            if not isinstance(b, dict):
                continue
            blocks.append(b)
            t = b.get("type")
            if t == "text":
                texts.append(b.get("text", ""))
            elif t == "tool_use":
                texts.append(f"<tool_use:{b.get('name', '')}>")
            elif t == "tool_result":
                inner = b.get("content", "")
                if isinstance(inner, str):
                    texts.append(inner)
                elif isinstance(inner, list):
                    for sub in inner:
                        if isinstance(sub, dict):
                            texts.append(sub.get("text", ""))
                        elif isinstance(sub, str):
                            texts.append(sub)
        return " ".join(texts), blocks
    return "", []


_START_TIME = time.time()


def _summary_model_key(config: Config) -> str:
    from ctxpress.blocks.summarizer import summary_model_key

    cfg = config.blocks.summarizer
    return summary_model_key(cfg.provider, cfg.model)


def _auto_allow_l2_summary(config: Config) -> bool:
    return bool(
        (config.auto.allow_l2_summary or config.auto.use_llm_summary)
        and config.blocks.summarizer.enabled
    )


def _human_summaries_enabled(config: Config | None) -> bool:
    if config is None:
        return False
    feedback = getattr(getattr(config, "blocks", None), "human_feedback", None)
    return bool(getattr(feedback, "use_human_summaries", True))


def _summary_map_for_atoms(store, atoms, config: Config) -> dict:
    if store is None:
        return {}
    model_key = _summary_model_key(config)
    summaries = {}
    for atom in atoms:
        artifact = None
        if _human_summaries_enabled(config) and hasattr(store, "get_effective_summary_for_atom"):
            artifact = store.get_effective_summary_for_atom(str(atom.atom_id), atom.content_hash)
        if artifact is not None:
            summaries[atom.atom_id] = artifact.summary_text
            continue
        if not hasattr(store, "get_summary"):
            continue
        record = store.get_summary(atom.content_hash, model_key)
        if record is not None and record.summary_text:
            summaries[atom.atom_id] = record.summary_text
    return summaries


def _summary_map_from_statuses(summary_statuses: dict) -> dict:
    from ctxpress.recipe.model import AtomId

    summaries = {}
    for atom_id, status in summary_statuses.items():
        if status.get("status") == "ready" and status.get("summary_text"):
            summaries[AtomId(atom_id)] = status["summary_text"]
    return summaries


def _pending_summary_map(app, review, config: Config) -> dict:
    summary_scheduler = getattr(app.state, "summary_scheduler", None)
    summaries = {}
    if summary_scheduler is not None:
        summaries.update(
            _summary_map_from_statuses(summary_scheduler.status_for_atoms(review.atoms))
        )
    stored = _summary_map_for_atoms(getattr(app.state, "store", None), review.atoms, config)
    stored.update(summaries)
    return stored


def _cache_warning_for_atoms(
    raw_body: dict,
    fmt_name: str,
    atoms,
    model: str,
    store,
    session_id: str,
) -> dict:
    from ctxpress.recipe.cache import analyze_cache_risk
    from ctxpress.recipe.model import Level

    levels = {atom.atom_id: Level.L4_STUB for atom in atoms}
    report = analyze_cache_risk(
        raw_body,
        fmt_name,
        atoms,
        levels,
        model,
        _usage_history_for_session(store, session_id),
    )
    return {
        "frontier": {
            "provider": report.frontier.provider,
            "frontier_position": report.frontier.frontier_position,
            "cached_tokens": report.frontier.cached_tokens,
            "confidence": report.frontier.confidence,
            "reason": report.frontier.reason,
        },
        "risks": {
            str(risk.atom_id): {
                "risk": risk.risk,
                "confidence": risk.confidence,
                "invalidated_cached_tokens": risk.invalidated_cached_tokens,
                "estimated_extra_cost_usd": risk.estimated_extra_cost_usd,
                "reason": risk.reason,
            }
            for risk in report.operations
        },
    }


def _usage_history_for_session(store, session_id: str):
    if store is None or not hasattr(store, "get_session"):
        return []
    sess = store.get_session(session_id)
    if sess is None:
        return []
    return [turn.usage for turn in sess.turns if turn.usage is not None]


def _serialize_atom(a, summaries: dict | None = None, config: Config | None = None) -> dict:
    from ctxpress.recipe.model import Level

    summaries = summaries or {}
    levels = set(a.available_levels)
    summary_text = summaries.get(a.atom_id)
    if (
        summary_text
        and config is not None
        and (config.blocks.summarizer.enabled or _human_summaries_enabled(config))
    ):
        levels.add(Level.L2_SUMMARY)
    return {
        "atom_id": a.atom_id,
        "content_hash": a.content_hash,
        "kind": a.kind,
        "position": a.position,
        "json_paths": list(a.json_paths),
        "tokens": a.tokens,
        "available_levels": sorted(lev.name for lev in levels),
        "summary_l1": a.summary_l1,
        "summary_l2": summary_text,
        "protected": a.protected,
    }


class _DSU:
    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        if x not in self._parent:
            self._parent[x] = x
        if self._parent[x] != x:
            self._parent[x] = self.find(self._parent[x])
        return self._parent[x]

    def union(self, parent: str, child: str) -> None:
        rp = self.find(parent)
        rc = self.find(child)
        if rp != rc:
            self._parent[rc] = rp


def _derive_conversations(
    store,
    *,
    build_context: _TuiSnapshotBuildContext | None = None,
) -> list[dict]:
    from ctxpress.proxy.formats.detector import get_format
    from ctxpress.proxy.session import classify_request, extract_task_lineage_details

    context = build_context or _TuiSnapshotBuildContext(store)
    sessions = store.list_sessions()

    sess_meta: list[dict] = []
    sess_all_raws: dict[str, list[dict]] = {}
    for s in sessions:
        request_kind = "unknown"
        content_key = ""
        raw = None
        if s.turns:
            latest_turn = s.turns[-1]
            raw = context.raw_request(latest_turn.request_id)
        if raw:
            fmt = get_format(s.format)
            if fmt:
                request_kind, content_key = classify_request(raw, fmt)
        if request_kind == "unknown":
            content_key = f"__sid__{s.session_id}"

        all_raws: list[dict] = []
        previous_turn = None
        for t in s.turns:
            r = context.raw_request(t.request_id)
            if r:
                lineage_parent = previous_turn or t
                all_raws.append(
                    {
                        "request_id": t.request_id,
                        "timestamp": t.timestamp,
                        "raw": r,
                        "lineage_parent_request_id": lineage_parent.request_id,
                        "lineage_parent_timestamp": lineage_parent.timestamp,
                    }
                )
            previous_turn = t
        if all_raws:
            sess_all_raws[s.session_id] = all_raws

        last_turn_obj = None
        first_turn_obj = None
        token_total = 0
        cache_total = 0.0
        cache_count = 0
        has_error = False
        if s.turns:
            first = s.turns[0]
            first_turn_obj = {"request_id": first.request_id, "summary": _turn_summary(first)}
            t = s.turns[-1]
            last_turn_obj = {
                "request_id": t.request_id,
                "input_tokens": t.usage.input_tokens if t.usage else 0,
                "output_tokens": t.usage.output_tokens if t.usage else 0,
                "cache_hit_ratio": t.usage.cache_hit_ratio if t.usage else 0.0,
                "summary": _turn_summary(t),
            }
            for t in s.turns:
                token_total += int(t.analysis.total_tokens or 0)
                if t.usage:
                    cache_total += float(t.usage.cache_hit_ratio or 0.0)
                    cache_count += 1
                if t.error or int(t.status_code or 0) >= 400:
                    has_error = True
        sess_meta.append(
            {
                "session_id": s.session_id,
                "request_kind": request_kind,
                "content_key": content_key,
                "turn_count": s.turn_count,
                "first_seen": s.first_seen,
                "last_seen": s.last_seen,
                "model": s.model,
                "fmt": s.format,
                "first_turn": first_turn_obj,
                "last_turn": last_turn_obj,
                "tokens": token_total,
                "cache_read_ratio": cache_total / cache_count if cache_count else 0.0,
                "has_error": has_error,
            }
        )

    groups: dict[str, list[dict]] = {}
    for sm in sess_meta:
        if sm["request_kind"] in ("main", "auxiliary"):
            group_key = f"{sm['content_key']}:{sm['model']}:{sm['fmt']}"
        else:
            group_key = f"__sid__{sm['session_id']}"
        groups.setdefault(group_key, []).append(sm)

    child_candidates: dict[str, set[str]] = {}
    for gk, members in groups.items():
        for m in members:
            if m["request_kind"] in ("main", "auxiliary"):
                child_candidates.setdefault(m["content_key"], set()).add(gk)

    dsu = _DSU()
    lineage_edges_by_key: dict[tuple[str, str, str], dict] = {}
    for gk, members in groups.items():
        for m in members:
            raw_entries = sess_all_raws.get(m["session_id"], [])
            for raw_entry in raw_entries:
                for task in extract_task_lineage_details(raw_entry["raw"]):
                    prompt_key = str(task.get("content_key") or "")
                    if not prompt_key:
                        continue
                    candidate_gks = child_candidates.get(prompt_key)
                    if not candidate_gks:
                        continue
                    filtered = [c for c in candidate_gks if c != gk]
                    child_gk = None
                    if len(filtered) == 1:
                        child_gk = filtered[0]
                    elif len(filtered) > 1:
                        exact_model = [
                            c
                            for c in filtered
                            if any(
                                mm["model"] == m["model"] and mm["fmt"] == m["fmt"]
                                for mm in groups.get(c, [])
                            )
                        ]
                        if len(exact_model) == 1:
                            child_gk = exact_model[0]
                    if child_gk is None:
                        continue
                    dsu.union(gk, child_gk)
                    edge_key = (gk, child_gk, prompt_key)
                    edge = {
                        "kind": "task",
                        "label": task.get("label") or "task",
                        "prompt_preview": task.get("prompt_preview") or "",
                        "parent_group_key": gk,
                        "child_group_key": child_gk,
                        "parent_session_id": m["session_id"],
                        "parent_request_id": raw_entry.get("lineage_parent_request_id")
                        or raw_entry["request_id"],
                        "parent_timestamp": raw_entry.get("lineage_parent_timestamp")
                        or raw_entry["timestamp"],
                        "child_content_key": prompt_key,
                    }
                    prior = lineage_edges_by_key.get(edge_key)
                    if prior is None or float(edge["parent_timestamp"]) < float(
                        prior["parent_timestamp"]
                    ):
                        lineage_edges_by_key[edge_key] = edge

    merged: dict[str, list[dict]] = {}
    for gk, members in groups.items():
        root = dsu.find(gk)
        merged.setdefault(root, []).extend(members)

    conversations = []
    for root_key, members in merged.items():
        members.sort(key=lambda m: m["first_seen"])
        total_turns = sum(m["turn_count"] for m in members)
        total_tokens = sum(int(m.get("tokens") or 0) for m in members)
        cache_weight = sum(int(m.get("turn_count") or 0) for m in members)
        cache_read_ratio = (
            sum(
                float(m.get("cache_read_ratio") or 0.0) * int(m.get("turn_count") or 0)
                for m in members
            )
            / cache_weight
            if cache_weight
            else 0.0
        )
        first_seen = members[0]["first_seen"]
        last_seen = max(m["last_seen"] for m in members)
        model = members[0]["model"]

        main_members = [m for m in members if m["request_kind"] == "main"]
        if main_members:
            primary = max(main_members, key=lambda m: m["last_seen"])
            main_session_id = primary["session_id"]
        else:
            main_session_id = None
        if main_session_id:
            primary_session_id = main_session_id
        else:
            latest = max(members, key=lambda m: m["last_seen"])
            primary_session_id = latest["session_id"]

        best = max(members, key=lambda m: m["last_seen"])
        last_turn = best["last_turn"]

        conv_id_src = root_key.encode("utf-8")
        conv_digest = hashlib.sha256(conv_id_src).hexdigest()[:16]

        conversations.append(
            {
                "conversation_id": f"conv:{conv_digest}",
                "primary_session_id": primary_session_id,
                "main_session_id": main_session_id,
                "session_ids": [m["session_id"] for m in members],
                "sessions": [
                    {
                        "session_id": m["session_id"],
                        "request_kind": m["request_kind"],
                        "turn_count": m["turn_count"],
                        "first_seen": m["first_seen"],
                        "last_seen": m["last_seen"],
                        "first_turn": m["first_turn"],
                        "last_turn": m["last_turn"],
                        "tokens": m.get("tokens") or 0,
                        "cache_read_ratio": m.get("cache_read_ratio") or 0.0,
                        "has_error": bool(m.get("has_error")),
                    }
                    for m in members
                ],
                "lineage_edges": _materialize_lineage_edges(
                    lineage_edges_by_key.values(), groups, dsu, root_key
                ),
                "total_turns": total_turns,
                "tokens": total_tokens,
                "cache_read_ratio": cache_read_ratio,
                "model": model,
                "first_seen": first_seen,
                "last_seen": last_seen,
                "is_auxiliary_only": main_session_id is None,
                "last_turn": last_turn,
            }
        )

    conversations.sort(key=lambda c: c["last_seen"], reverse=True)
    return conversations


def _materialize_lineage_edges(edges, groups: dict[str, list[dict]], dsu: _DSU, root_key: str):
    materialized = []
    seen: set[tuple[str, str, str]] = set()
    for edge in edges:
        parent_group = str(edge.get("parent_group_key") or "")
        child_group = str(edge.get("child_group_key") or "")
        if not parent_group or not child_group:
            continue
        if dsu.find(parent_group) != root_key or dsu.find(child_group) != root_key:
            continue
        child_members = sorted(groups.get(child_group, []), key=lambda m: m["first_seen"])
        if not child_members:
            continue
        child_session_ids = [m["session_id"] for m in child_members]
        edge_key = (
            str(edge.get("parent_request_id") or ""),
            ",".join(child_session_ids),
            str(edge.get("child_content_key") or ""),
        )
        if edge_key in seen:
            continue
        seen.add(edge_key)
        first_child = child_members[0]
        first_turn = first_child.get("first_turn") or {}
        materialized.append(
            {
                "kind": edge.get("kind") or "task",
                "label": edge.get("label") or "task",
                "prompt_preview": edge.get("prompt_preview") or "",
                "parent_session_id": edge.get("parent_session_id"),
                "parent_request_id": edge.get("parent_request_id"),
                "child_session_ids": child_session_ids,
                "child_primary_session_id": first_child["session_id"],
                "child_root_request_id": first_turn.get("request_id"),
                "child_turn_count": sum(int(m.get("turn_count") or 0) for m in child_members),
            }
        )
    materialized.sort(key=lambda e: str(e.get("parent_request_id") or ""))
    return materialized
