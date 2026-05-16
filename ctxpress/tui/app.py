"""Runtime loop and CLI helpers for the ctxpress TUI."""

from __future__ import annotations

import select
import sys
import termios
import time
import tty
from contextlib import contextmanager

from rich.console import Console
from rich.live import Live

from ctxpress.tui.client import TuiClient
from ctxpress.tui.render import render_app
from ctxpress.tui.state import DemoDataSource, LiveDataSource, TuiState
from ctxpress.tui.theme import APP_STYLE

_ESCAPE_SEQUENCE_TIMEOUT_S = 0.05
_ESCAPE_SEQUENCE_MAX_CHARS = 16
_ESCAPE_KEY_BY_FINAL = {"A": "up", "B": "down", "C": "right", "D": "left"}


def run_tui(
    *,
    demo: bool = False,
    base_url: str = "http://127.0.0.1:5757",
    interval_s: float = 1.0,
    once: bool = False,
    size: tuple[int, int] | None = None,
) -> int:
    console = Console(style=APP_STYLE)
    client: TuiClient | None = None
    if demo:
        source = DemoDataSource()
    else:
        client = TuiClient(base_url)
        source = LiveDataSource(client)

    state = TuiState(demo=demo, base_url="" if demo else base_url)
    try:
        state.refresh(source)
        width, height = size or (console.size.width, console.size.height)
        if once:
            if size is not None:
                console = Console(width=width, height=height, style=APP_STYLE)
            console.print(render_app(state, width=width, height=height))
            return 0 if not state.last_error else 1

        with (
            _raw_terminal(),
            Live(
                render_app(state, width=console.size.width, height=console.size.height),
                console=console,
                refresh_per_second=4,
                screen=True,
            ) as live,
        ):
            next_refresh = 0.0
            while not state.should_quit:
                now = time.monotonic()
                if now >= next_refresh:
                    state.refresh(source)
                    next_refresh = now + max(interval_s, 0.1)
                key = _read_key(timeout_s=0.05)
                if key:
                    state.dispatch_key(key, source)
                live.update(render_app(state, width=console.size.width, height=console.size.height))
        return 0
    finally:
        if client is not None:
            client.close()


def parse_size(value: str | None) -> tuple[int, int] | None:
    if not value:
        return None
    if "x" not in value:
        raise ValueError("--size must be WIDTHxHEIGHT")
    width_s, height_s = value.lower().split("x", 1)
    width = int(width_s)
    height = int(height_s)
    if width <= 0 or height <= 0:
        raise ValueError("--size dimensions must be positive")
    return width, height


@contextmanager
def _raw_terminal():
    if not sys.stdin.isatty():
        yield
        return
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        yield
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _read_key(*, timeout_s: float) -> str | None:
    if not sys.stdin.isatty():
        time.sleep(timeout_s)
        return None
    ready, _, _ = select.select([sys.stdin], [], [], timeout_s)
    if not ready:
        return None
    ch = sys.stdin.read(1)
    if ch == "\x03":
        return "ctrl-c"
    if ch in {"\r", "\n"}:
        return "enter"
    if ch == "\x1b":
        return _decode_escape_sequence(_read_escape_sequence())
    if ch in {"\x7f", "\b"}:
        return "backspace"
    if ch == "\t":
        return "tab"
    return ch


def _read_escape_sequence() -> str:
    seq = ""
    for _ in range(_ESCAPE_SEQUENCE_MAX_CHARS):
        ready, _, _ = select.select([sys.stdin], [], [], _ESCAPE_SEQUENCE_TIMEOUT_S)
        if not ready:
            break
        seq += sys.stdin.read(1)
        if _decode_escape_sequence(seq) != "esc":
            break
    return seq


def _decode_escape_sequence(seq: str) -> str:
    if len(seq) < 2:
        return "esc"
    if seq[0] in {"[", "O"}:
        return _ESCAPE_KEY_BY_FINAL.get(seq[-1], "esc")
    return "esc"
