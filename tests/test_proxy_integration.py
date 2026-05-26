"""End-to-end integration: real HTTP request through proxy → mock upstream.

Spins up a tiny FastAPI mock that pretends to be Anthropic, runs ctxpress
proxy in front of it, and asserts:
  1. The body bytes received by the upstream match what the client sent.
  2. The body bytes returned to the client match what the upstream sent.
  3. RequestStart + RequestEnd events were emitted with correct fields.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ctxpress.config import (
    BlocksConfig,
    Config,
    ContextWindowConfig,
    HitlConfig,
    ListenConfig,
    MemoryConfig,
    SummaryConfig,
    UpstreamConfig,
)
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import RequestEnd, RequestStart
from ctxpress.proxy.server import create_app
from ctxpress.recipe.model import Level


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class _Recorder:
    def __init__(self) -> None:
        self.bodies: list[bytes] = []
        self.headers: list[dict] = []


def _make_upstream(recorder: _Recorder) -> FastAPI:
    app = FastAPI()

    @app.post("/v1/messages")
    async def messages(request: Request):
        body = await request.body()
        recorder.bodies.append(body)
        recorder.headers.append(dict(request.headers))
        try:
            payload = json.loads(body)
        except Exception:
            payload = {}
        internal_detail = _anthropic_internal_detail_response(payload)
        if internal_detail is not None:
            return JSONResponse(internal_detail)
        if payload.get("stream"):

            async def gen():
                yield (
                    b"event: message_start\n"
                    b'data: {"type":"message_start","message":{"usage":'
                    b'{"input_tokens":42,"cache_read_input_tokens":20,'
                    b'"cache_creation_input_tokens":0}}}\n\n'
                )
                yield (
                    b"event: content_block_delta\n"
                    b'data: {"type":"content_block_delta","delta":'
                    b'{"type":"text_delta","text":"hi"}}\n\n'
                )
                yield (
                    b"event: message_delta\n"
                    b'data: {"type":"message_delta","usage":'
                    b'{"output_tokens":5}}\n\n'
                )
                yield b'event: message_stop\ndata: {"type":"message_stop"}\n\n'

            return StreamingResponse(gen(), media_type="text/event-stream")
        return JSONResponse(
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "text", "text": "hello"}],
                "usage": {
                    "input_tokens": 42,
                    "output_tokens": 7,
                    "cache_read_input_tokens": 30,
                },
            }
        )

    @app.post("/v1/chat/completions")
    async def openai_chat(request: Request):
        body = await request.body()
        recorder.bodies.append(body)
        recorder.headers.append(dict(request.headers))
        return JSONResponse(
            {
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "model": "gpt-4o",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "hello"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 30, "completion_tokens": 5, "total_tokens": 35},
            }
        )

    return app


def _anthropic_internal_detail_response(payload: dict) -> dict | None:
    if not isinstance(payload, dict):
        return None
    if "internal detail" not in _anthropic_current_user_text(payload):
        return None
    tool_names = {
        str(tool.get("name") or "")
        for tool in payload.get("tools", [])
        if isinstance(tool, dict)
    }
    if "ctxpress_list_turns" not in tool_names:
        return None
    if "unknown internal detail" in _anthropic_current_user_text(payload):
        return {
            "id": "msg_unknown_tool",
            "type": "message",
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_client_1",
                    "name": "client_side_tool",
                    "input": {"ok": True},
                }
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "output_tokens": 4},
        }
    if "loop internal detail" in _anthropic_current_user_text(payload):
        return {
            "id": "msg_loop_tool",
            "type": "message",
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_loop_1",
                    "name": "ctxpress_list_turns",
                    "input": {},
                }
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "output_tokens": 4},
        }
    results = _anthropic_tool_result_payloads(payload)
    full_text_result = next((result for result in results if "content" in result), None)
    if isinstance(full_text_result, dict):
        content = str(full_text_result.get("content") or "")
        return {
            "id": "msg_internal_detail_final",
            "type": "message",
            "role": "assistant",
            "content": [
                {
                    "type": "text",
                    "text": "internal detail final: " + content[:180],
                }
            ],
            "usage": {"input_tokens": 10, "output_tokens": 8},
        }
    turns_result = next((result for result in results if isinstance(result.get("turns"), list)), None)
    if isinstance(turns_result, dict):
        turns = turns_result.get("turns")
        first_turn = turns[0] if isinstance(turns, list) and turns else {}
        turn_id = first_turn.get("turn_id") if isinstance(first_turn, dict) else ""
        return {
            "id": "msg_internal_detail_full",
            "type": "message",
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_full_1",
                    "name": "ctxpress_full_text_retrieval",
                    "input": {"turn_id": str(turn_id)},
                }
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "output_tokens": 4},
        }
    return {
        "id": "msg_internal_detail_turns",
        "type": "message",
        "role": "assistant",
        "content": [
            {
                "type": "tool_use",
                "id": "toolu_turns_1",
                "name": "ctxpress_list_turns",
                "input": {},
            }
        ],
        "stop_reason": "tool_use",
        "usage": {"input_tokens": 10, "output_tokens": 4},
    }


def _anthropic_current_user_text(payload: dict) -> str:
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [
                str(block.get("text") or "")
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            if parts:
                return "\n".join(parts)
    return ""


def _anthropic_tool_result_payloads(payload: dict) -> list[dict]:
    rows: list[dict] = []
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return rows
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            raw = block.get("content")
            if not isinstance(raw, str):
                continue
            try:
                parsed = json.loads(raw)
            except Exception:
                continue
            if isinstance(parsed, dict):
                rows.append(parsed)
    return rows


class _ServerThread(threading.Thread):
    def __init__(self, app, host: str, port: int):
        super().__init__(daemon=True)
        self.config = uvicorn.Config(
            app, host=host, port=port, log_level="warning", access_log=False
        )
        self.server = uvicorn.Server(self.config)

    def run(self) -> None:
        self.server.run()

    def stop(self) -> None:
        self.server.should_exit = True


def _wait_for_port(host: str, port: int, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"server on {host}:{port} did not start in {timeout}s")


@pytest.fixture
def upstream_recorder():
    rec = _Recorder()
    port = _free_port()
    server = _ServerThread(_make_upstream(rec), "127.0.0.1", port)
    server.start()
    _wait_for_port("127.0.0.1", port)
    try:
        yield rec, f"http://127.0.0.1:{port}"
    finally:
        server.stop()
        server.join(timeout=3.0)


@pytest.fixture
def proxy_with_recorder(upstream_recorder):
    rec, upstream_url = upstream_recorder
    bus = EventBus()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
    )
    captured: list = []
    bus.add_callback(captured.append)

    app = create_app(cfg, bus)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        yield {
            "rec": rec,
            "upstream": upstream_url,
            "proxy_url": f"http://{cfg.listen.host}:{cfg.listen.port}",
            "events": captured,
        }
    finally:
        server.stop()
        server.join(timeout=3.0)


def test_non_streaming_body_passes_through_byte_identical(proxy_with_recorder):
    ctx = proxy_with_recorder
    body = json.dumps(
        {
            "model": "claude-sonnet-4",
            "system": "you are testing",
            "messages": [{"role": "user", "content": "hello"}],
            "max_tokens": 16,
        }
    ).encode("utf-8")

    r = httpx.post(
        ctx["proxy_url"] + "/v1/messages",
        content=body,
        headers={"content-type": "application/json"},
        timeout=10.0,
    )
    assert r.status_code == 200
    assert ctx["rec"].bodies, "upstream never saw the request"
    assert ctx["rec"].bodies[-1] == body, "upstream body diverged from client body"
    assert json.loads(r.content)["content"][0]["text"] == "hello"


def test_streaming_bytes_pass_through_byte_identical(proxy_with_recorder):
    ctx = proxy_with_recorder
    body = json.dumps(
        {
            "model": "claude-sonnet-4",
            "system": "you stream",
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 16,
            "stream": True,
        }
    ).encode("utf-8")

    with (
        httpx.Client(timeout=10.0) as client,
        client.stream(
            "POST",
            ctx["proxy_url"] + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
        ) as r,
    ):
        chunks = b"".join(r.iter_raw())

    # Upstream's expected bytes (deterministic generator above).
    expected = (
        b"event: message_start\n"
        b'data: {"type":"message_start","message":{"usage":'
        b'{"input_tokens":42,"cache_read_input_tokens":20,'
        b'"cache_creation_input_tokens":0}}}\n\n'
        b"event: content_block_delta\n"
        b'data: {"type":"content_block_delta","delta":'
        b'{"type":"text_delta","text":"hi"}}\n\n'
        b"event: message_delta\n"
        b'data: {"type":"message_delta","usage":'
        b'{"output_tokens":5}}\n\n'
        b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
    )
    assert chunks == expected
    # And upstream saw the original body.
    assert ctx["rec"].bodies[-1] == body


def test_events_emitted_for_lifecycle(proxy_with_recorder):
    ctx = proxy_with_recorder
    body = json.dumps(
        {
            "model": "claude-sonnet-4",
            "system": "events test",
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 16,
            "stream": True,
        }
    ).encode("utf-8")

    with (
        httpx.Client(timeout=10.0) as client,
        client.stream(
            "POST",
            ctx["proxy_url"] + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
        ) as r,
    ):
        for _ in r.iter_raw():
            pass

    # Give the bridge thread a moment to drain.
    deadline = time.time() + 3.0
    while time.time() < deadline:
        if any(isinstance(e, RequestEnd) for e in ctx["events"]):
            break
        time.sleep(0.05)

    starts = [e for e in ctx["events"] if isinstance(e, RequestStart)]
    ends = [e for e in ctx["events"] if isinstance(e, RequestEnd)]
    assert starts, "no RequestStart emitted"
    assert ends, "no RequestEnd emitted"

    s = starts[-1]
    e = ends[-1]
    assert s.format == "anthropic"
    assert s.is_streaming is True
    assert s.session_id.startswith("sess:"), f"unexpected session_id={s.session_id}"
    assert s.payload_analysis.total_tokens > 0
    assert e.status_code == 200
    assert e.usage is not None
    assert e.usage.input_tokens == 42
    assert e.usage.cache_read_input_tokens == 20
    assert e.usage.output_tokens == 5
    assert e.response_text_chars == len("hi")
    # The streamed text fragments are captured into a preview so the
    # inspector can show what the assistant actually said this turn.
    assert e.response_preview == "hi"
    assert e.response_text == "hi"
    assert e.response_text_truncated is False


# ---------------------------------------------------------------------------
# M8: HITL proxy rewrite E2E
# ---------------------------------------------------------------------------

_ANTHROPIC_BODY = {
    "model": "claude-sonnet-4",
    "system": "you are testing",
    "messages": [
        {"role": "user", "content": "hello from user"},
        {"role": "assistant", "content": "hi from assistant"},
        {"role": "user", "content": "the last user message"},
    ],
    "max_tokens": 16,
}

_OPENAI_BODY = {
    "model": "gpt-4o",
    "messages": [
        {"role": "system", "content": "you are testing"},
        {"role": "user", "content": "hello from user"},
        {"role": "assistant", "content": "hi from assistant"},
        {"role": "user", "content": "the last user message"},
    ],
    "max_tokens": 16,
}


@pytest.fixture
def hitl_proxy(upstream_recorder):
    rec, upstream_url = upstream_recorder
    bus = EventBus()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        hitl=HitlConfig(enabled=True, hold_timeout_seconds=3),
    )
    captured: list = []
    bus.add_callback(captured.append)

    app = create_app(cfg, bus)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        yield {
            "rec": rec,
            "upstream": upstream_url,
            "proxy_url": f"http://{cfg.listen.host}:{cfg.listen.port}",
            "events": captured,
            "app": app,
        }
    finally:
        server.stop()
        server.join(timeout=5.0)


def _anthropic_request_body(extra_messages=None):
    body = dict(_ANTHROPIC_BODY)
    msgs = list(body["messages"])
    if extra_messages:
        msgs.extend(extra_messages)
    body["messages"] = msgs
    return json.dumps(body).encode("utf-8")


def _openai_request_body(extra_messages=None):
    body = dict(_OPENAI_BODY)
    msgs = list(body["messages"])
    if extra_messages:
        msgs.extend(extra_messages)
    body["messages"] = msgs
    return json.dumps(body).encode("utf-8")


def _arm_latch(proxy_url):
    r = httpx.post(proxy_url + "/_api/hitl/hold-next", timeout=5.0)
    assert r.status_code == 200
    assert r.json()["status"] == "armed"


def _get_pending_request_id(proxy_url):
    deadline = time.time() + 2.0
    while time.time() < deadline:
        r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
        pending = r.json().get("pending", [])
        if pending:
            return pending[0]["request_id"]
        time.sleep(0.05)
    return None


def test_armed_streaming_hold_release_edited_recipe(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = json.dumps(
        {
            "model": "claude-sonnet-4",
            "system": "you stream",
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "bye"},
                {"role": "assistant", "content": "see ya"},
                {"role": "user", "content": "more"},
                {"role": "assistant", "content": "more back"},
                {"role": "user", "content": "last user msg"},
            ],
            "max_tokens": 16,
            "stream": True,
        }
    ).encode("utf-8")

    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        with (
            httpx.Client(timeout=20.0) as client,
            client.stream(
                "POST",
                proxy_url + "/v1/messages",
                content=body,
                headers={"content-type": "application/json"},
            ) as r,
        ):
            chunks = b"".join(r.iter_raw())
            assert r.status_code == 200
            assert b"event: ping" in chunks or b"event: message_start" in chunks
            assert b"event: message_start" in chunks
            assert b"event: message_stop" in chunks
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None, "streaming request should be held"

    detail = httpx.get(proxy_url + f"/_api/hitl/pending/{rid}", timeout=5.0).json()
    assert detail["preview"]["total_original_tokens"] > 0
    assert isinstance(detail["preview"]["per_atom_diff"], list)
    assert len(detail["preview"]["per_atom_diff"]) == len(detail["atoms"])
    unprotected = [a for a in detail["atoms"] if not a["protected"]]
    assert len(unprotected) >= 1

    target_atom = unprotected[0]
    release_body = {
        "block_levels": {target_atom["atom_id"]: "L4_STUB"},
        "pinned_atoms": [],
        "operations": [],
    }

    release_r = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json=release_body,
        timeout=5.0,
    )
    assert release_r.status_code == 200
    t_done.wait(timeout=10.0)

    upstream_body = ctx["rec"].bodies[-1]
    assert upstream_body != body
    assert b"[ctxpress stub" in upstream_body


def test_hold_next_consumed_only_once(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body1 = _anthropic_request_body()
    proxy_url = ctx["proxy_url"]

    def _send(b):
        return httpx.post(
            proxy_url + "/v1/messages",
            content=b,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

    t1_done = threading.Event()
    t1_result = [None]

    def _t1():
        t1_result[0] = _send(body1)
        t1_done.set()

    threading.Thread(target=_t1, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    body2 = _anthropic_request_body()
    r2 = _send(body2)
    assert r2.status_code == 200
    assert ctx["rec"].bodies[-1] == body2

    release_r = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json={"block_levels": {}, "pinned_atoms": [], "operations": []},
        timeout=5.0,
    )
    assert release_r.status_code == 200
    t1_done.wait(timeout=5.0)


def test_threshold_trigger_holds_without_manual_latch(upstream_recorder):
    rec, upstream_url = upstream_recorder
    bus = EventBus()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(
            default=10,
            per_model_prefix={"claude-sonnet-4": 10},
        ),
        hitl=HitlConfig(enabled=True, manual_only=False, hold_timeout_seconds=3),
    )
    app = create_app(cfg, bus)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        proxy_url = f"http://{cfg.listen.host}:{cfg.listen.port}"
        body = _anthropic_request_body(
            [
                {"role": "assistant", "content": "older assistant context " * 20},
                {"role": "user", "content": "older user context " * 20},
            ]
        )

        t_done = threading.Event()

        def _send():
            r = httpx.post(
                proxy_url + "/v1/messages",
                content=body,
                headers={"content-type": "application/json"},
                timeout=10.0,
            )
            assert r.status_code == 200
            t_done.set()

        threading.Thread(target=_send, daemon=True).start()

        rid = _get_pending_request_id(proxy_url)
        assert rid is not None, "threshold should hold without manual latch"

        release_r = httpx.post(
            proxy_url + f"/_api/hitl/{rid}/use-auto",
            timeout=5.0,
        )
        assert release_r.status_code == 200
        t_done.wait(timeout=5.0)
        assert rec.bodies, "request should resume after threshold-triggered hold"
    finally:
        server.stop()
        server.join(timeout=5.0)


def test_manual_only_hitl_skips_threshold_hold(upstream_recorder):
    rec, upstream_url = upstream_recorder
    bus = EventBus()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(
            default=10,
            per_model_prefix={"claude-sonnet-4": 10},
        ),
        hitl=HitlConfig(enabled=True, hold_timeout_seconds=3),
    )
    app = create_app(cfg, bus)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        proxy_url = f"http://{cfg.listen.host}:{cfg.listen.port}"
        body = _anthropic_request_body(
            [
                {"role": "assistant", "content": "older assistant context " * 20},
                {"role": "user", "content": "older user context " * 20},
            ]
        )

        response = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert response.status_code == 200
        assert rec.bodies[-1] == body
        pending = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0).json()["pending"]
        assert pending == []
    finally:
        server.stop()
        server.join(timeout=5.0)


def test_hold_release_edited_recipe_upstream_receives_rewritten(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = _anthropic_request_body(
        [
            {"role": "assistant", "content": "mid assistant msg"},
            {"role": "user", "content": "mid user msg"},
            {"role": "assistant", "content": "another asst"},
            {"role": "user", "content": "another user"},
            {"role": "assistant", "content": "more asst"},
            {"role": "user", "content": "more user"},
        ]
    )
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    detail = httpx.get(proxy_url + f"/_api/hitl/pending/{rid}", timeout=5.0).json()
    unprotected = [a for a in detail["atoms"] if not a["protected"]]
    assert len(unprotected) >= 1

    target_atom = unprotected[0]
    release_body = {
        "block_levels": {target_atom["atom_id"]: "L4_STUB"},
        "pinned_atoms": [],
        "operations": [],
    }

    release_r = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json=release_body,
        timeout=5.0,
    )
    assert release_r.status_code == 200
    t_done.wait(timeout=5.0)

    upstream_body = ctx["rec"].bodies[-1]
    assert upstream_body != body
    assert b"[ctxpress stub" in upstream_body


def test_hold_use_auto_upstream_receives_proposed(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = _anthropic_request_body(
        [
            {"role": "assistant", "content": "padding assistant"},
            {"role": "user", "content": "padding user"},
        ]
    )
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    use_auto_r = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/use-auto",
        timeout=5.0,
    )
    assert use_auto_r.status_code == 200
    t_done.wait(timeout=5.0)

    upstream_body = ctx["rec"].bodies[-1]
    upstream_parsed = json.loads(upstream_body)
    assert upstream_parsed["model"] == "claude-sonnet-4"


def test_hold_timeout_upstream_receives_fallback(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = _anthropic_request_body(
        [
            {"role": "assistant", "content": "padding"},
            {"role": "user", "content": "padding"},
        ]
    )
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    t_done.wait(timeout=5.0)

    assert len(ctx["rec"].bodies) >= 1
    upstream_body = ctx["rec"].bodies[-1]
    upstream_parsed = json.loads(upstream_body)
    assert upstream_parsed["model"] == "claude-sonnet-4"


def test_apply_failure_fallback_transparent(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = _anthropic_request_body(
        [
            {"role": "assistant", "content": "padding"},
            {"role": "user", "content": "padding"},
        ]
    )
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    detail = httpx.get(proxy_url + f"/_api/hitl/pending/{rid}", timeout=5.0).json()
    protected_atoms = [a for a in detail["atoms"] if a["protected"]]
    assert len(protected_atoms) >= 1

    target_atom = protected_atoms[0]
    release_bad = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json={
            "block_levels": {target_atom["atom_id"]: "L4_STUB"},
            "pinned_atoms": [],
            "operations": [],
        },
        timeout=5.0,
    )
    assert release_bad.status_code == 400
    assert release_bad.json()["code"] == "protected_atom"

    release_ok = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json={"block_levels": {}, "pinned_atoms": [], "operations": []},
        timeout=5.0,
    )
    assert release_ok.status_code == 200
    t_done.wait(timeout=5.0)

    upstream_body = ctx["rec"].bodies[-1]
    assert upstream_body == body


def test_review_construction_failure_fallback_transparent(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = b"not json at all but with json content type"

    r = httpx.post(
        ctx["proxy_url"] + "/v1/messages",
        content=body,
        headers={"content-type": "text/plain"},
        timeout=10.0,
    )
    assert r.status_code == 200
    assert ctx["rec"].bodies[-1] == body

    r2 = httpx.get(ctx["proxy_url"] + "/_api/hitl/hold-next", timeout=5.0)
    assert r2.json()["status"] == "armed"


def test_parse_failure_latch_not_consumed(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    r = httpx.post(
        ctx["proxy_url"] + "/v1/messages",
        content=b"",
        headers={"content-type": "application/json"},
        timeout=10.0,
    )
    assert r.status_code == 200

    r2 = httpx.get(ctx["proxy_url"] + "/_api/hitl/hold-next", timeout=5.0)
    assert r2.json()["status"] == "armed"


def test_hold_next_skips_auxiliary_title_request(hitl_proxy):
    ctx = hitl_proxy
    proxy_url = ctx["proxy_url"]
    _arm_latch(proxy_url)

    aux_body = json.dumps(
        {
            "model": "mimo-v2.5-pro",
            "messages": [
                {"role": "system", "content": "You are a title generator."},
                {"role": "user", "content": "Generate a title for this conversation:"},
                {"role": "user", "content": "你是谁"},
            ],
            "max_tokens": 16,
        }
    ).encode("utf-8")

    r = httpx.post(
        proxy_url + "/v1/chat/completions",
        content=aux_body,
        headers={"content-type": "application/json"},
        timeout=10.0,
    )
    assert r.status_code == 200
    assert ctx["rec"].bodies[-1] == aux_body
    assert httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0).json()["pending"] == []
    assert httpx.get(proxy_url + "/_api/hitl/hold-next", timeout=5.0).json()["status"] == "armed"

    main_body = json.dumps(
        {
            "model": "mimo-v2.5-pro",
            "messages": [{"role": "user", "content": "你是谁"}],
            "max_tokens": 16,
        }
    ).encode("utf-8")
    t_done = threading.Event()
    result = [None]

    def _send_main():
        result[0] = httpx.post(
            proxy_url + "/v1/chat/completions",
            content=main_body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )
        t_done.set()

    threading.Thread(target=_send_main, daemon=True).start()
    rid = _get_pending_request_id(proxy_url)
    assert rid is not None, "manual hold should apply to the next non-auxiliary request"
    assert httpx.get(proxy_url + "/_api/hitl/hold-next", timeout=5.0).json()["status"] == "disarmed"

    release_r = httpx.post(proxy_url + f"/_api/hitl/{rid}/use-auto", timeout=5.0)
    assert release_r.status_code == 200
    t_done.wait(timeout=5.0)
    assert result[0] is not None
    assert result[0].status_code == 200
    assert json.loads(ctx["rec"].bodies[-1]) == json.loads(main_body)


def test_openai_synthetic_hold_release(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = _openai_request_body(
        [
            {"role": "assistant", "content": "padding asst"},
            {"role": "user", "content": "padding user"},
            {"role": "assistant", "content": "more padding"},
            {"role": "user", "content": "more user"},
            {"role": "assistant", "content": "even more"},
            {"role": "user", "content": "even more user"},
        ]
    )
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/chat/completions",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    detail = httpx.get(proxy_url + f"/_api/hitl/pending/{rid}", timeout=5.0).json()
    unprotected = [a for a in detail["atoms"] if not a["protected"]]
    assert len(unprotected) >= 1

    target_atom = unprotected[0]
    release_body = {
        "block_levels": {target_atom["atom_id"]: "L1_PREVIEW"},
        "pinned_atoms": [],
        "operations": [],
    }

    release_r = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json=release_body,
        timeout=5.0,
    )
    assert release_r.status_code == 200
    t_done.wait(timeout=5.0)

    upstream_body = ctx["rec"].bodies[-1]
    assert upstream_body != body
    assert b"[ctxpress preview" in upstream_body


def test_pending_cleaned_after_release(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = _anthropic_request_body()
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    release_r = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json={"block_levels": {}, "pinned_atoms": [], "operations": []},
        timeout=5.0,
    )
    assert release_r.status_code == 200
    t_done.wait(timeout=5.0)

    r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
    assert r.json()["pending"] == []


def test_pending_cleaned_after_timeout(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = _anthropic_request_body()
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    t_done.wait(timeout=5.0)

    deadline = time.time() + 2.0
    while time.time() < deadline:
        r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
        if not r.json()["pending"]:
            break
        time.sleep(0.05)
    else:
        r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
        assert r.json()["pending"] == []


def _wait_for_request_end(events, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if any(isinstance(e, RequestEnd) for e in events):
            return [e for e in events if isinstance(e, RequestEnd)][-1]
        time.sleep(0.05)
    return None


def test_streaming_timeout_fallback_and_cleanup(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = json.dumps(
        {
            "model": "claude-sonnet-4",
            "system": "you stream",
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "bye"},
            ],
            "max_tokens": 16,
            "stream": True,
        }
    ).encode("utf-8")

    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        with (
            httpx.Client(timeout=20.0) as client,
            client.stream(
                "POST",
                proxy_url + "/v1/messages",
                content=body,
                headers={"content-type": "application/json"},
            ) as r,
        ):
            chunks = b"".join(r.iter_raw())
            assert r.status_code == 200
            assert b"event: ping" in chunks
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    t_done.wait(timeout=10.0)

    deadline = time.time() + 2.0
    while time.time() < deadline:
        r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
        if not r.json()["pending"]:
            break
        time.sleep(0.05)
    else:
        r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
        assert r.json()["pending"] == []


def test_held_upstream_error_returns_502(upstream_recorder):
    rec, upstream_url = upstream_recorder
    bus = EventBus()
    bad_upstream_url = "http://127.0.0.1:1"
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=bad_upstream_url, timeout_s=2.0),
        hitl=HitlConfig(enabled=True, hold_timeout_seconds=10),
    )
    captured: list = []
    bus.add_callback(captured.append)

    app = create_app(cfg, bus)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)
    proxy_url = f"http://{cfg.listen.host}:{cfg.listen.port}"

    try:
        _arm_latch(proxy_url)

        body = _anthropic_request_body()
        t_done = threading.Event()

        def _send():
            r = httpx.post(
                proxy_url + "/v1/messages",
                content=body,
                headers={"content-type": "application/json"},
                timeout=15.0,
            )
            assert r.status_code == 502
            assert "ctxpress_upstream_error" in r.text
            t_done.set()

        threading.Thread(target=_send, daemon=True).start()

        rid = _get_pending_request_id(proxy_url)
        assert rid is not None

        release_r = httpx.post(
            proxy_url + f"/_api/hitl/{rid}/release",
            json={"block_levels": {}, "pinned_atoms": [], "operations": []},
            timeout=5.0,
        )
        assert release_r.status_code == 200
        t_done.wait(timeout=10.0)

        end_event = _wait_for_request_end(captured)
        assert end_event is not None
        assert end_event.status_code == 502
    finally:
        server.stop()
        server.join(timeout=5.0)


def test_held_streaming_upstream_error_in_stream(upstream_recorder):
    rec, upstream_url = upstream_recorder
    bus = EventBus()
    bad_upstream_url = "http://127.0.0.1:1"
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=bad_upstream_url, timeout_s=2.0),
        hitl=HitlConfig(enabled=True, hold_timeout_seconds=10),
    )
    captured: list = []
    bus.add_callback(captured.append)

    app = create_app(cfg, bus)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)
    proxy_url = f"http://{cfg.listen.host}:{cfg.listen.port}"

    try:
        _arm_latch(proxy_url)

        body = json.dumps(
            {
                "model": "claude-sonnet-4",
                "system": "you stream",
                "messages": [
                    {"role": "user", "content": "hi"},
                    {"role": "assistant", "content": "hello"},
                    {"role": "user", "content": "bye"},
                ],
                "max_tokens": 16,
                "stream": True,
            }
        ).encode("utf-8")

        t_done = threading.Event()

        def _send():
            r = httpx.post(
                proxy_url + "/v1/messages",
                content=body,
                headers={"content-type": "application/json"},
                timeout=15.0,
            )
            assert r.status_code == 200
            data = r.content
            assert b"ctxpress_upstream_error" in data
            t_done.set()

        threading.Thread(target=_send, daemon=True).start()

        rid = _get_pending_request_id(proxy_url)
        assert rid is not None

        release_r = httpx.post(
            proxy_url + f"/_api/hitl/{rid}/release",
            json={"block_levels": {}, "pinned_atoms": [], "operations": []},
            timeout=5.0,
        )
        assert release_r.status_code == 200
        t_done.wait(timeout=10.0)

        end_event = _wait_for_request_end(captured)
        assert end_event is not None
        assert end_event.status_code == 502
    finally:
        server.stop()
        server.join(timeout=5.0)


def test_disabled_hitl_streaming_byte_identical(proxy_with_recorder):
    ctx = proxy_with_recorder
    body = json.dumps(
        {
            "model": "claude-sonnet-4",
            "system": "you stream",
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 16,
            "stream": True,
        }
    ).encode("utf-8")

    with (
        httpx.Client(timeout=10.0) as client,
        client.stream(
            "POST",
            ctx["proxy_url"] + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
        ) as r,
    ):
        chunks = b"".join(r.iter_raw())

    expected = (
        b"event: message_start\n"
        b'data: {"type":"message_start","message":{"usage":'
        b'{"input_tokens":42,"cache_read_input_tokens":20,'
        b'"cache_creation_input_tokens":0}}}\n\n'
        b"event: content_block_delta\n"
        b'data: {"type":"content_block_delta","delta":'
        b'{"type":"text_delta","text":"hi"}}\n\n'
        b"event: message_delta\n"
        b'data: {"type":"message_delta","usage":'
        b'{"output_tokens":5}}\n\n'
        b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
    )
    assert chunks == expected
    assert ctx["rec"].bodies[-1] == body


# ---------------------------------------------------------------------------
# M8 rev2: recipe persistence + client disconnect
# ---------------------------------------------------------------------------


@pytest.fixture
def hitl_proxy_with_sqlite(upstream_recorder, tmp_path):
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    bus = EventBus()
    db_path = tmp_path / "test_recipes.db"
    mem = MemoryStore()
    sqlite = SqliteStore(db_path)
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        hitl=HitlConfig(enabled=True, hold_timeout_seconds=10),
    )
    captured: list = []
    bus.add_callback(captured.append)

    app = create_app(cfg, bus, store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        yield {
            "rec": rec,
            "proxy_url": f"http://{cfg.listen.host}:{cfg.listen.port}",
            "events": captured,
            "db_path": db_path,
            "sqlite": sqlite,
        }
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_hold_release_records_recipe_in_sqlite(hitl_proxy_with_sqlite):
    ctx = hitl_proxy_with_sqlite
    _arm_latch(ctx["proxy_url"])

    large_text = "x" * 2000
    body = _anthropic_request_body(
        [
            {"role": "assistant", "content": large_text},
            {"role": "user", "content": large_text},
            {"role": "assistant", "content": large_text},
            {"role": "user", "content": large_text},
            {"role": "assistant", "content": large_text},
            {"role": "user", "content": large_text},
        ]
    )
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=15.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    detail = httpx.get(proxy_url + f"/_api/hitl/pending/{rid}", timeout=5.0).json()
    unprotected = [a for a in detail["atoms"] if not a["protected"]]
    assert len(unprotected) >= 1

    release_body = {
        "block_levels": {a["atom_id"]: "L4_STUB" for a in unprotected},
        "pinned_atoms": [],
        "operations": [],
    }

    release_r = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json=release_body,
        timeout=5.0,
    )
    assert release_r.status_code == 200
    t_done.wait(timeout=10.0)

    sqlite = ctx["sqlite"]
    rows = sqlite._conn.execute("SELECT * FROM recipes").fetchall()
    assert len(rows) == 1

    cols = [desc[0] for desc in sqlite._conn.execute("SELECT * FROM recipes LIMIT 0").description]
    row = dict(zip(cols, rows[0], strict=True))

    assert row["request_id"] == rid
    assert row["source"] == "hitl_user"
    assert row["apply_status"] == "applied"
    assert row["estimated_tokens_in"] > 0
    assert row["estimated_tokens_saved"] > 0

    original_tokens = sum(a["tokens"] for a in detail["atoms"])
    assert row["estimated_tokens_in"] < original_tokens

    recipe_json = json.loads(row["recipe_json"])
    for key in recipe_json["block_levels"]:
        assert key.startswith("atom:"), f"block_levels key {key!r} is not an atom_id"


def test_hold_release_l2_summary_records_applied_recipe(hitl_proxy_with_sqlite):
    from ctxpress.blocks.summarizer import SummaryRecord

    ctx = hitl_proxy_with_sqlite
    _arm_latch(ctx["proxy_url"])

    large_text = "l2 source text " * 200
    body = _anthropic_request_body(
        [
            {"role": "assistant", "content": large_text},
            {"role": "user", "content": "current follow-up"},
        ]
    )
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=15.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    detail = httpx.get(proxy_url + f"/_api/hitl/pending/{rid}", timeout=5.0).json()
    target_atom = [a for a in detail["atoms"] if not a["protected"]][0]
    ctx["sqlite"].write_summary(
        SummaryRecord(
            content_hash=target_atom["content_hash"],
            model_key="static:static-summary-v1",
            block_kind=target_atom["kind"],
            summary_text="Cached proxy L2 summary.",
            tokens=6,
            provider="static",
            model="static-summary-v1",
            generated_at=time.time(),
        )
    )

    release_r = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json={
            "block_levels": {target_atom["atom_id"]: "L2_SUMMARY"},
            "pinned_atoms": [],
            "operations": [],
        },
        timeout=5.0,
    )
    assert release_r.status_code == 200
    t_done.wait(timeout=10.0)

    upstream_body = ctx["rec"].bodies[-1]
    assert b"[ctxpress summary:" in upstream_body
    assert b"Cached proxy L2 summary." in upstream_body

    rows = (
        ctx["sqlite"]
        ._conn.execute(
            "SELECT apply_status, recipe_json FROM recipes WHERE request_id = ?",
            (rid,),
        )
        .fetchall()
    )
    assert len(rows) == 1
    assert rows[0][0] == "applied"
    recipe_json = json.loads(rows[0][1])
    assert recipe_json["block_levels"][target_atom["atom_id"]] == Level.L2_SUMMARY


def test_auto_mode_uses_cached_l2_summary(upstream_recorder, tmp_path):
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.blocks.summarizer import SummaryRecord
    from ctxpress.observe.tokens import build_counter
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [
            {"role": "assistant", "content": "old findings " * 200},
            {"role": "user", "content": "follow up " * 200},
            {"role": "assistant", "content": "more findings " * 200},
            {"role": "user", "content": "another topic " * 200},
            {"role": "assistant", "content": "implementation notes " * 200},
            {"role": "user", "content": "debug request " * 200},
            {"role": "assistant", "content": "debug answer " * 200},
            {"role": "user", "content": "current request"},
        ],
        "max_tokens": 16,
    }
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(
            default=100,
            per_model_prefix={"claude-sonnet-4": 100},
        ),
        blocks=BlocksConfig(
            summarizer=SummaryConfig(enabled=True, provider="static", model="static-summary-v1")
        ),
        auto={
            "enabled": True,
            "threshold_soft": 0.70,
            "threshold_hard": 0.85,
            "allow_l2_summary": True,
            "l2_timeout_s": 0.01,
        },
    )
    mem = MemoryStore()
    sqlite = SqliteStore(tmp_path / "auto_l2.db")
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
    counter = build_counter(cfg.token_counter.type)
    atoms = group_atoms(raw, "anthropic", "auto-l2-req", "auto-l2-session", counter)
    recent_ids = {a.atom_id for a in sorted(atoms, key=lambda a: a.position)[-6:]}
    target_atom = next(a for a in atoms if not a.protected and a.atom_id not in recent_ids)
    sqlite.write_summary(
        SummaryRecord(
            content_hash=target_atom.content_hash,
            model_key="static:static-summary-v1",
            block_kind=target_atom.kind.value,
            summary_text="Cached direct auto L2 summary.",
            tokens=6,
            provider="static",
            model="static-summary-v1",
            generated_at=time.time(),
        )
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=json.dumps(raw).encode("utf-8"),
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        upstream_body = rec.bodies[-1]
        assert b"[ctxpress summary:" in upstream_body
        assert b"Cached direct auto L2 summary." in upstream_body

        rows = sqlite._conn.execute(
            "SELECT source, apply_status, recipe_json FROM recipes"
        ).fetchall()
        assert len(rows) == 1
        assert rows[0][0] == "auto"
        assert rows[0][1] == "applied"
        recipe_json = json.loads(rows[0][2])
        assert Level.L2_SUMMARY in recipe_json["block_levels"].values()
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_under_turn_threshold_forwards_transparent(upstream_recorder, tmp_path):
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        auto={
            "enabled": True,
            "replacement_assembly_enabled": True,
            "internal_detail_tools_enabled": True,
            "memory_retrieval_timeout_s": 0.1,
            "memory_assembly_safety_margin_tokens": 0,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    mem = MemoryStore()
    sqlite = SqliteStore(tmp_path / "auto_memory_under_threshold.db")
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [{"role": "user", "content": "first request no retrieval"}],
        "max_tokens": 16,
    }
    body = json.dumps(raw).encode("utf-8")

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        assert rec.bodies[-1] == body
        assert b"ctxpress_memory_context" not in rec.bodies[-1]
        assert b"ctxpress_list_turns" not in rec.bodies[-1]
        assert sqlite._conn.execute("SELECT count(*) FROM materialized_payloads").fetchone()[0] == 0
        forwarded = sqlite._conn.execute(
            "SELECT source, body_bytes, payload_hash, payload_json FROM forwarded_payloads"
        ).fetchone()
        assert forwarded is not None
        assert forwarded[0] == "transparent"
        assert forwarded[1] == len(body)
        assert forwarded[2].startswith("sha256:")
        assert json.loads(forwarded[3]) == raw
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_skips_tool_continuation_request(upstream_recorder, tmp_path):
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "mimo-v2.5-pro",
        "messages": [
            {"role": "user", "content": "phase seven retrieval question"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call_grep",
                        "type": "function",
                        "function": {"name": "grep", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_grep", "content": "Found 557 matches"},
        ],
    }
    fmt = detect_format(raw, "/v1/chat/completions")
    assert fmt is not None
    sqlite = SqliteStore(tmp_path / "auto_memory_tool_continuation.db")
    _write_auto_memory_fixture(sqlite, session_id=identify_session(raw, fmt))
    mem = MemoryStore()
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(default=20_000),
        auto={
            "enabled": True,
            "assembly_threshold": 0.00001,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_max_tokens": 1024,
            "memory_assembly_safety_margin_tokens": 0,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)
    body = json.dumps(raw).encode("utf-8")

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/chat/completions",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        assert rec.bodies[-1] == body
        assert sqlite._conn.execute("SELECT count(*) FROM materialized_payloads").fetchone()[0] == 0
        forwarded = sqlite._conn.execute(
            "SELECT source, payload_json FROM forwarded_payloads"
        ).fetchone()
        assert forwarded is not None
        assert forwarded[0] == "transparent"
        assert json.loads(forwarded[1]) == raw
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_retrieves_assembles_and_forwards_manifest(upstream_recorder, tmp_path):
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    db_path = tmp_path / "auto_memory.db"
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [{"role": "user", "content": "phase seven retrieval question"}],
        "max_tokens": 16,
    }
    fmt = detect_format(raw, "/v1/messages")
    assert fmt is not None
    sqlite = SqliteStore(db_path)
    _write_auto_memory_fixture(sqlite, session_id=identify_session(raw, fmt))
    mem = MemoryStore()
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(default=20_000),
        auto={
            "enabled": True,
            "assembly_threshold": 0.00001,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_max_tokens": 1024,
            "memory_assembly_safety_margin_tokens": 0,
            "legacy_manifest_assembly_enabled": True,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=json.dumps(raw).encode("utf-8"),
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        upstream_payload = json.loads(rec.bodies[-1])
        upstream_text = json.dumps(upstream_payload, ensure_ascii=False)
        assert "ctxpress_memory_context" in upstream_text
        assert "Remembered architecture decision" in upstream_text
        assert "phase seven retrieval question" in upstream_text

        recipe_rows = sqlite._conn.execute(
            "SELECT source, apply_status, recipe_json FROM recipes"
        ).fetchall()
        assert recipe_rows
        assert recipe_rows[-1][0:2] == ("auto", "applied")
        recipe_json = json.loads(recipe_rows[-1][2])
        assert recipe_json["materialized_payload"]

        materialized_rows = sqlite._conn.execute(
            "SELECT metadata_json FROM materialized_payloads"
        ).fetchall()
        assert materialized_rows
        metadata = json.loads(materialized_rows[-1][0])
        assert metadata["metadata"]["generated_by"] == "auto_memory"
        assert metadata["metadata"]["trace"]["materialization_strategy"] == "legacy_manifest"
        assert metadata["metadata"]["candidate_set"]["candidate_cards"]
        assert metadata["validation"]["status"] == "ok"
        assert sqlite._conn.execute("SELECT count(*) FROM assembly_plans").fetchone()[0] == 1
        forwarded = sqlite._conn.execute(
            "SELECT source, payload_json FROM forwarded_payloads"
        ).fetchone()
        assert forwarded is not None
        assert forwarded[0] == "auto_memory"
        assert "ctxpress_memory_context" in forwarded[1]
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_context_assembly_requires_materializer_flag(upstream_recorder, tmp_path):
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [{"role": "user", "content": "phase seven retrieval question"}],
        "max_tokens": 16,
    }
    fmt = detect_format(raw, "/v1/messages")
    assert fmt is not None
    sqlite = SqliteStore(tmp_path / "auto_memory_materializer_disabled.db")
    _write_auto_memory_fixture(sqlite, session_id=identify_session(raw, fmt))
    mem = MemoryStore()
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(default=20_000),
        auto={
            "enabled": True,
            "assembly_threshold": 0.00001,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_safety_margin_tokens": 0,
            "replacement_assembly_enabled": False,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)
    body = json.dumps(raw).encode("utf-8")

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        assert rec.bodies[-1] == body
        metadata = json.loads(
            sqlite._conn.execute("SELECT metadata_json FROM materialized_payloads").fetchone()[0]
        )
        assert metadata["fallback"]["reason"] == "context_assembly_materializer_disabled"
        assert metadata["metadata"]["trace"]["auto_context_state"]["state"] == "context_assembly"
        assert metadata["metadata"]["trace"]["materialization_strategy"] == "disabled"
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_replacement_omits_closed_history(upstream_recorder, tmp_path):
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [
            {"role": "user", "content": "phase seven retrieval question prior notes"},
            {
                "role": "assistant",
                "content": "Remembered architecture decision. " + ("legacy payload noise " * 700),
            },
            {"role": "user", "content": "another old question"},
            {"role": "assistant", "content": "another old answer " + ("second legacy noise " * 300)},
            {"role": "user", "content": "phase seven retrieval question"},
        ],
        "max_tokens": 16,
    }
    fmt = detect_format(raw, "/v1/messages")
    assert fmt is not None
    sqlite = SqliteStore(tmp_path / "auto_memory_replacement.db")
    _write_visible_auto_memory_fixture(
        sqlite,
        raw=raw,
        session_id=identify_session(raw, fmt),
        provider_format=fmt.name,
    )
    mem = MemoryStore()
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(default=20_000),
        auto={
            "enabled": True,
            "assembly_threshold": 0.01,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_max_tokens": 1024,
            "memory_assembly_safety_margin_tokens": 0,
            "memory_recent_full_turns": 0,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=json.dumps(raw).encode("utf-8"),
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        upstream_payload = json.loads(rec.bodies[-1])
        upstream_text = json.dumps(upstream_payload, ensure_ascii=False)
        assert len(upstream_payload["messages"]) == 2
        assert upstream_payload["system"] == "you are testing"
        assert upstream_payload["messages"][-1]["content"] == "phase seven retrieval question"
        assert "ctxpress_memory_context" in upstream_text
        assert "Remembered architecture decision" in upstream_text
        assert "legacy payload noise" not in upstream_text
        assert "second legacy noise" not in upstream_text

        materialized_rows = sqlite._conn.execute(
            "SELECT metadata_json FROM materialized_payloads"
        ).fetchall()
        assert materialized_rows
        metadata = json.loads(materialized_rows[-1][0])
        assert metadata["metadata"]["materialization_strategy"] == "replacement"
        assert metadata["diff_summary"]["estimated_tokens_saved"] > 0
        assert metadata["validation"]["status"] == "ok"
        forwarded = sqlite._conn.execute(
            "SELECT source, payload_json FROM forwarded_payloads"
        ).fetchone()
        assert forwarded is not None
        assert forwarded[0] == "auto_memory"
        assert "legacy payload noise" not in forwarded[1]
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_compresses_when_retrieval_returns_no_cards(upstream_recorder, tmp_path):
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [
            {"role": "user", "content": "old topic"},
            {"role": "assistant", "content": "old detailed answer " + ("legacy payload noise " * 700)},
            {"role": "user", "content": "second old topic"},
            {"role": "assistant", "content": "second old detailed answer " + ("more legacy noise " * 300)},
            {"role": "user", "content": "current unrelated question"},
        ],
        "max_tokens": 16,
    }
    fmt = detect_format(raw, "/v1/messages")
    assert fmt is not None
    sqlite = SqliteStore(tmp_path / "auto_memory_compression_only.db")
    _write_visible_auto_memory_compression_only_fixture(
        sqlite,
        raw=raw,
        session_id=identify_session(raw, fmt),
        provider_format=fmt.name,
    )
    was = WriteAheadStore(mem=MemoryStore(), sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(default=20_000),
        auto={
            "enabled": True,
            "assembly_threshold": 0.01,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_max_tokens": 1024,
            "memory_assembly_safety_margin_tokens": 0,
            "memory_recent_full_turns": 0,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=json.dumps(raw).encode("utf-8"),
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        upstream_payload = json.loads(rec.bodies[-1])
        upstream_text = json.dumps(upstream_payload, ensure_ascii=False)
        assert "ctxpress_memory_context" in upstream_text
        assert "Compressed Conversation History" in upstream_text
        assert "Old unrelated topic was compressed." in upstream_text
        assert "legacy payload noise" not in upstream_text

        metadata = json.loads(
            sqlite._conn.execute("SELECT metadata_json FROM materialized_payloads").fetchone()[0]
        )
        trace = metadata["metadata"]["trace"]
        assert trace["retrieval"]["fallback_reason"] == "retrieval_index_missing"
        assert trace["compression"]["compressed_events"]
        assert metadata["metadata"]["candidate_set"]["candidate_cards"] == []
        assert metadata["metadata"]["compression_plan"]["compressed_events"]
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_no_selected_cards_forwards_original(upstream_recorder, tmp_path):
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [
            {"role": "user", "content": "very old question"},
            {"role": "assistant", "content": "very old answer " + ("legacy payload noise " * 500)},
            {"role": "user", "content": "Keep this recent question."},
            {"role": "assistant", "content": "Keep this recent answer."},
            {"role": "user", "content": "phase seven retrieval question"},
        ],
        "max_tokens": 16,
    }
    fmt = detect_format(raw, "/v1/messages")
    assert fmt is not None
    sqlite = SqliteStore(tmp_path / "auto_memory_recent_full.db")
    _write_visible_auto_memory_fixture(
        sqlite,
        raw=raw,
        session_id=identify_session(raw, fmt),
        provider_format=fmt.name,
    )
    was = WriteAheadStore(mem=MemoryStore(), sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(default=20_000),
        auto={
            "enabled": True,
            "assembly_threshold": 0.01,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_max_tokens": 1024,
            "memory_assembly_safety_margin_tokens": 0,
            "memory_recent_full_turns": 1,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=json.dumps(raw).encode("utf-8"),
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        body = json.dumps(raw).encode("utf-8")
        assert rec.bodies[-1] == body
        upstream_payload = json.loads(rec.bodies[-1])
        upstream_text = json.dumps(upstream_payload, ensure_ascii=False)
        assert len(upstream_payload["messages"]) == len(raw["messages"])
        assert "Keep this recent question." in upstream_text
        assert "Keep this recent answer." in upstream_text
        assert "phase seven retrieval question" in upstream_text
        assert "legacy payload noise" in upstream_text
        assert "ctxpress_memory_context" not in upstream_text

        metadata = json.loads(
            sqlite._conn.execute("SELECT metadata_json FROM materialized_payloads").fetchone()[0]
        )
        trace = metadata["metadata"]["trace"]
        assert metadata["fallback"]["reason"] == "memory_assembly_no_selected_cards"
        assert metadata["changed_paths"] == []
        assert metadata["diff_summary"]["estimated_tokens_saved"] == 0
        assert trace["recent_full_turns"]["count"] == 1
        assert trace["recent_full_turns"]["turn_ids"]
        assert trace["fallback_reason"] == "memory_assembly_no_selected_cards"
        assert trace["add_memory"]["rejected_already_visible_count"] > 0
        assert trace["add_memory"]["accepted_card_count"] == 0
        assert trace["add_memory"]["rejected_context_coverage"][0]["reason"] == (
            "already_visible_in_context"
        )
        assert trace["assembly_plan"]["decision_trace"] == []
        forwarded = sqlite._conn.execute(
            "SELECT source, payload_json FROM forwarded_payloads"
        ).fetchone()
        assert forwarded is not None
        assert forwarded[0] == "auto_memory_fallback"
        assert json.loads(forwarded[1]) == raw
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_internal_detail_tool_loop_intercepts_calls(upstream_recorder, tmp_path):
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [
            {"role": "user", "content": "phase seven retrieval question prior notes"},
            {
                "role": "assistant",
                "content": "Remembered architecture decision. " + ("legacy payload noise " * 700),
            },
            {"role": "user", "content": "another previous memory question"},
            {"role": "assistant", "content": "another previous memory answer"},
            {"role": "user", "content": "phase seven retrieval question internal detail"},
        ],
        "max_tokens": 64,
    }
    fmt = detect_format(raw, "/v1/messages")
    assert fmt is not None
    sqlite = SqliteStore(tmp_path / "auto_memory_internal_tools.db")
    _write_visible_auto_memory_fixture(
        sqlite,
        raw=raw,
        session_id=identify_session(raw, fmt),
        provider_format=fmt.name,
    )
    mem = MemoryStore()
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(default=20_000),
        auto={
            "enabled": True,
            "assembly_threshold": 0.01,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_max_tokens": 1024,
            "memory_assembly_safety_margin_tokens": 0,
            "memory_recent_full_turns": 0,
            "replacement_assembly_enabled": True,
            "internal_detail_tools_enabled": True,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=json.dumps(raw).encode("utf-8"),
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        response_payload = r.json()
        response_text = json.dumps(response_payload, ensure_ascii=False)
        assert "internal detail final" in response_text
        assert "Remembered architecture decision" in response_text
        assert "tool_use" not in response_text
        assert len(rec.bodies) >= 3
        first_forward = json.loads(rec.bodies[-3])
        final_forward = json.loads(rec.bodies[-1])
        assert "ctxpress_list_turns" in json.dumps(first_forward, ensure_ascii=False)
        assert "ctxpress_full_text_retrieval" in json.dumps(first_forward, ensure_ascii=False)
        assert "tool_result" in json.dumps(final_forward, ensure_ascii=False)
        assert "legacy payload noise" in json.dumps(final_forward, ensure_ascii=False)

        forwarded = sqlite._conn.execute(
            "SELECT source, payload_json FROM forwarded_payloads"
        ).fetchone()
        assert forwarded is not None
        assert forwarded[0] == "auto_memory_internal_tools"
        assert "tool_result" in forwarded[1]
        metadata = json.loads(
            sqlite._conn.execute("SELECT metadata_json FROM materialized_payloads").fetchone()[0]
        )
        detail_trace = metadata["metadata"]["trace"]["internal_detail_tools"]
        assert detail_trace["enabled"] is True
        assert "ctxpress_list_turns" in detail_trace["tool_names"]
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_internal_detail_round_cap_returns_proxy_error(upstream_recorder, tmp_path):
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [
            {"role": "user", "content": "phase seven retrieval question prior notes"},
            {
                "role": "assistant",
                "content": "Remembered architecture decision. " + ("legacy payload noise " * 700),
            },
            {"role": "user", "content": "another previous memory question"},
            {"role": "assistant", "content": "another previous memory answer"},
            {"role": "user", "content": "phase seven retrieval question loop internal detail"},
        ],
        "max_tokens": 64,
    }
    fmt = detect_format(raw, "/v1/messages")
    assert fmt is not None
    sqlite = SqliteStore(tmp_path / "auto_memory_internal_tools_loop.db")
    _write_visible_auto_memory_fixture(
        sqlite,
        raw=raw,
        session_id=identify_session(raw, fmt),
        provider_format=fmt.name,
    )
    was = WriteAheadStore(mem=MemoryStore(), sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(default=20_000),
        auto={
            "enabled": True,
            "assembly_threshold": 0.01,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_max_tokens": 1024,
            "memory_assembly_safety_margin_tokens": 0,
            "memory_recent_full_turns": 0,
            "replacement_assembly_enabled": True,
            "internal_detail_tools_enabled": True,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=json.dumps(raw).encode("utf-8"),
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 502
        assert r.json()["error"]["type"] == "ctxpress_internal_tool_round_limit"
        assert len(rec.bodies) == 3
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_internal_detail_unknown_tool_is_not_swallowed(upstream_recorder, tmp_path):
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [
            {"role": "user", "content": "phase seven retrieval question prior notes"},
            {
                "role": "assistant",
                "content": "Remembered architecture decision. " + ("legacy payload noise " * 700),
            },
            {"role": "user", "content": "another previous memory question"},
            {"role": "assistant", "content": "another previous memory answer"},
            {"role": "user", "content": "phase seven retrieval question unknown internal detail"},
        ],
        "max_tokens": 64,
    }
    fmt = detect_format(raw, "/v1/messages")
    assert fmt is not None
    sqlite = SqliteStore(tmp_path / "auto_memory_internal_tools_unknown.db")
    _write_visible_auto_memory_fixture(
        sqlite,
        raw=raw,
        session_id=identify_session(raw, fmt),
        provider_format=fmt.name,
    )
    was = WriteAheadStore(mem=MemoryStore(), sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        context_window=ContextWindowConfig(default=20_000),
        auto={
            "enabled": True,
            "assembly_threshold": 0.01,
            "memory_retrieval_timeout_s": 0.5,
            "memory_assembly_max_tokens": 1024,
            "memory_assembly_safety_margin_tokens": 0,
            "memory_recent_full_turns": 0,
            "replacement_assembly_enabled": True,
            "internal_detail_tools_enabled": True,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=json.dumps(raw).encode("utf-8"),
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        response_text = json.dumps(r.json(), ensure_ascii=False)
        assert "client_side_tool" in response_text
        assert "tool_use" in response_text
        assert len(rec.bodies) == 1
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def test_auto_memory_index_missing_records_fallback(upstream_recorder, tmp_path):
    from ctxpress.memory.models import CanonicalTurn
    from ctxpress.proxy.formats import detect_format
    from ctxpress.proxy.session import identify_session
    from ctxpress.store.memory import MemoryStore
    from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

    rec, upstream_url = upstream_recorder
    raw = {
        "model": "claude-sonnet-4",
        "system": "you are testing",
        "messages": [{"role": "user", "content": "needs memory but index is missing"}],
        "max_tokens": 16,
    }
    fmt = detect_format(raw, "/v1/messages")
    assert fmt is not None
    session_id = identify_session(raw, fmt)
    sqlite = SqliteStore(tmp_path / "auto_memory_fallback.db")
    for index in range(2):
        sqlite.write_canonical_turn(
            CanonicalTurn(
                turn_id=f"turn-fallback-{index}",
                session_id=session_id,
                turn_index=index,
                timestamp=float(index),
                request_id=f"req-fallback-{index}",
                user_text=f"previous {index}",
                assistant_text=f"answer {index}",
                content_hash=f"hash-fallback-{index}",
            )
        )
    mem = MemoryStore()
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=_free_port()),
        upstream=UpstreamConfig(url=upstream_url),
        auto={
            "enabled": True,
            "assembly_threshold": 0.00001,
            "memory_retrieval_timeout_s": 0.1,
            "memory_assembly_safety_margin_tokens": 0,
            "replacement_assembly_enabled": True,
        },
        memory=MemoryConfig(enabled=True, run_after_turns=2),
    )
    app = create_app(cfg, EventBus(), store=was)
    server = _ServerThread(app, cfg.listen.host, cfg.listen.port)
    server.start()
    _wait_for_port(cfg.listen.host, cfg.listen.port)
    body = json.dumps(raw).encode("utf-8")

    try:
        r = httpx.post(
            f"http://{cfg.listen.host}:{cfg.listen.port}/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=10.0,
        )

        assert r.status_code == 200
        assert rec.bodies[-1] == body
        recipe = sqlite._conn.execute("SELECT apply_status FROM recipes").fetchone()
        assert recipe == ("fallback_transparent",)
        metadata = json.loads(
            sqlite._conn.execute("SELECT metadata_json FROM materialized_payloads").fetchone()[0]
        )
        assert metadata["fallback"]["reason"] == "memory_minimum_index_missing"
    finally:
        server.stop()
        server.join(timeout=5.0)
        was.close()


def _write_auto_memory_fixture(sqlite, *, session_id: str) -> None:
    from ctxpress.memory.embeddings import HashingEmbeddingProvider, make_embedding_record
    from ctxpress.memory.models import (
        BoundaryAnchor,
        CanonicalTurn,
        EventSummary,
        MemoryEvent,
        RawEventContextRef,
    )

    provider = HashingEmbeddingProvider()
    query_text = "phase seven retrieval question"
    vector = asyncio.run(provider.embed([query_text]))[0]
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
        turn_id="turn-memory-1",
        session_id=session_id,
        turn_index=0,
        timestamp=1.0,
        request_id="req-memory-1",
        user_text="Discuss remembered architecture decision",
        assistant_text="Remembered architecture decision: retrieve cards before assembly.",
        source_refs=("source:memory:turn1",),
        content_hash="hash-memory-1",
    )
    turn2 = CanonicalTurn(
        turn_id="turn-memory-2",
        session_id=session_id,
        turn_index=1,
        timestamp=2.0,
        request_id="req-memory-2",
        user_text="Continue phase seven design",
        assistant_text="Assembly should greedily fill the memory budget.",
        source_refs=("source:memory:turn2",),
        content_hash="hash-memory-2",
    )
    raw_ref = RawEventContextRef(
        raw_context_ref_id="rawctx-auto-memory",
        event_id="event-auto-memory",
        canonical_turn_ids=("turn-memory-1", "turn-memory-2"),
        source_refs=("source:memory:turn1", "source:memory:turn2"),
        payload_refs=("payload:req-memory-1", "payload:req-memory-2"),
    )
    sqlite.write_canonical_turn(turn1)
    sqlite.write_canonical_turn(turn2)
    sqlite.write_embedding_record(summary_ref)
    sqlite.write_embedding_record(anchor_ref)
    sqlite.write_event_summary(
        EventSummary(
            summary_id="summary-auto-memory",
            event_id="event-auto-memory",
            text="Remembered architecture decision: retrieve cards before assembly.",
            embedding_ref=summary_ref.embedding_ref,
        )
    )
    sqlite.write_boundary_anchor(
        BoundaryAnchor(
            boundary_anchor_id="anchor-auto-memory",
            from_event_id=None,
            to_event_id="event-auto-memory",
            text=query_text,
            embedding_ref=anchor_ref.embedding_ref,
        )
    )
    sqlite.write_raw_event_context_ref(raw_ref)
    sqlite.write_memory_event(
        MemoryEvent(
            event_id="event-auto-memory",
            session_id=session_id,
            conversation_id=None,
            event_index=0,
            start_turn_id="turn-memory-1",
            end_turn_id="turn-memory-2",
            start_ts=1.0,
            end_ts=2.0,
            summary_id="summary-auto-memory",
            boundary_anchor_id="anchor-auto-memory",
            raw_context_ref_id="rawctx-auto-memory",
        ),
        turn_ids=("turn-memory-1", "turn-memory-2"),
    )


def _write_visible_auto_memory_fixture(
    sqlite,
    *,
    raw: dict,
    session_id: str,
    provider_format: str,
) -> None:
    from ctxpress.memory.canonical_turns import canonical_turns_from_visible_history
    from ctxpress.memory.embeddings import HashingEmbeddingProvider, make_embedding_record
    from ctxpress.memory.models import (
        BoundaryAnchor,
        EventSummary,
        MemoryEvent,
        RawEventContextRef,
    )

    turns = canonical_turns_from_visible_history(
        session_id=session_id,
        provider_format=provider_format,
        raw_body=raw,
        current_request_id="req-visible-fixture",
        timestamp=1.0,
    )
    assert turns
    provider = HashingEmbeddingProvider()
    query_text = "phase seven retrieval question"
    vector = asyncio.run(provider.embed([query_text]))[0]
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
    for turn in turns:
        sqlite.write_canonical_turn(turn)
    source_refs = tuple(
        dict.fromkeys(source_ref for turn in turns for source_ref in turn.source_refs)
    )
    raw_ref = RawEventContextRef(
        raw_context_ref_id="rawctx-auto-memory-visible",
        event_id="event-auto-memory-visible",
        canonical_turn_ids=tuple(turn.turn_id for turn in turns),
        source_refs=source_refs,
        payload_refs=tuple(f"payload:{turn.request_id}" for turn in turns),
    )
    sqlite.write_embedding_record(summary_ref)
    sqlite.write_embedding_record(anchor_ref)
    sqlite.write_event_summary(
        EventSummary(
            summary_id="summary-auto-memory-visible",
            event_id="event-auto-memory-visible",
            text="Remembered architecture decision: retrieve cards before assembly.",
            embedding_ref=summary_ref.embedding_ref,
        )
    )
    sqlite.write_boundary_anchor(
        BoundaryAnchor(
            boundary_anchor_id="anchor-auto-memory-visible",
            from_event_id=None,
            to_event_id="event-auto-memory-visible",
            text=query_text,
            embedding_ref=anchor_ref.embedding_ref,
        )
    )
    sqlite.write_raw_event_context_ref(raw_ref)
    sqlite.write_memory_event(
        MemoryEvent(
            event_id="event-auto-memory-visible",
            session_id=session_id,
            conversation_id=None,
            event_index=0,
            start_turn_id=turns[0].turn_id,
            end_turn_id=turns[-1].turn_id,
            start_ts=turns[0].timestamp,
            end_ts=turns[-1].timestamp,
            status="closed",
            summary_id="summary-auto-memory-visible",
            boundary_anchor_id="anchor-auto-memory-visible",
            raw_context_ref_id="rawctx-auto-memory-visible",
        ),
        turn_ids=tuple(turn.turn_id for turn in turns),
    )


def _write_visible_auto_memory_compression_only_fixture(
    sqlite,
    *,
    raw: dict,
    session_id: str,
    provider_format: str,
) -> None:
    from ctxpress.memory.canonical_turns import canonical_turns_from_visible_history
    from ctxpress.memory.models import (
        BoundaryAnchor,
        EventSummary,
        MemoryEvent,
        RawEventContextRef,
    )

    turns = canonical_turns_from_visible_history(
        session_id=session_id,
        provider_format=provider_format,
        raw_body=raw,
        current_request_id="req-visible-compression-only",
        timestamp=1.0,
    )
    assert turns
    for turn in turns:
        sqlite.write_canonical_turn(turn)
    source_refs = tuple(
        dict.fromkeys(source_ref for turn in turns for source_ref in turn.source_refs)
    )
    raw_ref = RawEventContextRef(
        raw_context_ref_id="rawctx-compression-only",
        event_id="event-compression-only",
        canonical_turn_ids=tuple(turn.turn_id for turn in turns),
        source_refs=source_refs,
        payload_refs=tuple(f"payload:{turn.request_id}" for turn in turns),
    )
    sqlite.write_event_summary(
        EventSummary(
            summary_id="summary-compression-only",
            event_id="event-compression-only",
            text="Old unrelated topic was compressed.",
        )
    )
    sqlite.write_boundary_anchor(
        BoundaryAnchor(
            boundary_anchor_id="anchor-compression-only",
            from_event_id=None,
            to_event_id="event-compression-only",
            text="old unrelated topic",
        )
    )
    sqlite.write_raw_event_context_ref(raw_ref)
    sqlite.write_memory_event(
        MemoryEvent(
            event_id="event-compression-only",
            session_id=session_id,
            conversation_id=None,
            event_index=0,
            start_turn_id=turns[0].turn_id,
            end_turn_id=turns[-1].turn_id,
            start_ts=turns[0].timestamp,
            end_ts=turns[-1].timestamp,
            status="closed",
            summary_id="summary-compression-only",
            boundary_anchor_id="anchor-compression-only",
            raw_context_ref_id="rawctx-compression-only",
        ),
        turn_ids=tuple(turn.turn_id for turn in turns),
    )


def test_hold_release_identity_records_zero_saved(hitl_proxy_with_sqlite):
    ctx = hitl_proxy_with_sqlite
    _arm_latch(ctx["proxy_url"])

    body = _anthropic_request_body(
        [
            {"role": "assistant", "content": "padding"},
            {"role": "user", "content": "padding"},
        ]
    )
    proxy_url = ctx["proxy_url"]

    t_done = threading.Event()

    def _send():
        r = httpx.post(
            proxy_url + "/v1/messages",
            content=body,
            headers={"content-type": "application/json"},
            timeout=15.0,
        )
        assert r.status_code == 200
        t_done.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    assert rid is not None

    release_r = httpx.post(
        proxy_url + f"/_api/hitl/{rid}/release",
        json={"block_levels": {}, "pinned_atoms": [], "operations": []},
        timeout=5.0,
    )
    assert release_r.status_code == 200
    t_done.wait(timeout=10.0)

    sqlite = ctx["sqlite"]
    rows = sqlite._conn.execute("SELECT * FROM recipes").fetchall()
    assert len(rows) == 1

    cols = [desc[0] for desc in sqlite._conn.execute("SELECT * FROM recipes LIMIT 0").description]
    row = dict(zip(cols, rows[0], strict=True))

    assert row["request_id"] == rid
    assert row["source"] == "hitl_user"
    assert row["apply_status"] == "applied"
    assert row["estimated_tokens_saved"] == 0

    upstream_body = ctx["rec"].bodies[-1]
    assert upstream_body == body


def test_streaming_client_disconnect_cleans_pending(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = json.dumps(
        {
            "model": "claude-sonnet-4",
            "system": "you stream",
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "bye"},
            ],
            "max_tokens": 16,
            "stream": True,
        }
    ).encode("utf-8")

    proxy_url = ctx["proxy_url"]
    client_closed = threading.Event()

    def _send():
        with (
            httpx.Client(timeout=20.0) as client,
            client.stream(
                "POST",
                proxy_url + "/v1/messages",
                content=body,
                headers={"content-type": "application/json"},
            ) as r,
        ):
            for _chunk in r.iter_raw():
                break
        client_closed.set()

    threading.Thread(target=_send, daemon=True).start()

    rid = _get_pending_request_id(proxy_url)
    if rid is None:
        client_closed.wait(timeout=5.0)
        r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
        assert r.json()["pending"] == [], "pending cleaned after fast disconnect"
        return

    time.sleep(1.5)

    r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
    assert r.json()["pending"] == [], "pending should be cleaned after client disconnect"


def test_streaming_disconnect_before_pending_registered(hitl_proxy):
    ctx = hitl_proxy
    _arm_latch(ctx["proxy_url"])

    body = json.dumps(
        {
            "model": "claude-sonnet-4",
            "system": "you stream",
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "bye"},
            ],
            "max_tokens": 16,
            "stream": True,
        }
    ).encode("utf-8")

    proxy_url = ctx["proxy_url"]
    client_closed = threading.Event()

    def _send():
        try:
            with (
                httpx.Client(timeout=3.0) as client,
                client.stream(
                    "POST",
                    proxy_url + "/v1/messages",
                    content=body,
                    headers={"content-type": "application/json"},
                ) as r,
            ):
                for _chunk in r.iter_raw():
                    break
        except Exception:
            pass
        finally:
            client_closed.set()

    threading.Thread(target=_send, daemon=True).start()

    client_closed.wait(timeout=5.0)

    deadline = time.time() + 3.0
    while time.time() < deadline:
        r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
        if not r.json()["pending"]:
            break
        time.sleep(0.1)
    else:
        r = httpx.get(proxy_url + "/_api/hitl/pending", timeout=5.0)
        assert r.json()["pending"] == [], (
            "pending cleaned even when disconnect happens before registration visible"
        )
