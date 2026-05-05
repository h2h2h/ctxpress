"""Tests for Web UI REST API routes and proxy catch-all regression."""

from __future__ import annotations

import json
import time

import pytest
from starlette.testclient import TestClient

from ctxpress.config import Config, ListenConfig, UpstreamConfig
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import (
    CacheHint,
    PayloadAnalysis,
    RequestEnd,
    RequestStart,
    TokenUsage,
)
from ctxpress.proxy.server import create_app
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


def test_turn_messages_not_found(client):
    c, bus, store = client
    r = c.get("/_api/turns/nonexistent/messages")
    assert r.status_code == 404


def test_turn_messages_content_and_preview():
    """M5: messages endpoint returns full content and truncated preview."""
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
        msgs = r.json()["messages"]
        assert len(msgs) == 2
        assert msgs[0]["content"] == long_text
        assert msgs[0]["preview"] == long_text[:200]
        assert msgs[1]["content"] == "short reply"
        assert msgs[1]["preview"] == "short reply"

        was.close()
        sqlite.close()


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
