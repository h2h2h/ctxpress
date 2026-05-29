from __future__ import annotations

from ctxpress.assembly.compat import assembly_plan_to_recipe_plan
from ctxpress.assembly.greedy import GreedyAssemblyPlanner, projected_cards_from_dicts
from ctxpress.assembly.models import AssemblyBudget, CardDepth, CardKind, ProjectedCard
from ctxpress.recipe.model import AtomId, Depth, Level
from ctxpress.retrieval.models import CandidateSet, RetrievedMemoryEvent


def test_greedy_uses_event_summary_and_downgrades_other_cards_under_budget() -> None:
    cards = (
        _card(
            "event:first",
            "event",
            score=0.95,
            rank=1,
            full_text_ref="raw:first",
            costs={"full": 60, "summary": 20, "preview": 10, "stub": 4, "omit": 0},
        ),
        _card(
            "event:second",
            "event",
            score=0.90,
            rank=2,
            full_text_ref="raw:second",
            costs={"full": 70, "summary": 25, "preview": 10, "stub": 4, "omit": 0},
        ),
        _card(
            "tool_cluster:third",
            "tool_cluster",
            score=0.80,
            rank=3,
            full_text_ref="raw:third",
            depths=("full", "stub", "omit"),
            costs={"full": 50, "stub": 8, "omit": 0},
        ),
    )

    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-1",
        cards=cards,
        budget=AssemblyBudget(context_window=53),
    )

    assert [(item.card_id, item.depth, item.token_cost) for item in plan.items] == [
        ("event:first", "summary", 20),
        ("event:second", "summary", 25),
        ("tool_cluster:third", "stub", 8),
    ]
    assert sum(item.token_cost for item in plan.items) == 53
    assert plan.items[0].placement == "manifest"
    assert plan.items[1].placement == "manifest"
    assert plan.items[2].placement == "manifest"
    assert plan.decision_trace[0]["attempted_depths"] == ["summary"]
    assert "full" not in plan.decision_trace[0]["attempted_depths"]
    assert plan.decision_trace[2]["attempted_depths"] == ["full", "stub"]
    assert plan.decision_trace[2]["blocked_depths"][0]["reason"] == "exceeds_remaining_budget"


def test_event_full_depth_is_never_attempted() -> None:
    card = _card(
        "event:no-raw",
        "event",
        score=0.9,
        rank=1,
        full_text_ref=None,
        costs={"full": 30, "summary": 12, "preview": 6, "stub": 4, "omit": 0},
    )

    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-2",
        cards=(card,),
        budget=AssemblyBudget(context_window=100),
    )

    assert plan.items[0].depth == "summary"
    assert plan.decision_trace[0]["attempted_depths"] == ["summary"]
    assert plan.decision_trace[0]["blocked_depths"] == []


def test_tool_cluster_never_uses_summary_depth() -> None:
    card = _card(
        "tool_cluster:read",
        "tool_cluster",
        score=0.9,
        rank=1,
        full_text_ref="raw:tool",
        depths=("full", "summary", "stub", "omit"),
        costs={"full": 80, "summary": 10, "stub": 6, "omit": 0},
    )

    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-3",
        cards=(card,),
        budget=AssemblyBudget(context_window=20),
    )

    assert plan.items[0].depth == "stub"
    assert plan.decision_trace[0]["attempted_depths"] == ["full", "stub"]
    assert all(row["depth"] != "summary" for row in plan.decision_trace[0]["blocked_depths"])


def test_candidate_set_to_assembly_plan_preserves_trace_metadata() -> None:
    card = _card(
        "source_span:event-1:path",
        "source_span",
        score=0.82,
        rank=1,
        full_text_ref="source:turn:/messages/0",
        depths=("full", "preview", "stub", "omit"),
        costs={"full": 64, "preview": 16, "stub": 8, "omit": 0},
    )
    candidate_set = CandidateSet(
        request_id="req-4",
        query_text_hash="hash-query",
        query_embedding_model="test:embed",
        retrieved_events=(
            RetrievedMemoryEvent(
                event_id="event-1",
                rank=1,
                event_score=0.82,
                score_boundary=0.7,
                score_summary=0.9,
            ),
        ),
        candidate_cards=(card.as_dict(),),
        metadata={"source": "es_mem_coarse_to_fine", "card_projection": "memory_event_assets_v1"},
    )

    plan = GreedyAssemblyPlanner().plan_candidate_set(
        candidate_set,
        budget=AssemblyBudget(context_window=50),
    )

    assert plan.plan_id == "assembly:req-4"
    assert plan.items[0].depth == "preview"
    assert plan.items[0].placement == "appendix"
    assert plan.materialization_policy["candidate_set"] == {
        "query_text_hash": "hash-query",
        "query_embedding_model": "test:embed",
        "retrieved_event_count": 1,
        "retrieved_turn_count": 0,
        "candidate_card_count": 1,
        "source": "es_mem_coarse_to_fine",
        "card_projection": "memory_event_assets_v1",
    }
    assert plan.materialization_policy["validation"] == "deferred_to_phase_7"


def test_no_depth_fits_omits_card() -> None:
    card = _card(
        "fact:too-large",
        "fact",
        score=0.9,
        rank=1,
        depths=("full", "stub", "omit"),
        costs={"full": 30, "stub": 8, "omit": 0},
    )

    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-5",
        cards=(card,),
        budget=AssemblyBudget(context_window=0),
    )

    assert plan.items[0].depth == "omit"
    assert plan.items[0].placement == "omit"
    assert plan.items[0].token_cost == 0
    assert plan.decision_trace[0]["decision"] == "omitted"


def test_projected_card_dicts_round_trip_for_planner_input() -> None:
    card = _card(
        "atom:a",
        "atom",
        score=0.7,
        rank=1,
        depths=("full", "summary", "preview", "metadata", "stub", "omit"),
        costs={"full": 50, "summary": 20, "preview": 10, "metadata": 5, "stub": 3, "omit": 0},
        backing_atom_ids=("atom:a",),
    )

    restored = projected_cards_from_dicts((card.as_dict(),))

    assert restored == (card,)


def test_phase_zero_card_kinds_round_trip_and_plan() -> None:
    turn = _card(
        "turn:event-1:turn-1",
        "turn",
        score=0.9,
        rank=1,
        depths=("summary", "stub", "omit"),
        costs={"summary": 18, "stub": 4, "omit": 0},
    )
    tool = _card(
        "tool_evidence:event-1:turn-1:read",
        "tool_evidence",
        score=0.8,
        rank=2,
        depths=("summary", "full", "stub", "omit"),
        costs={"summary": 14, "full": 60, "stub": 4, "omit": 0},
    )

    restored = projected_cards_from_dicts((turn.as_dict(), tool.as_dict()))
    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-phase-0",
        cards=restored,
        budget=AssemblyBudget(context_window=40),
    )

    assert [card.card_kind for card in restored] == ["turn", "tool_evidence"]
    assert [(item.card_id, item.depth, item.placement) for item in plan.items] == [
        ("turn:event-1:turn-1", "summary", "manifest"),
        ("tool_evidence:event-1:turn-1:read", "summary", "manifest"),
    ]


def test_phase_four_sort_uses_card_score_before_parent_event_rank() -> None:
    high_rank_event = _card(
        "event:high-parent",
        "event",
        score=0.91,
        rank=1,
        costs={"full": 50, "summary": 20, "preview": 10, "stub": 4, "omit": 0},
    )
    lower_parent_turn = _card(
        "turn:lower-parent:important",
        "turn",
        score=0.97,
        rank=2,
        full_text_ref="turn:important",
        costs={"full": 50, "summary": 12, "preview": 8, "stub": 4, "omit": 0},
    )

    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-turn-score",
        cards=(high_rank_event, lower_parent_turn),
        budget=AssemblyBudget(context_window=28),
    )

    assert [(item.card_id, item.depth) for item in plan.items] == [
        ("turn:lower-parent:important", "summary"),
        ("event:high-parent", "omit"),
    ]


def test_phase_four_kind_order_is_explicit_for_equal_scores() -> None:
    cards = (
        _card("event:orientation", "event", score=0.8, rank=1),
        _card("source_span:event:path", "source_span", score=0.8, rank=1),
        _card("tool_evidence:event:turn:read", "tool_evidence", score=0.8, rank=1),
        _card("fact:event:decision", "fact", score=0.8, rank=1),
        _card("turn:event:turn", "turn", score=0.8, rank=1),
    )

    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-kind-order",
        cards=cards,
        budget=AssemblyBudget(context_window=500),
    )

    assert [item.card_id for item in plan.items] == [
        "turn:event:turn",
        "fact:event:decision",
        "tool_evidence:event:turn:read",
        "source_span:event:path",
        "event:orientation",
    ]


def test_protected_recent_turn_cards_are_omitted_without_spending_budget() -> None:
    protected = _card(
        "turn:event:recent",
        "turn",
        score=0.99,
        rank=1,
        backing_turn_ids=("turn-recent",),
        costs={"full": 90, "summary": 30, "preview": 10, "stub": 4, "omit": 0},
    )
    next_best = _card(
        "turn:event:older",
        "turn",
        score=0.80,
        rank=2,
        backing_turn_ids=("turn-older",),
        costs={"full": 40, "summary": 12, "preview": 6, "stub": 4, "omit": 0},
    )

    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-protected",
        cards=(protected, next_best),
        budget=AssemblyBudget(context_window=50),
        protected_turn_ids=("turn-recent",),
    )

    assert [(item.card_id, item.depth, item.token_cost) for item in plan.items] == [
        ("turn:event:recent", "omit", 0),
        ("turn:event:older", "full", 40),
    ]
    assert plan.decision_trace[0]["decision"] == "omitted_protected_recent_full_turns"
    assert plan.decision_trace[0]["protected_turn_overlap"] == ["turn-recent"]
    assert plan.decision_trace[1]["remaining_before"] == 50
    assert plan.materialization_policy["protected_turn_ids"] == ["turn-recent"]


def test_path_b_parent_event_summary_is_implicit_and_not_ranked_alone() -> None:
    parent = _card(
        "event:event-1",
        "event",
        score=0.20,
        rank=1,
        depths=("summary", "omit"),
        costs={"summary": 10, "omit": 0},
        provenance={"projection": "event_parent", "role": "parent_context"},
    )
    child = _card(
        "turn:event-1:turn-1",
        "turn",
        score=0.90,
        rank=1,
        full_text_ref="turn:turn-1",
        costs={"full": 30, "summary": 12, "preview": 6, "stub": 4, "omit": 0},
    )
    unrelated_parent = _card(
        "event:event-2",
        "event",
        score=0.99,
        rank=2,
        depths=("summary", "omit"),
        costs={"summary": 10, "omit": 0},
        provenance={"projection": "event_parent", "role": "parent_context"},
    )

    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-parent",
        cards=(unrelated_parent, parent, child),
        budget=AssemblyBudget(context_window=40),
    )

    assert [(item.card_id, item.depth, item.token_cost) for item in plan.items] == [
        ("event:event-1", "summary", 10),
        ("turn:event-1:turn-1", "full", 30),
    ]
    assert plan.items[0].reason == "implicit parent summary for selected child"
    assert all(item.card_id != "event:event-2" for item in plan.items)


def test_path_b_child_omits_when_parent_summary_cannot_fit() -> None:
    parent = _card(
        "event:event-1",
        "event",
        score=0.20,
        rank=1,
        depths=("summary", "omit"),
        costs={"summary": 20, "omit": 0},
        provenance={"projection": "event_parent", "role": "parent_context"},
    )
    child = _card(
        "fact:event-1:decision",
        "fact",
        score=0.90,
        rank=1,
        depths=("full", "stub", "omit"),
        costs={"full": 15, "stub": 4, "omit": 0},
    )

    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-parent-budget",
        cards=(parent, child),
        budget=AssemblyBudget(context_window=10),
    )

    assert [(item.card_id, item.depth) for item in plan.items] == [
        ("fact:event-1:decision", "omit"),
    ]
    assert plan.decision_trace[0]["decision"] == "omitted_parent_summary_required"


def test_recipe_compat_adapter_uses_backing_atoms_and_reports_skips() -> None:
    card = _card(
        "source_span:event-1:file",
        "source_span",
        score=0.9,
        rank=1,
        full_text_ref="source:file",
        depths=("full", "preview", "stub", "omit"),
        costs={"full": 40, "preview": 12, "stub": 4, "omit": 0},
        backing_atom_ids=("atom:a", "atom:b"),
    )
    no_atom_card = _card(
        "event:no-atoms",
        "event",
        score=0.8,
        rank=2,
        full_text_ref="raw:event",
        backing_atom_ids=(),
    )
    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-6",
        cards=(card, no_atom_card),
        budget=AssemblyBudget(context_window=80, reserved_provider_tokens=10),
    )

    result = assembly_plan_to_recipe_plan(
        plan,
        {card.card_id: card, no_atom_card.card_id: no_atom_card},
        base_request_id="req-base",
        session_id="sess",
        conversation_id="conv",
    )

    assert len(result.plan.items) == 1
    recipe_item = result.plan.items[0]
    assert recipe_item.resolved_atom_ids == (AtomId("atom:a"), AtomId("atom:b"))
    assert recipe_item.depth == Depth.FULL
    assert recipe_item.fallback_depth == Depth.PREVIEW
    assert result.plan.recipe_compat is not None
    assert result.plan.recipe_compat.block_levels == {
        AtomId("atom:a"): Level.L3_FULL,
        AtomId("atom:b"): Level.L3_FULL,
    }
    assert result.plan.budget.target_tokens == 70
    assert result.skipped_items == (
        {
            "card_id": "event:no-atoms",
            "reason": "no_backing_atom_ids",
            "depth": "summary",
        },
    )


def _card(
    card_id: str,
    kind: CardKind,
    *,
    score: float,
    rank: int,
    full_text_ref: str | None = "raw:event",
    depths: tuple[CardDepth, ...] = ("full", "summary", "preview", "stub", "omit"),
    costs: dict[str, int] | None = None,
    backing_atom_ids: tuple[str, ...] = (),
    backing_turn_ids: tuple[str, ...] = (),
    provenance: dict[str, object] | None = None,
) -> ProjectedCard:
    return ProjectedCard(
        card_id=card_id,
        card_kind=kind,
        origin_event_id=f"event-{rank}",
        title=card_id,
        preview_text=f"preview for {card_id}",
        full_text_ref=full_text_ref,
        source_refs=(f"source:{card_id}",),
        backing_turn_ids=backing_turn_ids,
        backing_atom_ids=backing_atom_ids,
        available_depths=depths,
        token_cost_by_depth=costs
        or {"full": 40, "summary": 12, "preview": 6, "stub": 4, "omit": 0},
        retrieval_score=score,
        score_breakdown={"retrieval_rank": rank},
        provenance=provenance or {},
    )
