from __future__ import annotations

from dataclasses import replace

from ctxpress.assembly.greedy import GreedyAssemblyPlanner
from ctxpress.assembly.hitl_adapter import (
    compile_memory_hitl_draft,
    context_cards_from_assembly_plan,
    logical_draft_from_assembly_plan,
    patch_assembly_plan_from_logical_draft,
)
from ctxpress.assembly.models import AssemblyBudget, ProjectedCard
from ctxpress.blocks.grouper import group_atoms
from ctxpress.hitl.model import DraftSelection
from ctxpress.memory.models import CanonicalTurn
from ctxpress.observe.tokens import EstimateCounter


def test_assembly_plan_to_hitl_draft_preserves_card_depths() -> None:
    cards = (_event_card(), _tool_card())
    plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-hitl-memory",
        cards=cards,
        budget=AssemblyBudget(context_window=100),
        mode="hitl",
    )

    draft = logical_draft_from_assembly_plan(plan, cards, target_window=12000)
    context_cards = context_cards_from_assembly_plan(plan, cards, draft=draft)

    assert [(item.card_id, item.depth) for item in plan.items] == [
        ("event:auth", "summary"),
        ("tool_cluster:auth", "full"),
    ]
    assert [(item.card_id, item.depth) for item in draft.selections] == [
        ("event:auth", "summary"),
        ("tool_cluster:auth", "full"),
    ]
    by_id = {card.card_id: card for card in context_cards.cards}
    assert by_id["event:auth"].kind == "segment"
    assert by_id["event:auth"].metadata["selected_depth"] == "summary"
    assert by_id["tool_cluster:auth"].metadata["available_depths"] == ["full", "stub", "omit"]


def test_hitl_depth_edit_patches_assembly_plan() -> None:
    cards = (_event_card(), _tool_card())
    base_plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-hitl-memory",
        cards=cards,
        budget=AssemblyBudget(context_window=100),
        mode="hitl",
    )
    draft = logical_draft_from_assembly_plan(base_plan, cards, target_window=12000)
    edited = replace(
        draft,
        selections=(
            DraftSelection(
                selection_id="sel:event:auth",
                card_id="event:auth",
                card_kind="segment",
                depth="stub",
            ),
        ),
    )

    patched = patch_assembly_plan_from_logical_draft(base_plan, cards, edited)

    assert [(item.card_id, item.depth, item.placement, item.token_cost) for item in patched.items] == [
        ("event:auth", "stub", "manifest", 8),
        ("tool_cluster:auth", "omit", "omit", 0),
    ]
    assert patched.mode == "hitl"
    assert patched.materialization_policy["hitl_patch"]["selected_card_ids"] == ["event:auth"]


def test_memory_hitl_compile_materializes_depth_from_draft() -> None:
    raw = {
        "model": "claude-sonnet-4",
        "system": "System rules.",
        "messages": [
            {"role": "user", "content": "Earlier context."},
            {"role": "assistant", "content": "Noted."},
            {"role": "user", "content": "Patch auth and add tests."},
        ],
        "max_tokens": 16,
    }
    counter = EstimateCounter()
    atoms = group_atoms(raw, "anthropic", "req-hitl-memory", "sess", counter)
    cards = (_event_card(),)
    base_plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-hitl-memory",
        cards=cards,
        budget=AssemblyBudget(context_window=100),
        mode="hitl",
    )
    draft = logical_draft_from_assembly_plan(base_plan, cards, target_window=12000)

    result = compile_memory_hitl_draft(
        raw_payload=raw,
        provider_format="anthropic",
        model="claude-sonnet-4",
        atoms=atoms,
        base_plan=base_plan,
        cards=cards,
        draft=draft,
        counter=counter,
        store=object(),
    )

    assert result.status == "ok"
    assert result.manifest_plan is not None
    assert result.manifest_plan.wrapper == "ctxpress_memory_context"
    assert result.card_results[0].physical_depth == "summary"
    assert "ctxpress_memory_context" in str(result.preview_payload)
    assert "Remembered auth design: tests are required." in str(result.preview_payload)


def test_tool_evidence_full_materializes_only_backing_turn_tools() -> None:
    raw = {
        "model": "claude-sonnet-4",
        "messages": [{"role": "user", "content": "Use the relevant tool evidence."}],
        "max_tokens": 16,
    }
    counter = EstimateCounter()
    atoms = group_atoms(raw, "anthropic", "req-tool-evidence", "sess", counter)
    cards = (
        ProjectedCard(
            card_id="tool_evidence:event-auth:turn-selected:read",
            card_kind="tool_evidence",
            origin_event_id="event-auth",
            title="Tool evidence",
            preview_text="selected tool preview",
            full_text_ref="turn:turn-selected:tools",
            backing_turn_ids=("turn-selected",),
            available_depths=("full", "stub", "omit"),
            token_cost_by_depth={"full": 20, "stub": 8, "omit": 0},
            retrieval_score=0.9,
            score_breakdown={"retrieval_rank": 1},
        ),
    )
    base_plan = GreedyAssemblyPlanner().plan_cards(
        request_id="req-tool-evidence",
        cards=cards,
        budget=AssemblyBudget(context_window=100),
        mode="hitl",
    )
    draft = logical_draft_from_assembly_plan(base_plan, cards, target_window=12000)

    result = compile_memory_hitl_draft(
        raw_payload=raw,
        provider_format="anthropic",
        model="claude-sonnet-4",
        atoms=atoms,
        base_plan=base_plan,
        cards=cards,
        draft=draft,
        counter=counter,
        store=_TurnStore(
            {
                "turn-selected": CanonicalTurn(
                    turn_id="turn-selected",
                    session_id="sess",
                    turn_index=1,
                    timestamp=1.0,
                    tool_outline="tool_use Read selected.py\ntool_result selected contents",
                ),
                "turn-other": CanonicalTurn(
                    turn_id="turn-other",
                    session_id="sess",
                    turn_index=2,
                    timestamp=2.0,
                    tool_outline="tool_use Read unrelated.py\ntool_result unrelated contents",
                ),
            }
        ),
    )

    payload_text = str(result.preview_payload)
    assert result.status == "ok"
    assert result.card_results[0].physical_depth == "full"
    assert "selected.py" in payload_text
    assert "unrelated.py" not in payload_text


def _event_card() -> ProjectedCard:
    return ProjectedCard(
        card_id="event:auth",
        card_kind="event",
        origin_event_id="event-auth",
        title="Auth design memory",
        preview_text="Remembered auth design: tests are required.",
        source_refs=("source:memory:auth",),
        available_depths=("summary", "stub", "omit"),
        token_cost_by_depth={"summary": 20, "stub": 8, "omit": 0},
        retrieval_score=0.91,
        score_breakdown={"retrieval_rank": 1},
    )


def _tool_card() -> ProjectedCard:
    return ProjectedCard(
        card_id="tool_cluster:auth",
        card_kind="tool_cluster",
        origin_event_id="event-auth",
        title="Tool evidence",
        preview_text="tool_use Read (src/auth.py)",
        full_text_ref="rawctx-auth",
        source_refs=("source:memory:tool",),
        backing_turn_ids=("turn-tool",),
        available_depths=("full", "stub", "omit"),
        token_cost_by_depth={"full": 30, "stub": 8, "omit": 0},
        retrieval_score=0.80,
        score_breakdown={"retrieval_rank": 2},
    )


class _TurnStore:
    def __init__(self, turns: dict[str, CanonicalTurn]) -> None:
        self.turns = turns

    def get_canonical_turn(self, turn_id: str):
        return self.turns.get(turn_id)
