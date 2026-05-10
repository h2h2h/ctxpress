"""In-process pub/sub event bus.

Designed to be:
  * Non-blocking on the producer side (proxy must never wait for TUI).
  * Bounded per asyncio subscriber — slow consumers drop events instead of OOM.
  * Lock-free for emit (asyncio is single-threaded per loop).

Two subscription styles:
  * `subscribe()` returns an `asyncio.Queue[Event]` for in-loop async consumers
    (the TUI bridge in cli.py).
  * `add_callback(fn)` registers a synchronous callable invoked inline on emit
    — useful for thread-foreign consumers (tests, future SQLite persistor).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from ctxpress.observe.events import Event

_log = logging.getLogger(__name__)


class EventBus:
    def __init__(self) -> None:
        self._subscribers: list[asyncio.Queue[Event]] = []
        self._callbacks: list[Callable[[Event], None]] = []
        self._dropped: int = 0

    def subscribe(self, maxsize: int = 256) -> asyncio.Queue[Event]:
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize=maxsize)
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[Event]) -> None:
        try:
            self._subscribers.remove(q)
        except ValueError:
            pass

    def add_callback(self, cb: Callable[[Event], None]) -> None:
        self._callbacks.append(cb)

    def remove_callback(self, cb: Callable[[Event], None]) -> None:
        try:
            self._callbacks.remove(cb)
        except ValueError:
            pass

    def emit(self, event: Event) -> None:
        for q in self._subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                self._dropped += 1
                if self._dropped % 100 == 1:
                    _log.warning(
                        "event bus subscriber dropped events (total dropped=%d)",
                        self._dropped,
                    )
        for cb in self._callbacks:
            try:
                cb(event)
            except Exception:  # noqa: BLE001
                _log.exception("event bus callback raised")

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    @property
    def dropped_count(self) -> int:
        return self._dropped
