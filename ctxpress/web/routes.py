"""REST API routes for the Web UI backend."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ctxpress.config import Config
from ctxpress.observe.bus import EventBus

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


def register_api_routes(app, bus: EventBus, store) -> None:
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
                    return {
                        "turn_id": t.request_id,
                        "session_id": sess.session_id,
                        "turn_index": sess.turns.index(t) if t in sess.turns else 0,
                        "format": t.format,
                        "model": t.model,
                        "stream": t.is_streaming,
                        "analysis": {
                            "total_tokens": t.analysis.total_tokens,
                            "system_tokens": t.analysis.system_tokens,
                            "tool_definitions_tokens": t.analysis.tool_definitions_tokens,
                            "history_messages_tokens": t.analysis.history_messages_tokens,
                            "current_message_tokens": t.analysis.current_message_tokens,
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
        for sess in store.list_sessions():
            for t in sess.turns:
                if t.request_id == turn_id:
                    turn = t
                    break
            if turn:
                break
        if turn is None:
            return JSONResponse({"error": "turn not found", "code": "not_found"}, 404)
        raw = _get_raw_request(store, turn_id)
        messages = []
        if raw:
            messages = _extract_messages(raw)
        return {
            "turn_id": turn_id,
            "system": {
                "tokens": turn.analysis.system_tokens,
                "preview": "",
                "cache_control": None,
            },
            "tools": [],
            "messages": messages,
            "current_message_index": max(0, len(messages) - 1),
        }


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
    if not hasattr(store, "_sqlite"):
        return None
    try:
        row = store._sqlite._conn.execute(
            "SELECT raw_request_json FROM canonical_turns WHERE turn_id = ?",
            (turn_id,),
        ).fetchone()
        if row and row[0]:
            return json.loads(row[0])
    except Exception:
        pass
    return None


def _extract_messages(raw: dict) -> list[dict]:
    msgs = raw.get("messages", [])
    result = []
    for i, m in enumerate(msgs):
        full = ""
        content = m.get("content", "")
        if isinstance(content, str):
            full = content
        elif isinstance(content, list):
            texts = [
                b.get("text", "")
                for b in content
                if isinstance(b, dict) and b.get("type") == "text"
            ]
            full = " ".join(texts)
        result.append(
            {
                "index": i,
                "role": m.get("role", ""),
                "tokens": 0,
                "preview": full[:200],
                "content": full,
                "cache_control": m.get("cache_control"),
            }
        )
    return result


_START_TIME = time.time()
