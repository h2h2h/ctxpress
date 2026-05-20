"""Compatibility adapters from logical AssemblyPlan to legacy Recipe plans."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from ctxpress.assembly.models import AssemblyPlan, CardDepth, ProjectedCard
from ctxpress.recipe.model import (
    AssemblyBudget as RecipeAssemblyBudget,
)
from ctxpress.recipe.model import (
    AssemblyItem as RecipeAssemblyItem,
)
from ctxpress.recipe.model import (
    AssemblyPlan as RecipeAssemblyPlan,
)
from ctxpress.recipe.model import (
    AtomId,
)
from ctxpress.recipe.model import (
    Depth as RecipeDepth,
)

RecipeMode = Literal["cache_safe", "balanced", "freeform"]
RecipeStatus = Literal["draft", "staged", "approved", "applied", "fallback"]
RecipeGeneratedBy = Literal["auto", "hitl_user", "hitl_fallback", "dry_run"]


@dataclass(frozen=True)
class RecipeCompatibilityResult:
    plan: RecipeAssemblyPlan
    skipped_items: tuple[dict[str, object], ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "plan_id": self.plan.plan_id,
            "request_id": self.plan.request_id,
            "recipe_compat": self.plan.recipe_compat.as_wire()
            if self.plan.recipe_compat is not None
            else {},
            "skipped_items": [dict(item) for item in self.skipped_items],
        }


def assembly_plan_to_recipe_plan(
    plan: AssemblyPlan,
    cards: Sequence[ProjectedCard] | Mapping[str, ProjectedCard],
    *,
    base_request_id: str,
    session_id: str,
    conversation_id: str | None = None,
    mode: RecipeMode = "balanced",
    status: RecipeStatus = "draft",
    generated_by: RecipeGeneratedBy | None = None,
    created_at: float = 0.0,
) -> RecipeCompatibilityResult:
    card_by_id = dict(cards) if isinstance(cards, Mapping) else {card.card_id: card for card in cards}
    items: list[RecipeAssemblyItem] = []
    skipped: list[dict[str, object]] = []
    for item in plan.items:
        card = card_by_id.get(item.card_id)
        if card is None:
            skipped.append(
                {
                    "card_id": item.card_id,
                    "reason": "projected_card_missing",
                    "depth": item.depth,
                }
            )
            continue
        atom_ids = tuple(AtomId(atom_id) for atom_id in card.backing_atom_ids)
        if not atom_ids:
            skipped.append(
                {
                    "card_id": item.card_id,
                    "reason": "no_backing_atom_ids",
                    "depth": item.depth,
                }
            )
            continue
        items.append(
            RecipeAssemblyItem(
                item_id=item.card_id,
                block_id=item.card_id,
                resolved_atom_ids=atom_ids,
                source_refs=item.source_refs,
                depth=RecipeDepth(item.depth),
                placement=item.placement,
                token_estimate=item.token_cost,
                rationale=item.reason,
                fallback_depth=RecipeDepth(_fallback_depth(item.depth, card.available_depths)),
            )
        )

    recipe_plan = RecipeAssemblyPlan(
        plan_id=plan.plan_id,
        request_id=plan.request_id,
        base_request_id=base_request_id,
        session_id=session_id,
        conversation_id=conversation_id,
        mode=mode,
        status=status,
        generated_by=generated_by or ("hitl_user" if plan.mode == "hitl" else "auto"),
        budget=_recipe_budget(plan),
        items=tuple(items),
        created_at=created_at,
    )
    return RecipeCompatibilityResult(plan=recipe_plan, skipped_items=tuple(skipped))


def _recipe_budget(plan: AssemblyPlan) -> RecipeAssemblyBudget:
    budget = plan.budget
    return RecipeAssemblyBudget(
        context_window=budget.context_window,
        target_tokens=budget.available_tokens,
        protected_budget=budget.reserved_provider_tokens + budget.reserved_current_user_tokens,
        recent_budget=budget.reserved_recent_context_tokens,
        manifest_budget=budget.safety_margin_tokens,
    )


def _fallback_depth(selected_depth: CardDepth, available_depths: tuple[CardDepth, ...]) -> CardDepth:
    order: tuple[CardDepth, ...] = ("full", "summary", "preview", "metadata", "stub", "omit")
    if selected_depth == "omit":
        return "omit"
    try:
        start = order.index(selected_depth) + 1
    except ValueError:
        start = 0
    available = set(available_depths)
    for depth in order[start:]:
        if depth != "omit" and depth in available:
            return depth
    return selected_depth
