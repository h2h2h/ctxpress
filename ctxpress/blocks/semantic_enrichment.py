"""Online semantic segmentation and segment enrichment for HITL Context IDE.

The primary path is deterministic and cheap: build exchange-like semantic
units, score candidate boundaries, persist contiguous segments, then compact
committed segments into source-backed summaries and fact candidates.  LLM
providers are optional slow-path helpers; failure falls back to deterministic
extractive output.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from ctxpress.blocks.grouper import group_atoms
from ctxpress.blocks.model import Atom, AtomKind, Segment, SegmentId
from ctxpress.config import Config
from ctxpress.feedback.model import SemanticCandidate, SummaryArtifact
from ctxpress.hitl.summary_fallback import build_extractive_fallback
from ctxpress.observe.events import RequestEnd, RequestStart
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.model import AtomId

_log = logging.getLogger(__name__)

_ONLINE_MODEL = "online-boundary-v1"
_COMPACTOR_MODEL = "segment-compactor-v1"

_WORD_RE = re.compile(r"[\w./#:-]{3,}", re.UNICODE)
_PATH_RE = re.compile(r"\b[\w./-]+\.(?:py|ts|tsx|js|jsx|md|json|yaml|yml|toml|rs|go)\b")
_EXPLICIT_SHIFT_RE = re.compile(
    r"\b("
    r"new topic|new question|separate issue|switch|back to|by the way|"
    r"换个问题|另一个|另外|回到|接下来|现在|首先|然后|先提交|继续"
    r")\b",
    re.IGNORECASE,
)
_FACT_CUE_RE = re.compile(
    r"("
    r"必须|需要|应该|不能|不要|优先|核心|目标|同意|确定|记住|要求|约束|"
    r"\bmust\b|\bshould\b|\bneed(?:s|ed)?\b|\brequire(?:s|d|ment)?\b|"
    r"\bprefer(?:s|red)?\b|\bdo not\b|\bdon't\b|\bnever\b|\balways\b"
    r")",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+|\n+")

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
    position: int
    atom_ids: tuple[AtomId, ...]
    kinds: tuple[AtomKind, ...]
    text: str
    tokens: int
    protected: bool = False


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
class SegmenterPolicy:
    theta_high: float = 0.70
    theta_low: float = 0.45
    min_segment_tokens: int = 80
    target_segment_tokens: int = 900
    hard_max_segment_tokens: int = 2400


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
    ) -> list[Segment]:
        units = build_semantic_units(atoms, raw_body)
        if not units:
            return []

        segments: list[list[SemanticUnit]] = []
        active: list[SemanticUnit] = []
        for unit in units:
            if not active:
                active = [unit]
                continue
            if self._should_split(active, unit):
                segments.append(active)
                active = [unit]
            else:
                active.append(unit)
        if active:
            segments.append(active)

        generated_at = self._clock()
        return [
            _segment_from_units(session_id, index, segment_units, generated_at)
            for index, segment_units in enumerate(segments)
        ]

    def _should_split(self, active: list[SemanticUnit], unit: SemanticUnit) -> bool:
        active_tokens = sum(item.tokens for item in active)
        if _contains_setup_unit(active) or _is_setup_unit(unit):
            return True
        if _starts_current_request(unit):
            return True
        if active_tokens >= self.policy.hard_max_segment_tokens:
            return True
        if _starts_user_exchange(unit) and active_tokens >= self.policy.min_segment_tokens:
            return True

        previous = active[-1]
        features = boundary_features(active, previous, unit, self.policy)
        return (
            features.score >= self.policy.theta_high
            and active_tokens >= self.policy.min_segment_tokens
        )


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
                allow_llm=True,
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
        segments = self.segmenter.segment(session_id=session_id, atoms=atoms, raw_body=raw_body)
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
        if existing is not None and (existing.source != "rule" or not allow_llm):
            return

        summary_text, facts, source = await self._compact_text(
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
            summary_text=summary_text,
            source=source,
            trust_level="generated",
            status="active",
            freshness="fresh",
            created_by="ctxpress",
            created_at=now if existing is None else existing.created_at,
            updated_at=now,
            source_refs=source_refs,
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
        )
        self.store.write_summary_artifact(summary)

        for fact in facts:
            candidate = _fact_candidate(
                fact,
                segment=segment,
                atoms=atoms,
                content_hash=content_hash,
                source=source,
                source_refs=source_refs,
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                now=now,
            )
            if candidate is not None:
                self.store.write_semantic_candidate(candidate)

    async def _compact_text(
        self,
        *,
        raw_body: dict | None,
        segment: Segment,
        atoms: list[Atom],
        allow_llm: bool,
    ) -> tuple[str, list[str], str]:
        if allow_llm and self.provider is not None and hasattr(self.provider, "complete"):
            prompt = render_segment_compaction_prompt(segment, atoms, raw_body)
            try:
                raw = await self.provider.complete(prompt, max_tokens=900)
                parsed = _parse_compactor_json(raw)
                summary = str(parsed.get("summary") or "").strip()
                facts = _coerce_fact_list(parsed.get("facts"))
                if summary:
                    return summary, facts or deterministic_fact_candidates(raw_body, atoms), "llm"
            except Exception:
                _log.warning("segment compactor failed for %s", segment.segment_id, exc_info=True)

        fallback = build_extractive_fallback(
            label=segment.label,
            atoms=atoms,
            raw_body=raw_body,
            counter=self.counter,
        )
        summary = f"{fallback.topic_label}\n{fallback.text}".strip()
        return summary, deterministic_fact_candidates(raw_body, atoms), "rule"


def build_semantic_units(atoms: Sequence[Atom], raw_body: dict | None) -> list[SemanticUnit]:
    units: list[SemanticUnit] = []
    active: list[Atom] = []

    def flush() -> None:
        if not active:
            return
        position = len(units)
        text = "\n\n".join(_atom_text(raw_body, atom).strip() or atom.summary_l1 for atom in active)
        unit_hash = hashlib.sha256(
            ":".join(atom.content_hash for atom in active).encode()
        ).hexdigest()[:12]
        units.append(
            SemanticUnit(
                unit_id=f"unit:{unit_hash}",
                position=position,
                atom_ids=tuple(atom.atom_id for atom in active),
                kinds=tuple(atom.kind for atom in active),
                text=text,
                tokens=sum(atom.tokens for atom in active),
                protected=any(atom.protected for atom in active),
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


def deterministic_fact_candidates(raw_body: dict | None, atoms: Sequence[Atom]) -> list[str]:
    facts: list[str] = []
    seen: set[str] = set()
    for atom in atoms:
        if atom.kind not in {AtomKind.USER_MSG, AtomKind.ASSISTANT_MSG, AtomKind.OTHER}:
            continue
        text = _atom_text(raw_body, atom).strip() or atom.summary_l1
        for sentence in _sentences(text):
            clean = _clean_fact(sentence)
            if not clean or not _FACT_CUE_RE.search(clean):
                continue
            key = clean.lower()
            if key in seen:
                continue
            seen.add(key)
            facts.append(clean)
            if len(facts) >= 8:
                return facts
    return facts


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
        "facts: array of durable facts, user constraints, preferences, decisions, "
        "or requirements worth reusing later. Do not include transient process chatter.\n\n"
        f"Segment label: {segment.label}\n"
        f"Atoms:\n{atom_lines}\n\n"
        'Output JSON only: {"summary":"...","facts":["..."]}'
    )


def _segment_from_units(
    session_id: str,
    position: int,
    units: Sequence[SemanticUnit],
    generated_at: float,
) -> Segment:
    atom_ids = tuple(atom_id for unit in units for atom_id in unit.atom_ids)
    content_key = ":".join(unit.unit_id for unit in units)
    segment_id = SegmentId(
        "seg:online:"
        + hashlib.sha256(f"{session_id}:{position}:{content_key}".encode()).hexdigest()[:16]
    )
    return Segment(
        segment_id=segment_id,
        session_id=session_id,
        label=_segment_label(units),
        position=position,
        atom_ids=atom_ids,
        generated_at=generated_at,
        provider="rule",
        model=_ONLINE_MODEL,
        manual_locked=False,
    )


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


def _sentences(text: str) -> list[str]:
    collapsed = re.sub(r"\s+", " ", text).strip()
    if not collapsed:
        return []
    parts = _SENTENCE_SPLIT_RE.split(collapsed)
    if len(parts) == 1 and len(collapsed) > 240:
        parts = [collapsed[i : i + 240] for i in range(0, min(len(collapsed), 960), 240)]
    return [part.strip() for part in parts if part.strip()]


def _clean_fact(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" -•\t")
    if len(text) < 12:
        return ""
    if len(text) > 240:
        text = text[:239].rstrip() + "..."
    return text


def _parse_compactor_json(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("segment compactor response must be a JSON object")
    return data


def _coerce_fact_list(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    facts: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            text = str(item.get("text") or item.get("fact") or "").strip()
        else:
            text = str(item or "").strip()
        text = _clean_fact(text)
        if text:
            facts.append(text)
    return facts[:12]


def _source_ref(atom: Atom) -> str:
    path = atom.json_paths[0] if atom.json_paths else "/"
    return f"source:{atom.request_id}:{path}"


def _summary_id(segment: Segment, content_hash: str) -> str:
    raw = f"{segment.segment_id}:{content_hash}"
    return "summary:segment:" + hashlib.sha256(raw.encode()).hexdigest()[:16]


def _fact_candidate(
    text: str,
    *,
    segment: Segment,
    atoms: Sequence[Atom],
    content_hash: str,
    source: str,
    source_refs: tuple[str, ...],
    request_id: str,
    session_id: str,
    conversation_id: str | None,
    now: float,
) -> SemanticCandidate | None:
    text = _clean_fact(text)
    if not text:
        return None
    raw = f"{session_id}:{content_hash}:{text.lower()}"
    candidate_id = "cand:fact:" + hashlib.sha256(raw.encode()).hexdigest()[:16]
    return SemanticCandidate(
        candidate_id=candidate_id,
        kind="fact",
        text=text,
        state="candidate",
        source="llm" if source == "llm" else "rule",
        confidence=0.78 if source == "llm" else 0.55,
        target_block_id=str(segment.segment_id),
        resolved_atom_ids=tuple(str(atom.atom_id) for atom in atoms),
        content_hash=content_hash,
        source_refs=source_refs,
        rationale=f"Extracted during {_COMPACTOR_MODEL}.",
        created_at=now,
        updated_at=now,
        request_id=request_id,
        session_id=session_id,
        conversation_id=conversation_id,
        suppression_key=hashlib.sha256(text.lower().encode()).hexdigest()[:16],
    )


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


def _store_supports_segments(store) -> bool:
    return store is not None and hasattr(store, "get_segments") and hasattr(store, "write_segments")


def _store_supports_enrichment(store) -> bool:
    return (
        store is not None
        and hasattr(store, "write_summary_artifact")
        and hasattr(store, "list_summary_artifacts")
        and hasattr(store, "write_semantic_candidate")
    )
