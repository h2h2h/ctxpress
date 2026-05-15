"""State and action dispatch for the ctxpress TUI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ctxpress.tui.dto import JsonDict, Snapshot, as_dict, as_list
from ctxpress.tui.fixtures import demo_snapshot
from ctxpress.tui.layout import clamp_index


class TuiDataSource(Protocol):
    def snapshot(
        self,
        *,
        selected_request_id: str | None = None,
        selected_block_id: str | None = None,
    ) -> Snapshot: ...

    def perform_action(self, action: str, state: TuiState) -> JsonDict: ...


class DemoDataSource:
    def snapshot(
        self,
        *,
        selected_request_id: str | None = None,
        selected_block_id: str | None = None,
    ) -> Snapshot:
        data = demo_snapshot()
        if selected_request_id:
            data["requests"]["selected_request_id"] = selected_request_id
            for row in data["requests"]["requests"]:
                row["selected"] = row.get("request_id") == selected_request_id
        return data

    def perform_action(self, action: str, state: TuiState) -> JsonDict:
        return {
            "status": "demo",
            "action": action,
            "request_id": state.selected_request_id(),
        }


class LiveDataSource:
    def __init__(self, client) -> None:
        self.client = client

    def snapshot(
        self,
        *,
        selected_request_id: str | None = None,
        selected_block_id: str | None = None,
    ) -> Snapshot:
        return self.client.fetch_snapshot(
            selected_request_id=selected_request_id,
            selected_block_id=selected_block_id,
        )

    def perform_action(self, action: str, state: TuiState) -> JsonDict:
        request_id = state.selected_request_id()
        if not request_id:
            return {"status": "ignored", "code": "no_request"}
        if action == "release":
            return self.client.release(request_id)
        if action == "use_auto":
            return self.client.use_auto(request_id)
        if action in {"fallback_transparent", "cancel"}:
            return self.client.cancel(request_id)
        return {"status": "ignored", "code": "unknown_action", "action": action}


@dataclass
class ConfirmOverlay:
    action: str
    title: str
    message: str


@dataclass
class TuiState:
    demo: bool = False
    base_url: str = ""
    screen: str = "overview"
    inspector_view: str = "wire"
    filter_text: str = ""
    filter_active: bool = False
    overlay: str | None = None
    confirm: ConfirmOverlay | None = None
    selected_request_index: int = 0
    selected_block_index: int = 0
    snapshot_data: Snapshot = field(default_factory=dict)
    status: str = ""
    last_error: str = ""
    should_quit: bool = False

    def refresh(self, source: TuiDataSource) -> None:
        try:
            self.snapshot_data = source.snapshot(
                selected_request_id=self.selected_request_id(),
                selected_block_id=self.selected_block_id(),
            )
            self.last_error = ""
            self._clamp_selection()
        except Exception as exc:
            self.last_error = str(exc)
            errors = self.snapshot_data.setdefault("errors", [])
            if isinstance(errors, list):
                errors.append({"code": "store_unavailable", "message": self.last_error})

    def selected_request_id(self) -> str | None:
        rows = self.visible_requests()
        if not rows:
            value = as_dict(self.snapshot_data.get("requests")).get("selected_request_id")
            return str(value) if value else None
        index = clamp_index(self.selected_request_index, len(rows))
        value = as_dict(rows[index]).get("request_id")
        return str(value) if value else None

    def selected_block_id(self) -> str | None:
        blocks = self.hitl_blocks()
        if not blocks:
            detail = as_dict(self.snapshot_data.get("block_detail"))
            value = detail.get("block_id")
            return str(value) if value else None
        index = clamp_index(self.selected_block_index, len(blocks))
        value = as_dict(blocks[index]).get("block_id")
        return str(value) if value else None

    def visible_requests(self) -> list[JsonDict]:
        raw = as_list(as_dict(self.snapshot_data.get("requests")).get("requests"))
        rows = [as_dict(row) for row in raw]
        if not self.filter_text:
            return rows
        query = self.filter_text.lower()
        return [
            row
            for row in rows
            if query
            in " ".join(
                str(row.get(key, ""))
                for key in ("request_id", "session_id", "client", "state", "model", "summary")
            ).lower()
        ]

    def hitl_blocks(self) -> list[JsonDict]:
        return [
            as_dict(item)
            for item in as_list(as_dict(self.snapshot_data.get("hitl_review")).get("blocks"))
        ]

    def dispatch_key(self, key: str, source: TuiDataSource | None = None) -> None:
        if self.confirm is not None:
            self._dispatch_confirmation(key, source)
            return
        if self.filter_active:
            self._dispatch_filter_key(key)
            return
        if key in {"q", "ctrl-c"}:
            self.should_quit = True
        elif key == "?":
            self.overlay = None if self.overlay == "help" else "help"
        elif key == "/":
            self.filter_active = True
            self.overlay = "filter"
        elif key == "v":
            self.overlay = None if self.overlay == "view" else "view"
        elif key == "c":
            self.overlay = None if self.overlay == "config" else "config"
        elif key in {"1", "o"}:
            self.screen = "overview"
        elif key in {"2", "i"}:
            self.screen = "inspector"
        elif key in {"3", "h"}:
            self.screen = "hitl"
        elif key == "tab":
            self._next_screen()
        elif key in {"j", "down"} and self.screen == "hitl":
            self._move_block(1)
        elif key in {"k", "up"} and self.screen == "hitl":
            self._move_block(-1)
        elif key in {"j", "down"}:
            self._move_request(1)
        elif key in {"k", "up"}:
            self._move_request(-1)
        elif key == "J":
            self._move_block(1)
        elif key == "K":
            self._move_block(-1)
        elif key == "w":
            self.inspector_view = "wire"
            self.screen = "inspector"
        elif key == "b":
            self.inspector_view = "blocks"
            self.screen = "inspector"
        elif key == "r":
            self.inspector_view = "rewrite"
            self.screen = "inspector"
        elif key == "a":
            self.inspector_view = "raw"
            self.screen = "inspector"
        elif key == "enter":
            self.request_action("release")
        elif key == "u":
            self.request_action("use_auto")
        elif key == "x":
            self.request_action("fallback_transparent")
        elif key == "esc":
            self.overlay = None

    def request_action(self, action: str) -> None:
        labels = {
            "release": "Release held request",
            "use_auto": "Use auto recipe",
            "fallback_transparent": "Fallback transparent",
        }
        self.confirm = ConfirmOverlay(
            action=action,
            title=labels.get(action, action),
            message="Press y to confirm or Esc to cancel.",
        )
        self.overlay = "confirm"

    def _dispatch_confirmation(self, key: str, source: TuiDataSource | None) -> None:
        if key in {"esc", "n"}:
            self.status = f"cancelled {self.confirm.action}" if self.confirm else "cancelled"
            self.confirm = None
            self.overlay = None
            return
        if key != "y":
            return
        action = self.confirm.action if self.confirm else ""
        self.confirm = None
        self.overlay = None
        if source is None:
            self.status = f"confirmed {action}"
            return
        try:
            result = source.perform_action(action, self)
        except Exception as exc:
            self.status = f"{action} failed: {exc}"
            self.last_error = str(exc)
            return
        self.status = f"{action}: {result.get('status', 'ok')}"

    def _dispatch_filter_key(self, key: str) -> None:
        if key in {"enter", "esc"}:
            self.filter_active = False
            self.overlay = None
            self._clamp_selection()
            return
        if key == "backspace":
            self.filter_text = self.filter_text[:-1]
        elif len(key) == 1 and key.isprintable():
            self.filter_text += key
        self._clamp_selection()

    def _next_screen(self) -> None:
        order = ["overview", "inspector", "hitl"]
        index = order.index(self.screen) if self.screen in order else 0
        self.screen = order[(index + 1) % len(order)]

    def _move_request(self, delta: int) -> None:
        self.selected_request_index = clamp_index(
            self.selected_request_index + delta,
            len(self.visible_requests()),
        )

    def _move_block(self, delta: int) -> None:
        self.selected_block_index = clamp_index(
            self.selected_block_index + delta,
            len(self.hitl_blocks()),
        )

    def _clamp_selection(self) -> None:
        self.selected_request_index = clamp_index(
            self.selected_request_index, len(self.visible_requests())
        )
        self.selected_block_index = clamp_index(self.selected_block_index, len(self.hitl_blocks()))
