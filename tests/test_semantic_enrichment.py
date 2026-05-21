from __future__ import annotations

import asyncio
import json

import pytest

from ctxpress.blocks.grouper import group_atoms
from ctxpress.blocks.semantic_enrichment import (
    OnlineSemanticSegmenter,
    SemanticEnrichmentScheduler,
    _parse_compactor_json,
    build_semantic_units,
    segment_content_hash,
)
from ctxpress.blocks.summarizer import SummaryProviderResponseError
from ctxpress.config import Config
from ctxpress.hitl.cards import build_context_cards
from ctxpress.observe.events import PayloadAnalysis, RequestEnd, RequestStart
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.store.memory import MemoryStore


class FakeCompactor:
    provider = "test"
    model = "fake-compactor"

    def __init__(self, responses: list[dict]) -> None:
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, prompt: str, *, max_tokens: int = 512) -> str:
        self.calls += 1
        if not self.responses:
            return json.dumps({"summary": "LLM summary", "facts": []})
        return json.dumps(self.responses.pop(0), ensure_ascii=False)


class EmptyTextCompactor:
    provider = "deepseek"
    model = "deepseek-chat"

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, prompt: str, *, max_tokens: int = 512) -> str:
        self.calls += 1
        raise SummaryProviderResponseError("deepseek summary response contained no text")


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
    assert segments[-1].status == "provisional"
    assert all(segment.boundary_confidence >= 0 for segment in segments)
    assert all(segment.start_unit_id and segment.end_unit_id for segment in segments)


def test_online_segmenter_preserves_frozen_prefix_and_recomputes_tail() -> None:
    def body_with(count: int) -> dict:
        return {
            "model": "claude-sonnet-4",
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"换个问题 topic-{idx}: "
                        + " ".join([f"topic{idx}", "ctxpress", "HITL", "segment"] * 35)
                    ),
                }
                for idx in range(count)
            ],
        }

    first_body = body_with(12)
    first_atoms = _atoms(first_body)
    segmenter = OnlineSemanticSegmenter(clock=lambda: 50.0)
    first_segments = segmenter.segment(
        session_id="sess_sem",
        atoms=first_atoms,
        raw_body=first_body,
    )

    second_body = body_with(14)
    second_segments = segmenter.segment(
        session_id="sess_sem",
        atoms=_atoms(second_body),
        raw_body=second_body,
        existing_segments=first_segments,
    )

    assert second_segments[0].segment_id == first_segments[0].segment_id
    assert second_segments[0].status == "frozen"
    assert second_segments[-1].status == "provisional"
    assert len(second_segments) >= len(first_segments)
    assert {segment.status for segment in second_segments} <= {
        "frozen",
        "committed",
        "provisional",
    }


def test_compactor_json_parser_accepts_fenced_jsonish_object() -> None:
    parsed = _parse_compactor_json(
        """```json
        {summary: 'HITL facts should be structured', facts: [{what: 'Fact A', fact_type: 'decision',},],}
        ```"""
    )

    assert parsed["summary"] == "HITL facts should be structured"
    assert parsed["facts"][0]["what"] == "Fact A"


def test_compactor_json_parser_extracts_json_from_surrounding_text() -> None:
    parsed = _parse_compactor_json(
        'Here is the JSON:\n{"summary":"ok","facts":[]}\nHope this helps.'
    )

    assert parsed == {"summary": "ok", "facts": []}


@pytest.mark.asyncio
async def test_semantic_enrichment_without_llm_writes_summaries_but_no_fact_cards() -> None:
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
    assert [candidate for candidate in candidates if candidate.kind == "fact"] == []
    assert store.list_fact_records(session_id="sess_sem") == []


@pytest.mark.asyncio
async def test_background_request_end_enrichment_does_not_call_llm() -> None:
    body = _body()
    store = MemoryStore()
    provider = FakeCompactor([{"summary": "Should not be used.", "facts": []}])
    scheduler = SemanticEnrichmentScheduler(
        Config(),
        provider=provider,
        store=store,
        counter=EstimateCounter(),
        clock=lambda: 21.0,
    )

    scheduler.handle_event(
        RequestStart(
            request_id="req_sem",
            timestamp=1.0,
            session_id="sess_sem",
            upstream_url="https://upstream.test",
            format="anthropic",
            model="claude-sonnet-4",
            is_streaming=False,
            payload_analysis=PayloadAnalysis(
                total_tokens=100,
                system_tokens=0,
                tool_definitions_tokens=0,
                history_messages_tokens=20,
                current_message_tokens=10,
                history_message_count=1,
            ),
            raw_body=body,
        )
    )
    scheduler.handle_event(
        RequestEnd(
            request_id="req_sem",
            timestamp=2.0,
            duration_ms=10.0,
            status_code=200,
            response_text_chars=20,
        )
    )
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    summaries = store.list_summary_artifacts(session_id="sess_sem", status="active")
    assert summaries
    assert provider.calls == 0
    assert all(summary.source == "rule" for summary in summaries)
    assert store.list_fact_records(session_id="sess_sem") == []


@pytest.mark.asyncio
async def test_empty_deepseek_compactor_response_falls_back_without_fact_cards() -> None:
    body = _body()
    store = MemoryStore()
    provider = EmptyTextCompactor()
    scheduler = SemanticEnrichmentScheduler(
        Config(),
        provider=provider,
        store=store,
        counter=EstimateCounter(),
        clock=lambda: 25.0,
    )

    segments = await scheduler.enrich_payload(
        raw_body=body,
        fmt_name="anthropic",
        request_id="req_sem",
        session_id="sess_sem",
        conversation_id=None,
        allow_llm=True,
    )

    summaries = store.list_summary_artifacts(session_id="sess_sem", status="active")
    assert len(summaries) == len(segments)
    assert all(summary.source == "rule" for summary in summaries)
    assert all(summary.created_by == "ctxpress:llm_failed" for summary in summaries)
    assert store.list_fact_records(session_id="sess_sem") == []
    assert provider.calls == len(segments)


@pytest.mark.asyncio
async def test_recent_compactor_failure_is_not_retried_immediately() -> None:
    body = _body()
    store = MemoryStore()
    provider = EmptyTextCompactor()
    now = 100.0
    scheduler = SemanticEnrichmentScheduler(
        Config(),
        provider=provider,
        store=store,
        counter=EstimateCounter(),
        clock=lambda: now,
    )

    segments = await scheduler.enrich_payload(
        raw_body=body,
        fmt_name="anthropic",
        request_id="req_sem",
        session_id="sess_sem",
        conversation_id=None,
        allow_llm=True,
    )
    first_calls = provider.calls

    await scheduler.enrich_payload(
        raw_body=body,
        fmt_name="anthropic",
        request_id="req_sem_2",
        session_id="sess_sem",
        conversation_id=None,
        allow_llm=True,
    )

    assert first_calls == len(segments)
    assert provider.calls == first_calls


@pytest.mark.asyncio
async def test_context_cards_use_segment_summary_artifact_and_no_rule_fact_cards() -> None:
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
        fact_records=store.list_fact_records(session_id="sess_sem"),
        segment_summary_artifacts=artifacts,
        counter=EstimateCounter(),
    )

    by_collection = {collection.collection_id: collection for collection in cards.collections}
    assert by_collection["facts"].count == 0
    assert by_collection["summaries"].count == len(segments)
    summary_card = next(card for card in cards.cards if card.kind == "segment")
    assert summary_card.summary_status == "extractive_fallback"
    assert summary_card.text_full == artifacts[summary_card.metadata["segment_id"]].summary_text


@pytest.mark.asyncio
async def test_llm_structured_facts_become_fact_records_and_cards() -> None:
    body = _body()
    atoms = _atoms(body)
    store = MemoryStore()
    provider = FakeCompactor(
        [
            {
                "summary": "HITL facts should be LLM generated.",
                "facts": [
                    {
                        "subject": "user",
                        "verb": "requires",
                        "object": "HITL facts",
                        "what": "Fact Cards should come from structured LLM extraction.",
                        "fact_type": "constraint",
                        "confidence": 0.91,
                        "importance": 0.82,
                        "rationale": "The user explicitly rejected rule facts.",
                    }
                ],
            }
        ]
    )
    scheduler = SemanticEnrichmentScheduler(
        Config(),
        provider=provider,
        store=store,
        counter=EstimateCounter(),
        clock=lambda: 40.0,
    )
    segments = await scheduler.enrich_payload(
        raw_body=body,
        fmt_name="anthropic",
        request_id="req_sem",
        session_id="sess_sem",
        conversation_id=None,
        allow_llm=True,
    )

    facts = store.list_fact_records(session_id="sess_sem", status="candidate")
    assert provider.calls == len(segments)
    assert len(facts) == 1
    assert facts[0].source == "llm"
    assert facts[0].subject == "user"
    assert facts[0].fact_type == "constraint"

    candidates = store.list_semantic_candidates(session_id="sess_sem", state="candidate")
    assert len([candidate for candidate in candidates if candidate.kind == "fact"]) == 1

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
        semantic_candidates=candidates,
        fact_records=facts,
        counter=EstimateCounter(),
    )

    fact_card = next(card for card in cards.cards if card.kind == "fact")
    assert fact_card.text_full == "Fact Cards should come from structured LLM extraction."
    assert fact_card.metadata["fact_status"] == "candidate"
    assert fact_card.metadata["source"] == "llm"


@pytest.mark.asyncio
async def test_llm_fact_lifecycle_supersedes_older_same_key_fact() -> None:
    first_body = {
        "model": "claude-sonnet-4",
        "messages": [{"role": "user", "content": "Fact 策略：先允许 rule fallback。"}],
    }
    second_body = {
        "model": "claude-sonnet-4",
        "messages": [{"role": "user", "content": "Fact 策略更新：不允许 rule fallback。"}],
    }
    store = MemoryStore()
    provider = FakeCompactor(
        [
            {
                "summary": "Old fact policy.",
                "facts": [
                    {
                        "subject": "ctxpress",
                        "verb": "uses",
                        "object": "fact fallback",
                        "what": "ctxpress may use rule fallback for Fact Cards.",
                        "fact_type": "decision",
                        "confidence": 0.8,
                        "importance": 0.6,
                    }
                ],
            },
            {
                "summary": "New fact policy.",
                "facts": [
                    {
                        "subject": "ctxpress",
                        "verb": "uses",
                        "object": "fact fallback",
                        "what": "ctxpress must not use rule fallback for Fact Cards.",
                        "fact_type": "decision",
                        "confidence": 0.92,
                        "importance": 0.9,
                    }
                ],
            },
        ]
    )
    scheduler = SemanticEnrichmentScheduler(
        Config(),
        provider=provider,
        store=store,
        counter=EstimateCounter(),
        clock=lambda: 50.0,
    )

    await scheduler.enrich_payload(
        raw_body=first_body,
        fmt_name="anthropic",
        request_id="req_old",
        session_id="sess_sem",
        conversation_id=None,
        allow_llm=True,
    )
    await scheduler.enrich_payload(
        raw_body=second_body,
        fmt_name="anthropic",
        request_id="req_new",
        session_id="sess_sem",
        conversation_id=None,
        allow_llm=True,
    )

    superseded = store.list_fact_records(session_id="sess_sem", status="superseded")
    candidates = store.list_fact_records(session_id="sess_sem", status="candidate")
    links = store.list_fact_links(relation="supersedes")
    assert len(superseded) == 1
    assert len(candidates) == 1
    assert superseded[0].superseded_by == candidates[0].fact_id
    assert len(links) == 1
