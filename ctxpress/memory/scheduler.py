"""Background RequestEnd scheduler for MemoryEvent construction."""

from __future__ import annotations

import asyncio
import logging

from ctxpress.memory.segmentation import MemoryEventBuilder
from ctxpress.observe.events import RequestEnd, RequestStart
from ctxpress.observe.stage_log import log_stage, stage_started_at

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
        if _is_auxiliary_request(start):
            log_stage(
                pipeline="memory",
                stage="memory_build",
                status="skipped",
                request_id=event.request_id,
                session_id=start.session_id,
                reason="auxiliary_request",
                status_code=event.status_code,
            )
            return
        if event.error is not None or event.status_code >= 400:
            log_stage(
                pipeline="memory",
                stage="memory_build",
                status="skipped",
                request_id=event.request_id,
                session_id=start.session_id,
                reason=event.error or f"http_{event.status_code}",
                status_code=event.status_code,
            )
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

    def schedule_session(self, session_id: str) -> bool:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        self._schedule(loop, session_id)
        return True

    def _schedule(self, loop: asyncio.AbstractEventLoop, session_id: str) -> None:
        task = self._tasks.get(session_id)
        if task is not None and not task.done():
            self._pending.add(session_id)
            log_stage(
                pipeline="memory",
                stage="memory_build",
                status="queued",
                session_id=session_id,
                reason="build_already_running",
            )
            return
        log_stage(
            pipeline="memory",
            stage="memory_build",
            status="scheduled",
            session_id=session_id,
        )
        task = loop.create_task(self._run(session_id))
        self._tasks[session_id] = task
        task.add_done_callback(lambda _done, sid=session_id: self._done(sid))

    async def _run(self, session_id: str) -> None:
        started = stage_started_at()
        log_stage(
            pipeline="memory",
            stage="memory_build",
            status="start",
            session_id=session_id,
        )
        try:
            if hasattr(self.builder.store, "flush"):
                await asyncio.to_thread(self.builder.store.flush)
            result = await self.builder.process_session(session_id)
            log_stage(
                pipeline="memory",
                stage="memory_build",
                status="ok",
                session_id=session_id,
                started_at=started,
                event_count=len(result.events),
                signal_count=len(result.signals),
                boundary_candidate_count=len(result.candidates),
                boundary_decision_count=len(result.decisions),
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            _log.exception("memory event construction failed for session_id=%s", session_id)
            log_stage(
                pipeline="memory",
                stage="memory_build",
                status="error",
                session_id=session_id,
                started_at=started,
            )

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


def _is_auxiliary_request(start: RequestStart) -> bool:
    if not isinstance(start.raw_body, dict):
        return False
    try:
        from ctxpress.proxy.formats import get_format
        from ctxpress.proxy.session import classify_request

        fmt = get_format(start.format)
        if fmt is None:
            return False
        request_kind, _content_key = classify_request(start.raw_body, fmt)
        return request_kind == "auxiliary"
    except Exception:
        _log.debug("memory scheduler request classification failed", exc_info=True)
        return False
