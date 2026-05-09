"""WebSocket endpoint for live event streaming."""

from __future__ import annotations

import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ctxpress.observe.bus import EventBus
from ctxpress.version import __version__
from ctxpress.web.notify import WebSocketBroadcaster

_log = logging.getLogger(__name__)

router = APIRouter()


def register_ws_routes(app, bus: EventBus, broadcaster: WebSocketBroadcaster) -> None:
    @app.websocket("/_ws/events")
    async def ws_events(ws: WebSocket) -> None:
        await ws.accept()
        sub_id, q = broadcaster.subscribe()
        try:
            hello = broadcaster.make_hello(sub_id, __version__)
            await ws.send_json(hello)
            await broadcaster.client_loop(sub_id, q, ws.send_json)
        except WebSocketDisconnect:
            pass
        except Exception:
            _log.debug("ws error", exc_info=True)
        finally:
            broadcaster.unsubscribe(sub_id)

    app.include_router(router)
