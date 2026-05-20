"""Assembly models and deterministic planning utilities."""

from ctxpress.assembly.compat import (
    RecipeCompatibilityResult,
    assembly_plan_to_recipe_plan,
)
from ctxpress.assembly.greedy import (
    DEPTH_ORDER,
    GreedyAssemblyPlanner,
    projected_cards_from_dicts,
)
from ctxpress.assembly.materializer import (
    AssemblyMaterialization,
    fallback_memory_materialized_payload,
    materialize_memory_assembly_plan,
)
from ctxpress.assembly.models import (
    AssemblyBudget,
    AssemblyItem,
    AssemblyPlan,
    CardDepth,
    CardKind,
    ProjectedCard,
)
from ctxpress.assembly.projection import (
    CardProjectionService,
    projected_card_to_context_card,
    projected_cards_to_context_cards,
)

__all__ = [
    "AssemblyBudget",
    "AssemblyItem",
    "AssemblyPlan",
    "CardProjectionService",
    "CardDepth",
    "CardKind",
    "DEPTH_ORDER",
    "GreedyAssemblyPlanner",
    "ProjectedCard",
    "RecipeCompatibilityResult",
    "AssemblyMaterialization",
    "assembly_plan_to_recipe_plan",
    "fallback_memory_materialized_payload",
    "materialize_memory_assembly_plan",
    "projected_card_to_context_card",
    "projected_cards_to_context_cards",
    "projected_cards_from_dicts",
]
