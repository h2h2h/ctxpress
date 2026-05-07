from __future__ import annotations

from ctxpress.blocks.compact import build_compact_view
from ctxpress.blocks.model import Atom, AtomKind, RawRequestRef
from ctxpress.recipe.model import AtomId


def _atom(
    kind: AtomKind = AtomKind.OTHER,
    pos: int = 0,
    protected: bool = False,
    atom_id: str | None = None,
    tokens: int = 10,
    summary: str = "test",
) -> Atom:
    aid = AtomId(atom_id or f"a_{pos}_{kind}")
    return Atom(
        atom_id=aid,
        content_hash="ch",
        request_id="req",
        conversation_id=None,
        session_id="sess",
        position=pos,
        raw_ref=RawRequestRef(request_id="req"),
        kind=kind,
        tokens=tokens,
        summary_l1=summary,
        protected=protected,
    )


class TestBasicMerge:
    def test_consecutive_same_kind_merge(self):
        atoms = [
            _atom(AtomKind.ASSISTANT_MSG, pos=0, atom_id="a0"),
            _atom(AtomKind.ASSISTANT_MSG, pos=1, atom_id="a1"),
            _atom(AtomKind.ASSISTANT_MSG, pos=2, atom_id="a2"),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 1
        assert groups[0].atom_ids == ("a0", "a1", "a2")
        assert groups[0].tokens == 30

    def test_different_kind_no_merge(self):
        atoms = [
            _atom(AtomKind.ASSISTANT_MSG, pos=0),
            _atom(AtomKind.USER_MSG, pos=1),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 2

    def test_non_mergeable_always_singleton(self):
        atoms = [
            _atom(AtomKind.SYSTEM_PROMPT, pos=0, atom_id="s1"),
            _atom(AtomKind.SYSTEM_PROMPT, pos=1, atom_id="s2"),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 2

    def test_tools_def_always_singleton(self):
        atoms = [
            _atom(AtomKind.TOOLS_DEF, pos=0, atom_id="t1"),
            _atom(AtomKind.TOOLS_DEF, pos=1, atom_id="t2"),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 2

    def test_mixed_mergeable_kinds(self):
        atoms = [
            _atom(AtomKind.FILE_READ_CLUSTER, pos=0, atom_id="r1"),
            _atom(AtomKind.FILE_READ_CLUSTER, pos=1, atom_id="r2"),
            _atom(AtomKind.GREP_CLUSTER, pos=2, atom_id="g1"),
            _atom(AtomKind.GREP_CLUSTER, pos=3, atom_id="g2"),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 2
        assert groups[0].atom_ids == ("r1", "r2")
        assert groups[1].atom_ids == ("g1", "g2")

    def test_empty_input(self):
        assert build_compact_view([]) == []


class TestProtected:
    def test_protected_atom_singleton(self):
        atoms = [
            _atom(AtomKind.ASSISTANT_MSG, pos=0, atom_id="a0", protected=True),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 1
        assert groups[0].protected is True

    def test_protected_atom_breaks_merge(self):
        atoms = [
            _atom(AtomKind.USER_MSG, pos=0, atom_id="u0"),
            _atom(AtomKind.USER_MSG, pos=1, atom_id="u1", protected=True),
            _atom(AtomKind.USER_MSG, pos=2, atom_id="u2"),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 3
        assert groups[0].protected is False
        assert groups[1].protected is True
        assert groups[2].protected is False

    def test_protected_in_middle_prevents_cross_merge(self):
        atoms = [
            _atom(AtomKind.TOOL_USE_CLUSTER, pos=0, atom_id="t0"),
            _atom(AtomKind.TOOL_USE_CLUSTER, pos=1, atom_id="t1", protected=True),
            _atom(AtomKind.TOOL_USE_CLUSTER, pos=2, atom_id="t2"),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 3

    def test_all_protected_same_kind_all_singletons(self):
        atoms = [
            _atom(AtomKind.ASSISTANT_MSG, pos=i, atom_id=f"a{i}", protected=True) for i in range(3)
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 3
        for g in groups:
            assert g.protected is True

    def test_protected_after_mergeable_group(self):
        atoms = [
            _atom(AtomKind.USER_MSG, pos=0, atom_id="u0"),
            _atom(AtomKind.USER_MSG, pos=1, atom_id="u1"),
            _atom(AtomKind.USER_MSG, pos=2, atom_id="u2", protected=True),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 2
        assert groups[0].atom_ids == ("u0", "u1")
        assert groups[0].protected is False
        assert groups[1].atom_ids == ("u2",)
        assert groups[1].protected is True


class TestGroupId:
    def test_group_id_stable(self):
        atoms = [
            _atom(AtomKind.ASSISTANT_MSG, pos=0, atom_id="a0"),
            _atom(AtomKind.ASSISTANT_MSG, pos=1, atom_id="a1"),
        ]
        g1 = build_compact_view(atoms)
        g2 = build_compact_view(atoms)
        assert g1[0].group_id == g2[0].group_id

    def test_different_atoms_different_group_id(self):
        a1 = [_atom(AtomKind.ASSISTANT_MSG, pos=0, atom_id="x")]
        a2 = [_atom(AtomKind.ASSISTANT_MSG, pos=0, atom_id="y")]
        assert build_compact_view(a1)[0].group_id != build_compact_view(a2)[0].group_id

    def test_group_id_starts_with_cg_prefix(self):
        atoms = [_atom(AtomKind.OTHER, pos=0)]
        groups = build_compact_view(atoms)
        assert groups[0].group_id.startswith("cg:")


class TestPositionAndOrder:
    def test_position_monotonic(self):
        atoms = [
            _atom(AtomKind.SYSTEM_PROMPT, pos=0),
            _atom(AtomKind.ASSISTANT_MSG, pos=1),
            _atom(AtomKind.ASSISTANT_MSG, pos=2),
            _atom(AtomKind.USER_MSG, pos=3),
        ]
        groups = build_compact_view(atoms)
        assert [g.position for g in groups] == [0, 1, 2]

    def test_atom_ids_order_preserved(self):
        atoms = [
            _atom(AtomKind.TOOL_USE_CLUSTER, pos=0, atom_id="first"),
            _atom(AtomKind.TOOL_USE_CLUSTER, pos=1, atom_id="second"),
            _atom(AtomKind.TOOL_USE_CLUSTER, pos=2, atom_id="third"),
        ]
        groups = build_compact_view(atoms)
        assert groups[0].atom_ids == ("first", "second", "third")

    def test_summary_l1_from_first_atom(self):
        atoms = [
            _atom(AtomKind.ASSISTANT_MSG, pos=0, summary="first summary"),
            _atom(AtomKind.ASSISTANT_MSG, pos=1, summary="second summary"),
        ]
        groups = build_compact_view(atoms)
        assert groups[0].summary_l1 == "first summary"

    def test_tokens_summed(self):
        atoms = [
            _atom(AtomKind.FILE_READ_CLUSTER, pos=0, tokens=100),
            _atom(AtomKind.FILE_READ_CLUSTER, pos=1, tokens=200),
            _atom(AtomKind.FILE_READ_CLUSTER, pos=2, tokens=300),
        ]
        groups = build_compact_view(atoms)
        assert groups[0].tokens == 600


class TestTypicalSession:
    def test_full_session_layout(self):
        atoms = [
            _atom(AtomKind.SYSTEM_PROMPT, pos=0, atom_id="sys", protected=True),
            _atom(AtomKind.TOOLS_DEF, pos=1, atom_id="tools", protected=True),
            _atom(AtomKind.USER_MSG, pos=2, atom_id="u1"),
            _atom(AtomKind.ASSISTANT_MSG, pos=3, atom_id="a1"),
            _atom(AtomKind.FILE_READ_CLUSTER, pos=4, atom_id="fr1"),
            _atom(AtomKind.FILE_READ_CLUSTER, pos=5, atom_id="fr2"),
            _atom(AtomKind.FILE_READ_CLUSTER, pos=6, atom_id="fr3"),
            _atom(AtomKind.ASSISTANT_MSG, pos=7, atom_id="a2"),
            _atom(AtomKind.USER_MSG, pos=8, atom_id="u2", protected=True),
        ]
        groups = build_compact_view(atoms)
        assert len(groups) == 7
        assert groups[0].kind == AtomKind.SYSTEM_PROMPT
        assert groups[0].protected is True
        assert groups[1].kind == AtomKind.TOOLS_DEF
        assert groups[2].kind == AtomKind.USER_MSG
        assert groups[3].kind == AtomKind.ASSISTANT_MSG
        assert groups[4].kind == AtomKind.FILE_READ_CLUSTER
        assert groups[4].atom_ids == ("fr1", "fr2", "fr3")
        assert groups[5].kind == AtomKind.ASSISTANT_MSG
        assert groups[6].kind == AtomKind.USER_MSG
        assert groups[6].protected is True
