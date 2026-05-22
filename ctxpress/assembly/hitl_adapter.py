"""Adapters that let HITL edit the same AssemblyPlan used by Auto mode."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from ctxpress.assembly.materializer import materialize_memory_assembly_plan
from ctxpress.assembly.models import (
    AssemblyItem,
    AssemblyPlan,
    CardDepth,
    CardKind,
    Placement,
    ProjectedCard,
)
from ctxpress.assembly.projection import projected_cards_to_context_cards
from ctxpress.assembly.replacement import materialize_replacement_assembly_plan
from ctxpress.blocks.model import Atom
from ctxpress.hitl.cards import ContextCards, collections_from_context_cards
from ctxpress.hitl.model import (
    BudgetEstimate,
    CompiledCardResult,
    CompileResult,
    CompilerHint,
    DraftSelection,
    LogicalContextDraft,
    PhysicalTimelineEntry,
)
from ctxpress.observe.tokens import TokenCounter


@dataclass(frozen=True)
class HitlAssemblyContext:
    candidate_set: object
    base_plan: AssemblyPlan
    cards: tuple[ProjectedCard, ...]
    source: str = "retrieval"


def logical_draft_from_assembly_plan(
    plan: AssemblyPlan,
    cards: tuple[ProjectedCard, ...],
    *,
    target_window: int,
) -> LogicalContextDraft:
    card_by_id = {card.card_id: card for card in cards}
    selections: list[DraftSelection] = []
    for item in plan.items:
        if item.depth == "omit":
            continue
        card = card_by_id.get(item.card_id)
        if card is None:
            continue
        selections.append(
            DraftSelection(
                selection_id=f"sel:{item.card_id}",
                card_id=item.card_id,
                card_kind=_hitl_kind(card.card_kind),
                representation=_representation_for_depth(item.depth),
                depth=item.depth,
                source_refs=item.source_refs,
            )
        )
    initial = LogicalContextDraft.initial(
        plan.request_id,
        target_window=target_window,
    )
    return dataclasses.replace(
        initial,
        draft_id=f"draft:{plan.plan_id}",
        selections=tuple(selections),
    )


def context_cards_from_assembly_plan(
    plan: AssemblyPlan,
    cards: tuple[ProjectedCard, ...],
    *,
    draft: LogicalContextDraft | None = None,
) -> ContextCards:
    card_by_id = {card.card_id: card for card in cards}
    selected = (
        {
            selection.card_id
            for selection in draft.selections
            if selection.action != "remove"
        }
        if draft is not None
        else {item.card_id for item in plan.items if item.depth != "omit"}
    )
    depth_by_id = (
        {}
        if draft is not None
        else {item.card_id: item.depth for item in plan.items if item.depth != "omit"}
    )
    if draft is not None:
        for selection in draft.selections:
            card = card_by_id.get(selection.card_id)
            if card is None:
                continue
            if selection.action == "remove":
                depth_by_id.pop(selection.card_id, None)
            else:
                depth_by_id[selection.card_id] = _depth_from_selection(selection, card)
    context_cards = tuple(
        dataclasses.replace(
            card,
            metadata={**card.metadata, "selected_depth": depth_by_id.get(card.card_id)},
        )
        for card in projected_cards_to_context_cards(cards, selected_card_ids=selected)
    )
    return ContextCards(
        collections=collections_from_context_cards(context_cards),
        cards=context_cards,
    )


def patch_assembly_plan_from_logical_draft(
    base_plan: AssemblyPlan,
    cards: tuple[ProjectedCard, ...],
    draft: LogicalContextDraft,
) -> AssemblyPlan:
    card_by_id = {card.card_id: card for card in cards}
    base_by_id = {item.card_id: item for item in base_plan.items}
    selection_by_id = {
        selection.card_id: selection
        for selection in draft.selections
        if selection.action != "remove" and selection.card_id in card_by_id
    }
    ordered_ids = [item.card_id for item in base_plan.items if item.card_id in card_by_id]
    ordered_ids.extend(card_id for card_id in selection_by_id if card_id not in ordered_ids)

    remaining = base_plan.budget.available_tokens
    items: list[AssemblyItem] = []
    trace: list[dict[str, object]] = []
    for rank, card_id in enumerate(ordered_ids, start=1):
        card = card_by_id[card_id]
        selection = selection_by_id.get(card_id)
        if selection is None:
            item = _item(card, "omit", 0, "omit", "removed by HITL draft")
            items.append(item)
            trace.append(_trace_row(card, rank, "omit", 0, remaining, remaining, "removed"))
            continue
        depth = _depth_from_selection(selection, card)
        cost = _token_cost(card, depth)
        reason = f"selected by HITL draft as {depth}"
        decision = "selected_over_budget" if depth != "omit" and cost > remaining else "selected"
        before = remaining
        remaining = max(0, remaining - cost)
        item = _item(card, depth, cost, _placement(card, depth), reason)
        items.append(item)
        trace.append(_trace_row(card, rank, depth, cost, before, remaining, decision))

    for card_id, base_item in base_by_id.items():
        if card_id in ordered_ids:
            continue
        items.append(dataclasses.replace(base_item, depth="omit", placement="omit", token_cost=0))

    materialization_policy = dict(base_plan.materialization_policy)
    materialization_policy["hitl_patch"] = {
        "draft_id": draft.draft_id,
        "selected_card_ids": list(selection_by_id),
    }
    return AssemblyPlan(
        plan_id=base_plan.plan_id,
        request_id=base_plan.request_id,
        mode="hitl",
        items=tuple(items),
        budget=base_plan.budget,
        decision_trace=tuple(trace),
        materialization_policy=materialization_policy,
    )


def compile_memory_hitl_draft(
    *,
    raw_payload: dict,
    provider_format: str,
    model: str,
    atoms: list[Atom],
    base_plan: AssemblyPlan,
    cards: tuple[ProjectedCard, ...],
    draft: LogicalContextDraft,
    counter: TokenCounter,
    store,
    materialization_strategy: str = "manifest",
    mandatory_policy: dict[str, object] | None = None,
) -> CompileResult:
    card_by_id = {card.card_id: card for card in cards}
    missing = tuple(
        selection.card_id
        for selection in draft.selections
        if selection.action != "remove" and selection.card_id not in card_by_id
    )
    if missing:
        return _compile_error(
            base_plan,
            "unknown selected memory cards: " + ", ".join(missing),
            code="unknown_card",
            card_id=missing[0],
        )

    plan = patch_assembly_plan_from_logical_draft(base_plan, cards, draft)
    selected_tokens = sum(item.token_cost for item in plan.items if item.depth != "omit")
    overflow_tokens = max(0, selected_tokens - plan.budget.available_tokens)
    if overflow_tokens > 0:
        return _compile_error(
            plan,
            "HITL-selected memory cards exceed the available assembly budget.",
            code="context_window_exceeded",
            selected_tokens=selected_tokens,
            overflow_tokens=overflow_tokens,
        )

    try:
        if materialization_strategy == "replacement":
            materialized = materialize_replacement_assembly_plan(
                raw_payload=raw_payload,
                provider_format=provider_format,
                model=model,
                atoms=atoms,
                plan=plan,
                cards=cards,
                counter=counter,
                store=store,
                mandatory_policy=mandatory_policy,
            )
        else:
            materialized = materialize_memory_assembly_plan(
                raw_payload=raw_payload,
                provider_format=provider_format,
                model=model,
                atoms=atoms,
                plan=plan,
                cards=cards,
                counter=counter,
                store=store,
            )
    except ValueError as exc:
        return _compile_error(plan, str(exc), selected_tokens=selected_tokens)

    manifest = materialized.manifest_plan
    return CompileResult(
        status="ok",
        logical_plan_id=draft.draft_id,
        physical_plan_id=f"physical:{draft.draft_id}",
        materialized_payload_id=materialized.materialized_payload.materialized_payload_id,
        token_summary={
            "original_tokens": materialized.materialized_payload.diff_summary.get("original_tokens", 0),
            "selected_context_tokens": selected_tokens,
            "compiled_tokens": materialized.materialized_payload.token_estimate,
        },
        budget_estimate=BudgetEstimate(
            target_tokens=plan.budget.context_window,
            minimum_safe_tokens=0,
            selected_context_tokens=selected_tokens,
            remaining_tokens=max(0, plan.budget.available_tokens - selected_tokens),
            overflow_tokens=max(0, selected_tokens - plan.budget.available_tokens),
            estimate_state="compiled",
        ),
        cache_impact={
            "strategy": draft.mode,
            "risk": "safe",
            "requires_confirmation": False,
        },
        physical_timeline=(
            PhysicalTimelineEntry(
                label="replacement physical payload"
                if materialization_strategy == "replacement"
                else "base physical payload",
                placement="chronological",
                token_estimate=max(0, materialized.materialized_payload.token_estimate - selected_tokens),
            ),
            PhysicalTimelineEntry(
                label="Memory Context Manifest",
                placement=manifest.insertion if manifest is not None else "none",
                token_estimate=manifest.token_estimate if manifest is not None else 0,
                card_ids=materialized.selected_card_ids,
            ),
        ),
        card_results=tuple(_card_result(item) for item in plan.items),
        hints=(),
        preview_payload=materialized.payload,
        manifest_plan=manifest,
        card_lineage={
            card.card_id: {
                "source_refs": list(card.source_refs),
                "origin_event_id": card.origin_event_id,
                "available_depths": list(card.available_depths),
            }
            for card in cards
        },
    )

def _compile_error(
    plan: AssemblyPlan,
    message: str,
    *,
    code: str = "memory_hitl_compile_failed",
    card_id: str | None = None,
    selected_tokens: int = 0,
    overflow_tokens: int = 0,
) -> CompileResult:
    return CompileResult(
        status="error",
        logical_plan_id=plan.plan_id,
        physical_plan_id=f"physical:{plan.plan_id}",
        materialized_payload_id=None,
        token_summary={"compiled_tokens": 0, "selected_context_tokens": selected_tokens},
        budget_estimate=BudgetEstimate(
            target_tokens=plan.budget.context_window,
            minimum_safe_tokens=0,
            selected_context_tokens=selected_tokens,
            remaining_tokens=max(0, plan.budget.available_tokens - selected_tokens),
            overflow_tokens=overflow_tokens,
            estimate_state="compiled",
        ),
        cache_impact={"strategy": "cache_safe", "risk": "unknown"},
        card_results=tuple(_card_result(item) for item in plan.items),
        hints=(
            CompilerHint(
                code=code,
                severity="error",
                message=message,
                card_id=card_id,
            ),
        ),
    )


def _depth_from_selection(selection: DraftSelection, card: ProjectedCard) -> CardDepth:
    if selection.depth is not None and selection.depth in card.available_depths:
        return selection.depth
    if selection.representation == "full" and "full" in card.available_depths:
        return "full"
    if selection.representation == "summary" and "summary" in card.available_depths:
        return "summary"
    if card.card_kind in {"fact", "tool_cluster"} and "full" in card.available_depths:
        return "full"
    if card.card_kind == "source_span" and "preview" in card.available_depths:
        return "preview"
    for depth in ("summary", "preview", "metadata", "stub", "full"):
        if depth in card.available_depths:
            return depth  # type: ignore[return-value]
    return "omit"


def _representation_for_depth(depth: CardDepth):
    if depth == "full":
        return "full"
    if depth == "summary":
        return "summary"
    return None


def _hitl_kind(kind: CardKind):
    return "segment" if kind in {"event", "segment", "atom"} else kind


def _item(
    card: ProjectedCard,
    depth: CardDepth,
    cost: int,
    placement: Placement,
    reason: str,
) -> AssemblyItem:
    return AssemblyItem(
        card_id=card.card_id,
        card_kind=card.card_kind,
        depth=depth,
        placement=placement,
        token_cost=cost,
        reason=reason,
        source_refs=card.source_refs,
        origin_event_id=card.origin_event_id,
    )


def _trace_row(
    card: ProjectedCard,
    rank: int,
    depth: CardDepth,
    cost: int,
    before: int,
    after: int,
    decision: str,
) -> dict[str, object]:
    return {
        "card_id": card.card_id,
        "card_kind": card.card_kind,
        "origin_event_id": card.origin_event_id,
        "retrieval_rank": rank,
        "retrieval_score": card.retrieval_score,
        "selected_depth": depth,
        "token_cost": cost,
        "remaining_before": before,
        "remaining_after": after,
        "decision": decision,
        "source": "hitl_draft_patch",
    }


def _placement(card: ProjectedCard, depth: CardDepth) -> Placement:
    if depth == "omit":
        return "omit"
    if card.card_kind == "source_span":
        return "appendix"
    if card.card_kind == "fact":
        return "manifest"
    if card.card_kind == "tool_cluster":
        return "original" if depth == "full" else "manifest"
    if card.card_kind == "tool_evidence":
        return "manifest"
    return "original" if depth == "full" else "manifest"


def _token_cost(card: ProjectedCard, depth: CardDepth) -> int:
    if depth == "omit":
        return 0
    return max(0, int(card.token_cost_by_depth.get(depth, 0)))


def _card_result(item: AssemblyItem) -> CompiledCardResult:
    return CompiledCardResult(
        card_id=item.card_id,
        logical_state="loaded" if item.depth != "omit" else "removed",
        physical_depth=item.depth,
        placement=item.placement,
        tokens_before=item.token_cost,
        tokens_after=item.token_cost,
        changed=item.placement == "manifest" or item.depth != "full",
        reason=item.reason,
    )
