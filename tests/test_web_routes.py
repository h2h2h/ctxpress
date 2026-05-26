"""Tests for Web UI REST API routes and proxy catch-all regression."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from starlette.testclient import TestClient

from ctxpress.blocks.model import Segment, SegmentId
from ctxpress.blocks.summarizer import SummaryRecord
from ctxpress.config import (
    BlocksConfig,
    Config,
    ContextWindowConfig,
    HitlConfig,
    HitlTriggerConfig,
    ListenConfig,
    SummaryConfig,
    UpstreamConfig,
)
from ctxpress.memory.facts import MEMORY_FACT_FALLBACK_RATIONALE
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import (
    CacheHint,
    PayloadAnalysis,
    RequestEnd,
    RequestStart,
    TokenUsage,
)
from ctxpress.proxy.hold import PendingReview
from ctxpress.proxy.server import create_app
from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata
from ctxpress.store.memory import MemoryStore
from ctxpress.web.routes import _inspector_source_tree_for_json_value


@pytest.fixture
def client():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)
    return c, bus, store


def test_health_endpoint(client):
    c, bus, store = client
    r = c.get("/_api/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert "version" in data
    assert data["proxy_listening"] == "127.0.0.1:5757"


def test_sessions_empty(client):
    c, bus, store = client
    r = c.get("/_api/sessions")
    assert r.status_code == 200
    data = r.json()
    assert data["sessions"] == []
    assert data["total_count"] == 0


def test_sessions_with_data(client):
    c, bus, store = client
    _emit_turn(store, "r1", "sess_abc", model="claude-sonnet-4")

    r = c.get("/_api/sessions")
    data = r.json()
    assert data["total_count"] == 1
    s = data["sessions"][0]
    assert s["session_id"] == "sess_abc"
    assert s["turn_count"] == 1
    assert s["model"] == "claude-sonnet-4"
    assert s["last_turn"] is not None
    assert s["last_turn"]["input_tokens"] == 100


def test_turns_for_session(client):
    c, bus, store = client
    _emit_turn(store, "r1", "sess_abc")

    r = c.get("/_api/sessions/sess_abc/turns")
    assert r.status_code == 200
    data = r.json()
    assert data["session_id"] == "sess_abc"
    assert len(data["turns"]) == 1
    t = data["turns"][0]
    assert t["turn_id"] == "r1"
    assert t["model"] == "claude-sonnet-4"
    assert t["status_code"] == 200


def test_turns_session_not_found(client):
    c, bus, store = client
    r = c.get("/_api/sessions/nonexistent/turns")
    assert r.status_code == 404


def test_turns_pagination_limit(client):
    c, bus, store = client
    for i in range(10):
        _emit_turn(store, f"r_{i}", "sess_pag", model="m")

    r = c.get("/_api/sessions/sess_pag/turns?limit=3")
    data = r.json()
    assert len(data["turns"]) == 3
    assert data["has_more"] is True
    indices = [t["turn_index"] for t in data["turns"]]
    assert indices == [7, 8, 9]


def test_turns_pagination_before(client):
    c, bus, store = client
    for i in range(10):
        _emit_turn(store, f"r_b_{i}", "sess_before", model="m")

    r = c.get("/_api/sessions/sess_before/turns?before=7&limit=3")
    data = r.json()
    assert len(data["turns"]) == 3
    indices = [t["turn_index"] for t in data["turns"]]
    assert max(indices) < 7
    assert data["has_more"] is True
    assert data["next_before"] == min(indices)


def test_turns_pagination_no_more(client):
    c, bus, store = client
    for i in range(3):
        _emit_turn(store, f"r_nm_{i}", "sess_nomore", model="m")

    r = c.get("/_api/sessions/sess_nomore/turns?limit=50")
    data = r.json()
    assert len(data["turns"]) == 3
    assert data["has_more"] is False
    assert "next_before" not in data


def test_turn_detail(client):
    c, bus, store = client
    _emit_turn(store, "r1", "sess_abc")

    r = c.get("/_api/turns/r1")
    assert r.status_code == 200
    data = r.json()
    assert data["turn_id"] == "r1"
    assert data["session_id"] == "sess_abc"
    assert data["stream"] is True
    assert "analysis" in data
    assert data["analysis"]["total_tokens"] == 500
    assert "budget" in data
    b = data["budget"]
    assert b["used_tokens"] == 100
    assert b["context_window"] == 200_000
    assert b["used_source"] == "provider_usage"
    assert b["context_window_source"] == "model_heuristic"
    assert data["analysis"]["is_estimate"] is True


def test_turn_detail_not_found(client):
    c, bus, store = client
    r = c.get("/_api/turns/nonexistent")
    assert r.status_code == 404


def test_turn_messages(client):
    c, bus, store = client
    _emit_turn(store, "r1", "sess_abc")

    r = c.get("/_api/turns/r1/messages")
    assert r.status_code == 200
    data = r.json()
    assert data["turn_id"] == "r1"
    assert "metadata" in data
    assert data["metadata"]["format"] == "anthropic"
    assert data["metadata"]["model"] == "claude-sonnet-4"
    assert "system" in data
    assert "tools" in data
    assert "messages" in data
    assert "raw_request" in data
    assert "applied_recipe" not in data
    assert "rewritten_request" not in data


def test_turn_messages_not_found(client):
    c, bus, store = client
    r = c.get("/_api/turns/nonexistent/messages")
    assert r.status_code == 404


def _inspector_rewrite_raw() -> dict:
    return {
        "model": "claude-sonnet-4",
        "max_tokens": 1024,
        "system": "You are helpful.",
        "messages": [
            {"role": "user", "content": "older question"},
            {"role": "assistant", "content": "A" * 1200},
            {"role": "user", "content": "another older question"},
            {"role": "assistant", "content": "B" * 1200},
            {"role": "user", "content": "current request"},
        ],
    }


def _anthropic_tool_linkage_raw() -> dict:
    return {
        "model": "claude-sonnet-4",
        "max_tokens": 1024,
        "system": "You are helpful.",
        "messages": [
            {"role": "user", "content": "list the files"},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "I will inspect the workspace."},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "bash",
                        "input": {"cmd": "ls"},
                    },
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": "README.md",
                    },
                ],
            },
            {"role": "user", "content": "now summarize"},
        ],
    }


def _recipe_for_inspector(raw: dict, request_id: str, session_id: str, apply_status: str) -> Recipe:
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.observe.tokens import build_counter
    from ctxpress.recipe.apply import apply_recipe

    counter = build_counter("estimate")
    atoms = group_atoms(raw, "anthropic", request_id, session_id, counter)
    targets = [a for a in atoms if "/messages/1" in a.json_paths or "/messages/3" in a.json_paths]
    assert len(targets) == 2

    levels = {a.atom_id: Level.L0_METADATA for a in targets}
    result = apply_recipe(raw, "anthropic", atoms, levels, set(), counter)
    return Recipe(
        recipe_id=f"recipe:hitl_user:{request_id}:test",
        request_id=request_id,
        conversation_id=None,
        session_id=session_id,
        base_request_id=request_id,
        block_levels=levels,
        metadata=RecipeMetadata(
            source="hitl_user",
            proposed_at=100.0,
            finalized_at=101.0,
            estimated_tokens_in=result.rewritten_tokens,
            estimated_tokens_saved=result.estimated_tokens_saved,
            apply_status=apply_status,
        ),
        pinned_atoms=set(),
        operations=[],
    )


def test_turn_messages_includes_applied_recipe_and_rewritten_request():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    request_id = "inspect_applied"
    session_id = "sess_inspect"
    _emit_turn_with_raw(
        store, request_id, session_id, raw, fmt="anthropic", model="claude-sonnet-4"
    )
    recipe = _recipe_for_inspector(raw, request_id, session_id, "applied")
    store.get_recipe_for_request = lambda rid: recipe if rid == request_id else None

    r = c.get(f"/_api/turns/{request_id}/messages")
    assert r.status_code == 200
    data = r.json()

    applied = data["applied_recipe"]
    assert applied["recipe_id"] == recipe.recipe_id
    assert applied["source"] == "hitl_user"
    assert applied["apply_status"] == "applied"
    assert len(applied["changed_atoms"]) == 2
    assert applied["estimated_tokens_saved"] > 0

    assert data["raw_request"]["messages"][1]["content"] == "A" * 1200
    assert data["rewritten_request"]["messages"][1]["content"].startswith("[ctxpress metadata:")
    assert data["rewritten_request"]["messages"][3]["content"].startswith("[ctxpress metadata:")
    assert data["rewritten_view"]["messages"][1]["content"].startswith("[ctxpress metadata:")

    diff_by_message = {d["message_index"]: d for d in data["message_diffs"]}
    rewritten_messages = {m["index"]: m for m in data["rewritten_view"]["messages"]}
    assert diff_by_message[1]["level"] == "L0_METADATA"
    assert diff_by_message[1]["changed"] is True
    assert rewritten_messages[1]["tokens"] == diff_by_message[1]["rewritten_tokens"]
    assert rewritten_messages[1]["tokens"] < diff_by_message[1]["original_tokens"]
    assert diff_by_message[3]["level"] == "L0_METADATA"
    assert data["rewrite_diff"]["estimated_tokens_saved"] > 0


def test_turn_messages_fallback_transparent_does_not_claim_rewritten_sent():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    request_id = "inspect_fallback"
    session_id = "sess_fallback"
    _emit_turn_with_raw(
        store, request_id, session_id, raw, fmt="anthropic", model="claude-sonnet-4"
    )
    recipe = _recipe_for_inspector(raw, request_id, session_id, "fallback_transparent")
    store.get_recipe_for_request = lambda rid: recipe if rid == request_id else None

    r = c.get(f"/_api/turns/{request_id}/messages")
    assert r.status_code == 200
    data = r.json()

    assert data["applied_recipe"]["apply_status"] == "fallback_transparent"
    assert data["applied_recipe"]["changed_atoms"] == []
    assert data["rewritten_request"] is None
    assert data["rewritten_view"] is None
    assert data["rewrite_diff"] is None
    assert data["message_diffs"] == []
    assert data["raw_request"]["messages"][1]["content"] == "A" * 1200


def test_full_inspector_memory_store():
    bus = EventBus()
    mem = MemoryStore()
    bus.add_callback(mem.handle)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, mem)
    c = TestClient(app, raise_server_exceptions=False)

    c.post(
        "/v1/messages",
        json={
            "model": "claude-sonnet-4",
            "system": [
                {
                    "type": "text",
                    "text": "You are helpful.",
                    "cache_control": {"type": "ephemeral"},
                },
            ],
            "tools": [
                {
                    "name": "bash",
                    "description": "Run a command",
                    "input_schema": {"type": "object", "properties": {"cmd": {"type": "string"}}},
                },
                {
                    "name": "mcp__read_file",
                    "description": "Read file via MCP",
                    "input_schema": {"type": "object", "properties": {}},
                },
            ],
            "messages": [
                {"role": "user", "content": "hello"},
                {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "Let me check"},
                        {"type": "tool_use", "id": "tu1", "name": "bash", "input": {"cmd": "ls"}},
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "tu1", "content": "file.txt"},
                    ],
                },
                {"role": "user", "content": "now what?"},
            ],
            "max_tokens": 16,
        },
    )

    tid = _latest_turn_id(mem)
    r = c.get(f"/_api/turns/{tid}/messages")
    assert r.status_code == 200
    data = r.json()

    assert "metadata" in data
    assert data["metadata"]["format"] == "anthropic"
    assert data["metadata"]["model"] == "claude-sonnet-4"

    sys = data["system"]
    assert sys["tokens"] > 0
    assert len(sys["blocks"]) == 1
    assert sys["blocks"][0]["text"] == "You are helpful."
    assert sys["blocks"][0]["cache_control"] is True
    assert "raw" in sys["blocks"][0]

    tools = data["tools"]
    assert len(tools) == 2
    assert tools[0]["name"] == "bash"
    assert tools[0]["tokens"] > 0
    assert "raw" in tools[0]
    assert tools[1]["name"] == "mcp__read_file"
    assert tools[1]["is_mcp"] is True

    msgs = data["messages"]
    assert len(msgs) == 4
    assert msgs[0]["role"] == "user"
    assert msgs[0]["content"] == "hello"
    assert msgs[1]["role"] == "assistant"
    assert len(msgs[1]["blocks"]) == 2
    assert any(b.get("type") == "tool_use" for b in msgs[1]["blocks"])
    assert msgs[2]["role"] == "user"
    assert any(b.get("type") == "tool_result" for b in msgs[2]["blocks"])
    assert data["current_message_index"] == 3

    raw = data["raw_request"]
    assert raw is not None
    assert raw["model"] == "claude-sonnet-4"
    assert (
        any(
            k.lower() in ("authorization", "x-api-key", "api-key")
            for k in {**raw, **{str(k2): "" for k2 in raw}}
        )
        is False
    )


def test_full_inspector_no_raw_body():
    bus = EventBus()
    mem = MemoryStore()
    _emit_turn(mem, "r1", "s1")
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, mem)
    c = TestClient(app, raise_server_exceptions=False)

    r = c.get("/_api/turns/r1/messages")
    assert r.status_code == 200
    data = r.json()
    assert data["system"]["blocks"] == []
    assert data["tools"] == []
    assert data["messages"] == []
    assert data["raw_request"] is None


def test_turn_context_inspector_raw_unavailable_state():
    bus = EventBus()
    mem = MemoryStore()
    _emit_turn(mem, "r1", "s1")
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, mem)
    c = TestClient(app, raise_server_exceptions=False)

    r = c.get("/_api/turns/r1/inspector")

    assert r.status_code == 200
    data = r.json()
    assert data["raw_state"] == "raw_request_unavailable"
    assert data["wire_view"]["messages"] == []
    assert data["rewrite_view"]["rewrite_state"] == "none"
    assert data["block_overlay"]["state"] == "raw_request_unavailable"


def test_turn_context_inspector_forwarded_payload_from_record():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    request_id = "r_forwarded"
    session_id = "s_forwarded"
    raw = {"model": "claude-sonnet-4", "messages": [{"role": "user", "content": "raw"}]}
    forwarded = {
        "model": "claude-sonnet-4",
        "messages": [{"role": "user", "content": "actual forwarded payload"}],
    }
    _emit_turn_with_raw(store, request_id, session_id, raw, fmt="anthropic")
    store.write_forwarded_payload(
        request_id=request_id,
        session_id=session_id,
        provider_format="anthropic",
        payload=forwarded,
        body_bytes=256,
        payload_hash="sha256:forwarded",
        source="auto_memory",
        created_at=12.0,
    )

    r = c.get(f"/_api/turns/{request_id}/inspector")

    assert r.status_code == 200
    view = r.json()["forwarded_payload_view"]
    assert view["state"] == "recorded"
    assert view["source"] == "auto_memory"
    assert view["exact"] is True
    assert view["body_bytes"] == 256
    assert view["payload_hash"] == "sha256:forwarded"
    assert view["payload"]["messages"][0]["content"] == "actual forwarded payload"


def test_turn_context_inspector_rewrite_and_block_overlay():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    request_id = "inspect_contract"
    session_id = "sess_contract"
    _emit_turn_with_raw(
        store, request_id, session_id, raw, fmt="anthropic", model="claude-sonnet-4"
    )
    recipe = _recipe_for_inspector(raw, request_id, session_id, "applied")
    store.get_recipe_for_request = lambda rid: recipe if rid == request_id else None

    r = c.get(f"/_api/turns/{request_id}/inspector")

    assert r.status_code == 200
    data = r.json()
    assert data["raw_state"] == "available"
    assert data["wire_view"]["messages"]
    assert data["block_overlay"]["view_mode"] == "atomic"
    assert data["block_overlay"]["blocks"]
    block = next(item for item in data["block_overlay"]["blocks"] if item["source_span_details"])
    span = block["source_span_details"][0]
    assert block["resolved_atom_ids"]
    assert span["json_path"].startswith(("/messages", "/system", "/tools"))
    assert span["preview"]
    assert span["source_text"]
    assert span["source_text_available"] is True
    changed_atom_ids = {str(atom_id) for atom_id in recipe.block_levels}
    changed_block = next(
        item
        for item in data["block_overlay"]["blocks"]
        if changed_atom_ids.intersection(item["resolved_atom_ids"])
    )
    changed_span = changed_block["source_span_details"][0]
    assert "[ctxpress metadata:" in changed_span["source_text"]
    assert "A" * 1200 not in changed_span["source_text"]
    assert "B" * 1200 not in changed_span["source_text"]
    assert changed_span["source_text_origin"] == "rewritten"
    assert ("A" * 1200 in changed_span["original_source_text"]) or (
        "B" * 1200 in changed_span["original_source_text"]
    )
    assert changed_span["original_source_text_available"] is True
    assert data["rewrite_view"]["rewrite_state"] == "rewritten"
    assert data["rewrite_view"]["changed_blocks"]


def test_turn_context_inspector_pipeline_trace_from_materialized_payload():
    from ctxpress.feedback.model import FactRecord
    from ctxpress.memory.models import (
        BoundaryAnchor,
        CanonicalTurn,
        EventSummary,
        MemoryEvent,
        RawEventContextRef,
    )

    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
        memory={"enabled": True, "run_after_turns": 2},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    request_id = "inspect_pipeline"
    session_id = "sess_pipeline"
    _emit_turn_with_raw(
        store, request_id, session_id, raw, fmt="anthropic", model="claude-sonnet-4"
    )
    canonical = CanonicalTurn(
        turn_id=request_id,
        session_id=session_id,
        turn_index=2,
        timestamp=1.0,
        request_id=request_id,
        user_text="current request",
        assistant_text="ok",
        source_refs=(f"source:{request_id}:/messages/4",),
        content_hash="hash-canonical",
    )
    history_duplicate = CanonicalTurn(
        turn_id="hist-duplicate",
        session_id=session_id,
        turn_index=0,
        timestamp=1.0,
        request_id="hist-duplicate",
        user_text="prior request",
        assistant_text="prior answer",
        source_refs=("source:history:/messages/0",),
        content_hash="hash-history-duplicate",
        metadata={"history_sync": True},
    )
    event_turn_1 = CanonicalTurn(
        turn_id="turn-1",
        session_id=session_id,
        turn_index=1,
        timestamp=2.0,
        request_id="turn-1",
        user_text="prior request",
        assistant_text="prior answer",
        source_refs=("source:turn-1:/messages/0",),
        content_hash="hash-turn-1",
    )
    event_turn_2 = CanonicalTurn(
        turn_id="turn-2",
        session_id=session_id,
        turn_index=3,
        timestamp=3.0,
        request_id="turn-2",
        user_text="next request",
        assistant_text="next answer",
        source_refs=("source:turn-2:/messages/2",),
        content_hash="hash-turn-2",
    )
    event = MemoryEvent(
        event_id="event-pipeline",
        session_id=session_id,
        conversation_id=None,
        event_index=1,
        start_turn_id="turn-1",
        end_turn_id="turn-2",
        status="closed",
        summary_id="summary-pipeline",
        boundary_anchor_id="anchor-pipeline",
        raw_context_ref_id="rawctx-pipeline",
    )
    summary = EventSummary(
        summary_id="summary-pipeline",
        event_id="event-pipeline",
        text="Pipeline event summary.",
        keywords=("pipeline", "memory"),
        summary_status="ready",
    )
    anchor = BoundaryAnchor(
        boundary_anchor_id="anchor-pipeline",
        from_event_id=None,
        to_event_id="event-pipeline",
        text="Shifted into pipeline debugging.",
        boundary_turn_ids=("turn-1",),
    )
    raw_ref = RawEventContextRef(
        raw_context_ref_id="rawctx-pipeline",
        event_id="event-pipeline",
        canonical_turn_ids=("hist-duplicate", "turn-1", "turn-2"),
        source_refs=("source:turn-1:/messages/0",),
        atom_ids=("atom:turn-1",),
        payload_refs=("payload:req-1",),
    )
    fact = FactRecord(
        fact_id="fact-pipeline",
        subject="ctxpress",
        verb="shows",
        object="memory event facts",
        what="Pipeline Inspector shows MemoryEvent facts in a nested tree.",
        fact_type="decision",
        status="active",
        source="llm",
        confidence=0.9,
        importance=0.8,
        source_segment_id=None,
        source_turn_ids=("turn-1",),
        source_refs=("source:turn-1:/messages/0",),
        content_hash="hash-fact-pipeline",
        rationale=MEMORY_FACT_FALLBACK_RATIONALE,
        session_id=session_id,
    )
    materialized = _pipeline_materialized_record(request_id)
    turns_by_id = {
        turn.turn_id: turn
        for turn in (canonical, history_duplicate, event_turn_1, event_turn_2)
    }
    store.get_canonical_turn = lambda turn_id: turns_by_id.get(turn_id)
    store.list_canonical_turns = (
        lambda sid: list(turns_by_id.values()) if sid == session_id else []
    )
    store.list_memory_events = lambda sid: [event] if sid == session_id else []
    store.list_memory_event_turn_ids = (
        lambda eid: ("hist-duplicate", "turn-1", "turn-2")
        if eid == "event-pipeline"
        else ()
    )
    store.get_event_summary = lambda sid: summary if sid == "summary-pipeline" else None
    store.get_boundary_anchor = lambda aid: anchor if aid == "anchor-pipeline" else None
    store.get_raw_event_context_ref = (
        lambda rid: raw_ref if rid == "rawctx-pipeline" else None
    )
    store.list_fact_records = (
        lambda session_id=None, **kwargs: [fact] if session_id == "sess_pipeline" else []
    )
    store.list_materialized_payload_records = (
        lambda request_id=None, session_id=None, limit=10: [materialized]
    )
    store.list_assembly_plan_records = lambda request_id=None, session_id=None, limit=10: []

    r = c.get(f"/_api/turns/{request_id}/inspector")

    assert r.status_code == 200
    data = r.json()
    trace = data["pipeline_trace"]
    assert [stage["stage"] for stage in trace["stages"]] == [
        "canonicalization",
        "memory",
        "retrieval",
        "add_memory",
        "assembly",
        "materialization",
    ]
    assert trace["canonicalization"]["source"] == "store"
    assert trace["memory"]["ready_event_count"] == 1
    assert trace["memory"]["events"][0]["turn_ids"] == ["turn-1", "turn-2"]
    assert trace["memory"]["events"][0]["summary"]["text"] == "Pipeline event summary."
    assert trace["memory"]["events"][0]["boundary_anchor"]["text"] == (
        "Shifted into pipeline debugging."
    )
    assert trace["memory"]["events"][0]["raw_context"]["canonical_turn_ids"] == [
        "turn-1",
        "turn-2",
    ]
    assert trace["memory"]["events"][0]["raw_context"]["atom_ids"] == ["atom:turn-1"]
    assert trace["memory"]["events"][0]["facts"][0]["fact_id"] == "fact-pipeline"
    assert trace["memory"]["events"][0]["facts"][0]["fallback"] is True
    assert trace["memory"]["events"][0]["facts"][0]["consolidation"] == "fallback"
    assert trace["retrieval"]["candidate_card_count"] == 1
    assert trace["retrieval"]["retrieved_turn_count"] == 1
    assert trace["retrieval"]["event_recall"][0]["event_id"] == "event-pipeline"
    assert trace["retrieval"]["turn_rerank"][0]["turn_id"] == "turn-1"
    assert trace["retrieval"]["card_projection"]["projection"] == "memory_turn_assets_v1"
    assert trace["retrieval"]["trace"]["fusion_alpha"] == 0.7
    assert trace["add_memory"]["status"] == "unavailable"
    assert trace["add_memory"]["reason"] == "add_memory_trace_missing"
    assert trace["assembly"]["selected_item_count"] == 1
    assert trace["assembly"]["items"][0]["depth"] == "summary"
    assert trace["assembly"]["items"][0]["origin_event_id"] == "event-pipeline"
    assert trace["assembly"]["items"][0]["backing_turn_ids"] == ["turn-1"]
    assert trace["materialization"]["manifest_plan"]["wrapper"] == "ctxpress_memory_context"
    assert trace["materialization"]["materialization_strategy"] == "replacement"
    assert trace["materialization"]["replacement"]["strategy"] == "replacement"
    assert trace["materialization"]["internal_detail_tools"]["enabled"] is True
    forwarded = data["forwarded_payload_view"]
    assert forwarded["state"] == "recovered"
    assert forwarded["source"] == "materialized_payload"
    assert forwarded["payload"]["messages"][0]["content"] == "<ctxpress_memory_context>"


def test_turn_context_inspector_mounts_open_event_facts_on_turns():
    from ctxpress.feedback.model import FactRecord
    from ctxpress.memory.models import (
        CanonicalTurn,
        EventSummary,
        MemoryEvent,
        RawEventContextRef,
    )

    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
        memory={"enabled": True, "run_after_turns": 2},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    request_id = "inspect_open_pipeline"
    session_id = "sess_open_pipeline"
    _emit_turn_with_raw(
        store, request_id, session_id, raw, fmt="anthropic", model="claude-sonnet-4"
    )
    turn = CanonicalTurn(
        turn_id="turn-open",
        session_id=session_id,
        turn_index=3,
        timestamp=1.0,
        request_id=request_id,
        user_text="current open turn",
        assistant_text="candidate fact extracted",
        source_refs=(f"source:{request_id}:/messages/4",),
        content_hash="hash-open-turn",
    )
    event = MemoryEvent(
        event_id="event-open",
        session_id=session_id,
        conversation_id=None,
        event_index=1,
        start_turn_id="turn-open",
        end_turn_id="turn-open",
        status="open",
        summary_id="summary-open",
        raw_context_ref_id="rawctx-open",
    )
    summary = EventSummary(
        summary_id="summary-open",
        event_id="event-open",
        text="Open event summary.",
        keywords=("open",),
        summary_status="ready",
    )
    raw_ref = RawEventContextRef(
        raw_context_ref_id="rawctx-open",
        event_id="event-open",
        canonical_turn_ids=("turn-open",),
        source_refs=(f"source:{request_id}:/messages/4",),
    )
    fact = FactRecord(
        fact_id="fact-open-candidate",
        subject="ctxpress",
        verb="shows",
        object="open turn facts",
        what="Open MemoryEvent facts stay attached to their source turn.",
        fact_type="memory",
        status="candidate",
        source="llm",
        confidence=0.74,
        importance=0.48,
        source_segment_id=None,
        source_turn_ids=("turn-open",),
        source_refs=(f"source:{request_id}:/messages/4",),
        content_hash="hash-open-turn",
        session_id=session_id,
    )
    store.write_fact_record(fact)
    store.get_canonical_turn = lambda turn_id: turn if turn_id == "turn-open" else None
    store.list_canonical_turns = lambda sid: [turn] if sid == session_id else []
    store.list_memory_events = lambda sid: [event] if sid == session_id else []
    store.list_memory_event_turn_ids = (
        lambda event_id: ("turn-open",) if event_id == "event-open" else ()
    )
    store.get_event_summary = lambda summary_id: summary if summary_id == "summary-open" else None
    store.get_raw_event_context_ref = (
        lambda ref_id: raw_ref if ref_id == "rawctx-open" else None
    )

    r = c.get(f"/_api/turns/{request_id}/inspector")

    assert r.status_code == 200
    event_trace = r.json()["pipeline_trace"]["memory"]["events"][0]
    assert event_trace["status"] == "open"
    assert event_trace["facts"] == []
    assert event_trace["turns"][0]["facts"][0]["fact_id"] == "fact-open-candidate"


def test_turn_context_inspector_reads_assembly_plan_from_fallback_trace():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
        memory={"enabled": True, "run_after_turns": 2},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    request_id = "inspect_fallback_trace"
    session_id = "sess_fallback_trace"
    _emit_turn_with_raw(
        store, request_id, session_id, raw, fmt="anthropic", model="claude-sonnet-4"
    )
    materialized = _pipeline_materialized_record(request_id)
    metadata = materialized["metadata"]
    assembly_plan = metadata.pop("assembly_plan")
    candidate_set = metadata.pop("candidate_set")
    metadata["trace"] = {
        "retrieval": candidate_set["retrieval_trace"],
        "candidate_card_count": len(candidate_set["candidate_cards"]),
        "assembly_plan": assembly_plan,
        "fallback_reason": "memory_assembly_no_selected_cards",
    }
    materialized["fallback"] = {
        "state": "fallback_transparent",
        "reason": "memory_assembly_no_selected_cards",
        "fallback_payload_hash": "sha256:raw:fallback",
    }
    store.list_materialized_payload_records = (
        lambda request_id=None, session_id=None, limit=10: [materialized]
    )
    store.list_assembly_plan_records = lambda request_id=None, session_id=None, limit=10: []

    r = c.get(f"/_api/turns/{request_id}/inspector")

    assert r.status_code == 200
    trace = r.json()["pipeline_trace"]
    assert trace["retrieval"]["status"] == "available"
    assert trace["retrieval"]["fallback_reason"] is None
    assert trace["retrieval"]["candidate_card_count"] == 1
    assert trace["assembly"]["plan_id"] == f"assembly:{request_id}"
    assert trace["assembly"]["selected_item_count"] == 1
    assert trace["assembly"]["items"][0]["card_id"] == "event:pipeline"
    assert trace["materialization"]["fallback"]["reason"] == "memory_assembly_no_selected_cards"


def _pipeline_materialized_record(request_id: str) -> dict:
    assembly_plan = {
        "plan_id": f"assembly:{request_id}",
        "request_id": request_id,
        "mode": "auto",
        "budget": {"context_window": 12000, "available_tokens": 1000},
        "items": [
            {
                "card_id": "event:pipeline",
                "card_kind": "event",
                "depth": "summary",
                "placement": "manifest",
                "token_cost": 24,
                "reason": "selected by greedy budget",
            },
            {
                "card_id": "tool_cluster:pipeline",
                "card_kind": "tool_cluster",
                "depth": "omit",
                "placement": "omit",
                "token_cost": 0,
                "reason": "omitted by budget",
            },
        ],
        "decision_trace": [{"card_id": "event:pipeline", "selected_depth": "summary"}],
    }
    candidate_set = {
        "request_id": request_id,
        "query_text_hash": "hash-query",
        "query_embedding_model": "hashing:test",
        "retrieved_events": [
            {
                "event_id": "event-pipeline",
                "rank": 1,
                "event_score": 0.91,
                "score_boundary": 0.8,
                "score_summary": 0.95,
            }
        ],
        "retrieved_turns": [
            {
                "turn_id": "turn-1",
                "event_id": "event-pipeline",
                "rank": 1,
                "turn_score": 0.88,
                "parent_event_score": 0.91,
                "semantic_score": 0.72,
                "lexical_score": 0.4,
                "evidence_score": 0.3,
                "score_breakdown": {"rrf": 0.88},
            }
        ],
        "candidate_cards": [
            {
                "card_id": "event:pipeline",
                "card_kind": "event",
                "origin_event_id": "event-pipeline",
                "retrieval_score": 0.91,
                "available_depths": ["full", "summary", "preview", "stub", "omit"],
                "backing_turn_ids": ["turn-1"],
                "provenance": {"projection": "turn", "turn_id": "turn-1"},
            }
        ],
        "retrieval_trace": {
            "query_text_hash": "hash-query",
            "query_embedding_model": "hashing:test",
            "anchor_top_k": 10,
            "expansion_window": 3,
            "fusion_alpha": 0.7,
            "event_scores": [
                {
                    "event_id": "event-pipeline",
                    "rank": 1,
                    "event_score": 0.91,
                    "score_boundary": 0.8,
                    "score_summary": 0.95,
                }
            ],
            "turn_scores": [
                {
                    "turn_id": "turn-1",
                    "event_id": "event-pipeline",
                    "rank": 1,
                    "turn_score": 0.88,
                    "parent_event_score": 0.91,
                    "semantic_score": 0.72,
                    "lexical_score": 0.4,
                    "evidence_score": 0.3,
                    "score_breakdown": {"rrf": 0.88},
                }
            ],
            "fallback_reason": None,
        },
        "metadata": {"source": "es_mem_coarse_to_fine", "card_projection": "memory_turn_assets_v1"},
    }
    return {
        "materialized_payload_id": "mat-pipeline",
        "plan_id": f"assembly:{request_id}",
        "request_id": request_id,
        "provider_format": "anthropic",
        "payload": {"messages": [{"role": "user", "content": "<ctxpress_memory_context>"}]},
        "token_estimate": 512,
        "plan_hash": "sha256:plan:pipeline",
        "original_payload_hash": "sha256:raw:pipeline",
        "materialized_payload_hash": "sha256:mat:pipeline",
        "cache_prefix_hash": None,
        "changed_paths": ["/messages"],
        "changed_blocks": ["event:pipeline"],
        "omitted_refs": [],
        "diff_summary": {
            "original_tokens": 500,
            "materialized_tokens": 512,
            "estimated_tokens_saved": 0,
        },
        "validation": {"status": "ok", "errors": []},
        "fallback": {"state": "none", "reason": None},
        "metadata": {
            "generated_by": "auto_memory",
            "materialization_strategy": "replacement",
            "candidate_set": candidate_set,
            "assembly_plan": assembly_plan,
            "manifest_plan": {"wrapper": "ctxpress_memory_context", "sections": []},
            "mandatory_policy": {"recent_complete_turns": 1},
            "mandatory_message_indices": [0],
            "materialized_message_indices": [0, 2],
            "trace": {
                "auto_context_state": {
                    "state": "context_assembly",
                    "reason": "token_pressure",
                },
                "internal_detail_tools": {
                    "enabled": True,
                    "tool_names": ["ctxpress_list_turn"],
                    "turn_count": 1,
                    "event_count": 1,
                    "large_history": False,
                },
                "materialization_strategy": "replacement",
            },
        },
    }


def test_inspector_source_tree_extracts_tool_names():
    tree = _inspector_source_tree_for_json_value(
        [
            {
                "type": "function",
                "function": {
                    "name": "question",
                    "description": "Ask the user questions during execution.",
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "bash",
                    "description": "Execute shell commands.",
                },
            },
        ]
    )

    assert tree == [
        {
            "label": "tools",
            "children": [
                {"label": "question", "description": "Ask the user questions during execution."},
                {"label": "bash", "description": "Execute shell commands."},
            ],
        }
    ]


def test_tui_dto_endpoints_for_completed_turn():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    _emit_turn_with_raw(store, "req_tui", "sess_tui", raw, fmt="anthropic", model="claude-sonnet-4")

    overview = c.get("/_api/tui/overview")
    assert overview.status_code == 200
    assert overview.json()["proxy"]["status"] == "running"

    cache = c.get("/_api/tui/context-cache")
    assert cache.status_code == 200
    assert cache.json()["window"]["used_tokens"] > 0

    reqs = c.get("/_api/tui/requests")
    assert reqs.status_code == 200
    req_data = reqs.json()
    assert req_data["requests"][0]["request_id"] == "req_tui"
    assert req_data["conversations"][0]["selected_turn_id"] == "req_tui"
    assert req_data["turns"][0]["request_id"] == "req_tui"
    assert req_data["selected_conversation_id"] == req_data["conversations"][0]["conversation_id"]
    assert req_data["selected_turn_id"] == "req_tui"

    atoms = c.get("/_api/turns/req_tui/atoms").json()["atoms"]
    block_id = atoms[0]["atom_id"]
    detail = c.get(f"/_api/tui/blocks/{block_id}?request_id=req_tui")
    assert detail.status_code == 200
    detail_data = detail.json()
    assert detail_data["block_id"] == block_id
    assert detail_data["summary_status"] == "summary_unavailable"
    assert detail_data["cache_risk"] == "cache_risk_unknown"
    assert detail_data["source_refs"]

    preview = c.post(
        "/_api/tui/action-preview",
        json={
            "request_id": "req_tui",
            "action": "set_depth",
            "target_block_id": block_id,
            "from_depth": "full",
            "to_depth": "preview",
        },
    )
    assert preview.status_code == 200
    assert preview.json()["preview"]["cache_risk"] == "cache_risk_unknown"

    safe_omit_block_id = next(
        atom["atom_id"]
        for atom in atoms
        if not atom["protected"] and atom["json_paths"] == ["/messages/1"]
    )
    safe_omit = c.post(
        "/_api/tui/action-preview",
        json={
            "request_id": "req_tui",
            "action": "set_depth",
            "target_block_id": safe_omit_block_id,
            "from_depth": "full",
            "to_depth": "omit",
        },
    )
    assert safe_omit.status_code == 200
    safe_preview = safe_omit.json()["preview"]
    assert safe_preview["status"] == "ok"
    assert safe_preview["code"] is None
    assert safe_preview["effective_depth"] == "omit"
    assert safe_preview["tokens_after"] == 0
    assert safe_preview["estimated_tokens_saved"] == safe_preview["tokens_before"]

    protected_omit = c.post(
        "/_api/tui/action-preview",
        json={
            "request_id": "req_tui",
            "action": "set_depth",
            "target_block_id": block_id,
            "from_depth": "full",
            "to_depth": "omit",
        },
    )
    assert protected_omit.status_code == 200
    protected_preview = protected_omit.json()["preview"]
    assert protected_preview["status"] == "rejected"
    assert protected_preview["code"] == "protected_atom"
    assert protected_preview["effective_depth"] == "full"
    assert protected_preview["tokens_after"] == protected_preview["tokens_before"]
    assert protected_preview["estimated_tokens_saved"] == 0
    assert "protected_atom" in protected_preview["warnings"]


def test_tui_action_preview_rejects_unavailable_summary_depth():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    _emit_turn_with_raw(
        store,
        "req_tui_summary_missing",
        "sess_tui_summary_missing",
        raw,
        fmt="anthropic",
        model="claude-sonnet-4",
    )
    block_id = c.get("/_api/turns/req_tui_summary_missing/atoms").json()["atoms"][0]["atom_id"]

    r = c.post(
        "/_api/tui/action-preview",
        json={
            "request_id": "req_tui_summary_missing",
            "action": "set_depth",
            "target_block_id": block_id,
            "from_depth": "full",
            "to_depth": "summary",
        },
    )

    assert r.status_code == 200
    preview = r.json()["preview"]
    assert preview["status"] == "rejected"
    assert preview["code"] == "summary_unavailable"
    assert preview["requested_depth"] == "summary"
    assert preview["effective_depth"] == "full"
    assert preview["tokens_after"] == preview["tokens_before"]
    assert preview["estimated_tokens_saved"] == 0
    assert "summary_unavailable" in preview["warnings"]


def test_tui_action_preview_rejects_unsafe_tool_use_omit():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _anthropic_tool_linkage_raw()
    _emit_turn_with_raw(
        store,
        "req_tui_unsafe_omit",
        "sess_tui_unsafe_omit",
        raw,
        fmt="anthropic",
        model="claude-sonnet-4",
    )
    atoms = c.get("/_api/turns/req_tui_unsafe_omit/atoms").json()["atoms"]
    tool_use_block_id = next(
        atom["atom_id"] for atom in atoms if atom["json_paths"] == ["/messages/1"]
    )

    r = c.post(
        "/_api/tui/action-preview",
        json={
            "request_id": "req_tui_unsafe_omit",
            "action": "set_depth",
            "target_block_id": tool_use_block_id,
            "from_depth": "full",
            "to_depth": "omit",
        },
    )

    assert r.status_code == 200
    preview = r.json()["preview"]
    assert preview["status"] == "rejected"
    assert preview["code"] == "omit_schema_uncertain"
    assert preview["requested_depth"] == "omit"
    assert preview["effective_depth"] == "full"
    assert preview["tokens_after"] == preview["tokens_before"]
    assert preview["estimated_tokens_saved"] == 0
    assert "omit_schema_uncertain" in preview["warnings"]


def test_tui_hitl_review_dto_from_pending_review():
    from ctxpress.blocks.compact import build_compact_view
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.observe.tokens import build_counter

    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        token_counter={"type": "estimate"},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    counter = build_counter("estimate")
    atoms = group_atoms(raw, "anthropic", "req_pending", "sess_pending", counter)
    recipe = Recipe(
        recipe_id="plan_req_pending",
        request_id="req_pending",
        conversation_id=None,
        session_id="sess_pending",
        base_request_id="req_pending",
        block_levels={atoms[0].atom_id: Level.L3_FULL},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=1.0,
            finalized_at=None,
            estimated_tokens_in=100,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )
    app.state.coordinator._reviews["req_pending"] = PendingReview(
        request_id="req_pending",
        session_id="sess_pending",
        conversation_id=None,
        format="anthropic",
        model="claude-sonnet-4",
        proposed_recipe=recipe,
        atoms=atoms,
        compact_groups=build_compact_view(atoms),
        preview={
            "total_original_tokens": 100,
            "total_rewritten_tokens": 90,
            "estimated_tokens_saved": 10,
            "changed_atoms": [],
            "per_atom_diff": [],
        },
        raw_body=raw,
    )
    ready_atom_id = str(next(atom for atom in atoms if not atom.protected).atom_id)
    unavailable_atom_id = str(next(atom for atom in atoms if atom.protected).atom_id)

    class FakeSummaryScheduler:
        def __init__(self):
            self.enqueue_calls = []

        def enqueue_on_demand(self, raw_body, atoms, request_id, session_id):
            self.enqueue_calls.append((raw_body, atoms, request_id, session_id))

        def status_for_atoms(self, atoms):
            return {
                str(atom.atom_id): {
                    "atom_id": str(atom.atom_id),
                    "content_hash": atom.content_hash,
                    "model_key": "static:static-summary-v1",
                    "status": "ready" if str(atom.atom_id) == ready_atom_id else "error",
                    "source": "cache" if str(atom.atom_id) == ready_atom_id else "config",
                    "updated_at": 123.0,
                    "summary_text": "Runtime ready HITL summary."
                    if str(atom.atom_id) == ready_atom_id
                    else None,
                    "error": None
                    if str(atom.atom_id) == ready_atom_id
                    else "HTTP 429: rate limited",
                }
                for atom in atoms
            }

    scheduler = FakeSummaryScheduler()
    app.state.summary_scheduler = scheduler

    r = c.get("/_api/tui/hitl-review/req_pending")

    assert r.status_code == 200
    assert len(scheduler.enqueue_calls) == 1
    assert scheduler.enqueue_calls[0][2:] == ("req_pending", "sess_pending")
    data = r.json()
    assert data["plan_id"] == "plan_req_pending"
    assert data["actions"]["can_fallback_transparent"] is True
    assert data["blocks"]
    assert data["view_mode"] == "episode"
    atom_blocks = {block["block_id"]: block for block in data["atom_blocks"]}
    assert atom_blocks[ready_atom_id]["status"] == "ready"
    assert atom_blocks[ready_atom_id]["gist"] == "Runtime ready HITL summary."
    assert atom_blocks[ready_atom_id]["resolved_atom_ids"] == [ready_atom_id]
    assert "summary" in atom_blocks[ready_atom_id]["available_depths"]
    assert atom_blocks[ready_atom_id]["token_cost_by_depth"]["summary"] > 0
    assert atom_blocks[ready_atom_id]["source_refs"]
    assert atom_blocks[unavailable_atom_id]["status"] == "summary_error"
    assert atom_blocks[unavailable_atom_id]["summary_error"] == "HTTP 429: rate limited"
    assert atom_blocks[unavailable_atom_id]["protected"] is True

    ready_episode = next(
        block for block in data["blocks"] if ready_atom_id in block["resolved_atom_ids"]
    )
    assert ready_episode["block_type"] == "episode"
    assert ready_episode["row_type"] == "episode"
    assert ready_episode["child_count"] == len(ready_episode["children"])
    ready_child = next(
        child for child in ready_episode["children"] if child["block_id"] == ready_atom_id
    )
    assert ready_child["row_type"] == "atom"
    assert ready_child["parent_block_id"] == ready_episode["block_id"]
    assert ready_child["resolved_atom_ids"] == [ready_atom_id]

    ready_detail = c.get(f"/_api/tui/blocks/{ready_atom_id}?request_id=req_pending")
    assert ready_detail.status_code == 200
    ready_detail_data = ready_detail.json()
    assert ready_detail_data["source_text_available"] is True
    assert ready_detail_data["depth_texts"]["full"]
    assert "Runtime ready HITL summary." in ready_detail_data["depth_texts"]["summary"]
    assert "[ctxpress summary:" in ready_detail_data["depth_texts"]["summary"]

    detail = c.get(f"/_api/tui/blocks/{unavailable_atom_id}?request_id=req_pending")
    assert detail.status_code == 200
    assert detail.json()["summary_status"] == "summary_error"

    assert c.get("/_api/tui/hitl-review/req_pending").status_code == 200
    assert len(scheduler.enqueue_calls) == 1


def test_hitl_cancel_endpoint_releases_pending_as_transparent_fallback():
    from ctxpress.blocks.compact import build_compact_view
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.observe.tokens import build_counter

    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        hitl=HitlConfig(enabled=True),
        token_counter={"type": "estimate"},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _inspector_rewrite_raw()
    counter = build_counter("estimate")
    atoms = group_atoms(raw, "anthropic", "req_cancel", "sess_cancel", counter)
    recipe = Recipe(
        recipe_id="plan_req_cancel",
        request_id="req_cancel",
        conversation_id=None,
        session_id="sess_cancel",
        base_request_id="req_cancel",
        block_levels={atoms[0].atom_id: Level.L3_FULL},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=1.0,
            finalized_at=None,
            estimated_tokens_in=100,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )
    review = PendingReview(
        request_id="req_cancel",
        session_id="sess_cancel",
        conversation_id=None,
        format="anthropic",
        model="claude-sonnet-4",
        proposed_recipe=recipe,
        atoms=atoms,
        compact_groups=build_compact_view(atoms),
        preview=None,
        raw_body=raw,
    )
    loop = asyncio.new_event_loop()
    try:
        fut = loop.create_future()
        app.state.coordinator._pending["req_cancel"] = fut
        app.state.coordinator._reviews["req_cancel"] = review

        r = c.post("/_api/hitl/req_cancel/cancel")

        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "cancelled"
        assert data["action"] == "fallback_transparent"
        assert fut.done()
        assert fut.result().recipe_id == "plan_req_cancel"
        assert app.state.coordinator._outcome_status["req_cancel"] == "cancelled"
    finally:
        loop.close()


def test_turn_messages_content_and_preview():
    """M5/M9: messages endpoint returns full content, truncated preview, blocks, raw."""
    import tempfile
    from pathlib import Path

    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    bus = EventBus()
    mem = MemoryStore()
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.db"
        sqlite = SqliteStore(db_path)
        was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
        bus.add_callback(was.handle)

        cfg = Config(
            listen=ListenConfig(host="127.0.0.1", port=5757),
            upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        )
        app = create_app(cfg, bus, was)
        c = TestClient(app, raise_server_exceptions=False)

        long_text = "x" * 500
        c.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-4",
                "messages": [
                    {"role": "user", "content": long_text},
                    {
                        "role": "assistant",
                        "content": [
                            {"type": "text", "text": "short reply"},
                            {"type": "tool_use", "id": "t1", "name": "bash", "input": "{}"},
                        ],
                    },
                ],
                "max_tokens": 16,
            },
        )

        tid = _latest_turn_id(mem)
        r = c.get(f"/_api/turns/{tid}/messages")
        assert r.status_code == 200
        data = r.json()
        msgs = data["messages"]
        assert len(msgs) == 2
        assert msgs[0]["content"] == long_text
        assert msgs[0]["preview"] == long_text[:200]
        assert "short reply" in msgs[1]["content"]
        assert msgs[1]["preview"].startswith("short reply")
        assert len(msgs[1]["blocks"]) == 2
        assert any(b.get("type") == "tool_use" for b in msgs[1]["blocks"])
        assert data["raw_request"] is not None

        was.close()
        sqlite.close()


def test_openai_compatible_inspector_system_and_token_alignment():
    """M9: OpenAI-shaped requests: system prompt full text, message tokens align,
    current_message_index points to raw user index."""
    bus = EventBus()
    mem = MemoryStore()
    bus.add_callback(mem.handle)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, mem)
    c = TestClient(app, raise_server_exceptions=False)

    long_sys = "You are a very helpful assistant. " * 50
    c.post(
        "/v1/chat/completions",
        json={
            "model": "deepseek/deepseek-v4-flash",
            "messages": [
                {"role": "system", "content": long_sys},
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "what is 2+2?"},
            ],
            "max_tokens": 16,
        },
    )

    tid = _latest_turn_id(mem)
    r = c.get(f"/_api/turns/{tid}/messages")
    assert r.status_code == 200
    data = r.json()

    assert data["metadata"]["format"] == "openai-chat"

    sys = data["system"]
    assert sys["tokens"] > 0
    assert len(sys["blocks"]) == 1
    assert sys["blocks"][0]["text"] == long_sys
    assert sys["blocks"][0]["text"].endswith("helpful assistant. ")
    assert "raw" in sys["blocks"][0]
    assert sys["blocks"][0]["raw"]["role"] == "system"

    msgs = data["messages"]
    assert len(msgs) == 3
    assert msgs[0]["role"] == "user"
    assert msgs[0]["content"] == "hi"
    assert msgs[0]["tokens"] > 0
    assert msgs[0]["index"] == 1
    assert msgs[1]["role"] == "assistant"
    assert msgs[1]["index"] == 2
    assert msgs[2]["role"] == "user"
    assert msgs[2]["content"] == "what is 2+2?"
    assert msgs[2]["tokens"] > 0
    assert msgs[2]["index"] == 3

    assert data["current_message_index"] == 3

    assert data["raw_request"] is not None


def _latest_turn_id(store):
    for sess in store.list_sessions():
        if sess.turns:
            return sess.turns[-1].request_id
    return "unknown"


def test_ui_placeholder_returns_503(client):
    c, bus, store = client
    r = c.get("/_ui")
    assert r.status_code == 503
    assert "not built yet" in r.json()["message"]


def test_root_redirects_to_ui(client):
    c, bus, store = client
    r = c.get("/", follow_redirects=False)
    assert r.status_code in (307, 308, 301, 302)
    assert "/_ui/" in r.headers.get("location", "")


def test_proxy_catchall_still_routes(client):
    """Regression: /_api routes must NOT intercept the proxy catch-all."""
    c, bus, store = client
    r = c.post(
        "/v1/messages",
        json={"model": "test", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 502


def test_raw_body_flows_to_store():
    """M1 debt: raw_body on RequestStart reaches SqliteStore.canonical_turns."""
    import tempfile
    from pathlib import Path

    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.db"
        mem = MemoryStore()
        sqlite = SqliteStore(db_path)
        was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)

        bus = EventBus()
        bus.add_callback(was.handle)
        cfg = Config(
            listen=ListenConfig(host="127.0.0.1", port=5757),
            upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        )
        app = create_app(cfg, bus, was)
        c = TestClient(app, raise_server_exceptions=False)

        c.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-4",
                "messages": [{"role": "user", "content": "hello"}],
                "max_tokens": 16,
            },
        )

        was.close()

        verify = SqliteStore(db_path)
        row = verify._conn.execute(
            "SELECT raw_request_json FROM canonical_turns LIMIT 1"
        ).fetchone()
        verify.close()

        assert row is not None
        raw = json.loads(row[0])
        assert raw["model"] == "claude-sonnet-4"
        assert raw["messages"][0]["content"] == "hello"


def _emit_turn(
    store,
    request_id: str,
    session_id: str,
    model: str = "claude-sonnet-4",
) -> None:
    store.handle(
        RequestStart(
            request_id=request_id,
            timestamp=time.time(),
            session_id=session_id,
            upstream_url="https://api.anthropic.com",
            format="anthropic",
            model=model,
            is_streaming=True,
            payload_analysis=PayloadAnalysis(
                total_tokens=500,
                system_tokens=50,
                tool_definitions_tokens=100,
                history_messages_tokens=200,
                current_message_tokens=150,
                history_message_count=3,
                cache_hint=CacheHint(),
            ),
        )
    )
    store.handle(
        RequestEnd(
            request_id=request_id,
            timestamp=time.time(),
            duration_ms=1420.0,
            status_code=200,
            usage=TokenUsage(input_tokens=100, output_tokens=50),
            response_text_chars=500,
            response_preview="Hello!",
        )
    )


def _emit_turn_with_raw(
    store,
    request_id: str,
    session_id: str,
    raw_body: dict,
    model: str = "deepseek-chat",
    fmt: str = "openai-chat",
) -> None:
    ts = time.time()
    store.handle(
        RequestStart(
            request_id=request_id,
            timestamp=ts,
            session_id=session_id,
            upstream_url="https://api.deepseek.com",
            format=fmt,
            model=model,
            is_streaming=True,
            payload_analysis=PayloadAnalysis(
                total_tokens=500,
                system_tokens=50,
                tool_definitions_tokens=0,
                history_messages_tokens=200,
                current_message_tokens=150,
                history_message_count=1,
                cache_hint=CacheHint(),
            ),
        )
    )
    store.handle(
        RequestEnd(
            request_id=request_id,
            timestamp=ts + 1,
            duration_ms=500.0,
            status_code=200,
            usage=TokenUsage(input_tokens=300, output_tokens=50),
            response_text_chars=200,
            response_preview="ok",
        )
    )
    store._raw_bodies[request_id] = raw_body


def test_conversations_empty(client):
    c, bus, store = client
    r = c.get("/_api/conversations")
    assert r.status_code == 200
    data = r.json()
    assert data["conversations"] == []
    assert data["total_count"] == 0


def test_conversations_main_and_auxiliary_grouped():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    user_content = "Fix the bug in foo.py"
    main_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": user_content},
        ],
    }
    aux_raw = {
        "model": "deepseek-chat",
        "temperature": 0.5,
        "messages": [
            {"role": "system", "content": "Generate a title."},
            {"role": "user", "content": "Analyze the following and generate a title."},
            {"role": "user", "content": user_content},
        ],
    }

    _emit_turn_with_raw(store, "main_r1", "sess_main", main_raw)
    _emit_turn_with_raw(store, "aux_r1", "sess_aux", aux_raw)

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 1
    conv = data["conversations"][0]
    assert conv["main_session_id"] == "sess_main"
    assert conv["primary_session_id"] == "sess_main"
    assert "sess_main" in conv["session_ids"]
    assert "sess_aux" in conv["session_ids"]
    assert conv["total_turns"] == 2
    assert conv["is_auxiliary_only"] is False
    assert len(conv["sessions"]) == 2
    kinds = {s["session_id"]: s["request_kind"] for s in conv["sessions"]}
    assert kinds["sess_main"] == "main"
    assert kinds["sess_aux"] == "auxiliary"

    tui = c.get(f"/_api/tui/requests?selected_conversation_id={conv['conversation_id']}").json()
    turn_ids = {turn["request_id"] for turn in tui["turns"]}
    turn_kinds = {turn["request_id"]: turn["request_kind"] for turn in tui["turns"]}
    assert turn_ids == {"main_r1", "aux_r1"}
    assert turn_kinds["main_r1"] == "main"
    assert turn_kinds["aux_r1"] == "auxiliary"
    assert tui["selected_turn_id"] == "main_r1"


def test_tui_requests_keeps_non_selected_conversations_lightweight():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    _emit_turn_with_raw(
        store,
        "main_a",
        "sess_a",
        {
            "model": "deepseek-chat",
            "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
            "messages": [{"role": "user", "content": "Fix auth flow"}],
        },
    )
    _emit_turn_with_raw(
        store,
        "main_b",
        "sess_b",
        {
            "model": "deepseek-chat",
            "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
            "messages": [{"role": "user", "content": "Review billing export"}],
        },
    )

    convs = c.get("/_api/conversations").json()["conversations"]
    assert len(convs) == 2
    selected_conversation_id = convs[0]["conversation_id"]

    data = c.get(
        f"/_api/tui/requests?selected_conversation_id={selected_conversation_id}"
    ).json()

    assert data["turns"]
    for conv in data["conversations"]:
        if conv["conversation_id"] == selected_conversation_id:
            assert conv["turns"] == data["turns"]
            assert conv["turn_tree"] == data["turn_tree"]
            continue
        assert "turns" not in conv
        assert "turn_tree" not in conv
        assert "lineage_edges" not in conv
        assert "lineage_edge_count" in conv


def test_tui_requests_reuses_raw_request_within_snapshot():
    class CountingMemoryStore(MemoryStore):
        def __init__(self) -> None:
            super().__init__()
            self.raw_body_reads = 0

        def get_raw_body(self, request_id: str):
            self.raw_body_reads += 1
            return super().get_raw_body(request_id)

    bus = EventBus()
    store = CountingMemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [{"role": "user", "content": "Investigate perf"}],
    }
    _emit_turn_with_raw(store, "perf_1", "sess_perf", raw)
    _emit_turn_with_raw(store, "perf_2", "sess_perf", raw)

    data = c.get("/_api/tui/requests").json()

    assert data["turns"]
    assert store.raw_body_reads == 2


def test_conversations_different_user_content_separate():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    main_a_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [{"role": "user", "content": "Fix the bug in foo.py"}],
    }
    main_b_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [{"role": "user", "content": "Explain the architecture"}],
    }

    _emit_turn_with_raw(store, "main_a", "sess_a", main_a_raw)
    _emit_turn_with_raw(store, "main_b", "sess_b", main_b_raw)

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 2


def test_conversations_normal_not_merged_with_main():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    main_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [{"role": "user", "content": "Hello world"}],
    }
    normal_raw = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "user", "content": "Hello world"},
            {"role": "assistant", "content": "Hi!"},
            {"role": "user", "content": "How are you?"},
        ],
    }

    _emit_turn_with_raw(store, "main_1", "sess_main", main_raw)
    _emit_turn_with_raw(store, "normal_1", "sess_normal", normal_raw)

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 2
    ids = {conv["conversation_id"] for conv in data["conversations"]}
    assert len(ids) == 2


def test_conversations_auxiliary_only_has_primary():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    aux_raw = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "Generate a title."},
            {"role": "user", "content": "Template."},
            {"role": "user", "content": "Some real content"},
        ],
    }

    _emit_turn_with_raw(store, "aux_1", "sess_aux", aux_raw)

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 1
    conv = data["conversations"][0]
    assert conv["is_auxiliary_only"] is True
    assert conv["main_session_id"] is None
    assert conv["primary_session_id"] == "sess_aux"
    assert conv["sessions"][0]["request_kind"] == "auxiliary"


def test_conversations_raw_missing_fallback_to_unknown():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    _emit_turn(store, "r1", "sess_no_raw")

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 1
    conv = data["conversations"][0]
    assert conv["sessions"][0]["request_kind"] == "unknown"
    assert conv["is_auxiliary_only"] is True
    assert conv["primary_session_id"] == "sess_no_raw"


def test_conversations_multiple_main_picks_latest():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    shared_user = "Fix the bug in foo.py"
    main_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [{"role": "user", "content": shared_user}],
    }

    _emit_turn_with_raw(store, "main_1", "sess_main_early", main_raw)
    import time as _t

    _t.sleep(0.01)
    _emit_turn_with_raw(store, "main_2", "sess_main_later", main_raw)

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 1
    conv = data["conversations"][0]
    assert conv["main_session_id"] == "sess_main_later"
    assert conv["primary_session_id"] == "sess_main_later"


def _content_key_for(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:24]


def test_conversations_task_lineage_merges_child():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    child_prompt = "Investigate the bar module"
    parent_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": "Research foo"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "task",
                            "arguments": f'{{"prompt": "{child_prompt}"}}',
                        }
                    }
                ],
            },
        ],
    }
    child_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Read", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": child_prompt},
        ],
    }

    _emit_turn_with_raw(store, "parent_r1", "sess_parent", parent_raw)
    _emit_turn_with_raw(store, "child_r1", "sess_child", child_raw)

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 1
    conv = data["conversations"][0]
    assert "sess_parent" in conv["session_ids"]
    assert "sess_child" in conv["session_ids"]
    assert conv["lineage_edges"][0]["parent_request_id"] == "parent_r1"
    assert conv["lineage_edges"][0]["child_session_ids"] == ["sess_child"]

    tui = c.get(f"/_api/tui/requests?selected_conversation_id={conv['conversation_id']}").json()
    turn_tree = tui["conversations"][0]["turn_tree"]
    parent = next(turn for turn in turn_tree if turn["request_id"] == "parent_r1")
    assert parent["lineage_role"] == "parent"
    assert parent["children"][0]["request_id"] == "child_r1"
    assert parent["children"][0]["lineage_role"] == "child"


def test_tui_turn_tree_groups_model_calls_by_current_user_message():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    question = "该项目有哪些地方引入了额外的 LLM 调用"
    tool_def = [{"type": "function", "function": {"name": "grep", "parameters": {}}}]
    raw_1 = {
        "model": "deepseek-chat",
        "tools": tool_def,
        "messages": [{"role": "user", "content": question}],
    }
    raw_2 = {
        "model": "deepseek-chat",
        "tools": tool_def,
        "messages": [
            {"role": "user", "content": question},
            {
                "role": "assistant",
                "tool_calls": [
                    {"type": "function", "function": {"name": "grep", "arguments": "{}"}}
                ],
            },
            {"role": "tool", "tool_call_id": "grep_1", "content": "Found 34 matches"},
        ],
    }
    raw_3 = {
        "model": "deepseek-chat",
        "tools": tool_def,
        "messages": [
            {"role": "user", "content": question},
            {"role": "assistant", "tool_calls": []},
            {"role": "tool", "tool_call_id": "grep_1", "content": "Found 34 matches"},
            {"role": "assistant", "tool_calls": []},
            {"role": "tool", "tool_call_id": "grep_2", "content": "Found 10 matches"},
        ],
    }
    raw_4 = {
        "model": "deepseek-chat",
        "tools": tool_def,
        "messages": [
            {"role": "user", "content": question},
            {"role": "assistant", "tool_calls": []},
            {"role": "tool", "tool_call_id": "grep_1", "content": "Found 34 matches"},
            {"role": "assistant", "tool_calls": []},
            {"role": "tool", "tool_call_id": "grep_2", "content": "Found 10 matches"},
            {"role": "assistant", "tool_calls": []},
            {"role": "tool", "tool_call_id": "read_1", "content": "chat_provider.py"},
        ],
    }

    for request_id, raw in [
        ("call_1", raw_1),
        ("call_2", raw_2),
        ("call_3", raw_3),
        ("call_4", raw_4),
    ]:
        _emit_turn_with_raw(store, request_id, "sess_main", raw)
        time.sleep(0.001)

    conv = c.get("/_api/conversations").json()["conversations"][0]
    tui = c.get(f"/_api/tui/requests?selected_conversation_id={conv['conversation_id']}").json()
    turn_tree = tui["conversations"][0]["turn_tree"]

    assert len(turn_tree) == 1
    group = turn_tree[0]
    assert group["turn_node_type"] == "user_turn"
    assert group["summary"] == question
    assert group["model_call_count"] == 4
    assert group["request_id"] == "call_4"
    assert [child["request_id"] for child in group["children"]] == [
        "call_1",
        "call_2",
        "call_3",
        "call_4",
    ]
    assert [child["model_call_index"] for child in group["children"]] == [1, 2, 3, 4]


def test_tui_turn_tree_does_not_group_repeated_independent_prompts():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = {
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": "hello"}],
    }

    for request_id in ("hello_1", "hello_2", "hello_3"):
        _emit_turn_with_raw(store, request_id, "sess_main", raw)
        time.sleep(0.001)

    conv = c.get("/_api/conversations").json()["conversations"][0]
    tui = c.get(f"/_api/tui/requests?selected_conversation_id={conv['conversation_id']}").json()
    turn_tree = tui["conversations"][0]["turn_tree"]

    assert [turn["request_id"] for turn in turn_tree] == ["hello_3", "hello_2", "hello_1"]
    assert all(turn.get("turn_node_type") != "user_turn" for turn in turn_tree)


def test_conversations_task_lineage_uses_previous_turn_as_parent():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    child_prompt = "Count project code size"
    parent_first_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "task", "parameters": {}}}],
        "messages": [{"role": "user", "content": "Spawn a sub agent"}],
    }
    parent_second_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "task", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": "Spawn a sub agent"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call_task",
                        "type": "function",
                        "function": {
                            "name": "task",
                            "arguments": f'{{"prompt": "{child_prompt}"}}',
                        },
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_task",
                "content": "task_id: child\n<task_result>done</task_result>",
            },
        ],
    }
    child_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [{"role": "user", "content": child_prompt}],
    }

    _emit_turn_with_raw(store, "parent_r1", "sess_parent", parent_first_raw)
    _emit_turn_with_raw(store, "child_r1", "sess_child", child_raw)
    _emit_turn_with_raw(store, "parent_r2", "sess_parent", parent_second_raw)

    data = c.get("/_api/conversations").json()
    conv = data["conversations"][0]
    assert conv["lineage_edges"][0]["parent_request_id"] == "parent_r1"

    tui = c.get(f"/_api/tui/requests?selected_conversation_id={conv['conversation_id']}").json()
    turn_tree = tui["conversations"][0]["turn_tree"]
    group = next(turn for turn in turn_tree if turn.get("turn_node_type") == "user_turn")
    parent = next(child for child in group["children"] if child["request_id"] == "parent_r1")
    assert parent["children"][0]["request_id"] == "child_r1"
    assert all(child["lineage_parent_request_id"] == "parent_r1" for child in parent["children"])


def test_conversations_child_aux_follows_into_parent():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    child_prompt = "Investigate the baz module"
    parent_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": "Research foo"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "task",
                            "arguments": f'{{"prompt": "{child_prompt}"}}',
                        }
                    }
                ],
            },
        ],
    }
    child_main_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Read", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": child_prompt},
        ],
    }
    child_aux_raw = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "user", "content": "Generate a title"},
            {"role": "user", "content": child_prompt},
        ],
    }

    _emit_turn_with_raw(store, "parent_r1", "sess_parent", parent_raw)
    _emit_turn_with_raw(store, "child_main_r1", "sess_child_main", child_main_raw)
    _emit_turn_with_raw(store, "child_aux_r1", "sess_child_aux", child_aux_raw)

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 1
    conv = data["conversations"][0]
    assert "sess_parent" in conv["session_ids"]
    assert "sess_child_main" in conv["session_ids"]
    assert "sess_child_aux" in conv["session_ids"]


def test_conversations_ambiguous_child_no_merge():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    child_prompt = "shared prompt text"
    parent_raw = {
        "model": "model-parent",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": "Go"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "task",
                            "arguments": f'{{"prompt": "{child_prompt}"}}',
                        }
                    }
                ],
            },
        ],
    }
    child_a_raw = {
        "model": "model-a",
        "tools": [{"type": "function", "function": {"name": "Read", "parameters": {}}}],
        "messages": [{"role": "user", "content": child_prompt}],
    }
    child_b_raw = {
        "model": "model-b",
        "tools": [{"type": "function", "function": {"name": "Grep", "parameters": {}}}],
        "messages": [{"role": "user", "content": child_prompt}],
    }

    _emit_turn_with_raw(store, "parent_r1", "sess_parent", parent_raw, model="model-parent")
    _emit_turn_with_raw(store, "child_a_r1", "sess_child_a", child_a_raw, model="model-a")
    _emit_turn_with_raw(store, "child_b_r1", "sess_child_b", child_b_raw, model="model-b")

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 3, f"Expected 3 separate conversations, got {data['total_count']}"


def test_conversations_nested_lineage():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    gp_prompt = "grandchild task"
    p_prompt = "child task"
    gp_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": "Go"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "task",
                            "arguments": f'{{"prompt": "{p_prompt}"}}',
                        }
                    }
                ],
            },
        ],
    }
    parent_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Read", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": p_prompt},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "task",
                            "arguments": f'{{"prompt": "{gp_prompt}"}}',
                        }
                    }
                ],
            },
        ],
    }
    child_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Grep", "parameters": {}}}],
        "messages": [{"role": "user", "content": gp_prompt}],
    }

    _emit_turn_with_raw(store, "gp_r1", "sess_gp", gp_raw)
    _emit_turn_with_raw(store, "p_r1", "sess_parent", parent_raw)
    _emit_turn_with_raw(store, "c_r1", "sess_child", child_raw)

    r = c.get("/_api/conversations")
    data = r.json()
    assert data["total_count"] == 1
    conv = data["conversations"][0]
    assert "sess_gp" in conv["session_ids"]
    assert "sess_parent" in conv["session_ids"]
    assert "sess_child" in conv["session_ids"]

    tui = c.get(f"/_api/tui/requests?selected_conversation_id={conv['conversation_id']}").json()
    turn_tree = tui["conversations"][0]["turn_tree"]
    gp = next(turn for turn in turn_tree if turn["request_id"] == "gp_r1")
    parent = gp["children"][0]
    assert parent["request_id"] == "p_r1"
    assert parent["children"][0]["request_id"] == "c_r1"


def test_conversations_parent_id_stable_after_child_merge():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    child_prompt = "stable id test"
    parent_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": "Go"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "task",
                            "arguments": f'{{"prompt": "{child_prompt}"}}',
                        }
                    }
                ],
            },
        ],
    }

    _emit_turn_with_raw(store, "p_r1", "sess_parent", parent_raw)
    r1 = c.get("/_api/conversations")
    parent_conv_id = r1.json()["conversations"][0]["conversation_id"]

    child_raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Read", "parameters": {}}}],
        "messages": [{"role": "user", "content": child_prompt}],
    }
    _emit_turn_with_raw(store, "c_r1", "sess_child", child_raw)
    r2 = c.get("/_api/conversations")
    merged_conv_id = r2.json()["conversations"][0]["conversation_id"]

    assert parent_conv_id == merged_conv_id


def test_delete_conversation():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [{"role": "user", "content": "hello world"}],
    }
    _emit_turn_with_raw(store, "r1", "sess_del", raw)

    r = c.get("/_api/conversations")
    conv_id = r.json()["conversations"][0]["conversation_id"]

    dr = c.delete(f"/_api/conversations/{conv_id}")
    assert dr.status_code == 200

    r2 = c.get("/_api/conversations")
    assert r2.json()["total_count"] == 0

    assert store.get_session("sess_del") is None


def test_delete_unknown_conversation_404():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    dr = c.delete("/_api/conversations/conv:nonexistent1234")
    assert dr.status_code == 404


def test_delete_preserves_other_conversation():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw_a = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [{"role": "user", "content": "keep me"}],
    }
    raw_b = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [{"role": "user", "content": "delete me"}],
    }
    _emit_turn_with_raw(store, "ra", "sess_keep", raw_a)
    _emit_turn_with_raw(store, "rb", "sess_del", raw_b)

    r = c.get("/_api/conversations")
    convs = r.json()["conversations"]
    del_conv = [cv for cv in convs if "sess_del" in cv["session_ids"]][0]

    dr = c.delete(f"/_api/conversations/{del_conv['conversation_id']}")
    assert dr.status_code == 200

    r2 = c.get("/_api/conversations")
    data = r2.json()
    assert data["total_count"] == 1
    assert "sess_keep" in data["conversations"][0]["session_ids"]


def _preview_raw() -> dict:
    return {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 1024,
        "system": "You are helpful.",
        "tools": [{"name": "Bash", "input_schema": {"type": "object"}}],
        "messages": [
            {"role": "user", "content": "tell me about foo"},
            {"role": "assistant", "content": "a" * 500},
            {"role": "user", "content": "now tell me about bar"},
            {"role": "assistant", "content": "b" * 500},
            {"role": "user", "content": "current request"},
        ],
    }


def _preview_openai_raw() -> dict:
    return {
        "model": "gpt-4o-mini",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "tell me about foo"},
            {"role": "assistant", "content": "a" * 500},
            {"role": "user", "content": "now tell me about bar"},
            {"role": "assistant", "content": "b" * 500},
            {"role": "user", "content": "current request"},
        ],
    }


def _attach_summary_lookup(store, content_hash: str, summary_text: str) -> None:
    record = SummaryRecord(
        content_hash=content_hash,
        model_key="static:static-summary-v1",
        block_kind="ASSISTANT_MSG",
        summary_text=summary_text,
        tokens=6,
        provider="static",
        model="static-summary-v1",
        generated_at=123.0,
    )

    def get_summary(content_hash_arg: str, model_key_arg: str):
        if content_hash_arg == content_hash and model_key_arg == record.model_key:
            return record
        return None

    store.get_summary = get_summary


def test_preview_success():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "preview_r1", "sess_prev", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    atoms_r = c.get("/_api/turns/preview_r1/atoms")
    assert atoms_r.status_code == 200
    atoms_data = atoms_r.json()
    unprotected = [a for a in atoms_data["atoms"] if not a["protected"]]
    assert len(unprotected) >= 1

    target_atom = unprotected[0]
    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_r1",
            "block_levels": {target_atom["atom_id"]: "L4_STUB"},
            "pinned_atoms": [],
            "operations": [],
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["turn_id"] == "preview_r1"
    assert "original_tokens" in data
    assert "rewritten_tokens" in data
    assert "estimated_tokens_saved" in data
    assert "changed_atoms" in data
    assert "per_atom_diff" in data
    assert "rewritten_request" in data
    assert target_atom["atom_id"] in data["changed_atoms"]
    assert isinstance(data["per_atom_diff"], list)
    diff_map = {d["atom_id"]: d for d in data["per_atom_diff"]}
    assert diff_map[target_atom["atom_id"]]["changed"] is True


def test_preview_unknown_atom():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "preview_ua", "sess_ua", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_ua",
            "block_levels": {"atom:nonexistent1234": "L4_STUB"},
            "pinned_atoms": [],
            "operations": [],
        },
    )
    assert r.status_code == 400
    assert r.json()["code"] == "unknown_atom"


def test_preview_l2_missing_summary():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "preview_l2", "sess_l2", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    atoms_r = c.get("/_api/turns/preview_l2/atoms")
    atoms_data = atoms_r.json()
    unprotected = [a for a in atoms_data["atoms"] if not a["protected"]]
    assert len(unprotected) >= 1

    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_l2",
            "block_levels": {unprotected[0]["atom_id"]: "L2_SUMMARY"},
            "pinned_atoms": [],
            "operations": [],
        },
    )
    assert r.status_code == 400
    assert r.json()["code"] == "missing_summary"


def test_atoms_available_levels_include_l2_when_summary_cached():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        blocks=BlocksConfig(
            summarizer=SummaryConfig(enabled=True, provider="static", model="static-summary-v1")
        ),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "atoms_l2", "sess_atoms_l2", raw, fmt="anthropic", model="claude-sonnet-4"
    )
    atoms_data = c.get("/_api/turns/atoms_l2/atoms").json()
    target_atom = [a for a in atoms_data["atoms"] if not a["protected"]][0]
    _attach_summary_lookup(store, target_atom["content_hash"], "Cached L2 summary.")

    data = c.get("/_api/turns/atoms_l2/atoms").json()
    atom_map = {a["atom_id"]: a for a in data["atoms"]}
    assert "L2_SUMMARY" in atom_map[target_atom["atom_id"]]["available_levels"]
    assert atom_map[target_atom["atom_id"]]["summary_l2"] == "Cached L2 summary."


def test_turn_atoms_returns_compact_view_when_no_segments():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "atoms_seg_none", "sess_seg_none", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    data = c.get("/_api/turns/atoms_seg_none/atoms").json()

    assert data["view_mode"] == "compact"
    assert data["segment_status"]["source"] == "compact_fallback"
    assert data["segment_status"]["reason"] == "no_segment"
    assert len(data["segments"]) == data["totals"]["group_count"]
    assert [aid for s in data["segments"] for aid in s["atom_ids"]] == [
        a["atom_id"] for a in data["atoms"]
    ]


def test_turn_atoms_returns_compact_view_when_segments_stale():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store,
        "atoms_seg_stale",
        "sess_seg_stale",
        raw,
        fmt="anthropic",
        model="claude-sonnet-4",
    )

    def get_segments(session_id: str):
        assert session_id == "sess_seg_stale"
        return [
            Segment(
                segment_id=SegmentId("seg:stale"),
                session_id=session_id,
                label="Stale",
                position=0,
                atom_ids=(AtomId("atom:missing"),),
                generated_at=1.0,
                provider="anthropic",
                model="claude-haiku",
            )
        ]

    store.get_segments = get_segments

    data = c.get("/_api/turns/atoms_seg_stale/atoms").json()

    assert data["view_mode"] == "compact"
    assert data["segment_status"]["reason"] == "stale_segment"
    assert data["segment_status"]["stale"] is True
    assert [aid for s in data["segments"] for aid in s["atom_ids"]] == [
        a["atom_id"] for a in data["atoms"]
    ]


def test_workspace_returns_stored_segment_view_when_current():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "workspace_seg", "sess_workspace_seg", raw, fmt="anthropic", model="claude-sonnet-4"
    )
    conv = c.get("/_api/conversations").json()["conversations"][0]
    atoms = c.get("/_api/turns/workspace_seg/atoms").json()["atoms"]
    atom_ids = tuple(AtomId(a["atom_id"]) for a in atoms)

    def get_segments(session_id: str):
        assert session_id == "sess_workspace_seg"
        return [
            Segment(
                segment_id=SegmentId("seg:stored"),
                session_id=session_id,
                label="Stored segment",
                position=0,
                atom_ids=atom_ids,
                generated_at=42.0,
                provider="anthropic",
                model="claude-haiku",
            )
        ]

    store.get_segments = get_segments

    data = c.get(f"/_api/conversations/{conv['conversation_id']}/workspace").json()

    assert data["view_mode"] == "segment"
    assert data["segment_status"]["source"] == "store"
    assert data["segment_status"]["reason"] is None
    assert data["segments"] == [
        {
            "segment_id": "seg:stored",
            "label": "Stored segment",
            "position": 0,
            "atom_ids": list(atom_ids),
            "tokens": sum(a["tokens"] for a in atoms),
            "summary_l1": atoms[0]["summary_l1"],
            "protected": any(a["protected"] for a in atoms),
            "generated_at": 42.0,
            "provider": "anthropic",
            "model": "claude-haiku",
            "manual_locked": False,
            "status": "committed",
            "boundary_confidence": 1.0,
            "thread_id": None,
            "start_unit_id": "",
            "end_unit_id": "",
            "metadata": {},
        }
    ]


def test_preview_l2_summary_success():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        blocks=BlocksConfig(
            summarizer=SummaryConfig(enabled=True, provider="static", model="static-summary-v1")
        ),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "preview_l2_ok", "sess_l2_ok", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    atoms_data = c.get("/_api/turns/preview_l2_ok/atoms").json()
    target_atom = [a for a in atoms_data["atoms"] if not a["protected"]][0]
    _attach_summary_lookup(store, target_atom["content_hash"], "Cached preview summary.")

    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_l2_ok",
            "block_levels": {target_atom["atom_id"]: "L2_SUMMARY"},
            "pinned_atoms": [],
            "operations": [],
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert target_atom["atom_id"] in data["changed_atoms"]
    diff_map = {d["atom_id"]: d for d in data["per_atom_diff"]}
    assert diff_map[target_atom["atom_id"]]["level"] == "L2_SUMMARY"
    assert "[ctxpress summary:" in str(data["rewritten_request"])
    assert "Cached preview summary." in str(data["rewritten_request"])


def test_preview_no_raw_request():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    _emit_turn(store, "preview_nr", "sess_nr")

    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_nr",
            "block_levels": {},
            "pinned_atoms": [],
            "operations": [],
        },
    )
    assert r.status_code == 404
    assert r.json()["code"] == "no_raw_request"


def test_preview_turn_not_found():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "nonexistent",
            "block_levels": {},
            "pinned_atoms": [],
            "operations": [],
        },
    )
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


def test_preview_pinned_atom_unchanged():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "preview_pin", "sess_pin", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    atoms_r = c.get("/_api/turns/preview_pin/atoms")
    atoms_data = atoms_r.json()
    unprotected = [a for a in atoms_data["atoms"] if not a["protected"]]
    assert len(unprotected) >= 1

    target_atom = unprotected[0]
    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_pin",
            "block_levels": {target_atom["atom_id"]: "L4_STUB"},
            "pinned_atoms": [target_atom["atom_id"]],
            "operations": [],
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert target_atom["atom_id"] not in data["changed_atoms"]
    diff_map = {d["atom_id"]: d for d in data["per_atom_diff"]}
    assert diff_map[target_atom["atom_id"]]["changed"] is False


def test_preview_no_recipe_persistence():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "preview_nps", "sess_nps", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    atoms_r = c.get("/_api/turns/preview_nps/atoms")
    atoms_data = atoms_r.json()
    unprotected = [a for a in atoms_data["atoms"] if not a["protected"]]

    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_nps",
            "block_levels": {unprotected[0]["atom_id"]: "L4_STUB"},
            "pinned_atoms": [],
            "operations": [],
        },
    )
    assert r.status_code == 200

    assert not hasattr(store, "_recipes") or len(getattr(store, "_recipes", {})) == 0
    assert not hasattr(store, "list_recipes")


def test_preview_operation_conflict():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "preview_oc", "sess_oc", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    atoms_r = c.get("/_api/turns/preview_oc/atoms")
    atoms_data = atoms_r.json()
    unprotected = [a for a in atoms_data["atoms"] if not a["protected"]]
    assert len(unprotected) >= 1

    aid = unprotected[0]["atom_id"]
    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_oc",
            "block_levels": {aid: "L4_STUB"},
            "pinned_atoms": [],
            "operations": [{"op": "SET_LEVEL", "atom_id": aid, "args": {"level": "L0_METADATA"}}],
        },
    )
    assert r.status_code == 400
    assert r.json()["code"] == "operation_conflict"


def test_preview_unsupported_operation():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "preview_uo", "sess_uo", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_uo",
            "block_levels": {},
            "pinned_atoms": [],
            "operations": [{"op": "REORDER", "atom_id": "atom:abc", "args": {"after": "atom:def"}}],
        },
    )
    assert r.status_code == 400
    assert r.json()["code"] == "unsupported_operation"


def test_preview_openai_success():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_openai_raw()
    _emit_turn_with_raw(
        store, "preview_oai", "sess_oai", raw, fmt="openai-chat", model="gpt-4o-mini"
    )

    atoms_r = c.get("/_api/turns/preview_oai/atoms")
    atoms_data = atoms_r.json()
    unprotected = [a for a in atoms_data["atoms"] if not a["protected"]]
    assert len(unprotected) >= 1

    target_atom = unprotected[0]
    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_oai",
            "block_levels": {target_atom["atom_id"]: "L4_STUB"},
            "pinned_atoms": [],
            "operations": [],
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert target_atom["atom_id"] in data["changed_atoms"]


def _proposal_raw() -> dict:
    return {
        "model": "claude-sonnet-4",
        "max_tokens": 1024,
        "system": "You are helpful.",
        "tools": [{"name": "Bash", "input_schema": {"type": "object"}}],
        "messages": [
            {"role": "user", "content": "q" * 8000},
            {"role": "assistant", "content": "a" * 8000},
            {"role": "user", "content": "q" * 8000},
            {"role": "assistant", "content": "a" * 8000},
            {"role": "user", "content": "q" * 8000},
            {"role": "assistant", "content": "a" * 8000},
            {"role": "user", "content": "q" * 8000},
            {"role": "assistant", "content": "a" * 8000},
            {"role": "user", "content": "current request"},
        ],
    }


def _setup_proposal_env(raw=None):
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        auto={"threshold_hard": 0.85, "threshold_soft": 0.70},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)
    body = raw or _proposal_raw()
    _emit_turn_with_raw(
        store, "prop_r1", "sess_prop", body, fmt="anthropic", model="claude-sonnet-4"
    )
    return c, store


def _get_conv_id(c):
    r = c.get("/_api/conversations")
    return r.json()["conversations"][0]["conversation_id"]


def test_proposal_success():
    c, store = _setup_proposal_env()
    conv_id = _get_conv_id(c)

    r = c.get(f"/_api/conversations/{conv_id}/proposal")
    assert r.status_code == 200
    data = r.json()

    assert data["conversation_id"] == conv_id
    assert data["session_id"] == "sess_prop"
    assert data["turn_id"] == "prop_r1"
    assert data["format"] == "anthropic"
    assert data["model"] == "claude-sonnet-4"

    assert "policy" in data
    policy = data["policy"]
    assert policy["threshold_hard"] == 0.85
    assert policy["threshold_soft"] == 0.70
    assert policy["context_window"] == 200_000
    assert isinstance(policy["usage_ratio"], float)
    assert isinstance(policy["triggered"], bool)

    assert "recipe" in data
    recipe = data["recipe"]
    assert recipe["recipe_id"].startswith("recipe:auto:")
    assert isinstance(recipe["block_levels"], dict)
    for _aid, lev in recipe["block_levels"].items():
        assert isinstance(lev, str)
        assert lev in ("L3_FULL", "L4_STUB", "L0_METADATA", "L1_PREVIEW")
    assert recipe["pinned_atoms"] == []
    assert recipe["operations"] == []

    meta = recipe["metadata"]
    assert meta["source"] == "auto"
    assert meta["finalized_at"] is None
    assert isinstance(meta["estimated_tokens_in"], int)
    assert isinstance(meta["estimated_tokens_saved"], int)
    assert meta["apply_status"] == "not_applied"

    assert "preview" in data
    preview = data["preview"]
    assert isinstance(preview["total_original_tokens"], int)
    assert isinstance(preview["total_rewritten_tokens"], int)
    assert isinstance(preview["per_atom_diff"], list)
    for d in preview["per_atom_diff"]:
        assert isinstance(d["level"], str)


def test_proposal_uses_cached_l2_when_auto_opted_in():
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.observe.tokens import build_counter

    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        context_window=ContextWindowConfig(
            default=100,
            per_model_prefix={"claude-sonnet-4": 100},
        ),
        blocks=BlocksConfig(
            summarizer=SummaryConfig(enabled=True, provider="static", model="static-summary-v1")
        ),
        auto={"threshold_hard": 0.85, "threshold_soft": 0.70, "allow_l2_summary": True},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)
    raw = _proposal_raw()
    _emit_turn_with_raw(
        store,
        "prop_l2",
        "sess_l2",
        raw,
        fmt="anthropic",
        model="claude-sonnet-4",
    )
    counter = build_counter(cfg.token_counter.type)
    atoms = group_atoms(raw, "anthropic", "prop_l2", "sess_l2", counter)
    recent_ids = {a.atom_id for a in sorted(atoms, key=lambda a: a.position)[-6:]}
    target_atom = next(a for a in atoms if not a.protected and a.atom_id not in recent_ids)
    _attach_summary_lookup(store, target_atom.content_hash, "Cached auto proposal summary.")
    conv_id = _get_conv_id(c)

    r = c.get(f"/_api/conversations/{conv_id}/proposal")

    assert r.status_code == 200
    data = r.json()
    assert data["recipe"]["block_levels"][str(target_atom.atom_id)] == "L2_SUMMARY"
    diff = {
        item["atom_id"]: item["level"]
        for item in data["preview"]["per_atom_diff"]
        if item["changed"]
    }
    assert diff[str(target_atom.atom_id)] == "L2_SUMMARY"


def test_proposal_session_id_filter():
    c, store = _setup_proposal_env()
    conv_id = _get_conv_id(c)

    r = c.get(f"/_api/conversations/{conv_id}/proposal?session_id=sess_prop")
    assert r.status_code == 200
    assert r.json()["session_id"] == "sess_prop"


def test_proposal_invalid_session():
    c, store = _setup_proposal_env()
    conv_id = _get_conv_id(c)

    r = c.get(f"/_api/conversations/{conv_id}/proposal?session_id=sess_nonexistent")
    assert r.status_code == 400
    assert r.json()["code"] == "invalid_session"


def test_proposal_no_turns():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _proposal_raw()
    _emit_turn_with_raw(store, "prop_nt", "sess_nt", raw, fmt="anthropic", model="claude-sonnet-4")

    conv_id = _get_conv_id(c)
    store.delete_sessions(["sess_nt"])

    r = c.get("/_api/conversations")
    if r.json()["total_count"] == 0:
        return

    r = c.get(f"/_api/conversations/{conv_id}/proposal")
    if r.status_code == 404:
        assert r.json()["code"] in ("not_found", "no_turns")


def test_proposal_no_raw_request():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    _emit_turn(store, "prop_nr", "sess_nr")

    r = c.get("/_api/conversations")
    if r.json()["total_count"] == 0:
        return
    conv_id = r.json()["conversations"][0]["conversation_id"]

    r = c.get(f"/_api/conversations/{conv_id}/proposal")
    assert r.status_code == 404
    assert r.json()["code"] == "no_raw_request"


def test_proposal_transparent_mode():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        mode={"default": "transparent"},
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _proposal_raw()
    _emit_turn_with_raw(store, "prop_tm", "sess_tm", raw, fmt="anthropic", model="claude-sonnet-4")
    conv_id = _get_conv_id(c)

    r = c.get(f"/_api/conversations/{conv_id}/proposal")
    assert r.status_code == 200


def test_proposal_not_persisted():
    c, store = _setup_proposal_env()
    conv_id = _get_conv_id(c)

    c.get(f"/_api/conversations/{conv_id}/proposal")
    assert not hasattr(store, "_recipes") or len(getattr(store, "_recipes", {})) == 0
    assert not hasattr(store, "list_recipes")


def test_proposal_conversation_not_found():
    c, store = _setup_proposal_env()

    r = c.get("/_api/conversations/conv:nonexistent0000/proposal")
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


def test_proposal_block_levels_string_enum():
    c, store = _setup_proposal_env()
    conv_id = _get_conv_id(c)

    r = c.get(f"/_api/conversations/{conv_id}/proposal")
    assert r.status_code == 200
    data = r.json()
    for aid, lev in data["recipe"]["block_levels"].items():
        assert isinstance(lev, str), f"expected str for {aid}, got {type(lev)}"
        assert lev in ("L0_METADATA", "L1_PREVIEW", "L3_FULL", "L4_STUB")


def test_preview_unknown_pinned_atom():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)

    raw = _preview_raw()
    _emit_turn_with_raw(
        store, "preview_upa", "sess_upa", raw, fmt="anthropic", model="claude-sonnet-4"
    )

    r = c.post(
        "/_api/recipes/preview",
        json={
            "turn_id": "preview_upa",
            "block_levels": {},
            "pinned_atoms": ["atom:nonexistent_pinned"],
            "operations": [],
        },
    )
    assert r.status_code == 400
    assert r.json()["code"] == "unknown_atom"


# ---------------------------------------------------------------------------
# HITL hold-next / pending route tests
# ---------------------------------------------------------------------------


def _recipe_for_hold(request_id: str) -> Recipe:
    return Recipe(
        recipe_id=f"recipe:auto:{request_id}:test",
        request_id=request_id,
        conversation_id=None,
        session_id="s1",
        base_request_id=request_id,
        block_levels={AtomId("a1"): Level.L3_FULL},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=0.0,
            finalized_at=None,
            estimated_tokens_in=100,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )


@pytest.fixture
def hitl_client():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        hitl=HitlConfig(
            enabled=True,
            trigger=HitlTriggerConfig(manual_hold_next=True),
        ),
    )
    app = create_app(cfg, bus, store)
    c = TestClient(app, raise_server_exceptions=False)
    return c, bus, store, app


@pytest.fixture
def hitl_disabled_client():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        hitl=HitlConfig(enabled=False),
    )
    app = create_app(cfg, bus, store)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def manual_disabled_client():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        hitl=HitlConfig(
            enabled=True,
            trigger=HitlTriggerConfig(manual_hold_next=False),
        ),
    )
    app = create_app(cfg, bus, store)
    return TestClient(app, raise_server_exceptions=False)


def test_hold_next_status_initial(hitl_client):
    c, *_ = hitl_client
    r = c.get("/_api/hitl/hold-next")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "disarmed"
    assert data["scope"] == "global"


def test_hold_next_arm_success(hitl_client):
    c, *_ = hitl_client
    r = c.post("/_api/hitl/hold-next")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "armed"
    assert data["scope"] == "global"

    r2 = c.get("/_api/hitl/hold-next")
    assert r2.json()["status"] == "armed"


def test_hold_next_arm_hitl_disabled(hitl_disabled_client):
    r = hitl_disabled_client.post("/_api/hitl/hold-next")
    assert r.status_code == 403
    data = r.json()
    assert data["code"] == "hitl_disabled"
    assert "hitl.enabled" in data["error"]


def test_hold_next_arm_manual_disabled(manual_disabled_client):
    r = manual_disabled_client.post("/_api/hitl/hold-next")
    assert r.status_code == 403
    data = r.json()
    assert data["code"] == "manual_hold_disabled"
    assert "manual_hold_next" in data["error"]


def test_hold_next_clear(hitl_client):
    c, *_ = hitl_client
    c.post("/_api/hitl/hold-next")
    r = c.delete("/_api/hitl/hold-next")
    assert r.status_code == 200
    assert r.json()["status"] == "disarmed"
    assert c.get("/_api/hitl/hold-next").json()["status"] == "disarmed"


def test_hold_next_clear_idempotent(hitl_client):
    c, *_ = hitl_client
    r = c.delete("/_api/hitl/hold-next")
    assert r.status_code == 200
    assert r.json()["status"] == "disarmed"


def test_pending_empty(hitl_client):
    c, *_ = hitl_client
    r = c.get("/_api/hitl/pending")
    assert r.status_code == 200
    assert r.json()["pending"] == []


@pytest.mark.asyncio
async def test_pending_with_held_request(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    proposed = _recipe_for_hold("h1")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("h1", "s1", None, proposed, timeout_s=5.0)
        )
        await asyncio.sleep(0.05)

        r = await ac.get("/_api/hitl/pending")
        data = r.json()
        assert len(data["pending"]) == 1
        assert data["pending"][0]["request_id"] == "h1"
        assert data["pending"][0]["elapsed_seconds"] >= 0.0

        coordinator.cancel("h1", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_pending_cleared_after_release(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    proposed = _recipe_for_hold("h2")
    user_recipe = _recipe_for_hold("h2")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("h2", "s1", None, proposed, timeout_s=5.0)
        )
        await asyncio.sleep(0.05)

        r = await ac.get("/_api/hitl/pending")
        assert len(r.json()["pending"]) == 1

        coordinator.release("h2", user_recipe)
        await hold_task

        r = await ac.get("/_api/hitl/pending")
        assert r.json()["pending"] == []


@pytest.mark.asyncio
async def test_pending_cleared_after_timeout(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    proposed = _recipe_for_hold("h3")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        await coordinator.hold("h3", "s1", None, proposed, timeout_s=0.01)

        r = await ac.get("/_api/hitl/pending")
        assert r.json()["pending"] == []


# ---------------------------------------------------------------------------
# M7 HITL detail / release / use-auto route tests
# ---------------------------------------------------------------------------


def _review_for_hold(
    request_id: str,
    session_id: str = "s1",
    conversation_id: str | None = None,
) -> PendingReview:
    proposed = Recipe(
        recipe_id=f"recipe:auto:{request_id}:test",
        request_id=request_id,
        conversation_id=conversation_id,
        session_id=session_id,
        base_request_id=request_id,
        block_levels={
            AtomId("a_prot"): Level.L3_FULL,
            AtomId("a_free"): Level.L3_FULL,
        },
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=0.0,
            finalized_at=None,
            estimated_tokens_in=200,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )
    from ctxpress.blocks.model import Atom, AtomKind, CompactGroup, RawRequestRef

    atoms = [
        Atom(
            atom_id=AtomId("a_prot"),
            content_hash="ch_prot",
            request_id=request_id,
            conversation_id=conversation_id,
            session_id=session_id,
            position=0,
            raw_ref=RawRequestRef(request_id=request_id, json_paths=("/system",)),
            json_paths=("/system",),
            kind=AtomKind.SYSTEM_PROMPT,
            tokens=100,
            summary_l1="protected atom",
            protected=True,
        ),
        Atom(
            atom_id=AtomId("a_free"),
            content_hash="ch_free",
            request_id=request_id,
            conversation_id=conversation_id,
            session_id=session_id,
            position=1,
            raw_ref=RawRequestRef(request_id=request_id, json_paths=("/messages/0",)),
            json_paths=("/messages/0",),
            kind=AtomKind.ASSISTANT_MSG,
            tokens=100,
            summary_l1="free atom",
            protected=False,
        ),
    ]
    return PendingReview(
        request_id=request_id,
        session_id=session_id,
        conversation_id=conversation_id,
        format="anthropic",
        model="claude-3-opus",
        proposed_recipe=proposed,
        atoms=atoms,
        compact_groups=[
            CompactGroup(
                group_id="cg:m7",
                kind=AtomKind.SYSTEM_PROMPT,
                position=0,
                atom_ids=(AtomId("a_prot"),),
                tokens=100,
                summary_l1="prot group",
                protected=True,
            ),
            CompactGroup(
                group_id="cg:m7b",
                kind=AtomKind.ASSISTANT_MSG,
                position=1,
                atom_ids=(AtomId("a_free"),),
                tokens=100,
                summary_l1="free group",
                protected=False,
            ),
        ],
        preview={
            "total_original_tokens": 200,
            "total_rewritten_tokens": 150,
            "estimated_tokens_saved": 50,
            "changed_atoms": [],
            "per_atom_diff": [],
        },
        raw_body={
            "model": "claude-3-opus",
            "system": "protected atom",
            "messages": [{"role": "assistant", "content": "free atom raw body"}],
        },
    )


def _episode_review_for_hold(request_id: str) -> PendingReview:
    from ctxpress.blocks.model import Atom, AtomKind, CompactGroup, RawRequestRef

    atom_one = AtomId("a_one")
    atom_two = AtomId("a_two")
    proposed = Recipe(
        recipe_id=f"recipe:auto:{request_id}:episode",
        request_id=request_id,
        conversation_id=None,
        session_id="s_episode",
        base_request_id=request_id,
        block_levels={atom_one: Level.L3_FULL, atom_two: Level.L3_FULL},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=0.0,
            finalized_at=None,
            estimated_tokens_in=75,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )
    atoms = [
        Atom(
            atom_id=atom_one,
            content_hash="ch_one",
            request_id=request_id,
            conversation_id=None,
            session_id="s_episode",
            position=0,
            raw_ref=RawRequestRef(request_id=request_id, json_paths=("/messages/0",)),
            json_paths=("/messages/0",),
            kind=AtomKind.ASSISTANT_MSG,
            tokens=50,
            summary_l1="first assistant note",
            protected=False,
        ),
        Atom(
            atom_id=atom_two,
            content_hash="ch_two",
            request_id=request_id,
            conversation_id=None,
            session_id="s_episode",
            position=1,
            raw_ref=RawRequestRef(request_id=request_id, json_paths=("/messages/1",)),
            json_paths=("/messages/1",),
            kind=AtomKind.ASSISTANT_MSG,
            tokens=25,
            summary_l1="second assistant note",
            protected=False,
        ),
    ]
    return PendingReview(
        request_id=request_id,
        session_id="s_episode",
        conversation_id=None,
        format="anthropic",
        model="claude-3-opus",
        proposed_recipe=proposed,
        atoms=atoms,
        compact_groups=[
            CompactGroup(
                group_id="cg:episode",
                kind=AtomKind.ASSISTANT_MSG,
                position=0,
                atom_ids=(atom_one, atom_two),
                tokens=75,
                summary_l1="assistant episode",
                protected=False,
            )
        ],
        preview={
            "total_original_tokens": 75,
            "total_rewritten_tokens": 75,
            "estimated_tokens_saved": 0,
            "changed_atoms": [],
            "per_atom_diff": [],
        },
        raw_body={
            "model": "claude-3-opus",
            "messages": [
                {"role": "assistant", "content": "first assistant note"},
                {"role": "assistant", "content": "second assistant note"},
            ],
        },
    )


def test_tui_hitl_review_dto_episode_rows_include_children_and_aggregate_costs():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        hitl=HitlConfig(enabled=True),
    )
    app = create_app(cfg, bus, store)
    app.state.coordinator._reviews["episode_dto"] = _episode_review_for_hold("episode_dto")
    c = TestClient(app, raise_server_exceptions=False)

    r = c.get("/_api/tui/hitl-review/episode_dto")

    assert r.status_code == 200
    data = r.json()
    assert data["view_mode"] == "episode"
    assert [block["block_id"] for block in data["atom_blocks"]] == ["a_one", "a_two"]
    assert len(data["blocks"]) == 1
    episode = data["blocks"][0]
    assert episode["block_id"] == "cg:episode"
    assert episode["block_type"] == "episode"
    assert episode["row_type"] == "episode"
    assert episode["resolved_atom_ids"] == ["a_one", "a_two"]
    assert episode["tokens"] == 75
    assert episode["token_cost_by_depth"]["full"] == 75
    assert episode["token_cost_by_depth"]["omit"] == 0
    assert episode["available_depths"] == ["metadata", "preview", "full", "stub", "omit"]
    assert episode["summary_status"] == "summary_unavailable"
    assert episode["cache_risk"] == "cache_risk_unknown"
    assert episode["protected"] is False
    assert episode["child_count"] == 2
    assert [child["block_id"] for child in episode["children"]] == ["a_one", "a_two"]
    assert all(child["parent_block_id"] == "cg:episode" for child in episode["children"])
    assert all(child["row_type"] == "atom" for child in episode["children"])
    assert len(episode["source_refs"]) == 2


def test_tui_action_preview_accepts_episode_block_and_resolves_children():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        hitl=HitlConfig(enabled=True),
    )
    app = create_app(cfg, bus, store)
    app.state.coordinator._reviews["episode_preview"] = _episode_review_for_hold("episode_preview")
    c = TestClient(app, raise_server_exceptions=False)

    r = c.post(
        "/_api/tui/action-preview",
        json={
            "request_id": "episode_preview",
            "action": "set_depth",
            "target_block_id": "cg:episode",
            "from_depth": "full",
            "to_depth": "omit",
        },
    )

    assert r.status_code == 200
    preview = r.json()["preview"]
    assert preview["status"] == "ok"
    assert preview["effective_depth"] == "omit"
    assert preview["tokens_before"] == 75
    assert preview["tokens_after"] == 0
    assert preview["estimated_tokens_saved"] == 75
    assert "cache_risk_unknown" in preview["warnings"]


def test_hitl_preview_accepts_episode_resolved_atom_body():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        hitl=HitlConfig(enabled=True),
    )
    app = create_app(cfg, bus, store)
    app.state.coordinator._reviews["episode_body"] = _episode_review_for_hold("episode_body")
    c = TestClient(app, raise_server_exceptions=False)

    r = c.post(
        "/_api/hitl/episode_body/preview",
        json={
            "block_levels": {"a_one": "L1_PREVIEW", "a_two": "L1_PREVIEW"},
            "pinned_atoms": [],
            "omitted_atoms": [],
            "operations": [
                {"op": "SET_LEVEL", "atom_id": "a_one", "args": {"level": "L1_PREVIEW"}},
                {"op": "SET_LEVEL", "atom_id": "a_two", "args": {"level": "L1_PREVIEW"}},
            ],
        },
    )

    assert r.status_code == 200
    data = r.json()
    assert data["changed_atoms"] == ["a_one", "a_two"]
    assert {diff["atom_id"]: diff["level"] for diff in data["per_atom_diff"]} == {
        "a_one": "L1_PREVIEW",
        "a_two": "L1_PREVIEW",
    }


@pytest.mark.asyncio
async def test_tui_requests_prioritize_active_pending_review(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    _emit_turn(store, "done1", "sess_done")
    coordinator = app.state.coordinator
    review = _review_for_hold("pending_tui", session_id="sess_pending")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold(
                "pending_tui",
                "sess_pending",
                None,
                proposed,
                timeout_s=5.0,
                review=review,
            )
        )
        await asyncio.sleep(0.05)
        try:
            r = await ac.get(
                "/_api/tui/requests",
                params={"selected_request_id": "done1"},
            )
            assert r.status_code == 200
            data = r.json()
            assert data["selected_request_id"] == "pending_tui"
            assert data["requests"][0]["request_id"] == "pending_tui"
            assert data["requests"][0]["state"] == "hitl_pending"
            assert data["requests"][0]["plan_state"] == "draft"
            assert data["requests"][0]["model"] == "claude-3-opus"
            assert data["requests"][0]["tokens"] == 200
            assert data["requests"][0]["started_at"] > 0
            assert data["requests"][1]["request_id"] == "done1"
            assert data["requests"][1]["started_at"] > 0
            assert data["conversations"][0]["started_at"] > 0
            assert data["conversations"][0]["last_seen"] > 0
            assert data["conversations"][0]["turns"][0]["started_at"] > 0

            review_response = await ac.get("/_api/tui/hitl-review/pending_tui")
            assert review_response.status_code == 200
            assert review_response.json()["request_id"] == "pending_tui"
        finally:
            coordinator.cancel("pending_tui", proposed)
            await hold_task


@pytest.mark.asyncio
async def test_pending_detail_success(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("d1")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("d1", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.get("/_api/hitl/pending/d1")
        assert r.status_code == 200
        data = r.json()
        assert data["request_id"] == "d1"
        assert data["format"] == "anthropic"
        assert data["model"] == "claude-3-opus"
        assert len(data["atoms"]) == 2
        assert data["view_mode"] == "compact"
        assert data["segment_status"]["reason"] == "no_segment"
        assert len(data["segments"]) == 2
        assert len(data["compact_groups"]) == 2
        assert data["proposed_recipe"]["recipe_id"] == proposed.recipe_id
        assert data["preview"]["total_original_tokens"] == 200
        assert data["preview"]["changed_atoms"] == []
        assert isinstance(data["preview"]["per_atom_diff"], list)

        coordinator.cancel("d1", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_pending_preview_reflects_current_edit(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("d_preview")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("d_preview", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/d_preview/preview",
            json={
                "block_levels": {"a_free": "L4_STUB"},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 200
        data = r.json()
        assert data["request_id"] == "d_preview"
        assert data["changed_atoms"] == ["a_free"]
        diff = next(d for d in data["per_atom_diff"] if d["atom_id"] == "a_free")
        assert diff["level"] == "L4_STUB"
        assert diff["changed"] is True
        assert "[ctxpress stub" in data["rewritten_request"]["messages"][0]["content"]
        content_diff = next(d for d in data["content_diffs"] if d["atom_id"] == "a_free")
        assert content_diff["original_text"] == "free atom raw body"
        assert "[ctxpress stub" in content_diff["rewritten_text"]
        assert content_diff["level"] == "L4_STUB"

        coordinator.cancel("d_preview", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_pending_preview_accepts_tui_draft_omit(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("d_preview_omit")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("d_preview_omit", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/d_preview_omit/preview",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "omitted_atoms": ["a_free"],
                "operations": [],
            },
        )

        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "ok"
        assert data["omitted_atoms"] == ["a_free"]
        assert data["changed_atoms"] == ["a_free"]
        assert data["rewritten_request"]["messages"] == []
        assert data["estimated_tokens_saved"] > 0

        coordinator.cancel("d_preview_omit", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_pending_preview_rejects_protected_omit(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("d_preview_protected_omit")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold(
                "d_preview_protected_omit",
                "s1",
                None,
                proposed,
                timeout_s=5.0,
                review=review,
            )
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/d_preview_protected_omit/preview",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "omitted_atoms": ["a_prot"],
                "operations": [],
            },
        )

        assert r.status_code == 400
        assert r.json()["code"] == "protected_atom"

        coordinator.cancel("d_preview_protected_omit", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_pending_preview_l2_uses_runtime_ready_summary(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("d_preview_l2")
    proposed = review.proposed_recipe

    class FakeSummaryScheduler:
        def status_for_atoms(self, atoms):
            return {
                str(atom.atom_id): {
                    "atom_id": str(atom.atom_id),
                    "status": "ready" if atom.atom_id == AtomId("a_free") else "missing",
                    "summary_text": "Runtime ready summary."
                    if atom.atom_id == AtomId("a_free")
                    else None,
                }
                for atom in atoms
            }

    app.state.summary_scheduler = FakeSummaryScheduler()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("d_preview_l2", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/d_preview_l2/preview",
            json={
                "block_levels": {"a_free": "L2_SUMMARY"},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 200
        data = r.json()
        diff = next(d for d in data["per_atom_diff"] if d["atom_id"] == "a_free")
        assert diff["level"] == "L2_SUMMARY"
        assert "Runtime ready summary." in data["rewritten_request"]["messages"][0]["content"]

        coordinator.cancel("d_preview_l2", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_pending_detail_triggers_segmenter_and_returns_segment_view(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("d_seg")
    proposed = review.proposed_recipe
    stored_segments = [
        Segment(
            segment_id=SegmentId("seg:hitl"),
            session_id="s1",
            label="HITL segment",
            position=0,
            atom_ids=tuple(a.atom_id for a in review.atoms),
            generated_at=10.0,
            provider="anthropic",
            model="claude-haiku",
        )
    ]

    class FakeSegmenter:
        def __init__(self) -> None:
            self.called = False
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.finished = asyncio.Event()

        async def maybe_resegment(self, session_id: str, atoms, *, force: bool = False):
            self.called = True
            self.started.set()
            assert session_id == "s1"
            assert force is True
            assert [a.atom_id for a in atoms] == [a.atom_id for a in review.atoms]
            await self.release.wait()
            store.get_segments = lambda sid: stored_segments if sid == "s1" else []
            self.finished.set()
            return stored_segments

    fake_segmenter = FakeSegmenter()
    app.state.segmenter = fake_segmenter

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("d_seg", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.get("/_api/hitl/pending/d_seg")
        data = r.json()

        await asyncio.wait_for(fake_segmenter.started.wait(), timeout=1.0)
        assert fake_segmenter.called is True
        assert data["view_mode"] == "compact"
        assert data["segment_status"]["reason"] == "no_segment"
        assert data["raw_request"]["messages"][0]["content"] == "free atom raw body"

        fake_segmenter.release.set()
        await asyncio.wait_for(fake_segmenter.finished.wait(), timeout=1.0)

        r = await ac.get("/_api/hitl/pending/d_seg")
        data = r.json()
        assert data["view_mode"] == "segment"
        assert data["segment_status"]["source"] == "store"
        assert data["segments"][0]["label"] == "HITL segment"
        assert data["raw_request"]["messages"][0]["content"] == "free atom raw body"

        coordinator.cancel("d_seg", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_pending_detail_includes_cache_warning_fields(hitl_client):
    import dataclasses

    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("d_cache")
    review = dataclasses.replace(
        review,
        raw_body={
            "model": "claude-3-opus",
            "system": [
                {
                    "type": "text",
                    "text": "protected atom",
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [{"role": "assistant", "content": "free atom raw body"}],
        },
    )
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("d_cache", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.get("/_api/hitl/pending/d_cache")
        data = r.json()

        assert data["cache_frontier"]["provider"] == "anthropic"
        assert data["cache_frontier"]["confidence"] == "high"
        assert data["cache_risks"]["a_prot"]["risk"] == "breaking"
        assert data["cache_risks"]["a_prot"]["invalidated_cached_tokens"] == 100
        assert data["cache_risks"]["a_free"]["risk"] == "safe"

        coordinator.cancel("d_cache", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_pending_detail_includes_summary_statuses_with_scheduler(tmp_path):
    import httpx

    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    bus = EventBus()
    sqlite = SqliteStore(tmp_path / "summary-route.db")
    store = WriteAheadStore(MemoryStore(), sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        hitl=HitlConfig(enabled=True),
        blocks=BlocksConfig(
            summarizer=SummaryConfig(enabled=True, provider="static", model="static-summary-v1")
        ),
    )
    app = create_app(cfg, bus, store)
    coordinator = app.state.coordinator
    review = _review_for_hold("d_sum")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("d_sum", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.get("/_api/hitl/pending/d_sum")
        assert r.status_code == 200
        data = r.json()
        assert set(data["summary_statuses"]) == {"a_prot", "a_free"}
        assert data["summary_statuses"]["a_free"]["status"] in {"queued", "running", "ready"}

        await asyncio.sleep(0.05)
        r = await ac.get("/_api/hitl/pending/d_sum")
        assert r.json()["summary_statuses"]["a_free"]["status"] == "ready"

        coordinator.cancel("d_sum", proposed)
        await hold_task

    await app.state.summary_scheduler.aclose()
    store.close()


@pytest.mark.asyncio
async def test_m6_edit_summary_requires_fresh_hash_and_becomes_effective(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("m6_summary")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("m6_summary", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        stale = await ac.put(
            "/_api/tui/blocks/a_free/summary",
            json={
                "request_id": "m6_summary",
                "target_content_hash": "old_hash",
                "summary_text": "human edited summary",
            },
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "stale_target"

        ok = await ac.put(
            "/_api/tui/blocks/a_free/summary",
            json={
                "request_id": "m6_summary",
                "target_content_hash": "ch_free",
                "summary_text": "human edited summary",
            },
        )
        assert ok.status_code == 200
        assert ok.json()["summary_artifact"]["trust_level"] == "human_verified"

        detail = await ac.get("/_api/tui/blocks/a_free?request_id=m6_summary")
        assert detail.status_code == 200
        assert detail.json()["summary_artifacts"][0]["summary_text"] == "human edited summary"

        review_resp = await ac.get("/_api/tui/hitl-review/m6_summary")
        atom = next(row for row in review_resp.json()["atom_blocks"] if row["block_id"] == "a_free")
        assert atom["summary_status"] == "ready"
        assert atom["gist"] == "human edited summary"

        coordinator.cancel("m6_summary", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_m6_candidate_confirm_reject_and_requirement_guard(hitl_client):
    import httpx

    from ctxpress.feedback.model import SemanticCandidate

    c, bus, store, app = hitl_client
    candidate = SemanticCandidate(
        candidate_id="cand_m6",
        kind="constraint",
        text="Keep raw recoverable.",
        state="candidate",
        source="rule",
        confidence=0.9,
        target_block_id="a_free",
        resolved_atom_ids=("a_free",),
        content_hash="ch_free",
        source_refs=("source:m6:/messages/0",),
        rationale="test",
        created_at=1.0,
        updated_at=1.0,
        request_id="m6_candidate",
        session_id="s1",
    )
    reject_candidate = SemanticCandidate(
        candidate_id="cand_m6_reject",
        kind="fact",
        text="Reject me.",
        state="candidate",
        source="rule",
        confidence=0.5,
        target_block_id="a_free",
        resolved_atom_ids=("a_free",),
        content_hash="ch_free",
        source_refs=(),
        rationale="test",
        created_at=1.0,
        updated_at=1.0,
        request_id="m6_candidate",
        session_id="s1",
    )
    store.write_semantic_candidate(candidate)
    store.write_semantic_candidate(reject_candidate)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        needs_guard = await ac.post(
            "/_api/tui/semantic-candidates/cand_m6/confirm",
            json={"strength": "guideline"},
        )
        assert needs_guard.status_code == 400
        assert needs_guard.json()["code"] == "missing_freshness_guard"

        needs_requirement_confirm = await ac.post(
            "/_api/tui/semantic-candidates/cand_m6/confirm",
            json={"target_content_hash": "ch_free", "strength": "requirement"},
        )
        assert needs_requirement_confirm.status_code == 400
        assert needs_requirement_confirm.json()["code"] == "requirement_confirmation_required"

        ok = await ac.post(
            "/_api/tui/semantic-candidates/cand_m6/confirm",
            json={"target_content_hash": "ch_free"},
        )
        assert ok.status_code == 200
        assert ok.json()["semantic_block"]["strength"] == "guideline"
        assert store.get_semantic_candidate("cand_m6").state == "confirmed"

        rejected = await ac.post(
            "/_api/tui/semantic-candidates/cand_m6_reject/reject",
            json={"target_content_hash": "ch_free"},
        )
        assert rejected.status_code == 200
        assert rejected.json()["candidate"]["state"] == "rejected"


@pytest.mark.asyncio
async def test_m6_save_stage_discard_and_apply_staged_plan(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("m6_stage")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("m6_stage", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        saved = await ac.post(
            "/_api/tui/recipes",
            json={
                "request_id": "m6_stage",
                "name": "Conversation draft",
                "block_levels": {"a_free": "L1_PREVIEW"},
            },
        )
        assert saved.status_code == 200
        assert saved.json()["saved_recipe"]["scope"] == "conversation"
        assert saved.json()["saved_recipe"]["status"] == "paused"
        assert saved.json()["saved_recipe"]["auto_apply"] is False
        assert store.list_saved_recipes(session_id="s1", status="active") == []

        pinned_only = await ac.post(
            "/_api/tui/recipes",
            json={
                "request_id": "m6_stage",
                "name": "Pinned draft",
                "pinned_atoms": ["a_free"],
            },
        )
        assert pinned_only.status_code == 200
        assert pinned_only.json()["saved_recipe"]["recipe_compat"]["pinned_atoms"] == ["a_free"]
        assert pinned_only.json()["saved_recipe"]["status"] == "paused"

        staged = await ac.post(
            "/_api/hitl/m6_stage/stage",
            json={"block_levels": {"a_free": "L1_PREVIEW"}},
        )
        assert staged.status_code == 200
        staged_plan_id = staged.json()["staged_plan"]["staged_plan_id"]
        assert store.get_staged_plan(staged_plan_id).status == "staged"

        review_resp = await ac.get("/_api/tui/hitl-review/m6_stage")
        assert review_resp.json()["staged_plan_count"] == 1
        assert review_resp.json()["saved_recipe_count"] == 0

        discarded = await ac.delete(f"/_api/tui/staged-plans/{staged_plan_id}")
        assert discarded.status_code == 200
        assert store.get_staged_plan(staged_plan_id).status == "discarded"

        restaged = await ac.post(
            "/_api/hitl/m6_stage/stage",
            json={"block_levels": {"a_free": "L1_PREVIEW"}},
        )
        staged_plan_id = restaged.json()["staged_plan"]["staged_plan_id"]
        applied = await ac.post(
            f"/_api/tui/staged-plans/{staged_plan_id}/apply",
            json={"cache_impact_ack": True},
        )
        assert applied.status_code == 200
        assert applied.json()["status"] == "released"
        assert store.get_staged_plan(staged_plan_id).status == "applied"

        result = await hold_task
        assert result.block_levels[AtomId("a_free")] == Level.L1_PREVIEW


@pytest.mark.asyncio
async def test_pending_detail_404(hitl_client):
    import httpx

    c, bus, store, app = hitl_client

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        r = await ac.get("/_api/hitl/pending/nonexistent")
        assert r.status_code == 404
        assert r.json()["code"] == "not_pending"


@pytest.mark.asyncio
async def test_release_success(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("rel1")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("rel1", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/rel1/release",
            json={
                "block_levels": {"a_free": "L1_PREVIEW"},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "released"
        assert data["request_id"] == "rel1"
        assert "recipe:hitl_user:" in data["recipe_id"]

        result = await hold_task
        assert result.metadata.source == "hitl_user"
        assert result.request_id == "rel1"


@pytest.mark.asyncio
async def test_release_carries_tui_draft_omitted_atoms(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("rel_omit")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("rel_omit", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/rel_omit/release",
            json={
                "block_levels": {"a_free": "L1_PREVIEW"},
                "pinned_atoms": [],
                "omitted_atoms": ["a_free"],
                "operations": [],
            },
        )
        assert r.status_code == 200

        result = await hold_task
        assert result.metadata.source == "hitl_user"
        assert result.block_levels[AtomId("a_free")] == Level.L1_PREVIEW
        assert result.omitted_atoms == {AtomId("a_free")}


@pytest.mark.asyncio
async def test_release_rejects_protected_omit(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("rel_protected_omit")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold(
                "rel_protected_omit", "s1", None, proposed, timeout_s=5.0, review=review
            )
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/rel_protected_omit/release",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "omitted_atoms": ["a_prot"],
                "operations": [],
            },
        )
        assert r.status_code == 400
        assert r.json()["code"] == "protected_atom"

        coordinator.cancel("rel_protected_omit", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_release_use_auto(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("ua1")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("ua1", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post("/_api/hitl/ua1/use-auto")
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "released"
        assert data["action"] == "use_auto"
        assert data["recipe_id"] == proposed.recipe_id

        result = await hold_task
        assert result.metadata.source == "auto"


@pytest.mark.asyncio
async def test_release_unknown_atom(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("err_ua")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("err_ua", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/err_ua/release",
            json={
                "block_levels": {"atom:nonexistent": "L1_PREVIEW"},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 400
        assert r.json()["code"] == "unknown_atom"

        coordinator.cancel("err_ua", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_release_protected_downgrade(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("err_prot")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("err_prot", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/err_prot/release",
            json={
                "block_levels": {"a_prot": "L1_PREVIEW"},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 400
        assert r.json()["code"] == "protected_atom"

        coordinator.cancel("err_prot", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_release_unsupported_op(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("err_op")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("err_op", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/err_op/release",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "operations": [{"op": "REORDER", "atom_id": "a_free", "args": {}}],
            },
        )
        assert r.status_code == 400
        assert r.json()["code"] == "unsupported_operation"

        coordinator.cancel("err_op", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_release_unsupported_op_without_atom_id(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("err_op_no_atom")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("err_op_no_atom", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/err_op_no_atom/release",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "operations": [{"op": "REORDER", "args": {}}],
            },
        )
        assert r.status_code == 400
        assert r.json()["code"] == "unsupported_operation"

        coordinator.cancel("err_op_no_atom", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_release_not_pending(hitl_client):
    import httpx

    c, bus, store, app = hitl_client

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        r = await ac.post(
            "/_api/hitl/nonexistent/release",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 404
        assert r.json()["code"] == "not_pending"


@pytest.mark.asyncio
async def test_release_clears_pending_list(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("clr1")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("clr1", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/clr1/release",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 200
        await hold_task

        r = await ac.get("/_api/hitl/pending")
        assert r.json()["pending"] == []


@pytest.mark.asyncio
async def test_release_hitl_disabled(hitl_disabled_client):
    import httpx

    app = hitl_disabled_client.app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        r = await ac.post(
            "/_api/hitl/any/release",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 403
        assert r.json()["code"] == "hitl_disabled"


@pytest.mark.asyncio
async def test_release_requires_hitl_enabled_but_not_manual_hold_next():
    import httpx

    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
        hitl=HitlConfig(
            enabled=True,
            trigger=HitlTriggerConfig(manual_hold_next=False),
        ),
    )
    app = create_app(cfg, bus, store)
    coordinator = app.state.coordinator
    review = _review_for_hold("no_manual")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("no_manual", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/no_manual/release",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 200
        await hold_task


@pytest.mark.asyncio
async def test_release_pinned_unknown_atom(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("pin_unk")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("pin_unk", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/pin_unk/release",
            json={
                "block_levels": {},
                "pinned_atoms": ["atom:nonexistent"],
                "operations": [],
            },
        )
        assert r.status_code == 400
        assert r.json()["code"] == "unknown_atom"

        coordinator.cancel("pin_unk", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_release_pinned_atom_forces_l3(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("pin_l3")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("pin_l3", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/pin_l3/release",
            json={
                "block_levels": {"a_free": "L1_PREVIEW"},
                "pinned_atoms": ["a_free"],
                "operations": [],
            },
        )
        assert r.status_code == 200

        result = await hold_task
        assert result.block_levels[AtomId("a_free")] == Level.L3_FULL


@pytest.mark.asyncio
async def test_release_l2_missing_summary(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("l2_err")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("l2_err", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/l2_err/release",
            json={
                "block_levels": {"a_free": "L2_SUMMARY"},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 400
        assert r.json()["code"] == "missing_summary"

        coordinator.cancel("l2_err", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_release_l2_with_cached_summary(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("l2_ok")
    proposed = review.proposed_recipe
    free_atom = [a for a in review.atoms if a.atom_id == AtomId("a_free")][0]
    _attach_summary_lookup(store, free_atom.content_hash, "Release cached summary.")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("l2_ok", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/l2_ok/release",
            json={
                "block_levels": {"a_free": "L2_SUMMARY"},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 200

        result = await hold_task
        assert result.block_levels[AtomId("a_free")] == Level.L2_SUMMARY


@pytest.mark.asyncio
async def test_release_l2_uses_runtime_ready_summary(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("l2_runtime")
    proposed = review.proposed_recipe

    class FakeSummaryScheduler:
        def status_for_atoms(self, atoms):
            return {
                str(atom.atom_id): {
                    "atom_id": str(atom.atom_id),
                    "status": "ready" if atom.atom_id == AtomId("a_free") else "missing",
                    "summary_text": "Release runtime summary."
                    if atom.atom_id == AtomId("a_free")
                    else None,
                }
                for atom in atoms
            }

    app.state.summary_scheduler = FakeSummaryScheduler()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("l2_runtime", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/l2_runtime/release",
            json={
                "block_levels": {"a_free": "L2_SUMMARY"},
                "pinned_atoms": [],
                "operations": [],
            },
        )
        assert r.status_code == 200

        result = await hold_task
        assert result.block_levels[AtomId("a_free")] == Level.L2_SUMMARY


@pytest.mark.asyncio
async def test_release_operation_unknown_atom(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("op_unk")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("op_unk", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/op_unk/release",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "operations": [
                    {"op": "SET_LEVEL", "atom_id": "missing", "args": {"level": "L1_PREVIEW"}}
                ],
            },
        )
        assert r.status_code == 400
        assert r.json()["code"] == "unknown_atom"

        coordinator.cancel("op_unk", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_release_operation_missing_atom_id(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("op_miss")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("op_miss", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post(
            "/_api/hitl/op_miss/release",
            json={
                "block_levels": {},
                "pinned_atoms": [],
                "operations": [{"op": "SET_LEVEL", "args": {"level": "L1_PREVIEW"}}],
            },
        )
        assert r.status_code == 400
        assert r.json()["code"] == "unknown_atom"

        coordinator.cancel("op_miss", proposed)
        await hold_task


@pytest.mark.asyncio
async def test_use_auto_preserves_auto_source(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    review = _review_for_hold("ua_src")
    proposed = review.proposed_recipe

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("ua_src", "s1", None, proposed, timeout_s=5.0, review=review)
        )
        await asyncio.sleep(0.05)

        r = await ac.post("/_api/hitl/ua_src/use-auto")
        assert r.status_code == 200

        result = await hold_task
        assert result.metadata.source == "auto"
        assert result.recipe_id == proposed.recipe_id


@pytest.mark.asyncio
async def test_use_auto_not_pending(hitl_client):
    import httpx

    c, bus, store, app = hitl_client

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        r = await ac.post("/_api/hitl/nonexistent/use-auto")
        assert r.status_code == 404
        assert r.json()["code"] == "not_pending"


@pytest.mark.asyncio
async def test_use_auto_hitl_disabled(hitl_disabled_client):
    import httpx

    app = hitl_disabled_client.app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        r = await ac.post("/_api/hitl/any/use-auto")
        assert r.status_code == 403
        assert r.json()["code"] == "hitl_disabled"


@pytest.mark.asyncio
async def test_pending_detail_no_review(hitl_client):
    import httpx

    c, bus, store, app = hitl_client
    coordinator = app.state.coordinator
    proposed = _recipe_for_hold("d_nr")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        hold_task = asyncio.ensure_future(
            coordinator.hold("d_nr", "s1", None, proposed, timeout_s=5.0)
        )
        await asyncio.sleep(0.05)

        r = await ac.get("/_api/hitl/pending/d_nr")
        assert r.status_code == 404
        assert r.json()["code"] == "not_pending"

        coordinator.cancel("d_nr", proposed)
        await hold_task
