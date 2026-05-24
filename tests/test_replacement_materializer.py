from __future__ import annotations

import json

import pytest

from ctxpress.assembly.greedy import GreedyAssemblyPlanner
from ctxpress.assembly.models import AssemblyBudget, ProjectedCard
from ctxpress.assembly.replacement import materialize_replacement_assembly_plan
from ctxpress.blocks.grouper import group_atoms
from ctxpress.observe.tokens import EstimateCounter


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
        available_depths=("summary", "preview", "stub", "omit"),
        token_cost_by_depth={"summary": 8, "preview": 8, "stub": 4, "omit": 0},
        retrieval_score=0.9,
        score_breakdown={"retrieval_rank": 1},
        source_refs=("source:memory:design",),
    )
