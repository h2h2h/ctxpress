from __future__ import annotations

import json

import pytest

from ctxpress.assembly.greedy import GreedyAssemblyPlanner
from ctxpress.assembly.materializer import memory_manifest_sections
from ctxpress.assembly.models import AssemblyBudget, AssemblyItem, AssemblyPlan, ProjectedCard
from ctxpress.assembly.replacement import materialize_replacement_assembly_plan
from ctxpress.blocks.grouper import group_atoms
from ctxpress.hitl.manifest import render_manifest_text
from ctxpress.hitl.model import ManifestPlan
from ctxpress.memory.models import CanonicalTurn, EventSummary, MemoryEvent
from ctxpress.observe.tokens import EstimateCounter


class _BundleStore:
    def __init__(self) -> None:
        self.events: dict[str, MemoryEvent] = {}
        self.summaries: dict[str, EventSummary] = {}
        self.turns: dict[str, CanonicalTurn] = {}

    def get_memory_event(self, event_id: str):
        return self.events.get(event_id)

    def get_event_summary(self, summary_id: str):
        return self.summaries.get(summary_id)

    def get_canonical_turn(self, turn_id: str):
        return self.turns.get(turn_id)


def test_replacement_materializer_preserves_openai_mandatory_context() -> None:
    raw = {
        "model": "gpt-4o",
        "messages": [
            {"role": "system", "content": "System rules stay."},
            {"role": "developer", "content": "Developer rules stay."},
            {"role": "user", "content": "Old user message."},
            {"role": "assistant", "content": "legacy payload noise " * 500},
            {"role": "user", "content": "Current request needs remembered design."},
        ],
        "tools": [{"type": "function", "function": {"name": "lookup", "parameters": {}}}],
        "max_tokens": 32,
    }
    counter = EstimateCounter()
    atoms = group_atoms(raw, "openai-chat", "req-replacement", "sess", counter)
    cards = (_memory_card(),)
    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-replacement",
        cards=cards,
        budget=AssemblyBudget(context_window=2000),
    )

    result = materialize_replacement_assembly_plan(
        raw_payload=raw,
        provider_format="openai-chat",
        model="gpt-4o",
        atoms=atoms,
        plan=plan,
        cards=cards,
        counter=counter,
        store=object(),
    )

    payload = result.payload
    payload_text = json.dumps(payload, ensure_ascii=False)
    assert [message["role"] for message in payload["messages"]] == [
        "system",
        "developer",
        "user",
        "user",
    ]
    assert payload["messages"][0]["content"] == "System rules stay."
    assert payload["messages"][1]["content"] == "Developer rules stay."
    assert payload["tools"] == raw["tools"]
    assert "ctxpress_memory_context" in payload_text
    assert "Remembered design decision." in payload_text
    assert "Current request needs remembered design." in payload_text
    assert "legacy payload noise" not in payload_text
    assert result.materialized_payload.diff_summary["estimated_tokens_saved"] > 0
    assert result.materialized_payload.metadata["materialization_strategy"] == "replacement"
    assert result.materialized_payload.omitted_refs == ("/messages/2", "/messages/3")


def test_memory_manifest_sections_render_event_bundles_chronologically() -> None:
    store = _bundle_store()
    cards = (
        _bundle_card("turn:event-3:turn-3", "turn", "event-3", "Turn 3 card", "turn three", ("turn-3",)),
        _bundle_card("turn:event-1:turn-2", "turn", "event-1", "Turn 2 card", "turn two", ("turn-2",)),
        _bundle_card("turn:event-1:turn-1", "turn", "event-1", "Turn 1 card", "turn one", ("turn-1",)),
        _bundle_card("fact:event-1:addr", "fact", "event-1", "Address fact", "Address changed.", ("turn-2",)),
        _bundle_card(
            "tool_evidence:event-1:turn-1",
            "tool_evidence",
            "event-1",
            "Tool evidence",
            "lookup result",
            ("turn-1",),
        ),
        _bundle_card(
            "source_span:event-1:path",
            "source_span",
            "event-1",
            "Source path",
            "/messages/0",
            ("turn-1",),
        ),
    )
    plan = _bundle_plan(cards, depth_by_id={"source_span:event-1:path": "preview"})

    sections = memory_manifest_sections(
        plan,
        {card.card_id: card for card in cards},
        EstimateCounter(),
        store,
    )
    text = render_manifest_text(
        ManifestPlan(
            sections=tuple(sections),
            insertion="none",
            wrapper="ctxpress_memory_context",
        )
    )

    assert len(sections) == 1
    assert sections[0].title == "Relevant Memory Events"
    assert "Events below are ordered chronologically from oldest to newest" in text
    assert text.index("Events below are ordered chronologically") < text.index("Event 1: event-1")
    assert "Retrieved Facts" not in text
    assert "Retrieved Sources" not in text
    assert text.index("Event 1: event-1") < text.index("Event 3: event-3")
    assert text.index("Turn 1 card") < text.index("Turn 2 card")
    assert "Facts:" in text
    assert "Address changed." in text
    assert "Tool Evidence:" in text
    assert "lookup result" in text
    assert "/messages/0" not in text
    assert "source_span:event-1:path" not in sections[0].card_ids


def test_replacement_materializer_keeps_source_span_lineage_without_rendering() -> None:
    raw = {
        "model": "gpt-4o",
        "messages": [
            {"role": "system", "content": "System rules stay."},
            {"role": "user", "content": "legacy payload noise " * 300},
            {"role": "assistant", "content": "legacy response noise " * 300},
            {"role": "user", "content": "Current request."},
        ],
        "max_tokens": 32,
    }
    counter = EstimateCounter()
    atoms = group_atoms(raw, "openai-chat", "req-source-lineage", "sess", counter)
    store = _bundle_store()
    cards = (
        _bundle_card("turn:event-1:turn-1", "turn", "event-1", "Turn 1 card", "turn one", ("turn-1",)),
        _bundle_card(
            "source_span:event-1:path",
            "source_span",
            "event-1",
            "Source path",
            "/messages/0",
            ("turn-1",),
        ),
    )
    plan = _bundle_plan(cards, request_id="req-source-lineage", depth_by_id={"source_span:event-1:path": "preview"})

    result = materialize_replacement_assembly_plan(
        raw_payload=raw,
        provider_format="openai-chat",
        model="gpt-4o",
        atoms=atoms,
        plan=plan,
        cards=cards,
        counter=counter,
        store=store,
        allow_no_token_savings=True,
        max_token_growth=2000,
    )

    payload_text = json.dumps(result.payload, ensure_ascii=False)
    metadata = result.materialized_payload.metadata
    assert "Relevant Memory Events" in payload_text
    assert "/messages/0" not in payload_text
    assert "source_span:event-1:path" in metadata["selected_card_ids"]
    assert "source_span:event-1:path" in metadata["card_lineage"]


def test_memory_manifest_sections_use_event_cards_as_bundle_summary_only() -> None:
    store = _bundle_store()
    cards = (
        _bundle_card(
            "event:event-1",
            "event",
            "event-1",
            "Event card preview should not render separately",
            "Event card preview should not render separately",
            ("turn-1", "turn-2"),
        ),
        _bundle_card("turn:event-1:turn-1", "turn", "event-1", "Turn 1 card", "turn one", ("turn-1",)),
    )
    plan = _bundle_plan(cards)

    sections = memory_manifest_sections(
        plan,
        {card.card_id: card for card in cards},
        EstimateCounter(),
        store,
    )
    text = render_manifest_text(
        ManifestPlan(
            sections=tuple(sections),
            insertion="none",
            wrapper="ctxpress_memory_context",
        )
    )

    assert "Event one summary." in text
    assert "Event card preview should not render separately" not in text
    assert "Turn 1 card" in text
    assert "event:event-1" in sections[0].card_ids


def test_replacement_materializer_can_keep_recent_complete_turn() -> None:
    raw = {
        "model": "claude-sonnet-4",
        "system": "System rules stay.",
        "messages": [
            {"role": "user", "content": "Very old question."},
            {"role": "assistant", "content": "old transcript noise " * 500},
            {"role": "user", "content": "Keep this recent question."},
            {"role": "assistant", "content": "Keep this recent answer."},
            {"role": "user", "content": "Current request."},
        ],
        "max_tokens": 32,
    }
    counter = EstimateCounter()
    atoms = group_atoms(raw, "anthropic", "req-recent", "sess", counter)
    cards = (_memory_card(),)
    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-recent",
        cards=cards,
        budget=AssemblyBudget(context_window=2000),
    )

    result = materialize_replacement_assembly_plan(
        raw_payload=raw,
        provider_format="anthropic",
        model="claude-sonnet-4",
        atoms=atoms,
        plan=plan,
        cards=cards,
        counter=counter,
        store=object(),
        mandatory_policy={"recent_complete_turns": 1},
    )

    payload_text = json.dumps(result.payload, ensure_ascii=False)
    assert "Keep this recent question." in payload_text
    assert "Keep this recent answer." in payload_text
    assert "Current request." in payload_text
    assert "Remembered design decision." in payload_text
    assert "old transcript noise" not in payload_text
    assert result.materialized_payload.metadata["mandatory_message_indices"] == [2, 3, 4]


def test_replacement_materializer_allows_no_savings_when_policy_allows() -> None:
    raw = {
        "model": "gpt-4o",
        "messages": [
            {"role": "system", "content": "System."},
            {"role": "user", "content": "Current request."},
        ],
        "max_tokens": 32,
    }
    counter = EstimateCounter()
    atoms = group_atoms(raw, "openai-chat", "req-growth", "sess", counter)
    cards = (
        ProjectedCard(
            card_id="event:growth",
            card_kind="event",
            origin_event_id="event-growth",
            title="Large memory",
            preview_text="Large relevant memory. " * 100,
            available_depths=("summary", "omit"),
            token_cost_by_depth={"summary": 500, "omit": 0},
            retrieval_score=0.9,
            score_breakdown={"retrieval_rank": 1},
        ),
    )
    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-growth",
        cards=cards,
        budget=AssemblyBudget(context_window=2000),
    )

    with pytest.raises(ValueError, match="replacement_no_token_savings"):
        materialize_replacement_assembly_plan(
            raw_payload=raw,
            provider_format="openai-chat",
            model="gpt-4o",
            atoms=atoms,
            plan=plan,
            cards=cards,
            counter=counter,
            store=object(),
        )

    result = materialize_replacement_assembly_plan(
        raw_payload=raw,
        provider_format="openai-chat",
        model="gpt-4o",
        atoms=atoms,
        plan=plan,
        cards=cards,
        counter=counter,
        store=object(),
        allow_no_token_savings=True,
        max_token_growth=2000,
    )

    assert result.materialized_payload.diff_summary["estimated_tokens_saved"] <= 0
    assert result.materialized_payload.metadata["no_token_savings_allowed"] is True


def _memory_card() -> ProjectedCard:
    return ProjectedCard(
        card_id="event:design",
        card_kind="event",
        origin_event_id="event-design",
        title="Remembered design decision",
        preview_text="Remembered design decision.",
        available_depths=("summary", "omit"),
        token_cost_by_depth={"summary": 8, "omit": 0},
        retrieval_score=0.9,
        score_breakdown={"retrieval_rank": 1},
        source_refs=("source:memory:design",),
    )


def _bundle_store() -> _BundleStore:
    store = _BundleStore()
    store.turns.update(
        {
            "turn-1": CanonicalTurn(
                turn_id="turn-1",
                session_id="sess",
                conversation_id="conv",
                turn_index=1,
                timestamp=1.0,
                user_text="User one",
                assistant_text="Assistant one",
                tool_outline="lookup result",
                source_refs=("source:turn-1",),
            ),
            "turn-2": CanonicalTurn(
                turn_id="turn-2",
                session_id="sess",
                conversation_id="conv",
                turn_index=2,
                timestamp=2.0,
                user_text="User two",
                assistant_text="Assistant two",
                source_refs=("source:turn-2",),
            ),
            "turn-3": CanonicalTurn(
                turn_id="turn-3",
                session_id="sess",
                conversation_id="conv",
                turn_index=3,
                timestamp=3.0,
                user_text="User three",
                assistant_text="Assistant three",
                source_refs=("source:turn-3",),
            ),
        }
    )
    store.events.update(
        {
            "event-1": MemoryEvent(
                event_id="event-1",
                session_id="sess",
                conversation_id="conv",
                event_index=1,
                start_turn_id="turn-1",
                end_turn_id="turn-2",
                start_ts=1.0,
                end_ts=2.0,
                summary_id="summary-1",
            ),
            "event-3": MemoryEvent(
                event_id="event-3",
                session_id="sess",
                conversation_id="conv",
                event_index=3,
                start_turn_id="turn-3",
                end_turn_id="turn-3",
                start_ts=3.0,
                end_ts=3.0,
                summary_id="summary-3",
            ),
        }
    )
    store.summaries.update(
        {
            "summary-1": EventSummary(
                summary_id="summary-1",
                event_id="event-1",
                text="Event one summary.",
            ),
            "summary-3": EventSummary(
                summary_id="summary-3",
                event_id="event-3",
                text="Event three summary.",
            ),
        }
    )
    return store


def _bundle_card(
    card_id: str,
    kind: str,
    event_id: str,
    title: str,
    preview: str,
    backing_turn_ids: tuple[str, ...],
) -> ProjectedCard:
    return ProjectedCard(
        card_id=card_id,
        card_kind=kind,  # type: ignore[arg-type]
        origin_event_id=event_id,
        title=title,
        preview_text=preview,
        source_refs=(f"source:{card_id}",),
        backing_turn_ids=backing_turn_ids,
        available_depths=("full", "summary", "preview", "stub", "omit"),
        token_cost_by_depth={"full": 20, "summary": 10, "preview": 6, "stub": 4, "omit": 0},
        retrieval_score=0.9,
        score_breakdown={"retrieval_rank": 1},
    )


def _bundle_plan(
    cards: tuple[ProjectedCard, ...],
    *,
    request_id: str = "req-bundle",
    depth_by_id: dict[str, str] | None = None,
) -> AssemblyPlan:
    depth_by_id = depth_by_id or {}
    items = tuple(
        AssemblyItem(
            card_id=card.card_id,
            card_kind=card.card_kind,
            depth=depth_by_id.get(card.card_id, "full"),  # type: ignore[arg-type]
            placement="manifest",
            token_cost=card.token_cost_by_depth.get(depth_by_id.get(card.card_id, "full"), 1),
            reason="test-selected",
            source_refs=card.source_refs,
            origin_event_id=card.origin_event_id,
        )
        for card in cards
    )
    return AssemblyPlan(
        plan_id=f"assembly:{request_id}",
        request_id=request_id,
        items=items,
        budget=AssemblyBudget(context_window=2000),
    )
