from __future__ import annotations

import hashlib

from ctxpress.blocks.model import Atom, AtomKind, CompactGroup
from ctxpress.recipe.model import AtomId

_MERGEABLE_KINDS: frozenset[AtomKind] = frozenset(
    {
        AtomKind.FILE_READ_CLUSTER,
        AtomKind.GREP_CLUSTER,
        AtomKind.TOOL_USE_CLUSTER,
        AtomKind.ASSISTANT_MSG,
        AtomKind.USER_MSG,
    }
)


def build_compact_view(atoms: list[Atom]) -> list[CompactGroup]:
    groups: list[_Builder] = []
    for atom in atoms:
        if groups and _can_merge(groups[-1], atom):
            groups[-1].add(atom)
        else:
            groups.append(_Builder(atom, len(groups)))
    return [b.build() for b in groups]


def _can_merge(current: _Builder, atom: Atom) -> bool:
    if atom.protected:
        return False
    if current.kind != atom.kind:
        return False
    if current.kind not in _MERGEABLE_KINDS:
        return False
    return not current.has_protected


def _group_id(kind: AtomKind, atom_ids: tuple[AtomId, ...]) -> str:
    raw = f"{kind}:{':'.join(atom_ids)}"
    return "cg:" + hashlib.sha256(raw.encode()).hexdigest()[:12]


class _Builder:
    __slots__ = ("kind", "position", "atom_ids", "tokens", "summary_l1", "has_protected")

    def __init__(self, atom: Atom, position: int) -> None:
        self.kind = atom.kind
        self.position = position
        self.atom_ids: list[AtomId] = [atom.atom_id]
        self.tokens = atom.tokens
        self.summary_l1 = atom.summary_l1
        self.has_protected = atom.protected

    def add(self, atom: Atom) -> None:
        self.atom_ids.append(atom.atom_id)
        self.tokens += atom.tokens

    def build(self) -> CompactGroup:
        aids = tuple(self.atom_ids)
        return CompactGroup(
            group_id=_group_id(self.kind, aids),
            kind=self.kind,
            position=self.position,
            atom_ids=aids,
            tokens=self.tokens,
            summary_l1=self.summary_l1,
            protected=self.has_protected,
        )
