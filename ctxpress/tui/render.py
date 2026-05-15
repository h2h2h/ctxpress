"""Pure Rich rendering for the ctxpress TUI."""

from __future__ import annotations

import json
from typing import Any

from rich import box
from rich.console import Group, RenderableType
from rich.layout import Layout
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ctxpress.tui.dto import as_dict, as_list, collect_state_codes, integer, number, text
from ctxpress.tui.layout import LayoutMode, layout_mode
from ctxpress.tui.state import TuiState
from ctxpress.tui.theme import APP_STYLE, THEME
from ctxpress.tui.widgets import badge, clip, meter, pct, tokens


def render_app(state: TuiState, *, width: int, height: int) -> RenderableType:
    mode = layout_mode(width, height)
    if mode == "too_small":
        return _too_small(width, height)

    body: RenderableType = _body(state, mode, width, height - 2)
    overlay = _overlay(state)
    if overlay is not None:
        body = _with_overlay(body, overlay)

    root = Layout(name="root")
    root.split_column(
        Layout(_header(state, mode), name="header", size=1),
        Layout(body, name="body", ratio=1, minimum_size=1),
        Layout(_footer(state), name="footer", size=1),
    )
    return root


def _too_small(width: int, height: int) -> Panel:
    return Panel(
        Text(
            f"Terminal size too small: {width}x{height}. ctxpress TUI needs at least 60x16.",
            style=f"bold {THEME.warning_fg}",
        ),
        title="ctxpress",
        border_style=THEME.warning_fg,
        style=APP_STYLE,
    )


def _header(state: TuiState, mode: LayoutMode) -> Text:
    overview = as_dict(state.snapshot_data.get("overview"))
    proxy = as_dict(overview.get("proxy"))
    health = as_dict(state.snapshot_data.get("health"))
    title = "ctxpress"
    subtitle = "demo" if state.demo else state.base_url or "live"
    status = proxy.get("status") or health.get("status") or "unknown"
    line = Text()
    line.append(f"{title} ", style=f"bold {THEME.title}")
    line.append(f"{subtitle} ", style=THEME.graph_text)
    line.append(f"mode={mode} ", style=THEME.main_fg)
    line.append("screen=", style=THEME.graph_text)
    line.append(state.screen, style=f"bold {THEME.title}")
    line.append(" proxy=", style=THEME.graph_text)
    line.append_text(badge(status))
    if state.filter_text:
        line.append(f" filter={state.filter_text!r}", style=THEME.warning_fg)
    return line


def _footer(state: TuiState) -> Text:
    text_line = Text()
    if state.status:
        text_line.append(state.status, style=THEME.proc_misc)
        text_line.append("  ")
    if state.last_error:
        text_line.append(state.last_error, style=THEME.warning_fg)
        text_line.append("  ")
    text_line.append(
        "1 overview  2 inspector  3 hitl  / filter  v view  c config  ? help  q quit",
        style=THEME.graph_text,
    )
    return text_line


def _body(state: TuiState, mode: LayoutMode, width: int, height: int) -> RenderableType:
    if mode == "narrow":
        if state.screen == "inspector":
            return _inspector_panel(state)
        if state.screen == "hitl":
            return _hitl_panel(state)
        return _overview_panel(state, compact=True)

    if state.screen == "inspector":
        return _side_by_side(
            _requests_panel(state, limit=_request_limit(height), compact=True),
            _inspector_panel(state),
            left_ratio=1,
            right_ratio=2,
            left_min=34,
            right_min=52,
        )
    if state.screen == "hitl":
        return _side_by_side(
            _requests_panel(state, limit=_request_limit(height), compact=True),
            _hitl_panel(state),
            left_ratio=1,
            right_ratio=2,
            left_min=34,
            right_min=52,
        )
    return _desktop_overview(state, height)


def _desktop_overview(state: TuiState, height: int) -> RenderableType:
    top_height = _overview_top_height(height)
    layout = Layout(name="overview")
    layout.split_column(
        Layout(name="metrics", size=top_height, minimum_size=6),
        Layout(name="lower", ratio=1, minimum_size=6),
    )

    layout["metrics"].split_row(
        Layout(_context_cache_panel(state), name="context", ratio=2, minimum_size=24),
        Layout(_traffic_panel(state), name="traffic", ratio=1, minimum_size=18),
        Layout(_compression_panel(state), name="compression", ratio=1, minimum_size=18),
        Layout(_assembly_panel(state), name="assembly", ratio=1, minimum_size=18),
        Layout(_health_panel(state), name="health", ratio=1, minimum_size=18),
    )
    layout["lower"].split_row(
        Layout(
            _requests_panel(state, limit=_request_limit(height - top_height)),
            name="requests",
            ratio=3,
            minimum_size=42,
        ),
        Layout(_signals_panel(state), name="signals", ratio=2, minimum_size=32),
    )
    return layout


def _with_overlay(body: RenderableType, overlay: RenderableType) -> Layout:
    layout = Layout(name="body-with-overlay")
    layout.split_column(
        Layout(body, name="main", ratio=1, minimum_size=1),
        Layout(overlay, name="overlay", size=5),
    )
    return layout


def _side_by_side(
    left: RenderableType,
    right: RenderableType,
    *,
    left_ratio: int,
    right_ratio: int,
    left_min: int,
    right_min: int,
) -> Layout:
    layout = Layout(name="split")
    layout.split_row(
        Layout(left, name="left", ratio=left_ratio, minimum_size=left_min),
        Layout(right, name="right", ratio=right_ratio, minimum_size=right_min),
    )
    return layout


def _overview_top_height(height: int) -> int:
    if height <= 16:
        return max(6, height // 2)
    return min(10, max(8, height // 3))


def _request_limit(height: int) -> int:
    return max(3, min(12, height - 5))


def _overview_panel(state: TuiState, *, compact: bool = False) -> Panel:
    group = Group(
        _context_cache_panel(state),
        _traffic_panel(state),
        _compression_panel(state),
        _assembly_panel(state),
        _health_panel(state),
        _signals_panel(state),
    )
    return _panel(
        group,
        title="overview",
        border_style=THEME.assembly_box if compact else THEME.title,
    )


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
            "mix P ",
            tokens(mix.get("protected")),
            " R ",
            tokens(mix.get("recent")),
            " A ",
            tokens(mix.get("active_topic")),
        ),
        Text.assemble(
            "mix M ",
            tokens(mix.get("memory")),
            " Man ",
            tokens(mix.get("manifest")),
        ),
        Text.assemble(
            "outside omitted ",
            tokens(outside.get("omitted_recoverable_tokens")),
            " staged ",
            str(integer(outside.get("staged_plan_count"))),
        ),
    ]
    return _panel(Group(*lines), title="context/cache", border_style=THEME.context_box)


def _traffic_panel(state: TuiState) -> Panel:
    counters = as_dict(as_dict(state.snapshot_data.get("overview")).get("counters"))
    lines = [
        Text(f"active sessions {integer(counters.get('active_sessions'))}"),
        Text(f"requests/min {number(counters.get('requests_per_minute')):.1f}"),
        Text(f"pending HITL {integer(counters.get('pending_hitl'))}"),
        Text(f"errors 5m {integer(counters.get('errors_5m'))}"),
    ]
    return _panel(Group(*lines), title="traffic", border_style=THEME.traffic_box)


def _compression_panel(state: TuiState) -> Panel:
    workers = as_dict(as_dict(state.snapshot_data.get("overview")).get("summary_workers"))
    lines = [
        Text.assemble("enabled ", badge(workers.get("enabled"))),
        Text(f"queued {integer(workers.get('queued'))} running {integer(workers.get('running'))}"),
        Text.assemble("budget ", badge(workers.get("budget_state"))),
        Text.assemble("summary ", clip(", ".join(_summary_codes(state) or ["none"]), 20)),
    ]
    return _panel(Group(*lines), title="compression", border_style=THEME.compression_box)


def _assembly_panel(state: TuiState) -> Panel:
    request_id = state.selected_request_id() or "none"
    rows = state.visible_requests()
    selected = _selected_request_row(state, rows)
    hitl = as_dict(state.snapshot_data.get("hitl_review"))
    preview = as_dict(as_dict(state.snapshot_data.get("action_preview")).get("preview"))
    rewrite = as_dict(state.snapshot_data.get("inspector")).get("rewrite_view")
    rewrite_state = as_dict(rewrite).get("rewrite_state")
    lines = [
        Text(f"request {clip(request_id, 24)}"),
        Text.assemble("plan ", badge(selected.get("plan_state"))),
        Text.assemble("hitl ", text(clip(hitl.get("plan_id") or "none", 16), "none")),
        Text.assemble("rewrite ", badge(rewrite_state)),
        Text.assemble(
            "preview ",
            badge(preview.get("status")),
            " saved ",
            tokens(preview.get("estimated_tokens_saved")),
        ),
    ]
    return _panel(Group(*lines), title="assembly", border_style=THEME.assembly_box)


def _health_panel(state: TuiState) -> Panel:
    health = as_dict(state.snapshot_data.get("health"))
    overview = as_dict(state.snapshot_data.get("overview"))
    proxy = as_dict(overview.get("proxy"))
    lines = [
        Text.assemble("health ", badge(health.get("status"))),
        Text(f"version {health.get('version', 'unknown')}"),
        Text(f"listen {proxy.get('listen') or health.get('proxy_listening', 'unknown')}"),
        Text(f"upstream {clip(proxy.get('upstream') or health.get('upstream_default'), 18)}"),
        Text.assemble("store ", badge(health.get("store_path") or "memory")),
    ]
    return _panel(Group(*lines), title="health", border_style=THEME.health_box)


def _requests_panel(state: TuiState, *, limit: int, compact: bool = False) -> Panel:
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("", width=1, no_wrap=True)
    table.add_column("request", ratio=3, min_width=18, overflow="ellipsis", no_wrap=True)
    table.add_column("state", width=13, no_wrap=True)
    if not compact:
        table.add_column("model", width=16, no_wrap=True)
        table.add_column("tokens", width=7, justify="right", no_wrap=True)
        table.add_column("cache", width=6, justify="right", no_wrap=True)
    rows = state.visible_requests()
    start, end, selected = _window_for_selection(len(rows), state.selected_request_index, limit)
    for idx, row in enumerate(rows[start:end], start=start):
        marker = ">" if idx == selected else " "
        style = f"bold {THEME.selected_fg} on {THEME.selected_bg}" if idx == selected else ""
        cells = [
            marker,
            clip(row.get("summary") or row.get("request_id"), 42),
            str(row.get("state", "")),
        ]
        if not compact:
            cells.extend(
                [
                    clip(row.get("model"), 18),
                    tokens(row.get("tokens")),
                    pct(row.get("cache_read_ratio")),
                ]
            )
        table.add_row(*cells, style=style)
    if not rows:
        table.add_row(
            *(["", "no requests", ""] if compact else ["", "no requests", "", "", "", ""])
        )
    return _panel(
        table,
        title=f"requests {_position_hint(start, end, len(rows))}",
        border_style=THEME.title,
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
    return _panel(Group(*lines), title="signals", border_style=THEME.signals_box)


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
    return _panel(Group(tabs, meta, body), title="turn inspector", border_style=THEME.assembly_box)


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
        return Text("redacted", style=THEME.warning_fg)
    if raw is None and inspector.get("raw_request_error"):
        error = as_dict(inspector.get("raw_request_error"))
        return Text(
            f"store_unavailable {error.get('error') or error.get('code')}",
            style=THEME.warning_fg,
        )
    if raw is None:
        return Text(str(raw_state or "raw_request_unavailable"), style=THEME.warning_fg)
    return Text(clip(json.dumps(raw, sort_keys=True), 1200))


def _hitl_panel(state: TuiState) -> Panel:
    review = as_dict(state.snapshot_data.get("hitl_review"))
    if not review:
        return _panel(
            Text("No HITL review selected.", style=THEME.warning_fg),
            title="hitl review",
            border_style=THEME.warning_fg,
        )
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
    return _panel(
        Group(
            header,
            _hitl_blocks_table(state),
            _block_detail_panel(state),
            _action_preview_panel(state),
            Text(
                "actions: Enter release  u use-auto  x fallback-transparent  J/K block",
                style=THEME.graph_text,
            ),
        ),
        title="hitl review",
        border_style=THEME.traffic_box,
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
        style = f"bold {THEME.selected_fg} on {THEME.selected_bg}" if idx == selected else ""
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
    return _panel(Group(*lines), title="block detail", border_style=THEME.context_box)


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
    return _panel(Group(*lines), title="action preview", border_style=THEME.compression_box)


def _overlay(state: TuiState) -> Panel | None:
    if state.confirm is not None:
        return _panel(
            Text.assemble(
                state.confirm.title,
                "\n",
                state.confirm.message,
                "\nAction: ",
                badge(state.confirm.action),
            ),
            title="confirm",
            border_style=THEME.signals_box,
        )
    if state.overlay == "help":
        return _panel(
            Text(
                "Keys: j/k requests, J/K blocks, tab screen, w/b/r/a inspector views, "
                "Enter release, u use-auto, x fallback-transparent, / filter, v view, c config."
            ),
            title="help",
            border_style=THEME.title,
        )
    if state.overlay == "filter":
        return _panel(
            Text(f"filter: {state.filter_text}"),
            title="filter",
            border_style=THEME.warning_fg,
        )
    if state.overlay == "view":
        return _panel(
            Text(
                "Screens: overview, inspector, hitl. Inspector views: wire, blocks, rewrite, raw."
            ),
            title="view menu",
            border_style=THEME.assembly_box,
        )
    if state.overlay == "config":
        return _panel(
            Text(f"mode={'demo' if state.demo else 'live'} base_url={state.base_url or 'n/a'}"),
            title="config",
            border_style=THEME.context_box,
        )
    return None


def _tab(name: str, active: str) -> Text:
    style = (
        f"bold {THEME.selected_fg} on {THEME.selected_bg}" if name == active else THEME.graph_text
    )
    return Text(name, style=style)


def _panel(renderable: RenderableType, *, title: str, border_style: str) -> Panel:
    return Panel(
        renderable,
        box=box.ROUNDED,
        title=title,
        title_align="left",
        border_style=border_style,
        style=APP_STYLE,
        padding=(0, 1),
    )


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
