"""Recipe model invariants: block_levels keys are AtomId, no segment references."""

from __future__ import annotations

import pytest

from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata, RecipeOp


def _aid(s: str) -> AtomId:
    return AtomId(s)


def _meta(**overrides) -> RecipeMetadata:
    defaults = dict(
        source="transparent",
        proposed_at=1.0,
        finalized_at=None,
        estimated_tokens_in=0,
        estimated_tokens_saved=0,
        apply_status="not_applied",
    )
    defaults.update(overrides)
    return RecipeMetadata(**defaults)


class TestLevel:
    def test_level_ordering(self) -> None:
        assert (
            Level.L0_METADATA < Level.L1_PREVIEW < Level.L2_SUMMARY < Level.L3_FULL < Level.L4_STUB
        )

    def test_level_values(self) -> None:
        assert Level.L0_METADATA == 0
        assert Level.L4_STUB == 4


class TestRecipeBasic:
    def test_minimal_recipe(self) -> None:
        r = Recipe(
            recipe_id="rc1",
            request_id="req1",
            conversation_id=None,
            session_id="s1",
            base_request_id="req1",
            block_levels={_aid("a1"): Level.L3_FULL},
            metadata=_meta(),
        )
        assert r.recipe_id == "rc1"
        assert len(r.block_levels) == 1
        assert r.pinned_atoms == set()
        assert r.operations == []
        assert r.metadata.source == "transparent"

    def test_recipe_with_metadata(self) -> None:
        meta = _meta(
            source="auto",
            finalized_at=2.0,
            estimated_tokens_in=5000,
            estimated_tokens_saved=2000,
            apply_status="applied",
        )
        r = Recipe(
            recipe_id="rc2",
            request_id="req2",
            conversation_id="conv1",
            session_id="s1",
            base_request_id="req2",
            block_levels={},
            metadata=meta,
        )
        assert r.metadata.source == "auto"
        assert r.metadata.estimated_tokens_saved == 2000

    def test_recipe_with_operations(self) -> None:
        op = RecipeOp(op="SET_LEVEL", atom_id=_aid("a1"), args={"level": "L4_STUB"})
        r = Recipe(
            recipe_id="rc3",
            request_id="req3",
            conversation_id=None,
            session_id="s1",
            base_request_id="req3",
            block_levels={},
            metadata=_meta(),
            operations=[op],
        )
        assert len(r.operations) == 1
        assert r.operations[0].atom_id == _aid("a1")


class TestRecipeInvariant:
    def test_block_levels_keys_are_atom_ids(self) -> None:
        levels = {_aid("atom_a"): Level.L3_FULL, _aid("atom_b"): Level.L4_STUB}
        r = Recipe(
            recipe_id="rc_inv",
            request_id="req_inv",
            conversation_id=None,
            session_id="s1",
            base_request_id="req_inv",
            block_levels=levels,
            metadata=_meta(),
        )
        for key in r.block_levels:
            assert isinstance(key, str)

    def test_pinned_atoms_are_atom_ids(self) -> None:
        pinned = {_aid("a1"), _aid("a2")}
        r = Recipe(
            recipe_id="rc_pin",
            request_id="req_pin",
            conversation_id=None,
            session_id="s1",
            base_request_id="req_pin",
            block_levels={},
            metadata=_meta(),
            pinned_atoms=pinned,
        )
        assert _aid("a1") in r.pinned_atoms

    def test_recipe_frozen(self) -> None:
        r = Recipe(
            recipe_id="rc_f",
            request_id="req_f",
            conversation_id=None,
            session_id="s1",
            base_request_id="req_f",
            block_levels={},
            metadata=_meta(),
        )
        with pytest.raises(AttributeError):
            r.recipe_id = "changed"  # type: ignore[misc]


class TestRecipeMetadataSources:
    def test_all_sources_accepted(self) -> None:
        for source in ("transparent", "auto", "hitl_user", "hitl_fallback", "dry_run"):
            meta = _meta(
                source=source,  # type: ignore[arg-type]
            )
            assert meta.source == source
