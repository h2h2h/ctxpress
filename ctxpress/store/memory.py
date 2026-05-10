"""In-memory session/turn record store.

Subscribes to RequestStart / RequestEnd events from the bus and folds them
into a per-session timeline. The TUI reads from this store rather than from
the bus directly — the bus is fire-and-forget, the store is queryable state.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field

from ctxpress.observe.events import (
    Event,
    PayloadAnalysis,
    RequestEnd,
    RequestStart,
    TokenUsage,
)

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TurnRecord:
    request_id: str
    timestamp: float
    duration_ms: float
    model: str
    format: str
    upstream_url: str
    is_streaming: bool
    analysis: PayloadAnalysis
    usage: TokenUsage | None
    status_code: int
    response_chars: int
    response_preview: str
    error: str | None


@dataclass
class SessionState:
    session_id: str
    first_seen: float
    last_seen: float
    format: str
    model: str
    turn_count: int = 0
    turns: deque[TurnRecord] = field(default_factory=lambda: deque(maxlen=200))


class MemoryStore:
    def __init__(self, max_turns_per_session: int = 200) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._pending: dict[str, RequestStart] = {}
        self._max_turns = max_turns_per_session
        self._total_requests = 0
        self._untracked_requests = 0
        self._raw_bodies: dict[str, dict] = {}

    # ------------------------------------------------------------ ingestion

    def handle(self, event: Event) -> None:
        if isinstance(event, RequestStart):
            self._on_start(event)
        elif isinstance(event, RequestEnd):
            self._on_end(event)

    def _on_start(self, ev: RequestStart) -> None:
        self._pending[ev.request_id] = ev
        self._total_requests += 1
        if ev.session_id == "untracked":
            self._untracked_requests += 1
        sess = self._sessions.get(ev.session_id)
        if sess is None:
            self._sessions[ev.session_id] = SessionState(
                session_id=ev.session_id,
                first_seen=ev.timestamp,
                last_seen=ev.timestamp,
                format=ev.format,
                model=ev.model,
                turns=deque(maxlen=self._max_turns),
            )

    def _on_end(self, ev: RequestEnd) -> None:
        start = self._pending.pop(ev.request_id, None)
        if start is None:
            _log.debug("RequestEnd without matching start: request_id=%s", ev.request_id)
            return
        sess = self._sessions.get(start.session_id)
        if sess is None:
            sess = SessionState(
                session_id=start.session_id,
                first_seen=start.timestamp,
                last_seen=ev.timestamp,
                format=start.format,
                model=start.model,
                turns=deque(maxlen=self._max_turns),
            )
            self._sessions[start.session_id] = sess
        if start.raw_body is not None:
            self._raw_bodies[start.request_id] = start.raw_body
        # Before appending, check if deque will evict an old turn.
        if len(sess.turns) == sess.turns.maxlen and sess.turns.maxlen > 0:
            evicted = sess.turns[0]
            self._raw_bodies.pop(evicted.request_id, None)
        sess.last_seen = ev.timestamp
        sess.turn_count += 1
        sess.model = start.model or sess.model
        sess.turns.append(
            TurnRecord(
                request_id=start.request_id,
                timestamp=start.timestamp,
                duration_ms=ev.duration_ms,
                model=start.model,
                format=start.format,
                upstream_url=start.upstream_url,
                is_streaming=start.is_streaming,
                analysis=start.payload_analysis,
                usage=ev.usage,
                status_code=ev.status_code,
                response_chars=ev.response_text_chars,
                response_preview=ev.response_preview,
                error=ev.error,
            )
        )

    # ----------------------------------------------------------- accessors

    def get_raw_body(self, request_id: str) -> dict | None:
        return self._raw_bodies.get(request_id)

    def list_sessions(self) -> list[SessionState]:
        # Most recently active first.
        return sorted(
            self._sessions.values(),
            key=lambda s: s.last_seen,
            reverse=True,
        )

    def get_session(self, session_id: str) -> SessionState | None:
        return self._sessions.get(session_id)

    def total_turns(self) -> int:
        return sum(s.turn_count for s in self._sessions.values())

    @property
    def total_requests(self) -> int:
        """Every RequestStart we've seen since process start."""
        return self._total_requests

    @property
    def untracked_requests(self) -> int:
        """Requests we couldn't classify (non-LLM traffic, unknown shape)."""
        return self._untracked_requests

    def all_turns(self) -> Iterable[TurnRecord]:
        for sess in self._sessions.values():
            yield from sess.turns

    def clear(self) -> None:
        self._sessions.clear()
        self._pending.clear()
        self._raw_bodies.clear()
        self._total_requests = 0
        self._untracked_requests = 0

    def delete_sessions(self, session_ids: list[str]) -> None:
        rid_set: set[str] = set()
        for sid in session_ids:
            sess = self._sessions.pop(sid, None)
            if sess is None:
                continue
            for t in sess.turns:
                rid_set.add(t.request_id)
        self._raw_bodies = {k: v for k, v in self._raw_bodies.items() if k not in rid_set}
