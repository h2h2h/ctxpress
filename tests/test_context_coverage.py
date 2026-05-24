from types import SimpleNamespace

from ctxpress.assembly.coverage import (
    ContextCoverage,
    build_context_coverage,
    classify_card_coverage,
    filter_memory_cards_by_context_coverage,
)
from ctxpress.memory.models import CanonicalTurn


class _Store:
    def __init__(self) -> None:
        self.turns: dict[str, CanonicalTurn] = {}

    def get_canonical_turn(self, turn_id: str):
        return self.turns.get(turn_id)


def test_context_coverage_rejects_already_visible_full_turn_cards() -> None:
    coverage = ContextCoverage(visible_full_turn_ids=frozenset({"turn-1"}))
    cards = (
        {
            "card_id": "turn:event:turn-1",
            "card_kind": "turn",
            "origin_event_id": "event",
            "retrieval_score": 0.9,
            "backing_turn_ids": ["turn-1"],
            "source_refs": ["src-1"],
        },
    )

    accepted, rejected, decisions = filter_memory_cards_by_context_coverage(
        cards,
        coverage=coverage,
        enabled=True,
    )

    assert accepted == ()
    assert rejected == [
        {
            "card_id": "turn:event:turn-1",
            "card_kind": "turn",
            "origin_event_id": "event",
            "retrieval_score": 0.9,
            "coverage_state": "already_visible_full",
            "action": "reject",
            "reason": "already_visible_in_context",
            "backing_turn_ids": ["turn-1"],
            "source_refs": ["src-1"],
        }
    ]
    assert decisions == rejected


def test_context_coverage_keeps_compressed_away_cards() -> None:
    coverage = ContextCoverage(
        visible_full_turn_ids=frozenset({"turn-1"}),
        compressed_turn_ids=frozenset({"turn-1"}),
    )
    card = {
        "card_id": "turn:event:turn-1",
        "card_kind": "turn",
        "origin_event_id": "event",
        "retrieval_score": 0.9,
        "backing_turn_ids": ["turn-1"],
    }

    accepted, rejected, decisions = filter_memory_cards_by_context_coverage(
        (card,),
        coverage=coverage,
        enabled=True,
    )

    assert accepted == (card,)
    assert rejected == []
    assert decisions[0]["coverage_state"] == "visible_but_compressed"
    assert decisions[0]["action"] == "keep"


def test_context_coverage_uses_visible_source_refs_for_source_cards() -> None:
    coverage = ContextCoverage(visible_source_refs=frozenset({"src-1"}))
    card = {
        "card_id": "source:event:1",
        "card_kind": "source_span",
        "origin_event_id": "event",
        "retrieval_score": 0.4,
        "source_refs": ["src-1"],
    }

    assert classify_card_coverage(card, coverage) == "already_visible_full"


def test_context_coverage_filter_can_be_disabled() -> None:
    coverage = ContextCoverage(visible_full_turn_ids=frozenset({"turn-1"}))
    card = {
        "card_id": "turn:event:turn-1",
        "card_kind": "turn",
        "origin_event_id": "event",
        "retrieval_score": 0.9,
        "backing_turn_ids": ["turn-1"],
    }

    accepted, rejected, decisions = filter_memory_cards_by_context_coverage(
        (card,),
        coverage=coverage,
        enabled=False,
    )

    assert accepted == (card,)
    assert rejected == []
    assert decisions[0]["reason"] == "context_coverage_filter_disabled"


def test_build_context_coverage_collects_visible_and_compressed_refs() -> None:
    store = _Store()
    store.turns["turn-1"] = CanonicalTurn(
        turn_id="turn-1",
        session_id="sess",
        turn_index=1,
        timestamp=1.0,
        source_refs=("src-1",),
        content_hash="hash-1",
    )
    compression_plan = SimpleNamespace(
        compressed_events=(
            SimpleNamespace(
                replaced_turn_ids=("turn-2",),
                source_refs=("src-2",),
            ),
        )
    )

    coverage = build_context_coverage(
        store=store,
        visible_history_turn_ids=("turn-1", "turn-2"),
        current_turn_id="current",
        recent_full_turn_ids=("turn-1",),
        protected_turn_ids=("turn-1",),
        compression_plan=compression_plan,
    )

    assert coverage.visible_full_turn_ids == frozenset({"turn-1", "turn-2"})
    assert coverage.visible_source_refs == frozenset({"src-1"})
    assert coverage.compressed_turn_ids == frozenset({"turn-2"})
    assert coverage.compressed_source_refs == frozenset({"src-2"})
