"""FastAPI proxy server.

Single catch-all route forwards every request to an upstream LLM provider,
verbatim. Bypass parsing extracts payload structure (in) and usage (out)
to feed the event bus. Phase 1 invariant: the byte stream returned to the
client is byte-identical to what we received from upstream.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import Response, StreamingResponse

from ctxpress.config import Config
from ctxpress.observe.analyzer import PayloadAnalyzer
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import (
    CacheHint,
    PayloadAnalysis,
    RequestEnd,
    RequestStart,
)
from ctxpress.observe.tokens import build_counter
from ctxpress.proxy.formats import detect_format
from ctxpress.proxy.formats.base import PayloadFormat
from ctxpress.proxy.session import identify_session
from ctxpress.proxy.sse import SSEParser, UsageAccumulator
from ctxpress.proxy.upstream import (
    UPSTREAM_OVERRIDE_HEADER,
    UpstreamClient,
)

_log = logging.getLogger(__name__)

_FORWARD_METHODS = ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"]


def create_app(config: Config, bus: EventBus, store=None) -> FastAPI:
    upstream = UpstreamClient(
        default_url=config.upstream.url,
        timeout_s=config.upstream.timeout_s,
    )
    counter = build_counter(config.token_counter.type)
    analyzer = PayloadAnalyzer(counter)

    from ctxpress.proxy.hold import HoldCoordinator, HoldNextLatch

    coordinator = HoldCoordinator()
    latch = HoldNextLatch()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            await upstream.aclose()
            await coordinator.cleanup()
            _broadcaster = getattr(_app.state, "broadcaster", None)
            if _broadcaster is not None:
                bus.remove_callback(_broadcaster.broadcast)

    app = FastAPI(
        title="ctxpress",
        description="Transparent LLM proxy with context observability.",
        version="0.0.1",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    app.state.config = config
    app.state.bus = bus
    app.state.upstream = upstream
    app.state.analyzer = analyzer
    app.state.store = store
    app.state.coordinator = coordinator
    app.state.latch = latch

    # 1. Health check (first, for systemd probes)
    from ctxpress.web.routes import register_health_routes

    register_health_routes(app, config, bus, store)

    # 2. Web UI: REST + WebSocket (before catch-all)
    if store is not None:
        from ctxpress.web.routes import register_api_routes

        register_api_routes(app, bus, store, config)

    # 2b. HITL control routes (always available, independent of store)
    from ctxpress.web.routes import register_hitl_routes

    register_hitl_routes(app, config, coordinator, latch)

    from ctxpress.web.notify import WebSocketBroadcaster
    from ctxpress.web.routes import mount_ui, register_root_redirect

    broadcaster = WebSocketBroadcaster()
    app.state.broadcaster = broadcaster
    bus.add_callback(broadcaster.broadcast)

    from ctxpress.web.ws import register_ws_routes

    register_ws_routes(app, bus, broadcaster)

    # 3. Static file mount /_ui/* (SPA fallback)
    mount_ui(app)

    # 4. Root redirect / → /_ui/
    register_root_redirect(app)

    # 5. Proxy catch-all (must be last)
    @app.api_route("/{path:path}", methods=_FORWARD_METHODS)
    async def catch_all(path: str, request: Request) -> Response:
        return await _dispatch(request, path, upstream, analyzer, bus)

    return app


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


async def _dispatch(
    request: Request,
    path: str,
    upstream: UpstreamClient,
    analyzer: PayloadAnalyzer,
    bus: EventBus,
) -> Response:
    request_id = uuid.uuid4().hex[:12]
    start_time = time.monotonic()
    wall_start = time.time()

    body_bytes = await request.body()
    upstream_override = request.headers.get(UPSTREAM_OVERRIDE_HEADER)
    target_url = upstream.target_for("/" + path if path else "/", upstream_override)
    method = request.method
    query = dict(request.query_params)
    fwd_headers = upstream.filter_request_headers(dict(request.headers))

    # ---- Try to parse + analyze the body -----------------------------------
    fmt: PayloadFormat | None = None
    parsed: dict | None = None
    analysis: PayloadAnalysis | None = None
    is_streaming = False
    model = ""
    session_id = ""

    if body_bytes:
        ctype = request.headers.get("content-type", "").lower()
        if "json" in ctype or _looks_like_json(body_bytes):
            try:
                obj = json.loads(body_bytes)
                if isinstance(obj, dict):
                    parsed = obj
            except (ValueError, json.JSONDecodeError):
                parsed = None

    if parsed is not None:
        fmt = detect_format(parsed, path)
        if fmt is not None:
            try:
                analysis = analyzer.analyze(parsed, fmt)
            except Exception:
                _log.exception("analyzer failed for request %s", request_id)
                analysis = _empty_analysis()
            is_streaming = fmt.extract_stream(parsed)
            model = fmt.extract_model(parsed)
            session_id = identify_session(parsed, fmt)

    # Even if we couldn't analyze, we still emit a placeholder so RequestEnd
    # has something to pair with. Session = "untracked" for non-LLM traffic.
    if analysis is None:
        analysis = _empty_analysis()
        if not session_id:
            session_id = "untracked"

    fmt_name = fmt.name if fmt is not None else "unknown"
    # One-line per-request log so `ctxpress proxy` users (no TUI) can
    # confirm at a glance whether their client is hitting the proxy and
    # which format we classified it as. Use INFO so the default level
    # surfaces it; nothing here is hot-path.
    _log.info(
        "→ %s /%s [%s] model=%s stream=%s body=%dB",
        method,
        path,
        fmt_name,
        model or "-",
        "y" if is_streaming else "n",
        len(body_bytes),
    )

    bus.emit(
        RequestStart(
            request_id=request_id,
            timestamp=wall_start,
            session_id=session_id,
            upstream_url=target_url,
            format=fmt_name,
            model=model,
            is_streaming=is_streaming,
            payload_analysis=analysis,
            raw_body=parsed if parsed is not None else None,
        )
    )

    # ---- Forward to upstream ----------------------------------------------
    try:
        if is_streaming and fmt is not None:
            return await _forward_streaming(
                request_id=request_id,
                method=method,
                url=target_url,
                headers=fwd_headers,
                params=query,
                body=body_bytes,
                fmt_name=fmt_name,
                upstream=upstream,
                bus=bus,
                start_time=start_time,
            )
        return await _forward_buffered(
            request_id=request_id,
            method=method,
            url=target_url,
            headers=fwd_headers,
            params=query,
            body=body_bytes,
            fmt_name=fmt_name,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
        )
    except httpx.HTTPError as exc:
        bus.emit(
            RequestEnd(
                request_id=request_id,
                timestamp=time.time(),
                duration_ms=(time.monotonic() - start_time) * 1000.0,
                status_code=502,
                usage=None,
                response_text_chars=0,
                error=f"{type(exc).__name__}: {exc}",
            )
        )
        return Response(
            content=json.dumps({"error": {"type": "ctxpress_upstream_error", "message": str(exc)}}),
            status_code=502,
            media_type="application/json",
        )


# ---------------------------------------------------------------------------
# Forwarders
# ---------------------------------------------------------------------------


async def _forward_buffered(
    *,
    request_id: str,
    method: str,
    url: str,
    headers: list[tuple[str, str]],
    params: dict[str, str],
    body: bytes,
    fmt_name: str,
    upstream: UpstreamClient,
    bus: EventBus,
    start_time: float,
) -> Response:
    resp = await upstream.client.request(method, url, headers=headers, content=body, params=params)
    duration_ms = (time.monotonic() - start_time) * 1000.0

    # Bypass analysis — best-effort.
    accum = UsageAccumulator(fmt_name)
    try:
        if "application/json" in resp.headers.get("content-type", ""):
            accum.feed_full_response(resp.json())
    except Exception:
        pass

    bus.emit(
        RequestEnd(
            request_id=request_id,
            timestamp=time.time(),
            duration_ms=duration_ms,
            status_code=resp.status_code,
            usage=accum.snapshot() if fmt_name != "unknown" else None,
            response_text_chars=accum.text_chars,
            response_preview=accum.preview,
            error=None if 200 <= resp.status_code < 400 else f"http_{resp.status_code}",
        )
    )

    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers=dict(UpstreamClient.filter_response_headers(resp.headers)),
        media_type=resp.headers.get("content-type"),
    )


async def _forward_streaming(
    *,
    request_id: str,
    method: str,
    url: str,
    headers: list[tuple[str, str]],
    params: dict[str, str],
    body: bytes,
    fmt_name: str,
    upstream: UpstreamClient,
    bus: EventBus,
    start_time: float,
) -> StreamingResponse:
    # Use httpx.send(..., stream=True) so we can read status/headers BEFORE
    # returning the StreamingResponse, then drain the body lazily.
    req = upstream.client.build_request(method, url, headers=headers, content=body, params=params)
    resp = await upstream.client.send(req, stream=True)

    out_headers = dict(UpstreamClient.filter_response_headers(resp.headers))
    parser = SSEParser()
    accum = UsageAccumulator(fmt_name)

    async def body_iter():
        try:
            async for chunk in resp.aiter_raw():
                # 1) Forward verbatim — byte-identical guarantee.
                yield chunk
                # 2) Bypass parse — best-effort.
                try:
                    for ev in parser.feed(chunk):
                        accum.feed_event(ev)
                except Exception:
                    # Malformed SSE: continue forwarding, drop stats only.
                    pass
        finally:
            try:
                await resp.aclose()
            except Exception:
                pass
            duration_ms = (time.monotonic() - start_time) * 1000.0
            bus.emit(
                RequestEnd(
                    request_id=request_id,
                    timestamp=time.time(),
                    duration_ms=duration_ms,
                    status_code=resp.status_code,
                    usage=accum.snapshot(),
                    response_text_chars=accum.text_chars,
                    response_preview=accum.preview,
                    error=(None if 200 <= resp.status_code < 400 else f"http_{resp.status_code}"),
                )
            )

    return StreamingResponse(
        body_iter(),
        status_code=resp.status_code,
        headers=out_headers,
        media_type=resp.headers.get("content-type"),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _empty_analysis() -> PayloadAnalysis:
    return PayloadAnalysis(
        total_tokens=0,
        system_tokens=0,
        tool_definitions_tokens=0,
        history_messages_tokens=0,
        current_message_tokens=0,
        history_message_count=0,
        per_message=(),
        cache_hint=CacheHint(),
        tool_count=0,
    )


def _looks_like_json(body: bytes) -> bool:
    if not body:
        return False
    head = body.lstrip()[:1]
    return head in (b"{", b"[")
