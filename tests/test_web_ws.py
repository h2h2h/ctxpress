"""Tests for WebSocket event streaming, unsubscribe, and heartbeat."""

from __future__ import annotations

import time

import pytest
from starlette.testclient import TestClient

from ctxpress.config import Config, ListenConfig, UpstreamConfig
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import (
    CacheHint,
    PayloadAnalysis,
    RequestStart,
)
from ctxpress.proxy.server import create_app
from ctxpress.store.memory import MemoryStore


@pytest.fixture
def app_env():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    return app, bus, store


def test_ws_hello_on_connect(app_env):
    app, bus, store = app_env
    with TestClient(app) as c, c.websocket_connect("/_ws/events") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "hello"
        assert "subscriber_id" in msg["data"]
        assert "server_version" in msg["data"]


def test_ws_receives_events(app_env):
    app, bus, store = app_env
    with TestClient(app) as c, c.websocket_connect("/_ws/events") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"

        bus.emit(
            RequestStart(
                request_id="r1",
                timestamp=time.time(),
                session_id="sess_abc",
                upstream_url="https://api.anthropic.com",
                format="anthropic",
                model="claude-sonnet-4",
                is_streaming=True,
                payload_analysis=PayloadAnalysis(
                    total_tokens=100,
                    system_tokens=10,
                    tool_definitions_tokens=20,
                    history_messages_tokens=30,
                    current_message_tokens=40,
                    history_message_count=1,
                    cache_hint=CacheHint(),
                ),
            )
        )

        msg = ws.receive_json(mode="text")
        assert msg["type"] == "RequestStart"
        assert msg["data"]["request_id"] == "r1"
        assert "raw_body" not in msg["data"]


def test_ws_disconnect_unsubscribes(app_env):
    app, bus, store = app_env
    broadcaster = app.state.broadcaster
    assert broadcaster.client_count == 0

    with TestClient(app) as c, c.websocket_connect("/_ws/events") as ws:
        ws.receive_json()
        assert broadcaster.client_count == 1

    assert broadcaster.client_count == 0


def test_ws_heartbeat(app_env):
    app, bus, store = app_env
    broadcaster = app.state.broadcaster
    broadcaster._heartbeat_s = 0.05

    with TestClient(app) as c, c.websocket_connect("/_ws/events") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"

        heartbeat = ws.receive_json(mode="text")
        assert heartbeat["type"] == "heartbeat"
        assert "timestamp" in heartbeat["data"]
