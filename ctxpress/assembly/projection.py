"""Project retrieved MemoryEvents into assembly candidate cards."""

from __future__ import annotations

import dataclasses
import hashlib
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING

from ctxpress.assembly.models import CardDepth, CardKind, ProjectedCard
from ctxpress.feedback.model import FactRecord
from ctxpress.hitl.model import ContextCardDto
from ctxpress.memory.models import (
    CanonicalTurn,
    EventSummary,
    MemoryEvent,
    RawEventContextRef,
)

if TYPE_CHECKING:
    from ctxpress.retrieval.models import (
        CandidateSet,
        RetrievedCanonicalTurn,
        RetrievedMemoryEvent,
    )

_KIND_ORDER = {
    "turn": 0,
    "fact": 1,
    "tool_evidence": 2,
    "tool_cluster": 2,
    "source_span": 3,
    "event": 4,
    "segment": 4,
    "atom": 5,
}
_TOKEN_RE = re.compile(r"[$€£¥]?[\w][\w.,/#:-]*", re.UNICODE)
_BM25_K1 = 1.5
_BM25_B = 0.75


@dataclasses.dataclass(frozen=True)
class _EventProjectionAsset:
    retrieved: RetrievedMemoryEvent
    event: MemoryEvent
    summary: EventSummary | None
    raw_ref: RawEventContextRef | None
    turns: tuple[CanonicalTurn, ...]


@dataclasses.dataclass(frozen=True)
class _TurnProjectionAsset:
    retrieved: RetrievedCanonicalTurn
    event: MemoryEvent
    turn: CanonicalTurn


@dataclasses.dataclass(frozen=True)
class _FactScoringContext:
    query_text: str
    bm25_scores: dict[str, float]
    semantic_scores: dict[str, float]

    @classmethod
    def build(
        cls,
        *,
        query_text: str,
        facts: Sequence[FactRecord],
        semantic_scores: Mapping[str, object] | None = None,
    ) -> "_FactScoringContext":
        fact_texts = {
            fact.fact_id: _fact_scoring_text(fact)
            for fact in facts
            if isinstance(fact, FactRecord) and fact.fact_id
        }
        return cls(
            query_text=query_text,
            bm25_scores=_bm25_scores(query_text, fact_texts),
            semantic_scores=_coerce_score_map(semantic_scores),
        )

    def score(
        self,
        *,
        fact: FactRecord,
        parent_score: float,
        enabled: bool,
    ) -> tuple[float, dict[str, object]]:
        return _fact_card_score(
            query_text=self.query_text,
            fact=fact,
            parent_score=parent_score,
            enabled=enabled and bool(self.query_text.strip()),
            semantic_score=self.semantic_scores.get(fact.fact_id, 0.0),
            bm25_score=self.bm25_scores.get(fact.fact_id, 0.0),
        )


class CardProjectionService:
    def __init__(self, store) -> None:
        self.store = store

    def project_candidate_set(
        self,
        candidate_set: CandidateSet,
        *,
        query_text: str = "",
    ) -> CandidateSet:
        fact_semantic_scores = _coerce_score_map(
            candidate_set.metadata.get("fact_semantic_scores")
            if isinstance(candidate_set.metadata, Mapping)
            else None
        )
        if candidate_set.retrieved_turns:
            cards = self.project_retrieved_turns(
                candidate_set.retrieved_events,
                candidate_set.retrieved_turns,
                query_text=query_text,
                fact_semantic_scores=fact_semantic_scores,
            )
            projection = "memory_turn_assets_v2"
        else:
            cards = self.project_retrieved_events(
                candidate_set.retrieved_events,
                query_text=query_text,
                fact_semantic_scores=fact_semantic_scores,
            )
            projection = "memory_event_assets_v1"
        metadata = dict(candidate_set.metadata)
        metadata["card_projection"] = projection
        return dataclasses.replace(
            candidate_set,
            candidate_cards=tuple(card.as_dict() for card in cards),
            metadata=metadata,
        )

    def project_retrieved_events(
        self,
        retrieved_events: Sequence[RetrievedMemoryEvent],
        *,
        query_text: str = "",
        fact_semantic_scores: Mapping[str, object] | None = None,
    ) -> tuple[ProjectedCard, ...]:
        retrieved_by_id = {row.event_id: row for row in retrieved_events}
        assets = self._event_projection_assets(retrieved_events)
        fact_scoring = _FactScoringContext.build(
            query_text=query_text,
            facts=[
                fact
                for asset in assets
                for fact in self._event_facts(
                    asset.event,
                    asset.raw_ref,
                    statuses={"active", "candidate", "conflict"},
                )
            ],
            semantic_scores=fact_semantic_scores,
        )
        cards: list[ProjectedCard] = []
        for asset in assets:
            cards.append(
                self._event_card(
                    asset.retrieved,
                    asset.event,
                    asset.summary,
                    asset.raw_ref,
                    asset.turns,
                )
            )
            cards.extend(
                self._fact_cards(
                    asset.retrieved,
                    asset.event,
                    asset.raw_ref,
                    fact_scoring=fact_scoring,
                    statuses={"active", "candidate", "conflict"},
                    projection_source="event",
                    independent_score=bool(query_text),
                )
            )
            tool_card = self._tool_card(
                asset.retrieved,
                asset.event,
                asset.raw_ref,
                asset.turns,
            )
            if tool_card is not None:
                cards.append(tool_card)
            cards.extend(
                self._source_span_cards(asset.retrieved, asset.event, asset.raw_ref)
            )
        return _rank_cards(_dedupe_cards(cards, retrieved_by_id))

    def project_retrieved_turns(
        self,
        retrieved_events: Sequence[RetrievedMemoryEvent],
        retrieved_turns: Sequence[RetrievedCanonicalTurn],
        *,
        query_text: str = "",
        fact_semantic_scores: Mapping[str, object] | None = None,
    ) -> tuple[ProjectedCard, ...]:
        retrieved_by_id = {row.event_id: row for row in retrieved_events}
        event_assets = self._event_projection_assets(retrieved_events)
        turn_assets = self._turn_projection_assets(retrieved_turns)
        fact_scoring = _FactScoringContext.build(
            query_text=query_text,
            facts=[
                fact
                for asset in event_assets
                for fact in self._event_facts(
                    asset.event,
                    asset.raw_ref,
                    statuses={"active", "conflict"},
                )
            ]
            + [
                fact
                for asset in turn_assets
                for fact in self._turn_facts(asset.event, asset.turn)
            ],
            semantic_scores=fact_semantic_scores,
        )
        cards: list[ProjectedCard] = []
        for asset in event_assets:
            cards.append(
                self._event_card(
                    asset.retrieved,
                    asset.event,
                    asset.summary,
                    asset.raw_ref,
                    asset.turns,
                    parent_context=True,
                )
            )
            cards.extend(
                self._fact_cards(
                    asset.retrieved,
                    asset.event,
                    asset.raw_ref,
                    fact_scoring=fact_scoring,
                    statuses={"active", "conflict"},
                    projection_source="event",
                    independent_score=True,
                )
            )
        for asset in turn_assets:
            cards.append(self._turn_card(asset.retrieved, asset.event, asset.turn))
            cards.extend(
                self._fact_cards_for_turn(
                    asset.retrieved,
                    asset.event,
                    asset.turn,
                    fact_scoring=fact_scoring,
                    independent_score=True,
                )
            )
            tool_card = self._tool_evidence_card(asset.retrieved, asset.event, asset.turn)
            if tool_card is not None:
                cards.append(tool_card)
            cards.extend(
                self._source_span_cards_for_turn(asset.retrieved, asset.event, asset.turn)
            )
        return _rank_cards(_dedupe_cards(cards, retrieved_by_id))

    def _event_projection_assets(
        self,
        retrieved_events: Sequence[RetrievedMemoryEvent],
    ) -> tuple[_EventProjectionAsset, ...]:
        assets: list[_EventProjectionAsset] = []
        for retrieved in retrieved_events:
            event = self._event(retrieved.event_id)
            if event is None:
                continue
            raw_ref = self._raw_ref(event)
            assets.append(
                _EventProjectionAsset(
                    retrieved=retrieved,
                    event=event,
                    summary=self._summary(event),
                    raw_ref=raw_ref,
                    turns=tuple(self._turns(raw_ref)),
                )
            )
        return tuple(assets)

    def _turn_projection_assets(
        self,
        retrieved_turns: Sequence[RetrievedCanonicalTurn],
    ) -> tuple[_TurnProjectionAsset, ...]:
        assets: list[_TurnProjectionAsset] = []
        for retrieved in retrieved_turns:
            event = self._event(retrieved.event_id)
            turn = self._turn(retrieved.turn_id)
            if event is None or turn is None:
                continue
            assets.append(_TurnProjectionAsset(retrieved=retrieved, event=event, turn=turn))
        return tuple(assets)

    def _event_card(
        self,
        retrieved: RetrievedMemoryEvent,
        event: MemoryEvent,
        summary: EventSummary | None,
        raw_ref: RawEventContextRef | None,
        turns: Sequence[CanonicalTurn],
        *,
        parent_context: bool = False,
    ) -> ProjectedCard:
        summary_text = summary.text.strip() if summary is not None else ""
        summary_tokens = _tokens(summary_text)
        preview = summary_text or _turn_preview(turns) or f"MemoryEvent {event.event_index}"
        depths: list[CardDepth] = []
        if summary_text:
            depths.append("summary")
        depths.append("omit")
        token_cost_by_depth = {"omit": 0}
        if summary_text:
            token_cost_by_depth["summary"] = summary_tokens
        return ProjectedCard(
            card_id=f"event:{event.event_id}",
            card_kind="event",
            origin_event_id=event.event_id,
            title=_clip(summary_text or f"MemoryEvent {event.event_index}", 96),
            preview_text=_clip(preview, 600),
            full_text_ref=None,
            source_refs=raw_ref.source_refs if raw_ref is not None else (),
            backing_turn_ids=raw_ref.canonical_turn_ids if raw_ref is not None else (),
            available_depths=tuple(dict.fromkeys(depths)),
            token_cost_by_depth=token_cost_by_depth,
            retrieval_score=retrieved.event_score,
            score_breakdown=_score_breakdown(retrieved),
            provenance={
                "projection": "event_parent" if parent_context else "event",
                **({"role": "parent_context"} if parent_context else {}),
                "summary_id": event.summary_id,
                "raw_context_ref_id": event.raw_context_ref_id,
                "summary_status": getattr(summary, "summary_status", None),
                "event_index": event.event_index,
                "event_status": event.status,
            },
        )

    def _fact_cards(
        self,
        retrieved: RetrievedMemoryEvent,
        event: MemoryEvent,
        raw_ref: RawEventContextRef | None,
        *,
        fact_scoring: _FactScoringContext,
        statuses: set[str] | None = None,
        projection_source: str = "event",
        independent_score: bool = False,
    ) -> list[ProjectedCard]:
        cards: list[ProjectedCard] = []
        for fact in self._event_facts(event, raw_ref, statuses=statuses):
            text = fact.what.strip()
            if not text:
                continue
            score, fact_breakdown = fact_scoring.score(
                fact=fact,
                parent_score=retrieved.event_score,
                enabled=independent_score,
            )
            cards.append(
                ProjectedCard(
                    card_id=f"fact:{fact.fact_id}",
                    card_kind="fact",
                    origin_event_id=event.event_id,
                    title=_clip(text, 96),
                    preview_text=_clip(text, 600),
                    source_refs=fact.source_refs,
                    backing_turn_ids=fact.source_turn_ids,
                    available_depths=("full", "stub", "omit"),
                    token_cost_by_depth={"full": _tokens(text), "stub": 8, "omit": 0},
                    retrieval_score=score,
                    score_breakdown={**_score_breakdown(retrieved), **fact_breakdown},
                    provenance={
                        "projection": "fact",
                        "projection_sources": [projection_source],
                        "fact_id": fact.fact_id,
                        "fact_type": fact.fact_type,
                        "fact_status": fact.status,
                        "confidence": fact.confidence,
                        "importance": fact.importance,
                    },
                )
            )
        return cards

    def _turn_card(
        self,
        retrieved: RetrievedCanonicalTurn,
        event: MemoryEvent,
        turn: CanonicalTurn,
    ) -> ProjectedCard:
        text = _turn_summary_text(turn)
        title = _clip(f"Turn {turn.turn_index}: {turn.user_text or text}", 96)
        summary_tokens = _tokens(text)
        return ProjectedCard(
            card_id=f"turn:{event.event_id}:{turn.turn_id}",
            card_kind="turn",
            origin_event_id=event.event_id,
            title=title,
            preview_text=_clip(text, 600),
            full_text_ref=f"turn:{turn.turn_id}",
            source_refs=turn.source_refs,
            backing_turn_ids=(turn.turn_id,),
            available_depths=("full", "summary", "preview", "stub", "omit"),
            token_cost_by_depth={
                "full": _tokens(_turn_text(turn)),
                "summary": summary_tokens,
                "preview": min(summary_tokens, 80),
                "stub": 8,
                "omit": 0,
            },
            retrieval_score=retrieved.turn_score,
            score_breakdown=_turn_score_breakdown(retrieved),
            provenance={
                "projection": "turn",
                "logical_kind": "turn_summary",
                "turn_id": turn.turn_id,
                "turn_index": turn.turn_index,
                "parent_event_score": retrieved.parent_event_score,
            },
        )

    def _fact_cards_for_turn(
        self,
        retrieved: RetrievedCanonicalTurn,
        event: MemoryEvent,
        turn: CanonicalTurn,
        *,
        fact_scoring: _FactScoringContext,
        independent_score: bool = False,
    ) -> list[ProjectedCard]:
        cards: list[ProjectedCard] = []
        for fact in self._turn_facts(event, turn):
            text = fact.what.strip()
            if not text:
                continue
            score, fact_breakdown = fact_scoring.score(
                fact=fact,
                parent_score=retrieved.turn_score,
                enabled=independent_score,
            )
            cards.append(
                ProjectedCard(
                    card_id=f"fact:{fact.fact_id}",
                    card_kind="fact",
                    origin_event_id=event.event_id,
                    title=_clip(text, 96),
                    preview_text=_clip(text, 600),
                    source_refs=fact.source_refs,
                    backing_turn_ids=fact.source_turn_ids,
                    available_depths=("full", "stub", "omit"),
                    token_cost_by_depth={"full": _tokens(text), "stub": 8, "omit": 0},
                    retrieval_score=score,
                    score_breakdown={**_turn_score_breakdown(retrieved), **fact_breakdown},
                    provenance={
                        "projection": "fact",
                        "projection_sources": ["turn"],
                        "fact_id": fact.fact_id,
                        "fact_type": fact.fact_type,
                        "fact_status": fact.status,
                        "confidence": fact.confidence,
                        "importance": fact.importance,
                        "source_turn_id": turn.turn_id,
                    },
                )
            )
        return cards

    def _event_facts(
        self,
        event: MemoryEvent,
        raw_ref: RawEventContextRef | None,
        *,
        statuses: set[str] | None = None,
    ) -> tuple[FactRecord, ...]:
        if raw_ref is None or not hasattr(self.store, "list_fact_records"):
            return ()
        turn_ids = set(raw_ref.canonical_turn_ids)
        source_refs = set(raw_ref.source_refs)
        allowed_statuses = statuses or {"active", "candidate", "conflict"}
        out: list[FactRecord] = []
        for fact in self.store.list_fact_records(session_id=event.session_id) or []:
            if not isinstance(fact, FactRecord):
                continue
            if fact.status not in allowed_statuses:
                continue
            if event.conversation_id and fact.conversation_id not in {event.conversation_id, None}:
                continue
            if not (turn_ids & set(fact.source_turn_ids) or source_refs & set(fact.source_refs)):
                continue
            out.append(fact)
        return tuple(out)

    def _turn_facts(
        self,
        event: MemoryEvent,
        turn: CanonicalTurn,
    ) -> tuple[FactRecord, ...]:
        if not hasattr(self.store, "list_fact_records"):
            return ()
        out: list[FactRecord] = []
        for fact in self.store.list_fact_records(session_id=event.session_id) or []:
            if not isinstance(fact, FactRecord):
                continue
            if fact.status not in {"active", "candidate", "conflict"}:
                continue
            if event.conversation_id and fact.conversation_id not in {event.conversation_id, None}:
                continue
            if turn.turn_id not in set(fact.source_turn_ids):
                continue
            out.append(fact)
        return tuple(out)

    def _tool_card(
        self,
        retrieved: RetrievedMemoryEvent,
        event: MemoryEvent,
        raw_ref: RawEventContextRef | None,
        turns: Sequence[CanonicalTurn],
    ) -> ProjectedCard | None:
        tool_turns = [turn for turn in turns if turn.tool_outline.strip()]
        if not tool_turns:
            return None
        text = "\n".join(turn.tool_outline.strip() for turn in tool_turns)
        return ProjectedCard(
            card_id=f"tool_cluster:{event.event_id}",
            card_kind="tool_cluster",
            origin_event_id=event.event_id,
            title="Tool evidence",
            preview_text=_clip(text, 600),
            full_text_ref=raw_ref.raw_context_ref_id if raw_ref is not None else None,
            source_refs=raw_ref.source_refs if raw_ref is not None else (),
            backing_turn_ids=tuple(turn.turn_id for turn in tool_turns),
            available_depths=("full", "stub", "omit"),
            token_cost_by_depth={"full": _tokens(text), "stub": 8, "omit": 0},
            retrieval_score=retrieved.event_score,
            score_breakdown=_score_breakdown(retrieved),
            provenance={
                "projection": "tool_cluster",
                "raw_context_ref_id": event.raw_context_ref_id,
                "summary_depth_available": False,
            },
        )

    def _tool_evidence_card(
        self,
        retrieved: RetrievedCanonicalTurn,
        event: MemoryEvent,
        turn: CanonicalTurn,
    ) -> ProjectedCard | None:
        text = turn.tool_outline.strip()
        if not text:
            return None
        return ProjectedCard(
            card_id=f"tool_evidence:{event.event_id}:{turn.turn_id}:{_stable_id(text)}",
            card_kind="tool_evidence",
            origin_event_id=event.event_id,
            title="Tool evidence",
            preview_text=_clip(text, 600),
            full_text_ref=f"turn:{turn.turn_id}:tools",
            source_refs=turn.source_refs,
            backing_turn_ids=(turn.turn_id,),
            available_depths=("summary", "full", "stub", "omit"),
            token_cost_by_depth={
                "summary": min(_tokens(text), 80),
                "full": _tokens(text),
                "stub": 8,
                "omit": 0,
            },
            retrieval_score=retrieved.turn_score,
            score_breakdown=_turn_score_breakdown(retrieved),
            provenance={
                "projection": "tool_evidence",
                "turn_id": turn.turn_id,
            },
        )

    def _source_span_cards(
        self,
        retrieved: RetrievedMemoryEvent,
        event: MemoryEvent,
        raw_ref: RawEventContextRef | None,
    ) -> list[ProjectedCard]:
        if raw_ref is None:
            return []
        cards: list[ProjectedCard] = []
        for source_ref in raw_ref.source_refs:
            cards.append(
                ProjectedCard(
                    card_id=f"source_span:{event.event_id}:{_stable_id(source_ref)}",
                    card_kind="source_span",
                    origin_event_id=event.event_id,
                    title=source_ref,
                    preview_text=source_ref,
                    full_text_ref=source_ref,
                    source_refs=(source_ref,),
                    backing_turn_ids=raw_ref.canonical_turn_ids,
                    backing_atom_ids=raw_ref.atom_ids,
                    available_depths=("full", "preview", "stub", "omit"),
                    token_cost_by_depth={"full": 64, "preview": 16, "stub": 8, "omit": 0},
                    retrieval_score=retrieved.event_score,
                    score_breakdown=_score_breakdown(retrieved),
                    provenance={
                        "projection": "source_span",
                        "raw_context_ref_id": event.raw_context_ref_id,
                    },
                )
            )
        return cards

    def _source_span_cards_for_turn(
        self,
        retrieved: RetrievedCanonicalTurn,
        event: MemoryEvent,
        turn: CanonicalTurn,
    ) -> list[ProjectedCard]:
        cards: list[ProjectedCard] = []
        for source_ref in turn.source_refs:
            cards.append(
                ProjectedCard(
                    card_id=f"source_span:{event.event_id}:{turn.turn_id}:{_stable_id(source_ref)}",
                    card_kind="source_span",
                    origin_event_id=event.event_id,
                    title=source_ref,
                    preview_text=source_ref,
                    full_text_ref=source_ref,
                    source_refs=(source_ref,),
                    backing_turn_ids=(turn.turn_id,),
                    available_depths=("full", "preview", "stub", "omit"),
                    token_cost_by_depth={"full": 64, "preview": 16, "stub": 8, "omit": 0},
                    retrieval_score=retrieved.turn_score,
                    score_breakdown=_turn_score_breakdown(retrieved),
                    provenance={
                        "projection": "source_span",
                        "turn_id": turn.turn_id,
                    },
                )
            )
        return cards

    def _event(self, event_id: str) -> MemoryEvent | None:
        if not hasattr(self.store, "get_memory_event"):
            return None
        event = self.store.get_memory_event(event_id)
        return event if isinstance(event, MemoryEvent) else None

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

    def _turns(self, raw_ref: RawEventContextRef | None) -> tuple[CanonicalTurn, ...]:
        if raw_ref is None or not hasattr(self.store, "get_canonical_turn"):
            return ()
        turns = []
        for turn_id in raw_ref.canonical_turn_ids:
            turn = self.store.get_canonical_turn(turn_id)
            if isinstance(turn, CanonicalTurn):
                turns.append(turn)
        return tuple(turns)

    def _turn(self, turn_id: str) -> CanonicalTurn | None:
        if not hasattr(self.store, "get_canonical_turn"):
            return None
        turn = self.store.get_canonical_turn(turn_id)
        return turn if isinstance(turn, CanonicalTurn) else None


def projected_card_to_context_card(
    card: ProjectedCard,
    *,
    selected: bool = False,
) -> ContextCardDto:
    hitl_kind = _hitl_kind(card.card_kind)
    return ContextCardDto(
        card_id=card.card_id,
        collection_id=_collection_id(hitl_kind),
        kind=hitl_kind,
        title=card.title,
        text_preview=card.preview_text,
        text_full=card.preview_text,
        source_refs=card.source_refs,
        backing_atom_ids=card.backing_atom_ids or card.backing_turn_ids,
        tokens_full=int(card.token_cost_by_depth.get("full", 0)),
        tokens_summary=card.token_cost_by_depth.get("summary"),
        state="loaded" if selected else card.state,
        retrieval={
            "score": card.retrieval_score,
            "score_breakdown": dict(card.score_breakdown),
            "origin_event_id": card.origin_event_id,
        },
        summary_status=str(card.provenance.get("summary_status") or "")
        if card.card_kind in {"event", "turn", "segment"}
        else None,
        representation_options=_representation_options(card),
        metadata={
            "origin_event_id": card.origin_event_id,
            "retrieval_score": card.retrieval_score,
            "score_breakdown": dict(card.score_breakdown),
            "available_depths": list(card.available_depths),
            "token_cost_by_depth": dict(card.token_cost_by_depth),
            "provenance": dict(card.provenance),
            "projected_card_kind": card.card_kind,
            "full_text_ref": card.full_text_ref,
        },
    )


def projected_cards_to_context_cards(
    cards: Iterable[ProjectedCard],
    *,
    selected_card_ids: Iterable[str] = (),
) -> tuple[ContextCardDto, ...]:
    selected = set(selected_card_ids)
    return tuple(
        projected_card_to_context_card(card, selected=card.card_id in selected)
        for card in cards
    )


def _score_breakdown(retrieved: RetrievedMemoryEvent) -> dict[str, object]:
    return {
        "event_score": retrieved.event_score,
        "score_boundary": retrieved.score_boundary,
        "score_summary": retrieved.score_summary,
        "retrieval_rank": retrieved.rank,
        "expansion_distance": retrieved.expansion_distance,
        "generating_anchor_ids": list(retrieved.generating_anchor_ids),
        "retrieval_origin": getattr(retrieved, "retrieval_origin", "direct"),
        "relation_id": getattr(retrieved, "relation_id", None),
        "related_from_event_id": getattr(retrieved, "related_from_event_id", None),
        "relation_type": getattr(retrieved, "relation_type", None),
        "relation_confidence": getattr(retrieved, "relation_confidence", 0.0),
        "retrieval_index_used": getattr(retrieved, "retrieval_index_used", False),
        "retrieval_text_hash": getattr(retrieved, "retrieval_text_hash", ""),
        "source_fact_count": getattr(retrieved, "source_fact_count", 0),
        "candidate_origin": getattr(retrieved, "candidate_origin", "anchor_window"),
    }


def _turn_score_breakdown(retrieved: RetrievedCanonicalTurn) -> dict[str, object]:
    return {
        "turn_score": retrieved.turn_score,
        "parent_event_score": retrieved.parent_event_score,
        "semantic_score": retrieved.semantic_score,
        "lexical_score": retrieved.lexical_score,
        "evidence_score": retrieved.evidence_score,
        "retrieval_rank": retrieved.rank,
        **dict(retrieved.score_breakdown),
    }


def _fact_card_score(
    *,
    query_text: str,
    fact: FactRecord,
    parent_score: float,
    enabled: bool,
    semantic_score: float = 0.0,
    bm25_score: float = 0.0,
) -> tuple[float, dict[str, object]]:
    if not enabled:
        return parent_score, {
            "parent_score": parent_score,
            "fact_scoring_enabled": False,
        }
    semantic_score = _clamp01(semantic_score)
    bm25_score = _clamp01(bm25_score)
    relevance = max(semantic_score, bm25_score)
    quality = _fact_quality(fact)
    score = (
        0.65 * relevance
        + 0.25 * _clamp01(parent_score)
        + 0.10 * quality
    )
    return _clamp01(score), {
        "fact_scoring_enabled": True,
        "fact_relevance": relevance,
        "fact_semantic_score": semantic_score,
        "fact_bm25_score": bm25_score,
        "parent_score": parent_score,
        "fact_quality": quality,
        "fact_score_formula": (
            "0.65*max(semantic_score,bm25_score)+0.25*parent_score+0.10*fact_quality"
        ),
    }


def _fact_scoring_text(fact: FactRecord) -> str:
    return " ".join(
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


def _fact_quality(fact: FactRecord) -> float:
    values = [
        value
        for value in (_optional_float(fact.confidence), _optional_float(fact.importance))
        if value is not None
    ]
    if not values:
        return 0.5
    return max(0.0, min(1.0, sum(values) / len(values)))


def _optional_float(raw: object) -> float | None:
    try:
        return max(0.0, min(1.0, float(raw)))
    except (TypeError, ValueError):
        return None


def _tokens_for_scoring(text: str) -> tuple[str, ...]:
    return tuple(token.lower() for token in _TOKEN_RE.findall(text or ""))


def _bm25_scores(query_text: str, fact_texts: Mapping[str, str]) -> dict[str, float]:
    query_terms = _tokens_for_scoring(query_text)
    if not query_terms or not fact_texts:
        return {}
    doc_terms = {
        fact_id: _tokens_for_scoring(text)
        for fact_id, text in fact_texts.items()
    }
    doc_terms = {fact_id: terms for fact_id, terms in doc_terms.items() if terms}
    if not doc_terms:
        return {}

    doc_count = len(doc_terms)
    avgdl = sum(len(terms) for terms in doc_terms.values()) / max(1, doc_count)
    dfs: Counter[str] = Counter()
    for terms in doc_terms.values():
        dfs.update(set(terms))

    raw_scores: dict[str, float] = {}
    for fact_id, terms in doc_terms.items():
        counts = Counter(terms)
        doc_len = len(terms)
        score = 0.0
        for term in query_terms:
            df = dfs.get(term, 0)
            if df <= 0:
                continue
            idf = math.log(1.0 + (doc_count - df + 0.5) / (df + 0.5))
            tf = counts.get(term, 0)
            if tf <= 0:
                continue
            denom = tf + _BM25_K1 * (
                1.0 - _BM25_B + _BM25_B * doc_len / max(avgdl, 1e-12)
            )
            score += idf * (tf * (_BM25_K1 + 1.0)) / denom
        raw_scores[fact_id] = score

    max_score = max(raw_scores.values(), default=0.0)
    if max_score <= 0.0:
        return {fact_id: 0.0 for fact_id in fact_texts}
    return {fact_id: _clamp01(score / max_score) for fact_id, score in raw_scores.items()}


def _coerce_score_map(raw: object) -> dict[str, float]:
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, float] = {}
    for key, value in raw.items():
        try:
            out[str(key)] = _clamp01(float(value))
        except (TypeError, ValueError):
            continue
    return out


def _clamp01(value: object) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def _dedupe_cards(
    cards: Sequence[ProjectedCard],
    retrieved_by_id: dict[str, RetrievedMemoryEvent],
) -> list[ProjectedCard]:
    by_id: dict[str, ProjectedCard] = {}
    for card in cards:
        existing = by_id.get(card.card_id)
        if existing is None or _card_sort_key(card, retrieved_by_id) < _card_sort_key(
            existing, retrieved_by_id
        ):
            by_id[card.card_id] = _merge_duplicate_card(existing, card) if existing else card
        elif existing is not None and card.card_kind == "fact":
            by_id[card.card_id] = _merge_duplicate_card(existing, card)
    return list(by_id.values())


def _merge_duplicate_card(existing: ProjectedCard, candidate: ProjectedCard) -> ProjectedCard:
    if existing.card_kind != "fact" or candidate.card_kind != "fact":
        return candidate
    chosen = candidate if candidate.retrieval_score > existing.retrieval_score else existing
    sources = []
    for card in (existing, candidate):
        raw = card.provenance.get("projection_sources")
        if isinstance(raw, list | tuple):
            sources.extend(str(item) for item in raw)
    merged_sources = list(dict.fromkeys(sources))
    provenance = dict(chosen.provenance)
    provenance["projection_sources"] = merged_sources
    return dataclasses.replace(chosen, provenance=provenance)


def _rank_cards(cards: Sequence[ProjectedCard]) -> tuple[ProjectedCard, ...]:
    return tuple(sorted(cards, key=lambda card: (-card.retrieval_score, _KIND_ORDER[card.card_kind], card.card_id)))


def _card_sort_key(
    card: ProjectedCard,
    retrieved_by_id: dict[str, RetrievedMemoryEvent],
) -> tuple[float, int, int, str]:
    retrieved = retrieved_by_id.get(card.origin_event_id)
    rank = retrieved.rank if retrieved is not None else 999999
    return (-card.retrieval_score, rank, _KIND_ORDER[card.card_kind], card.card_id)


def _hitl_kind(kind: CardKind):
    return "segment" if kind in {"event", "segment", "atom"} else kind


def _collection_id(kind: str) -> str:
    return {
        "fact": "facts",
        "turn": "summaries",
        "segment": "summaries",
        "tool_cluster": "tools",
        "tool_evidence": "tools",
        "source_span": "sources",
    }[kind]


def _representation_options(card: ProjectedCard) -> tuple[str, ...]:
    if card.card_kind in {"event", "turn", "segment", "atom"}:
        options = []
        if "summary" in card.available_depths:
            options.append("summary")
        if "full" in card.available_depths:
            options.append("full")
        options.append("remove")
        return tuple(options)
    if card.card_kind == "source_span":
        return ("add", "remove", "inspect")
    return ("add", "remove")


def _turn_preview(turns: Sequence[CanonicalTurn]) -> str:
    return "\n".join(_turn_text(turn) for turn in turns if _turn_text(turn))


def _turn_summary_text(turn: CanonicalTurn) -> str:
    parts = []
    if turn.user_text:
        parts.append(f"User: {turn.user_text}")
    if turn.assistant_text:
        parts.append(f"Assistant: {turn.assistant_text}")
    return "\n".join(parts) or _turn_text(turn)


def _turn_text(turn: CanonicalTurn) -> str:
    parts = [turn.user_text, turn.assistant_text, turn.tool_outline]
    return "\n".join(part.strip() for part in parts if part and part.strip())


def _tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def _stable_id(value: object) -> str:
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]


def _clip(value: str, limit: int) -> str:
    value = " ".join(str(value or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "..."
