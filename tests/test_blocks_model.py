"""Block model invariants: Atom, AtomKind, CompactGroup, RawRequestRef."""

from __future__ import annotations

import pytest

from ctxpress.blocks.model import Atom, AtomKind, CompactGroup, RawRequestRef, Segment, SegmentId
from ctxpress.blocks.segmenter import fallback_segments_from_compact_groups
from ctxpress.recipe.model import AtomId, Level


def _aid(s: str) -> AtomId:
    return AtomId(s)


def _ref(req_id: str = "r1") -> RawRequestRef:
    return RawRequestRef(request_id=req_id)


class TestAtomKind:
    def test_all_expected_kinds(self) -> None:
        expected = {
            "SYSTEM_PROMPT",
            "TOOLS_DEF",
            "USER_MSG",
            "ASSISTANT_MSG",
            "TOOL_USE_CLUSTER",
            "FILE_READ_CLUSTER",
            "GREP_CLUSTER",
            "OTHER",
        }
        assert {k.value for k in AtomKind} == expected


class TestRawRequestRef:
    def test_basic(self) -> None:
        ref = RawRequestRef(request_id="r1", json_paths=("messages.0",))
        assert ref.request_id == "r1"
        assert ref.json_paths == ("messages.0",)


class TestAtom:
    def test_minimal_atom(self) -> None:
        a = Atom(
            atom_id=_aid("a1"),
            content_hash="h1",
            request_id="r1",
            conversation_id=None,
            session_id="s1",
            position=0,
            raw_ref=_ref(),
        )
        assert a.atom_id == _aid("a1")
        assert a.kind == AtomKind.OTHER
        assert a.tokens == 0
        assert a.protected is False
        assert a.raw_ref.request_id == "r1"

    def test_atom_with_all_fields(self) -> None:
        a = Atom(
            atom_id=_aid("a_full"),
            content_hash="ch_abc",
            request_id="r2",
            conversation_id="conv1",
            session_id="s2",
            position=5,
            json_paths=("messages.3.content",),
            kind=AtomKind.FILE_READ_CLUSTER,
            tokens=8400,
            available_levels=frozenset({Level.L0_METADATA, Level.L4_STUB}),
            summary_l1="12 file reads",
            raw_ref=RawRequestRef(request_id="r2", json_paths=("messages.3",)),
            protected=False,
        )
        assert a.kind == AtomKind.FILE_READ_CLUSTER
        assert a.tokens == 8400
        assert a.raw_ref.request_id == "r2"

    def test_atom_default_levels_exclude_l2(self) -> None:
        a = Atom(
            atom_id=_aid("a_lvl"),
            content_hash="h",
            request_id="r",
            conversation_id=None,
            session_id="s",
            position=0,
            raw_ref=_ref(),
        )
        assert Level.L2_SUMMARY not in a.available_levels
        assert Level.L3_FULL in a.available_levels
        assert Level.L4_STUB in a.available_levels

    def test_atom_frozen(self) -> None:
        a = Atom(
            atom_id=_aid("a_fr"),
            content_hash="h",
            request_id="r",
            conversation_id=None,
            session_id="s",
            position=0,
            raw_ref=_ref(),
        )
        with pytest.raises(AttributeError):
            a.tokens = 999  # type: ignore[misc]

    def test_atom_raw_ref_required(self) -> None:
        with pytest.raises(TypeError):
            Atom(
                atom_id=_aid("a_no_ref"),
                content_hash="h",
                request_id="r",
                conversation_id=None,
                session_id="s",
                position=0,
            )


class TestCompactGroup:
    def test_basic_group(self) -> None:
        g = CompactGroup(
            group_id="cg:abc",
            kind=AtomKind.FILE_READ_CLUSTER,
            position=0,
            atom_ids=(_aid("a1"), _aid("a2"), _aid("a3")),
            tokens=12000,
        )
        assert len(g.atom_ids) == 3
        assert g.kind == AtomKind.FILE_READ_CLUSTER
        assert g.group_id == "cg:abc"
        assert g.position == 0

    def test_empty_group(self) -> None:
        g = CompactGroup(
            group_id="cg:empty",
            kind=AtomKind.OTHER,
            position=0,
        )
        assert g.atom_ids == ()
        assert g.tokens == 0
        assert g.summary_l1 == ""
        assert g.protected is False

    def test_group_not_recipe_reference_unit(self) -> None:
        g = CompactGroup(
            group_id="cg:x",
            kind=AtomKind.GREP_CLUSTER,
            position=0,
            atom_ids=(_aid("g1"),),
        )
        assert isinstance(g.atom_ids[0], str)


class TestSegment:
    def test_basic_segment(self) -> None:
        s = Segment(
            segment_id=SegmentId("seg:abc"),
            session_id="sess1",
            label="Auth flow",
            position=0,
            atom_ids=(_aid("a1"), _aid("a2")),
            generated_at=123.0,
            provider="anthropic",
            model="claude-haiku",
        )
        assert s.segment_id == "seg:abc"
        assert s.atom_ids == (_aid("a1"), _aid("a2"))
        assert s.manual_locked is False

    def test_fallback_segments_from_compact_groups(self) -> None:
        groups = [
            CompactGroup(
                group_id="cg:files",
                kind=AtomKind.FILE_READ_CLUSTER,
                position=0,
                atom_ids=(_aid("a1"), _aid("a2")),
                tokens=100,
                summary_l1="files",
            ),
            CompactGroup(
                group_id="cg:current",
                kind=AtomKind.USER_MSG,
                position=1,
                atom_ids=(_aid("a3"),),
                tokens=20,
                summary_l1="current",
                protected=True,
            ),
        ]

        segments = fallback_segments_from_compact_groups("sess1", groups, generated_at=5.0)

        assert [s.label for s in segments] == ["File reads", "Current request"]
        assert [s.atom_ids for s in segments] == [(_aid("a1"), _aid("a2")), (_aid("a3"),)]
        assert all(s.provider == "fallback" for s in segments)
        assert all(s.model == "compact-v1" for s in segments)
        assert (
            fallback_segments_from_compact_groups("sess1", groups)[0].segment_id
            == segments[0].segment_id
        )
