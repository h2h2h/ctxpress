"""Background RequestEnd scheduler for MemoryEvent construction."""

from __future__ import annotations

import asyncio
import logging

from ctxpress.memory.segmentation import MemoryEventBuilder
from ctxpress.observe.events import RequestEnd, RequestStart

_log = logging.getLogger(__name__)


class MemoryEventScheduler:
    def __init__(self, builder: MemoryEventBuilder) -> None:
        self.builder = builder
        self._starts: dict[str, RequestStart] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._pending: set[str] = set()

    def handle_event(self, event) -> None:
        if isinstance(event, RequestStart):
            self._starts[event.request_id] = event
            return
        if not isinstance(event, RequestEnd):
            return
        start = self._starts.pop(event.request_id, None)
        if start is None:
            return
        if event.error is not None or event.status_code >= 400:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._schedule(loop, start.session_id)

    async def aclose(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()
        self._pending.clear()

    async def wait_idle(self, session_id: str, *, timeout_s: float) -> bool:
        deadline = asyncio.get_running_loop().time() + timeout_s
        while True:
            task = self._tasks.get(session_id)
            if (task is None or task.done()) and session_id not in self._pending:
                return True
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return False
            if task is None or task.done():
                await asyncio.sleep(min(0.05, remaining))
                continue
            done, _pending = await asyncio.wait({task}, timeout=min(0.05, remaining))
            if done:
                await asyncio.gather(*done, return_exceptions=True)

    def _schedule(self, loop: asyncio.AbstractEventLoop, session_id: str) -> None:
        task = self._tasks.get(session_id)
        if task is not None and not task.done():
            self._pending.add(session_id)
            return
        task = loop.create_task(self._run(session_id))
        self._tasks[session_id] = task
        task.add_done_callback(lambda _done, sid=session_id: self._done(sid))

    async def _run(self, session_id: str) -> None:
        try:
            if hasattr(self.builder.store, "flush"):
                await asyncio.to_thread(self.builder.store.flush)
            await self.builder.process_session(session_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            _log.exception("memory event construction failed for session_id=%s", session_id)

    def _done(self, session_id: str) -> None:
        self._tasks.pop(session_id, None)
        if session_id not in self._pending:
            return
        self._pending.remove(session_id)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._schedule(loop, session_id)
