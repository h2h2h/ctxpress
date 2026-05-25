"""Relation-aware MemoryEvent evolution.

Closed MemoryEvents stay structurally stable. This module detects relationships
between a newly closed event and prior closed events, then records explicit
EventRelation and FactRevision rows for retrieval-time use.
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import math
import re
from collections.abc import Sequence

from ctxpress.config import MemoryRelationConfig
from ctxpress.feedback.model import FactRecord
from ctxpress.memory.embeddings import cosine_similarity, text_sha256
from ctxpress.memory.facts import ExtractedMemoryFact, event_fact_record, write_fact_with_lifecycle
from ctxpress.memory.llm import MemoryLLMProvider, MemoryLLMProviderError, memory_llm_log_context
from ctxpress.memory.models import (
    CanonicalTurn,
    EmbeddingRecord,
    EventSummary,
    FactRevision,
    MemoryEvent,
    MemoryEventRelation,
    RawEventContextRef,
)

_log = logging.getLogger(__name__)

RELATION_PROMPT_VERSION = "ctxpress-event-relation-v1"
RELATION_LLM_MAX_TOKENS = 4096
_TOKEN_RE = re.compile(r"[\w./#:-]{2,}", re.UNICODE)
_RELATION_TYPES = {
    "same_topic_continuation",
    "background_context",
    "fact_refinement",
    "preference_update",
    "fact_correction",
    "conflict",
    "duplicate",
    "unrelated",
}
_FACT_OPERATIONS = {
    "confirm",
    "refine",
    "supersede",
    "contradict",
    "deprecate",
    "derive",
}


class EventRelationDetector:
    def __init__(
        self,
        *,
        store,
        llm_provider: MemoryLLMProvider | None,
        config: MemoryRelationConfig | None = None,
        clock=None,
    ) -> None:
        self.store = store
        self.llm_provider = llm_provider
        self.config = config or MemoryRelationConfig()
        self._clock = clock

    async def process_closed_event(self, event: MemoryEvent) -> tuple[MemoryEventRelation, ...]:
        if not self.config.enabled or event.status != "closed":
            return ()
        if not _store_supports_relations(self.store):
            return ()
        candidates = self._relation_candidates(event)
        if not candidates:
            return ()
        written: list[MemoryEventRelation] = []
        llm_calls = 0
        for scored in candidates:
            relation = self._candidate_relation(event, scored)
            existing = self.store.get_memory_event_relation(relation.relation_id)
            if (
                isinstance(existing, MemoryEventRelation)
                and existing.status == "verified"
                and existing.prompt_version == RELATION_PROMPT_VERSION
            ):
                written.append(existing)
                continue
            if relation.relation_score < self.config.weak_threshold:
                continue
            if relation.relation_score < self.config.llm_threshold:
                self.store.write_memory_event_relation(relation)
                written.append(relation)
                continue
            if not _should_use_llm(self.llm_provider) or llm_calls >= self.config.llm_top_k:
                self.store.write_memory_event_relation(relation)
                written.append(relation)
                continue
            llm_calls += 1
            judged, judgment_data = await self._judge_relation(relation, event, scored.event)
            self.store.write_memory_event_relation(judged)
            written.append(judged)
            if judged.status in {"verified", "requires_review"}:
                await self._apply_fact_updates(judged, event, scored.event, judgment_data)
        return tuple(written)

    def _relation_candidates(self, new_event: MemoryEvent) -> tuple["_ScoredPriorEvent", ...]:
        summary = self._summary(new_event)
        new_vector = self._embedding_vector(summary.embedding_ref if summary else None)
        if summary is None or not new_vector:
            return ()
        all_events = [
            event
            for event in self.store.list_memory_events(new_event.session_id)
            if isinstance(event, MemoryEvent)
            and event.lifecycle_state == "active"
            and event.status == "closed"
            and event.event_id != new_event.event_id
            and event.event_index < new_event.event_index
            and (
                new_event.conversation_id is None
                or event.conversation_id in {new_event.conversation_id, None}
            )
        ]
        if not all_events:
            return ()
        idf = _idf_by_tag(self.store, new_event.session_id, all_events + [new_event])
        rows: list[_ScoredPriorEvent] = []
        for prior in all_events:
            prior_summary = self._summary(prior)
            prior_vector = self._embedding_vector(
                prior_summary.embedding_ref if prior_summary else None
            )
            if prior_summary is None or not prior_vector:
                continue
            summary_similarity = _clamp01(cosine_similarity(new_vector, prior_vector))
            tag_overlap = _idf_weighted_tag_overlap(summary, prior_summary, idf)
            structured_overlap = _structured_overlap(
                self._raw_ref(new_event),
                self._raw_ref(prior),
            )
            score = _weighted_score(
                summary_similarity=summary_similarity,
                tag_overlap=tag_overlap,
                structured_overlap=structured_overlap,
                config=self.config,
            )
            if score < self.config.weak_threshold:
                continue
            rows.append(
                _ScoredPriorEvent(
                    event=prior,
                    relation_score=score,
                    summary_similarity=summary_similarity,
                    tag_overlap_score=tag_overlap,
                    structured_overlap_score=structured_overlap,
                )
            )
        rows.sort(
            key=lambda row: (
                -row.relation_score,
                -row.summary_similarity,
                row.event.event_index,
                row.event.event_id,
            )
        )
        return tuple(rows[: self.config.candidate_top_k])

    def _candidate_relation(
        self,
        new_event: MemoryEvent,
        scored: "_ScoredPriorEvent",
    ) -> MemoryEventRelation:
        now = self._now()
        status = "candidate"
        relation_type = "same_topic_continuation"
        confidence = scored.relation_score
        if scored.relation_score >= self.config.auto_apply_threshold and not _should_use_llm(
            self.llm_provider
        ):
            status = "verified"
        return MemoryEventRelation(
            relation_id=_relation_id(new_event.event_id, scored.event.event_id),
            source_event_id=new_event.event_id,
            target_event_id=scored.event.event_id,
            session_id=new_event.session_id,
            conversation_id=new_event.conversation_id or scored.event.conversation_id,
            relation_type=relation_type,
            direction="newer_updates_prior",
            relation_score=scored.relation_score,
            summary_similarity=scored.summary_similarity,
            tag_overlap_score=scored.tag_overlap_score,
            structured_overlap_score=scored.structured_overlap_score,
            confidence=confidence,
            status=status,
            rationale="Deterministic relation candidate from summary/tag overlap.",
            model=_provider_model_key(self.llm_provider, fallback="deterministic"),
            prompt_version="deterministic-relation-score-v1" if status == "candidate" else "",
            created_at=now,
            updated_at=now,
        )

    async def _judge_relation(
        self,
        relation: MemoryEventRelation,
        new_event: MemoryEvent,
        prior_event: MemoryEvent,
    ) -> tuple[MemoryEventRelation, dict]:
        prompt = _render_relation_prompt(
            new_event=new_event,
            prior_event=prior_event,
            new_summary=self._summary(new_event),
            prior_summary=self._summary(prior_event),
            new_facts=self._facts_for_event(new_event),
            prior_facts=self._facts_for_event(prior_event),
            relation=relation,
        )
        data = {}
        try:
            with memory_llm_log_context(
                relation_id=relation.relation_id,
                source_event_id=new_event.event_id,
                target_event_id=prior_event.event_id,
            ):
                data = await self.llm_provider.complete_json(
                    prompt,
                    system=(
                        "Classify how two closed ctxpress MemoryEvents relate and "
                        "identify fact lifecycle updates. Return only JSON."
                    ),
                    max_tokens=RELATION_LLM_MAX_TOKENS,
                )
        except MemoryLLMProviderError as exc:
            _log.info("event relation LLM failed; keeping candidate error=%s", exc)
            _log.debug("event relation LLM failed", exc_info=True)
            return relation, {}

        relation_type = _relation_type(data.get("relation_type"))
        confidence = _prob(data.get("confidence"), relation.relation_score)
        requires_review = bool(data.get("requires_review"))
        status = "rejected" if relation_type == "unrelated" else "verified"
        if requires_review or relation_type == "conflict":
            status = "requires_review"
        rationale = str(data.get("rationale") or relation.rationale).strip()
        now = self._now()
        return (
            dataclasses.replace(
                relation,
                relation_type=relation_type,
                confidence=confidence,
                status=status,
                rationale=rationale[:1000],
                model=_provider_model_key(self.llm_provider, fallback="deterministic"),
                prompt_version=RELATION_PROMPT_VERSION,
                updated_at=now,
            ),
            data if isinstance(data, dict) else {},
        )

    async def _apply_fact_updates(
        self,
        relation: MemoryEventRelation,
        new_event: MemoryEvent,
        prior_event: MemoryEvent,
        judgment_data: dict | None = None,
    ) -> tuple[FactRevision, ...]:
        if not _store_supports_fact_updates(self.store):
            return ()
        prompt_relation = self.store.get_memory_event_relation(relation.relation_id)
        if not isinstance(prompt_relation, MemoryEventRelation):
            prompt_relation = relation
        if prompt_relation.status == "candidate":
            return ()
        data = judgment_data or {}
        updates = data.get("fact_updates") if isinstance(data, dict) else None
        new_facts = data.get("new_facts") if isinstance(data, dict) else None
        if not isinstance(updates, list):
            updates = []
        if not isinstance(new_facts, list):
            new_facts = []
        turns = self._turns_for_event(new_event)
        content_hash = _relation_content_hash(relation, turns)
        now = self._now()
        persisted: list[FactRevision] = []
        for item in updates:
            if not isinstance(item, dict):
                continue
            operation = _fact_operation(item.get("operation"))
            old_fact_id = _optional_string(item.get("old_fact_id"))
            confidence = _prob(item.get("confidence"), relation.confidence)
            requires_review = bool(item.get("requires_review")) or relation.status == "requires_review"
            new_fact_id = _optional_string(item.get("new_fact_id"))
            new_fact = self._coerce_new_fact(
                item.get("new_fact"),
                event=new_event,
                turns=turns,
                content_hash=content_hash,
                now=now,
            )
            if new_fact is not None:
                written = write_fact_with_lifecycle(self.store, new_fact, now=now)
                new_fact_id = written.fact_id
            if old_fact_id and operation in {"supersede", "deprecate"} and new_fact_id:
                old = self.store.get_fact_record(old_fact_id)
                if isinstance(old, FactRecord) and not requires_review:
                    self.store.write_fact_record(
                        dataclasses.replace(
                            old,
                            status="superseded",
                            superseded_by=new_fact_id,
                            updated_at=now,
                        )
                    )
            revision = FactRevision(
                revision_id=_revision_id(relation.relation_id, old_fact_id, new_fact_id, operation),
                relation_id=relation.relation_id,
                old_fact_id=old_fact_id,
                new_fact_id=new_fact_id,
                operation=operation,
                confidence=confidence,
                status="requires_review" if requires_review else "active",
                rationale=str(item.get("rationale") or relation.rationale or "")[:1000],
                created_at=now,
                updated_at=now,
            )
            self.store.write_fact_revision(revision)
            persisted.append(revision)
        for raw_fact in new_facts:
            new_fact = self._coerce_new_fact(
                raw_fact,
                event=new_event,
                turns=turns,
                content_hash=content_hash,
                now=now,
            )
            if new_fact is None:
                continue
            written = write_fact_with_lifecycle(self.store, new_fact, now=now)
            revision = FactRevision(
                revision_id=_revision_id(relation.relation_id, None, written.fact_id, "derive"),
                relation_id=relation.relation_id,
                old_fact_id=None,
                new_fact_id=written.fact_id,
                operation="derive",
                confidence=written.confidence or relation.confidence,
                status="requires_review" if relation.status == "requires_review" else "active",
                rationale=relation.rationale,
                created_at=now,
                updated_at=now,
            )
            self.store.write_fact_revision(revision)
            persisted.append(revision)
        return tuple(persisted)

    def _coerce_new_fact(
        self,
        raw: object,
        *,
        event: MemoryEvent,
        turns: Sequence[CanonicalTurn],
        content_hash: str,
        now: float,
    ) -> FactRecord | None:
        if not isinstance(raw, dict):
            return None
        what = str(raw.get("what") or raw.get("text") or raw.get("fact") or "").strip()
        if not what:
            return None
        fact = ExtractedMemoryFact(
            subject=str(raw.get("subject") or "conversation"),
            verb=str(raw.get("verb") or "states"),
            object=str(raw.get("object") or "context"),
            what=what,
            fact_type=str(raw.get("fact_type") or "memory"),
            confidence=_optional_prob(raw.get("confidence")),
            importance=_optional_prob(raw.get("importance")),
            rationale=str(raw.get("rationale") or "").strip(),
            source_turn_ids=_string_tuple(raw.get("source_turn_ids")),
        )
        return event_fact_record(
            fact,
            event=event,
            turns=turns,
            event_content_hash=content_hash,
            now=now,
        )

    def _summary(self, event: MemoryEvent) -> EventSummary | None:
        if not event.summary_id or not hasattr(self.store, "get_event_summary"):
            return None
        summary = self.store.get_event_summary(event.summary_id)
        return summary if isinstance(summary, EventSummary) else None

    def _raw_ref(self, event: MemoryEvent) -> RawEventContextRef | None:
        if not event.raw_context_ref_id or not hasattr(self.store, "get_raw_event_context_ref"):
            return None
        raw_ref = self.store.get_raw_event_context_ref(event.raw_context_ref_id)
        return raw_ref if isinstance(raw_ref, RawEventContextRef) else None

    def _turns_for_event(self, event: MemoryEvent) -> tuple[CanonicalTurn, ...]:
        raw_ref = self._raw_ref(event)
        if raw_ref is None or not hasattr(self.store, "get_canonical_turn"):
            return ()
        turns = []
        for turn_id in raw_ref.canonical_turn_ids:
            turn = self.store.get_canonical_turn(turn_id)
            if isinstance(turn, CanonicalTurn):
                turns.append(turn)
        return tuple(turns)

    def _facts_for_event(self, event: MemoryEvent) -> tuple[FactRecord, ...]:
        if not hasattr(self.store, "list_fact_records"):
            return ()
        raw_ref = self._raw_ref(event)
        turn_ids = set(raw_ref.canonical_turn_ids if raw_ref is not None else ())
        source_refs = set(raw_ref.source_refs if raw_ref is not None else ())
        facts = []
        for fact in self.store.list_fact_records(session_id=event.session_id) or []:
            if not isinstance(fact, FactRecord):
                continue
            if fact.status not in {"active", "candidate", "conflict"}:
                continue
            if event.conversation_id and fact.conversation_id not in {event.conversation_id, None}:
                continue
            if turn_ids & set(fact.source_turn_ids) or source_refs & set(fact.source_refs):
                facts.append(fact)
        return tuple(facts)

    def _embedding_vector(self, embedding_ref: str | None) -> tuple[float, ...]:
        if not embedding_ref or not hasattr(self.store, "get_embedding_record"):
            return ()
        record = self.store.get_embedding_record(embedding_ref)
        return record.vector if isinstance(record, EmbeddingRecord) else ()

    def _now(self) -> float:
        import time

        return float(self._clock() if self._clock is not None else time.time())


@dataclasses.dataclass(frozen=True)
class _ScoredPriorEvent:
    event: MemoryEvent
    relation_score: float
    summary_similarity: float
    tag_overlap_score: float
    structured_overlap_score: float


def _render_relation_prompt(
    *,
    new_event: MemoryEvent,
    prior_event: MemoryEvent,
    new_summary: EventSummary | None,
    prior_summary: EventSummary | None,
    new_facts: Sequence[FactRecord],
    prior_facts: Sequence[FactRecord],
    relation: MemoryEventRelation,
) -> str:
    return (
        "Decide how the newer closed MemoryEvent relates to the prior closed MemoryEvent. "
        "Do not merge events. Identify fact lifecycle updates only when supported.\n\n"
        f"Deterministic score: {relation.relation_score:.4f}\n"
        f"Summary similarity: {relation.summary_similarity:.4f}\n"
        f"Tag overlap: {relation.tag_overlap_score:.4f}\n"
        f"Structured overlap: {relation.structured_overlap_score:.4f}\n\n"
        f"Prior Event {prior_event.event_id} index={prior_event.event_index}\n"
        f"Summary: {prior_summary.text if prior_summary else ''}\n"
        f"Keywords: {', '.join(prior_summary.keywords if prior_summary else ())}\n"
        f"Facts:\n{_facts_prompt(prior_facts)}\n\n"
        f"Newer Event {new_event.event_id} index={new_event.event_index}\n"
        f"Summary: {new_summary.text if new_summary else ''}\n"
        f"Keywords: {', '.join(new_summary.keywords if new_summary else ())}\n"
        f"Facts:\n{_facts_prompt(new_facts)}\n\n"
        "Return JSON with keys: relation_type, confidence, direction, rationale, "
        "fact_updates, new_facts, requires_review. relation_type must be one of: "
        + ", ".join(sorted(_RELATION_TYPES))
        + ". fact_updates items may include old_fact_id, operation, new_fact_id, "
        "new_fact, confidence, requires_review, rationale. operation must be one of: "
        + ", ".join(sorted(_FACT_OPERATIONS))
        + "."
    )


def _facts_prompt(facts: Sequence[FactRecord]) -> str:
    if not facts:
        return "(none)"
    lines = []
    for fact in facts[:20]:
        lines.append(
            f"- id={fact.fact_id} status={fact.status} type={fact.fact_type} "
            f"text={fact.what}"
        )
    return "\n".join(lines)


def _store_supports_relations(store) -> bool:
    return all(
        hasattr(store, name)
        for name in (
            "list_memory_events",
            "get_event_summary",
            "get_embedding_record",
            "get_raw_event_context_ref",
            "write_memory_event_relation",
            "get_memory_event_relation",
        )
    )


def _store_supports_fact_updates(store) -> bool:
    return all(
        hasattr(store, name)
        for name in (
            "write_fact_revision",
            "list_fact_records",
            "get_fact_record",
            "write_fact_record",
            "write_fact_link",
        )
    )


def _relation_id(source_event_id: str, target_event_id: str) -> str:
    raw = f"{source_event_id}->{target_event_id}"
    return "rel:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]


def _revision_id(
    relation_id: str,
    old_fact_id: str | None,
    new_fact_id: str | None,
    operation: str,
) -> str:
    raw = f"{relation_id}:{old_fact_id or ''}:{new_fact_id or ''}:{operation}"
    return "frev:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]


def _relation_content_hash(relation: MemoryEventRelation, turns: Sequence[CanonicalTurn]) -> str:
    raw = "\n".join(turn.content_hash or turn.turn_id for turn in turns)
    return text_sha256(f"{relation.relation_id}:{raw}")


def _idf_by_tag(store, session_id: str, events: Sequence[MemoryEvent]) -> dict[str, float]:
    docs: list[set[str]] = []
    for event in events:
        summary = store.get_event_summary(event.summary_id) if event.summary_id else None
        if isinstance(summary, EventSummary):
            docs.append(_summary_tags(summary))
    doc_count = max(1, len(docs))
    df: dict[str, int] = {}
    for tags in docs:
        for tag in tags:
            df[tag] = df.get(tag, 0) + 1
    return {tag: math.log((doc_count + 1) / (count + 1)) + 1.0 for tag, count in df.items()}


def _summary_tags(summary: EventSummary) -> set[str]:
    tags = {_normalize_tag(keyword) for keyword in summary.keywords}
    tags.update(_normalize_tag(token) for token in _TOKEN_RE.findall(summary.text or ""))
    return {tag for tag in tags if tag and len(tag) >= 2}


def _idf_weighted_tag_overlap(
    left: EventSummary,
    right: EventSummary,
    idf: dict[str, float],
) -> float:
    left_tags = _summary_tags(left)
    right_tags = _summary_tags(right)
    union = left_tags | right_tags
    if not union:
        return 0.0
    inter = left_tags & right_tags
    numerator = sum(idf.get(tag, 1.0) for tag in inter)
    denominator = sum(idf.get(tag, 1.0) for tag in union)
    return _clamp01(numerator / denominator if denominator else 0.0)


def _structured_overlap(
    left: RawEventContextRef | None,
    right: RawEventContextRef | None,
) -> float:
    if left is None or right is None:
        return 0.0
    left_refs = {_normalize_tag(ref) for ref in left.source_refs if ref}
    right_refs = {_normalize_tag(ref) for ref in right.source_refs if ref}
    union = left_refs | right_refs
    if not union:
        return 0.0
    return _clamp01(len(left_refs & right_refs) / len(union))


def _weighted_score(
    *,
    summary_similarity: float,
    tag_overlap: float,
    structured_overlap: float,
    config: MemoryRelationConfig,
) -> float:
    weights = (
        config.summary_similarity_weight,
        config.tag_overlap_weight,
        config.structured_overlap_weight,
    )
    total = sum(weights) or 1.0
    return _clamp01(
        (
            weights[0] * summary_similarity
            + weights[1] * tag_overlap
            + weights[2] * structured_overlap
        )
        / total
    )


def _relation_type(raw: object) -> str:
    value = str(raw or "").strip().lower()
    return value if value in _RELATION_TYPES else "same_topic_continuation"


def _fact_operation(raw: object) -> str:
    value = str(raw or "").strip().lower()
    return value if value in _FACT_OPERATIONS else "refine"


def _optional_string(raw: object) -> str | None:
    value = str(raw or "").strip()
    return value or None


def _string_tuple(raw: object) -> tuple[str, ...]:
    if isinstance(raw, (list, tuple, set)):
        return tuple(str(item) for item in raw if str(item).strip())
    if raw is None:
        return ()
    value = str(raw).strip()
    return (value,) if value else ()


def _normalize_tag(value: str) -> str:
    return str(value or "").strip().lower()


def _prob(raw: object, fallback: float) -> float:
    try:
        return _clamp01(float(raw))
    except (TypeError, ValueError):
        return _clamp01(fallback)


def _optional_prob(raw: object) -> float | None:
    if raw is None:
        return None
    try:
        return _clamp01(float(raw))
    except (TypeError, ValueError):
        return None


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _should_use_llm(provider: MemoryLLMProvider | None) -> bool:
    return provider is not None and getattr(provider, "provider", "static") != "static"


def _provider_model_key(provider: MemoryLLMProvider | None, *, fallback: str) -> str:
    if provider is None:
        return fallback
    return getattr(provider, "model_key", "") or f"{provider.provider}:{provider.model}"
