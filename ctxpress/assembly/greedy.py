"""Deterministic greedy assembly planner for projected memory cards."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

from ctxpress.assembly.models import (
    AssemblyBudget,
    AssemblyItem,
    AssemblyPlan,
    CardDepth,
    CardKind,
    Placement,
    ProjectedCard,
)

if TYPE_CHECKING:
    from ctxpress.retrieval.models import CandidateSet


DEPTH_ORDER: dict[CardKind, tuple[CardDepth, ...]] = {
    "event": ("summary", "omit"),
    "turn": ("full", "summary", "preview", "stub", "omit"),
    "segment": ("full", "summary", "preview", "stub", "omit"),
    "fact": ("full", "stub", "omit"),
    "tool_cluster": ("full", "stub", "omit"),
    "tool_evidence": ("summary", "full", "stub", "omit"),
    "source_span": ("full", "preview", "stub", "omit"),
    "atom": ("full", "summary", "preview", "metadata", "stub", "omit"),
}


class GreedyAssemblyPlanner:
    def __init__(self, *, generated_by: str = "greedy_card_depth_v1") -> None:
        self.generated_by = generated_by

    def plan_candidate_set(
        self,
        candidate_set: CandidateSet,
        *,
        budget: AssemblyBudget,
        mode: str = "auto",
        protected_turn_ids: Sequence[str] = (),
    ) -> AssemblyPlan:
        cards = projected_cards_from_dicts(candidate_set.candidate_cards)
        return self.plan_cards(
            request_id=candidate_set.request_id,
            cards=cards,
            budget=budget,
            mode=mode,
            protected_turn_ids=protected_turn_ids,
            metadata={
                "candidate_set": {
                    "query_text_hash": candidate_set.query_text_hash,
                    "query_embedding_model": candidate_set.query_embedding_model,
                    "retrieved_event_count": len(candidate_set.retrieved_events),
                    "retrieved_turn_count": len(candidate_set.retrieved_turns),
                    "candidate_card_count": len(candidate_set.candidate_cards),
                    "source": candidate_set.metadata.get("source"),
                    "card_projection": candidate_set.metadata.get("card_projection"),
                }
            },
        )

    def plan_cards(
        self,
        *,
        request_id: str,
        cards: Sequence[ProjectedCard],
        budget: AssemblyBudget,
        mode: str = "auto",
        metadata: dict[str, object] | None = None,
        protected_turn_ids: Sequence[str] = (),
    ) -> AssemblyPlan:
        remaining = budget.available_tokens
        items: list[AssemblyItem] = []
        trace: list[dict[str, object]] = []
        protected_turn_id_set = {str(turn_id) for turn_id in protected_turn_ids if str(turn_id)}
        parent_cards = {
            card.origin_event_id: card
            for card in cards
            if _is_event_parent(card) and card.origin_event_id
        }
        selected_parent_event_ids: set[str] = set()
        ranked_cards = sorted(
            (card for card in cards if not _is_event_parent(card)),
            key=lambda card: (
                -card.retrieval_score,
                _retrieval_rank(card),
                _kind_order(card.card_kind),
                card.card_id,
            ),
        )
        for rank, card in enumerate(ranked_cards, start=1):
            remaining_before = remaining
            parent_card = (
                parent_cards.get(card.origin_event_id)
                if _triggers_parent_summary(card)
                and card.origin_event_id not in selected_parent_event_ids
                else None
            )
            parent_cost = _depth_cost(parent_card, "summary") if parent_card is not None else 0
            protected_overlap = _protected_overlap(card, protected_turn_id_set)
            if protected_overlap:
                choice = _protected_turn_choice()
            else:
                choice = _choose_depth(card, max(0, remaining_before - parent_cost))
                if parent_card is not None and parent_cost > remaining_before:
                    choice = _parent_required_choice(parent_card, remaining_before)
                elif parent_card is not None and choice.depth == "omit":
                    parent_cost = 0
            if parent_card is not None and choice.depth != "omit":
                parent_item = AssemblyItem(
                    card_id=parent_card.card_id,
                    card_kind=parent_card.card_kind,
                    depth="summary",
                    placement=_placement(parent_card, "summary"),
                    token_cost=parent_cost,
                    reason="implicit parent summary for selected child",
                    source_refs=parent_card.source_refs,
                    origin_event_id=parent_card.origin_event_id,
                )
                items.append(parent_item)
                trace.append(
                    {
                        "card_id": parent_card.card_id,
                        "card_kind": parent_card.card_kind,
                        "origin_event_id": parent_card.origin_event_id,
                        "retrieval_rank": "implicit_parent",
                        "retrieval_score": parent_card.retrieval_score,
                        "available_depths": list(parent_card.available_depths),
                        "attempted_depths": ["summary"],
                        "selected_depth": "summary",
                        "token_cost": parent_cost,
                        "remaining_before": remaining_before,
                        "remaining_after": max(0, remaining_before - parent_cost),
                        "decision": "selected_implicit_parent",
                        "blocked_depths": [],
                        "protected_turn_overlap": [],
                    }
                )
                remaining = max(0, remaining - parent_cost)
                selected_parent_event_ids.add(parent_card.origin_event_id)
                remaining_before = remaining
            remaining = max(0, remaining - choice.token_cost)
            items.append(
                AssemblyItem(
                    card_id=card.card_id,
                    card_kind=card.card_kind,
                    depth=choice.depth,
                    placement=_placement(card, choice.depth),
                    token_cost=choice.token_cost,
                    reason=_reason(card, choice, rank),
                    source_refs=card.source_refs,
                    origin_event_id=card.origin_event_id,
                )
            )
            trace.append(
                {
                    "card_id": card.card_id,
                    "card_kind": card.card_kind,
                    "origin_event_id": card.origin_event_id,
                    "retrieval_rank": rank,
                    "retrieval_score": card.retrieval_score,
                    "available_depths": list(card.available_depths),
                    "attempted_depths": list(choice.attempted_depths),
                    "selected_depth": choice.depth,
                    "token_cost": choice.token_cost,
                    "remaining_before": remaining_before,
                    "remaining_after": remaining,
                    "decision": choice.decision,
                    "blocked_depths": list(choice.blocked_depths),
                    "protected_turn_overlap": list(protected_overlap),
                }
            )
        materialization_policy = {
            "strategy": self.generated_by,
            "validation": "deferred_to_phase_7",
            "budget_available_tokens": budget.available_tokens,
            "selected_tokens": sum(item.token_cost for item in items),
            "protected_turn_ids": sorted(protected_turn_id_set),
            **(metadata or {}),
        }
        return AssemblyPlan(
            plan_id=f"assembly:{request_id}",
            request_id=request_id,
            mode=mode,  # type: ignore[arg-type]
            items=tuple(items),
            budget=budget,
            decision_trace=tuple(trace),
            materialization_policy=materialization_policy,
        )


def projected_cards_from_dicts(cards: Iterable[dict[str, object]]) -> tuple[ProjectedCard, ...]:
    return tuple(_projected_card_from_dict(card) for card in cards)


def _projected_card_from_dict(data: dict[str, object]) -> ProjectedCard:
    return ProjectedCard(
        card_id=str(data.get("card_id") or ""),
        card_kind=_card_kind(data.get("card_kind")),
        origin_event_id=str(data.get("origin_event_id") or ""),
        title=str(data.get("title") or ""),
        preview_text=str(data.get("preview_text") or ""),
        full_text_ref=_optional_str(data.get("full_text_ref")),
        source_refs=_str_tuple(data.get("source_refs")),
        backing_turn_ids=_str_tuple(data.get("backing_turn_ids")),
        backing_atom_ids=_str_tuple(data.get("backing_atom_ids")),
        available_depths=tuple(_card_depth(depth) for depth in _str_tuple(data.get("available_depths"))),
        token_cost_by_depth=_token_costs(data.get("token_cost_by_depth")),
        retrieval_score=_float(data.get("retrieval_score")),
        score_breakdown=dict(data.get("score_breakdown") or {})
        if isinstance(data.get("score_breakdown"), dict)
        else {},
        provenance=dict(data.get("provenance") or {})
        if isinstance(data.get("provenance"), dict)
        else {},
        state=str(data.get("state") or "available"),
    )


def _protected_overlap(card: ProjectedCard, protected_turn_ids: set[str]) -> tuple[str, ...]:
    if not protected_turn_ids or not card.backing_turn_ids:
        return ()
    return tuple(turn_id for turn_id in card.backing_turn_ids if turn_id in protected_turn_ids)


class _DepthChoice:
    def __init__(
        self,
        *,
        depth: CardDepth,
        token_cost: int,
        attempted_depths: tuple[CardDepth, ...],
        blocked_depths: tuple[dict[str, object], ...],
        decision: str,
    ) -> None:
        self.depth = depth
        self.token_cost = token_cost
        self.attempted_depths = attempted_depths
        self.blocked_depths = blocked_depths
        self.decision = decision


def _protected_turn_choice() -> _DepthChoice:
    return _DepthChoice(
        depth="omit",
        token_cost=0,
        attempted_depths=("omit",),
        blocked_depths=(
            {
                "depth": "full",
                "reason": "already_covered_by_recent_full_turns",
                "token_cost": 0,
            },
        ),
        decision="omitted_protected_recent_full_turns",
    )


def _parent_required_choice(parent_card: ProjectedCard, remaining: int) -> _DepthChoice:
    cost = _depth_cost(parent_card, "summary")
    return _DepthChoice(
        depth="omit",
        token_cost=0,
        attempted_depths=("omit",),
        blocked_depths=(
            {
                "depth": "summary",
                "reason": "parent_summary_exceeds_remaining_budget",
                "token_cost": cost,
                "remaining": remaining,
                "parent_card_id": parent_card.card_id,
            },
        ),
        decision="omitted_parent_summary_required",
    )


def _choose_depth(card: ProjectedCard, remaining: int) -> _DepthChoice:
    attempted: list[CardDepth] = []
    blocked: list[dict[str, object]] = []
    for depth in _depth_order(card):
        attempted.append(depth)
        allowed, reason = _depth_allowed(card, depth)
        cost = _depth_cost(card, depth)
        if not allowed:
            blocked.append({"depth": depth, "reason": reason, "token_cost": cost})
            continue
        if cost > remaining and depth != "omit":
            blocked.append(
                {
                    "depth": depth,
                    "reason": "exceeds_remaining_budget",
                    "token_cost": cost,
                    "remaining": remaining,
                }
            )
            continue
        decision = "selected" if depth != "omit" else "omitted"
        return _DepthChoice(
            depth=depth,
            token_cost=0 if depth == "omit" else cost,
            attempted_depths=tuple(attempted),
            blocked_depths=tuple(blocked),
            decision=decision,
        )
    return _DepthChoice(
        depth="omit",
        token_cost=0,
        attempted_depths=tuple(attempted),
        blocked_depths=tuple(blocked),
        decision="omitted",
    )


def _depth_order(card: ProjectedCard) -> tuple[CardDepth, ...]:
    available = set(card.available_depths)
    ordered = tuple(depth for depth in DEPTH_ORDER[card.card_kind] if depth in available)
    if "omit" not in ordered:
        ordered = (*ordered, "omit")
    return ordered


def _depth_allowed(card: ProjectedCard, depth: CardDepth) -> tuple[bool, str]:
    if depth == "omit":
        return True, ""
    if depth not in card.available_depths:
        return False, "depth_not_available"
    if depth not in card.token_cost_by_depth:
        return False, "token_cost_missing"
    if depth == "full" and card.card_kind != "fact" and not card.full_text_ref:
        return False, "full_source_unavailable"
    if card.card_kind == "tool_cluster" and depth not in {"full", "stub", "omit"}:
        return False, "tool_cluster_has_no_partial_summary_depth"
    return True, ""


def _is_event_parent(card: ProjectedCard) -> bool:
    return (
        card.card_kind == "event"
        and card.provenance.get("projection") == "event_parent"
        and card.provenance.get("role") == "parent_context"
    )


def _triggers_parent_summary(card: ProjectedCard) -> bool:
    if card.card_kind in {"source_span", "event"}:
        return False
    return bool(card.origin_event_id)


def _depth_cost(card: ProjectedCard, depth: CardDepth) -> int:
    if depth == "omit":
        return 0
    return max(0, int(card.token_cost_by_depth.get(depth, 0)))


def _placement(card: ProjectedCard, depth: CardDepth) -> Placement:
    if depth == "omit":
        return "omit"
    if card.card_kind == "source_span":
        return "appendix"
    if card.card_kind in {"fact"}:
        return "manifest"
    if card.card_kind == "tool_cluster":
        return "original" if depth == "full" else "manifest"
    if card.card_kind == "tool_evidence":
        return "manifest"
    if depth == "full":
        return "original"
    return "manifest"


def _reason(card: ProjectedCard, choice: _DepthChoice, rank: int) -> str:
    if choice.depth == "omit":
        return "omitted because no available depth fits remaining budget"
    richest = _depth_order(card)[0]
    if card.card_kind == "tool_cluster" and choice.depth == "full":
        return f"tool_cluster kept full because retrieval_score rank={rank} and full fits budget"
    if choice.depth == richest:
        return (
            f"selected because retrieval_score rank={rank} and {choice.depth} fits budget"
        )
    return (
        f"downgraded from {richest} to {choice.depth} because richer depths did not fit "
        "or were unavailable"
    )


def _retrieval_rank(card: ProjectedCard) -> int:
    raw = card.score_breakdown.get("retrieval_rank")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 999999


def _kind_order(kind: CardKind) -> int:
    return {
        "turn": 0,
        "fact": 1,
        "tool_evidence": 2,
        "tool_cluster": 2,
        "source_span": 3,
        "event": 4,
        "segment": 4,
        "atom": 5,
    }[kind]


def _card_kind(raw: object) -> CardKind:
    value = str(raw)
    if value not in DEPTH_ORDER:
        raise ValueError(f"invalid card_kind: {value}")
    return value  # type: ignore[return-value]


def _card_depth(raw: object) -> CardDepth:
    value = str(raw)
    if value not in {"full", "summary", "preview", "metadata", "stub", "omit"}:
        raise ValueError(f"invalid card depth: {value}")
    return value  # type: ignore[return-value]


def _str_tuple(raw: object) -> tuple[str, ...]:
    if isinstance(raw, (list, tuple)):
        return tuple(str(item) for item in raw)
    if raw is None:
        return ()
    return (str(raw),)


def _token_costs(raw: object) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    costs: dict[str, int] = {}
    for key, value in raw.items():
        try:
            costs[str(key)] = int(value)
        except (TypeError, ValueError):
            continue
    return costs


def _optional_str(raw: object) -> str | None:
    if raw is None:
        return None
    value = str(raw)
    return value or None


def _float(raw: object) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0
