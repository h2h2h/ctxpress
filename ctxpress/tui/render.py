"""Pure Rich rendering for the ctxpress TUI."""

from __future__ import annotations

import json
import textwrap
from datetime import datetime
from typing import Any

from rich import box
from rich.console import Group, RenderableType
from rich.layout import Layout
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ctxpress.tui.dto import as_dict, as_list, collect_state_codes, integer, number, text
from ctxpress.tui.layout import LayoutMode, clamp_index, layout_mode
from ctxpress.tui.state import HITL_BLOCK_PAGE_SIZE, PIPELINE_TREE_PAGE_SIZE, TuiState
from ctxpress.tui.theme import APP_STYLE, THEME
from ctxpress.tui.widgets import badge, clip, meter, pct, tokens

_BLOCK_MAP_WIDTH = 22
_BLOCK_MAP_ROWS = 6
_BLOCK_MAP_COLOR_DEFS = (
    ("system", "system", "#60a5fa"),
    ("tools", "tools", "#c084fc"),
    ("user", "user/msg", "#34d399"),
    ("assistant", "assistant", "#38bdf8"),
    ("result", "result", "#f59e0b"),
    ("file", "file/code", "#22d3ee"),
    ("other", "other", "#a3a3a3"),
    ("selected", "selected", "#ffffff"),
)
_BLOCK_MAP_GUTTER = "      "


def render_app(state: TuiState, *, width: int, height: int) -> RenderableType:
    mode = layout_mode(width, height)
    if mode == "too_small":
        return _too_small(width, height)

    body: RenderableType = _body(state, mode, width, height - 2)
    overlay = _overlay(state)
    if overlay is not None:
        body = _with_overlay(body, overlay, size=_overlay_size(state))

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
    hold_status = str(as_dict(state.snapshot_data.get("hold_next")).get("status") or "")
    if hold_status:
        style = THEME.warning_fg if hold_status == "armed" else THEME.graph_text
        text_line.append(f"h hold:{hold_status}  ", style=style)
    if state.screen == "hitl" and state.has_usable_context_ide():
        focus = state.active_hitl_focus()
        if focus == "events":
            shortcuts = (
                "1 overview  2 inspector  3 hitl  / filter  h hold  "
                "j/k event  l/e load  z/n collection  P compile  Enter release  ? help  q quit"
            )
        else:
            shortcuts = (
                "1 overview  2 inspector  3 hitl  / filter  h hold  "
                "z/n collection  j/k card  e detail  s summary  f full  o remove  "
                "P compile  Enter release  ? help  q quit"
            )
    elif state.screen == "hitl" and state.has_read_only_auto_assembly():
        shortcuts = (
            "1 overview  2 inspector  3 hitl  / filter  h hold  "
            "j/k section-card  Enter detail  p payload  l logs  ? help  q quit"
        )
    elif state.screen == "inspector" and state.inspector_view == "payload":
        shortcuts = (
            "w wire  b blocks  r rewrite  f forwarded  o original  d diff view  "
            "p pipeline  Enter full raw  ? help  q quit"
        )
    elif state.screen == "inspector" and state.inspector_view == "payload_diff":
        shortcuts = (
            "w wire  f payload  d diff  j/k row  e expand  Enter expand  p pipeline  ? help  q quit"
        )
    elif state.screen == "inspector" and state.inspector_view == "pipeline":
        shortcuts = (
            "w wire  b blocks  f payload  d diff  j/k node  n/N page  "
            "e/Enter expand  ? help  q quit"
        )
    elif state.screen == "inspector":
        shortcuts = (
            "1 overview  3 hitl  w wire  b blocks  r rewrite  f payload  d diff  "
            "p pipeline  ? help  q quit"
        )
    else:
        shortcuts = (
            "1 overview  2 inspector  3 hitl  / filter  h hold  d diff  E summary  "
            "S stage  A apply  ? help  q quit"
        )
    text_line.append(shortcuts, style=THEME.graph_text)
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
            _requests_panel(
                state,
                limit=_request_limit(height),
                compact=True,
                show_turns=False,
            ),
            _hitl_panel(state, available_height=height),
            left_ratio=2,
            right_ratio=7,
            left_min=32,
            right_min=90,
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
            ratio=4,
            minimum_size=56,
        ),
        Layout(_signals_panel(state), name="signals", ratio=1, minimum_size=24),
    )
    return layout


def _with_overlay(body: RenderableType, overlay: RenderableType, *, size: int = 5) -> Layout:
    layout = Layout(name="body-with-overlay")
    layout.split_column(
        Layout(body, name="main", ratio=1, minimum_size=1),
        Layout(overlay, name="overlay", size=size),
    )
    return layout


def _overlay_size(state: TuiState) -> int:
    if state.overlay == "inspector_detail":
        detail = state.inspector_detail_overlay
        if detail is not None and detail.kind == "raw":
            return 18
        return 14
    if state.overlay == "hitl_diff":
        return 18
    if state.overlay == "context_card_detail":
        return 18
    if state.overlay == "auto_assembly_detail":
        return 20
    return 5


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
    return max(4, min(18, height - 4))


def _label(value: str) -> Text:
    return Text(f"{value} ", style=THEME.graph_text)


def _muted(value: object) -> Text:
    return Text(str(value), style=THEME.graph_text)


def _value(value: object, style: str | None = None) -> Text:
    return Text(str(value), style=style or THEME.title)


def _rule(width: int) -> Text:
    return Text("─" * width, style=THEME.div_line)


def _chip(label: str, color: str) -> Text:
    return Text(f"{label} ", style=f"bold {color}")


def _status_line(label: str, value: str, color: str) -> Text:
    return Text.assemble(
        Text("● ", style=color),
        _label(label),
        _value(value, color),
    )


def _state_color(value: object) -> str:
    label = "" if value is None else str(value)
    if any(word in label for word in ("error", "rejected", "protected", "upstream_error")):
        return THEME.hi_fg
    if any(word in label for word in ("unknown", "missing", "stale", "fallback", "unavailable")):
        return THEME.warning_fg
    if label in {"ok", "running", "ready", "available", "completed", "rewritten", "draft"}:
        return THEME.proc_misc
    return THEME.main_fg


def _summary_chips(state: TuiState) -> list[Text]:
    codes = _summary_codes(state)
    if not codes:
        return [_value("none", THEME.graph_text)]
    chips: list[Text] = []
    for index, code in enumerate(codes[:3]):
        if index:
            chips.append(_muted(" "))
        label = code.removeprefix("summary_")
        chips.append(_value(label, _state_color(code)))
    return chips


def _stack_bar(parts: list[tuple[object, str]], width: int) -> Text:
    values: list[tuple[int, str]] = []
    for raw, style in parts:
        try:
            value = max(0, int(raw))
        except (TypeError, ValueError):
            value = 0
        values.append((value, style))
    total = sum(value for value, _ in values)
    text = Text("[", style=THEME.graph_text)
    if total <= 0:
        text.append("■" * width, style=THEME.meter_bg)
    else:
        used = 0
        for index, (value, style) in enumerate(values):
            if index == len(values) - 1:
                cells = width - used
            else:
                cells = int(round((value / total) * width))
                cells = min(cells, width - used)
            if cells > 0:
                text.append("■" * cells, style=style)
                used += cells
        if used < width:
            text.append("■" * (width - used), style=THEME.meter_bg)
    text.append("]", style=THEME.graph_text)
    return text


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
    omitted = integer(outside.get("omitted_recoverable_tokens"))
    staged = integer(outside.get("staged_plan_count"))
    saved = integer(outside.get("saved_recipe_count"))
    semantic = integer(outside.get("semantic_artifact_count"))
    lines = [
        Text.assemble(
            _label("window"),
            _value(tokens(window.get("used_tokens"))),
            _muted("/"),
            _muted(tokens(window.get("context_window"))),
        ),
        Text.assemble(
            meter(window.get("usage_ratio"), 14),
            " ",
            _muted("growth "),
            _value(f"{tokens(window.get('growth_tokens_per_minute'))}/min", THEME.warning_fg),
        ),
        Text.assemble(
            _label("cache"),
            _value(pct(cache.get("read_ratio")), THEME.proc_misc),
            " ",
            badge(cache.get("risk")),
        ),
        _rule(24),
        Text.assemble(
            _chip("P", THEME.hi_fg),
            _value(tokens(mix.get("protected"))),
            " ",
            _chip("R", THEME.proc_misc),
            _value(tokens(mix.get("recent"))),
            " ",
            _chip("A", THEME.context_box),
            _value(tokens(mix.get("active_topic"))),
        ),
        Text.assemble(
            _chip("M", THEME.traffic_box),
            _value(tokens(mix.get("memory"))),
            " ",
            _chip("Man", THEME.compression_box),
            _value(tokens(mix.get("manifest"))),
        ),
        _stack_bar(
            [
                (mix.get("protected"), THEME.hi_fg),
                (mix.get("recent"), THEME.proc_misc),
                (mix.get("active_topic"), THEME.context_box),
                (mix.get("memory"), THEME.traffic_box),
                (mix.get("manifest"), THEME.compression_box),
            ],
            18,
        ),
        Text.assemble(
            _label("outside"),
            _value(f"omit {tokens(omitted)}", THEME.warning_fg if omitted else THEME.graph_text),
            _muted("  staged "),
            _value(str(staged), THEME.warning_fg if staged else THEME.graph_text),
            _muted("  saved "),
            _value(str(saved), THEME.proc_misc if saved else THEME.graph_text),
            _muted("  sem "),
            _value(str(semantic), THEME.proc_misc if semantic else THEME.graph_text),
        ),
    ]
    return _panel(Group(*lines), title="context/cache", border_style=THEME.context_box)


def _traffic_panel(state: TuiState) -> Panel:
    counters = as_dict(as_dict(state.snapshot_data.get("overview")).get("counters"))
    active = integer(counters.get("active_sessions"))
    rpm = number(counters.get("requests_per_minute"))
    pending = integer(counters.get("pending_hitl"))
    errors = integer(counters.get("errors_5m"))
    lines = [
        _status_line("sessions", str(active), THEME.proc_misc if active else THEME.graph_text),
        _status_line("req/min", f"{rpm:.1f}", THEME.proc_misc if rpm else THEME.graph_text),
        meter(min(rpm / 20.0, 1.0), 10),
        _rule(16),
        _status_line("HITL", str(pending), THEME.warning_fg if pending else THEME.proc_misc),
        _status_line("errors", str(errors), THEME.hi_fg if errors else THEME.proc_misc),
    ]
    return _panel(Group(*lines), title="traffic", border_style=THEME.traffic_box)


def _compression_panel(state: TuiState) -> Panel:
    workers = as_dict(as_dict(state.snapshot_data.get("overview")).get("summary_workers"))
    queued = integer(workers.get("queued"))
    running = integer(workers.get("running"))
    enabled = workers.get("enabled")
    lines = [
        _status_line(
            "workers",
            "on" if enabled else "off",
            THEME.proc_misc if enabled else THEME.inactive_fg,
        ),
        Text.assemble(
            _label("queue"),
            _value(str(queued), THEME.warning_fg if queued else THEME.graph_text),
            _muted("  run "),
            _value(str(running), THEME.proc_misc if running else THEME.graph_text),
        ),
        meter(min((queued + running) / 8.0, 1.0), 10),
        _status_line(
            "budget",
            str(workers.get("budget_state") or "unknown"),
            _state_color(workers.get("budget_state")),
        ),
        Text.assemble(_label("summary"), *_summary_chips(state)),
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
    preview_status = preview.get("status")
    saved = integer(preview.get("estimated_tokens_saved"))
    lines = [
        Text.assemble(_label("req"), _value(clip(request_id, 10))),
        _status_line(
            "plan",
            str(selected.get("plan_state") or "none"),
            _state_color(selected.get("plan_state")),
        ),
        Text.assemble(
            _label("hitl"),
            _value(
                clip(hitl.get("plan_id") or "none", 9),
                THEME.warning_fg if hitl else THEME.graph_text,
            ),
        ),
        _status_line("rw", clip(rewrite_state or "none", 9), _state_color(rewrite_state)),
        _rule(12),
        _status_line("prev", clip(preview_status or "none", 8), _state_color(preview_status)),
        Text.assemble(
            _label("saved"),
            _value(tokens(saved), THEME.proc_misc if saved else THEME.graph_text),
        ),
    ]
    return _panel(Group(*lines), title="assembly", border_style=THEME.assembly_box)


def _health_panel(state: TuiState) -> Panel:
    health = as_dict(state.snapshot_data.get("health"))
    overview = as_dict(state.snapshot_data.get("overview"))
    proxy = as_dict(overview.get("proxy"))
    status = health.get("status")
    store = health.get("store_path") or "memory"
    lines = [
        _status_line("status", str(status or "unknown"), _state_color(status)),
        Text.assemble(_label("version"), _value(str(health.get("version", "unknown")))),
        _rule(16),
        Text.assemble(
            _label("listen"),
            _value(clip(proxy.get("listen") or health.get("proxy_listening"), 16)),
        ),
        Text.assemble(
            _label("up"),
            _value(clip(proxy.get("upstream") or health.get("upstream_default"), 16)),
        ),
        Text.assemble(_label("store"), _value(clip(store, 10), _state_color(store))),
    ]
    return _panel(Group(*lines), title="health", border_style=THEME.health_box)


def _requests_panel(
    state: TuiState,
    *,
    limit: int,
    compact: bool = False,
    show_turns: bool = True,
) -> Panel:
    has_conversations = bool(
        as_list(as_dict(state.snapshot_data.get("requests")).get("conversations"))
    )
    rows = state.visible_requests()
    if has_conversations and show_turns:
        max_conversation_rows = max(4, min(8 if compact else 10, limit // 2))
        row_limit = min(max_conversation_rows, max(1, len(rows)))
        turn_gap = 2 if compact else 3
        turn_limit = max(5 if compact else 6, limit - row_limit - turn_gap)
    else:
        row_limit = limit
        turn_limit = 4
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("", width=1, no_wrap=True)
    table.add_column("conversation", ratio=3, min_width=18, overflow="ellipsis", no_wrap=True)
    if not compact:
        table.add_column("date", width=11, no_wrap=True)
    table.add_column("state", width=13, no_wrap=True)
    if not compact:
        table.add_column("turns", width=5, justify="right", no_wrap=True)
        table.add_column("model", width=16, no_wrap=True)
        table.add_column("tokens", width=7, justify="right", no_wrap=True)
        table.add_column("cache", width=6, justify="right", no_wrap=True)
    start, end, selected = _window_for_selection(len(rows), state.selected_request_index, row_limit)
    for idx, row in enumerate(rows[start:end], start=start):
        marker = ">" if idx == selected else " "
        style = f"bold {THEME.selected_fg} on {THEME.selected_bg}" if idx == selected else ""
        cells = [
            marker,
            clip(row.get("summary") or row.get("conversation_id") or row.get("request_id"), 42),
        ]
        if not compact:
            cells.append(_activity_date(row) if has_conversations else _start_date(row))
        cells.append(str(row.get("state", "")))
        if not compact:
            cells.extend(
                [
                    str(row.get("total_turns") or len(as_list(row.get("turns"))) or 1),
                    clip(row.get("model"), 18),
                    tokens(row.get("tokens")),
                    pct(row.get("cache_read_ratio")),
                ]
            )
        table.add_row(*cells, style=style)
    if not rows:
        table.add_row(
            *(
                ["", "no conversations", ""]
                if compact
                else ["", "no conversations", "", "", "", "", "", ""]
            )
        )
    body: RenderableType = table
    if has_conversations and show_turns:
        body = Group(table, _turns_table(state, limit=turn_limit, compact=compact))
    return _panel(
        body,
        title=f"conversations {_position_hint(start, end, len(rows))}",
        border_style=THEME.title,
    )


def _turns_table(state: TuiState, *, limit: int = 4, compact: bool = False) -> Table:
    rows = state.visible_turns()
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("", width=1, no_wrap=True)
    table.add_column("turn", ratio=3, min_width=14, overflow="ellipsis", no_wrap=True)
    table.add_column("kind", width=5, no_wrap=True)
    if not compact:
        table.add_column("date", width=11, no_wrap=True)
        table.add_column("state", width=13, no_wrap=True)
        table.add_column("tokens", width=7, justify="right", no_wrap=True)
    start, end, selected = _window_for_selection(len(rows), state.selected_turn_index, limit)
    for idx, row in enumerate(rows[start:end], start=start):
        style = f"bold {THEME.selected_fg} on {THEME.selected_bg}" if idx == selected else ""
        cells = [
            ">" if idx == selected else " ",
            _turn_tree_label(state, row),
            _turn_kind_label(row),
        ]
        if not compact:
            cells.extend([_start_date(row), str(row.get("state", "")), tokens(row.get("tokens"))])
        table.add_row(*cells, style=style)
    if not rows:
        table.add_row(*(["", "no turns", ""] if compact else ["", "no turns", "", "", "", ""]))
    table.caption = ", prev  . next turn  e expand  " + _position_hint(start, end, len(rows))
    return table


def _turn_kind_label(row: dict[str, Any]) -> str:
    node_type = str(row.get("turn_node_type") or "")
    if node_type == "user_turn":
        return "sub" if row.get("lineage_role") == "child" else "user"
    if node_type == "model_call":
        return "call"
    if row.get("lineage_role") == "child":
        return "sub"
    if row.get("has_child_turns"):
        return "task"
    kind = str(row.get("request_kind") or "turn")
    if kind == "auxiliary":
        return "aux"
    if kind == "main":
        return "main"
    return clip(kind, 5)


def _turn_tree_label(state: TuiState, row: dict[str, Any]) -> str:
    summary = str(row.get("summary") or row.get("request_id") or "")
    node_type = str(row.get("turn_node_type") or "")
    if node_type == "user_turn" and int(row.get("model_call_count") or 0) > 1:
        summary = f"{summary} ({int(row.get('model_call_count') or 0)} calls)"
    elif node_type == "model_call" and row.get("model_call_index"):
        summary = f"call {int(row.get('model_call_index') or 0)}: {summary}"
    depth = int(row.get("tree_depth") or 0)
    has_tree_marker = bool(row.get("has_child_turns") or depth or row.get("lineage_role"))
    if not has_tree_marker:
        return clip(summary, 42)
    if row.get("has_child_turns"):
        node_id = str(row.get("node_id") or row.get("request_id") or row.get("turn_id") or "")
        marker = "▸" if node_id in state.collapsed_turn_nodes else "▾"
    elif depth:
        marker = "└"
    else:
        marker = " "
    if row.get("has_child_turns") and row.get("lineage_prompt_preview"):
        summary = f"{summary} -> {clip(row.get('lineage_prompt_preview'), 24)}"
    prefix = "  " * depth + marker + " "
    return clip(prefix + summary, 42)


def _start_date(row: dict[str, Any]) -> str:
    timestamp = _start_timestamp(row)
    if timestamp <= 0:
        return "-"
    return datetime.fromtimestamp(timestamp).strftime("%m-%d %H:%M")


def _activity_date(row: dict[str, Any]) -> str:
    timestamp = _activity_timestamp(row)
    if timestamp <= 0:
        return "-"
    return datetime.fromtimestamp(timestamp).strftime("%m-%d %H:%M")


def _activity_timestamp(row: dict[str, Any]) -> float:
    for key in ("last_seen", "timestamp"):
        try:
            value = float(row.get(key) or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            return value
    turns = as_list(row.get("turns"))
    values = []
    for turn in turns:
        turn_row = as_dict(turn)
        try:
            value = float(turn_row.get("timestamp") or turn_row.get("started_at") or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            values.append(value)
    if values:
        return max(values)
    for key in ("started_at", "first_seen"):
        try:
            value = float(row.get(key) or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            return value
    return 0.0


def _start_timestamp(row: dict[str, Any]) -> float:
    for key in ("started_at", "first_seen", "timestamp"):
        try:
            value = float(row.get(key) or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            return value
    turns = as_list(row.get("turns"))
    values = []
    for turn in turns:
        turn_row = as_dict(turn)
        try:
            value = float(turn_row.get("started_at") or turn_row.get("timestamp") or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            values.append(value)
    return min(values) if values else 0.0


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
    view = "payload" if state.inspector_view in {"forwarded", "raw"} else state.inspector_view
    tab_view = "diff" if view == "payload_diff" else view
    tabs = Text.assemble(
        "views ",
        _tab("wire", tab_view),
        " ",
        _tab("blocks", tab_view),
        " ",
        _tab("rewrite", tab_view),
        " ",
        _tab("payload", tab_view),
        " ",
        _tab("diff", tab_view),
        " ",
        _tab("pipeline", tab_view),
    )
    if view == "blocks":
        body = _inspector_blocks(state, inspector)
    elif view == "rewrite":
        body = _inspector_rewrite(inspector)
    elif view == "payload":
        body = _inspector_payload(state, inspector)
    elif view == "payload_diff":
        body = _inspector_payload_diff(state, inspector)
    elif view == "pipeline":
        body = _inspector_pipeline(state, inspector)
    else:
        body = _inspector_wire(inspector)
    meta = Group(
        Text.assemble("request ", clip(inspector.get("request_id"), 24)),
        Text.assemble("raw ", badge(inspector.get("raw_state"))),
        Text.assemble("format ", text(inspector.get("provider_format"), "unknown")),
    )
    parts: list[RenderableType] = [tabs]
    if view not in {"payload", "payload_diff"}:
        parts.append(meta)
    parts.append(body)
    return _panel(Group(*parts), title="turn inspector", border_style=THEME.assembly_box)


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


def _inspector_blocks(state: TuiState, inspector: dict[str, Any]) -> RenderableType:
    overlay = as_dict(inspector.get("block_overlay"))
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("", width=1)
    table.add_column("block", ratio=2, min_width=10, overflow="ellipsis", no_wrap=True)
    table.add_column("depth", width=7, no_wrap=True)
    table.add_column("tokens", width=7, justify="right", no_wrap=True)
    table.add_column("summary", width=10, overflow="ellipsis", no_wrap=True)
    table.add_column("cache", width=6, overflow="ellipsis", no_wrap=True)
    table.add_column("source", ratio=3, min_width=8, overflow="ellipsis")
    blocks = state.inspector_blocks()
    start, end, selected = _window_for_selection(
        len(blocks), state.selected_inspector_block_index, 8
    )
    for idx, row in enumerate(blocks[start:end], start=start):
        block_id = _block_id(row)
        expanded = block_id in state.expanded_inspector_blocks
        style = f"bold {THEME.selected_fg} on {THEME.selected_bg}" if idx == selected else ""
        table.add_row(
            ">" if idx == selected else " ",
            _inspector_block_label(row, expanded),
            str(row.get("selected_depth", "")),
            tokens(row.get("tokens")),
            str(row.get("summary_status", "")),
            str(row.get("cache_risk", "")),
            _inspector_source_summary(row),
            style=style,
        )
    if not blocks:
        table.add_row("", str(overlay.get("state", "unavailable")), "", "", "", "", "")
    table.caption = "j/k block  e or Enter expand  g gist  m messages  t tree  " + _position_hint(
        start, end, len(blocks)
    )
    selected_block = blocks[selected] if selected >= 0 and blocks else {}
    selected_block_id = _block_id(selected_block)
    selected_expanded = bool(selected_block_id in state.expanded_inspector_blocks)
    block_map = _inspector_block_map(blocks, selected, compact=selected_expanded)
    if selected >= 0 and blocks and selected_expanded:
        return Group(
            block_map,
            table,
            Text(f"expanded {selected_block_id}", style=THEME.proc_misc),
            _inspector_block_detail(selected_block),
        )
    return Group(block_map, table)


def _inspector_block_map(
    blocks: list[dict[str, Any]], selected: int, *, compact: bool = False
) -> RenderableType:
    if not blocks:
        return Text("block map unavailable", style=THEME.graph_text)
    selected = max(0, min(selected, len(blocks) - 1))
    rows = 2 if compact else _BLOCK_MAP_ROWS
    values = [_block_tokens(row) for row in blocks]
    total = sum(values)
    cells = _block_map_cells(values, selected, _BLOCK_MAP_WIDTH * rows)
    grid = _block_map_grid(cells, blocks, selected, rows=rows)
    selected_block = blocks[selected]
    selected_tokens = _block_tokens(selected_block)
    header = Text.assemble(
        _label("block map"),
        _value(f"{len(blocks)} blocks", THEME.main_fg),
        _muted("  total "),
        _value(_block_token_label(total), THEME.proc_misc),
        _muted("  selected "),
        _value(f"{selected + 1}/{len(blocks)}", THEME.warning_fg),
        _muted(" "),
        _value(_block_token_label(selected_tokens), THEME.warning_fg),
    )
    map_text = Text()
    for index, line in enumerate(grid):
        map_text.append_text(line)
        if index != len(grid) - 1:
            map_text.append("\n")
    map_layout = Table.grid(expand=False)
    map_layout.add_column(no_wrap=True)
    map_layout.add_column(no_wrap=True)
    map_layout.add_column(no_wrap=True)
    map_layout.add_row(map_text, Text(_BLOCK_MAP_GUTTER), _block_map_color_legend())
    return Group(header, map_layout)


def _block_map_cells(values: list[int], selected: int, total_cells: int) -> list[int]:
    if not values or total_cells <= 0:
        return []
    weights = values if sum(values) > 0 else [1 for _ in values]
    weight_total = sum(weights)
    exact = [(value / weight_total) * total_cells for value in weights]
    counts = [int(value) for value in exact]
    remaining = total_cells - sum(counts)
    order = sorted(range(len(values)), key=lambda idx: exact[idx] - counts[idx], reverse=True)
    for idx in order[:remaining]:
        counts[idx] += 1
    if len(values) <= total_cells:
        for idx, value in enumerate(weights):
            if value > 0 and counts[idx] == 0:
                donor = _largest_donor(counts, protected={idx, selected})
                if donor is None:
                    break
                counts[donor] -= 1
                counts[idx] = 1
    if 0 <= selected < len(counts) and counts[selected] == 0:
        donor = _largest_donor(counts, protected={selected}, min_count=1)
        if donor is not None:
            counts[donor] -= 1
            counts[selected] = 1
    diff = total_cells - sum(counts)
    if diff > 0:
        counts[selected if 0 <= selected < len(counts) else 0] += diff
    elif diff < 0:
        for _ in range(abs(diff)):
            donor = _largest_donor(counts, protected={selected})
            if donor is None:
                break
            counts[donor] -= 1
    return counts


def _largest_donor(counts: list[int], *, protected: set[int], min_count: int = 2) -> int | None:
    candidates = [
        idx for idx, count in enumerate(counts) if idx not in protected and count >= min_count
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda idx: counts[idx])


def _block_map_grid(
    cells: list[int], blocks: list[dict[str, Any]], selected: int, *, rows: int
) -> list[Text]:
    flat: list[int] = []
    for idx, count in enumerate(cells):
        flat.extend([idx] * max(0, count))
    target = _BLOCK_MAP_WIDTH * rows
    if len(flat) < target:
        flat.extend([-1] * (target - len(flat)))
    lines: list[Text] = []
    for row_index in range(rows):
        row = Text()
        start = row_index * _BLOCK_MAP_WIDTH
        row_cells = flat[start : start + _BLOCK_MAP_WIDTH]
        for cursor, block_index in enumerate(row_cells):
            if block_index < 0:
                row.append("□", style=THEME.meter_bg)
            else:
                row.append(
                    "■",
                    style=_block_map_style(blocks[block_index], block_index == selected),
                )
            if cursor != len(row_cells) - 1:
                row.append(" ", style=THEME.main_bg)
        lines.append(row)
    return lines


def _block_map_color_legend() -> Text:
    legend = Text()
    pairs = [
        (_BLOCK_MAP_COLOR_DEFS[0], _BLOCK_MAP_COLOR_DEFS[1]),
        (_BLOCK_MAP_COLOR_DEFS[2], _BLOCK_MAP_COLOR_DEFS[3]),
        (_BLOCK_MAP_COLOR_DEFS[4], _BLOCK_MAP_COLOR_DEFS[5]),
        (_BLOCK_MAP_COLOR_DEFS[6], _BLOCK_MAP_COLOR_DEFS[7]),
    ]
    for index, (left, right) in enumerate(pairs):
        _append_block_map_legend_item(legend, left)
        legend.append("  ", style=THEME.graph_text)
        _append_block_map_legend_item(legend, right)
        if index != len(pairs) - 1:
            legend.append("\n")
    return legend


def _append_block_map_legend_item(legend: Text, item: tuple[str, str, str]) -> None:
    key, label, color = item
    style = f"underline {THEME.title}" if key == "selected" else color
    legend.append("■ ", style=style)
    legend.append(label, style=style)


def _block_map_style(row: dict[str, Any], selected: bool = False) -> str:
    color = _block_map_color(row)
    if selected:
        return f"underline {color}"
    return color


def _block_map_color(row: dict[str, Any]) -> str:
    key = _block_map_color_key(row)
    for color_key, _, color in _BLOCK_MAP_COLOR_DEFS:
        if color_key == key:
            return color
    return "#a3a3a3"


def _block_map_color_key(row: dict[str, Any]) -> str:
    kind = " ".join(
        str(value or "").lower()
        for value in (
            row.get("kind"),
            row.get("episode_kind"),
            row.get("block_type"),
            row.get("title"),
            row.get("block_id"),
        )
    )
    if "tool" in kind and "result" not in kind:
        return "tools"
    if "system" in kind:
        return "system"
    if "result" in kind or "output" in kind:
        return "result"
    if "file" in kind or "code" in kind:
        return "file"
    if "assistant" in kind:
        return "assistant"
    if "user" in kind or "message" in kind or "history" in kind or "current" in kind:
        return "user"
    return "other"


def _block_tokens(row: dict[str, Any]) -> int:
    return max(0, integer(row.get("tokens")))


def _block_token_label(value: int) -> str:
    return f"{value:,}t"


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


def _inspector_payload(state: TuiState, inspector: dict[str, Any]) -> RenderableType:
    raw = inspector.get("raw_request")
    forwarded = as_dict(inspector.get("forwarded_payload_view"))
    forwarded_payload = forwarded.get("payload")
    forwarded_state = forwarded.get("state") or "unavailable"
    has_raw = raw is not None
    has_forwarded = forwarded_payload is not None
    can_diff = has_raw and has_forwarded
    same = (
        has_raw
        and has_forwarded
        and _stable_payload_string(raw) == _stable_payload_string(forwarded_payload)
    )
    if forwarded_state == "same_as_original" and has_raw:
        same = True
    status = "same" if same else "changed" if can_diff else "unknown"
    requested_view = state.inspector_payload_view
    effective_view = _effective_payload_view(
        requested_view,
        has_forwarded=has_forwarded,
        has_raw=has_raw,
        can_diff=can_diff,
    )

    lines: list[RenderableType] = [
        Text.assemble(
            "payload views ",
            _payload_subtab("forwarded", effective_view, has_forwarded, "f"),
            " ",
            _payload_subtab("original", effective_view, has_raw, "o"),
            " ",
            _payload_diff_tab(can_diff),
        ),
        Text.assemble("payload ", badge(status)),
    ]

    if not has_raw and not has_forwarded:
        note = forwarded.get("note") or "payload unavailable"
        lines.append(Text(str(note), style=THEME.warning_fg))
    elif effective_view == "forwarded":
        lines.append(Text("forwarded request JSON", style=f"bold {THEME.warning_fg}"))
        lines.append(Text(_format_raw_payload(forwarded_payload), style=THEME.main_fg))
    elif effective_view == "original":
        lines.append(Text("original request JSON", style=f"bold {THEME.warning_fg}"))
        lines.append(Text(_format_raw_payload(raw), style=THEME.main_fg))
    else:
        lines.extend(_payload_diff_lines(raw, forwarded_payload, same=same))
    return Group(*lines)


def _effective_payload_view(
    requested: str,
    *,
    has_forwarded: bool,
    has_raw: bool,
    can_diff: bool,
) -> str:
    if requested == "diff" and can_diff:
        return "diff"
    if requested == "original" and has_raw:
        return "original"
    if requested == "forwarded" and has_forwarded:
        return "forwarded"
    if has_forwarded:
        return "forwarded"
    if has_raw:
        return "original"
    return "forwarded"


def _payload_subtab(name: str, active: str, enabled: bool, hotkey: str) -> Text:
    label = f"{hotkey}:{name}"
    if name == active:
        style = f"bold {THEME.selected_fg} on {THEME.selected_bg}"
    elif enabled:
        style = THEME.graph_text
    else:
        style = THEME.div_line
    return Text(label, style=style)


def _payload_diff_tab(enabled: bool) -> Text:
    style = THEME.graph_text if enabled else THEME.div_line
    return Text("d:diff", style=style)


def _payload_diff_lines(raw: Any, forwarded_payload: Any, *, same: bool) -> list[RenderableType]:
    if same:
        return [Text("forwarded payload is identical to raw request", style=THEME.graph_text)]
    return [
        Text("original request JSON", style=f"bold {THEME.warning_fg}"),
        Text(_format_raw_payload(raw), style=THEME.main_fg),
        _rule(24),
        Text("forwarded request JSON", style=f"bold {THEME.warning_fg}"),
        Text(_format_raw_payload(forwarded_payload), style=THEME.main_fg),
    ]


def _inspector_payload_diff(state: TuiState, inspector: dict[str, Any]) -> RenderableType:
    raw = inspector.get("raw_request")
    forwarded = as_dict(inspector.get("forwarded_payload_view")).get("payload")
    pairs = _payload_diff_pairs(raw, forwarded)
    if not pairs:
        return Group(
            Text("payload diff unavailable", style=THEME.warning_fg),
            Text("no original or forwarded payload rows", style=THEME.graph_text),
        )

    selected = max(0, min(state.selected_payload_diff_index, len(pairs) - 1))
    changed = sum(1 for pair in pairs if pair["state"] != "same")
    status = "same" if changed == 0 else "changed"
    grid = Table.grid(expand=True)
    grid.add_column(ratio=1)
    grid.add_column(ratio=1)
    grid.add_row(
        _payload_diff_column(
            "original",
            pairs,
            side="original",
            selected=selected,
            expanded=state.expanded_payload_diff_rows,
        ),
        _payload_diff_column(
            "forwarded",
            pairs,
            side="forwarded",
            selected=selected,
            expanded=state.expanded_payload_diff_rows,
        ),
    )
    return Group(
        Text.assemble(
            "payload diff ",
            badge(status),
            "  changed ",
            str(changed),
            "/",
            str(len(pairs)),
            "  j/k row  e expand",
        ),
        grid,
    )


def _payload_diff_column(
    title: str,
    pairs: list[dict[str, Any]],
    *,
    side: str,
    selected: int,
    expanded: set[int],
) -> RenderableType:
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("kind", overflow="fold")
    for index, pair in enumerate(pairs):
        row = as_dict(pair.get(side))
        change_state = str(pair.get("state") or "same")
        is_selected = index == selected
        table.add_row(_payload_diff_kind_cell(row, change_state, side=side, selected=is_selected))
        if index in expanded:
            table.add_row(_payload_diff_detail_cell(row, side=side, selected=is_selected))
    return Group(Text(title, style=f"bold {THEME.warning_fg}"), table)


def _payload_diff_kind_cell(
    row: dict[str, Any],
    change_state: str,
    *,
    side: str,
    selected: bool,
) -> Text:
    marker = {"same": "=", "changed": "±", "added": "+", "removed": "-"}.get(change_state, "?")
    kind = str(row.get("kind") or "[missing]")
    label = f"{'>' if selected else ' '} {marker} {kind}"
    if selected:
        return Text(label, style=f"bold {THEME.selected_fg} on {THEME.selected_bg}")
    style = THEME.graph_text
    if change_state == "changed":
        style = THEME.warning_fg
    elif change_state == "added":
        style = THEME.proc_misc if side == "forwarded" else THEME.div_line
    elif change_state == "removed":
        style = THEME.hi_fg if side == "original" else THEME.div_line
    return Text(label, style=style)


def _payload_diff_detail_cell(row: dict[str, Any], *, side: str, selected: bool) -> Text:
    value = row.get("value") if row else None
    body = "[missing]" if value is None else clip(_format_raw_payload(value), 900)
    prefix = f"  {side} detail\n"
    style = f"{THEME.selected_fg} on {THEME.selected_bg}" if selected else THEME.main_fg
    return Text(prefix + body, style=style)


def _payload_diff_pairs(raw: Any, forwarded: Any) -> list[dict[str, Any]]:
    original_rows = _payload_wire_rows(raw)
    forwarded_rows = _payload_wire_rows(forwarded)
    original_by_key = {row["key"]: row for row in original_rows}
    forwarded_by_key = {row["key"]: row for row in forwarded_rows}
    ordered_keys: list[str] = []
    seen: set[str] = set()
    for row in (*original_rows, *forwarded_rows):
        key = str(row.get("key") or "")
        if key and key not in seen:
            seen.add(key)
            ordered_keys.append(key)

    pairs: list[dict[str, Any]] = []
    for key in ordered_keys:
        original = original_by_key.get(key)
        forwarded_row = forwarded_by_key.get(key)
        if original is None:
            state = "added"
        elif forwarded_row is None:
            state = "removed"
        elif _stable_payload_string(original.get("value")) == _stable_payload_string(
            forwarded_row.get("value")
        ):
            state = "same"
        else:
            state = "changed"
        pairs.append(
            {
                "key": key,
                "state": state,
                "original": original,
                "forwarded": forwarded_row,
            }
        )
    return pairs


def _payload_wire_rows(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    rows: list[dict[str, Any]] = []
    if payload.get("system") is not None:
        rows.append({"key": "system", "kind": "system", "value": payload.get("system")})
    for index, tool in enumerate(as_list(payload.get("tools"))):
        tool_row = as_dict(tool)
        fn = as_dict(tool_row.get("function"))
        name = tool_row.get("name") or fn.get("name") or f"#{index + 1}"
        rows.append(
            {
                "key": f"tool:{index}",
                "kind": f"tool {name}",
                "value": tool,
            }
        )
    for index, message in enumerate(as_list(payload.get("messages"))):
        message_row = as_dict(message)
        role = message_row.get("role") or "message"
        rows.append(
            {
                "key": f"message:{index}",
                "kind": f"{index + 1:02d} {role}",
                "value": message,
            }
        )
    return rows


def _inspector_pipeline(state: TuiState, inspector: dict[str, Any]) -> RenderableType:
    trace = as_dict(inspector.get("pipeline_trace"))
    stages = [as_dict(stage) for stage in as_list(trace.get("stages"))]
    canonical = as_dict(trace.get("canonicalization"))
    memory = as_dict(trace.get("memory"))
    retrieval = as_dict(trace.get("retrieval"))
    assembly = as_dict(trace.get("assembly"))
    materialization = as_dict(trace.get("materialization"))
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("stage", min_width=12, overflow="ellipsis")
    table.add_column("status", min_width=10, overflow="ellipsis")
    table.add_column("detail", ratio=4, overflow="ellipsis")
    if stages:
        detail_by_stage = {
            "canonicalization": _pipeline_canonical_detail(canonical),
            "memory": _pipeline_memory_detail(memory),
            "retrieval": _pipeline_retrieval_detail(retrieval),
            "assembly": _pipeline_assembly_detail(assembly),
            "materialization": _pipeline_materialization_detail(materialization),
        }
        for stage in stages:
            name = str(stage.get("stage") or "")
            status = str(stage.get("status") or "")
            table.add_row(
                name,
                status,
                detail_by_stage.get(name, str(stage.get("reason") or "")),
                style=_state_color(status),
            )
    else:
        table.add_row("pipeline", "unavailable", "trace missing")
    selected_cards = [
        as_dict(item)
        for item in as_list(assembly.get("items"))
        if as_dict(item).get("depth") != "omit"
    ][:5]
    card_lines = [
        Text.assemble(
            _muted("  "),
            _value(str(card.get("card_id") or ""), THEME.main_fg),
            _muted("  "),
            _value(str(card.get("depth") or ""), THEME.context_box),
            _muted("  "),
            _value(tokens(card.get("token_cost")), THEME.graph_text),
        )
        for card in selected_cards
    ]
    retrieval_lines = _pipeline_retrieval_trace_lines(retrieval)
    return Group(
        table,
        _rule(24),
        Text.assemble(
            _label("query"),
            _value(str(retrieval.get("query_text_hash") or "none")[:16], THEME.graph_text),
            _muted("  cards "),
            _value(str(retrieval.get("candidate_card_count") or 0), THEME.proc_misc),
            _muted("  selected "),
            _value(str(assembly.get("selected_item_count") or 0), THEME.proc_misc),
        ),
        *retrieval_lines,
        *(card_lines or [Text("  no selected assembly cards", style=THEME.graph_text)]),
        _rule(24),
        _pipeline_memory_tree(state, memory),
    )


def _pipeline_memory_tree(state: TuiState, memory: dict[str, Any]) -> RenderableType:
    nodes = state.pipeline_tree_nodes()
    header = Text.assemble(
        _label("MemoryEvents"),
        _value(
            f"{memory.get('ready_event_count') or 0}/{memory.get('event_count') or 0}",
            THEME.proc_misc,
        ),
        _muted("  j/k move  n/N page  e/Enter expand"),
    )
    if not nodes:
        return Group(header, Text("  no memory events", style=THEME.graph_text))
    lines: list[Text] = [header]
    start, end, selected_index = _page_for_selection(
        len(nodes), state.selected_pipeline_node_index, PIPELINE_TREE_PAGE_SIZE
    )
    for index, node in enumerate(nodes[start:end], start=start):
        node = as_dict(node)
        depth = int(node.get("depth") or 0)
        expandable = bool(node.get("expandable"))
        expanded = bool(node.get("expanded"))
        marker = "-" if expandable and expanded else "+" if expandable else " "
        cursor = ">" if index == selected_index else " "
        kind = str(node.get("kind") or "")
        label = str(node.get("label") or "")
        detail = str(node.get("detail") or "")
        style = THEME.context_box if index == selected_index else THEME.main_fg
        detail_style = (
            f"{THEME.selected_fg} on {THEME.selected_bg}"
            if index == selected_index and kind == "detail"
            else THEME.graph_text
        )
        lines.append(
            Text.assemble(
                _value(cursor, THEME.proc_misc if index == selected_index else THEME.graph_text),
                _muted("  " * depth),
                _value(marker, THEME.proc_misc if expandable else THEME.graph_text),
                _muted(" "),
                _value(kind, THEME.proc_misc),
                _muted(" "),
                _value(label, style),
                _muted("  "),
                _value(detail, detail_style),
            )
        )
    if len(nodes) > PIPELINE_TREE_PAGE_SIZE:
        lines.append(
            Text(
                "  "
                + _pipeline_page_position_hint(start, end, len(nodes), PIPELINE_TREE_PAGE_SIZE),
                style=THEME.graph_text,
            )
        )
    return Group(*lines)


def _pipeline_canonical_detail(canonical: dict[str, Any]) -> str:
    return (
        f"{canonical.get('source') or 'unknown'} "
        f"refs={len(as_list(canonical.get('source_refs')))} "
        f"assistant={bool(canonical.get('assistant_text_available'))}"
    )


def _pipeline_memory_detail(memory: dict[str, Any]) -> str:
    if not bool(memory.get("enabled", True)):
        return "disabled"
    threshold = memory.get("assembly_threshold")
    threshold_text = f"{float(threshold):.2f}" if isinstance(threshold, int | float) else "?"
    return (
        f"trigger=token@{threshold_text} "
        f"turns={memory.get('completed_turn_count') or 0} "
        f"events={memory.get('ready_event_count') or 0}/{memory.get('event_count') or 0}"
    )


def _pipeline_retrieval_detail(retrieval: dict[str, Any]) -> str:
    reason = retrieval.get("fallback_reason") or retrieval.get("reason")
    suffix = f" fallback={reason}" if reason else ""
    projection = as_dict(retrieval.get("card_projection")).get("projection")
    projection_suffix = f" projection={projection}" if projection else ""
    return (
        f"events={retrieval.get('retrieved_event_count') or 0} "
        f"turns={retrieval.get('retrieved_turn_count') or 0} "
        f"cards={retrieval.get('candidate_card_count') or 0}"
        f"{projection_suffix}"
        f"{suffix}"
    )


def _pipeline_assembly_detail(assembly: dict[str, Any]) -> str:
    state = as_dict(assembly.get("auto_context_state"))
    suffix = f" state={state.get('state')}" if state else ""
    return (
        f"plan={assembly.get('plan_id') or 'none'} "
        f"items={assembly.get('selected_item_count') or 0}/{assembly.get('item_count') or 0} "
        f"tokens={tokens(assembly.get('selected_tokens'))}"
        f"{suffix}"
    )


def _pipeline_materialization_detail(materialization: dict[str, Any]) -> str:
    state = as_dict(materialization.get("auto_context_state"))
    state_reason = state.get("reason") if state else None
    suffix = f" state={state_reason}" if state_reason else ""
    strategy = materialization.get("materialization_strategy") or "unknown"
    return (
        f"payload={materialization.get('materialized_payload_id') or 'none'} "
        f"strategy={strategy} "
        f"tokens={tokens(materialization.get('token_estimate'))} "
        f"fallback={as_dict(materialization.get('fallback')).get('reason') or 'none'}"
        f"{suffix}"
    )


def _pipeline_retrieval_trace_lines(retrieval: dict[str, Any]) -> list[RenderableType]:
    projection = as_dict(retrieval.get("card_projection"))
    events = [as_dict(row) for row in as_list(retrieval.get("event_recall"))]
    turns = [as_dict(row) for row in as_list(retrieval.get("turn_rerank"))]
    lines: list[RenderableType] = []
    if projection:
        by_kind = as_dict(projection.get("cards_by_kind"))
        kind_text = ", ".join(f"{key}:{value}" for key, value in sorted(by_kind.items()))
        lines.append(
            Text.assemble(
                _label("projection"),
                _value(str(projection.get("projection") or "unknown"), THEME.context_box),
                _muted("  cards "),
                _value(str(projection.get("candidate_card_count") or 0), THEME.proc_misc),
                _muted("  "),
                _value(kind_text or "no card kinds", THEME.graph_text),
            )
        )
    if events:
        lines.append(_muted("event recall"))
        for row in events[:3]:
            lines.append(
                Text.assemble(
                    _muted("  #"),
                    _value(str(row.get("rank") or "?"), THEME.proc_misc),
                    _muted(" "),
                    _value(clip(row.get("event_id") or "", 26), THEME.main_fg),
                    _muted(" score "),
                    _value(_score(row.get("event_score")), THEME.graph_text),
                    _muted(" b/s "),
                    _value(_score(row.get("score_boundary")), THEME.graph_text),
                    _muted("/"),
                    _value(_score(row.get("score_summary")), THEME.graph_text),
                )
            )
    if turns:
        lines.append(_muted("turn rerank"))
        for row in turns[:3]:
            lines.append(
                Text.assemble(
                    _muted("  #"),
                    _value(str(row.get("rank") or "?"), THEME.proc_misc),
                    _muted(" "),
                    _value(clip(row.get("turn_id") or "", 24), THEME.main_fg),
                    _muted(" event "),
                    _value(clip(row.get("event_id") or "", 18), THEME.graph_text),
                    _muted(" score "),
                    _value(_score(row.get("turn_score")), THEME.context_box),
                    _muted(" sem/lex/ev "),
                    _value(_score(row.get("semantic_score")), THEME.graph_text),
                    _muted("/"),
                    _value(_score(row.get("lexical_score")), THEME.graph_text),
                    _muted("/"),
                    _value(_score(row.get("evidence_score")), THEME.graph_text),
                )
            )
    return lines


def _score(value: object) -> str:
    if isinstance(value, int | float):
        return f"{float(value):.2f}"
    return "?"


def _hitl_panel(state: TuiState, *, available_height: int | None = None) -> Panel:
    review = as_dict(state.snapshot_data.get("hitl_review"))
    if not review:
        read_only = _read_only_assembly_panel(state, available_height=available_height)
        if read_only is not None:
            return read_only
        return _panel(
            Text("No HITL review selected.", style=THEME.warning_fg),
            title="hitl editor",
            border_style=THEME.warning_fg,
        )
    context_workspace = _hitl_context_workspace_panel(
        state,
        review,
        available_height=available_height,
    )
    if context_workspace is not None:
        return context_workspace
    budget = as_dict(review.get("budget"))
    cache = as_dict(review.get("cache"))
    usage_ratio = _ratio(budget.get("payload_tokens"), budget.get("context_window"))
    dirty_count = state.draft_dirty_count()
    token_delta = state.draft_token_delta()
    delta_style = THEME.proc_misc if token_delta <= 0 else THEME.warning_fg
    header = Group(
        Text.assemble(
            _label("paused"),
            _value(clip(review.get("request_id"), 14), THEME.warning_fg),
            _muted("  plan "),
            _value(clip(review.get("mode") or "balanced", 10), THEME.assembly_box),
            _muted("  cache "),
            badge(cache.get("risk")),
        ),
        Text.assemble(
            _label("payload"),
            _value(tokens(budget.get("payload_tokens")), THEME.main_fg),
            _muted("/"),
            _value(tokens(budget.get("context_window")), THEME.graph_text),
            _muted("  saved "),
            _value(tokens(budget.get("saved_tokens")), THEME.proc_misc),
            _muted("  "),
            meter(usage_ratio, 12),
        ),
        Text.assemble(
            _label("draft"),
            _value(f"{dirty_count} dirty", THEME.warning_fg if dirty_count else THEME.graph_text),
            _muted("  delta "),
            _value(f"{token_delta:+d}", delta_style),
            _muted("  preview "),
            badge(state.draft_preview_status()),
            _muted("  staged "),
            _value(str(integer(review.get("staged_plan_count"))), THEME.warning_fg),
            _muted("  saved "),
            _value(str(integer(review.get("saved_recipe_count"))), THEME.graph_text),
        ),
    )
    sections: list[RenderableType] = [header]
    sections.extend(
        [
            _hitl_decision_panel(review),
            _hitl_blocks_table(state),
        ]
    )
    if _block_diff_visible(state):
        sections.append(_block_diff_panel(state))
    sections.append(_block_detail_panel(state))
    sections.extend(
        [
            _action_preview_panel(state),
            Text(
                "j/k block  d full diff  e expand  Space cycle  f/s/v/m/t depth  o omit  p pin  r reset  "
                "PgUp/PgDn page  P preview  E summary  C/R candidate  W save  S stage  A apply  D discard",
                style=THEME.graph_text,
            ),
        ]
    )
    return _panel(
        Group(*sections),
        title="hitl assembly editor",
        border_style=THEME.traffic_box,
    )


def _read_only_assembly_panel(
    state: TuiState,
    *,
    available_height: int | None = None,
) -> Panel | None:
    view = state.auto_assembly_view()
    sections = [as_dict(row) for row in as_list(view.get("sections"))]
    if not sections:
        return None
    selected_row = state.selected_auto_assembly_row()
    selected_key = str(selected_row.get("row_key") or "")
    context_window = integer(view.get("context_window"))
    compiled_tokens = integer(view.get("compiled_tokens"))
    ratio = compiled_tokens / context_window if context_window > 0 else 0.0
    event_groups = [as_dict(group) for group in as_list(view.get("event_groups"))]
    add_memory = as_dict(view.get("add_memory"))

    header = Group(
        Text.assemble(
            _label("auto assembly"),
            _value(clip(view.get("request_id") or "n/a", 18), THEME.main_fg),
            _muted("  status "),
            badge(view.get("status")),
            _muted("  strategy "),
            _value(str(view.get("materialization_strategy") or "unknown"), THEME.context_box),
            _muted("  plan "),
            _value("read-only", THEME.graph_text),
        ),
        Text.assemble(
            _label("context window"),
            _value(tokens(compiled_tokens), THEME.main_fg),
            _muted(" / "),
            _value(tokens(context_window), THEME.graph_text),
            _muted("  free "),
            _value(tokens(view.get("remaining_tokens")), THEME.proc_misc),
            _muted("  memory "),
            _value(tokens(view.get("selected_tokens")), THEME.context_box),
            _muted("  "),
            meter(ratio, 14),
        ),
        Text.assemble(
            _label("retrieved"),
            _value(str(integer(view.get("retrieved_event_count"))), THEME.proc_misc),
            _muted(" events  "),
            _value(str(integer(view.get("retrieved_turn_count"))), THEME.proc_misc),
            _muted(" turns  "),
            _value(str(integer(view.get("candidate_card_count"))), THEME.proc_misc),
            _muted(" candidate cards"),
        ),
    )

    table = Table(box=box.SIMPLE_HEAVY, expand=True)
    table.add_column("", width=1, no_wrap=True)
    table.add_column("#", width=3, justify="right", no_wrap=True)
    table.add_column("section", ratio=2, min_width=24, overflow="ellipsis", no_wrap=True)
    table.add_column("tokens", width=8, justify="right", no_wrap=True)
    table.add_column("state", width=10, overflow="ellipsis", no_wrap=True)
    table.add_column("summary", ratio=3, min_width=18, overflow="ellipsis")
    for index, section in enumerate(sections, start=1):
        row_key = str(section.get("row_key") or "")
        is_selected = row_key == selected_key
        style = f"{THEME.selected_fg} on {THEME.selected_bg}" if is_selected else ""
        table.add_row(
            ">" if is_selected else "",
            f"{index:02d}",
            str(section.get("label") or ""),
            tokens(section.get("tokens")),
            str(section.get("state") or ""),
            clip(section.get("summary") or "", 76),
            style=style,
        )

    return _panel(
        Group(
            header,
            Text("Context Window", style=f"bold {THEME.context_box}"),
            table,
            _auto_token_mix_line(sections, integer(view.get("remaining_tokens"))),
            _rule(32),
            _auto_selected_memory_cards(state, event_groups, selected_key, add_memory),
            Text(
                "j/k move  Enter open detail  p payload preview  l logs  h hold for manual HITL",
                style=THEME.graph_text,
            ),
        ),
        title="auto assembly context window",
        border_style=THEME.assembly_box,
        height=available_height,
    )


def _auto_token_mix_line(sections: list[dict[str, Any]], free_tokens: int) -> Text:
    line = Text.assemble(_label("Token mix"))
    colors = {
        "system": THEME.proc_misc,
        "tools": THEME.context_box,
        "recent": THEME.main_fg,
        "memory": THEME.warning_fg,
        "current": THEME.assembly_box,
        "safety": THEME.graph_text,
    }
    for section in sections:
        section_id = str(section.get("section_id") or "")
        label = str(section.get("label") or section_id)
        short_label = {
            "Provider / System": "system",
            "Recent Conversation": "recent",
            "CtxPress Memory Context": "memory",
            "Current User Turn": "current",
            "Safety Margin": "safety",
        }.get(label, label.lower())
        line.append(
            f"[{short_label} {tokens(section.get('tokens'))}] ",
            style=colors.get(section_id, THEME.graph_text),
        )
    line.append(f"[free {tokens(free_tokens)}]", style=THEME.proc_misc)
    return line


def _auto_selected_memory_cards(
    state: TuiState,
    event_groups: list[dict[str, Any]],
    selected_key: str,
    add_memory: dict[str, Any] | None = None,
) -> RenderableType:
    lines: list[RenderableType] = [Text("Selected Memory Cards", style=f"bold {THEME.context_box}")]
    if not event_groups:
        add_memory = as_dict(add_memory)
        already_visible = integer(add_memory.get("rejected_already_visible_count"))
        coverage_rejected = integer(add_memory.get("rejected_context_coverage_count"))
        if already_visible:
            lines.append(
                Text(
                    f"  {already_visible} related cards already visible in context",
                    style=THEME.graph_text,
                )
            )
        elif coverage_rejected:
            lines.append(
                Text(
                    f"  {coverage_rejected} related cards skipped by coverage",
                    style=THEME.graph_text,
                )
            )
        else:
            lines.append(Text("  no memory cards selected", style=THEME.graph_text))
        return Group(*lines)
    for group in event_groups:
        cards = [as_dict(card) for card in as_list(group.get("cards"))]
        lines.append(
            Text.assemble(
                _value(clip(group.get("event_id") or "unknown", 34), THEME.main_fg),
                _muted("  "),
                _value(f"{len(cards)} cards", THEME.proc_misc),
                _muted(" · "),
                _value(tokens(group.get("tokens")), THEME.graph_text),
                _muted(" · "),
                _value(str(group.get("status") or "unknown"), THEME.graph_text),
                _muted("  "),
                _value(clip(group.get("summary") or "", 78), THEME.graph_text),
            )
        )
        for card in cards:
            row_key = str(card.get("row_key") or "")
            is_selected = row_key == selected_key
            prefix = ">" if is_selected else " "
            style = f"{THEME.selected_fg} on {THEME.selected_bg}" if is_selected else THEME.main_fg
            lines.append(
                Text.assemble(
                    _value(f"  {prefix} ", THEME.proc_misc if is_selected else THEME.graph_text),
                    _value(clip(card.get("card_kind") or "card", 12), style),
                    _muted(" "),
                    _value(clip(card.get("depth") or "summary", 8), THEME.context_box),
                    _muted(" "),
                    _value(tokens(card.get("tokens")), THEME.graph_text),
                    _muted("  "),
                    _value(clip(card.get("title") or card.get("card_id") or "", 64), style),
                )
            )
            lines.append(
                Text.assemble(
                    _muted("      path "),
                    _value(clip(card.get("path") or "", 92), THEME.graph_text),
                )
            )
            reason = str(card.get("reason") or "")
            if reason:
                lines.append(
                    Text.assemble(
                        _muted("      why  "),
                        _value(clip(reason, 92), THEME.graph_text),
                    )
                )
    return Group(*lines)


def _hitl_context_workspace_panel(
    state: TuiState,
    review: dict[str, Any],
    *,
    available_height: int | None = None,
) -> Panel | None:
    context = as_dict(state.snapshot_data.get("hitl_context"))
    if not context:
        return None
    if not state.has_usable_context_ide():
        return None
    compile_result = as_dict(context.get("compile_result"))
    budget = as_dict(compile_result.get("budget_estimate"))
    cache = as_dict(compile_result.get("cache_impact"))
    token_summary = as_dict(compile_result.get("token_summary"))
    header = Group(
        Text.assemble(
            _label("conversation"),
            _value(
                clip(context.get("request_id") or review.get("request_id"), 18), THEME.warning_fg
            ),
            _muted("  scope "),
            _value("conversation", THEME.proc_misc),
            _muted("  status "),
            badge(compile_result.get("status")),
            _muted("  mode "),
            _value(
                str(as_dict(context.get("draft")).get("mode") or "cache_safe"), THEME.assembly_box
            ),
            _muted("  focus "),
            _value(state.active_hitl_focus(), THEME.context_box),
            _muted("  cache "),
            _value(str(cache.get("risk") or "safe"), THEME.proc_misc),
        ),
        Text.assemble(
            _label("compiled"),
            _value(
                tokens(token_summary.get("compiled_tokens")),
                THEME.main_fg,
            ),
            _muted(" / target "),
            _value(tokens(budget.get("target_tokens")), THEME.graph_text),
            _muted("  remaining "),
            _value(tokens(budget.get("remaining_tokens")), THEME.proc_misc),
            _muted("  overflow "),
            _value(
                tokens(budget.get("overflow_tokens")),
                THEME.warning_fg if integer(budget.get("overflow_tokens")) else THEME.graph_text,
            ),
            _muted("  manifest "),
            _value(
                str(as_dict(compile_result.get("manifest_plan")).get("insertion") or "none"),
                THEME.context_box,
            ),
        ),
        Text.assemble(
            _value("Available Context", THEME.context_box),
            _muted("  ->  "),
            _value("Context Draft", THEME.assembly_box),
            _muted("  ->  "),
            _value("Compile Preview", THEME.proc_misc),
        ),
    )
    inner_panel_height = max(8, available_height - 8) if available_height is not None else None
    columns = Table.grid(expand=True)
    columns.add_column(ratio=1, min_width=30)
    columns.add_column(ratio=1, min_width=30)
    columns.add_column(ratio=1, min_width=30)
    columns.add_row(
        _hitl_available_context_panel(state, context, panel_height=inner_panel_height),
        _hitl_context_draft_panel(context, panel_height=inner_panel_height),
        _hitl_compile_preview_panel(context, panel_height=inner_panel_height),
    )
    focus = state.active_hitl_focus()
    if focus == "events":
        footer_text = (
            "j/k event  l/e load event  J/K quick event  z/n collection  "
            "P compile  Enter release  u auto  x original"
        )
    elif focus == "cards":
        footer_text = (
            "j/k card  e detail  s summary  f full  o remove  z/n collection  "
            "J/K event  l load event  P compile  Enter release"
        )
    else:
        footer_text = (
            "memory unavailable  j/k legacy block  P compile  Enter release  "
            "u auto  x original"
        )
    footer = Text(footer_text, style=THEME.graph_text)
    return _panel(
        Group(header, _global_context_map_line(context), columns, footer),
        title="hitl context ide",
        border_style=THEME.context_box,
    )


def _hitl_available_context_panel(
    state: TuiState,
    context: dict[str, Any],
    *,
    panel_height: int | None = None,
) -> Panel:
    collections = [as_dict(row) for row in as_list(context.get("card_collections"))]
    cards = state.visible_context_cards()
    selected = state.selected_context_card()
    selected_collection = state.selected_context_collection()
    selected_collection_id = str(selected_collection.get("collection_id") or "")
    total_cards = sum(integer(row.get("count")) for row in collections)
    loaded_cards = sum(integer(row.get("loaded_count")) for row in collections)
    issue_cards = sum(integer(row.get("issue_count")) for row in collections)
    total_tokens = sum(integer(row.get("total_tokens")) for row in collections)
    lines: list[RenderableType] = [
        _hitl_memory_event_browser(state, context),
        Text.assemble(
            _label("library"),
            _value(f"{loaded_cards}/{total_cards} loaded", THEME.proc_misc),
            _muted("  total "),
            _value(tokens(total_tokens), THEME.graph_text),
            _muted("  issues "),
            _value(str(issue_cards), THEME.warning_fg if issue_cards else THEME.graph_text),
        ),
    ]
    collection_table = Table.grid(expand=True)
    collection_table.add_column(width=1, no_wrap=True)
    collection_table.add_column(ratio=2, min_width=8, overflow="ellipsis", no_wrap=True)
    collection_table.add_column(width=7, justify="right", no_wrap=True)
    collection_table.add_column(width=7, justify="right", no_wrap=True)
    collection_table.add_column(width=5, justify="right", no_wrap=True)
    for row in collections:
        selected_row = str(row.get("collection_id") or "") == selected_collection_id
        style = f"bold {THEME.selected_fg} on {THEME.selected_bg}" if selected_row else ""
        issues = integer(row.get("issue_count"))
        collection_table.add_row(
            ">" if selected_row else " ",
            clip(row.get("title") or row.get("collection_id"), 14),
            f"{integer(row.get('loaded_count'))}/{integer(row.get('count'))}",
            tokens(row.get("total_tokens")),
            f"{issues}!" if issues else "ok",
            style=style,
        )
    if collections:
        lines.extend([_muted("collections"), collection_table, _rule(24)])
    if cards:
        start, end, selected_index = _page_for_selection(len(cards), state.selected_block_index, 5)
        position = _page_position_hint(start, end, len(cards), 5)
        lines.append(
            Text.assemble(
                _label("cards"),
                _value(clip(selected_collection.get("title") or selected_collection_id, 18)),
                _muted(" "),
                _value(position, THEME.graph_text),
            )
        )
        for idx, row in enumerate(cards[start:end], start=start):
            style = (
                f"bold {THEME.selected_fg} on {THEME.selected_bg}" if idx == selected_index else ""
            )
            estimate = _context_card_token_estimate(
                row,
                str(row.get("selected_depth") or "")
                or ("summary" if str(row.get("kind") or "") == "segment" else "full"),
            )
            lines.append(
                Text.assemble(
                    Text("> " if idx == selected_index else "  ", style=style),
                    Text(_context_card_marker(row), style=style or _state_color(row.get("state"))),
                    Text(" "),
                    Text(f"{_context_kind_label(row):<5}", style=style),
                    Text(clip(row.get("title") or row.get("card_id"), 18), style=style),
                    Text("  "),
                    _value(tokens(estimate), style if style else THEME.proc_misc),
                )
            )
        if selected:
            lines.extend(_hitl_context_card_detail_lines(state, selected, panel_height))
    if not cards:
        events = [as_dict(row) for row in as_list(context.get("memory_events"))]
        if events:
            lines.append(
                Text(
                    "No cards loaded in this collection. Use j/k on MemoryEvents, then press l to load cards.",
                    style=THEME.warning_fg,
                )
            )
        else:
            lines.append(
                Text(
                    _hitl_memory_empty_message(
                        as_dict(context.get("memory_events_index_state"))
                        or as_dict(context.get("memory_index"))
                    ),
                    style=THEME.warning_fg,
                )
            )
    return _panel(
        Group(*lines),
        title="1 Available Context",
        border_style=THEME.context_box,
        height=panel_height,
    )


def _hitl_memory_event_browser(state: TuiState, context: dict[str, Any]) -> RenderableType:
    events = [as_dict(row) for row in as_list(context.get("memory_events"))]
    index_state = as_dict(context.get("memory_events_index_state")) or as_dict(
        context.get("memory_index")
    )
    header = Text.assemble(
        _label("MemoryEvents"),
        _value(str(index_state.get("state") or "unknown"), _state_color(index_state.get("state"))),
        _muted("  "),
        _value(f"{len(events)} events", THEME.proc_misc if events else THEME.graph_text),
    )
    if not events:
        return Group(header, Text(f"  {_hitl_memory_empty_message(index_state)}", style=THEME.graph_text))

    selected_index = clamp_index(state.selected_memory_event_index, len(events))
    start, end, selected_index = _page_for_selection(len(events), selected_index, 4)
    position = _page_position_hint(start, end, len(events), 4)
    table = Table.grid(expand=True)
    table.add_column(width=1, no_wrap=True)
    table.add_column(ratio=3, min_width=12, overflow="ellipsis", no_wrap=True)
    table.add_column(width=7, overflow="ellipsis", no_wrap=True)
    for idx, row in enumerate(events[start:end], start=start):
        selected = idx == selected_index
        style = f"bold {THEME.selected_fg} on {THEME.selected_bg}" if selected else ""
        loaded_count = integer(row.get("loaded_card_count"))
        loaded = "loaded" if bool(row.get("cards_loaded")) or loaded_count else "lazy"
        table.add_row(
            ">" if selected else " ",
            clip(row.get("event_id") or row.get("summary"), 22),
            loaded,
            style=style,
        )
    return Group(header, _muted(f"  {position}  l load cards"), table)


def _hitl_memory_empty_message(index_state: dict[str, Any]) -> str:
    reason = str(index_state.get("reason") or "")
    state = str(index_state.get("state") or "")
    visible_count = len(as_list(index_state.get("visible_turn_ids")))
    ready_count = len(as_list(index_state.get("ready_event_ids")))
    pending_count = len(as_list(index_state.get("missing_event_turn_ids"))) + len(
        as_list(index_state.get("not_ready_event_ids"))
    )
    messages = {
        "no_visible_history_turns": "No completed prior turns are visible yet; the held request is still open.",
        "run_after_turns_not_met": "Memory starts after enough completed turns are available.",
        "memory_events_missing": "No ready MemoryEvents exist for this session yet.",
        "memory_events_missing_or_not_ready": "MemoryEvents are still being built for visible history.",
        "canonical_turns_missing": "Visible history was detected but has not been written to memory yet.",
        "memory_index_wait_timeout": "Memory indexing did not finish before the HITL timeout.",
        "memory_disabled": "Memory is disabled in the current config.",
        "raw_body_missing": "The original provider payload is unavailable.",
    }
    if reason.startswith("store_missing"):
        return "Memory browsing is unavailable because the store lacks required memory methods."
    message = messages.get(reason) or messages.get(state)
    if message is None:
        message = reason or state or "Memory browser unavailable."
    if visible_count or ready_count or pending_count:
        return (
            f"{message} visible={visible_count} ready={ready_count} pending={pending_count}"
        )
    return message


def _hitl_context_draft_panel(
    context: dict[str, Any],
    *,
    panel_height: int | None = None,
) -> Panel:
    draft = as_dict(context.get("draft"))
    cards = {
        str(card.get("card_id")): as_dict(card) for card in as_list(context.get("available_cards"))
    }
    selections = [as_dict(item) for item in as_list(draft.get("selections"))]
    compile_result = as_dict(context.get("compile_result"))
    budget = as_dict(compile_result.get("budget_estimate"))
    total_tokens = sum(
        _context_selection_token_estimate(cards.get(str(item.get("card_id"))) or {}, item)
        for item in selections
    )
    constraints = as_dict(draft.get("constraints"))
    lines: list[RenderableType] = [
        Text.assemble(
            _label("logical draft"),
            _value(f"{len(selections)} cards", THEME.proc_misc if selections else THEME.graph_text),
            _muted("  selected "),
            _value(tokens(total_tokens), THEME.proc_misc if selections else THEME.graph_text),
        ),
        Text.assemble(
            _label("mode"),
            _value(str(draft.get("mode") or "cache_safe"), THEME.assembly_box),
            _muted("  order "),
            _value(
                "original" if constraints.get("preserve_chronology", True) else "custom",
                THEME.context_box,
            ),
        ),
        Text.assemble(
            _label("safe reserve"),
            _value(tokens(budget.get("minimum_safe_tokens")), THEME.graph_text),
            _muted("  target "),
            _value(tokens(budget.get("target_tokens")), THEME.graph_text),
        ),
    ]
    if selections:
        lines.append(_rule(24))
        for index, item in enumerate(selections[:8], start=1):
            card = cards.get(str(item.get("card_id"))) or {}
            depth = str(item.get("depth") or item.get("representation") or "add")
            estimate = _context_selection_token_estimate(card, item)
            lines.append(
                Text.assemble(
                    _value(f"{index}. ", THEME.proc_misc),
                    _value(clip(card.get("title") or item.get("card_id"), 34), THEME.main_fg),
                    _muted("  "),
                    _value(depth, THEME.context_box),
                    _muted("  "),
                    _value(tokens(estimate), THEME.graph_text),
                )
            )
    else:
        lines.append(
            Text("Draft is empty. Add cards from Available Context.", style=THEME.graph_text)
        )
    return _panel(
        Group(*lines),
        title="2 Context Draft",
        border_style=THEME.assembly_box,
        height=panel_height,
    )


def _hitl_compile_preview_panel(
    context: dict[str, Any],
    *,
    panel_height: int | None = None,
) -> Panel:
    compile_result = as_dict(context.get("compile_result"))
    budget = as_dict(compile_result.get("budget_estimate"))
    cache = as_dict(compile_result.get("cache_impact"))
    token_summary = as_dict(compile_result.get("token_summary"))
    hints = [as_dict(hint) for hint in as_list(compile_result.get("hints"))]
    timeline = [as_dict(item) for item in as_list(compile_result.get("physical_timeline"))]
    target_tokens = integer(budget.get("target_tokens"))
    compiled_tokens = integer(token_summary.get("compiled_tokens"))
    ratio = compiled_tokens / target_tokens if target_tokens else 0
    lines: list[RenderableType] = [
        Text.assemble(
            _label("compiler"),
            badge(compile_result.get("status")),
            _muted("  cache "),
            _value(str(cache.get("risk") or "safe"), THEME.proc_misc),
        ),
        Text.assemble(
            _label("budget"),
            _value(tokens(compiled_tokens), THEME.main_fg),
            _muted(" / "),
            _value(tokens(target_tokens), THEME.graph_text),
        ),
        meter(ratio, width=16),
        Text.assemble(
            _label("remaining"),
            _value(tokens(budget.get("remaining_tokens")), THEME.proc_misc),
            _muted("  overflow "),
            _value(
                tokens(budget.get("overflow_tokens")),
                THEME.warning_fg if integer(budget.get("overflow_tokens")) else THEME.graph_text,
            ),
        ),
        Text.assemble(
            _label("cache frontier"),
            _value(tokens(cache.get("frontier_position")), THEME.graph_text),
            _muted("  invalidated "),
            _value(tokens(cache.get("invalidated_cached_tokens")), THEME.graph_text),
        ),
        _rule(24),
        _muted("physical order"),
    ]
    for index, entry in enumerate(timeline[:5], start=1):
        lines.append(
            Text.assemble(
                _value(f"{index}. ", THEME.proc_misc),
                _value(clip(entry.get("label"), 24), THEME.main_fg),
                _muted("  "),
                _value(clip(entry.get("placement"), 20), THEME.context_box),
                _muted("  "),
                _value(tokens(entry.get("token_estimate")), THEME.graph_text),
            )
        )
    if hints:
        lines.append(_rule(24))
        lines.append(_muted("compiler hints"))
        for hint in hints[:5]:
            lines.append(
                Text.assemble(
                    _value(str(hint.get("code") or ""), _state_color(hint.get("severity"))),
                    _muted("  "),
                    _muted(clip(hint.get("message"), 56)),
                )
            )
    else:
        lines.append(Text("No compiler hints.", style=THEME.graph_text))
    return _panel(
        Group(*lines),
        title="3 Compile Preview",
        border_style=THEME.proc_misc,
        height=panel_height,
    )


def _single_line(value: object) -> str:
    return " ".join(str(value or "").split())


def _hitl_context_card_detail_lines(
    state: TuiState,
    card: dict[str, Any],
    panel_height: int | None,
) -> list[RenderableType]:
    metadata = as_dict(card.get("metadata"))
    card_id = str(card.get("card_id") or "")
    expanded = card_id in state.expanded_context_cards
    detail_text = str(card.get("text_full") or card.get("text_preview") or card.get("title") or "")
    wrapped = _wrapped_detail_lines(detail_text, width=54)
    limit = _context_card_detail_line_limit(panel_height, expanded)
    clipped = len(wrapped) > limit
    visible = wrapped[:limit] if clipped else wrapped
    kind_label = _context_kind_label(card)
    type_value = _context_card_type_value(card, metadata)
    confidence = metadata.get("confidence")
    confidence_text = f"{float(confidence):.2f}" if isinstance(confidence, int | float) else "n/a"
    detail_state = "expanded" if expanded else "detail"
    action_hint = "Esc close" if expanded else "e detail" if clipped else ""

    lines: list[RenderableType] = [
        _rule(24),
        Text.assemble(
            _label(kind_label.lower()),
            _value(clip(card.get("title") or card_id, 36), THEME.main_fg),
            _muted("  "),
            _value(detail_state, THEME.context_box),
            _muted("  " if action_hint else ""),
            _value(action_hint, THEME.graph_text) if action_hint else Text(""),
        ),
        Text.assemble(
            _label("type"),
            _value(type_value, THEME.proc_misc),
            *(
                (
                    _muted("  confidence "),
                    _value(confidence_text, THEME.graph_text),
                )
                if str(card.get("kind") or "") == "fact"
                else ()
            ),
            _muted("  source "),
            _value(str(len(as_list(card.get("source_refs")))), THEME.graph_text),
        ),
    ]
    if str(card.get("kind") or "") == "segment":
        boundary_confidence = metadata.get("boundary_confidence")
        boundary_text = (
            f"{float(boundary_confidence):.2f}"
            if isinstance(boundary_confidence, int | float)
            else "n/a"
        )
        lines.append(
            Text.assemble(
                _label("segment"),
                _value(str(metadata.get("segment_status") or "committed"), THEME.context_box),
                _muted("  boundary "),
                _value(boundary_text, THEME.graph_text),
                _muted("  thread "),
                _value(str(metadata.get("thread_id") or "none"), THEME.graph_text),
            )
        )
    for line in visible:
        lines.append(Text(line, style=THEME.graph_text))
    if clipped:
        lines.append(
            _muted(
                "e opens full card detail"
                if not expanded
                else "card is longer than the visible terminal area"
            )
        )
    elif expanded:
        lines.append(_muted("e collapse"))
    return lines


def _context_card_detail_line_limit(panel_height: int | None, expanded: bool) -> int:
    if panel_height is None:
        return 14 if expanded else 8
    reserved_lines = 12 if expanded else 17
    return max(4, panel_height - reserved_lines)


def _context_card_type_value(card: dict[str, Any], metadata: dict[str, Any]) -> str:
    kind = str(card.get("kind") or "")
    if kind == "fact":
        return str(metadata.get("fact_type") or metadata.get("trust_level") or "fact")
    if kind == "segment":
        summary_status = str(card.get("summary_status") or "summary")
        segment_status = str(metadata.get("segment_status") or "")
        return f"{summary_status}/{segment_status}" if segment_status else summary_status
    if kind == "tool_cluster":
        tool_cluster = as_dict(metadata.get("tool_cluster"))
        return str(tool_cluster.get("tool_name") or "tool_cluster")
    if kind == "source_span":
        return str(metadata.get("json_path") or "source")
    return kind or "card"


def _wrapped_detail_lines(value: object, *, width: int) -> list[str]:
    raw = str(value or "").strip()
    if not raw:
        return ["No fact text available."]
    lines: list[str] = []
    for paragraph in raw.splitlines():
        if not paragraph.strip():
            lines.append("")
            continue
        lines.extend(
            textwrap.wrap(
                paragraph.strip(),
                width=width,
                break_long_words=True,
                break_on_hyphens=False,
            )
            or [paragraph.strip()]
        )
    return lines


def _context_kind_label(card: dict[str, Any]) -> str:
    kind = str(card.get("kind") or "")
    labels = {
        "fact": "Fact",
        "segment": "Summary",
        "tool_cluster": "Tool",
        "source_span": "Source",
    }
    return labels.get(kind, kind or "Card")


def _context_card_marker(card: dict[str, Any]) -> str:
    metadata = as_dict(card.get("metadata"))
    summary_status = str(card.get("summary_status") or "")
    if metadata.get("warning") or any(
        word in summary_status for word in ("fallback", "failed", "missing", "error")
    ):
        return "[!]"
    state = str(card.get("state") or "")
    if state == "loaded":
        return "[+]"
    if state in {"required", "selected"}:
        return "[*]"
    if state in {"removed", "unloaded", "omitted"}:
        return "[-]"
    return "[ ]"


def _context_card_options(card: dict[str, Any]) -> str:
    depths = [str(item) for item in as_list(card.get("available_depths")) if item]
    if not depths:
        depths = [
            str(item)
            for item in as_list(as_dict(card.get("metadata")).get("available_depths"))
            if item
        ]
    if depths:
        return "/".join(depths)
    options = [str(item) for item in as_list(card.get("representation_options")) if item]
    if not options:
        return "add"
    return "/".join(options)


def _context_selection_token_estimate(card: dict[str, Any], selection: dict[str, Any]) -> int:
    if str(selection.get("action") or "add") == "remove":
        return 0
    depth = str(selection.get("depth") or selection.get("representation") or "")
    if not depth or depth == "add":
        depth = str(card.get("selected_depth") or "") or (
            "summary" if str(card.get("kind") or "") == "segment" else "full"
        )
    return _context_card_token_estimate(card, depth)


def _context_card_token_estimate(card: dict[str, Any], representation: str) -> int:
    if representation in {"remove", "omit"}:
        return 0
    costs = as_dict(card.get("token_cost_by_depth")) or as_dict(
        as_dict(card.get("metadata")).get("token_cost_by_depth")
    )
    if representation in costs:
        return integer(costs.get(representation))
    full = integer(card.get("tokens_full"))
    summary = integer(card.get("tokens_summary"))
    if representation == "summary":
        return summary or full
    if representation == "full":
        return full or summary
    return full or summary


def _global_context_map_line(context: dict[str, Any]) -> Text:
    global_map = as_dict(context.get("global_map"))
    physical = as_dict(global_map.get("physical"))
    return Text.assemble(
        _label("Global Context Map"),
        _value(str(global_map.get("provider_format") or "unknown"), THEME.main_fg),
        _muted(" / "),
        _value(clip(global_map.get("model"), 18), THEME.graph_text),
        _muted("  physical "),
        _value(str(physical.get("manifest_insertion") or "none"), THEME.context_box),
    )


def _hitl_decision_panel(review: dict[str, Any]) -> Panel:
    actions = as_dict(review.get("actions"))
    can_apply = actions.get("can_apply", True)
    can_auto = actions.get("can_use_auto", True)
    can_original = actions.get("can_fallback_transparent", True)
    pieces = [
        _action_choice("Enter", "release draft", can_apply, THEME.proc_misc),
        Text("  "),
        _action_choice("u", "auto", can_auto, THEME.assembly_box),
        Text("  "),
        _action_choice("x", "original", can_original, THEME.warning_fg),
    ]
    return _panel(
        Text.assemble(*pieces),
        title="decision",
        border_style=THEME.assembly_box,
    )


def _action_choice(key: str, label: str, enabled: object, color: str) -> Text:
    style = f"bold {color}" if enabled else THEME.inactive_fg
    text = Text(f"{key} ", style=style)
    text.append(label, style=style if enabled else THEME.inactive_fg)
    return text


def _hitl_blocks_table(state: TuiState) -> Table:
    table = Table(box=box.SIMPLE, expand=True)
    table.add_column("", width=1)
    table.add_column("block", ratio=2, min_width=18, overflow="ellipsis", no_wrap=True)
    table.add_column("flags", width=5, no_wrap=True)
    table.add_column("draft", width=8, no_wrap=True)
    table.add_column("tokens", width=7, justify="right", no_wrap=True)
    table.add_column("summary", width=16, overflow="ellipsis", no_wrap=True)
    table.add_column("risk", width=12, overflow="ellipsis", no_wrap=True)
    table.add_column("gist", ratio=3, overflow="ellipsis", no_wrap=True)
    blocks = state.hitl_blocks()
    start, end, selected = _page_for_selection(
        len(blocks), state.selected_block_index, HITL_BLOCK_PAGE_SIZE
    )
    for idx, row in enumerate(blocks[start:end], start=start):
        effective = state.effective_block_depth(row)
        style = f"bold {THEME.selected_fg} on {THEME.selected_bg}" if idx == selected else ""
        table.add_row(
            ">" if idx == selected else " ",
            _hitl_block_label(state, row),
            state.hitl_block_flags(row),
            effective,
            tokens(row.get("tokens")),
            str(row.get("summary_status") or row.get("status") or ""),
            str(row.get("cache_risk", "")),
            clip(row.get("gist"), 72),
            style=style,
        )
    if not blocks:
        table.add_row("", "no pending blocks", "", "", "", "", "", "")
    table.caption = _page_position_hint(start, end, len(blocks), HITL_BLOCK_PAGE_SIZE)
    return table


def _block_detail_panel(state: TuiState) -> Panel:
    detail = as_dict(state.snapshot_data.get("block_detail"))
    selected = _selected_hitl_block_row(state)
    costs = as_dict(selected.get("token_cost_by_depth")) or as_dict(
        detail.get("token_cost_by_depth")
    )
    selected_depth = state.effective_block_depth(selected)
    title = detail.get("title") or selected.get("title") or detail.get("block_id")
    gist = selected.get("gist") or detail.get("gist") or detail.get("rationale") or ""
    summary_error = selected.get("summary_error") or detail.get("summary_error")
    available = as_list(selected.get("available_depths")) or as_list(detail.get("available_depths"))
    child_count = integer(selected.get("child_count"))
    atom_count = len(as_list(selected.get("resolved_atom_ids")))
    summary_artifacts = as_list(detail.get("summary_artifacts"))
    semantic_candidates = as_list(detail.get("semantic_candidates"))
    semantic_blocks = as_list(detail.get("confirmed_semantic_blocks"))
    draft = state.active_draft()
    rejected = as_dict(draft.rejected_action) if draft is not None else {}
    lines = [
        Text.assemble(
            _label("block"),
            _value(clip(title, 42)),
            _muted("  depth "),
            _value(selected_depth or "full", THEME.assembly_box),
        ),
        Text.assemble(
            _label("summary"),
            badge(
                selected.get("summary_status")
                or selected.get("status")
                or detail.get("summary_status")
            ),
            _muted("  cache "),
            badge(selected.get("cache_risk") or detail.get("cache_risk")),
        ),
        Text.assemble(
            _label("flags"),
            _value(
                "protected" if selected.get("protected") or detail.get("protected") else "editable",
                _state_color(
                    "protected" if selected.get("protected") or detail.get("protected") else "ok"
                ),
            ),
            _muted("  refs "),
            _value(
                str(
                    len(as_list(selected.get("source_refs")) or as_list(detail.get("source_refs")))
                ),
                THEME.graph_text,
            ),
            _muted("  atoms "),
            _value(str(atom_count or 1), THEME.graph_text),
        ),
        Text.assemble(_label("gist"), _value(clip(gist, 110), THEME.main_fg)),
        Text(
            "available " + ", ".join(str(depth) for depth in available or ["unknown"]),
            style=THEME.graph_text,
        ),
        Text(
            "cost " + " ".join(f"{key}:{tokens(value)}" for key, value in sorted(costs.items())),
            style=THEME.graph_text,
        ),
        Text.assemble(
            _label("feedback"),
            _value(f"{len(summary_artifacts)} summaries", THEME.graph_text),
            _muted("  cand "),
            _value(
                str(len(semantic_candidates)),
                THEME.warning_fg if semantic_candidates else THEME.graph_text,
            ),
            _muted("  sem "),
            _value(
                str(len(semantic_blocks)), THEME.proc_misc if semantic_blocks else THEME.graph_text
            ),
        ),
    ]
    if summary_error:
        lines.append(
            Text.assemble(
                _label("error"),
                _value(clip(summary_error, 110), THEME.warning_fg),
            )
        )
    if child_count:
        state_text = (
            "expanded" if _block_id(selected) in state.expanded_hitl_blocks else "collapsed"
        )
        lines.append(
            Text.assemble(
                _label("children"),
                _value(f"{child_count} {state_text}", THEME.graph_text),
            )
        )
    if rejected:
        lines.append(
            Text.assemble(
                _label("rejected"),
                _value(
                    f"{rejected.get('requested_depth')} {rejected.get('code')}",
                    THEME.warning_fg,
                ),
            )
        )
    return _panel(Group(*lines), title="selected block", border_style=THEME.context_box)


def _block_diff_panel(state: TuiState) -> Panel:
    selected = _selected_hitl_block_row(state)
    detail = as_dict(state.snapshot_data.get("block_detail"))
    before_depth = _base_depth_for_diff(state, selected)
    after_depth = state.effective_block_depth(selected)
    costs = as_dict(selected.get("token_cost_by_depth")) or as_dict(
        detail.get("token_cost_by_depth")
    )
    before_tokens = _diff_depth_tokens(costs, before_depth, selected.get("tokens"))
    after_tokens = _diff_depth_tokens(costs, after_depth, selected.get("tokens"))
    before_text = _text_for_depth(selected, detail, before_depth)
    after_text = _text_for_depth(selected, detail, after_depth)
    delta = after_tokens - before_tokens
    delta_style = THEME.proc_misc if delta <= 0 else THEME.warning_fg
    lines = [
        Text.assemble(
            _label("change"),
            _value(f"{before_depth} -> {after_depth}", THEME.assembly_box),
            _muted("  tokens "),
            tokens(before_tokens),
            _muted(" -> "),
            tokens(after_tokens),
            _muted("  delta "),
            _value(f"{delta:+d}", delta_style),
        ),
        _diff_text(before_text, after_text),
    ]
    return _panel(Group(*lines), title="block diff", border_style=THEME.compression_box)


def _block_diff_visible(state: TuiState) -> bool:
    selected = _selected_hitl_block_row(state)
    if not selected:
        return False
    before_depth = _base_depth_for_diff(state, selected)
    after_depth = state.effective_block_depth(selected)
    return before_depth != after_depth


def _base_depth_for_diff(state: TuiState, block: dict[str, Any]) -> str:
    draft = state.active_draft()
    atom_ids = _resolved_atom_ids(block)
    if draft is not None and atom_ids:
        depths = {
            draft.base_depth_by_block.get(atom_id, _base_depth(block)) for atom_id in atom_ids
        }
        if len(depths) == 1:
            return next(iter(depths))
        return "mixed"
    return _base_depth(block)


def _diff_depth_tokens(costs: dict[str, Any], depth: str, fallback: object) -> int:
    if depth == "mixed":
        return integer(fallback)
    value = costs.get(depth)
    if value is None and depth == "omit":
        return 0
    if value is None:
        value = costs.get("full", fallback)
    return integer(value)


def _text_for_depth(block: dict[str, Any], detail: dict[str, Any], depth: str) -> str:
    if depth == "mixed":
        return "Mixed depth selection. Expand the episode to inspect per-atom changes."
    depth_texts = as_dict(detail.get("depth_texts"))
    raw = depth_texts.get(depth)
    if isinstance(raw, str) and raw.strip():
        return raw
    if depth == "full":
        return str(
            detail.get("source_text")
            or block.get("source_text")
            or block.get("gist")
            or detail.get("gist")
            or ""
        )
    if depth == "summary":
        summary = _summary_text_for_display(detail)
        return f"[ctxpress summary]\n{summary}" if summary else "[summary unavailable]"
    if depth == "preview":
        return str(block.get("gist") or detail.get("gist") or "[preview unavailable]")
    if depth == "metadata":
        return (
            f"[ctxpress metadata: block={_block_id(block) or detail.get('block_id')}, "
            f"kind={block.get('kind') or detail.get('kind')}, tokens={block.get('tokens') or 0}]"
        )
    if depth == "stub":
        return f"[ctxpress stub: block={_block_id(block) or detail.get('block_id')}]"
    if depth == "omit":
        return "[omitted from provider payload]"
    return ""


def _summary_text_for_display(detail: dict[str, Any]) -> str:
    artifacts = as_list(detail.get("summary_artifacts"))
    for artifact in artifacts:
        row = as_dict(artifact)
        text_value = str(row.get("summary_text") or "").strip()
        if text_value:
            return text_value
    return str(detail.get("summary_text") or "").strip()


def _diff_text(before: str, after: str) -> Text:
    before = before.strip()
    after = after.strip()
    if before == after:
        return Text("unchanged", style=THEME.graph_text)
    output = Text()
    for line in _snippet_lines(before, 4):
        output.append("- ", style=THEME.hi_fg)
        output.append(clip(line, 112), style=THEME.hi_fg)
        output.append("\n")
    for line in _snippet_lines(after, 4):
        output.append("+ ", style=THEME.proc_misc)
        output.append(clip(line, 112), style=THEME.proc_misc)
        output.append("\n")
    return output


def _snippet_lines(value: str, limit: int) -> list[str]:
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    if not lines:
        return ["[empty]"]
    if len(lines) <= limit:
        return lines
    return [*lines[: limit - 1], f"... {len(lines) - limit + 1} more lines"]


def _action_preview_panel(state: TuiState) -> Panel:
    draft = state.active_draft()
    if draft is not None and draft.last_preview is not None:
        preview = draft.last_preview
        changed = as_list(preview.get("changed_atoms"))
        lines = [
            Text.assemble(
                _label("draft"),
                badge(preview.get("status") or "ok"),
                _muted("  saved "),
                tokens(preview.get("estimated_tokens_saved")),
            ),
            Text.assemble(
                _label("tokens"),
                tokens(preview.get("original_tokens")),
                _muted(" -> "),
                tokens(preview.get("rewritten_tokens")),
            ),
            Text.assemble(
                _label("changed"),
                _value(clip(", ".join(str(item) for item in changed) or "none", 86)),
            ),
        ]
        return _panel(Group(*lines), title="draft preview", border_style=THEME.compression_box)

    preview_root = as_dict(state.snapshot_data.get("action_preview"))
    preview = as_dict(preview_root.get("preview"))
    lines = [
        Text.assemble(
            _label("omit"),
            badge(preview.get("status")),
            _muted("  code "),
            badge(preview.get("code")),
        ),
        Text.assemble(
            _label("depth"),
            text(preview.get("requested_depth"), "none"),
            _muted(" -> "),
            text(preview.get("effective_depth"), "none"),
        ),
        Text.assemble(
            _label("tokens"),
            tokens(preview.get("tokens_before")),
            _muted(" -> "),
            tokens(preview.get("tokens_after")),
            _muted("  saved "),
            tokens(preview.get("estimated_tokens_saved")),
        ),
        Text.assemble(
            _label("notes"),
            _value(
                clip(", ".join(str(x) for x in as_list(preview.get("warnings"))) or "none", 80),
                _state_color(preview.get("code")),
            ),
        ),
    ]
    return _panel(Group(*lines), title="omit preview", border_style=THEME.compression_box)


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
                "Keys: j/k conversations or inspector blocks, ,/. turns, j/k blocks in HITL, tab screen, "
                "w/b/r/a/p inspector views, e expand/block detail, Space/f/s/v/m/t edit depth, "
                "PgUp/PgDn page HITL blocks/cards, d full diff, g full gist, m full messages, t full tree, "
                "z/n Context IDE collections, f full raw, o omit, p pin, P preview, Enter release or expand block, "
                "E edit summary, C confirm candidate, R reject candidate, "
                "W save recipe, S stage, A apply staged, D discard staged, h toggle hold-next, u use-auto, "
                "x fallback-transparent, / filter."
            ),
            title="help",
            border_style=THEME.title,
        )
    if state.overlay == "summary_edit" and state.summary_edit is not None:
        edit = state.summary_edit
        return _panel(
            Text.assemble(
                "block ",
                badge(edit.block_id),
                "\n",
                clip(edit.text, 180),
                "\nEnter save  Esc cancel",
            ),
            title="edit summary",
            border_style=THEME.compression_box,
        )
    if state.overlay == "inspector_detail" and state.inspector_detail_overlay is not None:
        return _inspector_detail_overlay(state)
    if state.overlay == "hitl_diff" and state.hitl_diff_overlay is not None:
        return _hitl_diff_overlay(state)
    if state.overlay == "context_card_detail" and state.context_card_overlay is not None:
        return _context_card_detail_overlay(state)
    if state.overlay == "auto_assembly_detail" and state.auto_assembly_detail_overlay is not None:
        return _auto_assembly_detail_overlay(state)
    if state.overlay == "filter":
        return _panel(
            Text(f"filter: {state.filter_text}"),
            title="filter",
            border_style=THEME.warning_fg,
        )
    if state.overlay == "view":
        return _panel(
            Text(
                "Screens: overview, inspector, hitl. Inspector views: wire, blocks, rewrite, payload, diff, pipeline."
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


def _panel(
    renderable: RenderableType,
    *,
    title: str,
    border_style: str,
    height: int | None = None,
) -> Panel:
    return Panel(
        renderable,
        box=box.ROUNDED,
        title=title,
        title_align="left",
        border_style=border_style,
        style=APP_STYLE,
        padding=(0, 1),
        height=height,
    )


def _selected_request_row(state: TuiState, rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {}
    return rows[min(state.selected_request_index, len(rows) - 1)]


def _selected_hitl_block_row(state: TuiState) -> dict[str, Any]:
    blocks = state.hitl_blocks()
    if not blocks:
        return {}
    return blocks[min(state.selected_block_index, len(blocks) - 1)]


def _selected_inspector_overlay_block(state: TuiState) -> dict[str, Any]:
    detail = state.inspector_detail_overlay
    if detail is None:
        return {}
    for block in state.inspector_blocks():
        row = as_dict(block)
        if _block_id(row) == detail.block_id:
            return row
    return state.selected_inspector_block()


def _inspector_detail_overlay(state: TuiState) -> Panel:
    detail = state.inspector_detail_overlay
    kind = detail.kind if detail is not None else "detail"
    if kind == "raw":
        row: dict[str, Any] = {}
        block_id = detail.block_id if detail is not None else "raw"
        lines = _inspector_full_raw_lines(as_dict(state.snapshot_data.get("inspector")))
        visible_lines = 13
    else:
        row = _selected_inspector_overlay_block(state)
        block_id = _block_id(row) or (detail.block_id if detail is not None else "")
        visible_lines = 9
    if kind == "messages":
        lines = _inspector_full_messages_lines(row)
    elif kind == "tree":
        lines = _inspector_full_tree_lines(row)
    elif kind == "gist":
        lines = _inspector_full_gist_lines(row)
    elif kind != "raw":
        lines = [("no detail", THEME.warning_fg)]
    body, start, end = _scrollable_overlay_text(
        lines,
        detail.scroll if detail is not None else 0,
        visible_lines=visible_lines,
    )
    if detail is not None:
        detail.scroll = start
    body.append("j/k scroll  PgUp/PgDn page  Esc close", style=THEME.graph_text)
    return _panel(
        body,
        title=f"full {kind} {clip(block_id, 32)} {start + 1}-{end}/{max(1, len(lines))}",
        border_style=THEME.assembly_box,
    )


def _hitl_diff_overlay(state: TuiState) -> Panel:
    overlay = state.hitl_diff_overlay
    block = _hitl_block_for_overlay(state, overlay.block_id if overlay is not None else "")
    detail = as_dict(state.snapshot_data.get("block_detail"))
    before_depth = _base_depth_for_diff(state, block)
    after_depth = state.effective_block_depth(block)
    costs = as_dict(block.get("token_cost_by_depth")) or as_dict(detail.get("token_cost_by_depth"))
    before_tokens = _diff_depth_tokens(costs, before_depth, block.get("tokens"))
    after_tokens = _diff_depth_tokens(costs, after_depth, block.get("tokens"))
    before_text = _text_for_depth(block, detail, before_depth)
    after_text = _text_for_depth(block, detail, after_depth)
    before_lines = before_text.splitlines() or [""]
    after_lines = after_text.splitlines() or [""]
    total_lines = max(len(before_lines), len(after_lines), 1)
    visible_lines = 10
    scroll = overlay.scroll if overlay is not None else 0
    start = 0 if total_lines <= visible_lines else max(0, min(scroll, total_lines - visible_lines))
    end = min(total_lines, start + visible_lines)
    if overlay is not None:
        overlay.scroll = start
    header = Text.assemble(
        _label("change"),
        _value(f"{before_depth} -> {after_depth}", THEME.assembly_box),
        _muted("  tokens "),
        tokens(before_tokens),
        _muted(" -> "),
        tokens(after_tokens),
        _muted("  delta "),
        _value(
            f"{after_tokens - before_tokens:+d}",
            THEME.proc_misc if after_tokens <= before_tokens else THEME.warning_fg,
        ),
    )
    hints = Text()
    if total_lines > visible_lines:
        if start > 0:
            hints.append("^ more above  ", style=THEME.warning_fg)
        if end < total_lines:
            hints.append("v more below  ", style=THEME.warning_fg)
    hints.append("j/k scroll  PgUp/PgDn page  Esc close", style=THEME.graph_text)
    body = Group(
        header,
        _side_by_side_diff_table(
            before_depth,
            after_depth,
            before_lines,
            after_lines,
            start=start,
            end=end,
        ),
        hints,
    )
    return _panel(
        body,
        title=f"full block diff {clip(_block_id(block), 32)} {start + 1}-{end}/{total_lines}",
        border_style=THEME.compression_box,
    )


def _context_card_detail_overlay(state: TuiState) -> Panel:
    overlay = state.context_card_overlay
    card = _context_card_for_overlay(state, overlay.card_id if overlay is not None else "")
    metadata = as_dict(card.get("metadata"))
    card_id = str(card.get("card_id") or "")
    detail_text = str(card.get("text_full") or card.get("text_preview") or card.get("title") or "")
    detail_lines = [
        (line, THEME.main_fg)
        for line in _wrapped_detail_lines(detail_text, width=112)
        if line or detail_text
    ]
    if not detail_lines:
        detail_lines = [("No card text available.", THEME.warning_fg)]
    visible_lines = 10
    body, start, end = _scrollable_overlay_text(
        detail_lines,
        overlay.scroll if overlay is not None else 0,
        visible_lines=visible_lines,
    )
    if overlay is not None:
        overlay.scroll = start
    confidence = metadata.get("confidence")
    confidence_text = f"{float(confidence):.2f}" if isinstance(confidence, int | float) else "n/a"
    kind_label = _context_kind_label(card).lower()
    header = Text.assemble(
        _label(kind_label),
        _value(clip(card.get("title") or card_id, 48), THEME.main_fg),
        _muted("  type "),
        _value(_context_card_type_value(card, metadata), THEME.proc_misc),
        *(
            (
                _muted("  confidence "),
                _value(confidence_text, THEME.graph_text),
            )
            if str(card.get("kind") or "") == "fact"
            else ()
        ),
        _muted("  refs "),
        _value(str(len(as_list(card.get("source_refs")))), THEME.graph_text),
    )
    body.append("j/k scroll  PgUp/PgDn page  Esc close", style=THEME.graph_text)
    return _panel(
        Group(header, body),
        title=f"full {kind_label} {clip(card_id, 36)} {start + 1}-{end}/{max(1, len(detail_lines))}",
        border_style=THEME.context_box,
    )


def _auto_assembly_detail_overlay(state: TuiState) -> Panel:
    overlay = state.auto_assembly_detail_overlay
    row_key = overlay.row_key if overlay is not None else ""
    row = _auto_assembly_row_for_overlay(state, row_key)
    row_type = str(row.get("row_type") or "section")
    title = str(row.get("label") or row.get("title") or row.get("card_id") or row_key)
    lines = _auto_assembly_detail_lines(row)
    visible_lines = 13
    body, start, end = _scrollable_overlay_text(
        lines,
        overlay.scroll if overlay is not None else 0,
        visible_lines=visible_lines,
    )
    if overlay is not None:
        overlay.scroll = start
    body.append("j/k scroll  PgUp/PgDn page  Esc close", style=THEME.graph_text)
    header = Text.assemble(
        _label(row_type),
        _value(clip(title, 56), THEME.main_fg),
        _muted("  tokens "),
        _value(tokens(row.get("tokens")), THEME.graph_text),
        _muted("  state "),
        _value(str(row.get("state") or row.get("depth") or "selected"), THEME.context_box),
    )
    return _panel(
        Group(header, body),
        title=f"auto assembly detail {start + 1}-{end}/{max(1, len(lines))}",
        border_style=THEME.context_box,
    )


def _auto_assembly_row_for_overlay(state: TuiState, row_key: str) -> dict[str, Any]:
    for row in state.auto_assembly_rows():
        data = as_dict(row)
        if str(data.get("row_key") or "") == row_key:
            return data
    return state.selected_auto_assembly_row()


def _auto_assembly_detail_lines(row: dict[str, Any]) -> list[tuple[str, str]]:
    row_type = str(row.get("row_type") or "")
    if row_type == "card":
        lines: list[tuple[str, str]] = [
            ("· content preview", f"bold {THEME.proc_misc}"),
            *(
                (line, THEME.main_fg)
                for line in _wrapped_detail_lines(
                    row.get("preview") or row.get("title") or "", width=96
                )
            ),
            ("", THEME.main_fg),
            ("· trace", f"bold {THEME.proc_misc}"),
            (f"Current request -> {row.get('path') or 'MemoryEvent'}", THEME.graph_text),
            (f"MemoryEvent: {row.get('event_id') or 'unknown'}", THEME.graph_text),
        ]
        turn_ids = [str(turn_id) for turn_id in as_list(row.get("backing_turn_ids"))]
        if turn_ids:
            lines.append(("Source turns: " + ", ".join(turn_ids), THEME.graph_text))
        source_refs = [str(ref) for ref in as_list(row.get("source_refs"))]
        if source_refs:
            lines.append(("Source refs: " + ", ".join(source_refs[:4]), THEME.graph_text))
        lines.extend(
            [
                ("", THEME.main_fg),
                ("· why selected", f"bold {THEME.proc_misc}"),
                (str(row.get("reason") or "selected by auto assembly"), THEME.main_fg),
                (
                    "Debug details such as retrieval score, hashes, and decision trace are in logs.",
                    THEME.graph_text,
                ),
            ]
        )
        return lines
    return [
        ("· section", f"bold {THEME.proc_misc}"),
        (str(row.get("label") or ""), THEME.main_fg),
        ("", THEME.main_fg),
        ("· placement", f"bold {THEME.proc_misc}"),
        (str(row.get("placement") or "payload"), THEME.graph_text),
        ("", THEME.main_fg),
        ("· summary", f"bold {THEME.proc_misc}"),
        *(
            (line, THEME.main_fg)
            for line in _wrapped_detail_lines(row.get("summary") or "", width=96)
        ),
        ("", THEME.main_fg),
        (
            "This section is summarized here; open payload preview for raw payload text.",
            THEME.graph_text,
        ),
    ]


def _context_card_for_overlay(state: TuiState, card_id: str) -> dict[str, Any]:
    for card in state.context_cards():
        row = as_dict(card)
        if str(row.get("card_id") or "") == card_id:
            return row
    return state.selected_context_card()


def _hitl_block_for_overlay(state: TuiState, block_id: str) -> dict[str, Any]:
    for block in [*state.hitl_blocks(), *state.all_hitl_blocks()]:
        row = as_dict(block)
        if _block_id(row) == block_id:
            return row
    return _selected_hitl_block_row(state)


def _side_by_side_diff_table(
    before_depth: str,
    after_depth: str,
    before_lines: list[str],
    after_lines: list[str],
    *,
    start: int,
    end: int,
) -> Table:
    table = Table(box=box.SIMPLE, expand=True, show_lines=False)
    table.add_column(
        f"original:{before_depth}",
        ratio=1,
        min_width=20,
        overflow="ellipsis",
        no_wrap=True,
    )
    table.add_column(
        f"modified:{after_depth}",
        ratio=1,
        min_width=20,
        overflow="ellipsis",
        no_wrap=True,
    )
    for index in range(start, end):
        table.add_row(
            _diff_cell(index, before_lines, "-", THEME.hi_fg),
            _diff_cell(index, after_lines, "+", THEME.proc_misc),
        )
    return table


def _diff_cell(index: int, lines: list[str], marker: str, style: str) -> Text:
    if index >= len(lines):
        return Text("")
    output = Text()
    output.append(f"{index + 1:>4} {marker} ", style=THEME.graph_text)
    output.append(lines[index] or " ", style=style)
    return output


def _scrollable_overlay_text(
    lines: list[tuple[str, str]], scroll: int, *, visible_lines: int
) -> tuple[Text, int, int]:
    count = len(lines)
    start = 0 if count <= visible_lines else max(0, min(scroll, count - visible_lines))
    end = min(count, start + visible_lines)
    detail = Text()
    for line, style in lines[start:end]:
        detail.append(line + "\n", style=style)
    if count > visible_lines:
        if start > 0:
            detail.append("^ more above\n", style=THEME.warning_fg)
        if end < count:
            detail.append("v more below\n", style=THEME.warning_fg)
    return detail, start, end


def _inspector_full_gist_lines(row: dict[str, Any]) -> list[tuple[str, str]]:
    gist = str(row.get("gist") or "no gist")
    return [
        ("· gist", f"bold {THEME.proc_misc}"),
        *((line, THEME.main_fg) for line in gist.splitlines() or [""]),
    ]


def _inspector_full_raw_lines(inspector: dict[str, Any]) -> list[tuple[str, str]]:
    raw = inspector.get("raw_request")
    if raw is None:
        return [("· raw", f"bold {THEME.proc_misc}"), ("no raw request", THEME.warning_fg)]
    return [
        ("· raw", f"bold {THEME.proc_misc}"),
        *((line, THEME.main_fg) for line in _format_raw_payload(raw).splitlines() or [""]),
    ]


def _format_raw_payload(raw: Any) -> str:
    return json.dumps(raw, ensure_ascii=False, indent=2, sort_keys=True, default=str)


def _stable_payload_string(raw: Any) -> str:
    return json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _inspector_full_messages_lines(row: dict[str, Any]) -> list[tuple[str, str]]:
    lines: list[tuple[str, str]] = []
    spans = [as_dict(span) for span in as_list(row.get("source_span_details"))]
    if not spans:
        return [("· messages", f"bold {THEME.proc_misc}"), ("no message details", THEME.main_fg)]
    for index, span in enumerate(spans):
        if index:
            lines.append(("────────────────────────────────────────", THEME.div_line))
        path = str(span.get("json_path") or "unknown")
        estimate = tokens(span.get("token_estimate"))
        origin = str(span.get("source_text_origin") or "raw")
        origin_hint = f"  {origin}" if origin != "raw" else ""
        lines.append((f"· {path}  {estimate}{origin_hint}", f"bold {THEME.proc_misc}"))
        lines.extend((line, THEME.main_fg) for line in _span_source_text(span).splitlines())
    return lines


def _inspector_full_tree_lines(row: dict[str, Any]) -> list[tuple[str, str]]:
    lines: list[tuple[str, str]] = []
    spans = [as_dict(span) for span in as_list(row.get("source_span_details"))]
    for index, span in enumerate(spans):
        tree_lines = _span_source_tree_lines(span)
        if not tree_lines:
            continue
        if lines:
            lines.append(("────────────────────────────────────────", THEME.div_line))
        path = str(span.get("json_path") or f"source[{index}]")
        lines.append((f"· {path}", f"bold {THEME.proc_misc}"))
        lines.extend((line, THEME.main_fg) for line in tree_lines)
    if not lines:
        return [("· tree", f"bold {THEME.proc_misc}"), ("no source tree", THEME.main_fg)]
    return lines


def _span_source_text(span: dict[str, Any]) -> str:
    text_value = span.get("source_text")
    if text_value is None or text_value == "":
        text_value = span.get("preview")
    text_value = str(text_value or "(empty)")
    return text_value


def _span_source_tree_lines(span: dict[str, Any]) -> list[str]:
    roots = [as_dict(node) for node in as_list(span.get("source_tree"))]
    lines: list[str] = []
    for index, node in enumerate(roots):
        last = index == len(roots) - 1
        lines.extend(_source_tree_node_lines(node, prefix="", last=last))
    return lines


def _source_tree_node_lines(node: dict[str, Any], *, prefix: str, last: bool) -> list[str]:
    label = str(node.get("label") or "node")
    branch = "└─ " if last else "├─ "
    lines = [f"{prefix}{branch}{label}"]
    children = [as_dict(child) for child in as_list(node.get("children"))]
    child_prefix = prefix + ("   " if last else "│  ")
    for index, child in enumerate(children):
        lines.extend(
            _source_tree_node_lines(
                child,
                prefix=child_prefix,
                last=index == len(children) - 1,
            )
        )
    return lines


def _inspector_block_label(row: dict[str, Any], expanded: bool) -> str:
    marker = "-" if expanded else "+"
    label = str(row.get("title") or row.get("kind") or row.get("block_id") or "")
    block_id = _block_id(row)
    if label and block_id and label != block_id:
        return clip(f"{marker} {label} {block_id}", 44)
    return clip(f"{marker} {block_id or label}", 44)


def _inspector_source_summary(row: dict[str, Any]) -> str:
    spans = [as_dict(span) for span in as_list(row.get("source_span_details"))]
    paths = [str(span.get("json_path") or "") for span in spans if span.get("json_path")]
    if paths:
        suffix = f" +{len(paths) - 3}" if len(paths) > 3 else ""
        return clip(", ".join(paths[:3]) + suffix, 54)
    span_ids = [str(span_id) for span_id in as_list(row.get("source_spans")) if str(span_id)]
    if span_ids:
        suffix = f" +{len(span_ids) - 2}" if len(span_ids) > 2 else ""
        return clip(", ".join(span_ids[:2]) + suffix, 54)
    refs = [str(ref_id) for ref_id in as_list(row.get("wire_refs")) if str(ref_id)]
    return clip(", ".join(refs[:2]) or "no source spans", 54)


def _inspector_block_detail(row: dict[str, Any]) -> Text:
    detail = Text()
    sections: list[tuple[str, list[str], str]] = []
    gist = str(row.get("gist") or "")
    if gist:
        sections.append(("gist", [_detail_preview_text(gist)], "g full" if len(gist) > 260 else ""))
    atom_ids = [
        str(atom_id)
        for atom_id in (as_list(row.get("resolved_atom_ids")) or as_list(row.get("atom_ids")))
        if str(atom_id)
    ]
    if atom_ids:
        suffix = f" +{len(atom_ids) - 4}" if len(atom_ids) > 4 else ""
        sections.append(("atoms", [clip(", ".join(atom_ids[:4]) + suffix, 110)], ""))
    refs = [as_dict(ref) for ref in as_list(row.get("source_ref_details"))]
    if refs:
        ref_labels = [
            str(ref.get("source_kind") or ref.get("source_ref_id") or "")
            for ref in refs[:3]
            if ref.get("source_kind") or ref.get("source_ref_id")
        ]
        if ref_labels:
            sections.append(("refs", [clip(", ".join(ref_labels), 110)], ""))
    spans = [as_dict(span) for span in as_list(row.get("source_span_details"))]
    if spans:
        tree_lines = []
        for span in spans:
            path = str(span.get("json_path") or "unknown")
            span_tree_lines = _span_source_tree_lines(span)
            if span_tree_lines:
                tree_lines.append(path)
                tree_lines.extend(span_tree_lines)
        if tree_lines:
            sections.append(("tree", _inline_tree_lines(tree_lines), "t full"))
        message_lines = []
        has_long_messages = len(spans) > 6
        for span in spans[:6]:
            path = str(span.get("json_path") or "unknown")
            estimate = tokens(span.get("token_estimate"))
            source_text = _span_source_text(span)
            has_long_messages = has_long_messages or len(source_text) > 260
            message_lines.append(f"{path}  {estimate}\n{_detail_preview_text(source_text)}")
        if len(spans) > 6:
            message_lines.append(f"... +{len(spans) - 6} more")
        sections.append(("messages", message_lines, "m full" if has_long_messages else ""))
    elif as_list(row.get("source_spans")):
        sections.append(
            (
                "source_spans",
                [
                    clip(
                        ", ".join(str(span_id) for span_id in as_list(row.get("source_spans"))), 110
                    )
                ],
                "",
            )
        )
    if not sections:
        sections.append(("details", ["no source details"], ""))
    for index, (title, lines, hint) in enumerate(sections):
        _append_inspector_detail_section(detail, title, lines, hint=hint, first=index == 0)
    return detail


def _detail_preview_text(value: str) -> str:
    return value if len(value) <= 260 else clip(value, 260)


def _inline_tree_lines(lines: list[str], limit: int = 4) -> list[str]:
    if len(lines) <= limit:
        return lines
    return [*lines[:limit], f"... +{len(lines) - limit} more"]


def _append_inspector_detail_section(
    detail: Text, title: str, lines: list[str], *, hint: str = "", first: bool
) -> None:
    if not first:
        detail.append("────────────────────────────────────────\n", style=THEME.div_line)
    detail.append(f"· {title}", style=f"bold {THEME.proc_misc}")
    if hint:
        detail.append(f"  {hint}", style=THEME.warning_fg)
    detail.append("\n")
    for line in lines:
        detail.append(f"{line}\n", style=THEME.main_fg)


def _hitl_block_label(state: TuiState, row: dict[str, Any]) -> str:
    title = clip(row.get("title") or row.get("block_id"), 36)
    if row.get("parent_block_id"):
        return clip("  " + title, 36)
    if as_list(row.get("children")):
        marker = "-" if _block_id(row) in state.expanded_hitl_blocks else "+"
        return clip(f"{marker} {title}", 36)
    return title


def _block_id(row: dict[str, Any]) -> str:
    return str(row.get("block_id") or "")


def _base_depth(row: dict[str, Any]) -> str:
    return str(row.get("selected_depth") or row.get("depth") or "full")


def _resolved_atom_ids(row: dict[str, Any]) -> list[str]:
    atoms = as_list(row.get("resolved_atom_ids")) or as_list(row.get("atom_ids"))
    if atoms:
        return [str(atom_id) for atom_id in atoms]
    block_id = _block_id(row)
    return [block_id] if block_id else []


def _ratio(numerator: object, denominator: object) -> float:
    try:
        top = float(numerator)
        bottom = float(denominator)
    except (TypeError, ValueError):
        return 0.0
    if bottom <= 0:
        return 0.0
    return max(0.0, min(1.0, top / bottom))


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


def _page_for_selection(count: int, selected_index: int, page_size: int) -> tuple[int, int, int]:
    if count <= 0 or page_size <= 0:
        return 0, 0, -1
    selected = max(0, min(selected_index, count - 1))
    visible_count = min(page_size, count)
    start = (selected // visible_count) * visible_count
    end = min(count, start + visible_count)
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


def _page_position_hint(start: int, end: int, count: int, page_size: int) -> str:
    if count <= 0 or page_size <= 0:
        return "page 0/0  0/0"
    page_count = max(1, (count + page_size - 1) // page_size)
    page = min(page_count, start // page_size + 1)
    return f"page {page}/{page_count}  {_position_hint(start, end, count)}  PgUp/PgDn page"


def _pipeline_page_position_hint(start: int, end: int, count: int, page_size: int) -> str:
    if count <= 0 or page_size <= 0:
        return "page 0/0  0/0"
    page_count = max(1, (count + page_size - 1) // page_size)
    page = min(page_count, start // page_size + 1)
    return f"page {page}/{page_count}  {_position_hint(start, end, count)}  n/N page"
