"""Pure Rich rendering for the ctxpress TUI."""

from __future__ import annotations

import json
from typing import Any

from rich import box
from rich.columns import Columns
from rich.console import Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ctxpress.tui.dto import as_dict, as_list, collect_state_codes, integer, number, text
from ctxpress.tui.layout import LayoutMode, layout_mode
from ctxpress.tui.state import TuiState
from ctxpress.tui.widgets import badge, clip, meter, pct, tokens


def render_app(state: TuiState, *, width: int, height: int) -> RenderableType:
    mode = layout_mode(width, height)
    if mode == "too_small":
        return _too_small(width, height)

    header = _header(state, mode)
    footer = _footer(state)
    body = _body(state, mode, width)
    parts: list[RenderableType] = [header, body]
    overlay = _overlay(state)
    if overlay is not None:
        parts.append(overlay)
    parts.append(footer)
    return Group(*parts)


def _too_small(width: int, height: int) -> Panel:
    return Panel(
        Text(
            f"Terminal size too small: {width}x{height}. ctxpress TUI needs at least 60x16.",
            style="bold yellow",
        ),
        title="ctxpress",
        border_style="yellow",
    )


def _header(state: TuiState, mode: LayoutMode) -> Panel:
    overview = as_dict(state.snapshot_data.get("overview"))
    proxy = as_dict(overview.get("proxy"))
    health = as_dict(state.snapshot_data.get("health"))
    title = "ctxpress"
    subtitle = "demo" if state.demo else state.base_url or "live"
    status = proxy.get("status") or health.get("status") or "unknown"
    line = Text()
    line.append(f"{title} ", style="bold cyan")
    line.append(f"{subtitle} ", style="dim")
    line.append(f"mode={mode} ")
    line.append("screen=", style="dim")
    line.append(state.screen, style="bold")
    line.append(" proxy=", style="dim")
    line.append_text(badge(status))
    if state.filter_text:
        line.append(f" filter={state.filter_text!r}", style="yellow")
    return Panel(line, box=box.SIMPLE, padding=(0, 1))


def _footer(state: TuiState) -> Panel:
    text_line = Text()
    if state.status:
        text_line.append(state.status, style="green")
        text_line.append("  ")
    if state.last_error:
        text_line.append(state.last_error, style="yellow")
        text_line.append("  ")
    text_line.append("1 overview  2 inspector  3 hitl  / filter  v view  c config  ? help  q quit")
    return Panel(text_line, box=box.SIMPLE, padding=(0, 1))


def _body(state: TuiState, mode: LayoutMode, width: int) -> RenderableType:
    if mode == "narrow":
        if state.screen == "inspector":
            return _inspector_panel(state)
        if state.screen == "hitl":
            return _hitl_panel(state)
        return _overview_panel(state, compact=True)

    if mode == "compact":
        if state.screen == "overview":
            return Group(_overview_panel(state, compact=True), _requests_panel(state, limit=6))
        if state.screen == "inspector":
            return Group(_requests_panel(state, limit=5), _inspector_panel(state))
        return Group(_requests_panel(state, limit=5), _hitl_panel(state))

    if state.screen == "inspector":
        return Columns([_requests_panel(state, limit=10), _inspector_panel(state)], equal=False)
    if state.screen == "hitl":
        return Columns([_requests_panel(state, limit=10), _hitl_panel(state)], equal=False)
    return Group(
        Columns(
            [
                _context_cache_panel(state),
                _traffic_panel(state),
                _compression_panel(state),
                _assembly_panel(state),
                _health_panel(state),
            ],
            equal=True,
        ),
        Columns([_requests_panel(state, limit=12), _signals_panel(state)], equal=False),
    )


def _overview_panel(state: TuiState, *, compact: bool = False) -> Panel:
    group = Group(
        _context_cache_panel(state),
        _traffic_panel(state),
        _compression_panel(state),
        _assembly_panel(state),
        _health_panel(state),
        _signals_panel(state),
    )
    return Panel(group, title="overview", border_style="cyan" if not compact else "blue")


def _context_cache_panel(state: TuiState) -> Panel:
    data = as_dict(state.snapshot_data.get("context_cache"))
    window = as_dict(data.get("window"))
    cache = as_dict(data.get("cache"))
    mix = as_dict(data.get("mix"))
    outside = as_dict(data.get("outside"))
    lines = [
        Text.assemble(
            "window ", tokens(window.get("used_tokens")), "/", tokens(window.get("context_window"))
        ),
        meter(window.get("usage_ratio"), 16),
        Text.assemble("growth ", tokens(window.get("growth_tokens_per_minute")), "/min"),
        Text.assemble(
            "cache read ", pct(cache.get("read_ratio")), " risk ", badge(cache.get("risk"))
        ),
        Text.assemble(
            "mix p/r/a/m/man ",
            tokens(mix.get("protected")),
            "/",
            tokens(mix.get("recent")),
            "/",
            tokens(mix.get("active_topic")),
            "/",
            tokens(mix.get("memory")),
            "/",
            tokens(mix.get("manifest")),
        ),
        Text.assemble(
            "outside omitted ",
            tokens(outside.get("omitted_recoverable_tokens")),
            " staged ",
            str(integer(outside.get("staged_plan_count"))),
        ),
    ]
    return Panel(Group(*lines), title="context/cache", border_style="green")


def _traffic_panel(state: TuiState) -> Panel:
    counters = as_dict(as_dict(state.snapshot_data.get("overview")).get("counters"))
    lines = [
        Text(f"active sessions {integer(counters.get('active_sessions'))}"),
        Text(f"requests/min {number(counters.get('requests_per_minute')):.1f}"),
        Text(f"pending HITL {integer(counters.get('pending_hitl'))}"),
        Text(f"errors 5m {integer(counters.get('errors_5m'))}"),
    ]
    return Panel(Group(*lines), title="traffic", border_style="magenta")


def _compression_panel(state: TuiState) -> Panel:
    workers = as_dict(as_dict(state.snapshot_data.get("overview")).get("summary_workers"))
    lines = [
        Text.assemble("enabled ", badge(workers.get("enabled"))),
        Text(f"queued {integer(workers.get('queued'))} running {integer(workers.get('running'))}"),
        Text.assemble("budget ", badge(workers.get("budget_state"))),
        Text.assemble("summary states ", ", ".join(_summary_codes(state) or ["none"])),
    ]
    return Panel(Group(*lines), title="compression", border_style="yellow")


def _assembly_panel(state: TuiState) -> Panel:
    request_id = state.selected_request_id() or "none"
    rows = state.visible_requests()
    selected = _selected_request_row(state, rows)
    hitl = as_dict(state.snapshot_data.get("hitl_review"))
    preview = as_dict(as_dict(state.snapshot_data.get("action_preview")).get("preview"))
    rewrite = as_dict(state.snapshot_data.get("inspector")).get("rewrite_view")
    rewrite_state = as_dict(rewrite).get("rewrite_state")
    lines = [
        Text(f"request {clip(request_id, 34)}"),
        Text.assemble("plan ", badge(selected.get("plan_state"))),
        Text.assemble("hitl plan ", text(hitl.get("plan_id"), "none")),
        Text.assemble("rewrite ", badge(rewrite_state)),
        Text.assemble(
            "preview ",
            badge(preview.get("status")),
            " saved ",
            tokens(preview.get("estimated_tokens_saved")),
        ),
    ]
    return Panel(Group(*lines), title="assembly", border_style="blue")


def _health_panel(state: TuiState) -> Panel:
    health = as_dict(state.snapshot_data.get("health"))
    overview = as_dict(state.snapshot_data.get("overview"))
    proxy = as_dict(overview.get("proxy"))
    lines = [
        Text.assemble("health ", badge(health.get("status"))),
        Text(f"version {health.get('version', 'unknown')}"),
        Text(f"listen {proxy.get('listen') or health.get('proxy_listening', 'unknown')}"),
        Text(f"upstream {clip(proxy.get('upstream') or health.get('upstream_default'), 42)}"),
        Text.assemble("store ", badge(health.get("store_path") or "memory")),
    ]
    return Panel(Group(*lines), title="health", border_style="white")


def _requests_panel(state: TuiState, *, limit: int) -> Panel:
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("", width=1, no_wrap=True)
    table.add_column("request", overflow="fold")
    table.add_column("state", no_wrap=True)
    table.add_column("model", no_wrap=True)
    table.add_column("tokens", justify="right", no_wrap=True)
    table.add_column("cache", justify="right", no_wrap=True)
    rows = state.visible_requests()
    start, end, selected = _window_for_selection(len(rows), state.selected_request_index, limit)
    for idx, row in enumerate(rows[start:end], start=start):
        marker = ">" if idx == selected else " "
        style = "bold cyan" if idx == selected else ""
        table.add_row(
            marker,
            clip(row.get("summary") or row.get("request_id"), 42),
            str(row.get("state", "")),
            clip(row.get("model"), 18),
            tokens(row.get("tokens")),
            pct(row.get("cache_read_ratio")),
            style=style,
        )
    if not rows:
        table.add_row("", "no requests", "", "", "", "")
    return Panel(
        table, title=f"requests {_position_hint(start, end, len(rows))}", border_style="cyan"
    )


def _signals_panel(state: TuiState) -> Panel:
    codes = collect_state_codes(state.snapshot_data)
    if not codes:
        codes = ["none"]
    errors = as_list(state.snapshot_data.get("errors"))
    lines: list[RenderableType] = [Text.assemble("states ", ", ".join(codes))]
    for item in errors[:3]:
        err = as_dict(item)
        lines.append(Text.assemble(badge(err.get("code")), " ", clip(err.get("message"), 80)))
    return Panel(Group(*lines), title="signals", border_style="red")


def _inspector_panel(state: TuiState) -> Panel:
    inspector = as_dict(state.snapshot_data.get("inspector"))
    view = state.inspector_view
    tabs = Text.assemble(
        "views ",
        _tab("wire", view),
        " ",
        _tab("blocks", view),
        " ",
        _tab("rewrite", view),
        " ",
        _tab("raw", view),
    )
    if view == "blocks":
        body = _inspector_blocks(inspector)
    elif view == "rewrite":
        body = _inspector_rewrite(inspector)
    elif view == "raw":
        body = _inspector_raw(inspector)
    else:
        body = _inspector_wire(inspector)
    meta = Text.assemble(
        "request ",
        clip(inspector.get("request_id"), 24),
        " raw ",
        badge(inspector.get("raw_state")),
        " format ",
        text(inspector.get("provider_format"), "unknown"),
    )
    return Panel(Group(tabs, meta, body), title="turn inspector", border_style="blue")


def _inspector_wire(inspector: dict[str, Any]) -> RenderableType:
    wire = as_dict(inspector.get("wire_view"))
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("kind")
    table.add_column("id")
    table.add_column("tokens", justify="right")
    table.add_column("preview")
    system = as_dict(wire.get("system"))
    for block in as_list(system.get("blocks"))[:3]:
        row = as_dict(block)
        table.add_row(
            "system",
            str(row.get("index", "")),
            tokens(row.get("tokens")),
            clip(row.get("preview"), 60),
        )
    for tool in as_list(wire.get("tools"))[:5]:
        row = as_dict(tool)
        table.add_row(
            "tool", str(row.get("name", "")), tokens(row.get("tokens")), str(row.get("raw_ref"))
        )
    for msg in as_list(wire.get("messages"))[:8]:
        row = as_dict(msg)
        table.add_row(
            str(row.get("role", "msg")),
            str(row.get("index", "")),
            tokens(row.get("tokens")),
            clip(row.get("preview"), 60),
        )
    if not table.rows:
        table.add_row("raw", "none", "0", "raw_request_unavailable")
    return table


def _inspector_blocks(inspector: dict[str, Any]) -> RenderableType:
    overlay = as_dict(inspector.get("block_overlay"))
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("block")
    table.add_column("depth")
    table.add_column("summary")
    table.add_column("cache")
    for block in as_list(overlay.get("blocks"))[:10]:
        row = as_dict(block)
        table.add_row(
            clip(row.get("block_id"), 28),
            str(row.get("selected_depth", "")),
            str(row.get("summary_status", "")),
            str(row.get("cache_risk", "")),
        )
    if not table.rows:
        table.add_row(str(overlay.get("state", "unavailable")), "", "", "")
    return table


def _inspector_rewrite(inspector: dict[str, Any]) -> RenderableType:
    rewrite = as_dict(inspector.get("rewrite_view"))
    changed = as_list(rewrite.get("changed_blocks"))
    lines = [
        Text.assemble("state ", badge(rewrite.get("rewrite_state"))),
        Text(f"plan {rewrite.get('applied_plan_id') or 'none'}"),
        Text.assemble(
            "original ",
            tokens(rewrite.get("original_tokens")),
            " rewritten ",
            tokens(rewrite.get("rewritten_tokens")),
        ),
        Text(f"fallback {rewrite.get('fallback_reason') or 'none'}"),
        Text(f"changed {', '.join(str(x) for x in changed[:8]) or 'none'}"),
    ]
    return Group(*lines)


def _inspector_raw(inspector: dict[str, Any]) -> RenderableType:
    raw = inspector.get("raw_request")
    raw_state = inspector.get("raw_state")
    if raw is None and raw_state == "redacted":
        return Text("redacted", style="yellow")
    if raw is None and inspector.get("raw_request_error"):
        error = as_dict(inspector.get("raw_request_error"))
        return Text(f"store_unavailable {error.get('error') or error.get('code')}", style="yellow")
    if raw is None:
        return Text(str(raw_state or "raw_request_unavailable"), style="yellow")
    return Text(clip(json.dumps(raw, sort_keys=True), 1200))


def _hitl_panel(state: TuiState) -> Panel:
    review = as_dict(state.snapshot_data.get("hitl_review"))
    if not review:
        return Panel(Text("No HITL review selected."), title="hitl review", border_style="yellow")
    budget = as_dict(review.get("budget"))
    cache = as_dict(review.get("cache"))
    header = Text.assemble(
        "plan ",
        text(review.get("plan_id"), "none"),
        " payload ",
        tokens(budget.get("payload_tokens")),
        "/",
        tokens(budget.get("context_window")),
        " saved ",
        tokens(budget.get("saved_tokens")),
        " cache ",
        badge(cache.get("risk")),
    )
    return Panel(
        Group(
            header,
            _hitl_blocks_table(state),
            _block_detail_panel(state),
            _action_preview_panel(state),
            Text("actions: Enter release  u use-auto  x fallback-transparent  J/K block"),
        ),
        title="hitl review",
        border_style="magenta",
    )


def _hitl_blocks_table(state: TuiState) -> Table:
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("", width=1)
    table.add_column("block")
    table.add_column("depth")
    table.add_column("tokens", justify="right")
    table.add_column("status")
    table.add_column("cache")
    blocks = state.hitl_blocks()
    start, end, selected = _window_for_selection(len(blocks), state.selected_block_index, 8)
    for idx, row in enumerate(blocks[start:end], start=start):
        style = "bold cyan" if idx == selected else ""
        table.add_row(
            ">" if idx == selected else " ",
            clip(row.get("title") or row.get("block_id"), 36),
            str(row.get("depth", "")),
            tokens(row.get("tokens")),
            str(row.get("status", "")),
            str(row.get("cache_risk", "")),
            style=style,
        )
    if not blocks:
        table.add_row("", "no pending blocks", "", "", "", "")
    table.caption = _position_hint(start, end, len(blocks))
    return table


def _block_detail_panel(state: TuiState) -> Panel:
    detail = as_dict(state.snapshot_data.get("block_detail"))
    costs = as_dict(detail.get("token_cost_by_depth"))
    lines = [
        Text(f"block {detail.get('block_id') or state.selected_block_id() or 'none'}"),
        Text.assemble(
            "summary ",
            badge(detail.get("summary_status")),
            " cache ",
            badge(detail.get("cache_risk")),
        ),
        Text.assemble("protected ", badge(detail.get("protected"))),
        Text("costs " + " ".join(f"{key}:{tokens(value)}" for key, value in sorted(costs.items()))),
        Text(f"refs {', '.join(str(x) for x in as_list(detail.get('source_refs'))[:3]) or 'none'}"),
        Text(clip(detail.get("rationale"), 120)),
    ]
    return Panel(Group(*lines), title="block detail", border_style="green")


def _action_preview_panel(state: TuiState) -> Panel:
    preview_root = as_dict(state.snapshot_data.get("action_preview"))
    preview = as_dict(preview_root.get("preview"))
    lines = [
        Text.assemble(
            "status ", badge(preview.get("status")), " code ", badge(preview.get("code"))
        ),
        Text.assemble(
            "depth ",
            text(preview.get("requested_depth"), "none"),
            " -> ",
            text(preview.get("effective_depth"), "none"),
        ),
        Text.assemble(
            "tokens ",
            tokens(preview.get("tokens_before")),
            " -> ",
            tokens(preview.get("tokens_after")),
            " saved ",
            tokens(preview.get("estimated_tokens_saved")),
        ),
        Text("warnings " + (", ".join(str(x) for x in as_list(preview.get("warnings"))) or "none")),
    ]
    return Panel(Group(*lines), title="action preview", border_style="yellow")


def _overlay(state: TuiState) -> Panel | None:
    if state.confirm is not None:
        return Panel(
            Text.assemble(
                state.confirm.title,
                "\n",
                state.confirm.message,
                "\nAction: ",
                badge(state.confirm.action),
            ),
            title="confirm",
            border_style="red",
        )
    if state.overlay == "help":
        return Panel(
            Text(
                "Keys: j/k requests, J/K blocks, tab screen, w/b/r/a inspector views, "
                "Enter release, u use-auto, x fallback-transparent, / filter, v view, c config."
            ),
            title="help",
            border_style="cyan",
        )
    if state.overlay == "filter":
        return Panel(Text(f"filter: {state.filter_text}"), title="filter", border_style="yellow")
    if state.overlay == "view":
        return Panel(
            Text(
                "Screens: overview, inspector, hitl. Inspector views: wire, blocks, rewrite, raw."
            ),
            title="view menu",
            border_style="blue",
        )
    if state.overlay == "config":
        return Panel(
            Text(f"mode={'demo' if state.demo else 'live'} base_url={state.base_url or 'n/a'}"),
            title="config",
            border_style="green",
        )
    return None


def _tab(name: str, active: str) -> Text:
    style = "bold reverse" if name == active else "dim"
    return Text(name, style=style)


def _selected_request_row(state: TuiState, rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {}
    return rows[min(state.selected_request_index, len(rows) - 1)]


def _summary_codes(state: TuiState) -> list[str]:
    return [
        code for code in collect_state_codes(state.snapshot_data) if code.startswith("summary_")
    ]


def _window_for_selection(count: int, selected_index: int, limit: int) -> tuple[int, int, int]:
    if count <= 0 or limit <= 0:
        return 0, 0, -1
    selected = max(0, min(selected_index, count - 1))
    visible_count = min(limit, count)
    start = selected - visible_count // 2
    start = max(0, min(start, count - visible_count))
    end = start + visible_count
    return start, end, selected


def _position_hint(start: int, end: int, count: int) -> str:
    if count <= 0:
        return "0/0"
    arrows = ""
    if start > 0:
        arrows += "^"
    if end < count:
        arrows += "v"
    suffix = f" {arrows}" if arrows else ""
    return f"{start + 1}-{end}/{count}{suffix}"
