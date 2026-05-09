"""REST API routes for the Web UI backend."""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ctxpress import budget as budget_mod
from ctxpress.config import Config
from ctxpress.observe.bus import EventBus
from ctxpress.store.sqlite import _scrub_secrets

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/_api")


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
        from ctxpress.blocks.grouper import group_atoms
        from ctxpress.observe.tokens import build_counter

        counter = build_counter(config.token_counter.type)
        atoms = group_atoms(raw, sess_fmt, turn_id, sess_id, counter)
        atom_list = [_serialize_atom(a) for a in atoms]
        return {
            "turn_id": turn_id,
            "request_id": turn_id,
            "session_id": sess_id,
            "format": sess_fmt,
            "model": sess_model,
            "atoms": atom_list,
            "totals": {
                "atom_count": len(atom_list),
                "total_tokens": sum(a.tokens for a in atoms),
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

        atom_list = [_serialize_atom(a) for a in atoms]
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
            "atoms": atom_list,
            "compact_groups": group_list,
            "totals": {
                "atom_count": len(atom_list),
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
        levels = propose_recipe(
            atoms,
            cw,
            counter,
            threshold_hard=config.auto.threshold_hard,
            threshold_soft=config.auto.threshold_soft,
        )

        result = apply_recipe(raw, sess.format, atoms, levels, set(), counter)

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
            result = apply_recipe(raw, sess_fmt, atoms, effective, pinned_set, counter)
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
        result = apply_recipe(
            raw,
            turn.format,
            atoms,
            recipe.block_levels,
            recipe.pinned_atoms,
            counter,
        )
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

    rewritten_analysis = PayloadAnalyzer(counter).analyze(result.rewritten, fmt)
    rewritten_message_tokens = _message_tokens_by_index(
        turn.format,
        result.rewritten,
        rewritten_analysis,
    )
    applied_recipe = _serialize_applied_recipe(recipe, [str(a) for a in result.changed_atoms])
    message_diffs = _build_message_diffs(
        atoms,
        result.per_atom_diff,
        rewritten_message_tokens=rewritten_message_tokens,
    )
    return {
        "applied_recipe": applied_recipe,
        "rewrite_diff": {
            "original_tokens": result.original_tokens,
            "rewritten_tokens": result.rewritten_tokens,
            "estimated_tokens_saved": result.estimated_tokens_saved,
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
        "message_diffs": message_diffs,
        "rewritten_request": result.rewritten,
        "rewritten_view": _build_inspector_context(turn, result.rewritten, rewritten_analysis),
    }


def _get_recipe_for_request(store, request_id: str):
    if store is not None and hasattr(store, "get_recipe_for_request"):
        return store.get_recipe_for_request(request_id)
    return None


def _changed_atoms_from_recipe(recipe) -> list[str]:
    from ctxpress.recipe.model import Level

    return [
        str(aid)
        for aid, level in recipe.block_levels.items()
        if level != Level.L3_FULL and aid not in recipe.pinned_atoms
    ]


def _serialize_applied_recipe(recipe, changed_atoms: list[str]) -> dict:
    md = recipe.metadata
    return {
        "recipe_id": recipe.recipe_id,
        "source": md.source,
        "apply_status": md.apply_status,
        "estimated_tokens_in": md.estimated_tokens_in,
        "estimated_tokens_saved": md.estimated_tokens_saved,
        "changed_atoms": changed_atoms,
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
            "atoms": [_serialize_atom(a) for a in review.atoms],
            "compact_groups": [_serialize_compact_group(g) for g in review.compact_groups],
            "preview": review.preview,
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
        from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata

        known_atoms = {a.atom_id for a in review.atoms}
        proposed_levels = dict(review.proposed_recipe.block_levels)

        raw_levels = body.get("block_levels", {})
        for aid_str, lev_str in raw_levels.items():
            aid = AtomId(aid_str)
            if aid not in known_atoms:
                return JSONResponse(
                    {"error": f"unknown atom {aid_str}", "code": "unknown_atom"}, 400
                )
            try:
                proposed_levels[aid] = Level[lev_str]
            except (KeyError, ValueError):
                return JSONResponse(
                    {"error": f"invalid level '{lev_str}'", "code": "invalid_recipe"}, 400
                )

        pinned_raw = body.get("pinned_atoms", [])
        pinned_set: set[AtomId] = set()
        for p in pinned_raw:
            aid = AtomId(p)
            if aid not in known_atoms:
                return JSONResponse(
                    {"error": f"unknown pinned atom {p}", "code": "unknown_atom"}, 400
                )
            pinned_set.add(aid)

        operations = body.get("operations", [])
        for op in operations:
            if op.get("op") != "SET_LEVEL":
                continue
            op_aid = op.get("atom_id", "")
            if not op_aid or AtomId(op_aid) not in known_atoms:
                return JSONResponse(
                    {"error": f"unknown atom {op_aid}", "code": "unknown_atom"}, 400
                )
        try:
            effective = validate_operations(operations, proposed_levels)
        except RecipeApplyError as e:
            return JSONResponse({"error": e.message, "code": e.code}, 400)

        for aid in pinned_set:
            effective[aid] = Level.L3_FULL

        for aid, lev in effective.items():
            if lev == Level.L2_SUMMARY:
                return JSONResponse(
                    {
                        "error": f"L2_SUMMARY is not supported for atom {aid}",
                        "code": "unsupported_level",
                    },
                    400,
                )

        atom_map = {a.atom_id: a for a in review.atoms}
        for aid, lev in effective.items():
            atom = atom_map.get(aid)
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


def _serialize_atom(a) -> dict:
    return {
        "atom_id": a.atom_id,
        "content_hash": a.content_hash,
        "kind": a.kind,
        "position": a.position,
        "json_paths": list(a.json_paths),
        "tokens": a.tokens,
        "available_levels": sorted(lev.name for lev in a.available_levels),
        "summary_l1": a.summary_l1,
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


def _derive_conversations(store) -> list[dict]:
    from ctxpress.proxy.formats.detector import get_format
    from ctxpress.proxy.session import classify_request, extract_task_lineage

    sessions = store.list_sessions()

    sess_meta: list[dict] = []
    sess_all_raws: dict[str, list[dict]] = {}
    for s in sessions:
        request_kind = "unknown"
        content_key = ""
        raw = None
        if s.turns:
            latest_turn = s.turns[-1]
            raw = _get_raw_request(store, latest_turn.request_id)
        if raw:
            fmt = get_format(s.format)
            if fmt:
                request_kind, content_key = classify_request(raw, fmt)
        if request_kind == "unknown":
            content_key = f"__sid__{s.session_id}"

        all_raws: list[dict] = []
        for t in s.turns:
            r = _get_raw_request(store, t.request_id)
            if r:
                all_raws.append(r)
        if all_raws:
            sess_all_raws[s.session_id] = all_raws

        last_turn_obj = None
        if s.turns:
            t = s.turns[-1]
            last_turn_obj = {
                "request_id": t.request_id,
                "input_tokens": t.usage.input_tokens if t.usage else 0,
                "output_tokens": t.usage.output_tokens if t.usage else 0,
                "cache_hit_ratio": t.usage.cache_hit_ratio if t.usage else 0.0,
            }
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
                "last_turn": last_turn_obj,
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
    for gk, members in groups.items():
        for m in members:
            raws = sess_all_raws.get(m["session_id"], [])
            for raw in raws:
                task_keys = extract_task_lineage(raw)
                for prompt_key in task_keys:
                    candidate_gks = child_candidates.get(prompt_key)
                    if not candidate_gks:
                        continue
                    filtered = [c for c in candidate_gks if c != gk]
                    if len(filtered) == 1:
                        dsu.union(gk, filtered[0])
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
                            dsu.union(gk, exact_model[0])

    merged: dict[str, list[dict]] = {}
    for gk, members in groups.items():
        root = dsu.find(gk)
        merged.setdefault(root, []).extend(members)

    conversations = []
    for root_key, members in merged.items():
        members.sort(key=lambda m: m["first_seen"])
        total_turns = sum(m["turn_count"] for m in members)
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
                        "last_turn": m["last_turn"],
                    }
                    for m in members
                ],
                "total_turns": total_turns,
                "model": model,
                "first_seen": first_seen,
                "last_seen": last_seen,
                "is_auxiliary_only": main_session_id is None,
                "last_turn": last_turn,
            }
        )

    conversations.sort(key=lambda c: c["last_seen"], reverse=True)
    return conversations
