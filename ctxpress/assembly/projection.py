"""Project retrieved MemoryEvents into assembly candidate cards."""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Iterable, Sequence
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


class CardProjectionService:
    def __init__(self, store) -> None:
        self.store = store

    def project_candidate_set(self, candidate_set: CandidateSet) -> CandidateSet:
        if candidate_set.retrieved_turns:
            cards = self.project_retrieved_turns(
                candidate_set.retrieved_events,
                candidate_set.retrieved_turns,
            )
            projection = "memory_turn_assets_v1"
        else:
            cards = self.project_retrieved_events(candidate_set.retrieved_events)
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
    ) -> tuple[ProjectedCard, ...]:
        retrieved_by_id = {row.event_id: row for row in retrieved_events}
        cards: list[ProjectedCard] = []
        for retrieved in retrieved_events:
            event = self._event(retrieved.event_id)
            if event is None:
                continue
            summary = self._summary(event)
            raw_ref = self._raw_ref(event)
            turns = self._turns(raw_ref)
            cards.append(self._event_card(retrieved, event, summary, raw_ref, turns))
            cards.extend(self._fact_cards(retrieved, event, raw_ref))
            tool_card = self._tool_card(retrieved, event, raw_ref, turns)
            if tool_card is not None:
                cards.append(tool_card)
            cards.extend(self._source_span_cards(retrieved, event, raw_ref))
        return _rank_cards(_dedupe_cards(cards, retrieved_by_id))

    def project_retrieved_turns(
        self,
        retrieved_events: Sequence[RetrievedMemoryEvent],
        retrieved_turns: Sequence[RetrievedCanonicalTurn],
    ) -> tuple[ProjectedCard, ...]:
        retrieved_by_id = {row.event_id: row for row in retrieved_events}
        cards: list[ProjectedCard] = []
        for retrieved in retrieved_events:
            event = self._event(retrieved.event_id)
            if event is None:
                continue
            summary = self._summary(event)
            raw_ref = self._raw_ref(event)
            turns = self._turns(raw_ref)
            cards.append(self._event_card(retrieved, event, summary, raw_ref, turns))
        for retrieved in retrieved_turns:
            event = self._event(retrieved.event_id)
            turn = self._turn(retrieved.turn_id)
            if event is None or turn is None:
                continue
            cards.append(self._turn_card(retrieved, event, turn))
            cards.extend(self._fact_cards_for_turn(retrieved, event, turn))
            tool_card = self._tool_evidence_card(retrieved, event, turn)
            if tool_card is not None:
                cards.append(tool_card)
            cards.extend(self._source_span_cards_for_turn(retrieved, event, turn))
        return _rank_cards(_dedupe_cards(cards, retrieved_by_id))

    def _event_card(
        self,
        retrieved: RetrievedMemoryEvent,
        event: MemoryEvent,
        summary: EventSummary | None,
        raw_ref: RawEventContextRef | None,
        turns: Sequence[CanonicalTurn],
    ) -> ProjectedCard:
        summary_text = summary.text.strip() if summary is not None else ""
        full_text_ref = raw_ref.raw_context_ref_id if raw_ref is not None and turns else None
        full_tokens = _turn_tokens(turns)
        summary_tokens = _tokens(summary_text)
        preview = summary_text or _turn_preview(turns) or f"MemoryEvent {event.event_index}"
        depths: list[CardDepth] = []
        if full_text_ref is not None:
            depths.append("full")
        if summary_text:
            depths.append("summary")
        depths.extend(["preview", "stub", "omit"])
        return ProjectedCard(
            card_id=f"event:{event.event_id}",
            card_kind="event",
            origin_event_id=event.event_id,
            title=_clip(summary_text or f"MemoryEvent {event.event_index}", 96),
            preview_text=_clip(preview, 600),
            full_text_ref=full_text_ref,
            source_refs=raw_ref.source_refs if raw_ref is not None else (),
            backing_turn_ids=raw_ref.canonical_turn_ids if raw_ref is not None else (),
            available_depths=tuple(dict.fromkeys(depths)),
            token_cost_by_depth={
                "full": full_tokens,
                "summary": summary_tokens,
                "preview": min(summary_tokens or full_tokens, 80),
                "stub": 8,
                "omit": 0,
            },
            retrieval_score=retrieved.event_score,
            score_breakdown=_score_breakdown(retrieved),
            provenance={
                "projection": "event",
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
    ) -> list[ProjectedCard]:
        if raw_ref is None or not hasattr(self.store, "list_fact_records"):
            return []
        turn_ids = set(raw_ref.canonical_turn_ids)
        source_refs = set(raw_ref.source_refs)
        facts = list(self.store.list_fact_records(session_id=event.session_id) or [])
        cards: list[ProjectedCard] = []
        for fact in facts:
            if not isinstance(fact, FactRecord):
                continue
            if fact.status not in {"active", "candidate", "conflict"}:
                continue
            if event.conversation_id and fact.conversation_id not in {event.conversation_id, None}:
                continue
            if not (turn_ids & set(fact.source_turn_ids) or source_refs & set(fact.source_refs)):
                continue
            text = fact.what.strip()
            if not text:
                continue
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
                    retrieval_score=retrieved.event_score,
                    score_breakdown=_score_breakdown(retrieved),
                    provenance={
                        "projection": "fact",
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
    ) -> list[ProjectedCard]:
        if not hasattr(self.store, "list_fact_records"):
            return []
        facts = list(self.store.list_fact_records(session_id=event.session_id) or [])
        cards: list[ProjectedCard] = []
        for fact in facts:
            if not isinstance(fact, FactRecord):
                continue
            if fact.status not in {"active", "candidate", "conflict"}:
                continue
            if event.conversation_id and fact.conversation_id not in {event.conversation_id, None}:
                continue
            if turn.turn_id not in set(fact.source_turn_ids):
                continue
            text = fact.what.strip()
            if not text:
                continue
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
                    retrieval_score=retrieved.turn_score,
                    score_breakdown=_turn_score_breakdown(retrieved),
                    provenance={
                        "projection": "fact",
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
            by_id[card.card_id] = card
    return list(by_id.values())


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


def _turn_tokens(turns: Sequence[CanonicalTurn]) -> int:
    return sum(_tokens(_turn_text(turn)) for turn in turns)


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
