from __future__ import annotations

import pytest

from ctxpress.blocks.grouper import group_atoms
from ctxpress.blocks.semantic_enrichment import (
    OnlineSemanticSegmenter,
    SemanticEnrichmentScheduler,
    build_semantic_units,
    segment_content_hash,
)
from ctxpress.config import Config
from ctxpress.hitl.cards import build_context_cards
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.store.memory import MemoryStore


def _body() -> dict:
    return {
        "model": "claude-sonnet-4",
        "messages": [
            {
                "role": "user",
                "content": "HITL 需要保留 Context IDE 愿景，Fact 必须先作为候选项出现。",
            },
            {
                "role": "assistant",
                "content": "同意，Fact Candidate 需要由用户选择或确认后进入上下文。",
            },
            {"role": "user", "content": "换个问题，Summary Card 应该按语义段展示。"},
            {
                "role": "assistant",
                "content": "Summary Card 可以使用 segment summary，失败时使用 fallback。",
            },
            {"role": "user", "content": "现在请实现这部分。"},
        ],
    }


def _atoms(body: dict):
    return group_atoms(body, "anthropic", "req_sem", "sess_sem", EstimateCounter())


def test_online_segmenter_builds_exchange_units_and_current_request_segment() -> None:
    body = _body()
    atoms = _atoms(body)

    units = build_semantic_units(atoms, body)
    segments = OnlineSemanticSegmenter(clock=lambda: 10.0).segment(
        session_id="sess_sem",
        atoms=atoms,
        raw_body=body,
    )

    assert len(units) == 3
    assert [atom_id for segment in segments for atom_id in segment.atom_ids] == [
        atom.atom_id for atom in atoms
    ]
    assert segments[-1].label == "Current request"
    assert segments[-1].atom_ids == (atoms[-1].atom_id,)
    assert all(segment.provider == "rule" for segment in segments)


@pytest.mark.asyncio
async def test_semantic_enrichment_writes_segments_summaries_and_fact_candidates() -> None:
    body = _body()
    store = MemoryStore()
    scheduler = SemanticEnrichmentScheduler(
        Config(),
        provider=None,
        store=store,
        counter=EstimateCounter(),
        clock=lambda: 20.0,
    )

    segments = await scheduler.enrich_payload(
        raw_body=body,
        fmt_name="anthropic",
        request_id="req_sem",
        session_id="sess_sem",
        conversation_id=None,
        allow_llm=False,
    )

    assert store.get_segments("sess_sem") == segments
    summaries = store.list_summary_artifacts(session_id="sess_sem", status="active")
    assert len(summaries) == len(segments)
    assert all(summary.source == "rule" for summary in summaries)

    candidates = store.list_semantic_candidates(session_id="sess_sem", state="candidate")
    assert any(candidate.kind == "fact" for candidate in candidates)
    assert any("Fact" in candidate.text or "必须" in candidate.text for candidate in candidates)


@pytest.mark.asyncio
async def test_context_cards_use_segment_summary_artifact_and_candidate_fact_cards() -> None:
    body = _body()
    atoms = _atoms(body)
    store = MemoryStore()
    scheduler = SemanticEnrichmentScheduler(
        Config(),
        provider=None,
        store=store,
        counter=EstimateCounter(),
        clock=lambda: 30.0,
    )
    segments = await scheduler.enrich_payload(
        raw_body=body,
        fmt_name="anthropic",
        request_id="req_sem",
        session_id="sess_sem",
        conversation_id=None,
        allow_llm=False,
    )

    atom_by_id = {atom.atom_id: atom for atom in atoms}
    artifacts = {}
    for segment in segments:
        segment_atoms = [atom_by_id[aid] for aid in segment.atom_ids if aid in atom_by_id]
        content_hash = segment_content_hash(segment_atoms)
        rows = store.list_summary_artifacts(
            target_block_id=str(segment.segment_id),
            content_hash=content_hash,
            status="active",
        )
        artifacts[str(segment.segment_id)] = rows[0]

    cards = build_context_cards(
        request_id="req_sem",
        session_id="sess_sem",
        conversation_id=None,
        provider_format="anthropic",
        raw_body=body,
        atoms=atoms,
        compact_groups=[],
        segments=segments,
        summaries={},
        summary_statuses={},
        semantic_blocks=[],
        semantic_candidates=store.list_semantic_candidates(
            session_id="sess_sem", state="candidate"
        ),
        segment_summary_artifacts=artifacts,
        counter=EstimateCounter(),
    )

    by_collection = {collection.collection_id: collection for collection in cards.collections}
    assert by_collection["facts"].count >= 1
    assert by_collection["summaries"].count == len(segments)
    summary_card = next(card for card in cards.cards if card.kind == "segment")
    assert summary_card.summary_status == "extractive_fallback"
    assert summary_card.text_full == artifacts[summary_card.metadata["segment_id"]].summary_text
    assert (
        next(card for card in cards.cards if card.kind == "fact").metadata["trust_level"]
        == "candidate"
    )
