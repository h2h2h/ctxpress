from __future__ import annotations

import asyncio

import httpx
import pytest

from ctxpress.blocks.grouper import group_atoms
from ctxpress.blocks.model import AtomKind, CompactGroup
from ctxpress.config import (
    Config,
    ContextWindowConfig,
    HitlConfig,
    HitlTriggerConfig,
    ListenConfig,
    MemoryConfig,
    UpstreamConfig,
)
from ctxpress.observe.bus import EventBus
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.proxy.hold import PendingReview
from ctxpress.proxy.server import create_app
from ctxpress.recipe.model import Level, Recipe, RecipeMetadata
from ctxpress.store.memory import MemoryStore


def _context_body() -> dict:
    return {
        "model": "claude-sonnet-4",
        "system": [
            {
                "type": "text",
                "text": "System rules.",
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "messages": [
            {"role": "user", "content": "Old context about auth tests. " * 80},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "Read",
                        "input": {"path": "src/auth.py"},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu_1",
                        "content": "def login():\n    pass",
                    }
                ],
            },
            {"role": "assistant", "content": "I found the auth file."},
            {"role": "user", "content": "Patch auth and add tests."},
        ],
    }


def _context_review(request_id: str) -> PendingReview:
    body = _context_body()
    atoms = group_atoms(body, "anthropic", request_id, "sess_hitl", EstimateCounter())
    proposed = Recipe(
        recipe_id=f"recipe:auto:{request_id}:context",
        request_id=request_id,
        conversation_id=None,
        session_id="sess_hitl",
        base_request_id=request_id,
        block_levels={atom.atom_id: Level.L3_FULL for atom in atoms},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=0.0,
            finalized_at=None,
            estimated_tokens_in=sum(atom.tokens for atom in atoms),
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )
    group_atoms_ids = (atoms[1].atom_id, atoms[3].atom_id)
    compact_group = CompactGroup(
        group_id="cg:auth",
        kind=AtomKind.ASSISTANT_MSG,
        position=1,
        atom_ids=group_atoms_ids,
        tokens=sum(atom.tokens for atom in atoms if atom.atom_id in group_atoms_ids),
        summary_l1="Auth implementation context",
        protected=False,
    )
    return PendingReview(
        request_id=request_id,
        session_id="sess_hitl",
        conversation_id=None,
        format="anthropic",
        model="claude-sonnet-4",
        proposed_recipe=proposed,
        atoms=atoms,
        compact_groups=[compact_group],
        preview={
            "total_original_tokens": sum(atom.tokens for atom in atoms),
            "total_rewritten_tokens": sum(atom.tokens for atom in atoms),
            "estimated_tokens_saved": 0,
            "changed_atoms": [],
            "per_atom_diff": [],
        },
        raw_body=body,
    )


@pytest.mark.asyncio
async def test_hitl_context_routes_compile_and_release_logical_draft() -> None:
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        context_window=ContextWindowConfig(default=12000),
        token_counter={"type": "estimate"},
        hitl=HitlConfig(enabled=True, trigger=HitlTriggerConfig(manual_hold_next=True)),
    )
    app = create_app(cfg, bus, store)
    coordinator = app.state.coordinator
    review = _context_review("ctx_route")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold(
                "ctx_route",
                "sess_hitl",
                None,
                review.proposed_recipe,
                timeout_s=5.0,
                review=review,
            )
        )
        await asyncio.sleep(0.05)

        dto_response = await ac.get("/_api/tui/hitl-context/ctx_route")
        assert dto_response.status_code == 200
        dto = dto_response.json()
        assert dto["draft"]["mode"] == "cache_safe"
        assert {row["collection_id"] for row in dto["card_collections"]} == {
            "facts",
            "summaries",
            "tools",
            "sources",
        }
        segment_card = next(card for card in dto["available_cards"] if card["kind"] == "segment")

        draft_response = await ac.post(
            "/_api/tui/hitl-context/ctx_route/draft",
            json={
                "selection": {
                    "card_id": segment_card["card_id"],
                    "card_kind": "segment",
                    "representation": "summary",
                }
            },
        )
        assert draft_response.status_code == 200
        draft = draft_response.json()["draft"]
        assert draft["selections"][0]["card_id"] == segment_card["card_id"]

        compile_response = await ac.post(
            "/_api/tui/hitl-context/ctx_route/compile",
            json={"draft": draft},
        )
        assert compile_response.status_code == 200
        compiled = compile_response.json()
        assert compiled["status"] == "warning"
        assert compiled["manifest_plan"]["insertion"] == "before_current_user"
        assert "ctxpress_selected_context" in str(compiled["preview_payload"])

        release_response = await ac.post(
            "/_api/tui/hitl-context/ctx_route/release",
            json={"draft": draft},
        )
        assert release_response.status_code == 200
        assert release_response.json()["status"] == "released"

        result = await hold_task

    assert result.metadata.source == "hitl_user"
    assert result.materialized_payload is not None
    assert "ctxpress_selected_context" in str(result.materialized_payload)


@pytest.mark.asyncio
async def test_hitl_context_routes_edit_memory_assembly_draft(tmp_path) -> None:
    from ctxpress.store.sqlite import SqliteStore

    bus = EventBus()
    store = SqliteStore(tmp_path / "hitl_memory.db")
    await _write_hitl_memory_fixture(store, session_id="sess_hitl")
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        context_window=ContextWindowConfig(default=12000),
        token_counter={"type": "estimate"},
        auto={
            "enabled": True,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_max_tokens": 1024,
            "memory_assembly_safety_margin_tokens": 0,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
        hitl=HitlConfig(
            enabled=True,
            trigger=HitlTriggerConfig(manual_hold_next=True),
            memory_builder_enabled=True,
        ),
    )
    app = create_app(cfg, bus, store)
    app.state.memory_retrieval = _FailingRetrieval()
    coordinator = app.state.coordinator
    review = _context_review("ctx_memory_route")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold(
                "ctx_memory_route",
                "sess_hitl",
                None,
                review.proposed_recipe,
                timeout_s=5.0,
                review=review,
            )
        )
        await asyncio.sleep(0.05)

        dto_response = await ac.get("/_api/tui/hitl-context/ctx_memory_route")
        assert dto_response.status_code == 200
        dto = dto_response.json()
        assert dto["available_cards"] == []
        assert dto["draft"]["selections"] == []
        assert dto["memory_index"]["state"] == "ready"

        events_response = await ac.get("/_api/tui/hitl-context/ctx_memory_route/events")
        assert events_response.status_code == 200
        events = events_response.json()
        assert events["index_state"]["state"] == "ready"
        assert [row["event_id"] for row in events["events"]] == [
            "event-hitl-memory",
            "event-hitl-memory-2",
        ]
        assert events["events"][0]["turn_count"] == 2
        assert events["events"][0]["tool_count"] == 1
        assert events["events"][0]["fact_count"] == 1

        cards_1_response = await ac.get(
            "/_api/tui/hitl-context/ctx_memory_route/events/event-hitl-memory/cards"
        )
        cards_2_response = await ac.get(
            "/_api/tui/hitl-context/ctx_memory_route/events/event-hitl-memory-2/cards"
        )
        assert cards_1_response.status_code == 200
        assert cards_2_response.status_code == 200
        cards_1 = cards_1_response.json()
        cards_2 = cards_2_response.json()
        assert cards_1["cards_by_family"]["turn_summary"]
        assert cards_1["cards_by_family"]["tool_evidence"]
        assert cards_1["cards_by_family"]["fact"]
        assert cards_2["cards_by_family"]["turn_summary"]

        turn_card = next(card for card in cards_1["cards"] if card["kind"] == "turn")
        fact_card = next(card for card in cards_2["cards"] if card["kind"] == "fact")

        draft = {
            **dto["draft"],
            "selections": [
                {
                    "selection_id": f"sel:{turn_card['card_id']}",
                    "card_id": turn_card["card_id"],
                    "card_kind": turn_card["kind"],
                    "action": "add",
                    "depth": "summary",
                    "source_refs": turn_card["source_refs"],
                },
                {
                    "selection_id": f"sel:{fact_card['card_id']}",
                    "card_id": fact_card["card_id"],
                    "card_kind": fact_card["kind"],
                    "action": "add",
                    "depth": "full",
                    "source_refs": fact_card["source_refs"],
                }
            ],
        }
        compile_response = await ac.post(
            "/_api/tui/hitl-context/ctx_memory_route/compile",
            json={"draft": draft},
        )
        assert compile_response.status_code == 200
        compiled = compile_response.json()
        assert compiled["status"] == "ok"
        assert compiled["manifest_plan"]["wrapper"] == "ctxpress_memory_context"
        assert "ctxpress_memory_context" in str(compiled["preview_payload"])
        assert len(compiled["preview_payload"]["messages"]) < len(_context_body()["messages"])
        assert "Remembered auth design" in str(compiled["preview_payload"])
        assert "Retry policy should keep auth tests deterministic" in str(
            compiled["preview_payload"]
        )
        assert next(
            result
            for result in compiled["card_results"]
            if result["card_id"] == turn_card["card_id"]
        )["physical_depth"] == "summary"

        release_response = await ac.post(
            "/_api/tui/hitl-context/ctx_memory_route/release",
            json={"draft": draft},
        )
        assert release_response.status_code == 200
        result = await hold_task

    assert result.materialized_payload is not None
    assert "ctxpress_memory_context" in str(result.materialized_payload)
    assert len(result.materialized_payload["messages"]) < len(_context_body()["messages"])
    store.close()


class _FailingRetrieval:
    async def retrieve(self, **_kwargs):
        raise AssertionError("manual HITL memory browser must not run query-time retrieval")


async def _write_hitl_memory_fixture(sqlite, *, session_id: str) -> None:
    from ctxpress.feedback.model import FactRecord
    from ctxpress.memory.embeddings import HashingEmbeddingProvider, make_embedding_record
    from ctxpress.memory.models import (
        BoundaryAnchor,
        CanonicalTurn,
        EventSummary,
        MemoryEvent,
        RawEventContextRef,
    )

    provider = HashingEmbeddingProvider()
    query_text = "Patch auth and add tests."
    vector = (await provider.embed([query_text]))[0]
    summary_ref = make_embedding_record(
        text=query_text,
        vector=vector,
        provider=provider.provider,
        model=provider.model,
    )
    anchor_ref = make_embedding_record(
        text=query_text,
        vector=vector,
        provider=provider.provider,
        model=provider.model,
    )
    turn1 = CanonicalTurn(
        turn_id="turn-hitl-memory-1",
        session_id=session_id,
        turn_index=0,
        timestamp=1.0,
        request_id="req-hitl-memory-1",
        user_text="Discuss remembered auth design",
        assistant_text="Remembered auth design: tests are required.",
        source_refs=("source:memory:hitl1",),
        content_hash="hash-hitl-memory-1",
    )
    turn2 = CanonicalTurn(
        turn_id="turn-hitl-memory-2",
        session_id=session_id,
        turn_index=1,
        timestamp=2.0,
        request_id="req-hitl-memory-2",
        user_text="Continue auth work",
        assistant_text="Use the existing auth helper before adding regressions.",
        tool_outline="tool_use Read src/auth.py\ntool_result existing auth helper",
        source_refs=("source:memory:hitl2",),
        content_hash="hash-hitl-memory-2",
    )
    turn3 = CanonicalTurn(
        turn_id="turn-hitl-memory-3",
        session_id=session_id,
        turn_index=2,
        timestamp=3.0,
        request_id="req-hitl-memory-3",
        user_text="Record retry policy constraints",
        assistant_text="Retry policy should keep auth tests deterministic.",
        source_refs=("source:memory:hitl3",),
        content_hash="hash-hitl-memory-3",
    )
    raw_ref = RawEventContextRef(
        raw_context_ref_id="rawctx-hitl-memory",
        event_id="event-hitl-memory",
        canonical_turn_ids=("turn-hitl-memory-1", "turn-hitl-memory-2"),
        source_refs=("source:memory:hitl1", "source:memory:hitl2"),
        payload_refs=("payload:req-hitl-memory-1", "payload:req-hitl-memory-2"),
    )
    raw_ref2 = RawEventContextRef(
        raw_context_ref_id="rawctx-hitl-memory-2",
        event_id="event-hitl-memory-2",
        canonical_turn_ids=("turn-hitl-memory-3",),
        source_refs=("source:memory:hitl3",),
        payload_refs=("payload:req-hitl-memory-3",),
    )
    fact1 = FactRecord(
        fact_id="fact-hitl-memory-1",
        subject="auth",
        verb="requires",
        object="tests",
        what="Auth changes require regression tests.",
        fact_type="decision",
        status="active",
        source="llm",
        confidence=0.9,
        importance=0.8,
        source_segment_id=None,
        source_turn_ids=("turn-hitl-memory-1",),
        source_refs=("source:memory:hitl1",),
        content_hash="hash-fact-hitl-memory-1",
        session_id=session_id,
    )
    fact2 = FactRecord(
        fact_id="fact-hitl-memory-2",
        subject="retry policy",
        verb="should keep",
        object="auth tests deterministic",
        what="Retry policy should keep auth tests deterministic.",
        fact_type="constraint",
        status="active",
        source="llm",
        confidence=0.9,
        importance=0.9,
        source_segment_id=None,
        source_turn_ids=("turn-hitl-memory-3",),
        source_refs=("source:memory:hitl3",),
        content_hash="hash-fact-hitl-memory-2",
        session_id=session_id,
    )
    sqlite.write_canonical_turn(turn1)
    sqlite.write_canonical_turn(turn2)
    sqlite.write_canonical_turn(turn3)
    sqlite.write_embedding_record(summary_ref)
    sqlite.write_embedding_record(anchor_ref)
    sqlite.write_event_summary(
        EventSummary(
            summary_id="summary-hitl-memory",
            event_id="event-hitl-memory",
            text="Remembered auth design: tests are required.",
            embedding_ref=summary_ref.embedding_ref,
        )
    )
    sqlite.write_event_summary(
        EventSummary(
            summary_id="summary-hitl-memory-2",
            event_id="event-hitl-memory-2",
            text="Retry policy should keep auth tests deterministic.",
        )
    )
    sqlite.write_boundary_anchor(
        BoundaryAnchor(
            boundary_anchor_id="anchor-hitl-memory",
            from_event_id=None,
            to_event_id="event-hitl-memory",
            text=query_text,
            embedding_ref=anchor_ref.embedding_ref,
        )
    )
    sqlite.write_boundary_anchor(
        BoundaryAnchor(
            boundary_anchor_id="anchor-hitl-memory-2",
            from_event_id="event-hitl-memory",
            to_event_id="event-hitl-memory-2",
            text="Retry policy constraints",
        )
    )
    sqlite.write_raw_event_context_ref(raw_ref)
    sqlite.write_raw_event_context_ref(raw_ref2)
    sqlite.write_fact_record(fact1)
    sqlite.write_fact_record(fact2)
    sqlite.write_memory_event(
        MemoryEvent(
            event_id="event-hitl-memory",
            session_id=session_id,
            conversation_id=None,
            event_index=0,
            start_turn_id="turn-hitl-memory-1",
            end_turn_id="turn-hitl-memory-2",
            start_ts=1.0,
            end_ts=2.0,
            summary_id="summary-hitl-memory",
            boundary_anchor_id="anchor-hitl-memory",
            raw_context_ref_id="rawctx-hitl-memory",
        ),
        turn_ids=("turn-hitl-memory-1", "turn-hitl-memory-2"),
    )
    sqlite.write_memory_event(
        MemoryEvent(
            event_id="event-hitl-memory-2",
            session_id=session_id,
            conversation_id=None,
            event_index=1,
            start_turn_id="turn-hitl-memory-3",
            end_turn_id="turn-hitl-memory-3",
            start_ts=3.0,
            end_ts=3.0,
            summary_id="summary-hitl-memory-2",
            boundary_anchor_id="anchor-hitl-memory-2",
            raw_context_ref_id="rawctx-hitl-memory-2",
        ),
        turn_ids=("turn-hitl-memory-3",),
    )
