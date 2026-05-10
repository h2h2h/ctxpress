from __future__ import annotations

import json

import pytest

from ctxpress.blocks.model import Atom, AtomKind, RawRequestRef, Segment, SegmentId
from ctxpress.blocks.segmenter import (
    Segmenter,
    SegmentValidationError,
    merge_incremental_segments,
    parse_full_segments,
)
from ctxpress.recipe.model import AtomId


def _atom(atom_id: str, position: int, *, protected: bool = False, kind=AtomKind.ASSISTANT_MSG):
    return Atom(
        atom_id=AtomId(atom_id),
        content_hash=f"hash-{atom_id}",
        request_id="req-1",
        conversation_id=None,
        session_id="sess-1",
        position=position,
        raw_ref=RawRequestRef(request_id="req-1", json_paths=(f"/messages/{position}",)),
        json_paths=(f"/messages/{position}",),
        kind=kind,
        tokens=10 + position,
        summary_l1=f"preview {atom_id}",
        protected=protected,
    )


def _atoms() -> list[Atom]:
    return [
        _atom("atom:a", 0),
        _atom("atom:b", 1),
        _atom("atom:current", 2, protected=True, kind=AtomKind.USER_MSG),
    ]


class FakeProvider:
    provider = "fake"
    model = "fake-segmenter"

    def __init__(self, responses: list[str] | None = None, fail: bool = False) -> None:
        self.responses = responses or []
        self.fail = fail
        self.prompts: list[str] = []

    async def complete(self, prompt: str, *, max_tokens: int = 512) -> str:
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("provider unavailable")
        return self.responses.pop(0)


class FakeStore:
    def __init__(self, segments: list[Segment] | None = None) -> None:
        self.segments = segments or []
        self.writes: list[tuple[str, list[Segment]]] = []

    def get_segments(self, session_id: str) -> list[Segment]:
        return [s for s in self.segments if s.session_id == session_id]

    def write_segments(self, session_id: str, segments) -> None:
        self.segments = list(segments)
        self.writes.append((session_id, list(segments)))


def test_parse_full_segments_accepts_valid_json_and_pins_current_user() -> None:
    raw = json.dumps(
        {
            "segments": [
                {"label": "Implementation", "atom_ids": ["atom:a", "atom:b"]},
                {"label": "Current request", "atom_ids": ["atom:current"]},
            ]
        }
    )

    segments = parse_full_segments(
        raw, _atoms(), provider="anthropic", model="haiku", generated_at=5.0
    )

    assert [s.label for s in segments] == ["Implementation", "Current request"]
    assert [s.atom_ids for s in segments] == [
        (AtomId("atom:a"), AtomId("atom:b")),
        (AtomId("atom:current"),),
    ]
    assert all(s.provider == "anthropic" for s in segments)
    assert all(s.model == "haiku" for s in segments)


def test_parse_full_segments_rejects_missing_atom() -> None:
    raw = json.dumps({"segments": [{"label": "Only one", "atom_ids": ["atom:a"]}]})

    with pytest.raises(SegmentValidationError, match="missing atoms"):
        parse_full_segments(raw, _atoms(), provider="fake", model="m", generated_at=1.0)


def test_parse_full_segments_rejects_duplicate_atom() -> None:
    raw = json.dumps(
        {
            "segments": [
                {"label": "One", "atom_ids": ["atom:a", "atom:b"]},
                {"label": "Two", "atom_ids": ["atom:b", "atom:current"]},
            ]
        }
    )

    with pytest.raises(SegmentValidationError, match="multiple segments"):
        parse_full_segments(raw, _atoms(), provider="fake", model="m", generated_at=1.0)


def test_parse_full_segments_requires_current_user_to_be_own_segment() -> None:
    raw = json.dumps(
        {"segments": [{"label": "All", "atom_ids": ["atom:a", "atom:b", "atom:current"]}]}
    )

    with pytest.raises(SegmentValidationError, match="current user"):
        parse_full_segments(raw, _atoms(), provider="fake", model="m", generated_at=1.0)


async def test_segment_full_writes_segments_to_store() -> None:
    provider = FakeProvider(
        [
            json.dumps(
                {
                    "segments": [
                        {"label": "Implementation", "atom_ids": ["atom:a", "atom:b"]},
                        {"label": "Current request", "atom_ids": ["atom:current"]},
                    ]
                }
            )
        ]
    )
    store = FakeStore()
    segmenter = Segmenter(provider, store, clock=lambda: 10.0)

    segments = await segmenter.segment_full(_atoms())

    assert store.writes == [("sess-1", segments)]
    assert "Conversation atoms" in provider.prompts[0]


def test_incremental_extends_existing_label_without_renaming() -> None:
    existing = [
        Segment(
            segment_id=SegmentId("seg:auth"),
            session_id="sess-1",
            label="Auth flow",
            position=0,
            atom_ids=(AtomId("atom:a"),),
            generated_at=1.0,
            provider="anthropic",
            model="haiku",
        )
    ]
    new_atoms = [_atom("atom:b", 1)]
    raw = json.dumps({"decisions": [{"atom_id": "atom:b", "decision": "extend:Auth flow"}]})

    merged = merge_incremental_segments(
        existing,
        new_atoms,
        raw,
        provider="anthropic",
        model="haiku",
        generated_at=2.0,
    )

    assert merged[0].segment_id == SegmentId("seg:auth")
    assert merged[0].label == "Auth flow"
    assert merged[0].atom_ids == (AtomId("atom:a"), AtomId("atom:b"))


def test_incremental_requires_current_user_to_be_new_segment() -> None:
    existing = [
        Segment(
            segment_id=SegmentId("seg:auth"),
            session_id="sess-1",
            label="Auth flow",
            position=0,
            atom_ids=(AtomId("atom:a"),),
            generated_at=1.0,
            provider="anthropic",
            model="haiku",
        )
    ]
    current = _atom("atom:current", 1, protected=True, kind=AtomKind.USER_MSG)
    raw = json.dumps({"decisions": [{"atom_id": "atom:current", "decision": "extend:Auth flow"}]})

    with pytest.raises(SegmentValidationError, match="current user"):
        merge_incremental_segments(
            existing,
            [current],
            raw,
            provider="anthropic",
            model="haiku",
            generated_at=2.0,
        )


async def test_maybe_resegment_provider_failure_returns_cached_segments() -> None:
    cached = [
        Segment(
            segment_id=SegmentId("seg:cached"),
            session_id="sess-1",
            label="Cached",
            position=0,
            atom_ids=(AtomId("atom:a"),),
            generated_at=1.0,
            provider="anthropic",
            model="haiku",
        )
    ]
    store = FakeStore(cached)
    segmenter = Segmenter(FakeProvider(fail=True), store)

    result = await segmenter.maybe_resegment("sess-1", _atoms(), force=True)

    assert result == cached
    assert store.writes == []


async def test_maybe_resegment_provider_failure_without_cache_returns_empty() -> None:
    segmenter = Segmenter(FakeProvider(fail=True), FakeStore())

    result = await segmenter.maybe_resegment("sess-1", _atoms(), force=True)

    assert result == []
