"""RFC0005 ContextBlock and BlockDescriptor adapters.

These adapters sit above the existing Atom/CompactGroup models. They do not
change recipe compatibility; they add the stable read face needed by the TUI and
TurnContextInspector.
"""

from __future__ import annotations

import hashlib

from ctxpress.blocks.model import Atom, BlockDescriptor, CompactGroup, ContextBlock
from ctxpress.observe.sources import (
    RawState,
    SourceRef,
    SourceSpan,
    raw_unavailable_ref,
    source_ref_for_atom,
    source_spans_for_atom,
)
from ctxpress.recipe.model import AtomId, Depth, Level, level_to_depth


def source_material_for_atom(
    atom: Atom,
    *,
    provider_format: str,
    turn_id: str | None = None,
) -> tuple[SourceRef, tuple[SourceSpan, ...]]:
    ref = source_ref_for_atom(atom, provider_format, turn_id=turn_id)
    spans = source_spans_for_atom(atom, ref.source_ref_id)
    return ref, spans


def context_block_from_atom(
    atom: Atom,
    *,
    provider_format: str,
    turn_id: str | None = None,
    raw_available: bool = True,
) -> tuple[ContextBlock, tuple[SourceRef, ...], tuple[SourceSpan, ...]]:
    if raw_available:
        ref, spans = source_material_for_atom(
            atom, provider_format=provider_format, turn_id=turn_id
        )
        source_refs = (ref.source_ref_id,)
        source_spans = tuple(span.source_span_id for span in spans)
        refs = (ref,)
        raw_state = RawState.AVAILABLE.value
    else:
        ref = raw_unavailable_ref(
            atom.request_id,
            turn_id=turn_id or atom.request_id,
            provider_format=provider_format,
        )
        refs = (ref,)
        spans = ()
        source_refs = (ref.source_ref_id,)
        source_spans = ()
        raw_state = RawState.RAW_REQUEST_UNAVAILABLE.value

    block = ContextBlock(
        block_id=str(atom.atom_id),
        block_type="atomic",
        atom_ids=(atom.atom_id,),
        source_refs=source_refs,
        source_spans=source_spans,
        content_hash=atom.content_hash,
        created_from="rule",
        provenance={
            "compression_version": "atom-v1",
            "provider_format": provider_format,
            "summary_model": None,
            "human_confirmed": False,
        },
        raw_state=raw_state,
    )
    return block, refs, spans


def context_block_from_compact_group(
    group: CompactGroup,
    atoms_by_id: dict[AtomId, Atom],
    *,
    provider_format: str,
    turn_id: str | None = None,
    raw_available: bool = True,
) -> tuple[ContextBlock, tuple[SourceRef, ...], tuple[SourceSpan, ...]]:
    atoms = [atoms_by_id[atom_id] for atom_id in group.atom_ids if atom_id in atoms_by_id]
    refs: list[SourceRef] = []
    spans: list[SourceSpan] = []
    source_ref_ids: list[str] = []
    source_span_ids: list[str] = []
    for atom in atoms:
        block, atom_refs, atom_spans = context_block_from_atom(
            atom,
            provider_format=provider_format,
            turn_id=turn_id,
            raw_available=raw_available,
        )
        refs.extend(atom_refs)
        spans.extend(atom_spans)
        source_ref_ids.extend(block.source_refs)
        source_span_ids.extend(block.source_spans)
    content_hash = hashlib.sha256(
        "|".join(atom.content_hash for atom in atoms).encode()
    ).hexdigest()[:24]
    block = ContextBlock(
        block_id=group.group_id,
        block_type="episode",
        atom_ids=tuple(group.atom_ids),
        source_refs=tuple(dict.fromkeys(source_ref_ids)),
        source_spans=tuple(dict.fromkeys(source_span_ids)),
        content_hash=content_hash,
        created_from="rule",
        provenance={
            "compression_version": "compact-episode-v1",
            "provider_format": provider_format,
            "summary_model": None,
            "human_confirmed": False,
        },
        raw_state=RawState.AVAILABLE.value
        if raw_available
        else RawState.RAW_REQUEST_UNAVAILABLE.value,
    )
    return block, tuple(refs), tuple(spans)


def descriptor_from_atom(
    atom: Atom,
    *,
    selected_level: Level = Level.L3_FULL,
    summary_text: str | None = None,
    summary_status: str | None = None,
    cache_risk: str = "cache_risk_unknown",
    rationale: str | None = None,
) -> BlockDescriptor:
    selected_depth = level_to_depth(selected_level)
    summary_ready = bool(summary_text)
    available_depths = [
        Depth.METADATA,
        Depth.PREVIEW,
        Depth.FULL,
        Depth.STUB,
        Depth.OMIT,
    ]
    if summary_ready:
        available_depths.insert(2, Depth.SUMMARY)
    summary_status = summary_status or ("ready" if summary_ready else "summary_missing")
    return BlockDescriptor(
        block_id=str(atom.atom_id),
        title=_title_for_atom(atom),
        gist=summary_text or atom.summary_l1 or _title_for_atom(atom),
        kind=str(atom.kind),
        position=atom.position,
        token_cost_by_depth=_token_cost_by_depth(atom, summary_text),
        available_depths=tuple(available_depths),
        summary_status=summary_status,
        confidence=1.0,
        protected=atom.protected,
        cache_risk=cache_risk,
        selected_depth=selected_depth,
        rationale=rationale or f"Selected {selected_depth.value} from deterministic atom policy.",
        provenance={
            "created_from": "rule",
            "compression_version": "descriptor-atom-v1",
            "human_confirmed": False,
        },
    )


def descriptor_from_compact_group(
    group: CompactGroup,
    atoms_by_id: dict[AtomId, Atom],
    *,
    selected_level: Level = Level.L3_FULL,
    summaries: dict[AtomId, str] | None = None,
    summary_status: str | None = None,
    cache_risk: str = "cache_risk_unknown",
) -> BlockDescriptor:
    summaries = summaries or {}
    atoms = [atoms_by_id[atom_id] for atom_id in group.atom_ids if atom_id in atoms_by_id]
    selected_depth = level_to_depth(selected_level)
    full_tokens = sum(atom.tokens for atom in atoms)
    preview_tokens = max(
        1, min(full_tokens, sum(max(1, len(atom.summary_l1) // 4) for atom in atoms))
    )
    summary_texts = [summaries[atom.atom_id] for atom in atoms if atom.atom_id in summaries]
    summary_ready = bool(summary_texts) and len(summary_texts) == len(atoms)
    summary_tokens = sum(max(1, len(text) // 4) for text in summary_texts) if summary_ready else 0
    available_depths = [Depth.METADATA, Depth.PREVIEW, Depth.FULL, Depth.STUB, Depth.OMIT]
    if summary_ready:
        available_depths.insert(2, Depth.SUMMARY)
    return BlockDescriptor(
        block_id=group.group_id,
        title=_title_for_group(group),
        gist=group.summary_l1 or _title_for_group(group),
        kind="episode",
        position=group.position,
        token_cost_by_depth={
            "metadata": max(8, len(group.atom_ids) * 8),
            "preview": preview_tokens,
            "summary": summary_tokens,
            "full": full_tokens,
            "stub": max(8, len(group.atom_ids) * 8),
            "omit": 0,
        },
        available_depths=tuple(available_depths),
        summary_status=summary_status or ("ready" if summary_ready else "summary_missing"),
        confidence=1.0,
        protected=group.protected or any(atom.protected for atom in atoms),
        cache_risk=cache_risk,
        selected_depth=selected_depth,
        rationale=f"Selected {selected_depth.value} for deterministic compact episode.",
        provenance={
            "created_from": "rule",
            "compression_version": "descriptor-compact-v1",
            "human_confirmed": False,
        },
    )


def contract_blocks_from_atoms(
    atoms: list[Atom],
    *,
    provider_format: str,
    turn_id: str | None = None,
    summaries: dict[AtomId, str] | None = None,
    selected_levels: dict[AtomId, Level] | None = None,
    raw_available: bool = True,
) -> tuple[list[ContextBlock], list[BlockDescriptor], list[SourceRef], list[SourceSpan]]:
    summaries = summaries or {}
    selected_levels = selected_levels or {}
    blocks: list[ContextBlock] = []
    descriptors: list[BlockDescriptor] = []
    refs: list[SourceRef] = []
    spans: list[SourceSpan] = []
    for atom in atoms:
        block, atom_refs, atom_spans = context_block_from_atom(
            atom,
            provider_format=provider_format,
            turn_id=turn_id,
            raw_available=raw_available,
        )
        blocks.append(block)
        refs.extend(atom_refs)
        spans.extend(atom_spans)
        descriptors.append(
            descriptor_from_atom(
                atom,
                selected_level=selected_levels.get(atom.atom_id, Level.L3_FULL),
                summary_text=summaries.get(atom.atom_id),
            )
        )
    return blocks, descriptors, refs, spans


def unavailable_context_block(
    request_id: str,
    *,
    provider_format: str,
    turn_id: str | None = None,
) -> tuple[ContextBlock, SourceRef]:
    ref = raw_unavailable_ref(request_id, turn_id=turn_id, provider_format=provider_format)
    block = ContextBlock(
        block_id=f"blk_{request_id}_raw_unavailable",
        block_type="atomic",
        atom_ids=(),
        source_refs=(ref.source_ref_id,),
        source_spans=(),
        content_hash="",
        created_from="rule",
        provenance={"compression_version": "raw-unavailable-v1"},
        raw_state=RawState.RAW_REQUEST_UNAVAILABLE.value,
    )
    return block, ref


def _token_cost_by_depth(atom: Atom, summary_text: str | None) -> dict[str, int]:
    summary_tokens = max(1, len(summary_text) // 4) if summary_text else 0
    preview_tokens = max(1, len(atom.summary_l1) // 4) if atom.summary_l1 else 0
    return {
        "metadata": max(8, len(str(atom.kind)) // 2),
        "preview": preview_tokens,
        "summary": summary_tokens,
        "full": atom.tokens,
        "stub": max(8, len(str(atom.atom_id)) // 4),
        "omit": 0,
    }


def _title_for_atom(atom: Atom) -> str:
    return str(atom.kind).replace("_", " ").title()


def _title_for_group(group: CompactGroup) -> str:
    return str(group.kind).replace("_", " ").title()
