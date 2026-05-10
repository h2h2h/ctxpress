"""Bridges EventBus events to connected WebSocket clients."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid

from ctxpress.observe.events import Event

_log = logging.getLogger(__name__)


class WebSocketBroadcaster:
    def __init__(self, heartbeat_s: float = 30.0) -> None:
        self._clients: dict[str, asyncio.Queue[dict]] = {}
        self._heartbeat_s = heartbeat_s

    def subscribe(self) -> tuple[str, asyncio.Queue[dict]]:
        sub_id = f"sub_{uuid.uuid4().hex[:8]}"
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=512)
        self._clients[sub_id] = q
        return sub_id, q

    def unsubscribe(self, sub_id: str) -> None:
        self._clients.pop(sub_id, None)

    def broadcast(self, event: Event) -> None:
        import dataclasses

        msg = {
            "type": type(event).__name__,
            "data": _strip_raw_body(dataclasses.asdict(event)),
        }
        dropped = 0
        for q in list(self._clients.values()):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                dropped += 1
        if dropped:
            _log.debug("dropped %d ws client messages (queue full)", dropped)

    def make_hello(self, sub_id: str, version: str) -> dict:
        return {"type": "hello", "data": {"server_version": version, "subscriber_id": sub_id}}

    def make_heartbeat(self) -> dict:
        return {"type": "heartbeat", "data": {"timestamp": time.time()}}

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def client_loop(self, sub_id: str, q: asyncio.Queue[dict], ws_send) -> None:
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=self._heartbeat_s)
                except TimeoutError:
                    msg = self.make_heartbeat()
                await ws_send(msg)
        except asyncio.CancelledError:
            pass
        except Exception:
            _log.debug("ws client loop exited", exc_info=True)
        finally:
            self.unsubscribe(sub_id)


def _strip_raw_body(d: dict) -> dict:
    d.pop("raw_body", None)
    return d
