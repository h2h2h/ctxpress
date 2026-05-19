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
            {"role": "user", "content": "Old context about auth tests."},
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
