"""MonitorApp — the Textual application.

Polls the in-memory store at a configurable rate (default 10Hz) and refreshes
all widgets. The TUI is decoupled from the bus directly — the bus pushes
events into the store via the bridge task in cli.py; the TUI only reads from
the store.
"""

from __future__ import annotations

import logging

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical

from ctxpress.config import Config
from ctxpress.observe.bus import EventBus
from ctxpress.store.memory import MemoryStore, SessionState, TurnRecord
from ctxpress.tui.modals.inspector import TurnInspector
from ctxpress.tui.widgets import (
    BudgetBar,
    CachePanel,
    CompositionPanel,
    SessionList,
    StatusHeader,
    TurnTable,
)

_log = logging.getLogger(__name__)


class MonitorApp(App):
    CSS_PATH = "styles.tcss"

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("ctrl+c", "quit", "Quit", show=False),
        Binding("enter", "inspect_turn", "Inspect Turn", priority=True),
        Binding("c", "clear_store", "Clear", show=True),
    ]

    def __init__(
        self,
        *,
        config: Config,
        bus: EventBus,
        store: MemoryStore,
    ) -> None:
        super().__init__()
        self._config = config
        self._bus = bus
        self._store = store
        self._title_listen = f"{config.listen.host}:{config.listen.port}"
        self._title_upstream = config.upstream.url
        self._refresh_interval = max(0.05, 1.0 / max(1, config.tui.refresh_hz))
        self._selected_session: str | None = None
        self._context_window_hint = 200_000  # adjusts to model in handle_turn

    # ------------------------------------------------------------ compose

    def compose(self) -> ComposeResult:
        yield StatusHeader(
            listen=self._title_listen,
            upstream=self._title_upstream,
        )
        with Vertical(id="main-grid"):
            yield SessionList()
            with Vertical(id="right-pane"):
                yield BudgetBar()
                yield CompositionPanel()
                yield CachePanel()
                yield TurnTable()

    # ----------------------------------------------------------- lifecycle

    def on_mount(self) -> None:
        self.set_interval(self._refresh_interval, self._refresh)

    def on_session_list_selected(self, message: SessionList.Selected) -> None:
        self._selected_session = message.session_id
        # Refresh immediately so the right-pane updates without waiting for tick.
        self._refresh()

    # ---------------------------------------------------------------- ticks

    def _refresh(self) -> None:
        try:
            sessions = self._store.list_sessions()
            total_turns = self._store.total_turns()
        except Exception:
            _log.exception("store query failed in TUI refresh")
            return

        # Header.
        try:
            self.query_one(StatusHeader).update_counts(
                len(sessions), total_turns
            )
        except Exception:
            pass

        # Sessions list.
        try:
            sl = self.query_one(SessionList)
            sl.update_sessions(sessions)
            if self._selected_session is None and sl.current_session_id:
                self._selected_session = sl.current_session_id
        except Exception:
            _log.exception("session list update failed")

        # Right-pane bound to selected session.
        sess = self._current_session(sessions)
        latest = self._latest_turn(sess)
        analysis = latest.analysis if latest else None

        try:
            self.query_one(BudgetBar).update_budget(
                used=analysis.total_tokens if analysis else 0,
                budget=self._context_window_for(latest),
            )
            self.query_one(CompositionPanel).update_analysis(analysis)
            self.query_one(CachePanel).update_usage(
                latest.usage if latest else None,
                analysis.cache_hint if analysis else _empty_hint(),
            )
            self.query_one(TurnTable).update_turns(
                list(sess.turns) if sess else []
            )
        except Exception:
            _log.exception("right-pane refresh failed")

    # --------------------------------------------------------------- actions

    def action_inspect_turn(self) -> None:
        sess = self._current_session(self._store.list_sessions())
        if sess is None:
            self.bell()
            return
        table = self.query_one(TurnTable)
        if not table.row_count:
            self.bell()
            return
        try:
            cursor_row = table.cursor_row or 0
            row_key = table.coordinate_to_cell_key((cursor_row, 0)).row_key
            request_id = row_key.value
        except Exception:
            request_id = None
        target: TurnRecord | None = None
        if request_id:
            for t in sess.turns:
                if t.request_id == request_id:
                    target = t
                    break
        if target is None and sess.turns:
            target = sess.turns[-1]
        if target is None:
            self.bell()
            return
        self.push_screen(TurnInspector(target))

    def action_clear_store(self) -> None:
        self._store.clear()
        self._selected_session = None
        self._refresh()

    # --------------------------------------------------------------- helpers

    def _current_session(
        self, sessions: list[SessionState]
    ) -> SessionState | None:
        if not sessions:
            return None
        if self._selected_session:
            for s in sessions:
                if s.session_id == self._selected_session:
                    return s
        return sessions[0]

    @staticmethod
    def _latest_turn(sess: SessionState | None) -> TurnRecord | None:
        if sess is None or not sess.turns:
            return None
        return sess.turns[-1]

    def _context_window_for(self, turn: TurnRecord | None) -> int:
        # Heuristic — refined in M6. For now, key on model name.
        if turn is None:
            return self._context_window_hint
        m = (turn.model or "").lower()
        if m.startswith("claude"):
            return 200_000
        if m.startswith("gpt-4o") or m.startswith("gpt-4.1") or m.startswith("gpt-5"):
            return 128_000
        if m.startswith("o1") or m.startswith("o3") or m.startswith("o4"):
            return 200_000
        return self._context_window_hint


def _empty_hint():
    from ctxpress.observe.events import CacheHint  # local import to avoid cycle

    return CacheHint()
