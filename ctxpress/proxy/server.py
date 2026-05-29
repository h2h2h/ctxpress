"""FastAPI proxy server.

Single catch-all route forwards every request to an upstream LLM provider,
verbatim. Bypass parsing extracts payload structure (in) and usage (out)
to feed the event bus. Phase 1 invariant: the byte stream returned to the
client is byte-identical to what we received from upstream.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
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
from ctxpress.observe.stage_log import log_stage, stage_started_at
from ctxpress.observe.tokens import build_counter
from ctxpress.proxy.formats import detect_format, get_format
from ctxpress.proxy.formats.base import PayloadFormat
from ctxpress.proxy.keepalive import build_keepalive_frame
from ctxpress.proxy.session import classify_request, identify_session
from ctxpress.proxy.sse import SSEParser, UsageAccumulator
from ctxpress.proxy.upstream import (
    UPSTREAM_OVERRIDE_HEADER,
    UpstreamClient,
)

_log = logging.getLogger(__name__)

_FORWARD_METHODS = ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"]
_AUTO_MEMORY_TEST_TURN_THRESHOLD = 2


def create_app(config: Config, bus: EventBus, store=None) -> FastAPI:
    upstream = UpstreamClient(
        default_url=config.upstream.url,
        timeout_s=config.upstream.timeout_s,
        trust_env=config.upstream.trust_env,
    )
    counter = build_counter(config.token_counter.type)
    analyzer = PayloadAnalyzer(counter)

    from ctxpress.proxy.hold import HoldCoordinator, HoldNextLatch

    coordinator = HoldCoordinator()
    latch = HoldNextLatch()
    summary_scheduler = None
    segmenter = None
    semantic_enricher = None
    memory_scheduler = None
    memory_retrieval = None
    summary_provider = None
    auto_memory_compression_state: dict[str, dict[str, object]] = {}
    from ctxpress.blocks.summarizer import build_summary_provider

    summary_provider = build_summary_provider(config.blocks.summarizer)
    if store is not None and hasattr(store, "get_summary") and hasattr(store, "write_summary"):
        from ctxpress.blocks.summary_scheduler import SummaryScheduler

        summary_scheduler = SummaryScheduler(config, summary_provider, store, counter, bus)
        bus.add_callback(summary_scheduler.handle_event)
        if (
            summary_provider is not None
            and hasattr(summary_provider, "complete")
            and hasattr(store, "get_segments")
            and hasattr(store, "write_segments")
        ):
            from ctxpress.blocks.segmenter import Segmenter

            segmenter = Segmenter(summary_provider, store)
    if (
        store is not None
        and hasattr(store, "get_segments")
        and hasattr(store, "write_segments")
        and hasattr(store, "write_summary_artifact")
        and hasattr(store, "list_summary_artifacts")
        and hasattr(store, "write_semantic_candidate")
    ):
        from ctxpress.blocks.semantic_enrichment import SemanticEnrichmentScheduler

        semantic_enricher = SemanticEnrichmentScheduler(config, summary_provider, store, counter)
        bus.add_callback(semantic_enricher.handle_event)
    if (
        config.memory.enabled
        and store is not None
        and hasattr(store, "list_canonical_turns")
        and hasattr(store, "write_memory_event")
        and hasattr(store, "write_embedding_record")
    ):
        from ctxpress.memory.embeddings import build_embedding_provider
        from ctxpress.memory.llm import build_memory_llm_provider
        from ctxpress.memory.scheduler import MemoryEventScheduler
        from ctxpress.memory.segmentation import MemoryEventBuilder
        from ctxpress.retrieval.service import MemoryRetrievalService

        memory_embedding_provider = build_embedding_provider(config.memory.embedding)
        memory_builder = MemoryEventBuilder(
            store=store,
            embedding_provider=memory_embedding_provider,
            llm_provider=build_memory_llm_provider(config.memory.llm),
            segmentation=config.memory.segmentation,
            relations=config.memory.relations,
        )
        memory_retrieval = MemoryRetrievalService(
            store=store,
            embedding_provider=memory_embedding_provider,
            config=config.memory.retrieval,
            relation_config=config.memory.relations,
        )
        memory_scheduler = MemoryEventScheduler(memory_builder)
        bus.add_callback(memory_scheduler.handle_event)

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
            if summary_scheduler is not None:
                bus.remove_callback(summary_scheduler.handle_event)
                await summary_scheduler.aclose()
            if semantic_enricher is not None:
                bus.remove_callback(semantic_enricher.handle_event)
                await semantic_enricher.aclose()
            if memory_scheduler is not None:
                bus.remove_callback(memory_scheduler.handle_event)
                await memory_scheduler.aclose()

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
    app.state.summary_scheduler = summary_scheduler
    app.state.segmenter = segmenter
    app.state.semantic_enricher = semantic_enricher
    app.state.memory_scheduler = memory_scheduler
    app.state.memory_retrieval = memory_retrieval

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
        return await _dispatch(
            request,
            path,
            upstream,
            analyzer,
            bus,
            config=config,
            coordinator=coordinator,
            latch=latch,
            counter=counter,
            store=store,
            summary_scheduler=summary_scheduler,
            memory_scheduler=memory_scheduler,
            memory_retrieval=memory_retrieval,
            auto_memory_compression_state=auto_memory_compression_state,
        )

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
    *,
    config: Config | None = None,
    coordinator: object | None = None,
    latch: object | None = None,
    counter: object | None = None,
    store: object | None = None,
    summary_scheduler: object | None = None,
    memory_scheduler: object | None = None,
    memory_retrieval: object | None = None,
    auto_memory_compression_state: dict[str, dict[str, object]] | None = None,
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
    request_kind = "unknown"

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
            request_kind = _classify_request_kind(parsed, fmt)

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
    log_stage(
        pipeline="request",
        stage="request_received",
        status="ok",
        request_id=request_id,
        session_id=session_id,
        method=method,
        path="/" + path if path else "/",
        fmt=fmt_name,
        model=model or "-",
        stream=is_streaming,
        body_bytes=len(body_bytes),
        request_kind=request_kind,
    )

    visible_history_turn_ids: tuple[str, ...] = ()
    if config is not None and parsed is not None and fmt is not None:
        visible_history_turn_ids = _sync_visible_memory_history(
            store=store,
            config=config,
            memory_scheduler=memory_scheduler,
            request_id=request_id,
            session_id=session_id,
            fmt_name=fmt_name,
            raw_body=parsed,
            timestamp=wall_start,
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
    log_stage(
        pipeline="request",
        stage="canonicalized",
        status="ok" if parsed is not None and fmt is not None else "skipped",
        request_id=request_id,
        session_id=session_id,
        reason=None if parsed is not None and fmt is not None else "unknown_or_non_json_payload",
        total_tokens=analysis.total_tokens,
        history_messages=analysis.history_message_count,
        current_message_tokens=analysis.current_message_tokens,
    )

    # ---- HITL hold check (M8) ---------------------------------------------
    should_hold = False
    context_window = 0
    if config is not None and config.hitl.enabled and parsed is not None and fmt is not None:
        from ctxpress.budget import context_window_for_model

        context_window = context_window_for_model(model, config.context_window)
        manual_hold = (
            latch is not None and _manual_hold_eligible(parsed, fmt) and latch.consume() is not None
        )
        threshold_hold = False
        if context_window > 0 and not config.hitl.manual_only:
            usage_ratio = analysis.total_tokens / context_window
            threshold_hold = usage_ratio >= config.hitl.trigger.threshold
        should_hold = manual_hold or threshold_hold
        log_stage(
            pipeline="request",
            stage="hitl_check",
            status="hold" if should_hold else "skipped",
            request_id=request_id,
            session_id=session_id,
            manual_hold=manual_hold,
            threshold_hold=threshold_hold,
            context_window=context_window,
            total_tokens=analysis.total_tokens,
        )

    if should_hold:
        return await _hold_and_forward(
            request_id=request_id,
            session_id=session_id,
            parsed=parsed,
            fmt=fmt,
            fmt_name=fmt_name,
            body_bytes=body_bytes,
            method=method,
            url=target_url,
            headers=fwd_headers,
            params=query,
            model=model,
            is_streaming=is_streaming,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            counter=counter,
            config=config,
            coordinator=coordinator,
            store=store,
            context_window=context_window,
        )

    auto_active = (
        config is not None
        and parsed is not None
        and fmt is not None
        and request_kind != "auxiliary"
        and (config.mode.default == "auto" or config.auto.enabled)
    )
    if auto_active:
        from ctxpress.budget import context_window_for_model

        auto_context_window = context_window or context_window_for_model(
            model, config.context_window
        )
        memory_response = await _auto_memory_assemble_and_forward(
            request_id=request_id,
            session_id=session_id,
            parsed=parsed,
            fmt_name=fmt_name,
            body_bytes=body_bytes,
            method=method,
            url=target_url,
            headers=fwd_headers,
            params=query,
            model=model,
            is_streaming=is_streaming,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            counter=counter,
            config=config,
            store=store,
            memory_scheduler=memory_scheduler,
            memory_retrieval=memory_retrieval,
            compression_state=auto_memory_compression_state,
            context_window=auto_context_window,
            analysis=analysis,
            visible_history_turn_ids=visible_history_turn_ids,
        )
        if memory_response is not None:
            return memory_response
        if auto_context_window > 0:
            usage_ratio = analysis.total_tokens / auto_context_window
            if _auto_allow_l2_summary(config) and usage_ratio >= config.auto.threshold_soft:
                _queue_auto_l2_summaries(
                    summary_scheduler,
                    parsed,
                    fmt_name,
                    request_id,
                    session_id,
                    counter,
                    model,
                    config,
                    wait=False,
                )
            if usage_ratio >= config.auto.threshold_hard:
                return await _auto_rewrite_and_forward(
                    request_id=request_id,
                    session_id=session_id,
                    parsed=parsed,
                    fmt_name=fmt_name,
                    body_bytes=body_bytes,
                    method=method,
                    url=target_url,
                    headers=fwd_headers,
                    params=query,
                    model=model,
                    is_streaming=is_streaming,
                    upstream=upstream,
                    bus=bus,
                    start_time=start_time,
                    counter=counter,
                    config=config,
                    store=store,
                    summary_scheduler=summary_scheduler,
                    context_window=auto_context_window,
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
                session_id=session_id,
                store=store,
                forward_source="transparent",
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
            session_id=session_id,
            store=store,
            forward_source="transparent",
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
# HITL hold + rewrite + forward (M8)
# ---------------------------------------------------------------------------


def _build_review(
    request_id: str,
    session_id: str,
    parsed: dict,
    fmt_name: str,
    model: str,
    counter: object,
    config: Config,
    context_window: int,
    store: object | None = None,
):
    from ctxpress.blocks.compact import build_compact_view
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.proxy.hold import PendingReview
    from ctxpress.recipe.apply import apply_recipe
    from ctxpress.recipe.cache import safe_rewrite_atom_ids
    from ctxpress.recipe.model import Recipe, RecipeMetadata
    from ctxpress.recipe.propose import propose_recipe

    atoms = group_atoms(parsed, fmt_name, request_id, session_id, counter)
    compact_groups = build_compact_view(atoms)
    safe_atom_ids = safe_rewrite_atom_ids(parsed, fmt_name, atoms, model)
    summaries = (
        _summary_map_for_atoms(store, atoms, config) if _auto_allow_l2_summary(config) else {}
    )
    proposed_levels = propose_recipe(
        atoms,
        context_window,
        counter,
        threshold_hard=config.auto.threshold_hard,
        threshold_soft=config.auto.threshold_soft,
        eligible_atom_ids=safe_atom_ids,
        allow_l2_summary=_auto_allow_l2_summary(config),
        l2_summaries=summaries,
    )
    preview_result = apply_recipe(
        parsed,
        fmt_name,
        atoms,
        proposed_levels,
        set(),
        counter,
        summaries,
    )

    proposed_recipe = Recipe(
        recipe_id=f"rcp:{uuid.uuid4().hex[:12]}",
        request_id=request_id,
        conversation_id=None,
        session_id=session_id,
        base_request_id=request_id,
        block_levels=proposed_levels,
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=time.time(),
            finalized_at=None,
            estimated_tokens_in=preview_result.rewritten_tokens,
            estimated_tokens_saved=preview_result.estimated_tokens_saved,
            apply_status="not_applied",
        ),
        pinned_atoms=set(),
        operations=[],
    )

    review = PendingReview(
        request_id=request_id,
        session_id=session_id,
        conversation_id=None,
        format=fmt_name,
        model=model,
        proposed_recipe=proposed_recipe,
        atoms=atoms,
        compact_groups=compact_groups,
        preview={
            "total_original_tokens": preview_result.original_tokens,
            "total_rewritten_tokens": preview_result.rewritten_tokens,
            "estimated_tokens_saved": preview_result.estimated_tokens_saved,
            "changed_atoms": [str(aid) for aid in preview_result.changed_atoms],
            "per_atom_diff": [
                {
                    "atom_id": str(d.atom_id),
                    "level": d.level.name,
                    "original_tokens": d.original_tokens,
                    "rewritten_tokens": d.rewritten_tokens,
                    "changed": d.changed,
                }
                for d in preview_result.per_atom_diff
            ],
        },
        raw_body=parsed,
    )
    return proposed_recipe, review, atoms


def _auto_allow_l2_summary(config: Config) -> bool:
    return bool(
        (config.auto.allow_l2_summary or config.auto.use_llm_summary)
        and config.blocks.summarizer.enabled
    )


def _recent_auto_atom_ids(atoms: list, protected_window: int = 6) -> set:
    if protected_window <= 0:
        return set()
    return {a.atom_id for a in sorted(atoms, key=lambda a: a.position)[-protected_window:]}


def _auto_l2_candidate_atoms(atoms: list, safe_atom_ids: set, protected_window: int = 6) -> list:
    recent_ids = _recent_auto_atom_ids(atoms, protected_window)
    return [
        atom
        for atom in sorted(atoms, key=lambda a: a.position)
        if not atom.protected and atom.atom_id not in recent_ids and atom.atom_id in safe_atom_ids
    ]


def _queue_auto_l2_summaries(
    summary_scheduler,
    parsed: dict,
    fmt_name: str,
    request_id: str,
    session_id: str,
    counter,
    model: str,
    config: Config,
    *,
    wait: bool,
):
    if summary_scheduler is None or not _auto_allow_l2_summary(config):
        return None
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.recipe.cache import safe_rewrite_atom_ids

    atoms = group_atoms(parsed, fmt_name, request_id, session_id, counter)
    safe_atom_ids = safe_rewrite_atom_ids(parsed, fmt_name, atoms, model)
    candidates = _auto_l2_candidate_atoms(atoms, safe_atom_ids)
    if not candidates:
        return None
    if wait:
        return summary_scheduler.enqueue_eager_and_wait(
            parsed,
            candidates,
            request_id,
            session_id,
            timeout_s=config.auto.l2_timeout_s,
        )
    summary_scheduler.enqueue_many(parsed, candidates, request_id, session_id, "eager")
    return None


async def _auto_memory_assemble_and_forward(
    *,
    request_id: str,
    session_id: str,
    parsed: dict,
    fmt_name: str,
    body_bytes: bytes,
    method: str,
    url: str,
    headers: list[tuple[str, str]],
    params: dict[str, str],
    model: str,
    is_streaming: bool,
    upstream: UpstreamClient,
    bus: EventBus,
    start_time: float,
    counter: object,
    config: Config,
    store: object | None,
    memory_scheduler: object | None,
    memory_retrieval: object | None,
    context_window: int,
    analysis: PayloadAnalysis,
    visible_history_turn_ids: tuple[str, ...] = (),
    compression_state: dict[str, dict[str, object]] | None = None,
) -> Response | None:
    from ctxpress.memory.logical_turns import payload_starts_logical_turn
    from ctxpress.proxy.auto_policy import choose_auto_context_state
    from ctxpress.proxy.formats.detector import get_format

    completed_turns = _completed_memory_turn_count(store, session_id, request_id)
    current_turn_count = completed_turns + 1
    raw_payload_tokens = int(analysis.total_tokens or 0)
    decision = choose_auto_context_state(
        raw_payload_tokens,
        context_window,
        config.auto.assembly_threshold,
        "caught_up",
        current_turn_count=current_turn_count,
        turn_threshold=_AUTO_MEMORY_TEST_TURN_THRESHOLD,
    )
    trace: dict[str, object] = {
        "source": "auto_memory_request_path",
        "completed_turn_count": completed_turns,
        "current_turn_count": current_turn_count,
        "test_turn_threshold": _AUTO_MEMORY_TEST_TURN_THRESHOLD,
        "run_after_turns_compat": config.memory.run_after_turns,
        "context_window": context_window,
        "raw_payload_tokens": raw_payload_tokens,
        "assembly_threshold": config.auto.assembly_threshold,
        "visible_history_turn_ids": list(visible_history_turn_ids),
        "auto_context_state": decision.as_dict(),
    }
    fmt = get_format(fmt_name)
    logical_turn_entry = payload_starts_logical_turn(
        parsed,
        system_role=fmt.system_message_role() if fmt else None,
    )
    trace["logical_turn_entry"] = logical_turn_entry
    if decision.state == "transport":
        log_stage(
            pipeline="auto_memory",
            stage="context_state",
            status="transport",
            request_id=request_id,
            session_id=session_id,
            reason=decision.reason,
            raw_payload_tokens=raw_payload_tokens,
            context_window=context_window,
            assembly_threshold=config.auto.assembly_threshold,
            threshold_tokens=decision.threshold_tokens,
            current_turn_count=current_turn_count,
            completed_turns=completed_turns,
            turn_threshold=_AUTO_MEMORY_TEST_TURN_THRESHOLD,
            trigger=decision.trigger,
        )
        return None

    if not logical_turn_entry:
        log_stage(
            pipeline="auto_memory",
            stage="context_state",
            status="transport",
            request_id=request_id,
            session_id=session_id,
            reason="non_user_boundary_request",
            raw_payload_tokens=raw_payload_tokens,
            context_window=context_window,
            assembly_threshold=config.auto.assembly_threshold,
            threshold_tokens=decision.threshold_tokens,
            current_turn_count=current_turn_count,
            completed_turns=completed_turns,
            turn_threshold=_AUTO_MEMORY_TEST_TURN_THRESHOLD,
            trigger=decision.trigger,
        )
        return None

    if not _auto_memory_available(config, store, memory_retrieval):
        log_stage(
            pipeline="auto_memory",
            stage="context_state",
            status="transport",
            request_id=request_id,
            session_id=session_id,
            reason=_auto_memory_unavailable_reason(config, store, memory_retrieval),
            raw_payload_tokens=raw_payload_tokens,
            context_window=context_window,
            assembly_threshold=config.auto.assembly_threshold,
            current_turn_count=current_turn_count,
            completed_turns=completed_turns,
            turn_threshold=_AUTO_MEMORY_TEST_TURN_THRESHOLD,
            trigger=decision.trigger,
        )
        return None

    wait_started = stage_started_at()
    log_stage(
        pipeline="auto_memory",
        stage="memory_wait",
        status="start",
        request_id=request_id,
        session_id=session_id,
        completed_turns=completed_turns,
        run_after_turns_compat=config.memory.run_after_turns,
    )
    if hasattr(store, "flush"):
        await asyncio.to_thread(store.flush)
    if memory_scheduler is not None and hasattr(memory_scheduler, "wait_idle"):
        idle = await memory_scheduler.wait_idle(
            session_id,
            timeout_s=config.auto.memory_retrieval_timeout_s,
        )
        trace["memory_scheduler_idle"] = idle
        if not idle:
            log_stage(
                pipeline="auto_memory",
                stage="memory_wait",
                status="fallback",
                request_id=request_id,
                session_id=session_id,
                started_at=wait_started,
                reason="memory_index_wait_timeout",
                timeout_s=config.auto.memory_retrieval_timeout_s,
            )
            return await _auto_memory_fallback_and_forward(
                request_id=request_id,
                session_id=session_id,
                parsed=parsed,
                fmt_name=fmt_name,
                body_bytes=body_bytes,
                method=method,
                url=url,
                headers=headers,
                params=params,
                is_streaming=is_streaming,
                upstream=upstream,
                bus=bus,
                start_time=start_time,
                counter=counter,
                store=store,
                reason="memory_index_wait_timeout",
                trace=trace,
            )

    index_status = _memory_index_status_for_visible_history(
        store=store,
        session_id=session_id,
        visible_history_turn_ids=visible_history_turn_ids,
    )
    trace["memory_index_state"] = index_status.as_dict()
    decision = choose_auto_context_state(
        raw_payload_tokens,
        context_window,
        config.auto.assembly_threshold,
        index_status.state,
        current_turn_count=current_turn_count,
        turn_threshold=_AUTO_MEMORY_TEST_TURN_THRESHOLD,
    )
    trace["auto_context_state"] = decision.as_dict()
    if decision.state == "transport":
        log_stage(
            pipeline="auto_memory",
            stage="context_state",
            status="transport",
            request_id=request_id,
            session_id=session_id,
            started_at=wait_started,
            reason=decision.reason,
            memory_index_reason=index_status.reason,
            raw_payload_tokens=raw_payload_tokens,
            context_window=context_window,
            threshold_tokens=decision.threshold_tokens,
            current_turn_count=current_turn_count,
            completed_turns=completed_turns,
            turn_threshold=_AUTO_MEMORY_TEST_TURN_THRESHOLD,
            trigger=decision.trigger,
        )
        return await _auto_memory_fallback_and_forward(
            request_id=request_id,
            session_id=session_id,
            parsed=parsed,
            fmt_name=fmt_name,
            body_bytes=body_bytes,
            method=method,
            url=url,
            headers=headers,
            params=params,
            is_streaming=is_streaming,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            counter=counter,
            store=store,
            reason=f"memory_{decision.reason}",
            trace=trace,
        )

    if not _memory_minimum_index_ready(store, session_id):
        trace["memory_minimum_index_ready"] = False
        log_stage(
            pipeline="auto_memory",
            stage="context_state",
            status="fallback",
            request_id=request_id,
            session_id=session_id,
            started_at=wait_started,
            reason="memory_minimum_index_missing",
        )
        return await _auto_memory_fallback_and_forward(
            request_id=request_id,
            session_id=session_id,
            parsed=parsed,
            fmt_name=fmt_name,
            body_bytes=body_bytes,
            method=method,
            url=url,
            headers=headers,
            params=params,
            is_streaming=is_streaming,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            counter=counter,
            store=store,
            reason="memory_minimum_index_missing",
            trace=trace,
        )
    trace["memory_minimum_index_ready"] = True
    materialization_strategy = _auto_memory_materialization_strategy(config)
    trace["materialization_strategy"] = materialization_strategy or "disabled"
    if materialization_strategy is None:
        log_stage(
            pipeline="auto_memory",
            stage="context_state",
            status="transport",
            request_id=request_id,
            session_id=session_id,
            started_at=wait_started,
            reason="context_assembly_materializer_disabled",
            replacement_assembly_enabled=config.auto.replacement_assembly_enabled,
            legacy_manifest_assembly_enabled=config.auto.legacy_manifest_assembly_enabled,
        )
        return await _auto_memory_fallback_and_forward(
            request_id=request_id,
            session_id=session_id,
            parsed=parsed,
            fmt_name=fmt_name,
            body_bytes=body_bytes,
            method=method,
            url=url,
            headers=headers,
            params=params,
            is_streaming=is_streaming,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            counter=counter,
            store=store,
            reason="context_assembly_materializer_disabled",
            trace=trace,
        )
    log_stage(
        pipeline="auto_memory",
        stage="context_state",
        status="context_assembly",
        request_id=request_id,
        session_id=session_id,
        reason=decision.reason,
        raw_payload_tokens=raw_payload_tokens,
        context_window=context_window,
        threshold_tokens=decision.threshold_tokens,
        materialization_strategy=materialization_strategy,
        current_turn_count=current_turn_count,
        completed_turns=completed_turns,
        turn_threshold=_AUTO_MEMORY_TEST_TURN_THRESHOLD,
        trigger=decision.trigger,
    )
    recent_full_turn_count = config.auto.memory_recent_full_turns
    recent_full_turn_ids = _recent_visible_turn_ids(
        visible_history_turn_ids,
        recent_full_turn_count,
    )
    protected_turn_ids = _expand_protected_turn_ids(
        store,
        session_id=session_id,
        turn_ids=recent_full_turn_ids,
    )
    protected_recent_tokens = _protected_turn_token_estimate(
        store,
        counter,
        recent_full_turn_ids,
    )
    trace["recent_full_turns"] = {
        "count": recent_full_turn_count,
        "turn_ids": list(recent_full_turn_ids),
        "protected_turn_ids": list(protected_turn_ids),
        "token_estimate": protected_recent_tokens,
    }
    log_stage(
        pipeline="auto_memory",
        stage="memory_wait",
        status="ok",
        request_id=request_id,
        session_id=session_id,
        started_at=wait_started,
    )

    from ctxpress.assembly.compression import (
        build_compression_plan,
        compression_manifest_sections,
        update_compression_state,
    )

    compression_plan = build_compression_plan(
        request_id=request_id,
        session_id=session_id,
        config=config,
        store=store,
        counter=counter,
        raw_payload_tokens=raw_payload_tokens,
        context_window=context_window,
        index_state=index_status.state,
        visible_history_turn_ids=visible_history_turn_ids,
        recent_full_turn_ids=recent_full_turn_ids,
        protected_turn_ids=protected_turn_ids,
        state_store=compression_state,
    )
    trace["compression"] = compression_plan.as_dict()
    log_stage(
        pipeline="auto_memory",
        stage="compression",
        status=compression_plan.state,
        request_id=request_id,
        session_id=session_id,
        reason=compression_plan.reason,
        compressed_events=len(compression_plan.compressed_events),
        deferred_events=len(compression_plan.deferred_events),
        managed_window_tokens=compression_plan.managed_window_tokens,
        soft_threshold_tokens=compression_plan.soft_threshold_tokens,
        hard_threshold_tokens=compression_plan.hard_threshold_tokens,
    )

    candidate_set = None
    query_text = _current_user_query_text(parsed, request_id, session_id, fmt_name)
    if not query_text:
        trace["retrieval"] = {"status": "skipped", "reason": "current_user_query_empty"}
        log_stage(
            pipeline="auto_memory",
            stage="retrieval",
            status="skipped",
            request_id=request_id,
            session_id=session_id,
            reason="current_user_query_empty",
        )
        if not compression_plan.has_compression:
            return await _auto_memory_fallback_and_forward(
                request_id=request_id,
                session_id=session_id,
                parsed=parsed,
                fmt_name=fmt_name,
                body_bytes=body_bytes,
                method=method,
                url=url,
                headers=headers,
                params=params,
                is_streaming=is_streaming,
                upstream=upstream,
                bus=bus,
                start_time=start_time,
                counter=counter,
                store=store,
                reason="current_user_query_empty",
                trace=trace,
            )
    else:
        retrieval_started = stage_started_at()
        log_stage(
            pipeline="auto_memory",
            stage="retrieval",
            status="start",
            request_id=request_id,
            session_id=session_id,
            query_chars=len(query_text),
        )
        try:
            candidate_set = await memory_retrieval.retrieve(
                request_id=request_id,
                session_id=session_id,
                query_text=query_text,
                protected_turn_ids=protected_turn_ids,
            )
        except Exception:
            _log.exception("auto memory retrieval failed for %s", request_id)
            trace["retrieval"] = {"status": "error", "reason": "memory_retrieval_error"}
            log_stage(
                pipeline="auto_memory",
                stage="retrieval",
                status="error",
                request_id=request_id,
                session_id=session_id,
                started_at=retrieval_started,
                reason="memory_retrieval_error",
            )
            if not compression_plan.has_compression:
                return await _auto_memory_fallback_and_forward(
                    request_id=request_id,
                    session_id=session_id,
                    parsed=parsed,
                    fmt_name=fmt_name,
                    body_bytes=body_bytes,
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    is_streaming=is_streaming,
                    upstream=upstream,
                    bus=bus,
                    start_time=start_time,
                    counter=counter,
                    store=store,
                    reason="memory_retrieval_error",
                    trace=trace,
                )
        if candidate_set is not None:
            trace["retrieval"] = (
                candidate_set.retrieval_trace.as_dict()
                if candidate_set.retrieval_trace
                else {}
            )
            trace["candidate_card_count"] = len(candidate_set.candidate_cards)
            trace_detail = candidate_set.retrieval_trace
            log_stage(
                pipeline="auto_memory",
                stage="retrieval",
                status="fallback" if trace_detail and trace_detail.fallback_reason else "ok",
                request_id=request_id,
                session_id=session_id,
                started_at=retrieval_started,
                retrieved_events=len(candidate_set.retrieved_events),
                anchor_hits=len(trace_detail.anchor_hits) if trace_detail else 0,
                fallback_reason=trace_detail.fallback_reason if trace_detail else None,
            )
            log_stage(
                pipeline="auto_memory",
                stage="card_projection",
                status="ok" if candidate_set.candidate_cards else "empty",
                request_id=request_id,
                session_id=session_id,
                candidate_cards=len(candidate_set.candidate_cards),
            )
            if not candidate_set.candidate_cards and not compression_plan.has_compression:
                return await _auto_memory_fallback_and_forward(
                    request_id=request_id,
                    session_id=session_id,
                    parsed=parsed,
                    fmt_name=fmt_name,
                    body_bytes=body_bytes,
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    is_streaming=is_streaming,
                    upstream=upstream,
                    bus=bus,
                    start_time=start_time,
                    counter=counter,
                    store=store,
                    reason="memory_retrieval_empty",
                    trace=trace,
                )

    from ctxpress.assembly.coverage import (
        build_context_coverage,
        filter_memory_cards_by_context_coverage,
    )
    from ctxpress.assembly.greedy import GreedyAssemblyPlanner, projected_cards_from_dicts
    from ctxpress.assembly.materializer import materialize_memory_assembly_plan
    from ctxpress.assembly.models import AssemblyPlan
    from ctxpress.assembly.replacement import (
        ReplacementMaterializationError,
        materialize_replacement_assembly_plan,
    )
    from ctxpress.blocks.grouper import group_atoms

    budget = _memory_assembly_budget(
        config,
        context_window,
        analysis,
        replacement_enabled=materialization_strategy == "replacement",
        reserved_recent_tokens=protected_recent_tokens,
    )
    assembly_started = stage_started_at()
    log_stage(
        pipeline="auto_memory",
        stage="assembly",
        status="start",
        request_id=request_id,
        session_id=session_id,
        available_tokens=budget.available_tokens,
        context_window=budget.context_window,
        materialization_strategy=materialization_strategy,
    )
    candidate_cards = tuple(candidate_set.candidate_cards) if candidate_set is not None else ()
    candidate_cards, rejected_low_relevance = _filter_memory_candidate_cards(
        candidate_cards,
        min_score=config.auto.memory_card_min_score,
    )
    coverage = build_context_coverage(
        store=store,
        visible_history_turn_ids=visible_history_turn_ids,
        current_turn_id=request_id,
        recent_full_turn_ids=recent_full_turn_ids,
        protected_turn_ids=protected_turn_ids,
        compression_plan=compression_plan,
    )
    (
        candidate_cards,
        rejected_context_coverage,
        context_coverage_decisions,
    ) = filter_memory_cards_by_context_coverage(
        candidate_cards,
        coverage=coverage,
        enabled=config.auto.memory_context_coverage_filter_enabled,
    )
    rejected_already_visible = [
        row
        for row in rejected_context_coverage
        if row.get("reason") == "already_visible_in_context"
    ]
    rejected_current_turn = [
        row for row in rejected_context_coverage if row.get("reason") == "current_turn_overlap"
    ]
    trace["add_memory"] = {
        "candidate_card_count": len(candidate_set.candidate_cards) if candidate_set is not None else 0,
        "accepted_card_count": len(candidate_cards),
        "rejected_low_relevance_count": len(rejected_low_relevance),
        "rejected_context_coverage_count": len(rejected_context_coverage),
        "rejected_already_visible_count": len(rejected_already_visible),
        "rejected_current_turn_overlap_count": len(rejected_current_turn),
        "memory_card_min_score": config.auto.memory_card_min_score,
        "context_coverage_filter_enabled": config.auto.memory_context_coverage_filter_enabled,
        "context_coverage": coverage.as_dict(),
        "rejected_low_relevance": rejected_low_relevance,
        "rejected_context_coverage": rejected_context_coverage,
        "context_coverage_decisions": context_coverage_decisions,
    }
    log_stage(
        pipeline="auto_memory",
        stage="context_coverage",
        status="ok" if config.auto.memory_context_coverage_filter_enabled else "skipped",
        request_id=request_id,
        session_id=session_id,
        candidate_cards=len(candidate_set.candidate_cards) if candidate_set is not None else 0,
        accepted_cards=len(candidate_cards),
        rejected_context_coverage=len(rejected_context_coverage),
        rejected_already_visible=len(rejected_already_visible),
        rejected_current_turn_overlap=len(rejected_current_turn),
    )
    if candidate_set is not None:
        candidate_set = dataclasses.replace(
            candidate_set,
            candidate_cards=candidate_cards,
            metadata={
                **candidate_set.metadata,
                "memory_card_min_score": config.auto.memory_card_min_score,
                "rejected_low_relevance_count": len(rejected_low_relevance),
                "memory_context_coverage_filter_enabled": (
                    config.auto.memory_context_coverage_filter_enabled
                ),
                "rejected_context_coverage_count": len(rejected_context_coverage),
                "rejected_already_visible_count": len(rejected_already_visible),
                "rejected_current_turn_overlap_count": len(rejected_current_turn),
            },
        )
    if candidate_set is not None and candidate_cards:
        plan = GreedyAssemblyPlanner().plan_candidate_set(
            candidate_set,
            budget=budget,
            protected_turn_ids=protected_turn_ids,
        )
    else:
        plan = AssemblyPlan(
            plan_id=f"assembly:{request_id}",
            request_id=request_id,
            mode="auto",
            budget=budget,
            materialization_policy={
                "strategy": "compression_only" if compression_plan.has_compression else "no_memory_cards",
                "protected_turn_ids": list(protected_turn_ids),
            },
        )
    cards = projected_cards_from_dicts(candidate_cards)
    selected_items = [item for item in plan.items if item.depth != "omit"]
    if not selected_items and not compression_plan.has_compression:
        trace["assembly_plan"] = plan.as_dict()
        log_stage(
            pipeline="auto_memory",
            stage="assembly",
            status="transport",
            request_id=request_id,
            session_id=session_id,
            started_at=assembly_started,
            reason="memory_assembly_no_selected_cards",
            item_count=len(plan.items),
            selected_items=0,
        )
        return await _auto_memory_fallback_and_forward(
            request_id=request_id,
            session_id=session_id,
            parsed=parsed,
            fmt_name=fmt_name,
            body_bytes=body_bytes,
            method=method,
            url=url,
            headers=headers,
            params=params,
            is_streaming=is_streaming,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            counter=counter,
            store=store,
            reason="memory_assembly_no_selected_cards",
            trace=trace,
        )
    if not selected_items:
        trace["assembly_plan"] = plan.as_dict()
        log_stage(
            pipeline="auto_memory",
            stage="assembly",
            status="ok",
            request_id=request_id,
            session_id=session_id,
            started_at=assembly_started,
            reason="compression_only" if compression_plan.has_compression else "replacement_mandatory_only",
            item_count=len(plan.items),
            selected_items=0,
            selected_tokens=0,
            compressed_events=len(compression_plan.compressed_events),
        )
    else:
        log_stage(
            pipeline="auto_memory",
            stage="assembly",
            status="ok",
            request_id=request_id,
            session_id=session_id,
            started_at=assembly_started,
            plan_id=plan.plan_id,
            item_count=len(plan.items),
            selected_items=len(selected_items),
            selected_tokens=sum(item.token_cost for item in selected_items),
        )

    compression_sections = tuple(compression_manifest_sections(compression_plan, counter))
    add_memory_only = bool(selected_items) and not compression_sections
    effective_materialization_strategy = (
        "late_manifest"
        if materialization_strategy == "replacement" and add_memory_only
        else materialization_strategy
    )
    trace["effective_materialization_strategy"] = effective_materialization_strategy
    materialization_started = stage_started_at()
    log_stage(
        pipeline="auto_memory",
        stage="materialization",
        status="start",
        request_id=request_id,
        session_id=session_id,
        plan_id=plan.plan_id,
        effective_materialization_strategy=effective_materialization_strategy,
    )
    try:
        atoms = group_atoms(parsed, fmt_name, request_id, session_id, counter)
        if materialization_strategy == "replacement" and not add_memory_only:
            materialized = materialize_replacement_assembly_plan(
                raw_payload=parsed,
                provider_format=fmt_name,
                model=model,
                atoms=atoms,
                plan=plan,
                cards=cards,
                counter=counter,
                store=store,
                mandatory_policy={"recent_complete_turns": recent_full_turn_count},
                extra_sections=compression_sections,
                allow_no_token_savings=(
                    config.auto.replacement_no_savings_policy == "allow_within_managed_window"
                ),
                max_token_growth=config.auto.max_memory_growth_tokens,
            )
        else:
            materialized = materialize_memory_assembly_plan(
                raw_payload=parsed,
                provider_format=fmt_name,
                model=model,
                atoms=atoms,
                plan=plan,
                cards=cards,
                counter=counter,
                store=store,
            )
    except ReplacementMaterializationError as exc:
        _log.warning(
            "auto memory materialization fell back for %s: %s",
            request_id,
            exc,
        )
        trace["assembly_plan"] = plan.as_dict()
        trace["materialization_error"] = str(exc)
        log_stage(
            pipeline="auto_memory",
            stage="materialization",
            status="fallback",
            request_id=request_id,
            session_id=session_id,
            started_at=materialization_started,
            reason="memory_materialization_error",
            error=str(exc),
            plan_id=plan.plan_id,
        )
        return await _auto_memory_fallback_and_forward(
            request_id=request_id,
            session_id=session_id,
            parsed=parsed,
            fmt_name=fmt_name,
            body_bytes=body_bytes,
            method=method,
            url=url,
            headers=headers,
            params=params,
            is_streaming=is_streaming,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            counter=counter,
            store=store,
            reason="memory_materialization_error",
            trace=trace,
        )
    except Exception:
        _log.exception("auto memory materialization failed for %s", request_id)
        trace["assembly_plan"] = plan.as_dict()
        log_stage(
            pipeline="auto_memory",
            stage="materialization",
            status="error",
            request_id=request_id,
            session_id=session_id,
            started_at=materialization_started,
            reason="memory_materialization_error",
            plan_id=plan.plan_id,
        )
        return await _auto_memory_fallback_and_forward(
            request_id=request_id,
            session_id=session_id,
            parsed=parsed,
            fmt_name=fmt_name,
            body_bytes=body_bytes,
            method=method,
            url=url,
            headers=headers,
            params=params,
            is_streaming=is_streaming,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            counter=counter,
            store=store,
            reason="memory_materialization_error",
            trace=trace,
        )
    log_stage(
        pipeline="auto_memory",
        stage="materialization",
        status="ok",
        request_id=request_id,
        session_id=session_id,
        started_at=materialization_started,
        plan_id=plan.plan_id,
        selected_cards=len(materialized.selected_card_ids),
        token_estimate=materialized.materialized_payload.token_estimate,
        changed_paths=len(materialized.materialized_payload.changed_paths),
        materialization_strategy=effective_materialization_strategy,
    )
    update_compression_state(
        compression_state,
        session_id=session_id,
        plan=compression_plan,
    )

    detail_scope = None
    if config.auto.internal_detail_tools_enabled and is_streaming:
        trace["internal_detail_tools"] = {
            "enabled": False,
            "reason": "streaming_bypass",
            "tool_names": [],
            "turn_count": 0,
            "event_count": 0,
            "large_history": False,
        }
    elif config.auto.internal_detail_tools_enabled:
        from ctxpress.tools.memory_detail import build_memory_detail_scope

        detail_scope = build_memory_detail_scope(
            store=store,
            session_id=session_id,
            cards=cards,
            selected_card_ids=materialized.selected_card_ids,
            turn_list_threshold=config.auto.detail_tool_turn_list_threshold,
        )
        trace["internal_detail_tools"] = {
            "enabled": bool(detail_scope.available),
            "tool_names": list(detail_scope.tool_names) if detail_scope.available else [],
            "turn_count": len(detail_scope.turn_ids),
            "event_count": len(detail_scope.event_ids),
            "large_history": detail_scope.large_history,
        }
    mat_payload = dataclasses.replace(
        materialized.materialized_payload,
        metadata={
            **materialized.materialized_payload.metadata,
            "effective_materialization_strategy": effective_materialization_strategy,
            "candidate_set": candidate_set.as_dict() if candidate_set is not None else None,
            "compression_plan": compression_plan.as_dict(),
            "trace": trace,
        },
    )
    _record_auto_memory_success(
        request_id=request_id,
        session_id=session_id,
        payload=materialized.payload,
        materialized_payload=mat_payload,
        plan=plan,
        cards=cards,
        store=store,
    )
    effective_body = json.dumps(materialized.payload, ensure_ascii=False).encode("utf-8")
    _log.info(
        "auto memory assembly for %s: cards=%d selected=%d compressed=%d",
        request_id,
        len(candidate_set.candidate_cards) if candidate_set is not None else 0,
        len(materialized.selected_card_ids),
        len(compression_plan.compressed_events),
    )
    try:
        if is_streaming:
            return await _forward_streaming(
                request_id=request_id,
                method=method,
                url=url,
                headers=headers,
                params=params,
                body=effective_body,
                fmt_name=fmt_name,
                upstream=upstream,
                bus=bus,
                start_time=start_time,
                session_id=session_id,
                store=store,
                forward_source="auto_memory",
            )
        if detail_scope is not None and detail_scope.available:
            return await _forward_buffered_with_internal_detail_tools(
                request_id=request_id,
                method=method,
                url=url,
                headers=headers,
                params=params,
                payload=materialized.payload,
                fmt_name=fmt_name,
                upstream=upstream,
                bus=bus,
                start_time=start_time,
                session_id=session_id,
                store=store,
                scope=detail_scope,
            )
        return await _forward_buffered(
            request_id=request_id,
            method=method,
            url=url,
            headers=headers,
            params=params,
            body=effective_body,
            fmt_name=fmt_name,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            session_id=session_id,
            store=store,
            forward_source="auto_memory",
        )
    except httpx.HTTPError as exc:
        return _make_502(request_id, start_time, bus, exc)


def _sync_visible_memory_history(
    *,
    store: object | None,
    config: Config,
    memory_scheduler: object | None,
    request_id: str,
    session_id: str,
    fmt_name: str,
    raw_body: dict | None,
    timestamp: float,
) -> tuple[str, ...]:
    if not config.memory.enabled or store is None:
        return ()
    fmt = get_format(fmt_name)
    if fmt is not None and _classify_request_kind(raw_body, fmt) == "auxiliary":
        log_stage(
            pipeline="memory",
            stage="history_sync",
            status="skipped",
            request_id=request_id,
            session_id=session_id,
            reason="auxiliary_request",
        )
        return ()
    try:
        from ctxpress.memory.history import sync_visible_history

        result = sync_visible_history(
            store,
            session_id=session_id,
            provider_format=fmt_name,
            raw_body=raw_body,
            current_request_id=request_id,
            timestamp=timestamp,
        )
    except Exception:
        _log.warning("visible history sync failed for %s", request_id, exc_info=True)
        log_stage(
            pipeline="memory",
            stage="history_sync",
            status="error",
            request_id=request_id,
            session_id=session_id,
            reason="history_sync_failed",
        )
        return ()

    log_stage(
        pipeline="memory",
        stage="history_sync",
        status="ok" if result.state == "caught_up" else "skipped",
        request_id=request_id,
        session_id=session_id,
        visible_turns=len(result.visible_turn_ids),
        written_turns=len(result.written_turn_ids),
        existing_turns=len(result.existing_turn_ids),
        reason=result.reason or None,
    )
    if result.written_turn_ids and memory_scheduler is not None:
        scheduled = False
        try:
            if hasattr(memory_scheduler, "schedule_session"):
                scheduled = bool(memory_scheduler.schedule_session(session_id))
        except Exception:
            _log.warning(
                "failed to schedule visible history memory build for %s",
                request_id,
                exc_info=True,
            )
        log_stage(
            pipeline="memory",
            stage="history_index_schedule",
            status="scheduled" if scheduled else "skipped",
            request_id=request_id,
            session_id=session_id,
            written_turns=len(result.written_turn_ids),
            reason=None if scheduled else "memory_scheduler_unavailable",
        )
    return result.visible_turn_ids


def _memory_index_status_for_visible_history(
    *,
    store: object | None,
    session_id: str,
    visible_history_turn_ids: tuple[str, ...],
):
    try:
        from ctxpress.memory.history import memory_index_status

        return memory_index_status(
            store,
            session_id=session_id,
            visible_turn_ids=visible_history_turn_ids,
        )
    except Exception:
        _log.warning(
            "memory index status check failed for session_id=%s",
            session_id,
            exc_info=True,
        )
        from ctxpress.memory.history import MemoryIndexStatus

        return MemoryIndexStatus(
            state="failed",
            visible_turn_ids=visible_history_turn_ids,
            reason="memory_index_status_failed",
        )


def _auto_memory_available(config: Config, store: object | None, memory_retrieval: object | None) -> bool:
    return bool(
        config.memory.enabled
        and config.auto.memory_retrieval_enabled
        and store is not None
        and memory_retrieval is not None
        and hasattr(store, "list_canonical_turns")
        and hasattr(store, "list_memory_events")
    )


def _auto_memory_materialization_strategy(config: Config) -> str | None:
    if config.auto.legacy_manifest_assembly_enabled:
        return "legacy_manifest"
    if config.auto.replacement_assembly_enabled:
        return "replacement"
    return None


def _auto_memory_unavailable_reason(
    config: Config,
    store: object | None,
    memory_retrieval: object | None,
) -> str:
    if not config.memory.enabled:
        return "memory_disabled"
    if not config.auto.memory_retrieval_enabled:
        return "memory_retrieval_disabled"
    if store is None:
        return "store_missing"
    if memory_retrieval is None:
        return "memory_retrieval_service_missing"
    missing = [
        method
        for method in ("list_canonical_turns", "list_memory_events")
        if not hasattr(store, method)
    ]
    return "store_missing_" + "_".join(missing) if missing else "unknown"


def _completed_memory_turn_count(
    store: object | None,
    session_id: str,
    current_request_id: str,
) -> int:
    from ctxpress.memory.logical_turns import is_closed_logical_turn

    if store is None or not hasattr(store, "list_canonical_turns"):
        return 0
    turns = store.list_canonical_turns(session_id)
    return sum(
        1
        for turn in turns
        if getattr(turn, "request_id", None) != current_request_id
        and is_closed_logical_turn(turn)
    )


def _recent_visible_turn_ids(
    visible_history_turn_ids: tuple[str, ...],
    count: int,
) -> tuple[str, ...]:
    if count <= 0:
        return ()
    return tuple(visible_history_turn_ids[-count:])


def _expand_protected_turn_ids(
    store: object | None,
    *,
    session_id: str,
    turn_ids: tuple[str, ...],
) -> tuple[str, ...]:
    if not turn_ids:
        return ()
    expanded = dict.fromkeys(turn_ids)
    if (
        store is None
        or not hasattr(store, "get_canonical_turn")
        or not hasattr(store, "list_canonical_turns")
    ):
        return tuple(expanded)
    hashes = set()
    for turn_id in turn_ids:
        turn = store.get_canonical_turn(turn_id)
        content_hash = str(getattr(turn, "content_hash", "") or "") if turn is not None else ""
        if content_hash:
            hashes.add(content_hash)
    if not hashes:
        return tuple(expanded)
    for turn in store.list_canonical_turns(session_id) or ():
        content_hash = str(getattr(turn, "content_hash", "") or "")
        turn_id = str(getattr(turn, "turn_id", "") or "")
        if turn_id and content_hash in hashes:
            expanded.setdefault(turn_id, None)
    return tuple(expanded)


def _protected_turn_token_estimate(
    store: object | None,
    counter: object,
    turn_ids: tuple[str, ...],
) -> int:
    if store is None or not hasattr(store, "get_canonical_turn") or not hasattr(counter, "count_text"):
        return 0
    total = 0
    for turn_id in turn_ids:
        turn = store.get_canonical_turn(turn_id)
        if turn is None:
            continue
        total += int(counter.count_text(_canonical_turn_text(turn)))
    return total


def _canonical_turn_text(turn) -> str:
    parts = []
    user_text = str(getattr(turn, "user_text", "") or "").strip()
    assistant_text = str(getattr(turn, "assistant_text", "") or "").strip()
    tool_outline = str(getattr(turn, "tool_outline", "") or "").strip()
    if user_text:
        parts.append(f"User: {user_text}")
    if assistant_text:
        parts.append(f"Assistant: {assistant_text}")
    if tool_outline:
        parts.append(f"Tools: {tool_outline}")
    return "\n".join(parts)


def _memory_minimum_index_ready(store: object | None, session_id: str) -> bool:
    if store is None or not hasattr(store, "list_memory_events"):
        return False
    events = [
        event
        for event in store.list_memory_events(session_id)
        if getattr(event, "lifecycle_state", "active") == "active"
    ]
    for event in events:
        if not getattr(event, "summary_id", None) or not getattr(event, "raw_context_ref_id", None):
            continue
        if hasattr(store, "get_event_summary") and store.get_event_summary(event.summary_id) is None:
            continue
        if (
            hasattr(store, "get_raw_event_context_ref")
            and store.get_raw_event_context_ref(event.raw_context_ref_id) is None
        ):
            continue
        return True
    return False


def _current_user_query_text(
    parsed: dict,
    request_id: str,
    session_id: str,
    fmt_name: str,
) -> str:
    from ctxpress.memory.canonical_turns import canonical_turn_from_request

    turn = canonical_turn_from_request(
        turn_id=request_id,
        session_id=session_id,
        turn_index=0,
        timestamp=time.time(),
        provider_format=fmt_name,
        raw_body=parsed,
        request_id=request_id,
    )
    return turn.user_text.strip()


def _memory_assembly_budget(
    config: Config,
    context_window: int,
    analysis: PayloadAnalysis,
    *,
    replacement_enabled: bool = False,
    reserved_recent_tokens: int = 0,
):
    from ctxpress.assembly.models import AssemblyBudget

    safety = config.auto.memory_assembly_safety_margin_tokens
    max_memory = config.auto.memory_assembly_max_tokens
    managed_window = int(config.auto.managed_context_window_tokens or 0)
    base_context_window = managed_window if managed_window > 0 else context_window
    base_window = (
        base_context_window
        if base_context_window > 0
        else analysis.total_tokens + safety + max_memory
    )
    reserved_provider = analysis.system_tokens + analysis.tool_definitions_tokens
    reserved_current = analysis.current_message_tokens
    reserved_recent = max(0, int(reserved_recent_tokens)) if replacement_enabled else analysis.history_messages_tokens
    available = max(0, base_window - reserved_provider - reserved_current - reserved_recent - safety)
    if available > max_memory:
        base_window = reserved_provider + reserved_current + reserved_recent + safety + max_memory
    return AssemblyBudget(
        context_window=base_window,
        reserved_provider_tokens=reserved_provider,
        reserved_current_user_tokens=reserved_current,
        reserved_recent_context_tokens=reserved_recent,
        safety_margin_tokens=safety,
    )


def _filter_memory_candidate_cards(
    candidate_cards: tuple[dict[str, object], ...],
    *,
    min_score: float,
) -> tuple[tuple[dict[str, object], ...], list[dict[str, object]]]:
    if min_score <= 0.0 or not candidate_cards:
        return candidate_cards, []
    accepted: list[dict[str, object]] = []
    rejected: list[dict[str, object]] = []
    for card in candidate_cards:
        score = _float_value(card.get("retrieval_score"))
        if score >= min_score:
            accepted.append(card)
            continue
        rejected.append(
            {
                "card_id": str(card.get("card_id") or ""),
                "origin_event_id": str(card.get("origin_event_id") or ""),
                "retrieval_score": score,
                "threshold": min_score,
                "decision": "rejected_low_relevance",
            }
        )
    return tuple(accepted), rejected


def _float_value(value: object) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


async def _auto_memory_fallback_and_forward(
    *,
    request_id: str,
    session_id: str,
    parsed: dict,
    fmt_name: str,
    body_bytes: bytes,
    method: str,
    url: str,
    headers: list[tuple[str, str]],
    params: dict[str, str],
    is_streaming: bool,
    upstream: UpstreamClient,
    bus: EventBus,
    start_time: float,
    counter: object,
    store: object | None,
    reason: str,
    trace: dict[str, object],
) -> Response:
    from ctxpress.assembly.materializer import fallback_memory_materialized_payload
    from ctxpress.recipe.model import Recipe, RecipeMetadata

    trace = {**trace, "fallback_reason": reason}
    materialized = fallback_memory_materialized_payload(
        raw_payload=parsed,
        provider_format=fmt_name,
        plan_id=f"assembly:{request_id}",
        request_id=request_id,
        counter=counter,
        reason=reason,
        trace=trace,
    )
    _record_materialized_payload(materialized, store, session_id=session_id)
    log_stage(
        pipeline="auto_memory",
        stage="materialization",
        status="fallback",
        request_id=request_id,
        session_id=session_id,
        reason=reason,
        materialized_payload_id=materialized.materialized_payload_id,
        token_estimate=materialized.token_estimate,
    )
    _record_recipe(
        Recipe(
            recipe_id=f"rcp:{uuid.uuid4().hex[:12]}",
            request_id=request_id,
            conversation_id=None,
            session_id=session_id,
            base_request_id=request_id,
            block_levels={},
            metadata=RecipeMetadata(
                source="auto",
                proposed_at=time.time(),
                finalized_at=time.time(),
                estimated_tokens_in=materialized.token_estimate,
                estimated_tokens_saved=0,
                apply_status="fallback_transparent",
            ),
            pinned_atoms=set(),
            operations=[],
        ),
        store,
    )
    _log.info("auto memory fallback for %s: %s", request_id, reason)
    try:
        if is_streaming:
            return await _forward_streaming(
                request_id=request_id,
                method=method,
                url=url,
                headers=headers,
                params=params,
                body=body_bytes,
                fmt_name=fmt_name,
                upstream=upstream,
                bus=bus,
                start_time=start_time,
                session_id=session_id,
                store=store,
                forward_source="auto_memory_fallback",
            )
        return await _forward_buffered(
            request_id=request_id,
            method=method,
            url=url,
            headers=headers,
            params=params,
            body=body_bytes,
            fmt_name=fmt_name,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            session_id=session_id,
            store=store,
            forward_source="auto_memory_fallback",
        )
    except httpx.HTTPError as exc:
        return _make_502(request_id, start_time, bus, exc)


def _record_auto_memory_success(
    *,
    request_id: str,
    session_id: str,
    payload: dict,
    materialized_payload,
    plan,
    cards,
    store: object | None,
) -> None:
    from ctxpress.assembly.compat import assembly_plan_to_recipe_plan
    from ctxpress.recipe.model import Recipe, RecipeMetadata

    compat = assembly_plan_to_recipe_plan(
        plan,
        cards,
        base_request_id=request_id,
        session_id=session_id,
        conversation_id=None,
    )
    _record_assembly_plan(compat.plan, store)
    _record_materialized_payload(materialized_payload, store, session_id=session_id)
    _record_recipe(
        Recipe(
            recipe_id=f"rcp:{uuid.uuid4().hex[:12]}",
            request_id=request_id,
            conversation_id=None,
            session_id=session_id,
            base_request_id=request_id,
            block_levels={},
            metadata=RecipeMetadata(
                source="auto",
                proposed_at=time.time(),
                finalized_at=time.time(),
                estimated_tokens_in=materialized_payload.token_estimate,
                estimated_tokens_saved=int(
                    materialized_payload.diff_summary.get("estimated_tokens_saved", 0)
                ),
                apply_status="applied",
            ),
            pinned_atoms=set(),
            operations=[],
            materialized_payload=payload,
        ),
        store,
    )


def _finalize_recipe(outcome, proposed_recipe):
    recipe = outcome.recipe
    if outcome.status == "timed_out":
        recipe = dataclasses.replace(
            recipe,
            metadata=dataclasses.replace(
                recipe.metadata,
                source="hitl_fallback",
                finalized_at=time.time(),
            ),
        )
    return recipe


def _summary_map_for_atoms(store, atoms, config: Config | None) -> dict:
    if store is None or config is None:
        return {}
    from ctxpress.blocks.summarizer import summary_model_key

    cfg = config.blocks.summarizer
    model_key = summary_model_key(cfg.provider, cfg.model)
    summaries = {}
    for atom in atoms:
        artifact = None
        feedback = getattr(getattr(config, "blocks", None), "human_feedback", None)
        if bool(getattr(feedback, "use_human_summaries", True)) and hasattr(
            store, "get_effective_summary_for_atom"
        ):
            artifact = store.get_effective_summary_for_atom(str(atom.atom_id), atom.content_hash)
        if artifact is not None:
            summaries[atom.atom_id] = artifact.summary_text
            continue
        if not hasattr(store, "get_summary"):
            continue
        record = store.get_summary(atom.content_hash, model_key)
        if record is not None and record.summary_text:
            summaries[atom.atom_id] = record.summary_text
    return summaries


def _apply_recipe_to_body(
    parsed, fmt_name, atoms, recipe, body_bytes, counter, store=None, config=None
):
    from ctxpress.recipe.apply import apply_recipe
    from ctxpress.recipe.materializer import materialize_recipe_payload

    original_tokens = sum(a.tokens for a in atoms)
    try:
        materialized_payload = getattr(recipe, "materialized_payload", None)
        if isinstance(materialized_payload, dict):
            effective = json.dumps(materialized_payload, ensure_ascii=False).encode("utf-8")
            rewritten_tokens = counter.count_text(
                json.dumps(materialized_payload, ensure_ascii=False)
            )
            return effective, rewritten_tokens, max(0, original_tokens - rewritten_tokens), False
        summaries = _summary_map_for_atoms(store, atoms, config)
        if recipe.omitted_atoms:
            materialized = materialize_recipe_payload(
                parsed,
                fmt_name,
                atoms,
                recipe,
                counter,
                summaries,
                omitted_atom_ids=recipe.omitted_atoms,
            )
            if materialized.validation.get("status") != "ok":
                reason = "; ".join(str(err) for err in materialized.validation.get("errors", []))
                raise RuntimeError(reason or "materialization failed")
            effective = json.dumps(materialized.payload, ensure_ascii=False).encode("utf-8")
            saved = int(materialized.diff_summary.get("estimated_tokens_saved", 0))
            return effective, materialized.token_estimate, saved, False
        result = apply_recipe(
            parsed,
            fmt_name,
            atoms,
            recipe.block_levels,
            recipe.pinned_atoms,
            counter,
            summaries,
        )
        effective = json.dumps(result.rewritten, ensure_ascii=False).encode("utf-8")
        return effective, result.rewritten_tokens, result.estimated_tokens_saved, False
    except Exception:
        _log.exception("HITL apply failed for %s, transparent forward", recipe.request_id)
        return body_bytes, original_tokens, 0, True


async def _auto_rewrite_and_forward(
    *,
    request_id: str,
    session_id: str,
    parsed: dict,
    fmt_name: str,
    body_bytes: bytes,
    method: str,
    url: str,
    headers: list[tuple[str, str]],
    params: dict[str, str],
    model: str,
    is_streaming: bool,
    upstream: UpstreamClient,
    bus: EventBus,
    start_time: float,
    counter: object,
    config: Config,
    store: object | None,
    summary_scheduler: object | None,
    context_window: int,
) -> Response:
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.recipe.apply import apply_recipe
    from ctxpress.recipe.cache import safe_rewrite_atom_ids
    from ctxpress.recipe.model import Recipe, RecipeMetadata
    from ctxpress.recipe.propose import propose_recipe

    atoms = group_atoms(parsed, fmt_name, request_id, session_id, counter)
    safe_atom_ids = safe_rewrite_atom_ids(parsed, fmt_name, atoms, model)
    if _auto_allow_l2_summary(config) and summary_scheduler is not None:
        waitable = _queue_auto_l2_summaries(
            summary_scheduler,
            parsed,
            fmt_name,
            request_id,
            session_id,
            counter,
            model,
            config,
            wait=True,
        )
        if waitable is not None:
            await waitable

    summaries = (
        _summary_map_for_atoms(store, atoms, config) if _auto_allow_l2_summary(config) else {}
    )
    try:
        levels = propose_recipe(
            atoms,
            context_window,
            counter,
            threshold_hard=config.auto.threshold_hard,
            threshold_soft=config.auto.threshold_soft,
            eligible_atom_ids=safe_atom_ids,
            allow_l2_summary=_auto_allow_l2_summary(config),
            l2_summaries=summaries,
        )
        result = apply_recipe(parsed, fmt_name, atoms, levels, set(), counter, summaries)
        effective_body = json.dumps(result.rewritten, ensure_ascii=False).encode("utf-8")
        fallback = False
        rewritten_tokens = result.rewritten_tokens
        saved = result.estimated_tokens_saved
    except Exception:
        _log.exception("auto apply failed for %s, transparent forward", request_id)
        effective_body = body_bytes
        fallback = True
        rewritten_tokens = sum(a.tokens for a in atoms)
        saved = 0
        from ctxpress.recipe.model import Level

        levels = {a.atom_id: Level.L3_FULL for a in atoms}

    recipe = Recipe(
        recipe_id=f"rcp:{uuid.uuid4().hex[:12]}",
        request_id=request_id,
        conversation_id=None,
        session_id=session_id,
        base_request_id=request_id,
        block_levels=levels,
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=time.time(),
            finalized_at=time.time(),
            estimated_tokens_in=rewritten_tokens,
            estimated_tokens_saved=saved,
            apply_status="fallback_transparent" if fallback else "applied",
        ),
        pinned_atoms=set(),
        operations=[],
    )
    _record_recipe(recipe, store)
    _log.info("auto rewrite for %s: saved=%d fallback=%s", request_id, saved, fallback)

    try:
        if is_streaming:
            return await _forward_streaming(
                request_id=request_id,
                method=method,
                url=url,
                headers=headers,
                params=params,
                body=effective_body,
                fmt_name=fmt_name,
                upstream=upstream,
                bus=bus,
                start_time=start_time,
                session_id=session_id,
                store=store,
                forward_source="auto_rewrite",
            )
        return await _forward_buffered(
            request_id=request_id,
            method=method,
            url=url,
            headers=headers,
            params=params,
            body=effective_body,
            fmt_name=fmt_name,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            session_id=session_id,
            store=store,
            forward_source="auto_rewrite",
        )
    except httpx.HTTPError as exc:
        return _make_502(request_id, start_time, bus, exc)


def _record_recipe(recipe, store):
    if store is None:
        return
    try:
        store.write_recipe(recipe)
    except Exception:
        _log.exception("recipe persistence failed for %s", recipe.recipe_id)


def _record_assembly_plan(plan, store):
    if store is None or not hasattr(store, "write_assembly_plan"):
        return
    try:
        store.write_assembly_plan(plan)
    except Exception:
        _log.exception("assembly plan persistence failed for %s", getattr(plan, "plan_id", "?"))


def _record_materialized_payload(payload, store, *, session_id: str) -> None:
    if store is None or not hasattr(store, "write_materialized_payload"):
        return
    try:
        store.write_materialized_payload(payload, session_id=session_id)
    except Exception:
        _log.exception(
            "materialized payload persistence failed for %s",
            getattr(payload, "materialized_payload_id", "?"),
        )


def _record_forwarded_payload(
    store,
    *,
    request_id: str,
    session_id: str,
    fmt_name: str,
    body: bytes,
    source: str,
) -> None:
    if store is None or not hasattr(store, "write_forwarded_payload"):
        return
    payload = None
    try:
        if body.strip():
            payload = json.loads(body.decode("utf-8"))
    except Exception:
        payload = None
    try:
        store.write_forwarded_payload(
            request_id=request_id,
            session_id=session_id or None,
            provider_format=fmt_name,
            payload=payload,
            body_bytes=len(body),
            payload_hash="sha256:" + hashlib.sha256(body).hexdigest(),
            source=source,
            created_at=time.time(),
        )
    except Exception:
        _log.exception("forwarded payload persistence failed for %s", request_id)


def _make_502(request_id: str, start_time: float, bus: EventBus, exc: Exception) -> Response:
    duration_ms = (time.monotonic() - start_time) * 1000.0
    bus.emit(
        RequestEnd(
            request_id=request_id,
            timestamp=time.time(),
            duration_ms=duration_ms,
            status_code=502,
            usage=None,
            response_text_chars=0,
            error=f"{type(exc).__name__}: {exc}",
        )
    )
    log_stage(
        pipeline="request",
        stage="forward",
        status="error",
        request_id=request_id,
        duration_ms=round(duration_ms, 3),
        status_code=502,
        error_type=type(exc).__name__,
    )
    log_stage(
        pipeline="request",
        stage="response_recorded",
        status="error",
        request_id=request_id,
        duration_ms=round(duration_ms, 3),
        status_code=502,
    )
    return Response(
        content=json.dumps({"error": {"type": "ctxpress_upstream_error", "message": str(exc)}}),
        status_code=502,
        media_type="application/json",
    )


async def _hold_and_forward(
    *,
    request_id: str,
    session_id: str,
    parsed: dict,
    fmt: object,
    fmt_name: str,
    body_bytes: bytes,
    method: str,
    url: str,
    headers: list[tuple[str, str]],
    params: dict[str, str],
    model: str,
    is_streaming: bool,
    upstream: UpstreamClient,
    bus: EventBus,
    start_time: float,
    counter: object,
    config: Config,
    coordinator: object,
    store: object | None,
    context_window: int,
) -> Response:
    try:
        proposed_recipe, review, atoms = _build_review(
            request_id,
            session_id,
            parsed,
            fmt_name,
            model,
            counter,
            config,
            context_window,
            store,
        )
    except Exception:
        _log.exception("HITL review construction failed for %s, transparent forward", request_id)
        try:
            if is_streaming:
                return await _forward_streaming(
                    request_id=request_id,
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    body=body_bytes,
                    fmt_name=fmt_name,
                    upstream=upstream,
                    bus=bus,
                    start_time=start_time,
                    session_id=session_id,
                    store=store,
                    forward_source="hitl_review_fallback",
                )
            return await _forward_buffered(
                request_id=request_id,
                method=method,
                url=url,
                headers=headers,
                params=params,
                body=body_bytes,
                fmt_name=fmt_name,
                upstream=upstream,
                bus=bus,
                start_time=start_time,
                session_id=session_id,
                store=store,
                forward_source="hitl_review_fallback",
            )
        except httpx.HTTPError as exc:
            return _make_502(request_id, start_time, bus, exc)

    _log.info("HITL hold for %s (streaming=%s)", request_id, is_streaming)

    if is_streaming:
        return await _hold_and_forward_streaming(
            request_id=request_id,
            parsed=parsed,
            fmt_name=fmt_name,
            body_bytes=body_bytes,
            method=method,
            url=url,
            headers=headers,
            params=params,
            atoms=atoms,
            proposed_recipe=proposed_recipe,
            review=review,
            config=config,
            coordinator=coordinator,
            store=store,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            counter=counter,
        )

    return await _hold_and_forward_buffered(
        request_id=request_id,
        parsed=parsed,
        fmt_name=fmt_name,
        body_bytes=body_bytes,
        method=method,
        url=url,
        headers=headers,
        params=params,
        atoms=atoms,
        proposed_recipe=proposed_recipe,
        review=review,
        config=config,
        coordinator=coordinator,
        store=store,
        upstream=upstream,
        bus=bus,
        start_time=start_time,
        counter=counter,
    )


async def _hold_and_forward_buffered(
    *,
    request_id,
    parsed,
    fmt_name,
    body_bytes,
    method,
    url,
    headers,
    params,
    atoms,
    proposed_recipe,
    review,
    config,
    coordinator,
    store,
    upstream,
    bus,
    start_time,
    counter,
):
    outcome = await coordinator.hold_with_outcome(
        request_id,
        review.session_id,
        None,
        proposed_recipe,
        timeout_s=config.hitl.hold_timeout_seconds,
        review=review,
    )

    if outcome.status == "cancelled":
        _log.info("HITL cancelled for %s, transparent forward", request_id)
        try:
            return await _forward_buffered(
                request_id=request_id,
                method=method,
                url=url,
                headers=headers,
                params=params,
                body=body_bytes,
                fmt_name=fmt_name,
                upstream=upstream,
                bus=bus,
                start_time=start_time,
                session_id=review.session_id,
                store=store,
                forward_source="hitl_cancelled",
            )
        except httpx.HTTPError as exc:
            return _make_502(request_id, start_time, bus, exc)

    recipe = _finalize_recipe(outcome, proposed_recipe)
    effective_body, rewritten_tokens, saved, fallback = _apply_recipe_to_body(
        parsed, fmt_name, atoms, recipe, body_bytes, counter, store, config
    )

    final_recipe = dataclasses.replace(
        recipe,
        metadata=dataclasses.replace(
            recipe.metadata,
            finalized_at=time.time(),
            apply_status="fallback_transparent" if fallback else "applied",
            estimated_tokens_in=rewritten_tokens,
            estimated_tokens_saved=saved,
        ),
    )
    _log.info(
        "HITL %s for %s: saved=%d fallback=%s",
        outcome.status,
        request_id,
        saved,
        fallback,
    )
    _record_recipe(final_recipe, store)

    try:
        return await _forward_buffered(
            request_id=request_id,
            method=method,
            url=url,
            headers=headers,
            params=params,
            body=effective_body,
            fmt_name=fmt_name,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            session_id=review.session_id,
            store=store,
            forward_source="hitl",
        )
    except httpx.HTTPError as exc:
        return _make_502(request_id, start_time, bus, exc)


async def _hold_and_forward_streaming(
    *,
    request_id,
    parsed,
    fmt_name,
    body_bytes,
    method,
    url,
    headers,
    params,
    atoms,
    proposed_recipe,
    review,
    config,
    coordinator,
    store,
    upstream,
    bus,
    start_time,
    counter,
):
    ping_interval = config.hitl.ping_interval_seconds
    ping_frame = build_keepalive_frame(fmt_name)

    hold_fut = asyncio.ensure_future(
        coordinator.hold_with_outcome(
            request_id,
            review.session_id,
            None,
            proposed_recipe,
            timeout_s=config.hitl.hold_timeout_seconds,
            review=review,
        )
    )

    async def stream_with_hold():
        try:
            while not hold_fut.done():
                yield ping_frame
                done, _ = await asyncio.wait({hold_fut}, timeout=ping_interval)
                if not done:
                    continue
                break

            outcome = hold_fut.result()
        except asyncio.CancelledError:
            if not hold_fut.done():
                hold_fut.cancel()
            try:
                await hold_fut
            except (asyncio.CancelledError, Exception):
                pass
            return
        except Exception:
            _log.exception("HITL hold failed (streaming) for %s", request_id)
            effective_body = body_bytes
            outcome = None
        else:
            if outcome is not None and outcome.status == "cancelled":
                _log.info("HITL cancelled (streaming) for %s, transparent forward", request_id)
                effective_body = body_bytes
            elif outcome is not None:
                recipe = _finalize_recipe(outcome, proposed_recipe)
                effective_body, rewritten_tokens, saved, fallback = _apply_recipe_to_body(
                    parsed,
                    fmt_name,
                    atoms,
                    recipe,
                    body_bytes,
                    counter,
                    store,
                    config,
                )
                final_recipe = dataclasses.replace(
                    recipe,
                    metadata=dataclasses.replace(
                        recipe.metadata,
                        finalized_at=time.time(),
                        apply_status="fallback_transparent" if fallback else "applied",
                        estimated_tokens_in=rewritten_tokens,
                        estimated_tokens_saved=saved,
                    ),
                )
                _log.info(
                    "HITL %s (streaming) for %s: saved=%d fallback=%s",
                    outcome.status,
                    request_id,
                    saved,
                    fallback,
                )
                _record_recipe(final_recipe, store)
            else:
                effective_body = body_bytes

        try:
            _record_forwarded_payload(
                store,
                request_id=request_id,
                session_id=review.session_id,
                fmt_name=fmt_name,
                body=effective_body,
                source="hitl_streaming",
            )
            req = upstream.client.build_request(
                method,
                url,
                headers=headers,
                content=effective_body,
                params=params,
            )
            resp = await upstream.client.send(req, stream=True)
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
            yield json.dumps(
                {"error": {"type": "ctxpress_upstream_error", "message": str(exc)}}
            ).encode()
            return

        parser = SSEParser()
        accum = UsageAccumulator(fmt_name)

        try:
            async for chunk in resp.aiter_raw():
                yield chunk
                try:
                    for ev in parser.feed(chunk):
                        accum.feed_event(ev)
                except Exception:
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
                    response_text=accum.response_text,
                    response_text_truncated=accum.response_text_truncated,
                    response_preview=accum.preview,
                    response_tool_call_count=accum.tool_call_count,
                    response_tool_names=accum.tool_names,
                    error=(None if 200 <= resp.status_code < 400 else f"http_{resp.status_code}"),
                )
            )

    return StreamingResponse(
        stream_with_hold(),
        status_code=200,
        media_type="text/event-stream",
    )


# ---------------------------------------------------------------------------
# Forwarders
# ---------------------------------------------------------------------------

_INTERNAL_DETAIL_TOOL_MAX_ROUNDS = 2
_INTERNAL_DETAIL_TOOL_RESULT_MAX_CHARS = 12_000


async def _forward_buffered_with_internal_detail_tools(
    *,
    request_id: str,
    method: str,
    url: str,
    headers: list[tuple[str, str]],
    params: dict[str, str],
    payload: dict,
    fmt_name: str,
    upstream: UpstreamClient,
    bus: EventBus,
    start_time: float,
    session_id: str,
    store: object | None,
    scope,
) -> Response:
    fmt = get_format(fmt_name)
    if fmt is None or _internal_tool_name_conflicts(fmt, payload, scope.tool_names):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return await _forward_buffered(
            request_id=request_id,
            method=method,
            url=url,
            headers=headers,
            params=params,
            body=body,
            fmt_name=fmt_name,
            upstream=upstream,
            bus=bus,
            start_time=start_time,
            session_id=session_id,
            store=store,
            forward_source="auto_memory",
        )

    from ctxpress.tools.memory_detail import (
        INTERNAL_MEMORY_TOOL_NAMES,
        execute_memory_detail_tool,
    )

    internal_names = set(INTERNAL_MEMORY_TOOL_NAMES)
    tool_defs = fmt.internal_detail_tool_definitions(
        scope.tool_names,
        require_event_id=bool(scope.large_history),
    )
    current_payload = fmt.add_internal_detail_tools(payload, tool_defs)
    response = None
    for round_index in range(_INTERNAL_DETAIL_TOOL_MAX_ROUNDS + 1):
        body = json.dumps(current_payload, ensure_ascii=False).encode("utf-8")
        _record_forwarded_payload(
            store,
            request_id=request_id,
            session_id=session_id,
            fmt_name=fmt_name,
            body=body,
            source="auto_memory_internal_tools",
        )
        log_stage(
            pipeline="auto_memory",
            stage="internal_detail_tool_loop",
            status="forward",
            request_id=request_id,
            session_id=session_id,
            round_index=round_index,
            body_bytes=len(body),
        )
        response = await upstream.client.request(
            method,
            url,
            headers=headers,
            content=body,
            params=params,
        )
        response_body = _json_response_body(response)
        tool_calls = fmt.extract_tool_calls(response_body) if response_body else []
        if not tool_calls:
            return _final_buffered_response(
                request_id=request_id,
                response=response,
                fmt_name=fmt_name,
                bus=bus,
                start_time=start_time,
                forward_started=None,
            )
        if any(str(call.get("name") or "") not in internal_names for call in tool_calls):
            log_stage(
                pipeline="auto_memory",
                stage="internal_detail_tool_loop",
                status="bypass",
                request_id=request_id,
                session_id=session_id,
                reason="non_internal_tool_call",
                tool_count=len(tool_calls),
            )
            return _final_buffered_response(
                request_id=request_id,
                response=response,
                fmt_name=fmt_name,
                bus=bus,
                start_time=start_time,
                forward_started=None,
            )
        if round_index >= _INTERNAL_DETAIL_TOOL_MAX_ROUNDS:
            return _internal_tool_round_limit_response(
                request_id=request_id,
                bus=bus,
                start_time=start_time,
            )

        results = []
        for call in tool_calls:
            result = execute_memory_detail_tool(
                scope,
                tool_use_id=str(call.get("id") or ""),
                name=str(call.get("name") or ""),
                arguments=call.get("input") if isinstance(call.get("input"), dict) else {},
                max_chars=_INTERNAL_DETAIL_TOOL_RESULT_MAX_CHARS,
            )
            results.append(
                {
                    "tool_use_id": result.tool_use_id,
                    "name": result.name,
                    "output": result.output,
                }
            )
        log_stage(
            pipeline="auto_memory",
            stage="internal_detail_tool_loop",
            status="executed",
            request_id=request_id,
            session_id=session_id,
            round_index=round_index,
            tool_names=[str(call.get("name") or "") for call in tool_calls],
        )
        current_payload = fmt.append_internal_tool_results(current_payload, response_body, results)

    if response is not None:
        return _final_buffered_response(
            request_id=request_id,
            response=response,
            fmt_name=fmt_name,
            bus=bus,
            start_time=start_time,
            forward_started=None,
        )
    return _internal_tool_round_limit_response(request_id=request_id, bus=bus, start_time=start_time)


def _json_response_body(response: httpx.Response) -> dict:
    try:
        if "application/json" in response.headers.get("content-type", ""):
            body = response.json()
            return body if isinstance(body, dict) else {}
    except Exception:
        return {}
    return {}


def _final_buffered_response(
    *,
    request_id: str,
    response: httpx.Response,
    fmt_name: str,
    bus: EventBus,
    start_time: float,
    forward_started: float | None,
) -> Response:
    duration_ms = (time.monotonic() - start_time) * 1000.0
    accum = UsageAccumulator(fmt_name)
    try:
        accum.feed_full_response(response.json())
    except Exception:
        pass
    bus.emit(
        RequestEnd(
            request_id=request_id,
            timestamp=time.time(),
            duration_ms=duration_ms,
            status_code=response.status_code,
            usage=accum.snapshot() if fmt_name != "unknown" else None,
            response_text_chars=accum.text_chars,
            response_text=accum.response_text,
            response_text_truncated=accum.response_text_truncated,
            response_preview=accum.preview,
            response_tool_call_count=accum.tool_call_count,
            response_tool_names=accum.tool_names,
            error=None if 200 <= response.status_code < 400 else f"http_{response.status_code}",
        )
    )
    forward_status = "ok" if 200 <= response.status_code < 400 else "error"
    if forward_started is not None:
        log_stage(
            pipeline="request",
            stage="forward",
            status=forward_status,
            request_id=request_id,
            started_at=forward_started,
            status_code=response.status_code,
            response_bytes=len(response.content),
        )
    log_stage(
        pipeline="request",
        stage="response_recorded",
        status=forward_status,
        request_id=request_id,
        duration_ms=round(duration_ms, 3),
        status_code=response.status_code,
        response_text_chars=accum.text_chars,
    )
    return Response(
        content=response.content,
        status_code=response.status_code,
        headers=dict(UpstreamClient.filter_response_headers(response.headers)),
        media_type=response.headers.get("content-type"),
    )


def _internal_tool_round_limit_response(
    *,
    request_id: str,
    bus: EventBus,
    start_time: float,
) -> Response:
    duration_ms = (time.monotonic() - start_time) * 1000.0
    message = "ctxpress internal detail tool round limit reached"
    bus.emit(
        RequestEnd(
            request_id=request_id,
            timestamp=time.time(),
            duration_ms=duration_ms,
            status_code=502,
            usage=None,
            response_text_chars=0,
            error="ctxpress_internal_tool_round_limit",
        )
    )
    return Response(
        content=json.dumps(
            {"error": {"type": "ctxpress_internal_tool_round_limit", "message": message}}
        ),
        status_code=502,
        media_type="application/json",
    )


def _internal_tool_name_conflicts(fmt, payload: dict, tool_names: tuple[str, ...]) -> bool:
    reserved = set(tool_names)
    if not reserved:
        return False
    for tool in fmt.extract_tools(payload):
        if not isinstance(tool, dict):
            continue
        name = tool.get("name")
        function = tool.get("function")
        if name in reserved:
            return True
        if isinstance(function, dict) and function.get("name") in reserved:
            return True
    return False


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
    session_id: str = "",
    store: object | None = None,
    forward_source: str = "forwarder",
) -> Response:
    forward_started = stage_started_at()
    log_stage(
        pipeline="request",
        stage="forward",
        status="start",
        request_id=request_id,
        fmt=fmt_name,
        stream=False,
        body_bytes=len(body),
    )
    _record_forwarded_payload(
        store,
        request_id=request_id,
        session_id=session_id,
        fmt_name=fmt_name,
        body=body,
        source=forward_source,
    )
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
            response_text=accum.response_text,
            response_text_truncated=accum.response_text_truncated,
            response_preview=accum.preview,
            response_tool_call_count=accum.tool_call_count,
            response_tool_names=accum.tool_names,
            error=None if 200 <= resp.status_code < 400 else f"http_{resp.status_code}",
        )
    )
    forward_status = "ok" if 200 <= resp.status_code < 400 else "error"
    log_stage(
        pipeline="request",
        stage="forward",
        status=forward_status,
        request_id=request_id,
        started_at=forward_started,
        status_code=resp.status_code,
        response_bytes=len(resp.content),
    )
    log_stage(
        pipeline="request",
        stage="response_recorded",
        status=forward_status,
        request_id=request_id,
        duration_ms=round(duration_ms, 3),
        status_code=resp.status_code,
        response_text_chars=accum.text_chars,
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
    session_id: str = "",
    store: object | None = None,
    forward_source: str = "forwarder",
) -> StreamingResponse:
    # Use httpx.send(..., stream=True) so we can read status/headers BEFORE
    # returning the StreamingResponse, then drain the body lazily.
    forward_started = stage_started_at()
    log_stage(
        pipeline="request",
        stage="forward",
        status="start",
        request_id=request_id,
        fmt=fmt_name,
        stream=True,
        body_bytes=len(body),
    )
    req = upstream.client.build_request(method, url, headers=headers, content=body, params=params)
    _record_forwarded_payload(
        store,
        request_id=request_id,
        session_id=session_id,
        fmt_name=fmt_name,
        body=body,
        source=forward_source,
    )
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
                    response_text=accum.response_text,
                    response_text_truncated=accum.response_text_truncated,
                    response_preview=accum.preview,
                    response_tool_call_count=accum.tool_call_count,
                    response_tool_names=accum.tool_names,
                    error=(None if 200 <= resp.status_code < 400 else f"http_{resp.status_code}"),
                )
            )
            forward_status = "ok" if 200 <= resp.status_code < 400 else "error"
            log_stage(
                pipeline="request",
                stage="forward",
                status=forward_status,
                request_id=request_id,
                started_at=forward_started,
                status_code=resp.status_code,
            )
            log_stage(
                pipeline="request",
                stage="response_recorded",
                status=forward_status,
                request_id=request_id,
                duration_ms=round(duration_ms, 3),
                status_code=resp.status_code,
                response_text_chars=accum.text_chars,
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


def _manual_hold_eligible(parsed: dict, fmt: PayloadFormat) -> bool:
    """Return whether a request should consume the manual hold-next latch."""
    return _classify_request_kind(parsed, fmt) != "auxiliary"


def _classify_request_kind(parsed: dict | None, fmt: PayloadFormat | None) -> str:
    if parsed is None or fmt is None:
        return "unknown"
    try:
        request_kind, _ = classify_request(parsed, fmt)
    except Exception:
        _log.exception("request classification failed")
        return "unknown"
    return request_kind


def _looks_like_json(body: bytes) -> bool:
    if not body:
        return False
    head = body.lstrip()[:1]
    return head in (b"{", b"[")
