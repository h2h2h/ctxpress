"""End-to-end integration: real HTTP request through proxy → mock upstream.

Spins up a tiny FastAPI mock that pretends to be Anthropic, runs ctxpress
proxy in front of it, and asserts:
  1. The body bytes received by the upstream match what the client sent.
  2. The body bytes returned to the client match what the upstream sent.
  3. RequestStart + RequestEnd events were emitted with correct fields.
"""

from __future__ import annotations

import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ctxpress.config import Config, ListenConfig, UpstreamConfig
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import RequestEnd, RequestStart
from ctxpress.proxy.server import create_app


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

    return app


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
