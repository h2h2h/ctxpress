from __future__ import annotations

import json
from dataclasses import replace

from ctxpress.blocks.grouper import group_atoms
from ctxpress.blocks.model import Segment, SegmentId
from ctxpress.feedback.model import SemanticBlock
from ctxpress.hitl.cards import build_context_cards
from ctxpress.hitl.compiler import compile_logical_draft
from ctxpress.hitl.manifest import build_manifest_plan, materialize_manifest_payload
from ctxpress.hitl.model import DraftSelection, LogicalContextDraft, ManifestSection
from ctxpress.hitl.provider_graph import (
    ToolCluster,
    build_provider_graph,
    tool_clusters_from_atoms,
    validate_tool_cluster,
)
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.proxy.server import _apply_recipe_to_body
from ctxpress.recipe.model import Level, Recipe, RecipeMetadata


def _anthropic_context_body() -> dict:
    return {
        "model": "claude-sonnet-4",
        "system": [
            {
                "type": "text",
                "text": "System rules.",
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "messages": [
            {"role": "user", "content": "Old context about auth tests."},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "Read",
                        "input": {"path": "src/auth.py"},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu_1",
                        "content": "def login():\n    pass",
                    }
                ],
            },
            {"role": "assistant", "content": "I found the auth file."},
            {"role": "user", "content": "Patch auth and add tests."},
        ],
    }


def _atoms(body: dict):
    return group_atoms(body, "anthropic", "req_hitl", "sess_hitl", EstimateCounter())


def _segment(atoms) -> Segment:
    return Segment(
        segment_id=SegmentId("seg-auth"),
        session_id="sess_hitl",
        label="Auth implementation context",
        position=0,
        atom_ids=(atoms[1].atom_id, atoms[3].atom_id),
    )


def _cards(*, summaries: dict | None = None):
    body = _anthropic_context_body()
    atoms = _atoms(body)
    fact = SemanticBlock(
        block_id="fact-auth",
        block_type="fact",
        semantic_id="sem-auth",
        candidate_id=None,
        text="Auth changes must include regression tests.",
        trust_level="human_confirmed",
        strength="requirement",
        status="active",
        resolved_atom_ids=(str(atoms[1].atom_id),),
        source_refs=("source:req_hitl:/messages/0",),
        request_id="req_hitl",
        session_id="sess_hitl",
    )
    return (
        body,
        atoms,
        build_context_cards(
            request_id="req_hitl",
            session_id="sess_hitl",
            conversation_id=None,
            provider_format="anthropic",
            raw_body=body,
            atoms=atoms,
            compact_groups=[],
            segments=[_segment(atoms)],
            summaries=summaries or {},
            summary_statuses={},
            semantic_blocks=[fact],
            counter=EstimateCounter(),
        ),
    )


def test_logical_context_draft_defaults_cache_safe_and_applies_selection() -> None:
    draft = LogicalContextDraft.initial("req_hitl", target_window=12000)

    assert draft.mode == "cache_safe"
    assert draft.constraints.target_window == 12000

    selection = DraftSelection.from_dict(
        {
            "selection_id": "sel-1",
            "card_id": "segment:seg-auth",
            "card_kind": "segment",
            "representation": "summary",
        }
    )
    draft = draft.with_selection(selection)
    assert [item.card_id for item in draft.selections] == ["segment:seg-auth"]

    draft = draft.with_selection(
        DraftSelection.from_dict(
            {
                "selection_id": "sel-1-remove",
                "card_id": "segment:seg-auth",
                "card_kind": "segment",
                "action": "remove",
            }
        )
    )
    assert draft.selections == ()


def test_draft_selection_accepts_phase_zero_memory_card_kinds() -> None:
    turn = DraftSelection.from_dict(
        {
            "selection_id": "sel-turn",
            "card_id": "turn:event-1:turn-1",
            "card_kind": "turn",
            "representation": "summary",
        }
    )
    tool = DraftSelection.from_dict(
        {
            "selection_id": "sel-tool",
            "card_id": "tool_evidence:event-1:turn-1:read",
            "card_kind": "tool_evidence",
        }
    )

    assert turn.card_kind == "turn"
    assert tool.card_kind == "tool_evidence"


def test_context_cards_include_fact_segment_tool_source_and_fallback_status() -> None:
    body, atoms, cards = _cards()

    by_collection = {collection.collection_id: collection for collection in cards.collections}
    assert {collection.collection_id for collection in cards.collections} == {
        "facts",
        "summaries",
        "tools",
        "sources",
    }
    assert by_collection["facts"].count == 1
    assert by_collection["summaries"].issue_count == 1

    segment = cards.card_by_id()["segment:seg-auth"]
    assert segment.summary_status == "extractive_fallback"
    assert segment.metadata["warning"] == "extractive_fallback"
    assert segment.as_dict()["text_full"] == segment.text_full

    graph = build_provider_graph(body, "anthropic", atoms, "claude-sonnet-4")
    assert graph.preferred_manifest_slot().kind == "before_current_user"
    assert cards.tool_clusters


def test_phase0_context_card_builder_snapshot() -> None:
    _body, _atoms, cards = _cards()

    snapshot = {
        "collections": [
            {
                "collection_id": collection.collection_id,
                "kind": collection.kind,
                "count": collection.count,
                "issue_count": collection.issue_count,
            }
            for collection in cards.collections
        ],
        "card_kinds": sorted({card.kind for card in cards.cards}),
        "segment_options": cards.card_by_id()["segment:seg-auth"].representation_options,
        "tool_options": next(card.representation_options for card in cards.cards if card.kind == "tool_cluster"),
    }

    assert snapshot == {
        "collections": [
            {"collection_id": "facts", "kind": "facts", "count": 1, "issue_count": 0},
            {"collection_id": "summaries", "kind": "summaries", "count": 1, "issue_count": 1},
            {"collection_id": "tools", "kind": "tools", "count": 1, "issue_count": 0},
            {"collection_id": "sources", "kind": "sources", "count": 5, "issue_count": 0},
        ],
        "card_kinds": ["fact", "segment", "source_span", "tool_cluster"],
        "segment_options": ("summary", "full", "remove"),
        "tool_options": ("add", "remove"),
    }


def test_provider_graph_validates_complete_and_orphan_tool_clusters() -> None:
    body = _anthropic_context_body()
    atoms = _atoms(body)
    graph = build_provider_graph(body, "anthropic", atoms, "claude-sonnet-4")
    clusters = tool_clusters_from_atoms(body, "anthropic", atoms)

    assert len(clusters) == 1
    assert validate_tool_cluster(graph, clusters[0]) is None

    orphan_result = ToolCluster(
        cluster_id="tool_cluster:orphan",
        tool_name="Read",
        tool_use_atoms=("missing-use",),
        tool_result_atoms=clusters[0].tool_result_atoms,
        related_atom_ids=clusters[0].tool_result_atoms,
    )
    assert validate_tool_cluster(graph, orphan_result) == "tool_cluster_orphan_result"


def test_provider_graph_does_not_treat_tool_result_as_current_user_slot() -> None:
    body = _anthropic_context_body()
    body["messages"] = body["messages"][:-2]
    atoms = _atoms(body)

    graph = build_provider_graph(body, "anthropic", atoms, "claude-sonnet-4")

    assert graph.current_user_index is None
    assert graph.safe_insertion_slots == ()


def test_compile_logical_draft_materializes_manifest_with_lineage() -> None:
    body, atoms, cards = _cards(
        summaries={
            _atoms(_anthropic_context_body())[1].atom_id: "Auth history: tests are required.",
            _atoms(_anthropic_context_body())[3].atom_id: "Auth file was already inspected.",
        }
    )
    draft = LogicalContextDraft.initial("req_hitl", target_window=12000).with_selection(
        DraftSelection.from_dict(
            {
                "card_id": "segment:seg-auth",
                "card_kind": "segment",
                "representation": "summary",
            }
        )
    )

    result = compile_logical_draft(
        raw_payload=body,
        provider_format="anthropic",
        model="claude-sonnet-4",
        atoms=atoms,
        cards=cards,
        draft=draft,
        counter=EstimateCounter(),
    )

    assert result.status == "ok"
    assert result.manifest_plan is not None
    assert result.manifest_plan.insertion == "before_current_user"
    assert result.preview_payload is not None
    manifest_message = result.preview_payload["messages"][4]
    assert "ctxpress_selected_context" in manifest_message["content"][0]["text"]
    serialized = json.dumps(result.preview_payload, ensure_ascii=False)
    assert "Old context about auth tests." not in serialized
    assert "def login()" not in serialized
    assert "Auth history: tests are required." in serialized
    assert result.card_lineage["segment:seg-auth"]["atom_ids"]


def test_compile_warns_when_segment_uses_extractive_fallback() -> None:
    body, atoms, cards = _cards()
    draft = LogicalContextDraft.initial("req_hitl", target_window=12000).with_selection(
        DraftSelection.from_dict(
            {
                "card_id": "segment:seg-auth",
                "card_kind": "segment",
                "representation": "summary",
            }
        )
    )

    result = compile_logical_draft(
        raw_payload=body,
        provider_format="anthropic",
        model="claude-sonnet-4",
        atoms=atoms,
        cards=cards,
        draft=draft,
        counter=EstimateCounter(),
    )

    assert result.status == "warning"
    assert [hint.code for hint in result.hints] == ["extractive_fallback"]


def test_compile_reports_overflow_without_dropping_selected_cards() -> None:
    body, atoms, cards = _cards()
    draft = replace(
        LogicalContextDraft.initial("req_hitl", target_window=4100),
        selections=(
            DraftSelection.from_dict(
                {
                    "card_id": "segment:seg-auth",
                    "card_kind": "segment",
                    "representation": "full",
                }
            ),
        ),
    )

    result = compile_logical_draft(
        raw_payload=body,
        provider_format="anthropic",
        model="claude-sonnet-4",
        atoms=atoms,
        cards=cards,
        draft=draft,
        counter=EstimateCounter(),
    )

    assert result.status == "error"
    assert result.preview_payload is None
    assert result.card_results[0].card_id == "segment:seg-auth"
    assert "context_window_exceeded" in {hint.code for hint in result.hints}


def test_manifest_materializer_supports_prepend_current_user_fallback() -> None:
    body = _anthropic_context_body()
    atoms = _atoms(body)
    graph = build_provider_graph(body, "anthropic", atoms, "claude-sonnet-4")
    section = ManifestSection(
        section="facts",
        title="Facts",
        text="- Keep auth tests.",
        card_ids=("fact:auth",),
        source_refs=("source:req_hitl:/messages/0",),
        token_estimate=4,
    )
    plan = replace(build_manifest_plan([section], graph), insertion="prepend_current_user")

    payload, metadata = materialize_manifest_payload(
        body,
        "anthropic",
        plan,
        graph,
        EstimateCounter(),
        request_id="req_hitl",
        plan_id="draft:req_hitl",
    )

    assert len(payload["messages"]) == len(body["messages"])
    assert payload["messages"][4]["content"].startswith("<ctxpress_selected_context>")
    assert metadata["validation"]["status"] == "ok"


def test_compile_source_span_uses_full_text_not_preview_clip() -> None:
    long_text = "source-start " + ("x " * 260) + "source-tail-marker"
    body = {
        "model": "claude-sonnet-4",
        "messages": [
            {"role": "user", "content": long_text},
            {"role": "assistant", "content": "noted"},
            {"role": "user", "content": "Use that source."},
        ],
    }
    atoms = group_atoms(body, "anthropic", "req_source", "sess_hitl", EstimateCounter())
    cards = build_context_cards(
        request_id="req_source",
        session_id="sess_hitl",
        conversation_id=None,
        provider_format="anthropic",
        raw_body=body,
        atoms=atoms,
        compact_groups=[],
        segments=[],
        summaries={},
        summary_statuses={},
        semantic_blocks=[],
        counter=EstimateCounter(),
    )
    source_card = next(card for card in cards.cards if card.kind == "source_span")
    draft = LogicalContextDraft.initial("req_source", target_window=12000).with_selection(
        DraftSelection.from_dict({"card_id": source_card.card_id, "card_kind": "source_span"})
    )

    result = compile_logical_draft(
        raw_payload=body,
        provider_format="anthropic",
        model="claude-sonnet-4",
        atoms=atoms,
        cards=cards,
        draft=draft,
        counter=EstimateCounter(),
    )

    assert result.status == "ok"
    assert "source-tail-marker" in json.dumps(result.preview_payload, ensure_ascii=False)


def test_compile_errors_when_manifest_would_modify_cached_current_user() -> None:
    body = {
        "model": "claude-sonnet-4",
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "Current request with cache.",
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
            }
        ],
    }
    atoms = group_atoms(body, "anthropic", "req_cached", "sess_hitl", EstimateCounter())
    fact = SemanticBlock(
        block_id="fact-cached",
        block_type="fact",
        semantic_id="sem-cached",
        candidate_id=None,
        text="Use the cached-current fact.",
        trust_level="human_confirmed",
        strength="requirement",
        status="active",
        resolved_atom_ids=(),
        source_refs=(),
        request_id="req_cached",
        session_id="sess_hitl",
    )
    cards = build_context_cards(
        request_id="req_cached",
        session_id="sess_hitl",
        conversation_id=None,
        provider_format="anthropic",
        raw_body=body,
        atoms=atoms,
        compact_groups=[],
        segments=[],
        summaries={},
        summary_statuses={},
        semantic_blocks=[fact],
        counter=EstimateCounter(),
    )
    draft = LogicalContextDraft.initial("req_cached", target_window=12000).with_selection(
        DraftSelection.from_dict({"card_id": "fact:fact-cached", "card_kind": "fact"})
    )

    result = compile_logical_draft(
        raw_payload=body,
        provider_format="anthropic",
        model="claude-sonnet-4",
        atoms=atoms,
        cards=cards,
        draft=draft,
        counter=EstimateCounter(),
    )

    assert result.status == "error"
    assert result.preview_payload is None
    assert "no_safe_manifest_slot" in {hint.code for hint in result.hints}


def test_proxy_apply_recipe_uses_materialized_payload_directly() -> None:
    body = _anthropic_context_body()
    atoms = _atoms(body)
    compiled_payload = {
        "model": "claude-sonnet-4",
        "messages": [{"role": "user", "content": "<ctxpress_selected_context>"}],
    }
    recipe = Recipe(
        recipe_id="recipe:hitl_context:test",
        request_id="req_hitl",
        conversation_id=None,
        session_id="sess_hitl",
        base_request_id="req_hitl",
        block_levels={atom.atom_id: Level.L3_FULL for atom in atoms},
        metadata=RecipeMetadata(
            source="hitl_user",
            proposed_at=0.0,
            finalized_at=1.0,
            estimated_tokens_in=100,
            estimated_tokens_saved=0,
            apply_status="applied",
        ),
        materialized_payload=compiled_payload,
    )

    effective, _tokens, _saved, fallback = _apply_recipe_to_body(
        body,
        "anthropic",
        atoms,
        recipe,
        json.dumps(body).encode(),
        EstimateCounter(),
    )

    assert json.loads(effective.decode()) == compiled_payload
    assert fallback is False
