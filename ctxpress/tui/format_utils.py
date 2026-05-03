"""Tiny formatting helpers for TUI display.

These are intentionally not in observe/ — they encode display preferences,
not data semantics.
"""

from __future__ import annotations

import time as _time

DEFAULT_CONTEXT_WINDOW = 200_000  # claude sonnet baseline; user-configurable later


def fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n/1_000_000:.2f}M"
    if n >= 10_000:
        return f"{n/1_000:.1f}k"
    if n >= 1_000:
        return f"{n/1_000:.2f}k"
    return f"{n}"


def fmt_duration_ms(ms: float) -> str:
    if ms < 1000:
        return f"{ms:.0f}ms"
    s = ms / 1000.0
    if s < 60:
        return f"{s:.2f}s"
    m, sec = divmod(int(s), 60)
    return f"{m}m{sec:02d}s"


def fmt_relative(ts: float, now: float | None = None) -> str:
    if now is None:
        now = _time.time()
    delta = max(0.0, now - ts)
    if delta < 60:
        return f"{int(delta)}s"
    if delta < 3600:
        return f"{int(delta // 60)}m"
    if delta < 86400:
        return f"{int(delta // 3600)}h"
    return f"{int(delta // 86400)}d"


def fmt_clock(ts: float) -> str:
    return _time.strftime("%H:%M:%S", _time.localtime(ts))


def fmt_pct(num: float, denom: float) -> str:
    if denom <= 0:
        return "0.0%"
    return f"{(num / denom) * 100.0:.1f}%"


def truncate_id(session_id: str, width: int = 14) -> str:
    if len(session_id) <= width:
        return session_id
    head = session_id[: width - 3]
    return head + "…"


def horizontal_bar(value: float, total: float, *, width: int = 24) -> str:
    """Plain unicode horizontal bar — used inside Static labels."""
    if total <= 0:
        return " " * width
    ratio = max(0.0, min(1.0, value / total))
    filled = int(ratio * width)
    if filled <= 0 and value > 0:
        filled = 1
    return "█" * filled + "░" * (width - filled)
