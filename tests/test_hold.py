"""Tests for ctxpress/proxy/hold.py — latch, coordinator, pending snapshot."""

from __future__ import annotations

import asyncio

import pytest

from ctxpress.blocks.model import Atom, AtomKind, CompactGroup, RawRequestRef
from ctxpress.proxy.hold import HoldCoordinator, HoldNextLatch, HoldTarget, PendingReview
from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata


def _recipe(request_id: str = "req1") -> Recipe:
    return Recipe(
        recipe_id=f"recipe:auto:{request_id}:abc123",
        request_id=request_id,
        conversation_id=None,
        session_id="sess1",
        base_request_id=request_id,
        block_levels={AtomId("a1"): Level.L3_FULL},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=0.0,
            finalized_at=None,
            estimated_tokens_in=100,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )


class TestHoldTarget:
    def test_global_default(self):
        t = HoldTarget()
        assert t.scope == "global"

    def test_global_factory(self):
        t = HoldTarget.global_()
        assert t.scope == "global"


class TestHoldNextLatch:
    def test_initial_status_disarmed(self):
        latch = HoldNextLatch()
        assert latch.status == "disarmed"
        assert latch.target is None

    def test_arm_consume_one_shot(self):
        latch = HoldNextLatch()
        latch.arm()
        assert latch.status == "armed"
        result = latch.consume()
        assert result is not None
        assert result.scope == "global"
        assert latch.status == "disarmed"
        assert latch.consume() is None

    def test_consume_without_arm_returns_none(self):
        latch = HoldNextLatch()
        assert latch.consume() is None

    def test_arm_twice_resets(self):
        latch = HoldNextLatch()
        latch.arm()
        latch.arm()
        assert latch.consume() is not None
        assert latch.consume() is None

    def test_disarm_idempotent(self):
        latch = HoldNextLatch()
        latch.disarm()
        latch.disarm()
        assert latch.status == "disarmed"

    def test_arm_disarm_consume_none(self):
        latch = HoldNextLatch()
        latch.arm()
        latch.disarm()
        assert latch.consume() is None

    def test_target_property_reflects_armed(self):
        latch = HoldNextLatch()
        assert latch.target is None
        latch.arm()
        assert latch.target is not None
        assert latch.target.scope == "global"
        latch.consume()
        assert latch.target is None


class TestHoldCoordinator:
    @pytest.fixture
    def coordinator(self) -> HoldCoordinator:
        return HoldCoordinator()

    @pytest.mark.asyncio
    async def test_hold_release(self, coordinator: HoldCoordinator):
        proposed = _recipe("r1")
        user_recipe = _recipe("r1")

        async def releaser():
            await asyncio.sleep(0.01)
            coordinator.release("r1", user_recipe)

        task = asyncio.create_task(releaser())
        result = await coordinator.hold("r1", "sess1", None, proposed, timeout_s=1.0)
        await task
        assert result is user_recipe

    @pytest.mark.asyncio
    async def test_hold_timeout(self, coordinator: HoldCoordinator):
        proposed = _recipe("r2")
        result = await coordinator.hold("r2", "sess1", None, proposed, timeout_s=0.05)
        assert result is proposed

    @pytest.mark.asyncio
    async def test_hold_cancel(self, coordinator: HoldCoordinator):
        proposed = _recipe("r3")

        async def canceller():
            await asyncio.sleep(0.01)
            coordinator.cancel("r3", proposed)

        task = asyncio.create_task(canceller())
        result = await coordinator.hold("r3", "sess1", None, proposed, timeout_s=1.0)
        await task
        assert result is proposed

    @pytest.mark.asyncio
    async def test_duplicate_request_id(self, coordinator: HoldCoordinator):
        proposed = _recipe("r4")
        hold1 = asyncio.create_task(coordinator.hold("r4", "sess1", None, proposed, timeout_s=1.0))
        await asyncio.sleep(0.01)
        with pytest.raises(ValueError, match="duplicate"):
            await coordinator.hold("r4", "sess1", None, proposed, timeout_s=0.01)
        coordinator.cancel("r4", proposed)
        await hold1

    @pytest.mark.asyncio
    async def test_release_nonexistent(self, coordinator: HoldCoordinator):
        assert coordinator.release("nonexistent", _recipe()) is False

    @pytest.mark.asyncio
    async def test_release_wrong_request_id(self, coordinator: HoldCoordinator):
        proposed = _recipe("r_mismatch")
        wrong_recipe = _recipe("r_other")

        hold_task = asyncio.create_task(
            coordinator.hold("r_mismatch", "sess1", None, proposed, timeout_s=1.0)
        )
        await asyncio.sleep(0.01)

        assert coordinator.release("r_mismatch", wrong_recipe) is False

        correct_recipe = _recipe("r_mismatch")
        assert coordinator.release("r_mismatch", correct_recipe) is True
        result = await hold_task
        assert result is correct_recipe

    @pytest.mark.asyncio
    async def test_snapshot_empty(self, coordinator: HoldCoordinator):
        assert coordinator.snapshot() == []

    @pytest.mark.asyncio
    async def test_snapshot_pending(self, coordinator: HoldCoordinator):
        proposed = _recipe("r5")
        hold_task = asyncio.create_task(
            coordinator.hold("r5", "sess1", "conv:abc", proposed, timeout_s=1.0)
        )
        await asyncio.sleep(0.01)
        entries = coordinator.snapshot()
        assert len(entries) == 1
        assert entries[0].request_id == "r5"
        assert entries[0].session_id == "sess1"
        assert entries[0].conversation_id == "conv:abc"
        assert entries[0].proposed_recipe_id == proposed.recipe_id
        coordinator.cancel("r5", proposed)
        await hold_task

    @pytest.mark.asyncio
    async def test_snapshot_cleared_after_release(self, coordinator: HoldCoordinator):
        proposed = _recipe("r6")
        user_recipe = _recipe("r6")

        async def releaser():
            await asyncio.sleep(0.01)
            coordinator.release("r6", user_recipe)

        task = asyncio.create_task(releaser())
        await coordinator.hold("r6", "sess1", None, proposed, timeout_s=1.0)
        await task
        assert coordinator.snapshot() == []

    @pytest.mark.asyncio
    async def test_snapshot_cleared_after_timeout(self, coordinator: HoldCoordinator):
        proposed = _recipe("r7")
        await coordinator.hold("r7", "sess1", None, proposed, timeout_s=0.01)
        assert coordinator.snapshot() == []

    @pytest.mark.asyncio
    async def test_snapshot_cleared_after_cancel(self, coordinator: HoldCoordinator):
        proposed = _recipe("r8")

        async def canceller():
            await asyncio.sleep(0.01)
            coordinator.cancel("r8", proposed)

        task = asyncio.create_task(canceller())
        await coordinator.hold("r8", "sess1", None, proposed, timeout_s=1.0)
        await task
        assert coordinator.snapshot() == []

    @pytest.mark.asyncio
    async def test_snapshot_with_elapsed(self, coordinator: HoldCoordinator):
        proposed = _recipe("r9")
        hold_task = asyncio.create_task(
            coordinator.hold("r9", "sess1", None, proposed, timeout_s=1.0)
        )
        await asyncio.sleep(0.05)
        result = coordinator.snapshot_with_elapsed()
        assert len(result) == 1
        assert result[0]["request_id"] == "r9"
        assert result[0]["elapsed_seconds"] >= 0.04
        coordinator.cancel("r9", proposed)
        await hold_task

    @pytest.mark.asyncio
    async def test_snapshot_preserves_held_at_monotonic(self, coordinator: HoldCoordinator):
        proposed = _recipe("r_mon")
        hold_task = asyncio.create_task(
            coordinator.hold("r_mon", "sess1", None, proposed, timeout_s=1.0)
        )
        await asyncio.sleep(0.01)
        snap1 = coordinator.snapshot()
        assert len(snap1) == 1
        original_monotonic = snap1[0].held_at_monotonic

        await asyncio.sleep(0.05)
        snap2 = coordinator.snapshot()
        assert snap2[0].held_at_monotonic == original_monotonic

        coordinator.cancel("r_mon", proposed)
        await hold_task

    @pytest.mark.asyncio
    async def test_cleanup(self, coordinator: HoldCoordinator):
        p1 = _recipe("c1")
        p2 = _recipe("c2")
        t1 = asyncio.create_task(coordinator.hold("c1", "s1", None, p1, timeout_s=10.0))
        t2 = asyncio.create_task(coordinator.hold("c2", "s1", None, p2, timeout_s=10.0))
        await asyncio.sleep(0.01)
        assert len(coordinator.snapshot()) == 2
        await coordinator.cleanup()
        with pytest.raises(asyncio.CancelledError):
            await t1
        with pytest.raises(asyncio.CancelledError):
            await t2
        assert coordinator.snapshot() == []


def _make_atom(atom_id: str, protected: bool = False) -> Atom:
    return Atom(
        atom_id=AtomId(atom_id),
        content_hash="ch_" + atom_id,
        request_id="r_review",
        conversation_id=None,
        session_id="sess1",
        position=0,
        raw_ref=RawRequestRef(request_id="r_review", json_paths=("/messages/0",)),
        json_paths=("/messages/0",),
        kind=AtomKind.ASSISTANT_MSG,
        tokens=100,
        summary_l1="test atom",
        protected=protected,
    )


def _review(
    request_id: str = "r_review",
    session_id: str = "sess1",
    conversation_id: str | None = None,
) -> PendingReview:
    proposed = Recipe(
        recipe_id=f"recipe:auto:{request_id}:abc123",
        request_id=request_id,
        conversation_id=conversation_id,
        session_id=session_id,
        base_request_id=request_id,
        block_levels={AtomId("a1"): Level.L3_FULL},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=0.0,
            finalized_at=None,
            estimated_tokens_in=100,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )
    return PendingReview(
        request_id=request_id,
        session_id=session_id,
        conversation_id=conversation_id,
        format="anthropic",
        model="claude-3-opus",
        proposed_recipe=proposed,
        atoms=[_make_atom("a1")],
        compact_groups=[
            CompactGroup(
                group_id="cg:test",
                kind=AtomKind.ASSISTANT_MSG,
                position=0,
                atom_ids=(AtomId("a1"),),
                tokens=100,
                summary_l1="test group",
                protected=False,
            )
        ],
        preview={
            "total_original_tokens": 100,
            "total_rewritten_tokens": 50,
            "estimated_tokens_saved": 50,
            "per_atom_diff": [],
        },
    )


class TestPendingReview:
    @pytest.mark.asyncio
    async def test_hold_with_review_stored(self):
        coordinator = HoldCoordinator()
        proposed = _recipe("r_review")
        review = _review("r_review")
        hold_task = asyncio.create_task(
            coordinator.hold("r_review", "sess1", None, proposed, timeout_s=1.0, review=review)
        )
        await asyncio.sleep(0.01)
        assert coordinator.get_review("r_review") is review
        coordinator.cancel("r_review", proposed)
        await hold_task

    @pytest.mark.asyncio
    async def test_review_cleared_on_release(self):
        coordinator = HoldCoordinator()
        proposed = _recipe("r_review")
        review = _review("r_review")
        user_recipe = _recipe("r_review")

        async def releaser():
            await asyncio.sleep(0.01)
            coordinator.release("r_review", user_recipe)

        task = asyncio.create_task(releaser())
        await coordinator.hold("r_review", "sess1", None, proposed, timeout_s=1.0, review=review)
        await task
        assert coordinator.get_review("r_review") is None

    @pytest.mark.asyncio
    async def test_review_cleared_on_timeout(self):
        coordinator = HoldCoordinator()
        proposed = _recipe("r_review")
        review = _review("r_review")
        await coordinator.hold("r_review", "sess1", None, proposed, timeout_s=0.01, review=review)
        assert coordinator.get_review("r_review") is None

    @pytest.mark.asyncio
    async def test_review_cleared_on_cancel(self):
        coordinator = HoldCoordinator()
        proposed = _recipe("r_review")
        review = _review("r_review")

        async def canceller():
            await asyncio.sleep(0.01)
            coordinator.cancel("r_review", proposed)

        task = asyncio.create_task(canceller())
        await coordinator.hold("r_review", "sess1", None, proposed, timeout_s=1.0, review=review)
        await task
        assert coordinator.get_review("r_review") is None

    @pytest.mark.asyncio
    async def test_hold_with_review_mismatch_rejected(self):
        coordinator = HoldCoordinator()
        proposed = _recipe("r_correct")
        review = _review("r_wrong")
        with pytest.raises(ValueError, match="review.request_id mismatch"):
            await coordinator.hold(
                "r_correct", "sess1", None, proposed, timeout_s=0.01, review=review
            )

    @pytest.mark.asyncio
    async def test_hold_with_review_session_mismatch(self):
        coordinator = HoldCoordinator()
        proposed = _recipe("r_sm")
        review = _review("r_sm", session_id="wrong_sess")
        with pytest.raises(ValueError, match="review.session_id mismatch"):
            await coordinator.hold("r_sm", "sess1", None, proposed, timeout_s=0.01, review=review)

    @pytest.mark.asyncio
    async def test_hold_with_review_recipe_id_mismatch(self):
        coordinator = HoldCoordinator()
        proposed = _recipe("r_rm")
        other_recipe_data = _recipe("r_other")
        review = PendingReview(
            request_id="r_rm",
            session_id="sess1",
            conversation_id=None,
            format="anthropic",
            model="claude-3-opus",
            proposed_recipe=other_recipe_data,
        )
        with pytest.raises(ValueError, match="review.proposed_recipe.recipe_id mismatch"):
            await coordinator.hold("r_rm", "sess1", None, proposed, timeout_s=0.01, review=review)

    @pytest.mark.asyncio
    async def test_get_review_nonexistent(self):
        coordinator = HoldCoordinator()
        assert coordinator.get_review("nonexistent") is None

    @pytest.mark.asyncio
    async def test_hold_without_review(self):
        coordinator = HoldCoordinator()
        proposed = _recipe("r_noreview")
        hold_task = asyncio.create_task(
            coordinator.hold("r_noreview", "sess1", None, proposed, timeout_s=1.0)
        )
        await asyncio.sleep(0.01)
        assert coordinator.get_review("r_noreview") is None
        coordinator.cancel("r_noreview", proposed)
        await hold_task

    @pytest.mark.asyncio
    async def test_cleanup_clears_reviews(self):
        coordinator = HoldCoordinator()
        proposed = _recipe("r_cln")
        review = _review("r_cln")
        hold_task = asyncio.create_task(
            coordinator.hold("r_cln", "sess1", None, proposed, timeout_s=10.0, review=review)
        )
        await asyncio.sleep(0.01)
        assert coordinator.get_review("r_cln") is not None
        await coordinator.cleanup()
        with pytest.raises(asyncio.CancelledError):
            await hold_task
        assert coordinator.get_review("r_cln") is None
