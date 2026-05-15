from __future__ import annotations

import ast
from pathlib import Path

import httpx
from rich.console import Console

from ctxpress.tui.client import TuiClient
from ctxpress.tui.dto import REQUIRED_STATE_CODES
from ctxpress.tui.fixtures import demo_snapshot
from ctxpress.tui.layout import layout_mode
from ctxpress.tui.render import render_app
from ctxpress.tui.state import DemoDataSource, TuiState


def _render_text(state: TuiState, width: int, height: int) -> str:
    console = Console(width=width, height=height, record=True, color_system=None)
    console.print(render_app(state, width=width, height=height))
    return console.export_text(styles=False)


def test_layout_modes_are_explicit() -> None:
    assert layout_mode(140, 40) == "desktop"
    assert layout_mode(100, 30) == "compact"
    assert layout_mode(70, 24) == "narrow"
    assert layout_mode(59, 24) == "too_small"
    assert layout_mode(100, 15) == "too_small"


def test_demo_render_covers_panels_and_required_states() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True)
    state.refresh(source)

    desktop = _render_text(state, 140, 40)
    for label in (
        "context/cache",
        "traffic",
        "compression",
        "assembly",
        "health",
        "requests",
        "signals",
    ):
        assert label in desktop
    for code in REQUIRED_STATE_CODES:
        assert code in desktop

    compact = _render_text(state, 100, 30)
    assert "overview" in compact
    assert "requests" in compact

    narrow = _render_text(state, 70, 24)
    assert "overview" in narrow
    assert "context/cache" in narrow

    too_small = _render_text(state, 50, 12)
    assert "Terminal size too small" in too_small


def test_inspector_views_render_wire_blocks_rewrite_and_raw() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True)
    state.refresh(source)
    state.screen = "inspector"

    state.dispatch_key("w")
    wire = _render_text(state, 120, 32)
    assert "turn inspector" in wire
    assert "raw_request_unavailable" in wire
    assert "bash" in wire

    state.dispatch_key("b")
    blocks = _render_text(state, 120, 32)
    assert "summary_missing" in blocks
    assert "summary_stale" in blocks

    state.dispatch_key("r")
    rewrite = _render_text(state, 120, 32)
    assert "rewrite_unavailable" in rewrite
    assert "fallback_transparent" in rewrite

    state.dispatch_key("a")
    raw = _render_text(state, 120, 32)
    assert "raw_request_unavailable" in raw


def test_hundled_overlays_and_dangerous_action_confirmation() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True)
    state.refresh(source)

    state.dispatch_key("?")
    assert state.overlay == "help"
    assert "help" in _render_text(state, 100, 30)

    state.dispatch_key("?")
    state.dispatch_key("/")
    state.dispatch_key("h")
    state.dispatch_key("i")
    assert state.filter_active is True
    assert state.filter_text == "hi"
    assert "filter: hi" in _render_text(state, 100, 30)
    state.dispatch_key("enter")
    assert state.filter_active is False

    state.dispatch_key("v")
    assert state.overlay == "view"
    assert "view menu" in _render_text(state, 100, 30)

    state.dispatch_key("c")
    assert state.overlay == "config"
    assert "config" in _render_text(state, 100, 30)

    state.dispatch_key("enter")
    assert state.confirm is not None
    assert state.overlay == "confirm"
    state.dispatch_key("y", source)
    assert state.confirm is None
    assert "release: demo" in state.status

    state.dispatch_key("x")
    assert state.confirm is not None
    assert state.confirm.action == "fallback_transparent"
    state.dispatch_key("esc")
    assert state.confirm is None


def test_client_fetches_live_snapshot_and_actions() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        path = request.url.path
        if path == "/_api/health":
            return _json({"status": "ok", "version": "test"})
        if path == "/_api/tui/overview":
            return _json({"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}})
        if path == "/_api/tui/context-cache":
            return _json({"window": {}, "cache": {"risk": "cache_risk_unknown"}})
        if path == "/_api/tui/requests":
            return _json(
                {
                    "selected_request_id": "req1",
                    "requests": [{"request_id": "req1", "state": "hitl_pending"}],
                }
            )
        if path == "/_api/turns/req1/inspector":
            return _json({"request_id": "req1", "raw_state": "raw_request_unavailable"})
        if path == "/_api/tui/hitl-review/req1":
            return _json({"request_id": "req1", "blocks": [{"block_id": "block1"}]})
        if path == "/_api/tui/blocks/block1":
            return _json({"block_id": "block1", "summary_status": "summary_missing"})
        if path == "/_api/tui/action-preview":
            return _json({"preview": {"status": "rejected", "code": "protected_atom"}})
        if path == "/_api/hitl/req1/release":
            return _json({"status": "released"})
        if path == "/_api/hitl/req1/use-auto":
            return _json({"status": "released", "action": "use_auto"})
        if path == "/_api/hitl/req1/cancel":
            return _json({"status": "cancelled", "action": "fallback_transparent"})
        return httpx.Response(404, json={"code": "not_found", "error": path})

    client = TuiClient(
        "http://testserver",
        transport=httpx.MockTransport(handler),
    )
    try:
        snapshot = client.fetch_snapshot(selected_request_id="req1")
        assert snapshot["health"]["status"] == "ok"
        assert snapshot["hitl_review"]["blocks"][0]["block_id"] == "block1"
        assert snapshot["block_detail"]["summary_status"] == "summary_missing"
        assert snapshot["action_preview"]["preview"]["code"] == "protected_atom"

        assert client.release("req1")["status"] == "released"
        assert client.use_auto("req1")["action"] == "use_auto"
        assert client.cancel("req1")["action"] == "fallback_transparent"
    finally:
        client.close()

    assert ("GET", "/_api/tui/overview") in calls
    assert ("POST", "/_api/hitl/req1/cancel") in calls


def test_render_modules_have_no_io_or_backend_domain_imports() -> None:
    forbidden_import_roots = {
        "ctxpress.store",
        "ctxpress.blocks",
        "ctxpress.recipe",
        "ctxpress.proxy",
        "ctxpress.observe",
        "httpx",
        "urllib",
        "requests",
        "sqlite3",
        "asyncio",
    }
    forbidden_calls = {"open", "sleep"}
    for relative in (
        "ctxpress/tui/render.py",
        "ctxpress/tui/widgets.py",
        "ctxpress/tui/layout.py",
    ):
        tree = ast.parse(Path(relative).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in forbidden_import_roots
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not any(
                    node.module == root or node.module.startswith(f"{root}.")
                    for root in forbidden_import_roots
                )
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name):
                    assert func.id not in forbidden_calls
                elif isinstance(func, ast.Attribute):
                    assert func.attr not in forbidden_calls


def test_demo_fixture_is_stable_copy() -> None:
    first = demo_snapshot()
    first["health"]["status"] = "changed"
    second = demo_snapshot()
    assert second["health"]["status"] == "ok"


def _json(data: dict) -> httpx.Response:
    return httpx.Response(200, json=data)
