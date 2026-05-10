"""Tests for ctxpress/recipe/propose.py — pure-function auto proposal."""

from __future__ import annotations

import pytest

from ctxpress.blocks.model import Atom, AtomKind, RawRequestRef
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.recipe.model import AtomId, Level
from ctxpress.recipe.propose import propose_recipe


def _atom(
    atom_id: str,
    tokens: int,
    position: int,
    *,
    protected: bool = False,
    kind: AtomKind = AtomKind.USER_MSG,
) -> Atom:
    return Atom(
        atom_id=AtomId(atom_id),
        content_hash=f"hash_{atom_id}",
        request_id="req1",
        conversation_id=None,
        session_id="sess1",
        position=position,
        raw_ref=RawRequestRef(request_id="req1"),
        json_paths=(f"/messages/{position}",),
        kind=kind,
        tokens=tokens,
        protected=protected,
    )


@pytest.fixture
def counter() -> EstimateCounter:
    return EstimateCounter()


class TestIdentityBelowThreshold:
    def test_all_l3_when_below_hard(self, counter):
        atoms = [_atom(f"a{i}", 100, i) for i in range(10)]
        levels = propose_recipe(atoms, context_window=100_000, counter=counter)
        assert all(v == Level.L3_FULL for v in levels.values())

    def test_all_l3_when_just_below_hard(self, counter):
        total = 1000
        atoms = [_atom(f"a{i}", 100, i) for i in range(10)]
        cw = int(total / 0.85) + 1
        levels = propose_recipe(atoms, context_window=cw, counter=counter)
        assert all(v == Level.L3_FULL for v in levels.values())

    def test_empty_atoms_returns_empty(self, counter):
        levels = propose_recipe([], context_window=200_000, counter=counter)
        assert levels == {}


class TestDowngradeOldestFirst:
    def test_oldest_eligible_gets_l4(self, counter):
        atoms = [
            _atom("a0", 5000, 0),
            _atom("a1", 5000, 1),
            _atom("a2", 5000, 2),
            _atom("a3", 5000, 3),
            _atom("a4", 5000, 4),
            _atom("a5", 5000, 5),
            _atom("a6", 5000, 6),
            _atom("a7", 5000, 7),
        ]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.90)
        levels = propose_recipe(atoms, context_window=cw, counter=counter)
        l4_ids = [aid for aid, lev in levels.items() if lev == Level.L4_STUB]
        assert len(l4_ids) >= 1
        assert AtomId("a0") in l4_ids

    def test_stops_before_downgrading_all(self, counter):
        atoms = [_atom(f"a{i}", 1000, i) for i in range(20)]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.90)
        levels = propose_recipe(atoms, context_window=cw, counter=counter)
        l3_count = sum(1 for v in levels.values() if v == Level.L3_FULL)
        assert l3_count > 0

    def test_skips_tiny_atom_downgrades_larger(self, counter):
        atoms = [
            _atom("tiny", 5, 0),
            _atom("big1", 10000, 1),
            _atom("big2", 10000, 2),
            _atom("a3", 5000, 3),
            _atom("a4", 5000, 4),
            _atom("a5", 5000, 5),
            _atom("a6", 5000, 6),
            _atom("a7", 5000, 7),
        ]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.90)
        levels = propose_recipe(
            atoms, context_window=cw, counter=counter, threshold_hard=0.80, threshold_soft=0.50
        )
        assert levels[AtomId("tiny")] == Level.L3_FULL
        assert levels[AtomId("big1")] == Level.L4_STUB


class TestProtectedAtoms:
    def test_protected_atoms_never_downgraded(self, counter):
        atoms = [
            _atom("sys", 1000, 0, protected=True, kind=AtomKind.SYSTEM_PROMPT),
            _atom("tools", 1000, 1, protected=True, kind=AtomKind.TOOLS_DEF),
            _atom("a2", 10000, 2),
            _atom("a3", 10000, 3),
            _atom("cur", 1000, 4, protected=True, kind=AtomKind.USER_MSG),
        ]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.50)
        levels = propose_recipe(atoms, context_window=cw, counter=counter)
        assert levels[AtomId("sys")] == Level.L3_FULL
        assert levels[AtomId("tools")] == Level.L3_FULL
        assert levels[AtomId("cur")] == Level.L3_FULL

    def test_recent_window_protected(self, counter):
        atoms = [_atom(f"a{i}", 5000, i) for i in range(12)]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.50)
        levels = propose_recipe(atoms, context_window=cw, counter=counter, protected_window=6)
        last_6 = [f"a{i}" for i in range(6, 12)]
        for aid_str in last_6:
            assert levels[AtomId(aid_str)] == Level.L3_FULL

    def test_recent_window_includes_protected(self, counter):
        atoms = [
            _atom("a0", 10000, 0),
            _atom("a1", 10000, 1),
            _atom("a2", 10000, 2),
            _atom("prot", 10000, 3, protected=True),
            _atom("a4", 10000, 4),
            _atom("a5", 10000, 5),
        ]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.50)
        levels = propose_recipe(atoms, context_window=cw, counter=counter, protected_window=6)
        assert levels[AtomId("prot")] == Level.L3_FULL
        assert levels[AtomId("a4")] == Level.L3_FULL
        assert levels[AtomId("a5")] == Level.L3_FULL

    def test_exactly_window_size_atoms_all_protected(self, counter):
        atoms = [_atom(f"a{i}", 5000, i) for i in range(6)]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.10)
        levels = propose_recipe(atoms, context_window=cw, counter=counter, protected_window=6)
        assert all(v == Level.L3_FULL for v in levels.values())

    def test_zero_protected_window_no_recent_protection(self, counter):
        atoms = [_atom(f"a{i}", 5000, i) for i in range(10)]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.90)
        levels = propose_recipe(
            atoms,
            context_window=cw,
            counter=counter,
            protected_window=0,
            threshold_hard=0.80,
            threshold_soft=0.50,
        )
        l4_count = sum(1 for v in levels.values() if v == Level.L4_STUB)
        assert l4_count > 0


class TestNoL2:
    def test_no_l2_in_output(self, counter):
        atoms = [_atom(f"a{i}", 5000, i) for i in range(10)]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.50)
        levels = propose_recipe(atoms, context_window=cw, counter=counter)
        for lev in levels.values():
            assert lev != Level.L2_SUMMARY


class TestL2OptIn:
    def test_cached_summary_uses_l2_when_opted_in(self, counter):
        atoms = [_atom(f"a{i}", 5000, i) for i in range(10)]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.90)

        levels = propose_recipe(
            atoms,
            context_window=cw,
            counter=counter,
            allow_l2_summary=True,
            l2_summaries={AtomId("a0"): "Cached summary for the oldest atom."},
        )

        assert levels[AtomId("a0")] == Level.L2_SUMMARY

    def test_missing_summary_keeps_phase2_l4_fallback(self, counter):
        atoms = [_atom(f"a{i}", 5000, i) for i in range(10)]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.90)

        levels = propose_recipe(
            atoms,
            context_window=cw,
            counter=counter,
            allow_l2_summary=True,
            l2_summaries={},
        )

        assert levels[AtomId("a0")] == Level.L4_STUB

    def test_cache_breaking_ineligible_atom_does_not_use_l2(self, counter):
        atoms = [_atom(f"a{i}", 5000, i) for i in range(10)]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.90)

        levels = propose_recipe(
            atoms,
            context_window=cw,
            counter=counter,
            eligible_atom_ids={AtomId("a1"), AtomId("a2")},
            allow_l2_summary=True,
            l2_summaries={AtomId("a0"): "Cached summary for a cache-breaking atom."},
        )

        assert levels[AtomId("a0")] == Level.L3_FULL
        assert levels[AtomId("a1")] == Level.L4_STUB


class TestDeterministic:
    def test_same_input_same_output(self, counter):
        atoms = [_atom(f"a{i}", 3000, i) for i in range(10)]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.90)
        r1 = propose_recipe(atoms, context_window=cw, counter=counter)
        r2 = propose_recipe(atoms, context_window=cw, counter=counter)
        assert r1 == r2


class TestEdgeCases:
    def test_single_eligible_atom(self, counter):
        atoms = [
            _atom("sys", 100, 0, protected=True),
            _atom("big", 50000, 1),
            _atom("cur", 100, 2, protected=True),
        ]
        cw = 20000
        levels = propose_recipe(atoms, context_window=cw, counter=counter, protected_window=1)
        assert levels[AtomId("big")] == Level.L4_STUB

    def test_all_protected_returns_identity(self, counter):
        atoms = [
            _atom("sys", 1000, 0, protected=True),
            _atom("cur", 1000, 1, protected=True),
        ]
        total = sum(a.tokens for a in atoms)
        cw = int(total / 0.10)
        levels = propose_recipe(atoms, context_window=cw, counter=counter)
        assert all(v == Level.L3_FULL for v in levels.values())

    def test_zero_context_window_returns_identity(self, counter):
        atoms = [_atom(f"a{i}", 1000, i) for i in range(5)]
        levels = propose_recipe(atoms, context_window=0, counter=counter)
        assert all(v == Level.L3_FULL for v in levels.values())

    def test_stub_estimate_reasonable(self, counter):
        atom = _atom("big_atom", 10000, 0)
        stub_text = (
            f"[ctxpress stub: atom={atom.atom_id}, tokens={atom.tokens}, hash={atom.content_hash}]"
        )
        stub_tokens = counter.count_text(stub_text)
        assert stub_tokens < atom.tokens
        assert stub_tokens > 0
