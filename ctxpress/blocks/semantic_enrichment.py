"""Online semantic segmentation and segment enrichment for HITL Context IDE.

The primary segmentation path is deterministic and cheap: build exchange-like
semantic units, score candidate boundaries, and persist contiguous segments.
Segment summaries can fall back to deterministic extractive output. Fact
records are stricter: they are emitted only from LLM compaction or human
confirmation, never from rule extraction.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import dataclasses
import hashlib
import json
import logging
import re
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from ctxpress.blocks.grouper import group_atoms
from ctxpress.blocks.model import Atom, AtomKind, Segment, SegmentId
from ctxpress.blocks.summarizer import SummaryProviderError
from ctxpress.config import Config
from ctxpress.feedback.model import FactLink, FactRecord, SemanticCandidate, SummaryArtifact
from ctxpress.hitl.summary_fallback import build_extractive_fallback
from ctxpress.observe.events import RequestEnd, RequestStart
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.model import AtomId

_log = logging.getLogger(__name__)

_ONLINE_MODEL = "online-boundary-v1"
_COMPACTOR_MODEL = "segment-compactor-v1"
_LLM_RETRY_COOLDOWN_SECONDS = 300.0
SEMANTIC_COMPACTION_LLM_MAX_TOKENS = 1024

_WORD_RE = re.compile(r"[\w./#:-]{3,}", re.UNICODE)
_PATH_RE = re.compile(r"\b[\w./-]+\.(?:py|ts|tsx|js|jsx|md|json|yaml|yml|toml|rs|go)\b")
_EXPLICIT_SHIFT_RE = re.compile(
    r"\b("
    r"new topic|new question|separate issue|switch|back to|by the way|"
    r"换个问题|另一个|另外|回到|接下来|现在|首先|然后|先提交|继续"
    r")\b",
    re.IGNORECASE,
)
_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "context",
    "message",
    "request",
    "assistant",
    "user",
    "tool",
    "result",
}


class SegmentCompactionProvider(Protocol):
    provider: str
    model: str

    async def complete(self, prompt: str, *, max_tokens: int = 512) -> str:
        """Return a raw completion for segment compaction prompts."""


@dataclass(frozen=True)
class SemanticUnit:
    unit_id: str
    session_id: str
    position: int
    atom_ids: tuple[AtomId, ...]
    kinds: tuple[AtomKind, ...]
    text: str
    tokens: int
    role_mix: str
    text_hash: str
    embedding_ref: str | None = None
    protected: bool = False
    metadata: dict[str, object] = dataclasses.field(default_factory=dict)


@dataclass(frozen=True)
class BoundaryFeatures:
    semantic_shift_adj: float
    semantic_shift_segment: float
    semantic_shift_tail: float
    intent_change: float
    entity_shift: float
    explicit_cue: float
    role_prior: float
    segment_len_pressure: float

    @property
    def score(self) -> float:
        return min(
            1.0,
            0.35 * self.semantic_shift_segment
            + 0.20 * self.semantic_shift_tail
            + 0.15 * self.semantic_shift_adj
            + 0.15 * self.intent_change
            + 0.07 * self.entity_shift
            + 0.05 * self.explicit_cue
            + 0.03 * self.segment_len_pressure,
        )


@dataclass(frozen=True)
class ExtractedFact:
    subject: str
    verb: str
    object: str
    what: str
    fact_type: str = "memory"
    confidence: float | None = None
    importance: float | None = None
    rationale: str = ""


@dataclass(frozen=True)
class SegmentCompactionResult:
    summary: str
    facts: tuple[ExtractedFact, ...]
    source: str
    fallback_reason: str = ""


@dataclass(frozen=True)
class SegmenterPolicy:
    theta_high: float = 0.70
    theta_low: float = 0.45
    min_segment_tokens: int = 80
    target_segment_tokens: int = 900
    hard_max_segment_tokens: int = 2400
    editable_horizon_units: int = 8
    freeze_delay_units: int = 4


@dataclass(frozen=True)
class BoundaryDecision:
    split: bool
    score: float
    reason: str
    provisional: bool = False
    features: BoundaryFeatures | None = None


class OnlineSemanticSegmenter:
    def __init__(self, policy: SegmenterPolicy | None = None, *, clock=None) -> None:
        self.policy = policy or SegmenterPolicy()
        self._clock = clock or time.time

    def segment(
        self,
        *,
        session_id: str,
        atoms: Sequence[Atom],
        raw_body: dict | None,
        existing_segments: Sequence[Segment] | None = None,
    ) -> list[Segment]:
        units = build_semantic_units(atoms, raw_body)
        if not units:
            return []
        return self.segment_units(
            session_id=session_id,
            units=units,
            existing_segments=existing_segments,
        )

    def segment_units(
        self,
        *,
        session_id: str,
        units: Sequence[SemanticUnit],
        existing_segments: Sequence[Segment] | None = None,
    ) -> list[Segment]:
        kept = _stable_segment_prefix(existing_segments or (), units, self.policy)
        covered = {atom_id for segment in kept for atom_id in segment.atom_ids}
        tail_units = [unit for unit in units if not set(unit.atom_ids) <= covered]
        if not tail_units:
            return _refresh_segment_lifecycle(kept, units, self.policy)

        tail_unit_ids = {unit.unit_id for unit in tail_units}
        segments: list[tuple[list[SemanticUnit], BoundaryDecision]] = []
        active: list[SemanticUnit] = []
        active_boundary = BoundaryDecision(True, 1.0, "session_start")
        for unit in units:
            if unit.unit_id not in tail_unit_ids:
                continue
            if not active:
                active = [unit]
                active_boundary = BoundaryDecision(True, 1.0, "tail_start")
                continue
            decision = self._boundary_decision(active, unit)
            if decision.split:
                segments.append((active, active_boundary))
                active = [unit]
                active_boundary = decision
            else:
                active.append(unit)
        if active:
            segments.append((active, active_boundary))

        generated_at = self._clock()
        computed = [
            _segment_from_units(
                session_id,
                len(kept) + index,
                segment_units,
                generated_at,
                status=_segment_status(segment_units, units, boundary, self.policy),
                boundary=boundary,
            )
            for index, (segment_units, boundary) in enumerate(segments)
        ]
        return _refresh_segment_lifecycle([*kept, *computed], units, self.policy)

    def _should_split(self, active: list[SemanticUnit], unit: SemanticUnit) -> bool:
        return self._boundary_decision(active, unit).split

    def _boundary_decision(
        self, active: list[SemanticUnit], unit: SemanticUnit
    ) -> BoundaryDecision:
        active_tokens = sum(item.tokens for item in active)
        if _contains_setup_unit(active) or _is_setup_unit(unit):
            return BoundaryDecision(True, 1.0, "setup_boundary")
        if _starts_current_request(unit):
            return BoundaryDecision(True, 1.0, "current_request_boundary")
        if active_tokens >= self.policy.hard_max_segment_tokens:
            return BoundaryDecision(True, 1.0, "hard_max_tokens")

        previous = active[-1]
        features = boundary_features(active, previous, unit, self.policy)
        if active_tokens < self.policy.min_segment_tokens:
            return BoundaryDecision(False, features.score, "below_min_segment", features=features)
        if features.score >= self.policy.theta_high:
            return BoundaryDecision(
                True,
                features.score,
                "high_confidence_shift",
                features=features,
            )
        if features.score >= self.policy.theta_low and (
            _starts_user_exchange(unit)
            or features.explicit_cue > 0
            or features.segment_len_pressure >= 0.8
        ):
            return BoundaryDecision(
                True,
                features.score,
                "provisional_shift",
                provisional=True,
                features=features,
            )
        if _starts_user_exchange(unit) and active_tokens >= self.policy.target_segment_tokens:
            return BoundaryDecision(
                True,
                features.score,
                "length_pressure_user_boundary",
                provisional=True,
                features=features,
            )
        return BoundaryDecision(False, features.score, "continue_segment", features=features)


class SemanticEnrichmentScheduler:
    def __init__(
        self,
        config: Config,
        provider: SegmentCompactionProvider | None,
        store,
        counter: TokenCounter,
        *,
        clock=None,
    ) -> None:
        self.config = config
        self.provider = provider
        self.store = store
        self.counter = counter
        self.segmenter = OnlineSemanticSegmenter(clock=clock)
        self._clock = clock or time.time
        self._starts: dict[str, RequestStart] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def handle_event(self, event) -> None:
        if isinstance(event, RequestStart):
            if event.raw_body is not None:
                self._starts[event.request_id] = event
            return
        if not isinstance(event, RequestEnd):
            return
        start = self._starts.pop(event.request_id, None)
        if start is None or start.raw_body is None:
            return
        if start.format == "unknown" or event.error is not None or event.status_code >= 400:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(
            self.enrich_payload(
                raw_body=start.raw_body,
                fmt_name=start.format,
                request_id=start.request_id,
                session_id=start.session_id,
                conversation_id=None,
                allow_llm=False,
            )
        )
        self._tasks[start.request_id] = task
        task.add_done_callback(lambda _done, rid=start.request_id: self._tasks.pop(rid, None))

    async def aclose(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()

    async def enrich_review(self, review, *, allow_llm: bool = False) -> list[Segment]:
        segments = self.ensure_segments(
            raw_body=getattr(review, "raw_body", None),
            atoms=list(getattr(review, "atoms", ()) or ()),
            session_id=str(getattr(review, "session_id", "")),
        )
        await self.compact_segments(
            raw_body=getattr(review, "raw_body", None),
            atoms=list(getattr(review, "atoms", ()) or ()),
            segments=segments,
            request_id=str(getattr(review, "request_id", "")),
            session_id=str(getattr(review, "session_id", "")),
            conversation_id=getattr(review, "conversation_id", None),
            allow_llm=allow_llm,
        )
        return segments

    async def enrich_payload(
        self,
        *,
        raw_body: dict,
        fmt_name: str,
        request_id: str,
        session_id: str,
        conversation_id: str | None,
        allow_llm: bool,
    ) -> list[Segment]:
        atoms = group_atoms(
            raw_body, fmt_name, request_id, session_id, self.counter, conversation_id
        )
        segments = self.ensure_segments(raw_body=raw_body, atoms=atoms, session_id=session_id)
        await self.compact_segments(
            raw_body=raw_body,
            atoms=atoms,
            segments=segments,
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            allow_llm=allow_llm,
        )
        return segments

    def ensure_segments(
        self,
        *,
        raw_body: dict | None,
        atoms: list[Atom],
        session_id: str,
    ) -> list[Segment]:
        if not atoms or not _store_supports_segments(self.store):
            return []
        units = build_semantic_units(atoms, raw_body)
        if hasattr(self.store, "write_semantic_units"):
            self.store.write_semantic_units(session_id, units)
        existing = []
        if hasattr(self.store, "get_segments"):
            existing = list(self.store.get_segments(session_id) or [])
        segments = self.segmenter.segment_units(
            session_id=session_id,
            units=units,
            existing_segments=existing,
        )
        self.store.write_segments(session_id, segments)
        return segments

    async def compact_segments(
        self,
        *,
        raw_body: dict | None,
        atoms: list[Atom],
        segments: Sequence[Segment],
        request_id: str,
        session_id: str,
        conversation_id: str | None,
        allow_llm: bool,
    ) -> None:
        if not segments or not _store_supports_enrichment(self.store):
            return
        atom_by_id = {atom.atom_id: atom for atom in atoms}
        for segment in segments:
            segment_atoms = [atom_by_id[aid] for aid in segment.atom_ids if aid in atom_by_id]
            if not segment_atoms:
                continue
            await self._compact_one(
                raw_body=raw_body,
                segment=segment,
                atoms=segment_atoms,
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                allow_llm=allow_llm,
            )

    async def _compact_one(
        self,
        *,
        raw_body: dict | None,
        segment: Segment,
        atoms: list[Atom],
        request_id: str,
        session_id: str,
        conversation_id: str | None,
        allow_llm: bool,
    ) -> None:
        content_hash = segment_content_hash(atoms)
        existing = _active_summary_artifact(self.store, str(segment.segment_id), content_hash)
        if existing is not None:
            if existing.source != "rule" or not allow_llm:
                return
            if _is_recent_llm_failure(existing, self._clock()):
                return

        result = await self._compact_text(
            raw_body=raw_body,
            segment=segment,
            atoms=atoms,
            allow_llm=allow_llm,
        )
        now = self._clock()
        source_refs = tuple(_source_ref(atom) for atom in atoms)
        summary = SummaryArtifact(
            summary_id=_summary_id(segment, content_hash),
            target_block_id=str(segment.segment_id),
            resolved_atom_ids=tuple(str(atom.atom_id) for atom in atoms),
            content_hash=content_hash,
            summary_text=result.summary,
            source=result.source,
            trust_level="generated",
            status="active",
            freshness="fresh",
            created_by=_summary_created_by(result),
            created_at=now if existing is None else existing.created_at,
            updated_at=now,
            source_refs=source_refs,
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
        )
        self.store.write_summary_artifact(summary)

        for fact in result.facts:
            record = _fact_record(
                fact,
                segment=segment,
                atoms=atoms,
                content_hash=content_hash,
                source_refs=source_refs,
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                now=now,
            )
            if record is None:
                continue
            persisted = self._write_fact_with_lifecycle(record, now=now)
            candidate = _semantic_candidate_from_fact(persisted)
            if candidate is not None and hasattr(self.store, "write_semantic_candidate"):
                self.store.write_semantic_candidate(candidate)

    async def _compact_text(
        self,
        *,
        raw_body: dict | None,
        segment: Segment,
        atoms: list[Atom],
        allow_llm: bool,
    ) -> SegmentCompactionResult:
        if allow_llm and self.provider is not None and hasattr(self.provider, "complete"):
            prompt = render_segment_compaction_prompt(segment, atoms, raw_body)
            try:
                with _llm_status("ctxpress 正在调用 LLM 生成 HITL summary/facts..."):
                    raw = await self.provider.complete(
                        prompt,
                        max_tokens=SEMANTIC_COMPACTION_LLM_MAX_TOKENS,
                    )
                parsed = _parse_compactor_json(raw)
                summary = str(parsed.get("summary") or "").strip()
                facts = _coerce_structured_facts(parsed.get("facts"))
                if summary:
                    return SegmentCompactionResult(summary, tuple(facts), "llm")
            except SummaryProviderError as exc:
                _log.info(
                    "segment compactor provider failed for %s: %s; using fallback",
                    segment.segment_id,
                    exc,
                )
                fallback_reason = "llm_failed"
            except (json.JSONDecodeError, ValueError, SyntaxError) as exc:
                _log.info(
                    "segment compactor returned non-strict JSON for %s: %s; using fallback",
                    segment.segment_id,
                    exc,
                )
                fallback_reason = "llm_failed"
            except Exception:
                _log.warning("segment compactor failed for %s", segment.segment_id, exc_info=True)
                fallback_reason = "llm_failed"
            else:
                fallback_reason = "llm_failed"
        else:
            fallback_reason = "no_llm"

        fallback = build_extractive_fallback(
            label=segment.label,
            atoms=atoms,
            raw_body=raw_body,
            counter=self.counter,
        )
        summary = f"{fallback.topic_label}\n{fallback.text}".strip()
        return SegmentCompactionResult(summary, (), "rule", fallback_reason)

    def _write_fact_with_lifecycle(self, fact: FactRecord, *, now: float) -> FactRecord:
        if not _store_supports_fact_records(self.store):
            return fact

        existing_facts = [
            existing
            for existing in self.store.list_fact_records(session_id=fact.session_id)
            if getattr(existing, "fact_id", "") != fact.fact_id
            and getattr(existing, "status", "") not in {"superseded", "rejected"}
        ]
        current = fact
        for existing in existing_facts:
            relation = _fact_relation(current, existing)
            if relation is None:
                continue
            if relation == "same_as":
                merged = dataclasses.replace(
                    existing,
                    confidence=_max_optional(existing.confidence, current.confidence),
                    importance=_max_optional(existing.importance, current.importance),
                    source_turn_ids=_merge_tuple(existing.source_turn_ids, current.source_turn_ids),
                    source_refs=_merge_tuple(existing.source_refs, current.source_refs),
                    updated_at=now,
                )
                self.store.write_fact_record(merged)
                self.store.write_fact_link(_fact_link(current, merged, relation, now=now))
                return merged
            if relation == "supersedes":
                old = dataclasses.replace(
                    existing,
                    status="superseded",
                    superseded_by=current.fact_id,
                    updated_at=now,
                )
                self.store.write_fact_record(old)
                self.store.write_fact_link(_fact_link(current, old, relation, now=now))
                continue
            if relation == "contradicts":
                current = dataclasses.replace(current, status="conflict", updated_at=now)
                self.store.write_fact_link(_fact_link(current, existing, relation, now=now))
                continue
            if relation == "related_to":
                self.store.write_fact_link(_fact_link(current, existing, relation, now=now))

        self.store.write_fact_record(current)
        return current


def build_semantic_units(atoms: Sequence[Atom], raw_body: dict | None) -> list[SemanticUnit]:
    units: list[SemanticUnit] = []
    active: list[Atom] = []

    def flush() -> None:
        if not active:
            return
        position = len(units)
        text = "\n\n".join(_atom_text(raw_body, atom).strip() or atom.summary_l1 for atom in active)
        content_key = ":".join(atom.content_hash for atom in active)
        unit_hash = hashlib.sha256(content_key.encode()).hexdigest()[:12]
        text_hash = hashlib.sha256(text.encode()).hexdigest()[:16]
        kinds = tuple(atom.kind for atom in active)
        units.append(
            SemanticUnit(
                unit_id=f"unit:{unit_hash}",
                session_id=active[0].session_id,
                position=position,
                atom_ids=tuple(atom.atom_id for atom in active),
                kinds=kinds,
                text=text,
                tokens=sum(atom.tokens for atom in active),
                role_mix="+".join(kind.value for kind in kinds),
                text_hash=text_hash,
                protected=any(atom.protected for atom in active),
                metadata={
                    "source": "atom_exchange_builder",
                    "atom_count": len(active),
                    "json_paths": [
                        path for atom in active for path in getattr(atom, "json_paths", ())
                    ],
                },
            )
        )
        active.clear()

    for atom in sorted(atoms, key=lambda item: item.position):
        if atom.kind in {AtomKind.SYSTEM_PROMPT, AtomKind.TOOLS_DEF}:
            flush()
            active.append(atom)
            flush()
            continue
        if atom.kind == AtomKind.USER_MSG:
            flush()
        active.append(atom)
    flush()
    return units


def boundary_features(
    active: Sequence[SemanticUnit],
    previous: SemanticUnit,
    current: SemanticUnit,
    policy: SegmenterPolicy | None = None,
) -> BoundaryFeatures:
    policy = policy or SegmenterPolicy()
    active_text = " ".join(unit.text for unit in active)
    active_tail = " ".join(unit.text for unit in active[-2:])
    current_text = current.text
    active_tokens = sum(unit.tokens for unit in active)

    previous_terms = _term_set(previous.text)
    current_terms = _term_set(current_text)
    segment_terms = _term_set(active_text)
    tail_terms = _term_set(active_tail)
    active_entities = _entity_set(active_text)
    current_entities = _entity_set(current_text)

    return BoundaryFeatures(
        semantic_shift_adj=1.0 - _jaccard(previous_terms, current_terms),
        semantic_shift_segment=1.0 - _jaccard(segment_terms, current_terms),
        semantic_shift_tail=1.0 - _jaccard(tail_terms, current_terms),
        intent_change=0.0 if _intent(active_tail) == _intent(current_text) else 1.0,
        entity_shift=1.0 - _jaccard(active_entities, current_entities),
        explicit_cue=1.0 if _EXPLICIT_SHIFT_RE.search(current_text) else 0.0,
        role_prior=1.0 if _starts_user_exchange(current) else 0.0,
        segment_len_pressure=min(1.0, active_tokens / max(1, policy.target_segment_tokens)),
    )


def segment_content_hash(atoms: Sequence[Atom]) -> str:
    raw = ":".join(atom.content_hash for atom in atoms)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def render_segment_compaction_prompt(
    segment: Segment,
    atoms: Sequence[Atom],
    raw_body: dict | None,
) -> str:
    atom_lines = "\n\n".join(
        f"[{atom.atom_id} | {atom.kind} | {atom.tokens} tokens]\n"
        f"{_atom_text(raw_body, atom).strip() or atom.summary_l1}"
        for atom in atoms
    )
    return (
        "Compact this ctxpress semantic segment for a human HITL Context IDE.\n"
        "Return strict JSON with keys: summary, facts.\n"
        "summary: concise segment-level meaning, <= 120 words.\n"
        "facts: array of structured durable facts worth reusing later. "
        "Only include high-value preferences, decisions, constraints, project state, "
        "task state, or memory. Do not include transient process chatter. "
        "Each fact must be an object with subject, verb, object, what, fact_type, "
        "confidence, importance, and rationale.\n\n"
        "Allowed fact_type values: preference, decision, constraint, project_state, "
        "task_state, memory.\n"
        "Use `what` as the concise user-facing fact sentence.\n\n"
        f"Segment label: {segment.label}\n"
        f"Atoms:\n{atom_lines}\n\n"
        'Output JSON only: {"summary":"...","facts":[{"subject":"user",'
        '"verb":"prefers","object":"HITL facts","what":"...",'
        '"fact_type":"preference","confidence":0.86,"importance":0.7,'
        '"rationale":"..."}]}'
    )


def _segment_from_units(
    session_id: str,
    position: int,
    units: Sequence[SemanticUnit],
    generated_at: float,
    *,
    status: str,
    boundary: BoundaryDecision,
) -> Segment:
    atom_ids = tuple(atom_id for unit in units for atom_id in unit.atom_ids)
    content_key = ":".join(unit.unit_id for unit in units)
    label = _segment_label(units)
    segment_id = SegmentId(
        "seg:online:"
        + hashlib.sha256(f"{session_id}:{position}:{content_key}".encode()).hexdigest()[:16]
    )
    return Segment(
        segment_id=segment_id,
        session_id=session_id,
        label=label,
        position=position,
        atom_ids=atom_ids,
        generated_at=generated_at,
        provider="rule",
        model=_ONLINE_MODEL,
        manual_locked=False,
        status=status,
        boundary_confidence=boundary.score,
        thread_id=_thread_id(units, label),
        start_unit_id=units[0].unit_id if units else "",
        end_unit_id=units[-1].unit_id if units else "",
        tokens=sum(unit.tokens for unit in units),
        metadata={
            "boundary_reason": boundary.reason,
            "boundary_provisional": boundary.provisional,
            "boundary_features": _features_dict(boundary.features),
            "unit_ids": [unit.unit_id for unit in units],
            "start_unit_position": units[0].position if units else 0,
            "end_unit_position": units[-1].position if units else 0,
            "index_terms": _top_terms(" ".join(unit.text for unit in units))[:12],
        },
    )


def _stable_segment_prefix(
    existing: Sequence[Segment],
    units: Sequence[SemanticUnit],
    policy: SegmenterPolicy,
) -> list[Segment]:
    if not existing or not units:
        return []
    unit_pos_by_atom = {atom_id: unit.position for unit in units for atom_id in unit.atom_ids}
    freeze_before = max(0, len(units) - policy.editable_horizon_units)
    kept: list[Segment] = []
    expected_atom_prefix: list[AtomId] = []
    for segment in sorted(existing, key=lambda item: item.position):
        if segment.status == "provisional":
            break
        positions = [unit_pos_by_atom.get(atom_id) for atom_id in segment.atom_ids]
        if not positions or any(position is None for position in positions):
            break
        if max(position for position in positions if position is not None) >= freeze_before:
            break
        if any(_starts_current_request(unit) for unit in units if unit.position in positions):
            break
        expected_atom_prefix.extend(segment.atom_ids)
        kept.append(
            dataclasses.replace(
                segment,
                position=len(kept),
                status="frozen",
                metadata={**dict(segment.metadata), "lifecycle_reason": "stable_prefix"},
            )
        )

    chronological_atoms = [atom_id for unit in units for atom_id in unit.atom_ids]
    if chronological_atoms[: len(expected_atom_prefix)] != expected_atom_prefix:
        return []
    return kept


def _refresh_segment_lifecycle(
    segments: Sequence[Segment],
    units: Sequence[SemanticUnit],
    policy: SegmenterPolicy,
) -> list[Segment]:
    unit_pos_by_atom = {atom_id: unit.position for unit in units for atom_id in unit.atom_ids}
    refreshed: list[Segment] = []
    for index, segment in enumerate(sorted(segments, key=lambda item: item.position)):
        positions = [
            unit_pos_by_atom.get(atom_id)
            for atom_id in segment.atom_ids
            if unit_pos_by_atom.get(atom_id) is not None
        ]
        status = segment.status
        if positions:
            end_position = max(positions)
            if any(_starts_current_request(unit) for unit in units if unit.position in positions):
                status = "provisional"
            elif end_position < max(0, len(units) - policy.freeze_delay_units):
                status = "frozen"
            elif segment.status == "provisional":
                status = "provisional"
            else:
                status = "committed"
        refreshed.append(dataclasses.replace(segment, position=index, status=status))
    return refreshed


def _segment_status(
    segment_units: Sequence[SemanticUnit],
    all_units: Sequence[SemanticUnit],
    boundary: BoundaryDecision,
    policy: SegmenterPolicy,
) -> str:
    if boundary.provisional:
        return "provisional"
    if any(_starts_current_request(unit) for unit in segment_units):
        return "provisional"
    end_position = segment_units[-1].position if segment_units else 0
    if end_position < max(0, len(all_units) - policy.freeze_delay_units):
        return "frozen"
    return "committed"


def _thread_id(units: Sequence[SemanticUnit], label: str) -> str | None:
    if any(_is_setup_unit(unit) or _starts_current_request(unit) for unit in units):
        return None
    terms = _top_terms(" ".join(unit.text for unit in units))
    key = " ".join(terms[:6]) or label
    if not key.strip():
        return None
    return "thread:" + hashlib.sha256(key.lower().encode()).hexdigest()[:12]


def _features_dict(features: BoundaryFeatures | None) -> dict[str, float]:
    if features is None:
        return {}
    return {
        "semantic_shift_adj": features.semantic_shift_adj,
        "semantic_shift_segment": features.semantic_shift_segment,
        "semantic_shift_tail": features.semantic_shift_tail,
        "intent_change": features.intent_change,
        "entity_shift": features.entity_shift,
        "explicit_cue": features.explicit_cue,
        "role_prior": features.role_prior,
        "segment_len_pressure": features.segment_len_pressure,
        "score": features.score,
    }


def _segment_label(units: Sequence[SemanticUnit]) -> str:
    if any(_starts_current_request(unit) for unit in units):
        return "Current request"
    kinds = {kind for unit in units for kind in unit.kinds}
    if kinds == {AtomKind.SYSTEM_PROMPT}:
        return "System prompt"
    if kinds == {AtomKind.TOOLS_DEF}:
        return "Tool definitions"
    text = " ".join(unit.text for unit in units)
    paths = _PATH_RE.findall(text)
    if paths:
        return paths[0][:80]
    terms = _top_terms(text)
    if terms:
        return " / ".join(terms[:4])[:80]
    first = text.strip().splitlines()[0] if text.strip() else "Context segment"
    return first[:80]


def _starts_user_exchange(unit: SemanticUnit) -> bool:
    return bool(unit.kinds and unit.kinds[0] == AtomKind.USER_MSG)


def _is_setup_unit(unit: SemanticUnit) -> bool:
    return all(kind in {AtomKind.SYSTEM_PROMPT, AtomKind.TOOLS_DEF} for kind in unit.kinds)


def _contains_setup_unit(units: Sequence[SemanticUnit]) -> bool:
    return any(_is_setup_unit(unit) for unit in units)


def _starts_current_request(unit: SemanticUnit) -> bool:
    return _starts_user_exchange(unit) and unit.protected


def _term_set(text: str) -> set[str]:
    return {
        match.group(0).lower()
        for match in _WORD_RE.finditer(text)
        if match.group(0).lower() not in _STOPWORDS
    }


def _entity_set(text: str) -> set[str]:
    terms = _term_set(text)
    return {
        term
        for term in terms
        if "/" in term or "." in term or "_" in term or term.startswith("#") or len(term) >= 9
    }


def _top_terms(text: str) -> list[str]:
    counts: dict[str, int] = {}
    for term in _term_set(text):
        if len(term) < 4:
            continue
        counts[term] = counts.get(term, 0) + 1
    return [
        term for term, _count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:8]
    ]


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _intent(text: str) -> str:
    lowered = text.lower()
    if "?" in text or "？" in text:
        return "question"
    if _EXPLICIT_SHIFT_RE.search(text):
        return "new_task"
    if any(cue in lowered for cue in ("fix", "implement", "add", "remove", "update")):
        return "change_request"
    if any(cue in text for cue in ("修复", "实现", "添加", "删除", "更新")):
        return "change_request"
    if any(cue in lowered for cue in ("error", "failed", "bug")) or any(
        cue in text for cue in ("错误", "失败", "bug")
    ):
        return "debug"
    return "discussion"


def _atom_text(raw_body: dict | None, atom: Atom) -> str:
    if raw_body is None:
        return atom.summary_l1
    parts: list[str] = []
    for path in atom.json_paths:
        value = _resolve_json_path(raw_body, path)
        if value is None:
            continue
        parts.append(_value_text(value))
    return "\n\n".join(part for part in parts if part)


def _resolve_json_path(payload: dict, path: str):
    if not path.startswith("/"):
        return None
    current: object = payload
    for part in path.strip("/").split("/"):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def _value_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        content = value.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return " ".join(_value_text(item) for item in content)
        if "text" in value:
            return str(value.get("text") or "")
    if isinstance(value, list):
        return " ".join(_value_text(item) for item in value)
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(value)


def _clean_fact(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" -•\t")
    if len(text) < 12:
        return ""
    if len(text) > 240:
        text = text[:239].rstrip() + "..."
    return text


def _parse_compactor_json(raw: str) -> dict:
    text = _strip_code_fence(raw.strip())
    candidates = _json_candidates(text)
    last_error: Exception | None = None
    for candidate in candidates:
        for variant in (candidate, _repair_jsonish(candidate)):
            try:
                data = json.loads(variant)
            except json.JSONDecodeError as exc:
                last_error = exc
            else:
                if not isinstance(data, dict):
                    raise ValueError("segment compactor response must be a JSON object")
                return data
            try:
                data = ast.literal_eval(variant)
            except (SyntaxError, ValueError) as exc:
                last_error = exc
            else:
                if not isinstance(data, dict):
                    raise ValueError("segment compactor response must be a JSON object")
                return data
    if last_error is not None:
        raise ValueError("segment compactor response is not valid JSON") from last_error
    raise ValueError("segment compactor response is empty")


def _strip_code_fence(text: str) -> str:
    if not text.startswith("```"):
        return text
    lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
    return "\n".join(lines).strip()


def _json_candidates(text: str) -> list[str]:
    candidates = [text]
    extracted = _extract_first_json_object(text)
    if extracted and extracted != text:
        candidates.insert(0, extracted)
    result: list[str] = []
    for candidate in candidates:
        clean = candidate.strip()
        if clean and clean not in result:
            result.append(clean)
    return result


def _extract_first_json_object(text: str) -> str:
    start = text.find("{")
    if start < 0:
        return ""
    depth = 0
    in_string = False
    quote = ""
    escaped = False
    for index, char in enumerate(text[start:], start=start):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                in_string = False
            continue
        if char in {"'", '"'}:
            in_string = True
            quote = char
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1].strip()
    return ""


def _repair_jsonish(text: str) -> str:
    repaired = re.sub(r",\s*([}\]])", r"\1", text.strip())
    repaired = re.sub(r"([{,]\s*)([A-Za-z_][\w-]*)(\s*:)", r'\1"\2"\3', repaired)
    return repaired


def _coerce_structured_facts(raw: object) -> list[ExtractedFact]:
    if not isinstance(raw, list):
        return []
    facts: list[ExtractedFact] = []
    for item in raw:
        if isinstance(item, dict):
            what = _clean_fact(str(item.get("what") or item.get("text") or item.get("fact") or ""))
            if not what:
                continue
            facts.append(
                ExtractedFact(
                    subject=_clean_field(item.get("subject"), "conversation"),
                    verb=_clean_field(item.get("verb"), "states"),
                    object=_clean_field(item.get("object"), "context"),
                    what=what,
                    fact_type=_coerce_fact_type(item.get("fact_type")),
                    confidence=_coerce_float(item.get("confidence")),
                    importance=_coerce_float(item.get("importance")),
                    rationale=str(item.get("rationale") or "").strip(),
                )
            )
        else:
            what = _clean_fact(str(item or ""))
            if what:
                facts.append(
                    ExtractedFact(
                        subject="conversation",
                        verb="states",
                        object="context",
                        what=what,
                        fact_type="memory",
                    )
                )
    return facts[:12]


def _coerce_fact_type(raw: object) -> str:
    value = str(raw or "memory").strip()
    if value in {
        "preference",
        "decision",
        "constraint",
        "project_state",
        "task_state",
        "memory",
    }:
        return value
    return "memory"


def _coerce_float(raw: object) -> float | None:
    if isinstance(raw, int | float):
        return max(0.0, min(1.0, float(raw)))
    try:
        return max(0.0, min(1.0, float(str(raw))))
    except (TypeError, ValueError):
        return None


def _clean_field(raw: object, fallback: str) -> str:
    value = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not value:
        return fallback
    return value[:80]


def _source_ref(atom: Atom) -> str:
    path = atom.json_paths[0] if atom.json_paths else "/"
    return f"source:{atom.request_id}:{path}"


def _summary_id(segment: Segment, content_hash: str) -> str:
    raw = f"{segment.segment_id}:{content_hash}"
    return "summary:segment:" + hashlib.sha256(raw.encode()).hexdigest()[:16]


def _fact_record(
    fact: ExtractedFact,
    *,
    segment: Segment,
    atoms: Sequence[Atom],
    content_hash: str,
    source_refs: tuple[str, ...],
    request_id: str,
    session_id: str,
    conversation_id: str | None,
    now: float,
) -> FactRecord | None:
    what = _clean_fact(fact.what)
    if not what:
        return None
    subject = _clean_field(fact.subject, "conversation")
    verb = _clean_field(fact.verb, "states")
    obj = _clean_field(fact.object, "context")
    raw = (
        f"{session_id}:{content_hash}:{subject.lower()}:{verb.lower()}:{obj.lower()}:{what.lower()}"
    )
    fact_id = "fact:" + hashlib.sha256(raw.encode()).hexdigest()[:16]
    confidence = fact.confidence if fact.confidence is not None else 0.78
    importance = fact.importance if fact.importance is not None else 0.5
    return FactRecord(
        fact_id=fact_id,
        subject=subject,
        verb=verb,
        object=obj,
        what=what,
        fact_type=_coerce_fact_type(fact.fact_type),
        status="candidate",
        source="llm",
        confidence=confidence,
        importance=importance,
        source_segment_id=str(segment.segment_id),
        source_turn_ids=tuple(str(atom.atom_id) for atom in atoms),
        source_refs=source_refs,
        content_hash=content_hash,
        rationale=fact.rationale or f"Extracted during {_COMPACTOR_MODEL}.",
        created_at=now,
        updated_at=now,
        request_id=request_id,
        session_id=session_id,
        conversation_id=conversation_id,
    )


def _semantic_candidate_from_fact(fact: FactRecord) -> SemanticCandidate | None:
    if fact.source != "llm" or fact.status not in {"candidate", "conflict"}:
        return None
    candidate_id = "cand:" + fact.fact_id
    return SemanticCandidate(
        candidate_id=candidate_id,
        kind="fact",
        text=fact.what,
        state="candidate",
        source="llm",
        confidence=fact.confidence,
        target_block_id=fact.source_segment_id,
        resolved_atom_ids=fact.source_turn_ids,
        content_hash=fact.content_hash,
        source_refs=fact.source_refs,
        rationale=json.dumps(
            {"fact": fact.as_dict(), "source": _COMPACTOR_MODEL},
            ensure_ascii=False,
            sort_keys=True,
        ),
        created_at=fact.created_at,
        updated_at=fact.updated_at,
        request_id=fact.request_id,
        session_id=fact.session_id,
        conversation_id=fact.conversation_id,
        suppression_key=hashlib.sha256(fact.what.lower().encode()).hexdigest()[:16],
    )


def _fact_relation(new: FactRecord, existing: FactRecord) -> str | None:
    if (
        new.source_segment_id == existing.source_segment_id
        and new.content_hash == existing.content_hash
    ):
        return None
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


def _fact_key(fact: FactRecord) -> tuple[str, str, str, str]:
    return (_norm(fact.subject), _norm(fact.verb), _norm(fact.object), fact.fact_type)


def _norm(value: str) -> str:
    return re.sub(r"\W+", " ", value.lower()).strip()


def _specificity(value: str) -> int:
    return len(_term_set(value)) + len(_entity_set(value)) * 2


def _has_negation_conflict(left: str, right: str) -> bool:
    return _negated(left) != _negated(right) and bool(_term_set(left) & _term_set(right))


def _negated(value: str) -> bool:
    lowered = value.lower()
    return any(
        cue in lowered for cue in (" not ", " never ", "don't", "do not", "不能", "不要", "不应")
    )


def _fact_link(
    source: FactRecord,
    target: FactRecord,
    relation: str,
    *,
    now: float,
) -> FactLink:
    raw = f"{source.fact_id}:{relation}:{target.fact_id}"
    return FactLink(
        link_id="fact_link:" + hashlib.sha256(raw.encode()).hexdigest()[:16],
        source_fact_id=source.fact_id,
        target_fact_id=target.fact_id,
        relation=relation,  # type: ignore[arg-type]
        rationale=f"Detected by {_COMPACTOR_MODEL} lifecycle update.",
        confidence=0.72,
        created_at=now,
    )


def _merge_tuple(left: tuple[str, ...], right: tuple[str, ...]) -> tuple[str, ...]:
    result: list[str] = []
    for value in (*left, *right):
        if value not in result:
            result.append(value)
    return tuple(result)


def _max_optional(left: float | None, right: float | None) -> float | None:
    if left is None:
        return right
    if right is None:
        return left
    return max(left, right)


def _active_summary_artifact(store, target_block_id: str, content_hash: str):
    if store is None or not hasattr(store, "list_summary_artifacts"):
        return None
    rows = store.list_summary_artifacts(
        target_block_id=target_block_id,
        content_hash=content_hash,
        status="active",
    )
    if not rows:
        return None
    return rows[0]


def _summary_created_by(result: SegmentCompactionResult) -> str:
    if result.source == "llm":
        return "ctxpress:llm"
    if result.fallback_reason == "llm_failed":
        return "ctxpress:llm_failed"
    return "ctxpress:extractive"


def _is_recent_llm_failure(artifact, now: float) -> bool:
    if str(getattr(artifact, "created_by", "")) != "ctxpress:llm_failed":
        return False
    updated_at = float(getattr(artifact, "updated_at", 0.0) or 0.0)
    return now - updated_at < _LLM_RETRY_COOLDOWN_SECONDS


def _store_supports_segments(store) -> bool:
    return store is not None and hasattr(store, "get_segments") and hasattr(store, "write_segments")


def _store_supports_enrichment(store) -> bool:
    return (
        store is not None
        and hasattr(store, "write_summary_artifact")
        and hasattr(store, "list_summary_artifacts")
        and hasattr(store, "write_semantic_candidate")
    )


def _store_supports_fact_records(store) -> bool:
    return (
        store is not None
        and hasattr(store, "write_fact_record")
        and hasattr(store, "list_fact_records")
        and hasattr(store, "write_fact_link")
    )


@contextlib.contextmanager
def _llm_status(message: str):
    if not sys.stderr.isatty():
        yield
        return
    try:
        from rich.console import Console

        console = Console(stderr=True)
    except Exception:
        status = contextlib.nullcontext()
    else:
        status = console.status(message, spinner="dots")
    with status:
        yield
