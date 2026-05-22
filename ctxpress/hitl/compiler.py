"""Deterministic LogicalContextDraft compiler for the HITL Context IDE."""

from __future__ import annotations

from ctxpress.blocks.model import Atom
from ctxpress.hitl.cards import ContextCards
from ctxpress.hitl.manifest import (
    build_manifest_plan,
    materialize_manifest_payload,
    render_manifest_text,
)
from ctxpress.hitl.model import (
    BudgetEstimate,
    CompiledCardResult,
    CompileResult,
    CompilerHint,
    ContextCardDto,
    DraftSelection,
    LogicalContextDraft,
    ManifestSection,
    PhysicalTimelineEntry,
    ResolvedCard,
)
from ctxpress.hitl.provider_graph import (
    ToolCluster,
    build_provider_graph,
    validate_tool_cluster,
)
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.apply import replacement_text_for_level
from ctxpress.recipe.materializer import materialize_recipe_payload
from ctxpress.recipe.model import Level, Recipe, RecipeMetadata


def compile_logical_draft(
    *,
    raw_payload: dict,
    provider_format: str,
    model: str,
    atoms: list[Atom],
    cards: ContextCards,
    draft: LogicalContextDraft,
    counter: TokenCounter,
) -> CompileResult:
    graph = build_provider_graph(raw_payload, provider_format, atoms, model)
    card_by_id = cards.card_by_id()
    tool_by_id = {cluster.cluster_id: cluster for cluster in cards.tool_clusters}
    resolved: list[ResolvedCard] = []
    hints: list[CompilerHint] = []
    for selection in draft.selections:
        if selection.action == "remove":
            continue
        card = card_by_id.get(selection.card_id)
        if card is None:
            hints.append(
                CompilerHint(
                    code="unknown_card",
                    severity="error",
                    message=f"Selected card {selection.card_id} is not available.",
                    card_id=selection.card_id,
                    suggested_actions=("remove the missing card",),
                )
            )
            continue
        resolved_card, card_hints = _resolve_card(card, selection, tool_by_id)
        resolved.append(resolved_card)
        hints.extend(card_hints)

    manifest_sections = _manifest_sections(resolved, counter)
    manifest_plan = build_manifest_plan(manifest_sections, graph)
    if manifest_sections and manifest_plan.insertion == "none":
        hints.append(
            CompilerHint(
                code="no_safe_manifest_slot",
                severity="error",
                message="No provider-safe slot exists for the Context Manifest.",
                suggested_actions=(
                    "remove selected manifest cards",
                    "try a different compile mode",
                ),
            )
        )

    for card in resolved:
        if card.card_kind != "tool_cluster":
            continue
        cluster_data = card.metadata.get("tool_cluster")
        cluster = tool_by_id.get(card.card_id)
        if cluster is None and isinstance(cluster_data, dict):
            cluster = ToolCluster(
                cluster_id=str(cluster_data.get("cluster_id") or card.card_id),
                tool_name=str(cluster_data.get("tool_name") or "tool"),
                tool_use_atoms=tuple(str(x) for x in _as_list(cluster_data.get("tool_use_atoms"))),
                tool_result_atoms=tuple(
                    str(x) for x in _as_list(cluster_data.get("tool_result_atoms"))
                ),
                related_atom_ids=tuple(
                    str(x) for x in _as_list(cluster_data.get("related_atom_ids"))
                ),
                source_refs=tuple(str(x) for x in _as_list(cluster_data.get("source_refs"))),
            )
        if cluster is None:
            hints.append(
                CompilerHint(
                    code="tool_cluster_unavailable",
                    severity="error",
                    message=f"Selected tool cluster {card.card_id} is unavailable.",
                    card_id=card.card_id,
                )
            )
            continue
        if error := validate_tool_cluster(graph, cluster):
            hints.append(
                CompilerHint(
                    code=error,
                    severity="error",
                    message=f"Selected tool cluster {card.title} cannot be made provider-safe.",
                    card_id=card.card_id,
                    suggested_actions=(
                        "load the parent segment as full",
                        "remove the tool cluster",
                    ),
                )
            )

    physical_recipe, preserved_atom_ids, selected_full_atom_ids, physical_hints = _physical_recipe(
        atoms=atoms,
        graph=graph,
        draft=draft,
        resolved=resolved,
    )
    hints.extend(physical_hints)

    manifest_tokens = (
        counter.count_text(render_manifest_text(manifest_plan)) if manifest_plan.sections else 0
    )
    compiled_tokens = _estimate_compiled_tokens(
        atoms,
        physical_recipe.block_levels,
        counter,
        manifest_tokens,
    )
    budget = _budget_estimate(
        atoms=atoms,
        draft=draft,
        resolved=resolved,
        manifest_tokens=manifest_tokens,
        compiled_tokens=compiled_tokens,
        preserved_atom_ids=preserved_atom_ids,
        selected_full_atom_ids=selected_full_atom_ids,
    )
    for card in resolved:
        if card.summary_status == "extractive_fallback":
            hints.append(
                CompilerHint(
                    code="extractive_fallback",
                    severity="warning",
                    message=f"Summary card {card.title} uses deterministic extractive fallback.",
                    card_id=card.card_id,
                    suggested_actions=("inspect source before release",),
                )
            )
    if budget.overflow_tokens > 0:
        hints.append(
            CompilerHint(
                code="context_window_exceeded",
                severity="error",
                message="Cannot compile in cache_safe mode; selected context exceeds the target window.",
                suggested_actions=(
                    "remove one or more large selected cards",
                    "switch selected segments from full to summary",
                    "remove selected source spans or tool clusters",
                ),
            )
        )

    status = _status_from_hints(hints)
    preview_payload = None
    materialized_id = None
    token_summary = {
        "original_tokens": sum(atom.tokens for atom in atoms),
        "selected_context_tokens": budget.selected_context_tokens,
        "compiled_tokens": compiled_tokens,
    }
    if status != "error":
        rewritten = materialize_recipe_payload(
            raw_payload,
            provider_format,
            atoms,
            physical_recipe,
            counter,
            summaries={},
            plan_id=draft.draft_id,
            metadata={"logical_draft_id": draft.draft_id, "compile_mode": draft.mode},
        )
        if rewritten.validation.get("status") != "ok":
            reason = "; ".join(str(item) for item in rewritten.validation.get("errors", []))
            hints.append(
                CompilerHint(
                    code="provider_validation_error",
                    severity="error",
                    message=reason or "physical context materialization failed",
                    suggested_actions=("remove conflicting selected cards",),
                )
            )
            status = "error"
        else:
            try:
                preview_payload, materialized = materialize_manifest_payload(
                    rewritten.payload,
                    provider_format,
                    manifest_plan,
                    graph,
                    counter,
                    request_id=draft.request_id,
                    plan_id=draft.draft_id,
                )
                materialized_id = str(materialized["materialized_payload_id"])
                token_summary["compiled_tokens"] = rewritten.token_estimate + manifest_tokens
            except ValueError as exc:
                hints.append(
                    CompilerHint(
                        code="provider_validation_error",
                        severity="error",
                        message=str(exc),
                        suggested_actions=("remove selected manifest cards",),
                    )
                )
                status = "error"

    timeline = (
        PhysicalTimelineEntry(
            label="base physical payload",
            placement="chronological",
            token_estimate=compiled_tokens - manifest_tokens,
        ),
        PhysicalTimelineEntry(
            label="Context Manifest",
            placement=manifest_plan.insertion,
            token_estimate=manifest_tokens,
            card_ids=tuple(card.card_id for card in resolved if _is_manifest_card(card)),
        ),
    )
    return CompileResult(
        status=status,
        logical_plan_id=draft.draft_id,
        physical_plan_id=f"physical:{draft.draft_id}",
        materialized_payload_id=materialized_id,
        token_summary=token_summary,
        budget_estimate=budget,
        cache_impact={
            "strategy": draft.mode,
            "risk": "safe",
            "frontier_position": graph.cache_frontier_position,
            "invalidated_cached_tokens": 0,
            "requires_confirmation": False,
        },
        physical_timeline=timeline,
        card_results=tuple(_card_result(card) for card in resolved),
        hints=tuple(hints),
        preview_payload=preview_payload,
        manifest_plan=manifest_plan,
        card_lineage={
            card.card_id: {"source_refs": list(card.source_refs), "atom_ids": list(card.atom_ids)}
            for card in resolved
        },
    )


def _resolve_card(
    card: ContextCardDto,
    selection: DraftSelection,
    tool_by_id: dict[str, ToolCluster],
) -> tuple[ResolvedCard, list[CompilerHint]]:
    hints: list[CompilerHint] = []
    representation = selection.representation
    if card.kind in {"segment", "turn"} and representation is None:
        representation = "summary"
    if card.kind in {"segment", "turn"} and representation == "summary" and card.tokens_summary is None:
        hints.append(
            CompilerHint(
                code="summary_unavailable",
                severity="error",
                message=f"Summary representation is unavailable for {card.title}.",
                card_id=card.card_id,
                suggested_actions=("load the segment as full",),
            )
        )
    token_estimate = (
        card.tokens_full
        if representation == "full" or card.kind in {"tool_cluster", "tool_evidence", "source_span"}
        else card.tokens_summary
        if card.tokens_summary is not None
        else card.tokens_full
    )
    metadata = dict(card.metadata)
    if card.kind == "tool_cluster" and card.card_id in tool_by_id:
        metadata["tool_cluster"] = tool_by_id[card.card_id].as_dict()
    text = card.text_full or card.text_preview
    return (
        ResolvedCard(
            card_id=card.card_id,
            card_kind=card.kind,
            title=card.title,
            representation=representation,
            source_refs=card.source_refs,
            atom_ids=card.backing_atom_ids,
            text=text,
            token_estimate=token_estimate,
            summary_status=card.summary_status,
            metadata=metadata,
        ),
        hints,
    )


def _manifest_sections(
    resolved: list[ResolvedCard],
    counter: TokenCounter,
) -> list[ManifestSection]:
    grouped: dict[str, list[ResolvedCard]] = {
        "facts": [],
        "summaries": [],
        "sources": [],
        "tools": [],
    }
    for card in resolved:
        if card.card_kind == "fact":
            grouped["facts"].append(card)
        elif card.card_kind in {"segment", "turn"} and card.representation == "summary":
            grouped["summaries"].append(card)
        elif card.card_kind == "tool_evidence":
            grouped["tools"].append(card)
        elif card.card_kind == "source_span":
            grouped["sources"].append(card)
    titles = {
        "facts": "Facts",
        "summaries": "Summaries",
        "sources": "Sources",
        "tools": "Tools",
    }
    sections: list[ManifestSection] = []
    for key, rows in grouped.items():
        if not rows:
            continue
        text = "\n".join(f"- {row.title}: {row.text}" for row in rows)
        sections.append(
            ManifestSection(
                section=key,  # type: ignore[arg-type]
                title=titles[key],
                text=text,
                card_ids=tuple(row.card_id for row in rows),
                source_refs=tuple(dict.fromkeys(ref for row in rows for ref in row.source_refs)),
                token_estimate=counter.count_text(text),
            )
        )
    return sections


def _physical_recipe(
    *,
    atoms: list[Atom],
    graph,
    draft: LogicalContextDraft,
    resolved: list[ResolvedCard],
) -> tuple[Recipe, set[str], set[str], list[CompilerHint]]:
    known_atom_ids = {str(atom.atom_id) for atom in atoms}
    preserved_atom_ids = _preserved_atom_ids(atoms, graph, draft)
    block_levels = {
        atom.atom_id: Level.L3_FULL
        if str(atom.atom_id) in preserved_atom_ids
        else Level.L0_METADATA
        for atom in atoms
    }
    selected_full_atom_ids: set[str] = set()
    hints: list[CompilerHint] = []

    for card in resolved:
        card_atom_ids = {atom_id for atom_id in card.atom_ids if atom_id in known_atom_ids}
        missing_atom_ids = sorted(set(card.atom_ids) - known_atom_ids)
        if missing_atom_ids:
            hints.append(
                CompilerHint(
                    code="card_atom_unavailable",
                    severity="error",
                    message=f"Selected card {card.title} references atoms that are unavailable.",
                    card_id=card.card_id,
                    suggested_actions=("remove the card and refresh HITL context",),
                )
            )
            continue

        if card.card_kind in {"segment", "turn"} and card.representation == "summary":
            blocked = sorted(card_atom_ids & preserved_atom_ids)
            if blocked:
                hints.append(
                    CompilerHint(
                        code="summary_overlaps_preserved_context",
                        severity="error",
                        message=(
                            f"Segment {card.title} cannot be compiled as summary in cache_safe "
                            "mode because part of it is protected or inside the cache frontier."
                        ),
                        card_id=card.card_id,
                        suggested_actions=(
                            "load the segment as full",
                            "remove the segment summary",
                            "switch compile mode after reviewing cache impact",
                        ),
                    )
                )
            continue

        if card.card_kind == "tool_cluster" or (
            card.card_kind in {"segment", "turn"} and card.representation == "full"
        ):
            selected_full_atom_ids.update(card_atom_ids)
            for atom in atoms:
                if str(atom.atom_id) in card_atom_ids:
                    block_levels[atom.atom_id] = Level.L3_FULL

    recipe = Recipe(
        recipe_id=f"recipe:hitl_context_physical:{draft.draft_id}",
        request_id=draft.request_id,
        conversation_id=None,
        session_id="",
        base_request_id=draft.base_request_id,
        block_levels=block_levels,
        metadata=RecipeMetadata(
            source="hitl_user",
            proposed_at=0.0,
            finalized_at=None,
            estimated_tokens_in=0,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
        pinned_atoms=set(),
        omitted_atoms=set(),
        operations=[],
    )
    return recipe, preserved_atom_ids, selected_full_atom_ids, hints


def _preserved_atom_ids(atoms: list[Atom], graph, draft: LogicalContextDraft) -> set[str]:
    preserved = {
        str(atom.atom_id)
        for atom in atoms
        if atom.protected or str(atom.atom_id) in graph.protected_atom_ids
    }
    if draft.mode == "cache_safe" and draft.constraints.preserve_cache_frontier:
        frontier_position = graph.cache_frontier_position
        if frontier_position is not None and frontier_position >= 0:
            preserved.update(
                str(atom.atom_id) for atom in atoms if atom.position <= frontier_position
            )
    return preserved


def _estimate_compiled_tokens(
    atoms: list[Atom],
    block_levels,
    counter: TokenCounter,
    manifest_tokens: int,
) -> int:
    total = manifest_tokens
    for atom in atoms:
        level = block_levels.get(atom.atom_id, Level.L3_FULL)
        if level == Level.L3_FULL:
            total += atom.tokens
            continue
        text = replacement_text_for_level(atom, level)
        total += counter.count_text(text) * max(1, len(atom.json_paths))
    return total


def _budget_estimate(
    *,
    atoms: list[Atom],
    draft: LogicalContextDraft,
    resolved: list[ResolvedCard],
    manifest_tokens: int,
    compiled_tokens: int,
    preserved_atom_ids: set[str],
    selected_full_atom_ids: set[str],
) -> BudgetEstimate:
    target = draft.constraints.target_window
    if target <= 0:
        target = compiled_tokens + 8192
    preserved_tokens = sum(atom.tokens for atom in atoms if str(atom.atom_id) in preserved_atom_ids)
    minimum = max(
        draft.constraints.minimum_safe_tokens,
        draft.constraints.minimum_safe_tokens_floor,
        preserved_tokens,
    )
    atom_tokens = {str(atom.atom_id): atom.tokens for atom in atoms}
    selected_tokens = manifest_tokens + sum(
        atom_tokens.get(atom_id, 0)
        for atom_id in selected_full_atom_ids
        if atom_id not in preserved_atom_ids
    )
    required_tokens = max(compiled_tokens, minimum + selected_tokens)
    remaining = target - required_tokens
    overflow = max(0, -remaining)
    largest = tuple(
        {
            "card_id": card.card_id,
            "title": card.title,
            "tokens": card.token_estimate,
            "kind": card.card_kind,
        }
        for card in sorted(resolved, key=lambda item: item.token_estimate, reverse=True)[:5]
    )
    return BudgetEstimate(
        target_tokens=target,
        minimum_safe_tokens=minimum,
        selected_context_tokens=selected_tokens,
        remaining_tokens=max(0, remaining),
        overflow_tokens=overflow,
        estimate_state="compiled",
        largest_selected_cards=largest,
    )


def _card_result(card: ResolvedCard) -> CompiledCardResult:
    if _is_manifest_card(card):
        depth = "summary" if card.representation == "summary" else "manifest"
        placement = "manifest"
        changed = True
        reason = "Included in Context Manifest."
    elif card.card_kind == "tool_cluster":
        depth = "full"
        placement = "original_tool_chain"
        changed = False
        reason = "Provider-safe tool cluster remains in original chronology."
    else:
        depth = "full"
        placement = "original"
        changed = False
        reason = "Full source atoms remain in original chronology."
    return CompiledCardResult(
        card_id=card.card_id,
        logical_state="loaded",
        physical_depth=depth,
        placement=placement,
        tokens_before=card.token_estimate,
        tokens_after=card.token_estimate,
        changed=changed,
        reason=reason,
    )


def _is_manifest_card(card: ResolvedCard) -> bool:
    return (
        card.card_kind == "fact"
        or card.card_kind == "tool_evidence"
        or card.card_kind == "source_span"
        or (card.card_kind in {"segment", "turn"} and card.representation == "summary")
    )


def _status_from_hints(hints: list[CompilerHint]) -> str:
    if any(hint.severity == "error" for hint in hints):
        return "error"
    if any(hint.severity == "warning" for hint in hints):
        return "warning"
    return "ok"


def _as_list(value: object) -> list:
    return value if isinstance(value, list) else []
