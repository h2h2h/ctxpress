from __future__ import annotations

from ctxpress.assembly.models import (
    AssemblyBudget,
    AssemblyItem,
    AssemblyPlan,
    ProjectedCard,
)
from ctxpress.memory.models import MemoryEvent, TurnTopicSignal
from ctxpress.retrieval.models import (
    AnchorHit,
    CandidateSet,
    RetrievalTrace,
    RetrievedCanonicalTurn,
    RetrievedMemoryEvent,
)


def test_memory_models_are_json_ready_without_request_path_dependencies() -> None:
    signal = TurnTopicSignal(
        signal_id="signal-1",
        turn_id="turn-1",
        topic="ctxpress refactor",
        keywords=("memory", "retrieval"),
        topic_text="ctxpress refactor memory retrieval",
    )
    event = MemoryEvent(
        event_id="event-1",
        session_id="sess-1",
        conversation_id=None,
        event_index=0,
        start_turn_id="turn-1",
        end_turn_id="turn-2",
    )

    assert signal.as_dict()["keywords"] == ["memory", "retrieval"]
    assert event.as_dict()["status"] == "open"
    assert event.lifecycle_state == "active"


def test_retrieval_candidate_set_records_scores_without_depth_decisions() -> None:
    anchor = AnchorHit(
        boundary_anchor_id="anchor-1",
        from_event_id="event-0",
        to_event_id="event-1",
        score_boundary=0.82,
    )
    retrieved = RetrievedMemoryEvent(
        event_id="event-1",
        rank=1,
        event_score=0.74,
        score_boundary=0.82,
        score_summary=0.70,
        generating_anchor_ids=("anchor-1",),
        expansion_distance=1,
    )
    retrieved_turn = RetrievedCanonicalTurn(
        turn_id="turn-1",
        event_id="event-1",
        rank=1,
        turn_score=0.88,
        parent_event_score=0.74,
        semantic_score=0.9,
        lexical_score=0.4,
        evidence_score=0.0,
        score_breakdown={"normalized_rrf": 1.0},
    )
    trace = RetrievalTrace(
        query_text_hash="hash-query",
        query_embedding_model="test-embed",
        anchor_top_k=10,
        expansion_window=3,
        fusion_alpha=0.70,
        anchor_hits=(anchor,),
        event_scores=(retrieved,),
        turn_scores=(retrieved_turn,),
    )
    candidates = CandidateSet(
        request_id="req-1",
        query_text_hash="hash-query",
        query_embedding_model="test-embed",
        retrieved_events=(retrieved,),
        retrieved_turns=(retrieved_turn,),
        candidate_cards=({"card_id": "event:event-1", "retrieval_score": 0.74},),
        retrieval_trace=trace,
    )

    data = candidates.as_dict()
    assert data["retrieved_events"][0]["event_id"] == "event-1"
    assert data["retrieved_turns"][0]["turn_id"] == "turn-1"
    assert data["candidate_cards"][0]["card_id"] == "event:event-1"
    assert "depth" not in data["candidate_cards"][0]
    assert data["retrieval_trace"]["fusion_alpha"] == 0.70
    assert data["retrieval_trace"]["turn_scores"][0]["turn_score"] == 0.88


def test_assembly_models_keep_card_depth_and_budget_separate_from_retrieval() -> None:
    card = ProjectedCard(
        card_id="tool_cluster:read-auth",
        card_kind="tool_cluster",
        origin_event_id="event-1",
        title="Read auth tool evidence",
        preview_text="Read src/auth.py",
        available_depths=("full", "stub", "omit"),
        token_cost_by_depth={"full": 120, "stub": 8, "omit": 0},
        retrieval_score=0.91,
    )
    budget = AssemblyBudget(
        context_window=1000,
        reserved_provider_tokens=100,
        reserved_current_user_tokens=80,
        reserved_recent_context_tokens=120,
        safety_margin_tokens=50,
    )
    item = AssemblyItem(
        card_id=card.card_id,
        card_kind=card.card_kind,
        depth="full",
        placement="original",
        token_cost=120,
        reason="selected because retrieval_score rank=1 and full fits budget",
        source_refs=("src:auth",),
        origin_event_id=card.origin_event_id,
    )
    plan = AssemblyPlan(
        plan_id="assembly:req-1",
        request_id="req-1",
        items=(item,),
        budget=budget,
        decision_trace=({"card_id": card.card_id, "attempted_depth": "full"},),
    )

    assert card.as_dict()["available_depths"] == ["full", "stub", "omit"]
    assert budget.available_tokens == 650
    assert plan.as_dict()["items"][0]["depth"] == "full"
    assert plan.as_dict()["decision_trace"][0]["attempted_depth"] == "full"


def test_new_phase_zero_card_kinds_are_json_ready() -> None:
    turn_card = ProjectedCard(
        card_id="turn:event-1:turn-1",
        card_kind="turn",
        origin_event_id="event-1",
        title="Turn 1 summary",
        preview_text="Discussed memory retrieval.",
        available_depths=("summary", "stub", "omit"),
        token_cost_by_depth={"summary": 18, "stub": 4, "omit": 0},
        retrieval_score=0.88,
        provenance={"logical_kind": "turn_summary"},
    )
    tool_card = ProjectedCard(
        card_id="tool_evidence:event-1:turn-1:read",
        card_kind="tool_evidence",
        origin_event_id="event-1",
        title="read_file evidence",
        preview_text="read_file src/auth.py",
        available_depths=("summary", "full", "stub", "omit"),
        token_cost_by_depth={"summary": 12, "full": 48, "stub": 4, "omit": 0},
        retrieval_score=0.77,
    )

    assert turn_card.as_dict()["card_kind"] == "turn"
    assert turn_card.as_dict()["provenance"] == {"logical_kind": "turn_summary"}
    assert tool_card.as_dict()["card_kind"] == "tool_evidence"
    assert tool_card.as_dict()["available_depths"] == ["summary", "full", "stub", "omit"]
