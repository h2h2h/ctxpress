"""Context card read model builders for the HITL Context IDE."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from ctxpress.blocks.model import Atom, AtomKind, CompactGroup, Segment
from ctxpress.hitl.model import CardCollectionDto, ContextCardDto, LogicalContextDraft
from ctxpress.hitl.provider_graph import ToolCluster, tool_clusters_from_atoms
from ctxpress.hitl.summary_fallback import build_extractive_fallback
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.model import AtomId


@dataclass(frozen=True)
class ContextCards:
    collections: tuple[CardCollectionDto, ...]
    cards: tuple[ContextCardDto, ...]
    tool_clusters: tuple[ToolCluster, ...] = ()

    def card_by_id(self) -> dict[str, ContextCardDto]:
        return {card.card_id: card for card in self.cards}


def build_context_cards(
    *,
    request_id: str,
    session_id: str,
    conversation_id: str | None,
    provider_format: str,
    raw_body: dict | None,
    atoms: list[Atom],
    compact_groups: list[CompactGroup],
    segments: list[Segment],
    summaries: dict[AtomId, str],
    summary_statuses: dict[str, dict],
    semantic_blocks: list[object],
    counter: TokenCounter,
    draft: LogicalContextDraft | None = None,
    segment_summary_artifacts: dict[str, object] | None = None,
    semantic_candidates: list[object] | None = None,
    fact_records: list[object] | None = None,
) -> ContextCards:
    selected = {selection.card_id for selection in (draft.selections if draft else ())}
    cards: list[ContextCardDto] = []
    cards.extend(
        _fact_cards(
            semantic_blocks,
            semantic_candidates or [],
            fact_records or [],
            selected,
        )
    )
    cards.extend(
        _segment_cards(
            atoms=atoms,
            segments=segments,
            raw_body=raw_body,
            summaries=summaries,
            summary_statuses=summary_statuses,
            segment_summary_artifacts=segment_summary_artifacts or {},
            counter=counter,
            selected=selected,
        )
    )
    tool_clusters = tool_clusters_from_atoms(raw_body or {}, provider_format, atoms)
    cards.extend(_tool_cards(tool_clusters, atoms, selected))
    cards.extend(_source_cards(request_id, atoms, raw_body, selected))
    collections = collections_from_context_cards(cards)
    return ContextCards(collections=collections, cards=tuple(cards), tool_clusters=tool_clusters)


def _fact_cards(
    semantic_blocks: list[object],
    semantic_candidates: list[object],
    fact_records: list[object],
    selected: set[str],
) -> list[ContextCardDto]:
    cards: list[ContextCardDto] = []
    emitted_texts: set[str] = set()
    for fact in fact_records:
        status = str(getattr(fact, "status", ""))
        source = str(getattr(fact, "source", ""))
        if status not in {"candidate", "active", "conflict"}:
            continue
        if source not in {"llm", "human"}:
            continue
        text = str(getattr(fact, "what", "")).strip()
        if not text:
            continue
        emitted_texts.add(text.lower())
        fact_id = str(getattr(fact, "fact_id", _stable_id(text)))
        card_id = f"fact:{fact_id}"
        source_refs = tuple(str(ref) for ref in getattr(fact, "source_refs", ()) or ())
        atom_ids = tuple(str(atom_id) for atom_id in getattr(fact, "source_turn_ids", ()) or ())
        warning = "fact_conflict" if status == "conflict" else None
        cards.append(
            ContextCardDto(
                card_id=card_id,
                collection_id="facts",
                kind="fact",
                title=_clip(text, 80),
                text_preview=text,
                text_full=text,
                source_refs=source_refs,
                backing_atom_ids=atom_ids,
                tokens_full=max(1, len(text) // 4),
                state="loaded" if card_id in selected else "available",
                representation_options=("add", "remove"),
                metadata={
                    "fact_id": fact_id,
                    "fact_status": status,
                    "fact_type": str(getattr(fact, "fact_type", "")),
                    "subject": str(getattr(fact, "subject", "")),
                    "verb": str(getattr(fact, "verb", "")),
                    "object": str(getattr(fact, "object", "")),
                    "source": source,
                    "source_segment_id": str(getattr(fact, "source_segment_id", "")),
                    "confidence": getattr(fact, "confidence", None),
                    "importance": getattr(fact, "importance", None),
                    "warning": warning,
                },
            )
        )
    for block in semantic_blocks:
        block_type = str(getattr(block, "block_type", ""))
        if block_type != "fact":
            continue
        trust_level = str(getattr(block, "trust_level", ""))
        if trust_level == "system_rule":
            continue
        card_id = f"fact:{getattr(block, 'block_id', _stable_id(getattr(block, 'text', '')))}"
        text = str(getattr(block, "text", "")).strip()
        if not text:
            continue
        if text.lower() in emitted_texts:
            continue
        emitted_texts.add(text.lower())
        source_refs = tuple(str(ref) for ref in getattr(block, "source_refs", ()) or ())
        atom_ids = tuple(str(atom_id) for atom_id in getattr(block, "resolved_atom_ids", ()) or ())
        cards.append(
            ContextCardDto(
                card_id=card_id,
                collection_id="facts",
                kind="fact",
                title=_clip(text, 80),
                text_preview=text,
                text_full=text,
                source_refs=source_refs,
                backing_atom_ids=atom_ids,
                tokens_full=max(1, len(text) // 4),
                state="loaded" if card_id in selected else "available",
                representation_options=("add", "remove"),
                metadata={
                    "semantic_block_id": str(getattr(block, "block_id", "")),
                    "trust_level": str(getattr(block, "trust_level", "")),
                    "conversation_id": str(getattr(block, "conversation_id", "")),
                },
            )
        )
    for candidate in semantic_candidates:
        if str(getattr(candidate, "kind", "")) != "fact":
            continue
        if str(getattr(candidate, "state", "")) != "candidate":
            continue
        if str(getattr(candidate, "source", "")) not in {"llm", "human"}:
            continue
        text = str(getattr(candidate, "text", "")).strip()
        if not text:
            continue
        if text.lower() in emitted_texts:
            continue
        emitted_texts.add(text.lower())
        candidate_id = str(getattr(candidate, "candidate_id", _stable_id(text)))
        card_id = f"fact_candidate:{candidate_id}"
        source_refs = tuple(str(ref) for ref in getattr(candidate, "source_refs", ()) or ())
        atom_ids = tuple(
            str(atom_id) for atom_id in getattr(candidate, "resolved_atom_ids", ()) or ()
        )
        cards.append(
            ContextCardDto(
                card_id=card_id,
                collection_id="facts",
                kind="fact",
                title=_clip(text, 80),
                text_preview=text,
                text_full=text,
                source_refs=source_refs,
                backing_atom_ids=atom_ids,
                tokens_full=max(1, len(text) // 4),
                state="loaded" if card_id in selected else "available",
                representation_options=("add", "remove"),
                metadata={
                    "semantic_candidate_id": candidate_id,
                    "trust_level": "candidate",
                    "source": str(getattr(candidate, "source", "")),
                    "confidence": getattr(candidate, "confidence", None),
                    "conversation_id": str(getattr(candidate, "conversation_id", "")),
                },
            )
        )
    return cards


def _segment_cards(
    *,
    atoms: list[Atom],
    segments: list[Segment],
    raw_body: dict | None,
    summaries: dict[AtomId, str],
    summary_statuses: dict[str, dict],
    segment_summary_artifacts: dict[str, object],
    counter: TokenCounter,
    selected: set[str],
) -> list[ContextCardDto]:
    atom_by_id = {atom.atom_id: atom for atom in atoms}
    cards: list[ContextCardDto] = []
    for segment in segments:
        segment_atoms = [
            atom_by_id[atom_id] for atom_id in segment.atom_ids if atom_id in atom_by_id
        ]
        if not segment_atoms:
            continue
        if all(atom.kind in {AtomKind.SYSTEM_PROMPT, AtomKind.TOOLS_DEF} for atom in segment_atoms):
            continue
        summary_texts = [
            summaries[atom.atom_id] for atom in segment_atoms if atom.atom_id in summaries
        ]
        full_tokens = sum(atom.tokens for atom in segment_atoms)
        source_refs = tuple(_source_ref(atom) for atom in segment_atoms)
        card_id = f"segment:{segment.segment_id}"
        segment_artifact = segment_summary_artifacts.get(str(segment.segment_id))
        if segment_artifact is not None and getattr(segment_artifact, "summary_text", ""):
            text = str(getattr(segment_artifact, "summary_text", "")).strip()
            status = (
                "llm_ready"
                if str(getattr(segment_artifact, "source", "")) == "llm"
                else "extractive_fallback"
            )
            summary_tokens = counter.count_text(text)
            warning = "extractive_fallback" if status == "extractive_fallback" else None
        elif summary_texts and len(summary_texts) == len(segment_atoms):
            text = "\n".join(summary_texts)
            status = "llm_ready"
            summary_tokens = counter.count_text(text)
            warning = None
        else:
            fallback = build_extractive_fallback(
                label=segment.label,
                atoms=segment_atoms,
                raw_body=raw_body,
                counter=counter,
            )
            text = f"{fallback.topic_label}\n{fallback.text}"
            status = fallback.status
            summary_tokens = counter.count_text(text)
            warning = "extractive_fallback"
        source_statuses = [
            str(summary_statuses.get(str(atom.atom_id), {}).get("status") or "missing")
            for atom in segment_atoms
        ]
        cards.append(
            ContextCardDto(
                card_id=card_id,
                collection_id="summaries",
                kind="segment",
                title=segment.label,
                text_preview=_clip(text, 500),
                text_full=text,
                source_refs=source_refs,
                backing_atom_ids=tuple(str(atom.atom_id) for atom in segment_atoms),
                tokens_full=full_tokens,
                tokens_summary=summary_tokens,
                state="loaded" if card_id in selected else "available",
                summary_status=status,
                representation_options=("summary", "full", "remove"),
                metadata={
                    "segment_id": str(segment.segment_id),
                    "provider": segment.provider,
                    "model": segment.model,
                    "segment_status": segment.status,
                    "boundary_confidence": segment.boundary_confidence,
                    "thread_id": segment.thread_id,
                    "tokens": segment.tokens,
                    "source_summary_statuses": source_statuses,
                    "warning": warning,
                    **dict(getattr(segment, "metadata", {}) or {}),
                },
            )
        )
    return cards


def _tool_cards(
    clusters: tuple[ToolCluster, ...],
    atoms: list[Atom],
    selected: set[str],
) -> list[ContextCardDto]:
    atom_by_id = {str(atom.atom_id): atom for atom in atoms}
    cards: list[ContextCardDto] = []
    for cluster in clusters:
        cluster_atoms = [
            atom_by_id[atom_id] for atom_id in cluster.related_atom_ids if atom_id in atom_by_id
        ]
        tokens_full = sum(atom.tokens for atom in cluster_atoms)
        preview = " / ".join(atom.summary_l1 for atom in cluster_atoms if atom.summary_l1)
        cards.append(
            ContextCardDto(
                card_id=cluster.cluster_id,
                collection_id="tools",
                kind="tool_cluster",
                title=f"{cluster.tool_name} tool evidence",
                text_preview=_clip(preview or cluster.tool_name, 500),
                text_full=preview or cluster.tool_name,
                source_refs=cluster.source_refs,
                backing_atom_ids=cluster.related_atom_ids,
                tokens_full=tokens_full,
                state="loaded" if cluster.cluster_id in selected else "available",
                representation_options=("add", "remove"),
                metadata={"tool_cluster": cluster.as_dict()},
            )
        )
    return cards


def _source_cards(
    request_id: str,
    atoms: list[Atom],
    raw_body: dict | None,
    selected: set[str],
) -> list[ContextCardDto]:
    cards: list[ContextCardDto] = []
    for atom in atoms:
        for path in atom.json_paths:
            if not path.startswith("/messages/"):
                continue
            source_ref = _source_ref(atom, path)
            card_id = "source_span:" + _stable_id(f"{request_id}:{path}:{atom.content_hash}")
            text = _text_for_path(raw_body, path) or atom.summary_l1
            cards.append(
                ContextCardDto(
                    card_id=card_id,
                    collection_id="sources",
                    kind="source_span",
                    title=path,
                    text_preview=_clip(text, 500),
                    text_full=text,
                    source_refs=(source_ref,),
                    backing_atom_ids=(str(atom.atom_id),),
                    tokens_full=atom.tokens,
                    state="loaded" if card_id in selected else "available",
                    representation_options=("add", "remove", "inspect"),
                    metadata={"json_path": path, "content_hash": atom.content_hash},
                )
            )
    return cards


def collections_from_context_cards(
    cards: list[ContextCardDto] | tuple[ContextCardDto, ...],
) -> tuple[CardCollectionDto, ...]:
    configs = (
        ("facts", "facts", "Facts"),
        ("summaries", "summaries", "Summaries"),
        ("tools", "tools", "Tools"),
        ("sources", "sources", "Sources"),
    )
    result: list[CardCollectionDto] = []
    for collection_id, kind, title in configs:
        rows = [card for card in cards if card.collection_id == collection_id]
        result.append(
            CardCollectionDto(
                collection_id=collection_id,
                kind=kind,  # type: ignore[arg-type]
                title=title,
                count=len(rows),
                loaded_count=sum(1 for card in rows if card.state == "loaded"),
                issue_count=sum(
                    1
                    for card in rows
                    if card.summary_status in {"extractive_fallback", "llm_failed"}
                    or card.metadata.get("warning")
                ),
                total_tokens=sum(card.tokens_summary or card.tokens_full for card in rows),
            )
        )
    return tuple(result)


def _text_for_path(raw_body: dict | None, path: str) -> str:
    if raw_body is None:
        return ""
    current: object = raw_body
    for part in path.strip("/").split("/"):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return ""
        if current is None:
            return ""
    if isinstance(current, str):
        return current
    if isinstance(current, dict):
        content = current.get("content")
        if isinstance(content, str):
            return content
    return str(current)


def _source_ref(atom: Atom, path: str | None = None) -> str:
    return f"source:{atom.request_id}:{path or (atom.json_paths[0] if atom.json_paths else '/')}"


def _stable_id(value: object) -> str:
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]


def _clip(value: str, limit: int) -> str:
    value = " ".join(str(value or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "..."
