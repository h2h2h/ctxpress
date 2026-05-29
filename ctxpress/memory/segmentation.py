"""ES-Mem-style MemoryEvent construction from canonical turns."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import logging
import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ctxpress.config import MemoryRelationConfig, MemorySegmentationConfig
from ctxpress.feedback.model import FactRecord
from ctxpress.memory.canonical_turns import canonical_turn_semantic_hash
from ctxpress.memory.embeddings import (
    EmbeddingProvider,
    gaussian_mutual_information,
    make_embedding_record,
    text_sha256,
)
from ctxpress.memory.facts import (
    ExtractedMemoryFact,
    MEMORY_FACT_FALLBACK_RATIONALE,
    coerce_memory_facts,
    event_fact_record,
    fact_relation,
    turn_fact_record,
    write_fact_with_lifecycle,
)
from ctxpress.memory.lineage import subagent_child_session_ids
from ctxpress.memory.llm import MemoryLLMProvider, MemoryLLMProviderError, memory_llm_log_context
from ctxpress.memory.models import (
    BoundaryAnchor,
    BoundaryCandidate,
    BoundaryDecision,
    CanonicalTurn,
    EmbeddingRecord,
    EventRetrievalIndex,
    EventSummary,
    MemoryEvent,
    RawEventContextRef,
    TurnTopicSignal,
)
from ctxpress.memory.relations import EventRelationDetector

_log = logging.getLogger(__name__)

TOPIC_PROMPT_VERSION = "ctxpress-topic-v3-recurrent"
BOUNDARY_PROMPT_VERSION = "ctxpress-boundary-v2"
SUMMARY_PROMPT_VERSION = "ctxpress-event-summary-v1"
ANCHOR_PROMPT_VERSION = "ctxpress-boundary-anchor-v1"
EVENT_FACTS_PROMPT_VERSION = "ctxpress-event-facts-v1"
MEMORY_LLM_MAX_TOKENS = 1024
EVENT_FACTS_LLM_MAX_TOKENS = 4096

_TOKEN_RE = re.compile(r"[\w./#:-]{2,}", re.UNICODE)
_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "into",
    "ctxpress",
    "request",
    "response",
    "assistant",
    "user",
}
_BOUNDARY_LABELS = {
    "topic_shift",
    "intent_shift",
    "task_shift",
    "new_task",
    "new_goal",
    "different_topic",
    "boundary",
    "unrelated",
    "session_shift",
}
_CONTINUATION_LABELS = {
    "same_topic",
    "continuation",
    "direct_resp",
    "direct_response",
    "follow_up",
    "elaboration",
    "clarification",
    "same_task",
}


@dataclass(frozen=True)
class ProcessedSession:
    session_id: str
    events: tuple[MemoryEvent, ...]
    signals: tuple[TurnTopicSignal, ...]
    candidates: tuple[BoundaryCandidate, ...]
    decisions: tuple[BoundaryDecision, ...]


@dataclass(frozen=True)
class _BoundaryEdgeScore:
    mi_score: float
    mi_boundary_score: float
    keyword_overlap: float
    keyword_boundary_score: float
    hybrid_boundary_score: float


class MemoryEventBuilder:
    """Build topic signals, boundary decisions, and MemoryEvents.

    The pipeline is intentionally offline/background-friendly:
    canonical turns are the input unit; embeddings gate candidate boundaries;
    LLM calls refine only low-coherence candidates and generate compact event
    artifacts.
    """

    def __init__(
        self,
        *,
        store,
        embedding_provider: EmbeddingProvider,
        llm_provider: MemoryLLMProvider | None,
        segmentation: MemorySegmentationConfig | None = None,
        relations: MemoryRelationConfig | None = None,
        clock=None,
    ) -> None:
        self.store = store
        self.embedding_provider = embedding_provider
        self.llm_provider = llm_provider
        self.segmentation = segmentation or MemorySegmentationConfig()
        self.relations = relations or MemoryRelationConfig()
        self.relation_detector = EventRelationDetector(
            store=store,
            llm_provider=llm_provider,
            config=self.relations,
            clock=clock,
        )
        self._clock = clock or time.time

    async def process_turn(self, turn_id: str) -> ProcessedSession | None:
        if not hasattr(self.store, "get_canonical_turn"):
            return None
        turn = self.store.get_canonical_turn(turn_id)
        if turn is None:
            return None
        return await self.process_session(turn.session_id)

    async def process_session(self, session_id: str) -> ProcessedSession:
        if not _store_supports_memory_events(self.store):
            return ProcessedSession(session_id, (), (), (), ())
        if hasattr(self.store, "flush"):
            await asyncio.to_thread(self.store.flush)
        child_session_ids = self._archive_subagent_child_events()
        if session_id in child_session_ids:
            return ProcessedSession(session_id, (), (), (), ())
        with memory_llm_log_context(session_id=session_id):
            turns = tuple(
                turn
                for turn in (self.store.list_canonical_turns(session_id) or ())
                if _turn_is_closed(turn)
            )
            turns = _dedupe_equivalent_turns(turns)
            if not turns:
                return ProcessedSession(session_id, (), (), (), ())
            all_closed_turns = turns
            preserved_closed_events: tuple[MemoryEvent, ...] = ()
            preserved_closed_turn_ids: set[str] = set()
            if (
                self.segmentation.closed_event_policy == "stable"
                and not self.segmentation.allow_runtime_closed_event_repair
            ):
                preserved_closed_events = _active_closed_events(
                    self.store,
                    session_id,
                )
                preserved_closed_turn_ids = _event_turn_id_set(
                    self.store,
                    preserved_closed_events,
                )
                if preserved_closed_turn_ids:
                    turns = tuple(
                        turn for turn in turns if turn.turn_id not in preserved_closed_turn_ids
                    )
                if not turns:
                    return ProcessedSession(
                        session_id,
                        tuple(
                            event
                            for event in self.store.list_memory_events(session_id)
                            if getattr(event, "lifecycle_state", "active") == "active"
                        ),
                        (),
                        (),
                        (),
                    )

            previous_turns = _previous_turn_by_turn_id(all_closed_turns)
            existing_signals = _latest_signal_by_turn(self.store.list_turn_topic_signals(session_id))
            signal_by_turn = dict(existing_signals)
            signals: list[TurnTopicSignal] = []
            for turn in turns:
                previous_turn = previous_turns.get(turn.turn_id)
                previous_signal = (
                    signal_by_turn.get(previous_turn.turn_id) if previous_turn is not None else None
                )
                if previous_turn is not None and not _signal_matches_turn(
                    previous_signal,
                    previous_turn,
                    self.store,
                ):
                    previous_signal = None
                signal = existing_signals.get(turn.turn_id)
                if not _signal_matches_turn(signal, turn, self.store):
                    signal = await self._extract_topic_signal(
                        turn,
                        previous_turn=previous_turn,
                        previous_signal=previous_signal,
                    )
                    self.store.write_turn_topic_signal(signal)
                signal_by_turn[turn.turn_id] = signal
                signals.append(signal)

            candidates, decisions, boundary_right_turns = await self._decide_boundaries(
                session_id=session_id,
                turns=turns,
                signals=tuple(signals),
            )
            events = await self._write_events(
                session_id=session_id,
                turns=turns,
                boundary_right_turns=boundary_right_turns,
                preserve_events=preserved_closed_events,
            )
            return ProcessedSession(
                session_id=session_id,
                events=tuple(events),
                signals=tuple(signals),
                candidates=tuple(candidates),
                decisions=tuple(decisions),
            )

    def _archive_subagent_child_events(self) -> set[str]:
        try:
            child_ids = subagent_child_session_ids(self.store)
        except Exception:
            _log.debug("subagent lineage scan failed", exc_info=True)
            return set()
        if not child_ids or not hasattr(self.store, "list_memory_events"):
            return child_ids
        now = self._clock()
        for child_id in sorted(child_ids):
            try:
                events = tuple(self.store.list_memory_events(child_id) or ())
            except Exception:
                _log.debug("failed to list child memory events for %s", child_id, exc_info=True)
                continue
            for event in events:
                if getattr(event, "lifecycle_state", "active") != "active":
                    continue
                try:
                    self.store.write_memory_event(
                        dataclasses.replace(
                            event,
                            status="superseded",
                            lifecycle_state="archived",
                            updated_at=now,
                        )
                    )
                except Exception:
                    _log.debug(
                        "failed to archive subagent memory event %s",
                        getattr(event, "event_id", "?"),
                        exc_info=True,
                    )
        return child_ids

    async def _extract_topic_signal(
        self,
        turn: CanonicalTurn,
        *,
        previous_turn: CanonicalTurn | None = None,
        previous_signal: TurnTopicSignal | None = None,
    ) -> TurnTopicSignal:
        topic = ""
        keywords: tuple[str, ...] = ()
        extracted_facts = ()
        llm_attempted = False
        llm_failed = False
        llm_keys: tuple[str, ...] = ()
        if _should_use_llm(self.llm_provider):
            llm_attempted = True
            prompt = _render_topic_prompt(
                turn,
                self.segmentation.max_prompt_chars,
                previous_turn=previous_turn,
                previous_signal=previous_signal,
            )
            try:
                with memory_llm_log_context(turn_id=turn.turn_id):
                    data = await self.llm_provider.complete_json(
                        prompt,
                        system=(
                            "Extract compact topic signals for ctxpress memory segmentation. "
                            "Return only JSON."
                        ),
                        max_tokens=MEMORY_LLM_MAX_TOKENS,
                    )
                llm_keys = tuple(sorted(str(key) for key in data))
                topic = _string(data.get("topic"))[:240]
                keywords = _keywords(data.get("keywords"))
                extracted_facts = coerce_memory_facts(data.get("facts"), limit=8)
            except MemoryLLMProviderError as exc:
                llm_failed = True
                _log.info(
                    "topic signal LLM extraction failed; using deterministic fallback error=%s",
                    exc,
                )
                _log.debug("topic signal LLM extraction failed", exc_info=True)
        if llm_attempted and not llm_failed and not topic:
            _log.info(
                "topic signal LLM returned no topic; using deterministic fallback keys=%s",
                list(llm_keys),
            )
        if not topic:
            topic, keywords = _fallback_topic(turn)
        if extracted_facts:
            self._write_turn_facts(turn, extracted_facts)
        topic_text = _topic_text(topic, keywords)
        embedding_ref = await self._embed_and_store(topic_text)
        return TurnTopicSignal(
            signal_id=f"signal:{turn.turn_id}",
            turn_id=turn.turn_id,
            topic=topic,
            keywords=keywords,
            topic_text=topic_text,
            embedding_ref=embedding_ref,
            extractor_model=_provider_model_key(self.llm_provider, fallback="deterministic"),
            prompt_version=TOPIC_PROMPT_VERSION,
            content_hash=turn.content_hash,
            created_at=self._clock(),
        )

    async def _decide_boundaries(
        self,
        *,
        session_id: str,
        turns: Sequence[CanonicalTurn],
        signals: Sequence[TurnTopicSignal],
    ) -> tuple[list[BoundaryCandidate], list[BoundaryDecision], set[str]]:
        if len(turns) <= 1:
            return [], [], set()

        vectors = [self._embedding_vector(signal.embedding_ref) for signal in signals]
        mi_scores = [
            gaussian_mutual_information(vectors[i - 1], vectors[i])
            for i in range(1, len(vectors))
        ]
        edge_scores = _boundary_edge_scores(mi_scores, signals, self.segmentation)
        sticky_candidates, sticky_decisions = self._sticky_accepted_boundaries(
            session_id=session_id,
            turns=turns,
        )
        sticky_candidate_ids = set(sticky_candidates)
        selected_candidate_ids, threshold = _top_hybrid_boundary_candidate_ids(
            session_id=session_id,
            turns=turns,
            edge_scores=edge_scores,
            top_fraction=self.segmentation.mi_quantile,
            exclude_candidate_ids=sticky_candidate_ids,
        )
        expected_candidate_ids: set[str] = set()
        candidates: list[BoundaryCandidate] = []
        decisions: list[BoundaryDecision] = []
        boundary_right_turns: set[str] = set()

        for index, edge_score in enumerate(edge_scores, start=1):
            left = turns[index - 1]
            right = turns[index]
            candidate_id = _candidate_id(session_id, left.turn_id, right.turn_id)
            sticky = candidate_id in sticky_candidate_ids
            selected_for_llm = candidate_id in selected_candidate_ids
            selected = sticky or selected_for_llm
            _log.info(
                "boundary hybrid edge score session_id=%s left_turn_id=%s right_turn_id=%s "
                "selected=%s sticky=%s top_fraction=%.3f hybrid_threshold=%.6f "
                "mi_score=%.6f mi_boundary_score=%.6f keyword_overlap=%.6f "
                "keyword_boundary_score=%.6f hybrid_boundary_score=%.6f "
                "hybrid_mi_weight=%.3f hybrid_keyword_weight=%.3f",
                session_id,
                left.turn_id,
                right.turn_id,
                selected,
                sticky,
                self.segmentation.mi_quantile,
                threshold,
                edge_score.mi_score,
                edge_score.mi_boundary_score,
                edge_score.keyword_overlap,
                edge_score.keyword_boundary_score,
                edge_score.hybrid_boundary_score,
                self.segmentation.hybrid_mi_weight,
                self.segmentation.hybrid_keyword_weight,
            )
            if sticky:
                expected_candidate_ids.add(candidate_id)
                candidate = sticky_candidates[candidate_id]
                decision = sticky_decisions[candidate_id]
                if candidate.state != "accepted":
                    candidate = dataclasses.replace(candidate, state="accepted")
                    self.store.write_boundary_candidate(candidate)
                candidates.append(candidate)
                decisions.append(decision)
                boundary_right_turns.add(right.turn_id)
                continue
            if not selected_for_llm:
                continue
            expected_candidate_ids.add(candidate_id)
            candidate = BoundaryCandidate(
                candidate_id=candidate_id,
                session_id=session_id,
                left_turn_id=left.turn_id,
                right_turn_id=right.turn_id,
                mi_score=edge_score.mi_score,
                quantile_threshold=threshold,
                candidate_reason="hybrid_boundary_score",
                created_at=self._clock(),
            )
            decision = await self._boundary_decision(
                candidate=candidate,
                left=left,
                right=right,
                left_signal=signals[index - 1],
                right_signal=signals[index],
            )
            candidate = dataclasses.replace(
                candidate,
                state="accepted" if decision.accepted else "rejected",
            )
            self.store.write_boundary_candidate(candidate)
            self.store.write_boundary_decision(decision)
            candidates.append(candidate)
            decisions.append(decision)
            if decision.accepted:
                boundary_right_turns.add(right.turn_id)

        self._supersede_stale_candidates(session_id, expected_candidate_ids)
        return candidates, decisions, boundary_right_turns

    async def _boundary_decision(
        self,
        *,
        candidate: BoundaryCandidate,
        left: CanonicalTurn,
        right: CanonicalTurn,
        left_signal: TurnTopicSignal,
        right_signal: TurnTopicSignal,
    ) -> BoundaryDecision:
        decision_id = _decision_id(candidate.candidate_id)
        existing = self.store.get_boundary_decision(decision_id)
        if existing is not None and existing.prompt_version == BOUNDARY_PROMPT_VERSION:
            return existing

        high_label = "Same_Topic"
        high_prob = 0.5
        low_label = "Continuation"
        low_prob = 0.5
        boundary_probability: float | None = None
        llm_keys: tuple[str, ...] = ()

        if _should_use_llm(self.llm_provider):
            prompt = _render_boundary_prompt(
                candidate=candidate,
                left=left,
                right=right,
                left_signal=left_signal,
                right_signal=right_signal,
                max_chars=self.segmentation.max_prompt_chars,
            )
            try:
                with memory_llm_log_context(
                    candidate_id=candidate.candidate_id,
                    left_turn_id=left.turn_id,
                    right_turn_id=right.turn_id,
                ):
                    data = await self.llm_provider.complete_json(
                        prompt,
                        system=(
                            "Classify whether two adjacent canonical turns should be split "
                            "into separate MemoryEvents. Return only JSON."
                        ),
                        max_tokens=MEMORY_LLM_MAX_TOKENS,
                    )
                llm_keys = tuple(sorted(str(key) for key in data))
                high_label = _string(data.get("high_label")) or high_label
                high_prob = _prob(data.get("high_prob"), high_prob)
                low_label = _string(data.get("low_label")) or low_label
                low_prob = _prob(data.get("low_prob"), low_prob)
                raw_p = data.get("boundary_probability")
                if raw_p is not None:
                    boundary_probability = _prob(raw_p, 0.5)
            except MemoryLLMProviderError as exc:
                _log.info(
                    "boundary LLM refinement failed; using deterministic fallback error=%s",
                    exc,
                )
                _log.debug("boundary LLM refinement failed", exc_info=True)

        if boundary_probability is None:
            if _should_use_llm(self.llm_provider) and llm_keys:
                _log.info(
                    "boundary LLM returned no boundary_probability; using probability fallback "
                    "keys=%s high_label=%s low_label=%s",
                    list(llm_keys),
                    high_label,
                    low_label,
                )
            boundary_probability = _boundary_probability(
                high_label=high_label,
                high_prob=high_prob,
                low_label=low_label,
                low_prob=low_prob,
                fallback=_fallback_boundary_probability(left_signal, right_signal),
            )
        return BoundaryDecision(
            decision_id=decision_id,
            candidate_id=candidate.candidate_id,
            high_label=high_label,
            high_prob=high_prob,
            low_label=low_label,
            low_prob=low_prob,
            boundary_probability=boundary_probability,
            accepted=boundary_probability >= self.segmentation.boundary_threshold,
            model=_provider_model_key(self.llm_provider, fallback="deterministic"),
            prompt_version=BOUNDARY_PROMPT_VERSION,
            created_at=self._clock(),
        )

    async def _write_events(
        self,
        *,
        session_id: str,
        turns: Sequence[CanonicalTurn],
        boundary_right_turns: set[str],
        preserve_events: Sequence[MemoryEvent] = (),
    ) -> list[MemoryEvent]:
        groups = _event_turn_groups(turns, boundary_right_turns)
        existing_by_id = {event.event_id: event for event in self.store.list_memory_events(session_id)}
        preserved_by_id = {event.event_id: event for event in preserve_events}
        base_event_index = (
            max((event.event_index for event in preserve_events), default=-1) + 1
        )
        previous_event_id = None
        previous_group: Sequence[CanonicalTurn] = ()
        if preserve_events:
            previous = max(preserve_events, key=lambda event: event.event_index)
            previous_event_id = previous.event_id
            previous_group = _event_turns(self.store, previous)
        events: list[MemoryEvent] = []
        now = self._clock()
        closed_for_relation: list[MemoryEvent] = []

        for index, group in enumerate(groups):
            event_id = _event_id(session_id, group[0].turn_id)
            content_hash = _event_content_hash(group)
            status = "open" if index == len(groups) - 1 else "closed"
            existing = existing_by_id.get(event_id)
            transitioned_to_closed = (
                existing is not None
                and getattr(existing, "status", None) != "closed"
                and status == "closed"
            )
            existing_summary = self.store.get_event_summary(_summary_id(event_id))
            summary_content_changed = not (
                isinstance(existing_summary, EventSummary)
                and existing_summary.content_hash == content_hash
            )
            summary = await self._event_summary(
                event_id,
                group,
                content_hash,
                status=status,
                force_refresh=transitioned_to_closed,
            )
            raw_ref = self._raw_context_ref(event_id, group)
            anchor = None
            if status == "closed":
                previous_summary_text = ""
                if index:
                    previous_event_id_for_summary = _event_id(
                        session_id,
                        groups[index - 1][0].turn_id,
                    )
                    previous_group_for_anchor = groups[index - 1]
                else:
                    previous_event_id_for_summary = previous_event_id
                    previous_group_for_anchor = previous_group
                if previous_event_id_for_summary:
                    previous_summary = self.store.get_event_summary(
                        _summary_id(previous_event_id_for_summary)
                    )
                    previous_summary_text = (
                        previous_summary.text
                        if isinstance(previous_summary, EventSummary)
                        else ""
                    )
                anchor = await self._boundary_anchor(
                    event_id=event_id,
                    from_event_id=previous_event_id,
                    group=group,
                    previous_group=previous_group_for_anchor,
                    current_summary_text=summary.text,
                    previous_summary_text=previous_summary_text,
                    force_refresh=transitioned_to_closed or summary_content_changed,
                )
            event = MemoryEvent(
                event_id=event_id,
                session_id=session_id,
                conversation_id=_first_conversation_id(group),
                event_index=base_event_index + index,
                start_turn_id=group[0].turn_id,
                end_turn_id=group[-1].turn_id,
                start_ts=group[0].timestamp,
                end_ts=group[-1].timestamp,
                status=status,
                lifecycle_state="active",
                summary_id=summary.summary_id,
                boundary_anchor_id=anchor.boundary_anchor_id if anchor is not None else None,
                raw_context_ref_id=raw_ref.raw_context_ref_id,
                created_at=existing.created_at if existing is not None else now,
                updated_at=now,
            )
            self.store.write_event_summary(summary)
            self.store.write_raw_event_context_ref(raw_ref)
            if anchor is not None:
                self.store.write_boundary_anchor(anchor)
            self.store.write_memory_event(event, turn_ids=tuple(turn.turn_id for turn in group))
            if status == "closed":
                await self._consolidate_event_facts(
                    event=event,
                    turns=group,
                    summary=summary,
                    content_hash=content_hash,
                    force_refresh=transitioned_to_closed or summary_content_changed,
                )
                await self._refresh_event_retrieval_index(
                    event=event,
                    turns=group,
                    summary=summary,
                    content_hash=content_hash,
                )
                if existing is None or getattr(existing, "status", None) != "closed":
                    closed_for_relation.append(event)
            events.append(event)
            previous_event_id = event_id

        active_ids = {event.event_id for event in events} | set(preserved_by_id)
        for old in existing_by_id.values():
            if old.event_id in active_ids or old.lifecycle_state != "active":
                continue
            self.store.write_memory_event(
                dataclasses.replace(
                    old,
                    status="superseded",
                    lifecycle_state="archived",
                    updated_at=now,
                )
            )
        for event in closed_for_relation:
            try:
                await self.relation_detector.process_closed_event(event)
            except Exception:
                _log.debug("event relation detection failed for %s", event.event_id, exc_info=True)
        return [*preserve_events, *events]

    async def _event_summary(
        self,
        event_id: str,
        turns: Sequence[CanonicalTurn],
        content_hash: str,
        *,
        status: str,
        force_refresh: bool = False,
    ) -> EventSummary:
        summary_id = _summary_id(event_id)
        existing = self.store.get_event_summary(summary_id)
        if existing is not None:
            if existing.content_hash == content_hash and not force_refresh:
                return existing
            if (
                status == "open"
                and not force_refresh
                and not _open_summary_refresh_due(
                    len(turns),
                    self.segmentation.event_summary_refresh_turn_interval,
                )
            ):
                return existing

        text = ""
        keywords: tuple[str, ...] = ()
        llm_attempted = False
        llm_failed = False
        llm_keys: tuple[str, ...] = ()
        if _should_use_llm(self.llm_provider):
            llm_attempted = True
            try:
                with memory_llm_log_context(
                    event_id=event_id,
                    start_turn_id=turns[0].turn_id if turns else None,
                    end_turn_id=turns[-1].turn_id if turns else None,
                ):
                    data = await self.llm_provider.complete_json(
                        _render_summary_prompt(turns, self.segmentation.max_prompt_chars),
                        system="Summarize a MemoryEvent for retrieval. Return only JSON.",
                        max_tokens=MEMORY_LLM_MAX_TOKENS,
                    )
                llm_keys = tuple(sorted(str(key) for key in data))
                text = _string(data.get("summary"))[:800]
                keywords = _keywords(data.get("keywords"))
            except MemoryLLMProviderError as exc:
                llm_failed = True
                _log.info("event summary LLM generation failed; using fallback error=%s", exc)
                _log.debug("event summary LLM generation failed", exc_info=True)
        if llm_attempted and not llm_failed and not text:
            _log.info(
                "event summary LLM returned no summary; using fallback keys=%s",
                list(llm_keys),
            )
        if not text:
            text, keywords = _fallback_event_summary(turns)
        embedding_ref = await self._embed_and_store(_topic_text(text, keywords))
        return EventSummary(
            summary_id=summary_id,
            event_id=event_id,
            text=text,
            keywords=keywords,
            embedding_ref=embedding_ref,
            summary_status="ready",
            model=_provider_model_key(self.llm_provider, fallback="deterministic"),
            prompt_version=SUMMARY_PROMPT_VERSION,
            content_hash=content_hash,
            created_at=self._clock(),
        )

    async def _boundary_anchor(
        self,
        *,
        event_id: str,
        from_event_id: str | None,
        group: Sequence[CanonicalTurn],
        previous_group: Sequence[CanonicalTurn],
        current_summary_text: str = "",
        previous_summary_text: str = "",
        force_refresh: bool = False,
    ) -> BoundaryAnchor:
        anchor_id = _anchor_id(event_id)
        existing = self.store.get_boundary_anchor(anchor_id)
        if existing is not None and not force_refresh:
            return existing

        text = ""
        llm_attempted = False
        llm_failed = False
        llm_keys: tuple[str, ...] = ()
        if _should_use_llm(self.llm_provider):
            llm_attempted = True
            try:
                with memory_llm_log_context(
                    event_id=event_id,
                    from_event_id=from_event_id,
                    start_turn_id=group[0].turn_id if group else None,
                    end_turn_id=group[-1].turn_id if group else None,
                ):
                    data = await self.llm_provider.complete_json(
                        _render_anchor_prompt(
                            previous_group,
                            group,
                            self.segmentation.max_prompt_chars,
                            previous_summary_text=previous_summary_text,
                            current_summary_text=current_summary_text,
                        ),
                        system="Write a boundary anchor for a MemoryEvent. Return only JSON.",
                        max_tokens=MEMORY_LLM_MAX_TOKENS,
                    )
                llm_keys = tuple(sorted(str(key) for key in data))
                text = _string(data.get("anchor"))[:400]
            except MemoryLLMProviderError as exc:
                llm_failed = True
                _log.info("boundary anchor LLM generation failed; using fallback error=%s", exc)
                _log.debug("boundary anchor LLM generation failed", exc_info=True)
        if llm_attempted and not llm_failed and not text:
            _log.info(
                "boundary anchor LLM returned no anchor; using fallback keys=%s",
                list(llm_keys),
            )
        if not text:
            text = _fallback_anchor(previous_group, group)
        embedding_ref = await self._embed_and_store(text)
        boundary_turn_ids = _boundary_turn_ids(previous_group, group)
        return BoundaryAnchor(
            boundary_anchor_id=anchor_id,
            from_event_id=from_event_id,
            to_event_id=event_id,
            text=text,
            embedding_ref=embedding_ref,
            boundary_turn_ids=boundary_turn_ids,
            model=_provider_model_key(self.llm_provider, fallback="deterministic"),
            prompt_version=ANCHOR_PROMPT_VERSION,
            created_at=self._clock(),
        )

    def _write_turn_facts(self, turn: CanonicalTurn, facts) -> tuple[FactRecord, ...]:
        persisted: list[FactRecord] = []
        now = self._clock()
        for fact in facts:
            record = turn_fact_record(fact, turn=turn, now=now)
            if record is None:
                continue
            persisted.append(write_fact_with_lifecycle(self.store, record, now=now))
        return tuple(persisted)

    async def _consolidate_event_facts(
        self,
        *,
        event: MemoryEvent,
        turns: Sequence[CanonicalTurn],
        summary: EventSummary,
        content_hash: str,
        force_refresh: bool = False,
    ) -> tuple[FactRecord, ...]:
        if not _store_supports_fact_records(self.store):
            return ()
        candidate_facts = _event_candidate_facts(self.store, event.session_id, turns)
        existing = _event_consolidated_facts(self.store, event.session_id, content_hash, turns)
        if existing and not force_refresh:
            return existing
        if not force_refresh and not candidate_facts:
            return ()
        if not _should_use_llm(self.llm_provider):
            return ()

        extracted_facts = ()
        llm_keys: tuple[str, ...] = ()
        try:
            with memory_llm_log_context(
                event_id=event.event_id,
                start_turn_id=turns[0].turn_id if turns else None,
                end_turn_id=turns[-1].turn_id if turns else None,
            ):
                data = await self.llm_provider.complete_json(
                    _render_event_facts_prompt(
                        event=event,
                        turns=turns,
                        summary=summary,
                        candidate_facts=candidate_facts,
                        max_chars=self.segmentation.max_prompt_chars,
                    ),
                    system=(
                        "Consolidate durable facts for a closed ctxpress MemoryEvent. "
                        "Return only JSON."
                    ),
                    max_tokens=EVENT_FACTS_LLM_MAX_TOKENS,
                )
            llm_keys = tuple(sorted(str(key) for key in data))
            extracted_facts = coerce_memory_facts(data.get("facts"), limit=16)
        except MemoryLLMProviderError as exc:
            _log.info(
                "event fact consolidation failed; using candidate fallback error=%s",
                exc,
            )
            _log.debug("event fact consolidation failed", exc_info=True)
            extracted_facts = _fallback_event_facts(candidate_facts)
        if not extracted_facts:
            _log.info(
                "event fact consolidation returned no facts; using candidate fallback "
                "event_id=%s keys=%s",
                event.event_id,
                list(llm_keys),
            )
            extracted_facts = _fallback_event_facts(candidate_facts)
        if not extracted_facts:
            return ()

        now = self._clock()
        persisted: list[FactRecord] = []
        for fact in extracted_facts:
            record = event_fact_record(
                fact,
                event=event,
                turns=turns,
                event_content_hash=content_hash,
                now=now,
            )
            if record is None:
                continue
            persisted.append(write_fact_with_lifecycle(self.store, record, now=now))
        _supersede_related_candidate_facts(self.store, persisted, candidate_facts, now=now)
        return tuple(persisted)

    async def _refresh_event_retrieval_index(
        self,
        *,
        event: MemoryEvent,
        turns: Sequence[CanonicalTurn],
        summary: EventSummary,
        content_hash: str,
    ) -> EventRetrievalIndex | None:
        if not hasattr(self.store, "write_event_retrieval_index"):
            return None
        facts = _event_retrieval_facts(self.store, event.session_id, content_hash, turns)
        text = _event_retrieval_text(summary, facts)
        retrieval_text_hash = text_sha256(text)
        source_fact_ids = tuple(fact.fact_id for fact in facts)
        existing = (
            self.store.get_event_retrieval_index(event.event_id)
            if hasattr(self.store, "get_event_retrieval_index")
            else None
        )
        if (
            isinstance(existing, EventRetrievalIndex)
            and existing.summary_id == summary.summary_id
            and existing.content_hash == content_hash
            and existing.source_fact_ids == source_fact_ids
            and existing.retrieval_text_hash == retrieval_text_hash
            and existing.embedding_ref
        ):
            return existing
        embedding_ref = await self._embed_and_store(text)
        now = self._clock()
        index = EventRetrievalIndex(
            event_id=event.event_id,
            summary_id=summary.summary_id,
            content_hash=content_hash,
            source_fact_ids=source_fact_ids,
            retrieval_text_hash=retrieval_text_hash,
            embedding_ref=embedding_ref,
            created_at=getattr(existing, "created_at", None) or now,
            updated_at=now,
        )
        self.store.write_event_retrieval_index(index)
        return index

    async def _embed_and_store(self, text: str) -> str:
        vector = (await self.embedding_provider.embed([text]))[0]
        record = make_embedding_record(
            text=text,
            vector=vector,
            provider=self.embedding_provider.provider,
            model=self.embedding_provider.model,
            created_at=self._clock(),
        )
        if hasattr(self.store, "get_embedding_record"):
            existing = self.store.get_embedding_record(record.embedding_ref)
            if existing is not None:
                return existing.embedding_ref
        self.store.write_embedding_record(record)
        return record.embedding_ref

    def _embedding_vector(self, embedding_ref: str | None) -> tuple[float, ...]:
        if not embedding_ref or not hasattr(self.store, "get_embedding_record"):
            return ()
        record = self.store.get_embedding_record(embedding_ref)
        if not isinstance(record, EmbeddingRecord):
            return ()
        return record.vector

    def _raw_context_ref(
        self,
        event_id: str,
        turns: Sequence[CanonicalTurn],
    ) -> RawEventContextRef:
        source_refs = _dedupe(ref for turn in turns for ref in turn.source_refs)
        payload_refs = tuple(f"payload:{turn.request_id}" for turn in turns if turn.request_id)
        return RawEventContextRef(
            raw_context_ref_id=_raw_context_ref_id(event_id),
            event_id=event_id,
            canonical_turn_ids=tuple(turn.turn_id for turn in turns),
            source_refs=source_refs,
            payload_refs=payload_refs,
            created_at=self._clock(),
        )

    def _supersede_stale_candidates(self, session_id: str, active_ids: set[str]) -> None:
        for candidate in self.store.list_boundary_candidates(session_id):
            if candidate.candidate_id in active_ids or candidate.state == "superseded":
                continue
            decision = self.store.get_boundary_decision(_decision_id(candidate.candidate_id))
            if (
                isinstance(decision, BoundaryDecision)
                and decision.accepted
            ):
                continue
            self.store.write_boundary_candidate(dataclasses.replace(candidate, state="superseded"))

    def _sticky_accepted_boundaries(
        self,
        *,
        session_id: str,
        turns: Sequence[CanonicalTurn],
    ) -> tuple[dict[str, BoundaryCandidate], dict[str, BoundaryDecision]]:
        adjacent_candidate_ids = {
            _candidate_id(session_id, turns[index - 1].turn_id, turns[index].turn_id)
            for index in range(1, len(turns))
        }
        candidates: dict[str, BoundaryCandidate] = {}
        decisions: dict[str, BoundaryDecision] = {}
        for candidate in self.store.list_boundary_candidates(session_id):
            if candidate.candidate_id not in adjacent_candidate_ids:
                continue
            decision = self.store.get_boundary_decision(_decision_id(candidate.candidate_id))
            if not isinstance(decision, BoundaryDecision):
                continue
            if not decision.accepted:
                continue
            candidates[candidate.candidate_id] = candidate
            decisions[candidate.candidate_id] = decision
        return candidates, decisions


def _store_supports_memory_events(store) -> bool:
    return all(
        hasattr(store, name)
        for name in (
            "list_canonical_turns",
            "write_turn_topic_signal",
            "list_turn_topic_signals",
            "write_boundary_candidate",
            "list_boundary_candidates",
            "write_boundary_decision",
            "get_boundary_decision",
            "write_memory_event",
            "list_memory_events",
            "write_boundary_anchor",
            "get_boundary_anchor",
            "write_event_summary",
            "get_event_summary",
            "write_raw_event_context_ref",
            "write_embedding_record",
            "get_embedding_record",
        )
    )


def _active_closed_events(store, session_id: str) -> tuple[MemoryEvent, ...]:
    if not hasattr(store, "list_memory_events"):
        return ()
    events = [
        event
        for event in store.list_memory_events(session_id)
        if isinstance(event, MemoryEvent)
        and event.lifecycle_state == "active"
        and event.status == "closed"
    ]
    return tuple(sorted(events, key=lambda event: (event.event_index, event.event_id)))


def _event_turn_id_set(store, events: Sequence[MemoryEvent]) -> set[str]:
    out: set[str] = set()
    if not hasattr(store, "list_memory_event_turn_ids"):
        return out
    for event in events:
        out.update(str(turn_id) for turn_id in store.list_memory_event_turn_ids(event.event_id))
    return out


def _event_turns(store, event: MemoryEvent) -> tuple[CanonicalTurn, ...]:
    if not all(hasattr(store, name) for name in ("list_memory_event_turn_ids", "get_canonical_turn")):
        return ()
    turns = []
    for turn_id in store.list_memory_event_turn_ids(event.event_id):
        turn = store.get_canonical_turn(turn_id)
        if isinstance(turn, CanonicalTurn):
            turns.append(turn)
    return tuple(turns)


def _store_supports_fact_records(store) -> bool:
    return all(
        hasattr(store, name)
        for name in ("write_fact_record", "list_fact_records", "write_fact_link")
    )


def _boundary_edge_scores(
    mi_scores: Sequence[float],
    signals: Sequence[TurnTopicSignal],
    segmentation: MemorySegmentationConfig,
) -> tuple[_BoundaryEdgeScore, ...]:
    mi_boundary_scores = _mi_boundary_scores(mi_scores)
    mi_weight = float(segmentation.hybrid_mi_weight)
    keyword_weight = float(segmentation.hybrid_keyword_weight)
    weight_total = mi_weight + keyword_weight
    if weight_total <= 0.0:
        mi_weight = 1.0
        keyword_weight = 0.0
        weight_total = 1.0
    out: list[_BoundaryEdgeScore] = []
    for index, mi_score in enumerate(mi_scores, start=1):
        keyword_overlap, keyword_boundary_score = _keyword_signal_scores(
            signals[index - 1],
            signals[index],
        )
        hybrid_boundary_score = (
            (mi_boundary_scores[index - 1] * mi_weight)
            + (keyword_boundary_score * keyword_weight)
        ) / weight_total
        out.append(
            _BoundaryEdgeScore(
                mi_score=float(mi_score),
                mi_boundary_score=mi_boundary_scores[index - 1],
                keyword_overlap=keyword_overlap,
                keyword_boundary_score=keyword_boundary_score,
                hybrid_boundary_score=_clamp01(hybrid_boundary_score),
            )
        )
    return tuple(out)


def _top_hybrid_boundary_candidate_ids(
    *,
    session_id: str,
    turns: Sequence[CanonicalTurn],
    edge_scores: Sequence[_BoundaryEdgeScore],
    top_fraction: float,
    exclude_candidate_ids: set[str],
) -> tuple[set[str], float]:
    scored_edges: list[tuple[int, str, float]] = []
    for index, edge_score in enumerate(edge_scores, start=1):
        candidate_id = _candidate_id(session_id, turns[index - 1].turn_id, turns[index].turn_id)
        if candidate_id in exclude_candidate_ids:
            continue
        scored_edges.append((index, candidate_id, edge_score.hybrid_boundary_score))
    if not scored_edges:
        return set(), 1.0

    selected_count = max(1, math.ceil(len(scored_edges) * _clamp01(top_fraction)))
    selected_edges = sorted(scored_edges, key=lambda item: (-item[2], item[0]))[:selected_count]
    threshold = selected_edges[-1][2]
    selected_ids = {candidate_id for _index, candidate_id, _score in selected_edges}
    return selected_ids, threshold


def _mi_boundary_scores(mi_scores: Sequence[float]) -> tuple[float, ...]:
    if not mi_scores:
        return ()
    values = [float(score) for score in mi_scores]
    lo = min(values)
    hi = max(values)
    span = hi - lo
    if span <= 1e-12:
        return tuple(1.0 for _score in values)
    return tuple(_clamp01(1.0 - ((score - lo) / span)) for score in values)


def _keyword_signal_scores(
    left_signal: TurnTopicSignal,
    right_signal: TurnTopicSignal,
) -> tuple[float, float]:
    left = _keyword_terms(left_signal)
    right = _keyword_terms(right_signal)
    if not left or not right:
        return 0.0, 0.0
    matched_right: set[str] = set()
    matches = 0
    for left_term in sorted(left, key=lambda item: (-len(item), item)):
        match = next(
            (
                right_term
                for right_term in sorted(right, key=lambda item: (-len(item), item))
                if right_term not in matched_right
                and _keyword_terms_match(left_term, right_term)
            ),
            None,
        )
        if match is None:
            continue
        matched_right.add(match)
        matches += 1
    overlap = _clamp01(matches / min(len(left), len(right)))
    return overlap, 1.0 - overlap


def _keyword_terms(signal: TurnTopicSignal) -> set[str]:
    terms: set[str] = set()
    values = (signal.topic, *signal.keywords)
    for value in values:
        normalized = _normalize_keyword_term(value)
        if normalized:
            terms.add(normalized)
        for token in _tokens(_string(value)):
            normalized_token = _normalize_keyword_term(token)
            if normalized_token:
                terms.add(normalized_token)
    return terms


def _keyword_terms_match(left: str, right: str) -> bool:
    if left == right:
        return True
    if min(len(left), len(right)) < 3:
        return False
    return left in right or right in left


def _normalize_keyword_term(raw: Any) -> str:
    term = re.sub(r"\s+", " ", _string(raw).strip().casefold())
    term = term.strip(" \t\r\n,.;:!?，。；：！？()（）[]【】{}")
    if len(term) < 2 or term in _STOPWORDS or term.isdigit():
        return ""
    return term


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


def _event_candidate_facts(
    store,
    session_id: str,
    turns: Sequence[CanonicalTurn],
) -> tuple[FactRecord, ...]:
    if not _store_supports_fact_records(store):
        return ()
    turn_ids = {turn.turn_id for turn in turns}
    out: list[FactRecord] = []
    for fact in store.list_fact_records(session_id=session_id, status="candidate") or []:
        if not isinstance(fact, FactRecord):
            continue
        if fact.source_segment_id is not None:
            continue
        if turn_ids & set(fact.source_turn_ids):
            out.append(fact)
    return tuple(out)


def _event_consolidated_facts(
    store,
    session_id: str,
    content_hash: str,
    turns: Sequence[CanonicalTurn],
) -> tuple[FactRecord, ...]:
    if not _store_supports_fact_records(store):
        return ()
    turn_ids = {turn.turn_id for turn in turns}
    out: list[FactRecord] = []
    for fact in store.list_fact_records(session_id=session_id) or []:
        if not isinstance(fact, FactRecord):
            continue
        if fact.status not in {"active", "superseded", "conflict"}:
            continue
        if fact.source_segment_id is not None:
            continue
        if fact.content_hash != content_hash:
            continue
        if turn_ids & set(fact.source_turn_ids):
            out.append(fact)
    return tuple(out)


def _event_retrieval_facts(
    store,
    session_id: str,
    content_hash: str,
    turns: Sequence[CanonicalTurn],
) -> tuple[FactRecord, ...]:
    if not _store_supports_fact_records(store):
        return ()
    turn_index = {turn.turn_id: turn.turn_index for turn in turns}
    turn_ids = set(turn_index)
    facts: list[FactRecord] = []
    for fact in store.list_fact_records(session_id=session_id) or []:
        if not isinstance(fact, FactRecord):
            continue
        if fact.status not in {"active", "conflict"}:
            continue
        if fact.source_segment_id is not None or fact.content_hash != content_hash:
            continue
        if not (turn_ids & set(fact.source_turn_ids)):
            continue
        facts.append(fact)
    return tuple(
        sorted(
            facts,
            key=lambda fact: (
                min((turn_index.get(turn_id, 999999) for turn_id in fact.source_turn_ids), default=999999),
                fact.fact_id,
            ),
        )
    )


def _event_retrieval_text(
    summary: EventSummary,
    facts: Sequence[FactRecord],
) -> str:
    lines = [f"Summary: {summary.text.strip()}"]
    if summary.keywords:
        lines.append("Keywords: " + ", ".join(keyword for keyword in summary.keywords if keyword))
    if facts:
        lines.append("Facts:")
        for fact in facts:
            parts = [
                str(fact.fact_type or "").strip(),
                fact.subject.strip(),
                fact.verb.strip(),
                fact.object.strip(),
                fact.what.strip(),
            ]
            lines.append("- " + " ".join(part for part in parts if part))
    return "\n".join(line for line in lines if line.strip())


def _supersede_related_candidate_facts(
    store,
    consolidated_facts: Sequence[FactRecord],
    candidate_facts: Sequence[FactRecord],
    *,
    now: float,
) -> None:
    if not _store_supports_fact_records(store):
        return
    for candidate in candidate_facts:
        current = candidate
        if hasattr(store, "get_fact_record"):
            stored = store.get_fact_record(candidate.fact_id)
            if isinstance(stored, FactRecord):
                current = stored
        if current.status != "candidate":
            continue
        for fact in consolidated_facts:
            relation = fact_relation(fact, current)
            if relation not in {"same_as", "supersedes"}:
                continue
            store.write_fact_record(
                dataclasses.replace(
                    current,
                    status="superseded",
                    superseded_by=fact.fact_id,
                    updated_at=now,
                )
            )
            break


def _fallback_event_facts(candidate_facts: Sequence[FactRecord]) -> tuple[ExtractedMemoryFact, ...]:
    out: list[ExtractedMemoryFact] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for fact in candidate_facts:
        key = (
            fact.subject.strip().casefold(),
            fact.verb.strip().casefold(),
            fact.object.strip().casefold(),
            fact.what.strip().casefold(),
            str(fact.fact_type).strip().casefold(),
        )
        if key in seen or not fact.what.strip():
            continue
        seen.add(key)
        out.append(
            ExtractedMemoryFact(
                subject=fact.subject,
                verb=fact.verb,
                object=fact.object,
                what=fact.what,
                fact_type=fact.fact_type,
                confidence=fact.confidence,
                importance=fact.importance,
                rationale=MEMORY_FACT_FALLBACK_RATIONALE,
                source_turn_ids=fact.source_turn_ids,
            )
        )
        if len(out) >= 16:
            break
    return tuple(out)


def _turn_is_closed(turn: CanonicalTurn) -> bool:
    from ctxpress.memory.logical_turns import is_closed_logical_turn

    return is_closed_logical_turn(turn)


def _dedupe_equivalent_turns(turns: Sequence[CanonicalTurn]) -> tuple[CanonicalTurn, ...]:
    selected_by_index: dict[tuple[int, str], CanonicalTurn] = {}
    ordered_keys: list[tuple[int, str]] = []
    for turn in turns:
        semantic_hash = canonical_turn_semantic_hash(turn)
        key = (turn.turn_index, semantic_hash)
        current = selected_by_index.get(key)
        if current is None:
            selected_by_index[key] = turn
            ordered_keys.append(key)
            continue
        if _prefer_turn(turn, current):
            selected_by_index[key] = turn

    selected = [selected_by_index[key] for key in ordered_keys]
    non_history_hashes = {
        canonical_turn_semantic_hash(turn)
        for turn in selected
        if not _is_history_sync_turn(turn)
    }
    return tuple(
        turn
        for turn in selected
        if not (
            _is_history_sync_turn(turn)
            and canonical_turn_semantic_hash(turn) in non_history_hashes
        )
    )


def _prefer_turn(candidate: CanonicalTurn, current: CanonicalTurn) -> bool:
    candidate_is_history = _is_history_sync_turn(candidate)
    current_is_history = _is_history_sync_turn(current)
    if candidate_is_history != current_is_history:
        return not candidate_is_history
    return candidate.timestamp < current.timestamp


def _is_history_sync_turn(turn: CanonicalTurn) -> bool:
    return bool(turn.metadata.get("history_sync"))


def _latest_signal_by_turn(signals: Sequence[TurnTopicSignal]) -> dict[str, TurnTopicSignal]:
    out: dict[str, TurnTopicSignal] = {}
    for signal in signals:
        existing = out.get(signal.turn_id)
        if existing is None or signal.created_at >= existing.created_at:
            out[signal.turn_id] = signal
    return out


def _previous_turn_by_turn_id(turns: Sequence[CanonicalTurn]) -> dict[str, CanonicalTurn]:
    out: dict[str, CanonicalTurn] = {}
    previous: CanonicalTurn | None = None
    for turn in turns:
        if previous is not None:
            out[turn.turn_id] = previous
        previous = turn
    return out


def _signal_matches_turn(
    signal: TurnTopicSignal | None,
    turn: CanonicalTurn,
    store,
) -> bool:
    if signal is None or signal.content_hash != turn.content_hash:
        return False
    if signal.prompt_version != TOPIC_PROMPT_VERSION:
        return False
    if not signal.embedding_ref or not hasattr(store, "get_embedding_record"):
        return False
    return store.get_embedding_record(signal.embedding_ref) is not None


def _render_topic_prompt(
    turn: CanonicalTurn,
    max_chars: int,
    *,
    previous_turn: CanonicalTurn | None = None,
    previous_signal: TurnTopicSignal | None = None,
) -> str:
    previous_body = _previous_turn_prompt_text(previous_turn, max_chars=max_chars)
    previous_topic = _previous_signal_prompt_text(previous_signal)
    prefix = (
        "Extract a compact retrieval topic, core keywords, and durable fact candidates "
        "for this canonical turn.\n"
        "Use an ES-Mem-style recurrent extraction strategy: focus primarily on the "
        "current conversation, but refer to the previous conversation and its topic "
        "signal to maintain temporal continuity and reduce semantic drift. Do not "
        "blindly copy the previous topic; if the topic continues, phrase the current "
        "focus specifically.\n"
        "Facts must be extracted from the current conversation only. Facts should help "
        "future memory retrieval or context assembly. Extract the durable fact behind "
        "a request or answer, not the mere act of asking. Do not extract tentative "
        "discussion, generic tool chatter, or one-off phrasing. Preserve concrete names, "
        "paths, numbers, dates, decisions, constraints, preferences, and project/task "
        "state when useful.\n"
        "Allowed fact_type values: preference, decision, constraint, project_state, "
        "task_state, memory.\n"
        'Return JSON: {"topic": "...", "keywords": ["...", "..."], "facts": '
        '[{"subject":"...","verb":"...","object":"...","what":"...",'
        '"fact_type":"memory","confidence":0.0,"importance":0.0}]}.\n\n'
        "[Previous Conversation]\n"
        f"{previous_body}\n\n"
        "[Previous Conversation's Topic and Keywords]\n"
        f"{previous_topic}\n\n"
        "[Current Conversation]\n"
        f"Turn id: {turn.turn_id}\n"
        "Full canonical text:\n"
    )
    current_budget = max(1000, max_chars - len(prefix) - 64)
    body = _truncate(_turn_text(turn), current_budget)
    return _truncate(
        f"{prefix}{body}",
        max_chars,
    )


def _previous_turn_prompt_text(turn: CanonicalTurn | None, *, max_chars: int) -> str:
    if turn is None:
        return "(none)"
    budget = max(500, min(1200, max_chars // 4))
    text = _turn_text(turn)
    return _truncate(text, budget) if text else "(empty)"


def _previous_signal_prompt_text(signal: TurnTopicSignal | None) -> str:
    if signal is None:
        return "(none)"
    keywords = ", ".join(signal.keywords) if signal.keywords else "(none)"
    topic = signal.topic.strip() or "(none)"
    return f"topic: {topic}\nkeywords: {keywords}"


def _render_boundary_prompt(
    *,
    candidate: BoundaryCandidate,
    left: CanonicalTurn,
    right: CanonicalTurn,
    left_signal: TurnTopicSignal,
    right_signal: TurnTopicSignal,
    max_chars: int,
) -> str:
    return _truncate(
        "Decide whether the right turn begins a new MemoryEvent.\n"
        "Use the labels Topic_Shift/New_Task/Different_Topic for boundaries and "
        "Same_Topic/Direct_Resp/Continuation for continuations.\n"
        "Return JSON with high_label, high_prob, low_label, low_prob, and optional "
        "boundary_probability.\n\n"
        f"MI score: {candidate.mi_score:.6f}; hybrid candidate threshold: "
        f"{candidate.quantile_threshold:.6f}; candidate reason: "
        f"{candidate.candidate_reason}\n\n"
        f"Left topic: {left_signal.topic}; keywords={list(left_signal.keywords)}\n"
        f"Left turn:\n{_turn_text(left)}\n\n"
        f"Right topic: {right_signal.topic}; keywords={list(right_signal.keywords)}\n"
        f"Right turn:\n{_turn_text(right)}",
        max_chars,
    )


def _render_summary_prompt(turns: Sequence[CanonicalTurn], max_chars: int) -> str:
    lines = [
        "Summarize this MemoryEvent for future semantic retrieval.",
        'Return JSON: {"summary": "...", "keywords": ["...", "..."]}.',
        "",
    ]
    lines.extend(_numbered_turns(turns))
    return _truncate("\n".join(lines), max_chars)


def _render_event_facts_prompt(
    *,
    event: MemoryEvent,
    turns: Sequence[CanonicalTurn],
    summary: EventSummary,
    candidate_facts: Sequence[FactRecord],
    max_chars: int,
) -> str:
    lines = [
        "Consolidate durable facts for this closed MemoryEvent.",
        "Use turn-level candidate facts as hints, but verify against the event turns. "
        "Deduplicate, clean, and refine them into high-quality durable facts. Keep only facts "
        "that are likely useful for future retrieval or context assembly.",
        "Do not record mere questions, mentions, transient tool chatter, or uncommitted "
        "brainstorming unless the event clearly states a decision, constraint, preference, "
        "project state, task state, or reusable memory.",
        "Allowed fact_type values: preference, decision, constraint, project_state, task_state, "
        "memory.",
        'Return JSON: {"facts":[{"subject":"...","verb":"...","object":"...",'
        '"what":"...","fact_type":"memory","confidence":0.0,"importance":0.0,'
        '"source_turn_ids":["turn-..."],"rationale":"..."}]}.',
        "",
        f"Prompt version: {EVENT_FACTS_PROMPT_VERSION}",
        f"MemoryEvent id: {event.event_id}",
        f"Event summary: {summary.text}",
        "",
        "Turn-level candidate facts:",
        *(_fact_lines(candidate_facts) if candidate_facts else ["(none)"]),
        "",
        "Event turns:",
        *_numbered_turns(turns),
    ]
    return _truncate("\n".join(lines), max_chars)


def _render_anchor_prompt(
    previous_group: Sequence[CanonicalTurn],
    group: Sequence[CanonicalTurn],
    max_chars: int,
    *,
    previous_summary_text: str = "",
    current_summary_text: str = "",
) -> str:
    lines = [
        "Write a short boundary anchor explaining why this MemoryEvent starts here.",
        'Return JSON: {"anchor": "..."}.',
        "",
        "Previous event summary:",
        previous_summary_text.strip() or "(none)",
        "",
        "Current event final summary:",
        current_summary_text.strip() or "(none)",
        "",
        "Previous event tail:",
        *(_numbered_turns(previous_group[-2:]) if previous_group else ["(session start)"]),
        "",
        "New event head:",
        *_numbered_turns(group[:2]),
    ]
    return _truncate("\n".join(lines), max_chars)


def _fact_lines(facts: Sequence[FactRecord]) -> list[str]:
    lines: list[str] = []
    for fact in facts:
        source_turns = ", ".join(fact.source_turn_ids)
        lines.append(
            f"- [{fact.fact_type}] {fact.subject} {fact.verb} {fact.object}: "
            f"{fact.what} (turns: {source_turns or 'unknown'})"
        )
    return lines


def _numbered_turns(turns: Sequence[CanonicalTurn]) -> list[str]:
    out: list[str] = []
    for turn in turns:
        out.append(f"Turn {turn.turn_index} ({turn.turn_id}):")
        out.append(_turn_text(turn))
        out.append("")
    return out


def _turn_text(turn: CanonicalTurn) -> str:
    parts = []
    if turn.user_text:
        parts.append(f"User: {turn.user_text}")
    if turn.assistant_text:
        parts.append(f"Assistant: {turn.assistant_text}")
    if turn.tool_outline:
        parts.append(f"Tools: {turn.tool_outline}")
    return "\n".join(parts).strip()


def _fallback_topic(turn: CanonicalTurn) -> tuple[str, tuple[str, ...]]:
    text = _turn_text(turn)
    keywords = _top_keywords(text, limit=8)
    topic = turn.user_text.strip() or turn.assistant_text.strip() or "canonical turn"
    return _truncate(topic.replace("\n", " "), 200), keywords


def _fallback_event_summary(turns: Sequence[CanonicalTurn]) -> tuple[str, tuple[str, ...]]:
    text = " ".join(_turn_text(turn) for turn in turns)
    keywords = _top_keywords(text, limit=10)
    head = turns[0].user_text or turns[0].assistant_text or "MemoryEvent"
    tail = turns[-1].assistant_text or turns[-1].user_text
    summary = f"{head.strip()} / {tail.strip()}" if tail and tail != head else head.strip()
    return _truncate(summary.replace("\n", " "), 500), keywords


def _open_summary_refresh_due(turn_count: int, interval: int) -> bool:
    if turn_count <= 1:
        return True
    return turn_count % max(1, interval) == 0


def _fallback_anchor(
    previous_group: Sequence[CanonicalTurn],
    group: Sequence[CanonicalTurn],
) -> str:
    if not previous_group:
        return "Session start: " + _truncate(group[0].user_text or group[0].assistant_text, 220)
    previous = previous_group[-1].user_text or previous_group[-1].assistant_text
    current = group[0].user_text or group[0].assistant_text
    return _truncate(f"Boundary from '{previous}' to '{current}'.", 360)


def _fallback_boundary_probability(
    left_signal: TurnTopicSignal,
    right_signal: TurnTopicSignal,
) -> float:
    left = set(_tokens(left_signal.topic_text))
    right = set(_tokens(right_signal.topic_text))
    if not left or not right:
        return 0.5
    overlap = len(left & right) / max(1, len(left | right))
    return max(0.0, min(1.0, 1.0 - overlap))


def _boundary_probability(
    *,
    high_label: str,
    high_prob: float,
    low_label: str,
    low_prob: float,
    fallback: float,
) -> float:
    high = _label_boundary_prob(high_label, high_prob)
    low = _label_boundary_prob(low_label, low_prob)
    if high is None and low is None:
        return fallback
    scores = [score for score in (high, low) if score is not None]
    return sum(scores) / len(scores)


def _label_boundary_prob(label: str, prob: float) -> float | None:
    key = label.strip().lower().replace(" ", "_")
    if key in _BOUNDARY_LABELS:
        return prob
    if key in _CONTINUATION_LABELS:
        return 1.0 - prob
    return None


def _event_turn_groups(
    turns: Sequence[CanonicalTurn],
    boundary_right_turns: set[str],
) -> list[tuple[CanonicalTurn, ...]]:
    groups: list[list[CanonicalTurn]] = []
    active: list[CanonicalTurn] = []
    for turn in turns:
        if active and turn.turn_id in boundary_right_turns:
            groups.append(active)
            active = []
        active.append(turn)
    if active:
        groups.append(active)
    return [tuple(group) for group in groups]


def _topic_text(topic: str, keywords: Sequence[str]) -> str:
    if keywords:
        return f"{topic}\nkeywords: {', '.join(keywords)}"
    return topic


def _top_keywords(text: str, *, limit: int) -> tuple[str, ...]:
    counts: dict[str, int] = {}
    for token in _tokens(text):
        if token in _STOPWORDS or token.isdigit():
            continue
        counts[token] = counts.get(token, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple(token for token, _count in ordered[:limit])


def _tokens(text: str) -> list[str]:
    return [match.group(0).lower() for match in _TOKEN_RE.finditer(text)]


def _keywords(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    values = []
    seen = set()
    for item in raw:
        value = _string(item).strip()
        key = value.lower()
        if value and key not in seen:
            seen.add(key)
            values.append(value[:80])
    return tuple(values[:12])


def _string(raw: Any) -> str:
    return raw.strip() if isinstance(raw, str) else ""


def _prob(raw: Any, fallback: float) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return fallback
    return min(1.0, max(0.0, value))


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return text[:max_chars] + f"\n[ctxpress: {omitted} characters omitted]"


def _event_content_hash(turns: Sequence[CanonicalTurn]) -> str:
    raw = "|".join(turn.content_hash or text_sha256(_turn_text(turn)) for turn in turns)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _event_id(session_id: str, start_turn_id: str) -> str:
    return "event:" + hashlib.sha256(f"{session_id}:{start_turn_id}".encode()).hexdigest()[:18]


def _candidate_id(session_id: str, left_turn_id: str, right_turn_id: str) -> str:
    raw = f"{session_id}:{left_turn_id}:{right_turn_id}"
    return "bc:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]


def _decision_id(candidate_id: str) -> str:
    return "bd:" + hashlib.sha256(candidate_id.encode("utf-8")).hexdigest()[:18]


def _summary_id(event_id: str) -> str:
    return "summary:" + hashlib.sha256(event_id.encode("utf-8")).hexdigest()[:18]


def _anchor_id(event_id: str) -> str:
    return "anchor:" + hashlib.sha256(event_id.encode("utf-8")).hexdigest()[:18]


def _raw_context_ref_id(event_id: str) -> str:
    return "rawctx:" + hashlib.sha256(event_id.encode("utf-8")).hexdigest()[:18]


def _boundary_turn_ids(
    previous_group: Sequence[CanonicalTurn],
    group: Sequence[CanonicalTurn],
) -> tuple[str, ...]:
    if previous_group:
        return (previous_group[-1].turn_id, group[0].turn_id)
    return (group[0].turn_id,)


def _first_conversation_id(turns: Sequence[CanonicalTurn]) -> str | None:
    for turn in turns:
        if turn.conversation_id:
            return turn.conversation_id
    return None


def _dedupe(values) -> tuple[str, ...]:
    out = []
    seen = set()
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        out.append(value)
    return tuple(out)


def _provider_model_key(provider: MemoryLLMProvider | None, *, fallback: str) -> str:
    if provider is None:
        return fallback
    return getattr(provider, "model_key", f"{provider.provider}:{provider.model}")


def _should_use_llm(provider: MemoryLLMProvider | None) -> bool:
    return provider is not None and getattr(provider, "provider", "") != "static"
