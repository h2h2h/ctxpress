"""Left panel: list of observed sessions, most recent first."""

from __future__ import annotations

from rich.text import Text
from textual.message import Message
from textual.widgets import ListItem, ListView, Static

from ctxpress.store.memory import SessionState
from ctxpress.tui.format_utils import fmt_relative, truncate_id


class SessionList(ListView):
    DEFAULT_CSS = """
    SessionList {
        width: 28;
        height: 1fr;
        border: round $primary;
        padding: 0;
        align-vertical: top;
    }
    SessionList > ListItem {
        padding: 0 1;
        height: auto;
    }
    SessionList > ListItem.--highlight {
        background: $accent 30%;
    }
    """

    class SessionChanged(Message):
        """Emitted when the highlighted session changes (cursor move OR
        mouse click). Distinct name from ``ListView.Selected`` —
        defining a nested ``Selected`` here would shadow the parent's
        message class and break ListView's internal click dispatch
        (``ListView.Selected`` is constructed with three positional args
        whereas ours only took one)."""

        def __init__(self, session_id: str | None) -> None:
            super().__init__()
            self.session_id = session_id

    def __init__(self) -> None:
        super().__init__(id="session-list")
        self.border_title = "Sessions"
        self._session_ids: list[str] = []

    def update_sessions(self, sessions: list[SessionState]) -> None:
        # Preserve which session is currently selected.
        previously_selected = self.current_session_id
        new_ids = [s.session_id for s in sessions]

        if new_ids == self._session_ids:
            # Just refresh the rendered text — no layout change needed.
            for idx, sess in enumerate(sessions):
                item = self.children[idx] if idx < len(self.children) else None
                if isinstance(item, ListItem):
                    inner = item.children[0] if item.children else None
                    if isinstance(inner, Static):
                        inner.update(_render_session(sess))
            return

        # Rebuild list from scratch.
        self.clear()
        for sess in sessions:
            self.append(
                ListItem(
                    Static(_render_session(sess)),
                    id=f"sess-{_slug(sess.session_id)}",
                )
            )
        self._session_ids = new_ids

        # Restore selection (or default to top).
        if previously_selected and previously_selected in new_ids:
            self.index = new_ids.index(previously_selected)
        elif new_ids:
            self.index = 0

    @property
    def current_session_id(self) -> str | None:
        if self.index is None or self.index < 0 or self.index >= len(self._session_ids):
            return None
        return self._session_ids[self.index]

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        self.post_message(self.SessionChanged(self.current_session_id))

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        # Mouse click / Enter posts ListView.Selected. Treat it the same
        # as a highlight change so single-click navigation works even when
        # the highlighted item didn't actually change (e.g. clicking the
        # currently-active session re-asserts the selection).
        self.post_message(self.SessionChanged(self.current_session_id))


def _render_session(sess: SessionState) -> Text:
    label = Text()
    label.append(f"{truncate_id(sess.session_id)}\n", style="bold")
    label.append(f"  {sess.format}", style="cyan")
    label.append(f"  {sess.turn_count} turns", style="dim")
    label.append(f"\n  · {fmt_relative(sess.last_seen)} ago", style="dim")
    return label


def _slug(s: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in s)
