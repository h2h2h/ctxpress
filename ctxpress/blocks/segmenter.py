"""Semantic segment helpers.

Segments are derived UI views over atoms.  They never become recipe keys.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import Protocol

from ctxpress.blocks.model import Atom, AtomKind, CompactGroup, Segment, SegmentId
from ctxpress.recipe.model import AtomId

_FALLBACK_MODEL = "compact-v1"
_SEGMENT_MODEL = "llm-segments-v1"
SEGMENT_LLM_MAX_TOKENS = 1024

_log = logging.getLogger(__name__)


class SegmenterError(Exception):
    pass


class SegmentProviderError(SegmenterError):
    pass


class SegmentValidationError(SegmenterError):
    pass


class SegmentCompletionProvider(Protocol):
    provider: str
    model: str

    async def complete(self, prompt: str, *, max_tokens: int = 512) -> str:
        """Return a raw LLM completion for segment prompts."""


def fallback_segments_from_compact_groups(
    session_id: str,
    groups: Sequence[CompactGroup],
    *,
    generated_at: float = 0.0,
) -> list[Segment]:
    """Map Phase 2 compact groups into deterministic segment-shaped records."""

    return [
        Segment(
            segment_id=_fallback_segment_id(group),
            session_id=session_id,
            label=_fallback_label(group),
            position=index,
            atom_ids=group.atom_ids,
            generated_at=generated_at,
            provider="fallback",
            model=_FALLBACK_MODEL,
            manual_locked=False,
        )
        for index, group in enumerate(groups)
    ]


def _fallback_segment_id(group: CompactGroup) -> SegmentId:
    raw = f"{group.group_id}:{':'.join(str(aid) for aid in group.atom_ids)}"
    return SegmentId("seg:fallback:" + hashlib.sha256(raw.encode()).hexdigest()[:12])


def _fallback_label(group: CompactGroup) -> str:
    if group.protected:
        return "Current request"
    labels = {
        AtomKind.SYSTEM_PROMPT: "System prompt",
        AtomKind.TOOLS_DEF: "Tool definitions",
        AtomKind.USER_MSG: "User messages",
        AtomKind.ASSISTANT_MSG: "Assistant messages",
        AtomKind.TOOL_USE_CLUSTER: "Tool use",
        AtomKind.FILE_READ_CLUSTER: "File reads",
        AtomKind.GREP_CLUSTER: "Search results",
        AtomKind.OTHER: "Context",
    }
    return labels.get(group.kind, "Context")


class Segmenter:
    def __init__(
        self,
        provider: SegmentCompletionProvider,
        store,
        *,
        clock=None,
    ) -> None:
        self.provider = provider
        self.store = store
        self._clock = clock or _now

    async def segment_full(self, atoms: list[Atom]) -> list[Segment]:
        if not atoms:
            return []
        prompt = render_full_segmentation_prompt(atoms)
        raw = await self.provider.complete(prompt, max_tokens=SEGMENT_LLM_MAX_TOKENS)
        generated_at = self._clock()
        segments = parse_full_segments(
            raw,
            atoms,
            provider=self.provider.provider,
            model=self.provider.model,
            generated_at=generated_at,
        )
        self.store.write_segments(atoms[0].session_id, segments)
        return segments

    async def segment_incremental(
        self,
        existing: list[Segment],
        new_atoms: list[Atom],
    ) -> list[Segment]:
        if not new_atoms:
            return existing
        prompt = render_incremental_segmentation_prompt(existing, new_atoms)
        raw = await self.provider.complete(prompt, max_tokens=SEGMENT_LLM_MAX_TOKENS)
        generated_at = self._clock()
        segments = merge_incremental_segments(
            existing,
            new_atoms,
            raw,
            provider=self.provider.provider,
            model=self.provider.model,
            generated_at=generated_at,
        )
        self.store.write_segments(new_atoms[0].session_id, segments)
        return segments

    async def maybe_resegment(
        self,
        session_id: str,
        atoms: list[Atom],
        *,
        force: bool = False,
        usage_ratio: float = 1.0,
    ) -> list[Segment]:
        try:
            existing = list(self.store.get_segments(session_id) or [])
            if not atoms:
                return existing
            if not existing:
                if force or usage_ratio > 0.50:
                    return await self.segment_full(atoms)
                return []
            covered = {aid for segment in existing for aid in segment.atom_ids}
            new_atoms = [atom for atom in atoms if atom.atom_id not in covered]
            if new_atoms:
                return await self.segment_incremental(existing, new_atoms)
            validate_segments(existing, atoms)
            return existing
        except Exception:
            _log.warning("segmentation failed, falling back to cached segments", exc_info=True)
            try:
                return list(self.store.get_segments(session_id) or [])
            except Exception:
                return []


def render_full_segmentation_prompt(atoms: Sequence[Atom]) -> str:
    atom_lines = "\n".join(_atom_prompt_line(atom) for atom in atoms)
    return (
        "You are organizing an LLM agent conversation into topical segments.\n"
        "Each segment should have a clear theme that makes sense to a human "
        "user who wants to manage their context window manually.\n\n"
        "Conversation atoms (chronological):\n"
        f"{atom_lines}\n\n"
        "Output JSON:\n"
        '{"segments":[{"label":"<short topic, <= 6 words>","atom_ids":["..."]}]}\n\n'
        "Rules:\n"
        "- Cover all atoms; every atom must belong to exactly one segment.\n"
        "- Order segments chronologically.\n"
        "- Do not constrain the number of segments.\n"
        "- The current protected USER_MSG atom must be its own segment.\n"
    )


def render_incremental_segmentation_prompt(
    existing: Sequence[Segment],
    new_atoms: Sequence[Atom],
) -> str:
    existing_lines = "\n".join(
        f"- {segment.label}: {', '.join(str(aid) for aid in segment.atom_ids)}"
        for segment in sorted(existing, key=lambda s: s.position)
    )
    atom_lines = "\n".join(_atom_prompt_line(atom) for atom in new_atoms)
    return (
        "You are extending an existing segmentation with new atoms.\n\n"
        "Existing segments (chronological):\n"
        f"{existing_lines or '- none'}\n\n"
        "New atoms (chronological, untagged):\n"
        f"{atom_lines}\n\n"
        "For each new atom, decide:\n"
        '- "extend:<segment_label>" if it continues an existing segment\n'
        '- "new:<short topic, <= 6 words>" if it starts a new segment\n\n'
        "Output JSON:\n"
        '{"decisions":[{"atom_id":"...","decision":"extend:..." }]}\n'
    )


def parse_full_segments(
    raw: str,
    atoms: Sequence[Atom],
    *,
    provider: str,
    model: str,
    generated_at: float,
) -> list[Segment]:
    payload = _parse_json_object(raw)
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list) or not raw_segments:
        raise SegmentValidationError("segment response missing segments")
    atoms_by_id = {atom.atom_id: atom for atom in atoms}
    session_id = atoms[0].session_id if atoms else ""
    segments = []
    for index, item in enumerate(raw_segments):
        if not isinstance(item, dict):
            raise SegmentValidationError("segment entry must be an object")
        atom_ids = _coerce_atom_ids(item.get("atom_ids"))
        label = _clean_label(item.get("label"), fallback=f"Segment {index + 1}")
        segments.append(
            Segment(
                segment_id=_segment_id(session_id, index, label, atom_ids, generated_at),
                session_id=session_id,
                label=label,
                position=index,
                atom_ids=atom_ids,
                generated_at=generated_at,
                provider=provider,
                model=model,
            )
        )
    validate_segments(segments, atoms_by_id.values())
    return segments


def merge_incremental_segments(
    existing: Sequence[Segment],
    new_atoms: Sequence[Atom],
    raw: str,
    *,
    provider: str,
    model: str,
    generated_at: float,
) -> list[Segment]:
    payload = _parse_json_object(raw)
    raw_decisions = payload.get("decisions")
    if not isinstance(raw_decisions, list):
        raise SegmentValidationError("incremental response missing decisions")

    new_by_id = {atom.atom_id: atom for atom in new_atoms}
    decision_by_atom: dict[AtomId, str] = {}
    for item in raw_decisions:
        if not isinstance(item, dict):
            raise SegmentValidationError("decision entry must be an object")
        atom_id = AtomId(str(item.get("atom_id", "")))
        if atom_id not in new_by_id:
            raise SegmentValidationError(f"unknown incremental atom {atom_id}")
        if atom_id in decision_by_atom:
            raise SegmentValidationError(f"duplicate incremental atom {atom_id}")
        decision = item.get("decision")
        if not isinstance(decision, str) or ":" not in decision:
            raise SegmentValidationError(f"invalid decision for {atom_id}")
        decision_by_atom[atom_id] = decision

    missing = set(new_by_id) - set(decision_by_atom)
    if missing:
        raise SegmentValidationError(f"incremental response missing atoms: {sorted(missing)}")

    by_label = {segment.label: segment for segment in existing}
    atom_ids_by_segment = {segment.segment_id: list(segment.atom_ids) for segment in existing}
    merged = list(existing)
    for atom in new_atoms:
        decision = decision_by_atom[atom.atom_id]
        mode, raw_label = decision.split(":", 1)
        label = _clean_label(raw_label, fallback="New segment")
        if mode == "extend":
            segment = by_label.get(label)
            if segment is None:
                raise SegmentValidationError(f"unknown segment label {label!r}")
            atom_ids_by_segment[segment.segment_id].append(atom.atom_id)
        elif mode == "new":
            position = len(merged)
            segment = Segment(
                segment_id=_segment_id(
                    atom.session_id, position, label, (atom.atom_id,), generated_at
                ),
                session_id=atom.session_id,
                label=label,
                position=position,
                atom_ids=(atom.atom_id,),
                generated_at=generated_at,
                provider=provider,
                model=model,
            )
            merged.append(segment)
            by_label[label] = segment
            atom_ids_by_segment[segment.segment_id] = [atom.atom_id]
        else:
            raise SegmentValidationError(f"invalid decision mode {mode!r}")

    out = [
        replace(segment, atom_ids=tuple(atom_ids_by_segment[segment.segment_id]))
        for segment in merged
    ]
    known_atoms = _atoms_from_existing_and_new(existing, new_atoms)
    validate_segments(out, known_atoms)
    return out


def validate_segments(segments: Sequence[Segment], atoms: Sequence[Atom]) -> None:
    expected = [atom.atom_id for atom in atoms]
    expected_set = set(expected)
    actual = []
    seen = set()
    for segment in sorted(segments, key=lambda s: s.position):
        if not segment.atom_ids:
            raise SegmentValidationError(f"segment {segment.segment_id} has no atoms")
        for atom_id in segment.atom_ids:
            if atom_id in seen:
                raise SegmentValidationError(f"atom {atom_id} appears in multiple segments")
            seen.add(atom_id)
            actual.append(atom_id)
            if atom_id not in expected_set:
                raise SegmentValidationError(f"unknown atom {atom_id}")
    if set(actual) != expected_set:
        missing = sorted(str(aid) for aid in expected_set - set(actual))
        raise SegmentValidationError(f"segments missing atoms: {missing}")
    current = _current_user_atom(atoms)
    if current is not None:
        matches = [segment for segment in segments if current.atom_id in segment.atom_ids]
        if len(matches) != 1 or matches[0].atom_ids != (current.atom_id,):
            raise SegmentValidationError("current user atom must be its own segment")


def _parse_json_object(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SegmentValidationError("segment response is not valid JSON") from exc
    if not isinstance(data, dict):
        raise SegmentValidationError("segment response must be a JSON object")
    return data


def _coerce_atom_ids(raw: object) -> tuple[AtomId, ...]:
    if not isinstance(raw, list) or not raw:
        raise SegmentValidationError("segment atom_ids must be a non-empty list")
    return tuple(AtomId(str(aid)) for aid in raw)


def _clean_label(raw: object, *, fallback: str) -> str:
    label = str(raw).strip() if raw is not None else ""
    if not label:
        label = fallback
    words = label.split()
    if len(words) > 6:
        label = " ".join(words[:6])
    return label


def _segment_id(
    session_id: str,
    position: int,
    label: str,
    atom_ids: Sequence[AtomId],
    generated_at: float,
) -> SegmentId:
    raw = f"{session_id}:{position}:{label}:{generated_at}:{':'.join(str(aid) for aid in atom_ids)}"
    return SegmentId("seg:" + hashlib.sha256(raw.encode()).hexdigest()[:16])


def _atom_prompt_line(atom: Atom) -> str:
    protected = " protected" if atom.protected else ""
    preview = atom.summary_l1.replace("\n", " ")[:180]
    return f"- {atom.atom_id} | {atom.kind} | {atom.tokens} tokens{protected} | {preview}"


def _current_user_atom(atoms: Sequence[Atom]) -> Atom | None:
    for atom in reversed(atoms):
        if atom.kind == AtomKind.USER_MSG and atom.protected:
            return atom
    return None


def _atoms_from_existing_and_new(
    existing: Sequence[Segment],
    new_atoms: Sequence[Atom],
) -> list[Atom]:
    by_id = {atom.atom_id: atom for atom in new_atoms}
    placeholders = [
        Atom(
            atom_id=aid,
            content_hash="",
            request_id="",
            conversation_id=None,
            session_id=segment.session_id,
            position=index,
            raw_ref=new_atoms[0].raw_ref,
        )
        for index, segment in enumerate(existing)
        for aid in segment.atom_ids
        if aid not in by_id
    ]
    return placeholders + list(new_atoms)


def _now() -> float:
    import time

    return time.time()
