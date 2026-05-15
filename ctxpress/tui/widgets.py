"""Small pure render helpers shared by TUI panels."""

from __future__ import annotations

from rich.text import Text


def clip(value: object, width: int) -> str:
    raw = "" if value is None else str(value)
    if width <= 0:
        return ""
    if len(raw) <= width:
        return raw
    if width == 1:
        return raw[:1]
    return raw[: width - 1] + "~"


def pct(value: object) -> str:
    try:
        return f"{float(value) * 100:.1f}%"
    except (TypeError, ValueError):
        return "unknown"


def tokens(value: object) -> str:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return "0"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def meter(ratio: object, width: int = 18) -> Text:
    try:
        value = max(0.0, min(1.0, float(ratio)))
    except (TypeError, ValueError):
        value = 0.0
    filled = int(round(value * width))
    body = "#" * filled + "-" * (width - filled)
    text = Text(f"[{body}] {value * 100:5.1f}%")
    if value >= 0.85:
        text.stylize("bold red")
    elif value >= 0.7:
        text.stylize("yellow")
    else:
        text.stylize("green")
    return text


def badge(value: object) -> Text:
    label = "" if value is None else str(value)
    style = "cyan"
    if any(word in label for word in ("error", "unavailable", "fallback", "unknown")):
        style = "yellow"
    if any(word in label for word in ("protected", "rejected", "upstream_error")):
        style = "red"
    if label in {"ok", "running", "available", "ready", "completed", "rewritten"}:
        style = "green"
    return Text(label, style=style)
