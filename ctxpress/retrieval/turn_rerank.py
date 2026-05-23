"""CanonicalTurn reranking within recalled MemoryEvents."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from ctxpress.config import MemoryRetrievalConfig
from ctxpress.memory.embeddings import (
    EmbeddingProvider,
    cosine_similarity,
    make_embedding_record,
)
from ctxpress.memory.facts import active_memory_facts_for_turn, fact_search_text
from ctxpress.memory.models import (
    CanonicalTurn,
    EmbeddingRecord,
    MemoryEvent,
    RawEventContextRef,
    TurnTopicSignal,
)
from ctxpress.retrieval.models import RetrievedCanonicalTurn, RetrievedMemoryEvent

_TOKEN_RE = re.compile(r"[\w./#:-]{2,}", re.UNICODE)
_PATH_EXT_RE = re.compile(r"\.[a-z0-9]{1,8}$", re.IGNORECASE)
_SIGNAL_WEIGHTS = {"semantic": 0.55, "lexical": 0.30, "typed_evidence": 0.15}
_COMMON_TOOL_NAMES = {
    "bash",
    "cat",
    "edit",
    "find",
    "grep",
    "list",
    "ls",
    "open",
    "read",
    "run",
    "search",
    "sed",
    "tool",
    "write",
}
_GENERIC_DIRS = {
    "app",
    "bin",
    "build",
    "code",
    "docs",
    "lib",
    "node_modules",
    "project",
    "repo",
    "src",
    "test",
    "tests",
    "tmp",
}
_STOPWORDS = {
    "and",
    "are",
    "for",
    "from",
    "how",
    "the",
    "this",
    "that",
    "with",
    "what",
    "when",
    "where",
    "which",
    "为什么",
    "什么",
    "如何",
    "这个",
    "那个",
}


@dataclass(frozen=True)
class _TurnCandidate:
    turn: CanonicalTurn
    event: MemoryEvent
    parent: RetrievedMemoryEvent
    source: str = "closed_event"


@dataclass(frozen=True)
class TurnRerankSeed:
    turn: CanonicalTurn
    event: MemoryEvent
    parent: RetrievedMemoryEvent
    source: str = "open_event"


async def rerank_turns(
    *,
    store,
    embedding_provider: EmbeddingProvider,
    config: MemoryRetrievalConfig,
    query_text: str,
    query_vector: Sequence[float],
    retrieved_events: Sequence[RetrievedMemoryEvent],
    additional_candidates: Sequence[TurnRerankSeed] = (),
) -> tuple[RetrievedCanonicalTurn, ...]:
    candidates = _turn_candidates(store, retrieved_events, additional_candidates)
    if not candidates:
        return ()

    semantic_scores = await _semantic_scores(
        store=store,
        embedding_provider=embedding_provider,
        query_vector=query_vector,
        candidates=candidates,
    )
    facts_by_turn = {
        candidate.turn.turn_id: active_memory_facts_for_turn(store, candidate.turn)
        for candidate in candidates
    }
    lexical_scores = {
        candidate.turn.turn_id: _lexical_score(
            query_text,
            candidate.turn,
            fact_text=fact_search_text(facts_by_turn.get(candidate.turn.turn_id, ())),
        )
        for candidate in candidates
    }
    fact_scores = {
        candidate.turn.turn_id: _fact_score(
            query_text,
            fact_search_text(facts_by_turn.get(candidate.turn.turn_id, ())),
        )
        for candidate in candidates
    }
    evidence_scores = {
        candidate.turn.turn_id: max(
            _typed_evidence_score(query_text, candidate.turn),
            fact_scores.get(candidate.turn.turn_id, 0.0),
        )
        for candidate in candidates
    }

    semantic_ranks = _signal_ranks(candidates, semantic_scores)
    lexical_ranks = _signal_ranks(candidates, lexical_scores)
    evidence_ranks = _signal_ranks(candidates, evidence_scores)
    raw_rrf: dict[str, float] = {}
    for candidate in candidates:
        turn_id = candidate.turn.turn_id
        raw_rrf[turn_id] = (
            _weighted_rrf(semantic_ranks.get(turn_id), config.rrf_k, _SIGNAL_WEIGHTS["semantic"])
            + _weighted_rrf(lexical_ranks.get(turn_id), config.rrf_k, _SIGNAL_WEIGHTS["lexical"])
            + _weighted_rrf(
                evidence_ranks.get(turn_id),
                config.rrf_k,
                _SIGNAL_WEIGHTS["typed_evidence"],
            )
        )

    max_rrf = max(raw_rrf.values(), default=0.0)
    max_parent_score = max((row.parent.event_score for row in candidates), default=0.0)
    rows: list[tuple[float, float, float, _TurnCandidate]] = []
    for candidate in candidates:
        turn_id = candidate.turn.turn_id
        normalized_rrf = raw_rrf[turn_id] / max_rrf if max_rrf > 0.0 else 0.0
        normalized_parent = (
            candidate.parent.event_score / max_parent_score if max_parent_score > 0.0 else 0.0
        )
        final_score = 0.85 * normalized_rrf + 0.15 * normalized_parent
        rows.append((final_score, normalized_rrf, normalized_parent, candidate))

    rows.sort(
        key=lambda row: (
            -row[0],
            -row[1],
            -row[2],
            row[3].parent.rank,
            row[3].turn.turn_index,
            row[3].turn.turn_id,
        )
    )

    retrieved: list[RetrievedCanonicalTurn] = []
    for rank, (final_score, normalized_rrf, normalized_parent, candidate) in enumerate(
        rows[: config.turn_top_k],
        start=1,
    ):
        turn_id = candidate.turn.turn_id
        retrieved.append(
            RetrievedCanonicalTurn(
                turn_id=turn_id,
                event_id=candidate.event.event_id,
                rank=rank,
                turn_score=final_score,
                parent_event_score=candidate.parent.event_score,
                semantic_score=semantic_scores.get(turn_id, 0.0),
                lexical_score=lexical_scores.get(turn_id, 0.0),
                evidence_score=evidence_scores.get(turn_id, 0.0),
                score_breakdown={
                    "normalized_rrf": normalized_rrf,
                    "normalized_parent_event_score": normalized_parent,
                    "raw_rrf": raw_rrf.get(turn_id, 0.0),
                    "semantic_rank": semantic_ranks.get(turn_id),
                    "lexical_rank": lexical_ranks.get(turn_id),
                    "evidence_rank": evidence_ranks.get(turn_id),
                    "fact_score": fact_scores.get(turn_id, 0.0),
                    "fact_count": len(facts_by_turn.get(turn_id, ())),
                    "semantic_weight": _SIGNAL_WEIGHTS["semantic"],
                    "lexical_weight": _SIGNAL_WEIGHTS["lexical"],
                    "typed_evidence_weight": _SIGNAL_WEIGHTS["typed_evidence"],
                    "parent_event_rank": candidate.parent.rank,
                    "candidate_source": candidate.source,
                },
            )
        )
    return tuple(retrieved)


def _turn_candidates(
    store,
    retrieved_events: Sequence[RetrievedMemoryEvent],
    additional_candidates: Sequence[TurnRerankSeed] = (),
) -> tuple[_TurnCandidate, ...]:
    if not all(
        hasattr(store, method)
        for method in ("get_memory_event", "get_raw_event_context_ref", "get_canonical_turn")
    ):
        base_candidates: tuple[_TurnCandidate, ...] = ()
    else:
        base_candidates = _closed_event_turn_candidates(store, retrieved_events)
    by_turn_id: dict[str, _TurnCandidate] = {}
    for candidate in (
        *base_candidates,
        *(
            _TurnCandidate(
                turn=seed.turn,
                event=seed.event,
                parent=seed.parent,
                source=seed.source,
            )
            for seed in additional_candidates
        ),
    ):
        existing = by_turn_id.get(candidate.turn.turn_id)
        if existing is None or candidate.parent.event_score > existing.parent.event_score:
            by_turn_id[candidate.turn.turn_id] = candidate
    return tuple(sorted(by_turn_id.values(), key=lambda row: (row.event.event_index, row.turn.turn_index)))


def _closed_event_turn_candidates(
    store,
    retrieved_events: Sequence[RetrievedMemoryEvent],
) -> tuple[_TurnCandidate, ...]:
    by_turn_id: dict[str, _TurnCandidate] = {}
    for parent in retrieved_events:
        event = store.get_memory_event(parent.event_id)
        if not isinstance(event, MemoryEvent) or not event.raw_context_ref_id:
            continue
        raw_ref = store.get_raw_event_context_ref(event.raw_context_ref_id)
        if not isinstance(raw_ref, RawEventContextRef):
            continue
        for turn_id in raw_ref.canonical_turn_ids:
            turn = store.get_canonical_turn(turn_id)
            if not isinstance(turn, CanonicalTurn):
                continue
            existing = by_turn_id.get(turn.turn_id)
            candidate = _TurnCandidate(turn=turn, event=event, parent=parent)
            if existing is None or parent.event_score > existing.parent.event_score:
                by_turn_id[turn.turn_id] = candidate
    return tuple(sorted(by_turn_id.values(), key=lambda row: (row.event.event_index, row.turn.turn_index)))


async def _semantic_scores(
    *,
    store,
    embedding_provider: EmbeddingProvider,
    query_vector: Sequence[float],
    candidates: Sequence[_TurnCandidate],
) -> dict[str, float]:
    scores: dict[str, float] = {}
    missing: list[tuple[str, str]] = []
    for candidate in candidates:
        turn = candidate.turn
        signal = _turn_signal(store, turn)
        vector = _signal_vector(store, signal)
        if vector:
            scores[turn.turn_id] = _similarity(query_vector, vector)
            continue
        text = signal.topic_text if signal is not None and signal.topic_text else _semantic_text(turn)
        missing.append((turn.turn_id, text))

    if missing:
        vectors = await embedding_provider.embed([text for _turn_id, text in missing])
        for (turn_id, text), vector in zip(missing, vectors, strict=False):
            record = make_embedding_record(
                text=text,
                vector=vector,
                provider=embedding_provider.provider,
                model=embedding_provider.model,
            )
            if hasattr(store, "write_embedding_record"):
                store.write_embedding_record(record)
            scores[turn_id] = _similarity(query_vector, record.vector)
    return scores


def _turn_signal(store, turn: CanonicalTurn) -> TurnTopicSignal | None:
    signal = None
    if hasattr(store, "get_turn_topic_signal"):
        signal = store.get_turn_topic_signal(f"signal:{turn.turn_id}")
    if not isinstance(signal, TurnTopicSignal):
        return None
    if signal.content_hash and turn.content_hash and signal.content_hash != turn.content_hash:
        return None
    return signal


def _signal_vector(store, signal: TurnTopicSignal | None) -> tuple[float, ...]:
    if signal is None or not signal.embedding_ref or not hasattr(store, "get_embedding_record"):
        return ()
    record = store.get_embedding_record(signal.embedding_ref)
    if not isinstance(record, EmbeddingRecord):
        return ()
    return record.vector


def _lexical_score(query_text: str, turn: CanonicalTurn, *, fact_text: str = "") -> float:
    query_terms = _lexical_terms(query_text)
    if not query_terms:
        return 0.0
    turn_terms = _lexical_terms("\n".join(part for part in (_semantic_text(turn), fact_text) if part))
    if not turn_terms:
        return 0.0
    overlap = query_terms & turn_terms
    if not overlap:
        return 0.0
    return len(overlap) / math.sqrt(len(query_terms) * len(turn_terms))


def _typed_evidence_score(query_text: str, turn: CanonicalTurn) -> float:
    query_terms = _evidence_terms(query_text)
    if not query_terms:
        return 0.0
    turn_terms = _evidence_terms("\n".join([turn.tool_outline, *turn.source_refs]))
    if not turn_terms:
        return 0.0
    matched = set(query_terms) & set(turn_terms)
    if not matched:
        return 0.0
    numerator = sum(min(query_terms[term], turn_terms[term]) for term in matched)
    denominator = sum(query_terms.values())
    if denominator <= 0.0:
        return 0.0
    return min(1.0, numerator / denominator)


def _fact_score(query_text: str, fact_text: str) -> float:
    if not fact_text:
        return 0.0
    query_evidence = _evidence_terms(query_text)
    fact_evidence = _evidence_terms(fact_text)
    if query_evidence and fact_evidence:
        matched = set(query_evidence) & set(fact_evidence)
        if matched:
            numerator = sum(min(query_evidence[term], fact_evidence[term]) for term in matched)
            denominator = sum(query_evidence.values())
            if denominator > 0.0:
                return min(1.0, numerator / denominator)
    query_terms = _lexical_terms(query_text)
    fact_terms = _lexical_terms(fact_text)
    if not query_terms or not fact_terms:
        return 0.0
    overlap = query_terms & fact_terms
    if not overlap:
        return 0.0
    return min(1.0, len(overlap) / math.sqrt(len(query_terms) * len(fact_terms)))


def _signal_ranks(
    candidates: Sequence[_TurnCandidate],
    scores: dict[str, float],
) -> dict[str, int]:
    rows = [
        (scores.get(candidate.turn.turn_id, 0.0), candidate)
        for candidate in candidates
        if scores.get(candidate.turn.turn_id, 0.0) > 0.0
    ]
    rows.sort(key=lambda row: (-row[0], row[1].event.event_index, row[1].turn.turn_index))
    return {candidate.turn.turn_id: rank for rank, (_score, candidate) in enumerate(rows, start=1)}


def _weighted_rrf(rank: int | None, rrf_k: int, weight: float) -> float:
    if rank is None:
        return 0.0
    return weight / (float(rrf_k) + float(rank))


def _semantic_text(turn: CanonicalTurn) -> str:
    parts = []
    if turn.user_text:
        parts.append(f"User: {turn.user_text}")
    if turn.assistant_text:
        parts.append(f"Assistant: {turn.assistant_text}")
    return "\n".join(parts)


def _lexical_terms(text: str) -> set[str]:
    terms: set[str] = set()
    for token in _tokens(text):
        if token in _STOPWORDS or _looks_like_path(token) or token.startswith("source:"):
            continue
        if token in _COMMON_TOOL_NAMES:
            continue
        terms.add(token)
    return terms


def _evidence_terms(text: str) -> dict[str, float]:
    raw_tokens = _tokens(text)
    if not any(_looks_like_path(token) or token in _COMMON_TOOL_NAMES for token in raw_tokens):
        return {}
    terms: dict[str, float] = {}
    for token in raw_tokens:
        if _looks_like_path(token):
            _add_weight(terms, token, _path_weight(token))
            basename = PurePosixPath(token.replace("\\", "/")).name
            if basename and basename != token:
                _add_weight(terms, basename, _path_weight(basename))
            continue
        if token in _COMMON_TOOL_NAMES:
            _add_weight(terms, token, 0.35)
    return terms


def _tokens(text: str) -> list[str]:
    return [match.group(0).lower().strip(".,;()[]{}<>\"'") for match in _TOKEN_RE.finditer(text)]


def _looks_like_path(token: str) -> bool:
    return "/" in token or "\\" in token or bool(_PATH_EXT_RE.search(token)) or token.startswith("source:")


def _path_weight(token: str) -> float:
    cleaned = token.strip("/\\")
    if not cleaned:
        return 0.0
    if cleaned in _GENERIC_DIRS:
        return 0.2
    if "/" in cleaned or "\\" in cleaned:
        return 1.0
    if _PATH_EXT_RE.search(cleaned):
        return 0.9
    return 0.4


def _add_weight(terms: dict[str, float], term: str, weight: float) -> None:
    if not term or weight <= 0.0:
        return
    terms[term] = max(terms.get(term, 0.0), weight)


def _similarity(left: Sequence[float], right: Sequence[float]) -> float:
    return max(0.0, cosine_similarity(left, right))
