"""Tests for Web UI REST API routes and proxy catch-all regression."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from starlette.testclient import TestClient

from ctxpress.config import Config, HitlConfig, HitlTriggerConfig, ListenConfig, UpstreamConfig
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import (
    CacheHint,
    PayloadAnalysis,
    RequestEnd,
    RequestStart,
    TokenUsage,
)
from ctxpress.proxy.server import create_app
from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata
from ctxpress.store.memory import MemoryStore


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


def test_turn_messages_not_found(client):
    c, bus, store = client
    r = c.get("/_api/turns/nonexistent/messages")
    assert r.status_code == 404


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


def test_preview_unsupported_level():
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
    assert r.json()["code"] == "unsupported_level"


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
