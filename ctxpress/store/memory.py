"""In-memory session/turn record store.

Subscribes to RequestStart / RequestEnd events from the bus and folds them
into a per-session timeline. The TUI reads from this store rather than from
the bus directly — the bus is fire-and-forget, the store is queryable state.
"""

from __future__ import annotations

import logging
import time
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
        self._forwarded_payloads: dict[str, dict] = {}
        self._feedback_events: dict[str, object] = {}
        self._summary_artifacts: dict[str, object] = {}
        self._semantic_candidates: dict[str, object] = {}
        self._semantic_blocks: dict[str, object] = {}
        self._fact_records: dict[str, object] = {}
        self._fact_links: dict[str, object] = {}
        self._saved_recipes: dict[str, object] = {}
        self._staged_plans: dict[str, object] = {}
        self._event_retrieval_indexes: dict[str, object] = {}
        self._segments_by_session: dict[str, list[object]] = {}
        self._semantic_units_by_session: dict[str, list[object]] = {}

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

    def write_forwarded_payload(
        self,
        *,
        request_id: str,
        session_id: str | None,
        provider_format: str,
        payload: object | None,
        body_bytes: int,
        payload_hash: str,
        source: str,
        created_at: float | None = None,
    ) -> None:
        self._forwarded_payloads[request_id] = {
            "request_id": request_id,
            "session_id": session_id,
            "provider_format": provider_format,
            "payload": payload,
            "body_bytes": int(body_bytes),
            "payload_hash": payload_hash,
            "source": source,
            "scrubbed": False,
            "created_at": created_at or time.time(),
        }

    def get_forwarded_payload(self, request_id: str) -> dict | None:
        record = self._forwarded_payloads.get(request_id)
        return dict(record) if record is not None else None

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
        self._forwarded_payloads.clear()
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
        self._forwarded_payloads = {
            k: v for k, v in self._forwarded_payloads.items() if k not in rid_set
        }
        session_set = set(session_ids)
        self._feedback_events = _drop_by_session(self._feedback_events, session_set)
        self._summary_artifacts = _drop_by_session(self._summary_artifacts, session_set)
        self._semantic_candidates = _drop_by_session(self._semantic_candidates, session_set)
        self._semantic_blocks = _drop_by_session(self._semantic_blocks, session_set)
        dropped_fact_ids = {
            str(getattr(fact, "fact_id", ""))
            for fact in self._fact_records.values()
            if getattr(fact, "session_id", None) in session_set
        }
        self._fact_records = _drop_by_session(self._fact_records, session_set)
        if dropped_fact_ids:
            self._fact_links = {
                key: link
                for key, link in self._fact_links.items()
                if getattr(link, "source_fact_id", None) not in dropped_fact_ids
                and getattr(link, "target_fact_id", None) not in dropped_fact_ids
            }
        self._saved_recipes = _drop_by_session(self._saved_recipes, session_set)
        self._staged_plans = _drop_by_session(self._staged_plans, session_set)
        self._event_retrieval_indexes = {
            key: value
            for key, value in self._event_retrieval_indexes.items()
            if getattr(value, "session_id", None) not in session_set
        }
        for session_id in session_ids:
            self._segments_by_session.pop(session_id, None)

    # ---------------------------------------------------- feedback artifacts

    def write_feedback_event(self, event) -> None:
        event_id = getattr(event, "event_id", "")
        if event_id:
            self._feedback_events[str(event_id)] = event

    def list_feedback_events(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        target_id: str | None = None,
        event_type: str | None = None,
    ) -> list:
        return _filter_artifacts(
            self._feedback_events.values(),
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            target_id=target_id,
            event_type=event_type,
            sort_field="created_at",
        )

    def write_summary_artifact(self, artifact) -> None:
        summary_id = getattr(artifact, "summary_id", "")
        if summary_id:
            self._summary_artifacts[str(summary_id)] = artifact

    def list_summary_artifacts(
        self,
        *,
        target_block_id: str | None = None,
        content_hash: str | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = None,
    ) -> list:
        return _filter_artifacts(
            self._summary_artifacts.values(),
            target_block_id=target_block_id,
            content_hash=content_hash,
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            status=status,
            sort_field="updated_at",
        )

    def get_effective_summary_artifact(self, target_block_id: str, content_hash: str):
        for artifact in self.list_summary_artifacts(
            target_block_id=target_block_id,
            content_hash=content_hash,
        ):
            if _is_effective_human_summary(artifact):
                return artifact
        return None

    def get_effective_summary_for_atom(self, atom_id: str, content_hash: str):
        direct = self.get_effective_summary_artifact(atom_id, content_hash)
        if direct is not None:
            return direct
        for artifact in self.list_summary_artifacts(content_hash=content_hash, status="active"):
            if _is_effective_human_summary(artifact) and tuple(
                getattr(artifact, "resolved_atom_ids", ())
            ) == (atom_id,):
                return artifact
        return None

    def get_segments(self, session_id: str):
        return list(self._segments_by_session.get(session_id, ()))

    def write_segments(self, session_id: str, segments) -> None:
        self._segments_by_session[session_id] = list(segments)

    def put_segments(self, segments) -> None:
        segment_list = list(segments)
        if not segment_list:
            return
        self.write_segments(getattr(segment_list[0], "session_id", ""), segment_list)

    def get_semantic_units(self, session_id: str):
        return list(self._semantic_units_by_session.get(session_id, ()))

    def write_semantic_units(self, session_id: str, units) -> None:
        self._semantic_units_by_session[session_id] = list(units)

    def write_semantic_candidate(self, candidate) -> None:
        candidate_id = getattr(candidate, "candidate_id", "")
        if candidate_id:
            self._semantic_candidates[str(candidate_id)] = candidate

    def get_semantic_candidate(self, candidate_id: str):
        return self._semantic_candidates.get(candidate_id)

    def list_semantic_candidates(
        self,
        *,
        target_block_id: str | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        state: str | None = None,
    ) -> list:
        return _filter_artifacts(
            self._semantic_candidates.values(),
            target_block_id=target_block_id,
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            state=state,
            sort_field="updated_at",
        )

    def write_semantic_block(self, block) -> None:
        block_id = getattr(block, "block_id", "")
        if block_id:
            self._semantic_blocks[str(block_id)] = block

    def list_semantic_blocks(
        self,
        *,
        conversation_id: str | None = None,
        session_id: str | None = None,
        status: str | None = "active",
    ) -> list:
        return _filter_artifacts(
            self._semantic_blocks.values(),
            conversation_id=conversation_id,
            session_id=session_id,
            status=status,
            sort_field="updated_at",
        )

    def write_fact_record(self, fact) -> None:
        fact_id = getattr(fact, "fact_id", "")
        if fact_id:
            self._fact_records[str(fact_id)] = fact

    def get_fact_record(self, fact_id: str):
        return self._fact_records.get(fact_id)

    def list_fact_records(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = None,
        source_segment_id: str | None = None,
    ) -> list:
        return _filter_artifacts(
            self._fact_records.values(),
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            status=status,
            source_segment_id=source_segment_id,
            sort_field="updated_at",
        )

    def write_fact_link(self, link) -> None:
        link_id = getattr(link, "link_id", "")
        if link_id:
            self._fact_links[str(link_id)] = link

    def list_fact_links(
        self,
        *,
        source_fact_id: str | None = None,
        target_fact_id: str | None = None,
        relation: str | None = None,
    ) -> list:
        return _filter_artifacts(
            self._fact_links.values(),
            source_fact_id=source_fact_id,
            target_fact_id=target_fact_id,
            relation=relation,
            sort_field="created_at",
        )

    def write_saved_recipe(self, recipe) -> None:
        saved_recipe_id = getattr(recipe, "saved_recipe_id", "")
        if saved_recipe_id:
            self._saved_recipes[str(saved_recipe_id)] = recipe

    def list_saved_recipes(
        self,
        *,
        scope: str | None = None,
        status: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
    ) -> list:
        return _filter_artifacts(
            self._saved_recipes.values(),
            scope=scope,
            status=status,
            session_id=session_id,
            conversation_id=conversation_id,
            sort_field="updated_at",
        )

    def write_staged_plan(self, plan) -> None:
        staged_plan_id = getattr(plan, "staged_plan_id", "")
        if staged_plan_id:
            self._staged_plans[str(staged_plan_id)] = plan

    def get_staged_plan(self, staged_plan_id: str):
        return self._staged_plans.get(staged_plan_id)

    def list_staged_plans(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = None,
    ) -> list:
        return _filter_artifacts(
            self._staged_plans.values(),
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            status=status,
            sort_field="created_at",
        )

    def set_staged_plan_status(self, staged_plan_id: str, status: str) -> None:
        plan = self._staged_plans.get(staged_plan_id)
        if plan is None:
            return
        import dataclasses

        self._staged_plans[staged_plan_id] = dataclasses.replace(plan, status=status)

    def write_event_retrieval_index(self, index) -> None:
        event_id = getattr(index, "event_id", "")
        if event_id:
            self._event_retrieval_indexes[str(event_id)] = index

    def get_event_retrieval_index(self, event_id: str):
        return self._event_retrieval_indexes.get(event_id)

    def list_event_retrieval_indexes(self, session_id: str | None = None) -> list:
        rows = list(self._event_retrieval_indexes.values())
        if session_id is not None:
            rows = [row for row in rows if getattr(row, "session_id", session_id) == session_id]
        return sorted(rows, key=lambda row: getattr(row, "updated_at", 0.0) or 0.0, reverse=True)


def _filter_artifacts(artifacts, *, sort_field: str, **filters) -> list:
    rows = []
    for artifact in artifacts:
        include = True
        for key, expected in filters.items():
            if expected is None:
                continue
            if getattr(artifact, key, None) != expected:
                include = False
                break
        if include:
            rows.append(artifact)
    return sorted(rows, key=lambda item: getattr(item, sort_field, 0.0) or 0.0, reverse=True)


def _drop_by_session(artifacts: dict[str, object], session_ids: set[str]) -> dict[str, object]:
    return {
        key: value
        for key, value in artifacts.items()
        if getattr(value, "session_id", None) not in session_ids
    }


def _is_effective_human_summary(artifact) -> bool:
    return (
        getattr(artifact, "source", None) == "human"
        and getattr(artifact, "trust_level", None) == "human_verified"
        and getattr(artifact, "status", None) == "active"
        and getattr(artifact, "freshness", None) == "fresh"
    )
