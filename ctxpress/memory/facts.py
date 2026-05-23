"""Fact extraction helpers for the MemoryEvent pipeline."""

from __future__ import annotations

import dataclasses
import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from ctxpress.feedback.model import FactLink, FactRecord
from ctxpress.memory.embeddings import text_sha256
from ctxpress.memory.models import CanonicalTurn, MemoryEvent

MEMORY_FACT_EXTRACTION_SOURCE = "memory-fact-extraction-v1"
MEMORY_FACT_CONSOLIDATION_SOURCE = "memory-event-fact-consolidation-v1"
MEMORY_FACT_FALLBACK_RATIONALE = (
    "Fallback event consolidation from turn-level candidate facts after "
    "event LLM consolidation did not return parseable facts."
)

_FACT_TYPES = {
    "preference",
    "decision",
    "constraint",
    "project_state",
    "task_state",
    "memory",
}
_ACTIVE_FACT_STATUSES = {"active", "candidate", "conflict"}
_WORD_RE = re.compile(r"[\w./#:-]{2,}", re.UNICODE)


@dataclass(frozen=True)
class ExtractedMemoryFact:
    subject: str
    verb: str
    object: str
    what: str
    fact_type: str = "memory"
    confidence: float | None = None
    importance: float | None = None
    rationale: str = ""
    source_turn_ids: tuple[str, ...] = ()


def coerce_memory_facts(raw: object, *, limit: int = 12) -> tuple[ExtractedMemoryFact, ...]:
    """Coerce LLM fact JSON into the ctxpress FactRecord shape.

    The memory pipeline deliberately keeps the durable schema aligned with the
    existing feedback FactRecord model instead of adopting a separate
    virtual-context fact schema.
    """

    if not isinstance(raw, list):
        return ()
    facts: list[ExtractedMemoryFact] = []
    for item in raw:
        if isinstance(item, dict):
            what = _clean_fact(
                str(item.get("what") or item.get("text") or item.get("fact") or "")
            )
            if not what:
                continue
            facts.append(
                ExtractedMemoryFact(
                    subject=_clean_field(item.get("subject"), "conversation"),
                    verb=_clean_field(item.get("verb"), "states"),
                    object=_clean_field(item.get("object"), "context"),
                    what=what,
                    fact_type=_coerce_fact_type(item.get("fact_type")),
                    confidence=_coerce_float(item.get("confidence")),
                    importance=_coerce_float(item.get("importance")),
                    rationale=str(item.get("rationale") or "").strip(),
                    source_turn_ids=_coerce_string_tuple(item.get("source_turn_ids")),
                )
            )
            continue
        what = _clean_fact(str(item or ""))
        if what:
            facts.append(
                ExtractedMemoryFact(
                    subject="conversation",
                    verb="states",
                    object="context",
                    what=what,
                    fact_type="memory",
                )
            )
    return tuple(facts[: max(0, limit)])


def turn_fact_record(
    fact: ExtractedMemoryFact,
    *,
    turn: CanonicalTurn,
    now: float,
) -> FactRecord | None:
    what = _clean_fact(fact.what)
    if not what:
        return None
    subject = _clean_field(fact.subject, "conversation")
    verb = _clean_field(fact.verb, "states")
    obj = _clean_field(fact.object, "context")
    content_hash = turn.content_hash or text_sha256(_turn_text(turn))
    fact_type = _coerce_fact_type(fact.fact_type)
    fact_id = _fact_id(
        "turn",
        turn.session_id,
        content_hash,
        subject,
        verb,
        obj,
        what,
        fact_type,
    )
    return FactRecord(
        fact_id=fact_id,
        subject=subject,
        verb=verb,
        object=obj,
        what=what,
        fact_type=fact_type,  # type: ignore[arg-type]
        status="candidate",
        source="llm",
        confidence=fact.confidence if fact.confidence is not None else 0.74,
        importance=fact.importance if fact.importance is not None else 0.48,
        source_segment_id=None,
        source_turn_ids=(turn.turn_id,),
        source_refs=tuple(turn.source_refs),
        content_hash=content_hash,
        rationale=fact.rationale or f"Extracted during {MEMORY_FACT_EXTRACTION_SOURCE}.",
        created_at=now,
        updated_at=now,
        request_id=turn.request_id or None,
        session_id=turn.session_id,
        conversation_id=turn.conversation_id,
    )


def event_fact_record(
    fact: ExtractedMemoryFact,
    *,
    event: MemoryEvent,
    turns: Sequence[CanonicalTurn],
    event_content_hash: str,
    now: float,
) -> FactRecord | None:
    if not turns:
        return None
    what = _clean_fact(fact.what)
    if not what:
        return None
    subject = _clean_field(fact.subject, "conversation")
    verb = _clean_field(fact.verb, "states")
    obj = _clean_field(fact.object, "context")
    fact_type = _coerce_fact_type(fact.fact_type)
    valid_turn_ids = {turn.turn_id for turn in turns}
    source_turn_ids = tuple(
        turn_id for turn_id in fact.source_turn_ids if turn_id in valid_turn_ids
    )
    if not source_turn_ids:
        source_turn_ids = tuple(turn.turn_id for turn in turns)
    source_refs = _dedupe(ref for turn in turns for ref in turn.source_refs)
    request_id = next((turn.request_id for turn in reversed(turns) if turn.request_id), None)
    fact_id = _fact_id(
        "event",
        event.session_id,
        event_content_hash,
        subject,
        verb,
        obj,
        what,
        fact_type,
    )
    return FactRecord(
        fact_id=fact_id,
        subject=subject,
        verb=verb,
        object=obj,
        what=what,
        fact_type=fact_type,  # type: ignore[arg-type]
        status="active",
        source="llm",
        confidence=fact.confidence if fact.confidence is not None else 0.82,
        importance=fact.importance if fact.importance is not None else 0.58,
        source_segment_id=None,
        source_turn_ids=source_turn_ids,
        source_refs=source_refs,
        content_hash=event_content_hash,
        rationale=fact.rationale or f"Consolidated during {MEMORY_FACT_CONSOLIDATION_SOURCE}.",
        created_at=now,
        updated_at=now,
        request_id=request_id,
        session_id=event.session_id,
        conversation_id=event.conversation_id,
    )


def write_fact_with_lifecycle(store, fact: FactRecord, *, now: float) -> FactRecord:
    if not _store_supports_fact_records(store):
        return fact

    existing_facts = [
        existing
        for existing in store.list_fact_records(session_id=fact.session_id)
        if getattr(existing, "fact_id", "") != fact.fact_id
        and getattr(existing, "status", "") not in {"superseded", "rejected"}
    ]
    current = fact
    for existing in existing_facts:
        relation = fact_relation(current, existing)
        if relation is None:
            continue
        if relation == "same_as":
            if _status_rank(current.status) > _status_rank(existing.status):
                old = dataclasses.replace(
                    existing,
                    status="superseded",
                    superseded_by=current.fact_id,
                    updated_at=now,
                )
                current = dataclasses.replace(
                    current,
                    confidence=_max_optional(existing.confidence, current.confidence),
                    importance=_max_optional(existing.importance, current.importance),
                    source_turn_ids=_merge_tuple(existing.source_turn_ids, current.source_turn_ids),
                    source_refs=_merge_tuple(existing.source_refs, current.source_refs),
                    updated_at=now,
                )
                store.write_fact_record(old)
                store.write_fact_link(_fact_link(current, old, relation, now=now))
                continue
            merged = dataclasses.replace(
                existing,
                confidence=_max_optional(existing.confidence, current.confidence),
                importance=_max_optional(existing.importance, current.importance),
                source_turn_ids=_merge_tuple(existing.source_turn_ids, current.source_turn_ids),
                source_refs=_merge_tuple(existing.source_refs, current.source_refs),
                updated_at=now,
            )
            store.write_fact_record(merged)
            store.write_fact_link(_fact_link(current, merged, relation, now=now))
            if current.status == "active" and existing.status == "active":
                store.write_fact_record(
                    dataclasses.replace(
                        current,
                        status="superseded",
                        superseded_by=merged.fact_id,
                        updated_at=now,
                    )
                )
            return merged
        if relation == "supersedes":
            if current.status == "candidate" and existing.status == "active":
                store.write_fact_link(_fact_link(current, existing, "related_to", now=now))
                continue
            old = dataclasses.replace(
                existing,
                status="superseded",
                superseded_by=current.fact_id,
                updated_at=now,
            )
            store.write_fact_record(old)
            store.write_fact_link(_fact_link(current, old, relation, now=now))
            continue
        if relation == "contradicts":
            current = dataclasses.replace(current, status="conflict", updated_at=now)
            store.write_fact_link(_fact_link(current, existing, relation, now=now))
            continue
        if relation == "related_to":
            store.write_fact_link(_fact_link(current, existing, relation, now=now))

    store.write_fact_record(current)
    return current


def fact_relation(new: FactRecord, existing: FactRecord) -> str | None:
    new_key = _fact_key(new)
    existing_key = _fact_key(existing)
    if new_key == existing_key:
        if _norm(new.what) == _norm(existing.what):
            return "same_as"
        if existing.source == "human" and _has_negation_conflict(new.what, existing.what):
            return "contradicts"
        if _specificity(new.what) >= _specificity(existing.what):
            return "supersedes"
        if _has_negation_conflict(new.what, existing.what):
            return "contradicts"
        return "related_to"
    if new.fact_type == existing.fact_type and _norm(new.object) == _norm(existing.object):
        if _has_negation_conflict(new.what, existing.what):
            return "contradicts"
        return "related_to"
    return None


def active_memory_facts_for_turn(store, turn: CanonicalTurn) -> tuple[FactRecord, ...]:
    if not hasattr(store, "list_fact_records"):
        return ()
    facts = []
    for fact in store.list_fact_records(session_id=turn.session_id) or []:
        if not isinstance(fact, FactRecord):
            continue
        if fact.status not in _ACTIVE_FACT_STATUSES:
            continue
        if turn.turn_id not in set(fact.source_turn_ids):
            continue
        facts.append(fact)
    return tuple(facts)


def fact_search_text(facts: Sequence[FactRecord]) -> str:
    lines = []
    for fact in facts:
        lines.append(
            " ".join(
                part
                for part in (
                    fact.fact_type,
                    fact.subject,
                    fact.verb,
                    fact.object,
                    fact.what,
                    " ".join(fact.source_refs),
                )
                if part
            )
        )
    return "\n".join(lines)


def _store_supports_fact_records(store) -> bool:
    return all(
        hasattr(store, name)
        for name in (
            "write_fact_record",
            "list_fact_records",
            "write_fact_link",
        )
    )


def _fact_id(
    scope: str,
    session_id: str | None,
    content_hash: str,
    subject: str,
    verb: str,
    obj: str,
    what: str,
    fact_type: str,
) -> str:
    raw = (
        f"{scope}:{session_id or ''}:{content_hash}:"
        f"{subject.lower()}:{verb.lower()}:{obj.lower()}:{what.lower()}:{fact_type}"
    )
    return "fact:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]


def _fact_key(fact: FactRecord) -> tuple[str, str, str, str]:
    return (_norm(fact.subject), _norm(fact.verb), _norm(fact.object), fact.fact_type)


def _fact_link(
    source: FactRecord,
    target: FactRecord,
    relation: str,
    *,
    now: float,
) -> FactLink:
    raw = f"{source.fact_id}:{relation}:{target.fact_id}"
    return FactLink(
        link_id="fact_link:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18],
        source_fact_id=source.fact_id,
        target_fact_id=target.fact_id,
        relation=relation,  # type: ignore[arg-type]
        rationale=f"Detected by {MEMORY_FACT_CONSOLIDATION_SOURCE}.",
        confidence=0.72,
        created_at=now,
    )


def _coerce_fact_type(raw: object) -> str:
    value = str(raw or "memory").strip()
    if value in _FACT_TYPES:
        return value
    return "memory"


def _coerce_float(raw: object) -> float | None:
    if isinstance(raw, int | float):
        return max(0.0, min(1.0, float(raw)))
    try:
        return max(0.0, min(1.0, float(str(raw))))
    except (TypeError, ValueError):
        return None


def _coerce_string_tuple(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list | tuple):
        return ()
    out = []
    seen = set()
    for item in raw:
        value = str(item or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
    return tuple(out)


def _clean_field(raw: object, fallback: str) -> str:
    value = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not value:
        return fallback
    return value[:80]


def _clean_fact(value: str) -> str:
    cleaned = re.sub(r"\s+", " ", value).strip()
    return cleaned[:500]


def _norm(value: str) -> str:
    return re.sub(r"\W+", " ", value.lower()).strip()


def _specificity(value: str) -> int:
    terms = set(_WORD_RE.findall(value.lower()))
    entities = re.findall(r"\b[A-Z][A-Za-z0-9_./:-]{2,}\b", value)
    return len(terms) + len(entities) * 2


def _has_negation_conflict(left: str, right: str) -> bool:
    return _negated(left) != _negated(right) and bool(_term_set(left) & _term_set(right))


def _term_set(value: str) -> set[str]:
    return {token.lower() for token in _WORD_RE.findall(value) if len(token) >= 3}


def _negated(value: str) -> bool:
    lowered = f" {value.lower()} "
    return any(
        cue in lowered
        for cue in (" not ", " never ", " don't ", " do not ", "不能", "不要", "不应")
    )


def _status_rank(status: str) -> int:
    return {"candidate": 1, "conflict": 2, "active": 3}.get(status, 0)


def _max_optional(left: float | None, right: float | None) -> float | None:
    values = [value for value in (left, right) if value is not None]
    return max(values) if values else None


def _merge_tuple(left: Sequence[str], right: Sequence[str]) -> tuple[str, ...]:
    return _dedupe((*left, *right))


def _dedupe(values) -> tuple[str, ...]:
    out = []
    seen = set()
    for value in values:
        text = str(value or "")
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return tuple(out)


def _turn_text(turn: CanonicalTurn) -> str:
    return "\n".join(
        part
        for part in (
            f"User: {turn.user_text}" if turn.user_text else "",
            f"Assistant: {turn.assistant_text}" if turn.assistant_text else "",
            f"Tools: {turn.tool_outline}" if turn.tool_outline else "",
        )
        if part
    )
