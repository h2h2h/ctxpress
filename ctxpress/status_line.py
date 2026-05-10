"""ANSI status line for `ctxpress proxy --status`.

Redraws the terminal's last line once per second using only `\\r` and
padding — no Textual, no Rich Live. Ctrl-C exits cleanly.
"""

from __future__ import annotations

import asyncio
import sys

from ctxpress.config import Config
from ctxpress.store.memory import MemoryStore


def _format(sessions: int, turns: int, last_info: str) -> str:
    return f"ctxpress · {sessions} sess · {turns} turns" + (
        f" · last: {last_info}" if last_info else ""
    )


def _last_turn_summary(store: MemoryStore) -> str:
    for sess in store.list_sessions():
        if sess.turns:
            t = sess.turns[-1]
            usage = t.usage
            if usage:
                cache_total = usage.cache_read_input_tokens + usage.cache_creation_input_tokens
                ratio = (
                    f"{usage.cache_read_input_tokens / cache_total * 100:.0f}%"
                    if cache_total > 0
                    else "n/a"
                )
                return f"{usage.input_tokens:,} in / {usage.output_tokens:,} out · cache {ratio}"
    return ""


async def run_status_line(cfg: Config, store: MemoryStore) -> None:
    interval = 1.0
    try:
        while True:
            sessions = list(store.list_sessions())
            n_sess = len(sessions)
            n_turns = sum(s.turn_count for s in sessions)
            last = _last_turn_summary(store)
            line = _format(n_sess, n_turns, last)
            padded = line.ljust(120)
            sys.stdout.write(f"\r{padded}")
            sys.stdout.flush()
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        sys.stdout.write("\r" + " " * 120 + "\r")
        sys.stdout.flush()
