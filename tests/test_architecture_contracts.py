"""RFC0005 architecture contract model tests."""

from __future__ import annotations

import json

import pytest

from ctxpress.blocks.descriptors import (
    contract_blocks_from_atoms,
    descriptor_from_atom,
    unavailable_context_block,
)
from ctxpress.blocks.grouper import group_atoms
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.recipe.materializer import materialize_plan_payload, materialize_recipe_payload
from ctxpress.recipe.model import (
    AssemblyBudget,
    AssemblyItem,
    AssemblyPlan,
    AtomId,
    CachePolicy,
    Depth,
    Level,
    Recipe,
    RecipeMetadata,
    depth_to_level,
)


def _body() -> dict:
    return {
        "model": "claude-sonnet-4",
        "max_tokens": 1024,
        "system": "You are helpful.",
        "messages": [
            {"role": "user", "content": "older question"},
            {"role": "assistant", "content": "older answer " * 20},
            {"role": "user", "content": "current request"},
        ],
    }


def _atoms():
    counter = EstimateCounter()
    return group_atoms(_body(), "anthropic", "req_contract", "sess_contract", counter), counter


def test_source_refs_context_blocks_and_descriptors_are_explicit() -> None:
    atoms, _counter = _atoms()

    blocks, descriptors, refs, spans = contract_blocks_from_atoms(
        atoms,
        provider_format="anthropic",
        turn_id="req_contract",
    )

    assert blocks
    assert descriptors
    assert refs
    assert spans
    assert all(
        block.source_refs or block.raw_state == "raw_request_unavailable" for block in blocks
    )

    descriptor = descriptors[0]
    assert set(descriptor.token_cost_by_depth) == {
        "metadata",
        "preview",
        "summary",
        "full",
        "stub",
        "omit",
    }
    assert descriptor.summary_status == "summary_missing"
    assert descriptor.cache_risk == "cache_risk_unknown"
    assert "summary" not in descriptor.as_dict()["available_depths"]

    source_ref = refs[0].as_dict()
    assert source_ref["raw_state"] == "available"
    assert source_ref["source_kind"] == "raw_request"


def test_raw_unavailable_context_block_uses_frozen_state() -> None:
    block, ref = unavailable_context_block(
        "req_missing",
        provider_format="anthropic",
        turn_id="turn_missing",
    )

    assert block.raw_state == "raw_request_unavailable"
    assert block.source_refs == (ref.source_ref_id,)
    assert ref.as_dict()["raw_state"] == "raw_request_unavailable"


def test_descriptor_can_emit_summary_stale_alias() -> None:
    atoms, _counter = _atoms()
    descriptor = descriptor_from_atom(
        atoms[0],
        summary_text="old summary",
        summary_status="summary_stale",
    )

    assert descriptor.as_dict()["summary_status"] == "summary_stale"


def test_assembly_plan_recipe_compat_uses_atom_id_keys_only() -> None:
    plan = AssemblyPlan(
        plan_id="plan_req_contract",
        request_id="req_contract",
        base_request_id="req_contract",
        session_id="sess_contract",
        conversation_id=None,
        mode="balanced",
        status="draft",
        generated_by="auto",
        budget=AssemblyBudget(context_window=200_000, target_tokens=128_000),
        cache_policy=CachePolicy(strategy="cache_safe_until_hard_threshold"),
        items=(
            AssemblyItem(
                item_id="item_001",
                block_id="blk_episode",
                resolved_atom_ids=(AtomId("atom:a"), AtomId("atom:b")),
                source_refs=("src_a",),
                depth=Depth.SUMMARY,
                pinned=True,
                token_estimate=120,
                cache_risk="safe",
                rationale="fresh summary exists",
                fallback_depth=Depth.PREVIEW,
            ),
        ),
    )

    compat = plan.recipe_compat
    assert compat is not None
    assert set(compat.block_levels) == {AtomId("atom:a"), AtomId("atom:b")}
    assert set(compat.block_levels.values()) == {Level.L2_SUMMARY}
    assert compat.pinned_atoms == {AtomId("atom:a"), AtomId("atom:b")}

    recipe = plan.to_recipe(proposed_at=10.0)
    assert recipe.block_levels == compat.block_levels
    assert all(str(key).startswith("atom:") for key in recipe.block_levels)


def test_assembly_plan_recipe_compat_omits_native_depth_without_stub_mapping() -> None:
    plan = AssemblyPlan(
        plan_id="plan_req_contract_omit",
        request_id="req_contract",
        base_request_id="req_contract",
        session_id="sess_contract",
        conversation_id=None,
        items=(
            AssemblyItem(
                item_id="item_omit",
                block_id="atom:a",
                resolved_atom_ids=(AtomId("atom:a"),),
                depth=Depth.OMIT,
                placement="omit",
                token_estimate=120,
            ),
        ),
    )

    compat = plan.recipe_compat
    assert compat is not None
    assert AtomId("atom:a") not in compat.block_levels
    assert compat.omitted_atom_ids == (AtomId("atom:a"),)
    assert plan.to_recipe().block_levels == {}
    with pytest.raises(ValueError, match="omit has no legacy Recipe level"):
        depth_to_level(Depth.OMIT)


def test_materialized_payload_records_diff_and_zero_llm_calls() -> None:
    atoms, counter = _atoms()
    target = [atom for atom in atoms if not atom.protected][0]
    recipe = Recipe(
        recipe_id="recipe_materialize",
        request_id="req_contract",
        conversation_id=None,
        session_id="sess_contract",
        base_request_id="req_contract",
        block_levels={target.atom_id: Level.L1_PREVIEW},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=1.0,
            finalized_at=2.0,
            estimated_tokens_in=0,
            estimated_tokens_saved=0,
            apply_status="applied",
        ),
    )

    materialized = materialize_recipe_payload(
        _body(),
        "anthropic",
        atoms,
        recipe,
        counter,
    )

    data = materialized.as_dict()
    assert data["validation"]["status"] == "ok"
    assert data["fallback"]["state"] == "none"
    assert data["changed_paths"] == list(target.json_paths)
    assert data["changed_blocks"] == [str(target.atom_id)]
    assert data["omitted_refs"]
    assert data["metadata"]["llm_calls"] == 0


def test_materialized_payload_omits_message_without_stub() -> None:
    atoms, counter = _atoms()
    target = next(atom for atom in atoms if atom.json_paths == ("/messages/1",))
    plan = AssemblyPlan(
        plan_id="plan_omit_message",
        request_id="req_contract",
        base_request_id="req_contract",
        session_id="sess_contract",
        conversation_id=None,
        items=(
            AssemblyItem(
                item_id="item_omit_message",
                block_id=str(target.atom_id),
                resolved_atom_ids=(target.atom_id,),
                source_refs=(f"src:{target.atom_id}",),
                depth=Depth.OMIT,
                placement="omit",
                token_estimate=target.tokens,
                rationale="omit old assistant turn",
            ),
        ),
    )

    materialized = materialize_plan_payload(
        _body(),
        "anthropic",
        atoms,
        plan,
        counter,
    )

    assert materialized.validation["status"] == "ok"
    assert materialized.fallback["state"] == "none"
    assert len(materialized.payload["messages"]) == 2
    assert all("older answer" not in str(message) for message in materialized.payload["messages"])
    assert "[ctxpress stub" not in json.dumps(materialized.payload)
    assert materialized.changed_paths == target.json_paths
    assert materialized.changed_blocks == (str(target.atom_id),)
    assert materialized.omitted_refs
    assert (
        materialized.diff_summary["materialized_tokens"]
        < materialized.diff_summary["original_tokens"]
    )
    assert materialized.diff_summary["estimated_tokens_saved"] > 0
    assert materialized.metadata["llm_calls"] == 0


def test_materialized_payload_rejects_protected_omit() -> None:
    atoms, counter = _atoms()
    target = next(atom for atom in atoms if atom.protected)
    plan = AssemblyPlan(
        plan_id="plan_omit_protected",
        request_id="req_contract",
        base_request_id="req_contract",
        session_id="sess_contract",
        conversation_id=None,
        items=(
            AssemblyItem(
                item_id="item_omit_protected",
                block_id=str(target.atom_id),
                resolved_atom_ids=(target.atom_id,),
                depth=Depth.OMIT,
                placement="omit",
                token_estimate=target.tokens,
            ),
        ),
    )

    materialized = materialize_plan_payload(
        _body(),
        "anthropic",
        atoms,
        plan,
        counter,
    )

    assert materialized.payload == _body()
    assert materialized.validation["status"] == "fallback"
    assert materialized.fallback["state"] == "fallback_transparent"
    assert "protected_atom_omit" in materialized.validation["errors"][0]
    assert materialized.changed_paths == ()
    assert materialized.changed_blocks == ()
    assert materialized.diff_summary["estimated_tokens_saved"] == 0


def test_materialized_payload_missing_summary_falls_back_transparent() -> None:
    atoms, counter = _atoms()
    target = [atom for atom in atoms if not atom.protected][0]
    recipe = Recipe(
        recipe_id="recipe_missing_summary",
        request_id="req_contract",
        conversation_id=None,
        session_id="sess_contract",
        base_request_id="req_contract",
        block_levels={target.atom_id: Level.L2_SUMMARY},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=1.0,
            finalized_at=2.0,
            estimated_tokens_in=0,
            estimated_tokens_saved=0,
            apply_status="applied",
        ),
    )

    materialized = materialize_recipe_payload(
        _body(),
        "anthropic",
        atoms,
        recipe,
        counter,
    )

    assert materialized.payload == _body()
    assert materialized.validation["status"] == "fallback"
    assert materialized.fallback["state"] == "fallback_transparent"
    assert "missing_summary" in materialized.validation["errors"][0]
